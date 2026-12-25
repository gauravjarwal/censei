"""Servers for the tests that go through the API."""

import pytest

from tests.server import a_server


@pytest.fixture
async def server(reports_db, tmp_path):
    async with a_server(reports_db, tmp_path) as server:
        yield server


@pytest.fixture
async def two_servers(reports_db, tmp_path):
    """As behind a load balancer: one database and one workspace, but nothing shared in memory."""
    async with a_server(reports_db, tmp_path) as one, a_server(reports_db, tmp_path) as two:
        yield one, two
