"""Shared fixtures. Database tests use a real, throwaway Postgres with pgvector."""

import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import yaml
from alembic import command
from alembic.config import Config
from evals.compose_sandbox import ComposeSandbox
from sqlalchemy import URL, make_url
from sqlalchemy.ext.asyncio import AsyncSession
from testcontainers.community.postgres import PostgresContainer

from censei.db.engine import create_engine, create_session_factory

ROOT = Path(__file__).resolve().parents[1]


def alembic_config(url: URL) -> Config:
    config = Config(toml_file=ROOT / "pyproject.toml")
    config.attributes["url"] = url
    return config


@pytest.fixture(scope="session")
def postgres() -> Iterator[URL]:
    """An empty database on the same image docker-compose.yml uses."""
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    image = compose["services"]["db"]["image"]
    with PostgresContainer(image, driver="psycopg") as container:
        yield make_url(container.get_connection_url())


@pytest.fixture(scope="session")
def migrated(postgres: URL) -> URL:
    command.upgrade(alembic_config(postgres), "head")
    return postgres


@pytest.fixture
async def session(migrated: URL) -> AsyncIterator[AsyncSession]:
    """A database session whose changes are thrown away after the test."""
    engine = create_engine(migrated)
    async with create_session_factory(engine)() as db:
        yield db
        await db.rollback()
    await engine.dispose()


@pytest.fixture(scope="session")
def sandbox() -> Iterator[ComposeSandbox]:
    """The real sandbox container, with the settings from docker-compose.yml."""
    project = "censei-test"

    def compose(*args: str) -> None:
        command = ["docker", "compose", "-p", project, *args]
        subprocess.run(command, cwd=ROOT, check=True, capture_output=True)

    compose("up", "--build", "--wait", "sandbox")
    yield ComposeSandbox(project)
    compose("down", "--volumes")
