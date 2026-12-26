"""The rules the database itself enforces."""

import asyncio
import uuid

import pytest
from alembic import command
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from censei.contracts import ChunkKind, DocumentStatus, EvidenceKind, TurnStatus
from censei.db.engine import create_engine
from censei.db.models import ChatSession, Chunk, Document, Evidence, Page, Turn, User
from tests.conftest import alembic_config

pytestmark = pytest.mark.docker


async def add_chat(db: AsyncSession) -> ChatSession:
    user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x")
    db.add(user)
    await db.flush()
    chat = ChatSession(user_id=user.id, title="Test")
    db.add(chat)
    await db.flush()
    return chat


def turn(chat: ChatSession, number: int, status: TurnStatus, key: str | None = None) -> Turn:
    return Turn(
        session_id=chat.id, number=number, status=status, idempotency_key=key or f"key-{number}"
    )


def test_models_and_migrations_match(migrated):
    command.check(alembic_config(migrated))


async def test_every_migration_can_be_undone(postgres):
    """Undoing a release depends on it. In a database of its own, because it drops everything."""
    engine = create_engine(postgres).execution_options(isolation_level="AUTOCOMMIT")
    async with engine.connect() as db:
        await db.execute(text("CREATE DATABASE undone"))
    await engine.dispose()

    def down_and_up() -> None:
        config = alembic_config(postgres.set(database="undone"))
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        command.check(config)

    await asyncio.to_thread(down_and_up)


async def test_a_session_cannot_run_two_turns_at_once(session):
    chat = await add_chat(session)
    session.add(turn(chat, 1, TurnStatus.COMPLETED))
    session.add(turn(chat, 2, TurnStatus.RUNNING))
    await session.flush()

    session.add(turn(chat, 3, TurnStatus.RUNNING))
    with pytest.raises(IntegrityError, match="uq_turns_one_running_per_session"):
        await session.flush()


async def test_repeating_a_request_cannot_create_a_second_turn(session):
    chat = await add_chat(session)
    session.add(turn(chat, 1, TurnStatus.COMPLETED, key="same"))
    await session.flush()

    session.add(turn(chat, 2, TurnStatus.COMPLETED, key="same"))
    with pytest.raises(IntegrityError, match="idempotency_key"):
        await session.flush()


async def test_a_document_citation_must_have_a_page(session):
    chat = await add_chat(session)
    asked = turn(chat, 1, TurnStatus.RUNNING)
    session.add(asked)
    await session.flush()

    session.add(
        Evidence(
            session_id=chat.id,
            turn_id=asked.id,
            ref="S1",
            kind=EvidenceKind.SOURCE,
            snippet="no page given",
            source_refs=[],
        )
    )
    with pytest.raises(IntegrityError, match="source_has_page"):
        await session.flush()


async def test_unknown_status_values_are_rejected(session):
    chat = await add_chat(session)
    with pytest.raises(IntegrityError, match="ck_turns_status"):
        await session.execute(
            text(
                "INSERT INTO turns (id, session_id, number, idempotency_key, status) "
                "VALUES (gen_random_uuid(), :chat, 1, 'k', 'paused')"
            ),
            {"chat": chat.id},
        )


async def test_chunks_can_be_searched_by_meaning_and_by_keyword(session):
    document = Document(
        slug="demo", title="Demo", sha256="0", page_count=1, status=DocumentStatus.READY
    )
    session.add(document)
    await session.flush()
    session.add(Page(document_id=document.id, pdf_page=1, text="", has_text_layer=True))
    await session.flush()
    for axis, words in enumerate(["literacy rates improved", "density of population"]):
        vector = [0.0] * 384
        vector[axis] = 1.0
        session.add(
            Chunk(
                document_id=document.id,
                pdf_page=1,
                section="Findings",
                kind=ChunkKind.PROSE,
                text=words,
                embedding=vector,
            )
        )
    await session.flush()

    query = [0.0] * 384
    query[1] = 1.0
    nearest = await session.scalar(
        select(Chunk.text)
        .where(Chunk.document_id == document.id)
        .order_by(Chunk.embedding.cosine_distance(query))
        .limit(1)
    )
    assert nearest == "density of population"

    by_word = await session.scalars(
        select(Chunk.text)
        .where(Chunk.document_id == document.id)
        .where(Chunk.tsv.bool_op("@@")(text("to_tsquery('english', 'improve')")))
    )
    assert by_word.all() == ["literacy rates improved"]
