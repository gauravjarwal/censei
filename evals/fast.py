"""Checks ingestion and search against the golden set. Needs the database, but no LLM or API key.

make eval-fast                                  run and compare with the baseline
python -m evals.fast --save-baseline            run and make this the new baseline
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.config import get_settings
from censei.contracts import CheckStatus
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import Document, Fact, Page, SourceTable
from censei.retrieval.embeddings import Embedder
from censei.retrieval.search import Passage, SearchMode, search
from evals.golden import (
    VERSION,
    Evidence,
    chart_searches,
    plain,
    questions,
    search_questions,
)

HERE = Path(__file__).parent
BASELINE = HERE / "baseline.json"
TOP_K = 5
TARGETS = {"facts_correct": 1.0, "quotes_on_page": 1.0, "failed_checks": 0}
RECALL_TARGET = 0.90


async def check_facts(db: AsyncSession) -> tuple[float, list[str]]:
    """Each golden cell must be loaded with the same value, from the same PDF page."""
    wanted = [(q.id, fact) for q in questions() for fact in q.facts]
    misses = []
    for question, fact in wanted:
        rows = await db.execute(
            select(Fact.value, SourceTable.pdf_page)
            .join(SourceTable, SourceTable.id == Fact.source_table_id)
            .where(
                Fact.place_id == fact.place,
                Fact.measure_id == fact.measure,
                Fact.year == fact.year,
                Fact.residence == fact.residence,
                Fact.sex == fact.sex,
            )
        )
        found = [(value, page) for value, page in rows]
        if (fact.value, fact.page) not in found:
            misses.append(f"{question}: {fact.place} {fact.measure} {fact.year}, found {found}")
    return 1 - len(misses) / len(wanted), misses


async def check_quotes(db: AsyncSession) -> tuple[float, list[str]]:
    """Each golden quote must be on the PDF page it was read from."""
    wanted: list[tuple[str, Evidence]] = [(q.id, e) for q in questions() for e in q.evidence]
    wanted += [(q.id, e) for q in search_questions() for e in q.evidence]
    misses = []
    for question, quote in wanted:
        page = await db.scalar(
            select(Page.text)
            .join(Document, Document.id == Page.document_id)
            .where(Document.slug == quote.document, Page.pdf_page == quote.page)
        )
        if plain(quote.phrase) not in plain(page or ""):
            misses.append(f"{question}: {quote.document} p{quote.page}, {quote.phrase!r}")
    return 1 - len(misses) / len(wanted), misses


async def check_search(
    db: AsyncSession, embedder: Embedder, mode: SearchMode
) -> tuple[dict[str, float], list[str]]:
    """Share of questions with a right passage in the top 5."""
    hits: dict[str, list[bool]] = {"dev": [], "test": []}
    misses = []
    for question in search_questions():
        found = await search(db, embedder, question.query, mode=mode, top_k=TOP_K)
        hit = is_hit(found, question.evidence)
        hits[question.split].append(hit)
        if not hit:
            misses.append(f"{question.id} ({question.split}): {question.query}")
    return {split: round(sum(h) / len(h), 3) for split, h in hits.items()}, misses


def is_hit(found: list[Passage], evidence: list[Evidence]) -> bool:
    return any(
        p.document == e.document and p.pdf_page == e.page and plain(e.phrase) in plain(p.text)
        for p in found
        for e in evidence
    )


async def check_charts(db: AsyncSession, embedder: Embedder) -> tuple[float, list[str]]:
    """Like `check_search`, the way the agent searches: six passages, charts included."""
    asked = chart_searches()
    misses = []
    for item in asked:
        found = await search(
            db, embedder, item.query, document=item.document, include_charts=item.include_charts
        )
        if not is_hit(found, item.evidence):
            misses.append(f"{item.id} (dev): {item.query}")
    return round(1 - len(misses) / len(asked), 3), misses


async def run() -> tuple[dict[str, Any], dict[str, list[str]]]:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    embedder = Embedder(settings.model_dir)
    async with create_session_factory(engine)() as db:
        facts, fact_misses = await check_facts(db)
        quotes, quote_misses = await check_quotes(db)
        failed = await db.scalar(
            select(func.count()).where(Fact.check_status == CheckStatus.FAILED)
        )
        searches = {mode: await check_search(db, embedder, mode) for mode in SearchMode}
        charts, chart_misses = await check_charts(db, embedder)
    await engine.dispose()
    metrics = {
        "facts_correct": facts,
        "quotes_on_page": quotes,
        "failed_checks": failed or 0,
        "recall_at_5": {str(mode): recall for mode, (recall, _) in searches.items()},
        "chart_recall_at_6": charts,
    }
    misses = {"facts": fact_misses, "quotes": quote_misses, "charts": chart_misses}
    misses |= {f"search_{mode}": missed for mode, (_, missed) in searches.items()}
    return metrics, misses


def problems(metrics: dict[str, Any]) -> list[str]:
    found = [
        f"{name} is {metrics[name]}, expected {target}"
        for name, target in TARGETS.items()
        if metrics[name] != target
    ]
    # Only dev decides pass or fail, so that test stays an honest report.
    recall = metrics["recall_at_5"]["hybrid"]["dev"]
    if recall < RECALL_TARGET:
        found.append(f"hybrid recall@5 on dev is {recall}, expected at least {RECALL_TARGET}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-baseline", action="store_true")
    args = parser.parse_args()
    metrics, misses = asyncio.run(run())
    result = {"golden": VERSION, "metrics": metrics, "misses": misses}

    now = datetime.now(UTC)
    folder = HERE / "runs"
    folder.mkdir(exist_ok=True)
    (folder / f"{now:%Y%m%d-%H%M%S}-fast.json").write_text(json.dumps(result, indent=2) + "\n")

    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    print(
        json.dumps({"now": metrics, "baseline": baseline.get("fast", {}).get("metrics")}, indent=2)
    )
    for name, missed in misses.items():
        for miss in missed:
            # Test misses are saved but not shown, so nobody tunes on them by accident.
            if "(test)" not in miss:
                print(f"  missed [{name}] {miss}")
    if args.save_baseline:
        BASELINE.write_text(json.dumps(baseline | {"fast": result}, indent=2) + "\n")
    failures = problems(metrics)
    for failure in failures:
        print(f"FAILED: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
