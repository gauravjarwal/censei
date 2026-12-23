"""Loading the real reports into a real database."""

import shutil
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from censei.contracts import CheckStatus, EvidenceKind, TurnStatus
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import ChatSession, Chunk, Document, Evidence, Fact, Relation, Turn, User
from censei.ingest.load import load_all
from censei.retrieval.embeddings import Embedder

pytestmark = pytest.mark.docker

DATA = Path(__file__).resolve().parents[2] / "data"


class NoModel(Embedder):
    """Fails if a vector is missing from the cache, so tests never download a model."""

    def passages(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError(f"{len(texts)} vectors are missing. Run `make ingest`.")


@pytest.fixture(scope="module")
def data(tmp_path_factory) -> Path:
    copy = tmp_path_factory.mktemp("data")
    shutil.copytree(DATA / "markdown", copy / "markdown")
    for name in ("documents.yaml", "ontology.yaml", "embeddings.npz"):
        shutil.copy(DATA / name, copy / name)
    return copy


async def count(db, model) -> int:
    return await db.scalar(select(func.count()).select_from(model))


async def test_loading_reloading_and_keeping_citations(migrated, data):
    engine = create_engine(migrated)
    async with create_session_factory(engine)() as db:
        first = await load_all(db, data, NoModel())
        assert [d.slug for d in first] == ["karnataka", "madhya_pradesh", "odisha"]
        assert sum(d.failed_checks for d in first) == 0
        facts, chunks = await count(db, Fact), await count(db, Chunk)
        assert facts > 40_000
        assert await count(db, Relation) == 16
        assert (
            await db.scalar(select(func.count()).where(Fact.check_status == CheckStatus.PASSED))
            > facts / 2
        )

        # A user is shown a citation from Karnataka, page 23.
        karnataka = await db.scalar(select(Document.id).where(Document.slug == "karnataka"))
        user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x")
        db.add(user)
        await db.flush()
        chat = ChatSession(user_id=user.id, title="Test", document_id=karnataka)
        db.add(chat)
        await db.flush()
        turn = Turn(session_id=chat.id, number=1, status=TurnStatus.COMPLETED, idempotency_key="k")
        db.add(turn)
        await db.flush()
        cited = {"document_id": karnataka, "pdf_page": 23, "snippet": "...", "source_refs": []}
        db.add(
            Evidence(
                session_id=chat.id, turn_id=turn.id, ref="S1", kind=EvidenceKind.SOURCE, **cited
            )
        )
        await db.commit()

        assert await load_all(db, data, NoModel()) == []  # nothing changed, nothing to do

        report = data / "markdown" / "karnataka.md"
        report.write_text(report.read_text() + "\n<!-- edited -->\n")
        assert [d.slug for d in await load_all(db, data, NoModel())] == ["karnataka"]
        assert (await count(db, Fact), await count(db, Chunk)) == (facts, chunks)
        assert await count(db, Evidence) == 1
        await db.refresh(chat)
        assert chat.document_id == karnataka

        await db.delete(user)
        await db.commit()
    await engine.dispose()
