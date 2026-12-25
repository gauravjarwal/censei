"""The endpoints."""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from censei import auth
from censei.api import schemas
from censei.api.services import (
    Credentials,
    CurrentUser,
    Database,
    MySession,
    MyTurn,
    Shared,
)
from censei.chat import (
    NEW_TITLE,
    Chat,
    SessionBusyError,
    SessionNotFoundError,
    delete_session,
)
from censei.contracts import Answer, DocumentStatus, Role, Step, StepKind
from censei.db.models import Artifact, ChatSession, Document, Message, Turn
from censei.workspace import Workspace

router = APIRouter()


# --- Accounts


@router.post("/auth/register", status_code=201)
async def register(body: schemas.Registration, db: Database) -> schemas.Token:
    try:
        user = await auth.register(db, body.email, body.password)
    except auth.EmailTakenError:
        raise HTTPException(409, "That email already has an account.") from None
    return schemas.Token(token=await auth.issue_token(db, user), email=user.email)


@router.post("/auth/login")
async def login(body: schemas.Login, db: Database) -> schemas.Token:
    try:
        token = await auth.login(db, body.email, body.password)
    except auth.WrongLoginError:
        raise HTTPException(401, "Wrong email or password.") from None
    return schemas.Token(token=token, email=body.email.lower())


@router.post("/auth/logout", status_code=204)
async def logout(db: Database, user: CurrentUser, credentials: Credentials) -> None:
    if credentials:
        await auth.logout(db, credentials.credentials)


# --- Reports and conversations


@router.get("/documents")
async def documents(db: Database, user: CurrentUser) -> list[schemas.DocumentOut]:
    ready = select(Document).where(Document.status == DocumentStatus.READY).order_by(Document.title)
    return [
        schemas.DocumentOut(slug=d.slug, title=d.title, state=d.state, page_count=d.page_count)
        for d in await db.scalars(ready)
    ]


async def shown(db: AsyncSession, session: ChatSession) -> schemas.SessionOut:
    document = await db.get(Document, session.document_id) if session.document_id else None
    return schemas.SessionOut(
        id=session.id,
        title=session.title,
        document=document.slug if document else None,
        updated_at=session.updated_at,
    )


@router.get("/sessions")
async def list_sessions(db: Database, user: CurrentUser) -> list[schemas.SessionOut]:
    rows = await db.execute(
        select(ChatSession, Document.slug)
        .outerjoin(Document, Document.id == ChatSession.document_id)
        .where(ChatSession.user_id == user.id)
        .order_by(ChatSession.updated_at.desc())
        .limit(100)
    )
    return [
        schemas.SessionOut(id=s.id, title=s.title, document=slug, updated_at=s.updated_at)
        for s, slug in rows
    ]


@router.post("/sessions", status_code=201)
async def create_session(
    body: schemas.NewSession, db: Database, user: CurrentUser
) -> schemas.SessionOut:
    document = None
    if body.document:
        document = await db.scalar(select(Document).where(Document.slug == body.document))
        if document is None:
            raise HTTPException(404, "There is no such report.")
    session = ChatSession(
        user_id=user.id, title=NEW_TITLE, document_id=document.id if document else None
    )
    db.add(session)
    await db.flush()
    return await shown(db, session)


@router.get("/sessions/{session_id}")
async def get_session(session: MySession, db: Database) -> schemas.SessionDetail:
    turns = await db.scalars(
        select(Turn).where(Turn.session_id == session.id).order_by(Turn.number)
    )
    messages = await db.scalars(select(Message).join(Turn).where(Turn.session_id == session.id))
    said = {(m.turn_id, m.role): m for m in messages}
    out = []
    for turn in turns:
        reply = said.get((turn.id, Role.ASSISTANT))
        out.append(
            schemas.TurnOut(
                number=turn.number,
                question=said[turn.id, Role.USER].content,
                status=turn.status,
                answer=Answer.model_validate(reply.answer) if reply else None,
                error=turn.error,
                model=turn.model,
                model_calls=turn.model_calls,
                tool_calls=turn.tool_calls,
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                cost_usd=float(turn.cost_usd) if turn.cost_usd is not None else None,
                latency_ms=turn.latency_ms,
            )
        )
    return schemas.SessionDetail(**(await shown(db, session)).model_dump(), turns=out)


