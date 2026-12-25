"""query_facts: exact district and state figures. Never by similarity."""

from collections import defaultdict
from collections.abc import Sequence
from enum import StrEnum
from typing import Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from censei.contracts import CheckStatus, Residence, Sex
from censei.db.models import Document, Fact, SourceTable
from censei.ontology.model import MeasureDef, PlaceDef
from censei.ontology.names import Unknown, measure_names, place_names, state_names
from censei.tools.context import ToolContext, ToolInput, ToolResult
from censei.tools.evidence import Source, add_sources
from censei.workspace import to_csv

PREVIEW_ROWS = 60
MOST_ROWS = 1_000
# The tables print no 2001 counts, but they do print the change since then.
CHANGE_SINCE_2001 = {
    "population": "population_decadal_change",
    "sc_population": "sc_decadal_change",
    "st_population": "st_decadal_change",
}
ASK_THE_TEXT = "The text may still mention it: try search_docs before saying it isn't there."


class Sort(StrEnum):
    REPORT = "report"
    HIGHEST = "highest"
    LOWEST = "lowest"


class FactQuery(ToolInput):
    measures: list[str] = Field(
        min_length=1, max_length=8, description="What to look up, such as 'literacy rate'"
    )
    places: list[str] = Field(
        default_factory=list, max_length=60, description="Districts or states, by name"
    )
    districts_of: list[str] = Field(
        default_factory=list, description="States whose districts you all want"
    )
    years: list[int] = Field(default_factory=list, description="2001, 2011. Empty means all")
    residences: list[Residence] = Field(default_factory=lambda: [Residence.TOTAL], min_length=1)
    sexes: list[Sex] = Field(default_factory=lambda: [Sex.PERSONS], min_length=1)
    sort: Sort = Field(default=Sort.REPORT, description="Order of rows, by value")


class FactResult(ToolResult):
    dataset: str | None = None
    """Handle of the full result, for run_python."""
    row_count: int = 0
    rows: str = ""
    """CSV. `ref` is what an answer cites. Cut to the first rows if there are many."""
    notes: list[str] = Field(default_factory=list)


async def query_facts(ctx: ToolContext, query: FactQuery) -> FactResult:
    measures, places, problems = _resolve(ctx, query)
    if not measures or not places:
        return FactResult(problems=problems or ["Name places, or use districts_of for a state."])

    async with ctx.saving() as db:
        found = await _find(ctx, db, query, measures, places)
        problems += await _gaps(ctx, db, query, measures, places, found)
        if not found or len(found) > MOST_ROWS:
            if found:
                problems.append(f"{len(found)} rows is too many. Ask for fewer measures or places.")
            return FactResult(problems=problems)
        rows = await _rows_with_refs(ctx, db, found, measures, places)

    if query.sort != Sort.REPORT:
        rows.sort(key=lambda row: row["value"], reverse=query.sort == Sort.HIGHEST)
    notes = [_about(m) for m in measures.values()]
    printed_in = {
        f"Printed in the {slug} report, PDF page {table.pdf_page}: {_heading(table)}"
        for _, table, slug in found
    }
    notes += sorted(printed_in)
    if any(fact.check_status == CheckStatus.FAILED for fact, _, _ in found):
        notes.append(
            "Some values fail our arithmetic checks (check = failed). Say so if you use them."
        )
    if len(rows) > PREVIEW_ROWS:
        notes.append(
            f"Only the first {PREVIEW_ROWS} of {len(rows)} rows are shown. Use run_python."
        )
    return FactResult(
        problems=problems,
        dataset=ctx.workspace.add_dataset(rows),
        row_count=len(rows),
        rows=to_csv(rows[:PREVIEW_ROWS]),
        notes=notes,
    )


type Found = tuple[Fact, SourceTable, str]


def _resolve(
    ctx: ToolContext, query: FactQuery
) -> tuple[dict[str, MeasureDef], dict[str, PlaceDef], list[str]]:
    problems = []
    measures: dict[str, MeasureDef] = {}
    places: dict[str, PlaceDef] = {}
    for name in query.measures:
        measure = measure_names(ctx.ontology).find(name)
        if isinstance(measure, Unknown):
            problems.append(f"Measure {measure} {ASK_THE_TEXT}")
        else:
            measures[measure.id] = measure
    for name in query.places:
        place = place_names(ctx.ontology).find(name)
        if isinstance(place, Unknown):
            problems.append(f"Place {place} {ASK_THE_TEXT}")
        else:
            places[place.id] = place
    for name in query.districts_of:
        state = state_names(ctx.ontology).find(name)
        if isinstance(state, Unknown):
            problems.append(f"State {state}")
        else:
            places |= {p.id: p for p in ctx.ontology.places if p.state == state.id}
    return measures, places, problems


