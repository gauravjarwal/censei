"""How the sandbox shares its few slots. What it does to the code is tested in the container."""

import asyncio

import pytest

from censei.sandbox import contract, supervisor
from censei.sandbox.contract import RunRequest


async def test_a_run_that_would_wait_too_long_is_turned_away(monkeypatch):
    """Otherwise its caller gives up first, and it still takes a slot from the next one."""
    ran = []

    async def slow(request, user_id, time_limit):
        ran.append(request.code)
        await asyncio.sleep(0.2)

    monkeypatch.setattr(supervisor, "_run", slow)
    monkeypatch.setattr(supervisor, "_slots", asyncio.Semaphore(1))
    monkeypatch.setattr(supervisor, "WAIT_LIMIT_SECONDS", 0.05)
    first = asyncio.create_task(supervisor.run(RunRequest(code="first")))
    await asyncio.sleep(0.01)
    with pytest.raises(supervisor.BusyError):
        await supervisor.run(RunRequest(code="second"))
    await first
    await supervisor.run(RunRequest(code="third"))
    assert ran == ["first", "third"]


def test_the_caller_waits_longer_than_a_queued_run_can_take():
    assert contract.CALLER_WAITS_SECONDS > contract.WAIT_LIMIT_SECONDS + contract.TIME_LIMIT_SECONDS
