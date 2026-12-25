"""explore_ontology: what a measure means, what it is made of, and how places relate."""

from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from censei.contracts import RelationKind
from censei.db.models import Document, Relation
from censei.ontology.model import MeasureDef, PlaceDef
from censei.ontology.names import Unknown, measure_names, place_names, plain
from censei.tools.context import ToolContext, ToolInput, ToolResult
from censei.tools.evidence import Source, add_sources


class ExploreQuery(ToolInput):
    name: str = Field(
        min_length=1,
        max_length=100,
        description="A measure, a place, or a description such as 'coastal'. "
        "'measures' lists everything that can be looked up",
    )


class RelatedFact(BaseModel):
    ref: str
    text: str
    page: int


class ExploreResult(ToolResult):
    about: str = ""
    items: list[str] = Field(default_factory=list)
    """Districts of a state, or the list of measures."""
    relations: list[RelatedFact] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


async def explore_ontology(ctx: ToolContext, query: ExploreQuery) -> ExploreResult:
    if plain(query.name) == "measures":
        return ExploreResult(
            about="Everything query_facts can look up, for each district and state.",
            items=[f"{m.id}: {m.name} ({m.unit})" for m in ctx.ontology.measures],
        )
    measure = measure_names(ctx.ontology).find(query.name)
    place = place_names(ctx.ontology).find(query.name)
    if isinstance(measure, MeasureDef):
        result = _about_measure(measure)
        result.relations = await _relations(ctx, measure.id)
        return result
    if isinstance(place, PlaceDef):
        result = _about_place(ctx, place)
        result.relations = await _relations(ctx, place.id)
        return result

    if relations := await _relations(ctx, query.name):
        return ExploreResult(
            about=f"What the reports describe as '{query.name}'",
            relations=relations,
            notes=["Only what the reports happen to mention, so this may be incomplete."],
        )
    return ExploreResult(problems=[str(Unknown(query.name, measure.similar + place.similar))])


def _about_measure(measure: MeasureDef) -> ExploreResult:
    notes = ["To cite the definition, find it with search_docs."]
    if not measure.can_be_summed:
        notes.append("Never add up or average this across places.")
    about = f"{measure.name} ({measure.unit}), id {measure.id}. {measure.definition}"
    if measure.formula:
        f = measure.formula
        about += f" Formula: {f.numerator} / {f.denominator} * {f.scale}."
    return ExploreResult(about=about, notes=notes)


def _about_place(ctx: ToolContext, place: PlaceDef) -> ExploreResult:
    districts = [p.name for p in ctx.ontology.places if p.state == place.id]
    where = (
        f"a district of {place.state}"
        if place.state
        else f"a state with {len(districts)} districts"
    )
    also = f" Also known as {', '.join(place.aliases)}." if place.aliases else ""
    return ExploreResult(about=f"{place.name} is {where}.{also}", items=districts)


async def _relations(ctx: ToolContext, wanted: str) -> list[RelatedFact]:
    async with ctx.saving() as db:
        described = Relation.kind == RelationKind.DESCRIBED_AS
        statement = (
            select(Relation)
            .where(
                or_(
                    Relation.subject == wanted,
                    Relation.object == wanted,
                    described & Relation.object.icontains(wanted, autoescape=True),
                )
            )
            .order_by(Relation.id)
        )
        if ctx.document:
            statement = statement.join(Document, Document.id == Relation.document_id).where(
                Document.slug == ctx.document
            )
        found = list(await db.scalars(statement))
        refs = await add_sources(
            ctx, db, [Source(r.document_id, r.pdf_page, r.snippet) for r in found]
        )
    return [
        RelatedFact(
            ref=ref,
            text=f"{r.subject} {r.kind.value.replace('_', ' ')} {r.object}",
            page=r.pdf_page,
        )
        for ref, r in zip(refs, found, strict=True)
    ]
