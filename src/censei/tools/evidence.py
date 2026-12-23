"""Gives every source and code run a short reference, such as S3 or R1, that answers can cite."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.contracts import EvidenceKind
from censei.db.models import ChatSession, Evidence, Turn
from censei.tools.context import ToolContext


@dataclass(frozen=True)
class Source:
    document_id: int
    pdf_page: int
    snippet: str


class NotYourSessionError(Exception):
    """The conversation or turn doesn't belong to this user."""


async def add_sources(ctx: ToolContext, db: AsyncSession, sources: list[Source]) -> list[str]:
    """One reference per source, in the same order. A source seen before keeps its reference."""
    known = {
        Source(e.document_id or 0, e.pdf_page or 0, e.snippet): e.ref
        for e in await _evidence(ctx, db, EvidenceKind.SOURCE)
    }
    number = len(known)
    for source in sources:
        if source in known:
            continue
        number += 1
        known[source] = f"S{number}"
        db.add(
            Evidence(
                session_id=ctx.session_id,
                turn_id=ctx.turn_id,
                ref=known[source],
                kind=EvidenceKind.SOURCE,
                document_id=source.document_id,
                pdf_page=source.pdf_page,
                snippet=source.snippet,
                source_refs=[],
            )
        )
    return [known[source] for source in sources]


async def add_code_run(
    ctx: ToolContext, db: AsyncSession, output: str, source_refs: list[str]
) -> str:
    ref = f"R{len(await _evidence(ctx, db, EvidenceKind.CODE_RUN)) + 1}"
    db.add(
        Evidence(
            session_id=ctx.session_id,
            turn_id=ctx.turn_id,
            ref=ref,
            kind=EvidenceKind.CODE_RUN,
            snippet=output,
            source_refs=source_refs,
        )
    )
    return ref


async def unknown_refs(ctx: ToolContext, db: AsyncSession, refs: list[str]) -> list[str]:
    known = {e.ref for e in await _evidence(ctx, db, EvidenceKind.SOURCE)}
    return [ref for ref in refs if ref not in known]


async def _evidence(ctx: ToolContext, db: AsyncSession, kind: EvidenceKind) -> list[Evidence]:
    owned = await db.scalar(
        select(func.count())
        .select_from(Turn)
        .join(ChatSession, ChatSession.id == Turn.session_id)
        .where(
            Turn.id == ctx.turn_id,
            ChatSession.id == ctx.session_id,
            ChatSession.user_id == ctx.user_id,
        )
    )
    if not owned:
        raise NotYourSessionError
    found = await db.scalars(
        select(Evidence).where(Evidence.session_id == ctx.session_id, Evidence.kind == kind)
    )
    return list(found)
