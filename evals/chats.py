"""Checks real chats after they happened: what people asked in the app, not the golden set.

    python -m evals.chats --since 2026-12-27T13:25             code checks only, free
    python -m evals.chats --since 2026-12-27T13:25 --judge     also the LLM judge, $0.003 a line

There are no expected answers here, so this can't say that an answer is right. It says if each quote
is on its page, if the citation check still passes, what was held back, and, with the judge, if each
cited line says what its source says. Results hold what users wrote, so they stay out of git.
"""

import argparse
import asyncio
import json
import statistics
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.chat import steps_of
from censei.config import get_settings
from censei.contracts import Answer, AnswerStatus, EvidenceKind, Role, StepKind, TurnStatus
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import ChatSession, Document, Message, Page, Turn
from censei.verify.citations import check, refs_in
from evals.judge import judge, relevancy
from evals.judge.claims import claims_of
from evals.live import Pages, on_page

EARLIER = 3_000
"""Characters of the conversation that the relevancy judge sees."""
FOLDER = Path(__file__).parent / "private"


async def turns_since(db: AsyncSession, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """Every finished question in chats started in that time, in the order it was asked."""
    found = await db.execute(select(Document.slug, Page).join(Page))
    pages: Pages = {(slug, page.pdf_page): page.text for slug, page in found}
    rows = await db.execute(
        select(ChatSession, Turn)
        .join(Turn)
        .where(ChatSession.created_at.between(since, until), Turn.status != TurnStatus.RUNNING)
        .order_by(ChatSession.created_at, Turn.number)
    )
    chats: dict[Any, int] = {}
    said: dict[Any, str] = {}
    records = []
    for session, turn in rows.all():
        chat = chats.setdefault(session.id, len(chats) + 1)
        messages = {
            m.role: m for m in await db.scalars(select(Message).where(Message.turn_id == turn.id))
        }
        reply = messages.get(Role.ASSISTANT)
        answer = Answer.model_validate(reply.answer) if reply else None
        steps = await steps_of(db, turn.id)
        asked = messages[Role.USER].content
        before = said.get(session.id, "")
        said[session.id] = f"{before}\nUser: {asked}\nApp: {answer.text if answer else ''}"[
            -EARLIER:
        ]
        records.append(
            {"id": f"{chat}-{turn.number}", "repeat": 0, "split": "chats", "session": session.id}
            | {"question": asked, "before": before, "outcome": turn.status.value}
            | {"seconds": (turn.latency_ms or 0) / 1000, "cost_usd": float(turn.cost_usd or 0)}
            | {"tools": [s.name for s in steps if s.kind == StepKind.TOOL_CALL]}
            | {"sent_back": [s.detail["message"] for s in steps if s.kind == StepKind.REJECTED]}
            | (checked(asked, answer, pages) if answer else {})
        )
    return records


def checked(question: str, answer: Answer, pages: Pages) -> dict[str, Any]:
    """What code alone can say about one answer."""
    sources = [c for c in answer.citations if c.kind == EvidenceKind.SOURCE]
    snippets = {c.ref: c.snippet for c in answer.citations}
    numbers = {c.ref: c.page for c in answer.citations if c.page is not None}
    problems = (
        []  # it may lean on the conversation, which isn't looked at here
        if answer.status == AnswerStatus.NO_CLAIM
        else check(answer.text, answer.status, snippets, question, pages=numbers)
    )
    return {
        "status": answer.status.value,
        "text": answer.text,
        "warnings": answer.warnings,
        "artifacts": [a.kind.value for a in answer.artifacts],
        "check_problems": [p.message for p in problems],
        "quotes_not_on_page": [
            f"{c.ref} {c.document} p{c.page}"
            for c in sources
            if not on_page(c, pages[c.document or "", c.page or 0])
        ],
        "evidence": [
            {"ref": c.ref, "document": c.document, "page": c.page, "text": c.snippet}
            for c in answer.citations
            if c.ref in refs_in(answer.text)
        ],
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    seconds = sorted(r["seconds"] for r in records)
    return {
        "chats": len({r["session"] for r in records}),
        "questions": len(records),
        "outcome": Counter(r["outcome"] for r in records),
        "status": Counter(r["status"] for r in records if "status" in r),
        "answers_the_check_rejects": [r["id"] for r in records if r.get("check_problems")],
        "answers_with_a_quote_not_on_its_page": [
            r["id"] for r in records if r.get("quotes_not_on_page")
        ],
        "sent_back_at_least_once": sum(bool(r["sent_back"]) for r in records),
        "answers_with_a_warning": [r["id"] for r in records if r.get("warnings")],
        "cost_usd": round(sum(r["cost_usd"] for r in records), 4),
        "seconds": {
            "p50": statistics.median(seconds),
            "p95": seconds[int(0.95 * (len(seconds) - 1))],
        },
        "lines_to_judge": sum(len(claims_of(r)) for r in records if r.get("evidence")),
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    engine = create_engine(get_settings().database_url)
    try:
        async with create_session_factory(engine)() as db:
            records = await turns_since(db, args.since, args.until)
    finally:
        await engine.dispose()
    if not records:
        raise SystemExit("No finished questions in that time.")
    result: dict[str, Any] = {"since": args.since, "summary": summarize(records)}
    if args.judge:
        result["judge"] = await judge.run(records, judge.MODEL)
        result["relevancy"] = await relevancy.run(records, judge.MODEL)
    return result | {"records": records}


def moment(text: str) -> datetime:
    """UTC unless it says otherwise."""
    found = datetime.fromisoformat(text)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=moment, required=True, help="UTC, for chats started then")
    parser.add_argument("--until", type=moment, default=datetime.now(UTC))
    parser.add_argument("--judge", action="store_true", help="costs money")
    result = asyncio.run(run(parser.parse_args()))
    FOLDER.mkdir(exist_ok=True)
    path = FOLDER / f"{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "records"}, indent=1, default=str))
    print(f"\nSaved {path.relative_to(FOLDER.parents[1])}")


if __name__ == "__main__":
    main()
