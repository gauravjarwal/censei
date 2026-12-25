"""Shared fixtures. Database tests use a real, throwaway Postgres with pgvector."""

import asyncio
import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import yaml
from alembic import command
from alembic.config import Config
from evals.compose_sandbox import ComposeSandbox
from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import AsyncSession
from testcontainers.community.postgres import PostgresContainer

from censei.db.engine import create_engine, create_session_factory
from censei.ingest.load import load_all
from tests.fakes import DATA, NoModel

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


@pytest.fixture(scope="session")
def reports_db(postgres: URL) -> URL:
    """The real reports, in a database of its own, because its tests save things for good."""

    async def prepare(statement: str) -> None:
        engine = create_engine(postgres).execution_options(isolation_level="AUTOCOMMIT")
        async with engine.connect() as db:
            await db.execute(text(statement))
        await engine.dispose()

    async def load(url: URL) -> None:
        engine = create_engine(url)
        async with create_session_factory(engine)() as db:
            await load_all(db, DATA, NoModel(DATA))
        await engine.dispose()

    asyncio.run(prepare("CREATE DATABASE reports"))
    url = postgres.set(database="reports")
    command.upgrade(alembic_config(url), "head")
    asyncio.run(load(url))
    return url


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
    project = f"censei-test-{os.getpid()}"  # so that two test runs can't stop each other's

    def compose(*args: str) -> None:
        command = ["docker", "compose", "-p", project, *args]
        subprocess.run(command, cwd=ROOT, check=True, capture_output=True)

    compose("up", "--build", "--wait", "sandbox")
    yield ComposeSandbox(project)
    compose("down", "--volumes")
