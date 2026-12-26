"""Loads the ontology and the reports into the database.

python -m censei.ingest.load           load whatever isn't loaded yet
python -m censei.ingest.load --rebuild also recompute and save the cached vectors
"""

import argparse
import asyncio
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import delete, insert, select, text
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncSession

from censei.config import get_settings
from censei.contracts import CheckStatus, DocumentStatus
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import (
    Chunk,
    Document,
    Fact,
    Measure,
    Page,
    Place,
    Relation,
    SourceTable,
)
from censei.ingest.checks import check
from censei.ingest.markdown import clean, load_sources
from censei.ingest.report import Report, read_report
from censei.ontology.model import MeasureDef, Ontology, load_ontology
from censei.retrieval.embeddings import CachedVectors, Embedder

log = structlog.get_logger()

READERS = sorted(Path(__file__).parent.glob("*.py"))
LOAD_LOCK = 20_110_301
"""Any fixed number. Makes a second loader wait instead of loading the same thing twice."""


@dataclass(frozen=True)
class LoadedDocument:
    slug: str
    facts: int
    chunks: int
    failed_checks: int


def formula_text(measure: MeasureDef, ontology: Ontology) -> str | None:
    if not (formula := measure.formula):
        return None
    top, bottom = (ontology.measure_by_id[m].name for m in (formula.numerator, formula.denominator))
    return f"{top} / {bottom} * {formula.scale}"


async def load_vocabulary(db: AsyncSession, ontology: Ontology) -> None:
    for measure in ontology.measures:
        await db.merge(
            Measure(
                **measure.model_dump(exclude={"formula"}), formula=formula_text(measure, ontology)
            )
        )
    for place in ontology.places:
        await db.merge(
            Place(**place.model_dump(exclude={"state"}), state_id=place.state),
        )
        if place.state is None:
            await db.flush()  # states first: districts point to them
    await db.flush()


def find_page(report: Report, quote: str) -> int:
    """The page that contains a quote. Ignores formatting, not wording."""
    wanted = re.sub(r"\W+", " ", clean(quote)).lower()
    for page, content in report.pages.items():
        if wanted in re.sub(r"\W+", " ", clean(content)).lower():
            return page
    raise ValueError(f"{report.source.slug}: no page contains the quote {quote!r}")


async def replace_document(db: AsyncSession, report: Report, sha256: str) -> int:
    """Clear a report's old content, but keep the document and its pages.

    Saved citations and conversations point to them, and must survive a reload.
    """
    source = report.source
    details = {
        "title": source.title,
        "state": source.state,
        "sha256": sha256,
        "page_count": source.page_count,
        "status": DocumentStatus.READY,
    }
    document_id = (
        await db.scalars(
            upsert(Document)
            .values(slug=source.slug, **details)
            .on_conflict_do_update(index_elements=["slug"], set_=details)
            .returning(Document.id)
        )
    ).one()
    for old in (SourceTable, Chunk, Relation):
        await db.execute(delete(old).where(old.document_id == document_id))

    pages = upsert(Page)
    await db.execute(
        pages.on_conflict_do_update(
            index_elements=["document_id", "pdf_page"],
            set_={"text": pages.excluded.text, "has_text_layer": pages.excluded.has_text_layer},
        ),
        [
            {
                "document_id": document_id,
                "pdf_page": page,
                "text": report.pages.get(page, ""),
                "has_text_layer": source.has_text_layer(page),
            }
            for page in range(1, source.page_count + 1)
        ],
    )
    return document_id


async def load_report(
    db: AsyncSession, report: Report, ontology: Ontology, vectors: list[list[float]], sha256: str
) -> LoadedDocument:
    source = report.source
    problems = check(report.values, ontology)
    for problem in problems:
        log.warning("check_failed", document=source.slug, problem=problem)

    document_id = await replace_document(db, report, sha256)
    here: dict[str, Any] = {"document_id": document_id}
    table_ids = (
        await db.scalars(
            insert(SourceTable).returning(SourceTable.id, sort_by_parameter_order=True),
            [
                here
                | {
                    "pdf_page": t.page,
                    "number": t.number,
                    "title": t.title,
                    "is_chart_derived": t.is_chart_derived,
                    "columns": t.columns,
                    "rows": t.rows,
                }
                for t in report.tables
            ],
        )
    ).all()
    await db.execute(
        insert(Fact),
        [
            {
                "source_table_id": table_ids[v.table],
                "row_index": v.row_index,
                "column_index": v.column_index,
                "measure_id": v.column.measure,
                "place_id": v.place,
                "sex": v.column.sex,
                "residence": v.column.residence,
                "year": v.column.year,
                "value": v.number,
                "check_status": v.status,
            }
            for v in report.values
        ],
    )
    await db.execute(
        insert(Chunk),
        [
            here
            | {
                "pdf_page": c.page,
                "section": c.section,
                "kind": c.kind,
                "text": c.text,
                "embedding": vector,
            }
            for c, vector in zip(report.chunks, vectors, strict=True)
        ],
    )
    db.add_all(
        Relation(
            kind=r.kind,
            subject=r.subject,
            object=r.object,
            document_id=document_id,
            pdf_page=find_page(report, r.quote),
            snippet=r.quote,
        )
        for r in ontology.relations
        if r.document == source.slug
    )
    await db.flush()
    failed = sum(v.status == CheckStatus.FAILED for v in report.values)
    return LoadedDocument(source.slug, len(report.values), len(report.chunks), failed)


async def load_all(
    db: AsyncSession, data: Path, embedder: Embedder, rebuild: bool = False
) -> list[LoadedDocument]:
    """Load every report that is new or has changed, in one transaction."""
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOAD_LOCK})
    ontology_file = data / "ontology.yaml"
    ontology = load_ontology(ontology_file)
    cache = CachedVectors(data / "embeddings.npz")
    loaded, all_texts = [], []

    await load_vocabulary(db, ontology)
    for source in load_sources(data / "documents.yaml"):
        content = (data / "markdown" / f"{source.slug}.md").read_bytes()
        # The ontology and our own code decide how a report is read, so changing either one means
        # loading again. Otherwise an upgrade would keep what the old version stored.
        reader = b"".join(file.read_bytes() for file in READERS)
        sha256 = hashlib.sha256(content + ontology_file.read_bytes() + reader).hexdigest()
        current = await db.scalar(select(Document.sha256).where(Document.slug == source.slug))
        if current == sha256 and not rebuild:
            continue
        report = read_report(content.decode(), source, ontology)
        texts = [f"{c.section}\n{c.text}" for c in report.chunks]
        all_texts += texts
        result = await load_report(db, report, ontology, cache.get(texts, embedder), sha256)
        log.info("document_loaded", **vars(result))
        loaded.append(result)
    if rebuild:
        cache.save(all_texts)
    await db.commit()
    return loaded


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    engine = create_engine(settings.database_url)
    async with create_session_factory(engine)() as db:
        loaded = await load_all(db, settings.data_dir, Embedder(settings.model_dir), args.rebuild)
    await engine.dispose()
    log.info("load_finished", loaded=len(loaded))


if __name__ == "__main__":
    asyncio.run(main())