@router.delete("/sessions/{session_id}", status_code=204)
async def remove_session(session: MySession, shared: Shared, db: Database) -> None:
    turns = await db.scalars(select(Turn.id).where(Turn.session_id == session.id))
    for turn_id in turns.all():
        await shared.runs.cancel(turn_id)
    await delete_session(db, session, shared.workspaces)


# --- Asking


async def accepted(
    session_id: uuid.UUID,
    body: schemas.NewTurn,
    shared: Shared,
    user: CurrentUser,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
) -> AsyncIterator[Step]:
    """Runs before the stream starts, so that a problem is a proper HTTP error."""
    if shared.chat is None:
        raise HTTPException(503, "No model key is set. Set ANTHROPIC_API_KEY and restart.")
    try:
        asked = await shared.chat.ask(
            user.id, session_id, body.question, idempotency_key or str(uuid.uuid4())
        )
    except SessionNotFoundError:
        raise HTTPException(404, "There is no such conversation.") from None
    except SessionBusyError:
        raise HTTPException(409, "Still answering your last question.") from None
    if asked.is_new:
        return shared.runs.start(shared.chat, asked).follow()
    if run := shared.runs.get(asked.turn_id):
        return run.follow()
    return _saved_steps(shared.chat, session_id, asked.number)


async def _saved_steps(chat: Chat, session_id: uuid.UUID, number: int) -> AsyncIterator[Step]:
    for step in _read_trace(Workspace(chat.workspaces, session_id), number):
        yield step


def _read_trace(workspace: Workspace, number: int) -> list[Step]:
    name = f"traces/turn_{number:02d}.jsonl"
    if name not in workspace.files():
        return [Step(kind=StepKind.ERROR, detail={"message": "There is no trace for this turn."})]
    return [Step.model_validate_json(line) for line in workspace.read(name).splitlines()]


@router.post("/sessions/{session_id}/turns", response_class=EventSourceResponse)
async def ask(
    steps: Annotated[AsyncIterator[Step], Depends(accepted)],
) -> AsyncIterator[ServerSentEvent]:
    """Streams each step as an event named after its kind. The last is `answer` or `error`."""
    async for step in steps:
        yield ServerSentEvent(event=step.kind.value, data=step)


@router.post("/sessions/{session_id}/turns/{number}/cancel", status_code=202)
async def cancel(turn: MyTurn, shared: Shared) -> dict[str, bool]:
    return {"stopped": await shared.runs.cancel(turn.id)}


@router.get("/sessions/{session_id}/turns/{number}/trace")
async def trace(turn: MyTurn, shared: Shared) -> list[Step]:
    if turn.trace_path is None:
        raise HTTPException(404, "There is no trace for this question yet.")
    return _read_trace(Workspace(shared.workspaces, turn.session_id), turn.number)


@router.get("/sessions/{session_id}/artifacts/{artifact_id}")
async def artifact(
    artifact_id: str, session: MySession, shared: Shared, db: Database
) -> schemas.ArtifactOut:
    found = await db.scalar(
        select(Artifact).where(
            Artifact.session_id == session.id,
            Artifact.path.startswith(f"artifacts/{artifact_id}/", autoescape=True),
        )
    )
    if found is None:
        raise HTTPException(404, "There is no such chart or table.")
    workspace = Workspace(shared.workspaces, session.id)
    return schemas.ArtifactOut(
        id=artifact_id,
        kind=found.kind,
        title=found.title,
        content=workspace.read(found.path),
        code=workspace.read(f"artifacts/{artifact_id}/code.py"),
        source_refs=found.source_refs,
    )


# --- Health


@router.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(shared: Shared, response: Response) -> schemas.Readiness:
    loaded = 0
    try:
        async with shared.sessions() as db:
            is_ready = Document.status == DocumentStatus.READY
            count = select(func.count()).select_from(Document).where(is_ready)
            loaded = await db.scalar(count) or 0
        connected = True
    except SQLAlchemyError:
        connected = False
    sandbox = await shared.sandbox.is_ready()
    results = [
        ("Database", connected, "docker compose up -d db"),
        ("Reports loaded", loaded > 0, "docker compose up migrate"),
        ("Code sandbox", sandbox, "docker compose up -d sandbox"),
        ("Model key", shared.chat is not None, "Set ANTHROPIC_API_KEY, then restart the api"),
    ]
    checks = [schemas.Check(name=n, ok=ok, fix=None if ok else fix) for n, ok, fix in results]
    all_ok = all(check.ok for check in checks)
    response.status_code = 200 if all_ok else 503
    return schemas.Readiness(ready=all_ok, checks=checks)
