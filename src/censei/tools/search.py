"""search_docs: passages of text, for definitions, explanations and summaries."""

from pydantic import BaseModel, Field

from censei.contracts import ChunkKind
from censei.ontology.names import Unknown, state_names
from censei.retrieval.search import search
from censei.tools.context import ToolContext, ToolInput, ToolResult
from censei.tools.evidence import Source, add_sources


class SearchQuery(ToolInput):
    query: str = Field(min_length=1, max_length=500, description="What to look for, in plain words")
    report: str | None = Field(
        default=None, description="Karnataka, Madhya Pradesh or Odisha. Empty means all"
    )
    top_k: int = Field(default=6, ge=1, le=12)
    include_charts: bool = Field(
        default=False,
        description="Also search text read from chart and map images. It contains mistakes",
    )


class FoundPassage(BaseModel):
    ref: str
    report: str
    page: int
    section: str
    text: str
    warning: str | None = None


class SearchResult(ToolResult):
    passages: list[FoundPassage] = Field(default_factory=list)


async def search_docs(ctx: ToolContext, query: SearchQuery) -> SearchResult:
    report = ctx.document
    if query.report:
        state = state_names(ctx.ontology).find(query.report)
        if isinstance(state, Unknown):
            return SearchResult(problems=[f"Report {state}"])
        if ctx.document not in {None, state.id}:
            return SearchResult(problems=[f"This conversation is limited to {ctx.document}."])
        report = state.id

    async with ctx.saving() as db:
        found = await search(
            db, ctx.embedder, query.query,
            document=report, top_k=query.top_k, include_charts=query.include_charts,
        )  # fmt: skip
        refs = await add_sources(
            ctx, db, [Source(p.document_id, p.pdf_page, p.text) for p in found]
        )
    if not found:
        return SearchResult(problems=["Nothing matched. Try the words the report would use."])
    return SearchResult(
        passages=[
            FoundPassage(
                ref=ref,
                report=p.document,
                page=p.pdf_page,
                section=p.section,
                text=p.text,
                warning="Read from an image. Check it against query_facts before using a number."
                if p.kind == ChunkKind.CHART_DERIVED
                else None,
            )
            for ref, p in zip(refs, found, strict=True)
        ]
    )
