"""Hybrid search: by keyword and by meaning, merged by rank, then reranked by a second model."""

import asyncio
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import ColumnElement, Select, Text, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.contracts import ChunkKind
from censei.db.models import Chunk, Document
from censei.retrieval.embeddings import Embedder

CANDIDATES = 20
IS_TEXT = Chunk.kind != ChunkKind.CHART_DERIVED
# Titles alone, and maps that only say which colour means what, hold no figures. Tables have rows.
IS_CHART = and_(Chunk.kind == ChunkKind.CHART_DERIVED, Chunk.text.contains("|"))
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
    """The passages that best match a query. Text read from chart images is left out by default.

    When it is asked for, it gets half of the places. Ranked together, the short titles of 600
    charts and the longer passages push out the few that hold the figures.
    """
    statements = [] if mode == SearchMode.MEANING else [by_keyword(query)]
    if mode != SearchMode.KEYWORD:
        statements.append(by_meaning(embedder.query(query)))
    from_charts = max(top_k // 2, 1) if include_charts else 0
    charts = await _best(db, statements, IS_CHART, document, from_charts)
    wanted = top_k - len(charts)
    if mode == SearchMode.HYBRID:
        candidates = await _best(db, statements, IS_TEXT, document, max(CANDIDATES, wanted))
        texts = (await rerank(db, embedder, query, candidates))[:wanted]
    else:
        texts = await _best(db, statements, IS_TEXT, document, wanted)
    best = charts + texts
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


async def rerank(
    db: AsyncSession, embedder: Embedder, query: str, chunk_ids: list[int]
) -> list[int]:
    """The same passages, best first. Equally good ones keep their order."""
    if not chunk_ids:
        return []
    rows = await db.execute(
        select(Chunk.id, Chunk.section, Chunk.text).where(Chunk.id.in_(chunk_ids))
    )
    texts = {chunk_id: f"{section}\n{text}" for chunk_id, section, text in rows}
    # In a thread: it takes a few tenths of a second, and other users' answers must not wait.
    rates = await asyncio.to_thread(embedder.rate, query, [texts[i] for i in chunk_ids])
    rated = dict(zip(chunk_ids, rates, strict=True))
    return sorted(chunk_ids, key=lambda chunk_id: -rated[chunk_id])


async def _best(
    db: AsyncSession,
    statements: list[Select[int]],
    of_kind: ColumnElement[bool],
    document: str | None,
    count: int,
) -> list[int]:
    """Ids of the best passages of one kind, by all the rankings together."""
    if not count:
        return []
    rankings = []
    for statement in statements:
        limited = statement.where(of_kind).limit(CANDIDATES)
        if document:
            limited = limited.join(Document, Document.id == Chunk.document_id).where(
                Document.slug == document
            )
        rankings.append(list(await db.scalars(limited)))
    return fuse(rankings)[:count]
