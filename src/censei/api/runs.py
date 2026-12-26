"""Questions this server is answering right now.

A run belongs to the server, not to the connection that started it: if the browser goes away, the
answer is still finished and saved. Its steps, heartbeat and stop request are in the database, so
any other server can show it, stop it, or close it if this one dies.
"""

import asyncio
import contextlib
import uuid

import structlog

from censei.chat import Asked, Chat
from censei.telemetry import tracer

HEARTBEAT_SECONDS = 1.0

log = structlog.get_logger()


class Runs:
    def __init__(self) -> None:
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}

    def start(self, chat: Chat, asked: Asked) -> None:
        task = asyncio.create_task(_run(chat, asked))
        self._running[asked.turn_id] = task
        task.add_done_callback(lambda _: self._running.pop(asked.turn_id, None))

    async def stop_all(self) -> None:
        """On shutdown. Each run saves itself as cancelled, so its conversation isn't left stuck."""
        tasks = list(self._running.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)


async def _run(chat: Chat, asked: Asked) -> None:
    answering = asyncio.create_task(_answer(chat, asked))
    beating = asyncio.create_task(_stop_when_told(chat, asked, answering))
    try:
        await asyncio.wait([answering])
    finally:
        beating.cancel()
        if not answering.done():
            answering.cancel()
            await asyncio.wait([answering])


async def _answer(chat: Chat, asked: Asked) -> None:
    ids = {"censei.turn_id": str(asked.turn_id), "censei.session_id": str(asked.session_id)}
    with (
        tracer.start_as_current_span("answer a question", attributes=ids),
        contextlib.suppress(asyncio.CancelledError),  # it has saved itself as cancelled
    ):
        async for _ in chat.answer(asked):
            pass


async def _stop_when_told(chat: Chat, asked: Asked, answering: asyncio.Task[None]) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            if not await chat.heartbeat(asked.turn_id):
                answering.cancel()
                return
        except Exception:  # a short database problem must not end the run
            log.exception("heartbeat_failed", turn_id=str(asked.turn_id))
