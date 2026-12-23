"""What every tool needs to know about the conversation it is working for."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from censei.ontology.model import Ontology
from censei.retrieval.embeddings import Embedder
from censei.sandbox.client import Sandbox
from censei.workspace import Workspace


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolResult(BaseModel):
    """`problems` says what didn't work and what to try. An empty result always has one."""

    problems: list[str] = Field(default_factory=list)


@dataclass
class ToolContext:
    sessions: async_sessionmaker[AsyncSession]
    user_id: uuid.UUID
    session_id: uuid.UUID
    turn_id: uuid.UUID
    workspace: Workspace
    ontology: Ontology
    embedder: Embedder
    sandbox: Sandbox
    skills: Path
    document: str | None = None
    """The report this conversation is limited to. None means all of them."""

    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @asynccontextmanager
    async def saving(self) -> AsyncIterator[AsyncSession]:
        """A transaction. One at a time, because the model may call several tools at once and
        references are numbered in order."""
        async with self._lock, self.sessions.begin() as db:
            yield db
