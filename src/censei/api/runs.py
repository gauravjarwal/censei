"""Questions being answered right now.

A run belongs to the server, not to the connection that started it. If the browser goes away, the
answer is still finished and saved, and anyone who asks again joins the same run.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator

from censei.chat import Asked, Chat
from censei.contracts import Step, StepKind


class Run:
    def __init__(self, chat: Chat, asked: Asked) -> None:
        self._steps: list[Step] = []
        self._changed = asyncio.Condition()
        self._done = False
        self.task = asyncio.create_task(self._work(chat, asked))

    async def _work(self, chat: Chat, asked: Asked) -> None:
        try:
            async for step in chat.answer(asked):
                await self._add(step)
        except asyncio.CancelledError:
            await self._add(Step(kind=StepKind.ERROR, detail={"message": "Stopped."}))
        finally:
            self._done = True
            async with self._changed:
                self._changed.notify_all()

    async def _add(self, step: Step) -> None:
        self._steps.append(step)
        async with self._changed:
            self._changed.notify_all()

    async def follow(self) -> AsyncIterator[Step]:
        """Every step from the start, then new ones as they come."""
        seen = 0
        while True:
            async with self._changed:
                while not self._done and len(self._steps) == seen:
                    await self._changed.wait()
            while seen < len(self._steps):
                yield self._steps[seen]
                seen += 1
            if self._done:
                return


class Runs:
    def __init__(self) -> None:
        self._running: dict[uuid.UUID, Run] = {}

    def start(self, chat: Chat, asked: Asked) -> Run:
        run = Run(chat, asked)
        self._running[asked.turn_id] = run
        run.task.add_done_callback(lambda _: self._running.pop(asked.turn_id, None))
        return run

    def get(self, turn_id: uuid.UUID) -> Run | None:
        return self._running.get(turn_id)

    async def cancel(self, turn_id: uuid.UUID) -> bool:
        run = self._running.get(turn_id)
        if run is None:
            return False
        run.task.cancel()
        await asyncio.wait([run.task])
        return True

    async def stop_all(self) -> None:
        """On shutdown. Each run saves itself as cancelled, so its conversation isn't left stuck."""
        for turn_id in list(self._running):
            await self.cancel(turn_id)
