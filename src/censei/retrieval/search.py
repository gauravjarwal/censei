"""Hybrid search: by keyword and by meaning, merged by rank."""

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Select, Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.contracts import ChunkKind
from censei.db.models import Chunk, Document
from censei.retrieval.embeddings import Embedder

CANDIDATES = 20
RRF_K = 60
"""Standard constant for rank fusion: softens the lead of the very first results."""


class SearchMode(StrEnum):
    KEYWORD = "keyword"
    MEANING = "meaning"
    HYBRID = "hybrid"


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    document_id: int
    document: str
    pdf_page: int
    section: str
    kind: ChunkKind
    text: str


def by_keyword(query: str) -> Select[int]:
    # Any word may match, and more matches rank higher. Requiring every word finds too little.
    words = func.replace(cast(func.plainto_tsquery("english", query), Text), "&", "|")
    parsed = func.to_tsquery("english", words)
    # Not ts_rank_cd: that rewards words standing close together, which suits phrases, not this.
    # 1: divide by the log of the length, so long tables don't win just by being long.
    rank = func.ts_rank(Chunk.tsv, parsed, 1)
    return select(Chunk.id).where(Chunk.tsv.bool_op("@@")(parsed)).order_by(rank.desc(), Chunk.id)


def by_meaning(vector: list[float]) -> Select[int]:
    return select(Chunk.id).order_by(Chunk.embedding.cosine_distance(vector), Chunk.id)


def fuse(rankings: list[list[int]]) -> list[int]:
    """Reciprocal rank fusion. Uses positions only, because the two scores aren't comparable."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (RRF_K + position)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))


async def search(
    db: AsyncSession,
    embedder: Embedder,
    query: str,
    *,
    document: str | None = None,
    top_k: int = 6,
    mode: SearchMode = SearchMode.HYBRID,
    include_charts: bool = False,
) -> list[Passage]:
    """The passages that best match a query. Text read from chart images is left out by default."""
    statements = []
    if mode != SearchMode.MEANING:
        statements.append(by_keyword(query))
    if mode != SearchMode.KEYWORD:
        statements.append(by_meaning(embedder.query(query)))

    rankings = []
    for statement in statements:
        limited = statement.limit(CANDIDATES)
        if document:
            limited = limited.join(Document, Document.id == Chunk.document_id).where(
                Document.slug == document
            )
        if not include_charts:
            limited = limited.where(Chunk.kind != ChunkKind.CHART_DERIVED)
        rankings.append(list(await db.scalars(limited)))

    best = fuse(rankings)[:top_k]
    rows = await db.execute(
        select(Chunk, Document.slug)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(best))
    )
    found = {
        chunk.id: Passage(
            chunk.id, chunk.document_id, slug, chunk.pdf_page, chunk.section, chunk.kind, chunk.text
        )
        for chunk, slug in rows
    }
    return [found[chunk_id] for chunk_id in best]
