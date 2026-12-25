"""What the endpoints share, and who is asking."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from censei import auth
from censei.api.runs import Runs
from censei.chat import Chat, SessionNotFoundError, owned_session
from censei.db.models import ChatSession, Turn, User
from censei.pages import PageImages
from censei.sandbox.client import SocketSandbox


@dataclass
class Services:
    """Built once, when the server starts."""

    sessions: async_sessionmaker[AsyncSession]
    chat: Chat | None
    """None when no provider key is set. Everything except asking still works."""
    sandbox: SocketSandbox
    runs: Runs
    workspaces: Path
    pages: PageImages
    demo_email: str | None
    """The account anyone may use without a password. None when it is turned off."""


def services(request: Request) -> Services:
    found: Services = request.app.state.services
    return found


Shared = Annotated[Services, Depends(services)]


async def database(shared: Shared) -> AsyncIterator[AsyncSession]:
    async with shared.sessions.begin() as db:
        yield db


# Saved before the response is sent, so a client can use what it just created straight away.
Database = Annotated[AsyncSession, Depends(database, scope="function")]
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


async def current_user(shared: Shared, credentials: Credentials) -> User:
    # A connection of its own, so that a long stream doesn't hold one just for the login check.
    async with shared.sessions() as db:
        user = await auth.user_for(db, credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(401, "Log in first.", headers={"WWW-Authenticate": "Bearer"})
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def my_session(session_id: uuid.UUID, db: Database, user: CurrentUser) -> ChatSession:
    """Someone else's conversation looks exactly like one that doesn't exist."""
    try:
        return await owned_session(db, user.id, session_id)
    except SessionNotFoundError:
        raise HTTPException(404, "There is no such conversation.") from None


MySession = Annotated[ChatSession, Depends(my_session)]


async def my_turn(number: int, session: MySession, db: Database) -> Turn:
    query = select(Turn).where(Turn.session_id == session.id, Turn.number == number)
    if turn := await db.scalar(query):
        return turn
    raise HTTPException(404, "There is no such question.")


MyTurn = Annotated[Turn, Depends(my_turn)]