async def _find(
    ctx: ToolContext,
    db: AsyncSession,
    query: FactQuery,
    measures: dict[str, MeasureDef],
    places: dict[str, PlaceDef],
) -> list[Found]:
    statement = (
        select(Fact, SourceTable, Document.slug)
        .join(SourceTable, SourceTable.id == Fact.source_table_id)
        .join(Document, Document.id == SourceTable.document_id)
        .where(
            Fact.measure_id.in_(measures),
            Fact.place_id.in_(places),
            Fact.residence.in_(query.residences),
            Fact.sex.in_(query.sexes),
        )
        .order_by(SourceTable.document_id, SourceTable.pdf_page, Fact.row_index, Fact.column_index)
    )
    if query.years:
        statement = statement.where(Fact.year.in_(query.years))
    if ctx.document:
        statement = statement.where(Document.slug == ctx.document)
    # A few figures are printed in two tables. They agree (checked at loading), so keep the first.
    first: dict[tuple[object, ...], Found] = {}
    for fact, table, slug in await db.execute(statement):
        key = (fact.measure_id, fact.place_id, fact.sex, fact.residence, fact.year)
        first.setdefault(key, (fact, table, slug))
    return list(first.values())


async def _gaps(  # noqa: PLR0917
    ctx: ToolContext,
    db: AsyncSession,
    query: FactQuery,
    measures: dict[str, MeasureDef],
    places: dict[str, PlaceDef],
    found: list[Found],
) -> list[str]:
    """Says what was asked for but isn't in the reports, and what is there instead."""
    problems = []
    outside = {p.id: p.name for p in places.values() if ctx.document not in {None, p.id, p.state}}
    if outside:
        problems.append(
            f"This conversation is limited to the {ctx.document} report, which has no figures for "
            f"{', '.join(outside.values())}."
        )
    asked: dict[str, Sequence[object]] = {
        "year": query.years,
        "residence": query.residences,
        "sex": query.sexes,
    }
    for measure in measures.values():
        columns = select(Fact.year, Fact.residence, Fact.sex).where(Fact.measure_id == measure.id)
        available = [row._asdict() for row in await db.execute(columns.distinct())]
        lacking = []
        for part, wanted in asked.items():
            there = sorted({str(row[part]) for row in available})
            if missing := [str(value) for value in wanted if str(value) not in there]:
                lacking.append(
                    f"No {measure.name} for {part} {', '.join(missing)}. "
                    f"The reports have: {', '.join(there)}."
                )
                if part == "year" and (change := CHANGE_SINCE_2001.get(measure.id)):
                    lacking.append(f"For the change since 2001, look up {change}.")
                if part == "year" and any(p.state is None for p in places.values()):
                    lacking.append(
                        "The charts print state figures for earlier years: use search_docs with "
                        "include_charts."
                    )
        with_rows = {fact.place_id for fact, _, _ in found if fact.measure_id == measure.id}
        without = [p.name for p in places.values() if p.id not in with_rows | outside.keys()]
        if without and not lacking:
            lacking.append(f"No {measure.name} of that kind for {', '.join(without)}.")
        problems += lacking
    return problems


async def _rows_with_refs(
    ctx: ToolContext,
    db: AsyncSession,
    found: list[Found],
    measures: dict[str, MeasureDef],
    places: dict[str, PlaceDef],
) -> list[dict[str, Any]]:
    """One reference per printed row, quoting only the cells that were asked for."""
    cells: dict[tuple[int, int], list[str]] = defaultdict(list)
    tables: dict[int, SourceTable] = {}
    for fact, table, _ in found:
        tables[table.id] = table
        printed = table.rows[fact.row_index][fact.column_index]
        sex = "" if fact.sex == Sex.PERSONS else f", {fact.sex}"
        cells[table.id, fact.row_index].append(
            f"{measures[fact.measure_id].name} {fact.year}, {fact.residence}{sex}: {printed}"
        )
    sources = [
        Source(
            tables[table_id].document_id,
            tables[table_id].pdf_page,
            f"{_heading(tables[table_id])}. {tables[table_id].rows[row][1]}: {'; '.join(texts)}",
        )
        for (table_id, row), texts in cells.items()
    ]
    refs = dict(zip(cells, await add_sources(ctx, db, sources), strict=True))
    return [
        {
            "ref": refs[table.id, fact.row_index],
            "place": places[fact.place_id].name,
            "state": places[fact.place_id].state or fact.place_id,
            "measure": fact.measure_id,
            "year": fact.year,
            "residence": fact.residence.value,
            "sex": fact.sex.value,
            "value": fact.value,
        }
        | ({"check": "failed"} if fact.check_status == CheckStatus.FAILED else {})
        for fact, table, _ in found
    ]


def _heading(table: SourceTable) -> str:
    named = table.number and "statement" not in table.title.lower()
    return f"Statement {table.number}: {table.title}" if named else table.title


def _about(measure: MeasureDef) -> str:
    text = f"{measure.id} ({measure.unit}): {measure.definition}"
    if not measure.can_be_summed:
        text += " Never add up or average this across places."
    return text
