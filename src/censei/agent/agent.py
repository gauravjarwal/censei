"""The agent: its instructions, its tools, and the check every answer must pass."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelRetry, RunContext

from censei.contracts import AnswerStatus, Usage
from censei.db.models import Artifact, Evidence, owned
from censei.tools import explore, facts, memory, python, search
from censei.tools.context import ToolContext
from censei.verify import citations

ANSWER_RETRIES = 2
CENSUS_WORDS = re.compile(
    r"\b(?:litera\w+|population|sex ratio|gender ratio|decadal|densit\w+|scheduled|castes?|tribes?|"
    r"tribal|workers?|cultivators?|labourers?|households?|districts?|villages?|towns?|urban|rural|"
    r"india|inhabitants?|residents?|(?:people|persons|women|men|children)\s+(?:are|live|living|in)|"
    r"how many (?:people|persons|women|men|children))\b",
    re.I,
)
NOT_AN_ANSWER = (
    "That isn't an answer yet, and the user sees only this text. Call the tools you need now, "
    "then answer the question."
)
PLAN = re.compile(r"^\W*(let me|i'll|i will|i need to|first,? i)\b[^.\n]*[.:\u2026]*\s*$", re.I)
"""A lone sentence about what the model is going to do."""
NOT_STARTED = re.compile(
    r"^\W*i (?:still )?(?:need|have) to (?:search|look|check|find|read)\b"
    r"|\bi haven['\u2019]t (?:found|searched|looked|checked)\b[^.\n]*\byet\b",
    re.I,
)
ONLY_THREE = re.compile(
    r"\b(?:only|just)\b[^.\n]{0,40}\bthree\b|\b(?:other|all) states\b"
    r"|\b(?:across|all of|rest of|whole of) (?:the country|india)\b",
    re.I,
)
"""Says the reports stop at three states. Their text also quotes India and other states."""
SEARCH_FIRST = (
    "You haven't searched the text of the reports. Before saying something isn't there, call "
    "search_docs. For years before 2001, or a trend, set include_charts."
)
NOT_PRINTED = re.compile(
    r"\b(?:reports?|documents?|text|tables?)\s+(?:do|does)(?:n['\u2019]t| not)\s+(?:\w+ly\s+)?"
    r"(?:print|give|show|state|contain|include|publish)\b"
    r"|\bnot (?:\w+ly )?(?:printed|given|shown|published) (?:in|by|anywhere)\b",
    re.I,
)
SEARCH_THE_CHARTS = (
    "You say that the reports don't have something, but you haven't searched their charts, where "
    "many state figures are. Call search_docs with include_charts. If it isn't there either, say "
    "that you didn't find it. If you worked the figure out, just say how."
)
WHICH_ONE = "Which figure do you mean, and for which district or state?"
NOT_SHOWN = "The drafted answer was held back because no source backed it up."
PARTLY_SHOWN = "Part of this answer was removed because no source backed it up."
NOTHING_LEFT = (
    "I found related material, but I couldn't back up an answer with the text of the reports, "
    "so I'd rather not give one."
)


class Draft(BaseModel):
    """What the model writes. The citation check turns it into an answer."""

    status: AnswerStatus = Field(
        description="answered, partial (some of it is missing), refused (the reports don't have "
        "it), needs_clarification, or no_claim (a greeting, talk about this conversation, or code "
        "that has nothing to do with the census)"
    )
    text: str = Field(description="The answer in markdown, with a reference after each claim")
    artifacts: list[str] = Field(
        default_factory=list, description="Ids of the charts and tables to show, such as A1"
    )


@dataclass
class Deps:
    tools: ToolContext
    question: str
    """The user's own words. Numbers in them don't need a source."""
    check_citations: bool = True
    """Only an experiment turns this off, to measure what the check is worth."""
    asked_before: list[str] = field(default_factory=list)
    has_searched: bool = False
    has_searched_charts: bool = False
    spent: Usage = field(default_factory=Usage)
    """Kept up to date while the agent works, so that a turn that fails can report it too."""
    rejections: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def instructions(skills: Path) -> str:
    """The same text for every conversation, so that providers can cache it."""
    listed = "\n".join(
        f"- `{skill.name}`: {skill.description}" for skill in memory.load_skills(skills).values()
    )
    text = Path(__file__).with_name("instructions.md").read_text()
    return f"{text}\n# Skills\n\n{listed}\n"


def build_agent(skills: Path) -> Agent[Deps, Draft]:
    agent = Agent(
        deps_type=Deps,
        output_type=Draft,
        instructions=instructions(skills),
        retries={"tools": 2, "output": ANSWER_RETRIES},
    )

    @agent.tool
    async def query_facts(ctx: RunContext[Deps], query: facts.FactQuery) -> facts.FactResult:
        """Look up exact figures for districts and states. The only right source for a district
        figure. Takes everyday names for measures and places. Returns rows with references, and a
        dataset handle for run_python."""
        return await facts.query_facts(ctx.deps.tools, query)

    @agent.tool
    async def search_docs(ctx: RunContext[Deps], query: search.SearchQuery) -> search.SearchResult:
        """Search the text of the reports: definitions, explanations, highlights, footnotes and
        national figures. For a district's figures, use query_facts instead."""
        ctx.deps.has_searched = True
        ctx.deps.has_searched_charts |= query.include_charts
        return await search.search_docs(ctx.deps.tools, query)

    @agent.tool
    async def explore_ontology(
        ctx: RunContext[Deps], query: explore.ExploreQuery
    ) -> explore.ExploreResult:
        """Find how things relate: what a measure means and is made of, a state's districts, which
        district a new one was split from, or districts the reports describe in some way."""
        return await explore.explore_ontology(ctx.deps.tools, query)

    @agent.tool
    async def run_python(ctx: RunContext[Deps], request: python.RunPython) -> python.PythonResult:
        """Run Python on datasets from query_facts, to calculate, compare, count, draw a chart or
        build a table. No internet and no files. Each run starts empty."""
        return await python.run_python(ctx.deps.tools, request)

    @agent.tool
    async def read_skill(ctx: RunContext[Deps], request: memory.ReadSkill) -> memory.TextResult:
        """Read the steps for a kind of task."""
        return await memory.read_skill(ctx.deps.tools, request)

    @agent.tool
    async def read_workspace(
        ctx: RunContext[Deps], request: memory.ReadWorkspace
    ) -> memory.TextResult:
        """List or read this conversation's files: notes, history, datasets, code and results."""
        return await memory.read_workspace(ctx.deps.tools, request)

    @agent.tool
    async def save_note(ctx: RunContext[Deps], request: memory.SaveNote) -> memory.TextResult:
        """Remember something for later turns of this conversation."""
        return await memory.save_note(ctx.deps.tools, request)

    agent.output_validator(check_answer)
    return agent


async def check_answer(ctx: RunContext[Deps], draft: Draft) -> Draft:
    """Send a bad answer back. When there are no tries left, keep only what can be supported."""
    deps = ctx.deps
    if not deps.check_citations:
        return draft
    is_plan = draft.status == AnswerStatus.NO_CLAIM and (
        PLAN.match(draft.text) or NOT_STARTED.search(draft.text)
    )
    if is_plan or not draft.text.strip():
        if ctx.last_attempt:
            deps.warnings.append(NOT_SHOWN)
            return Draft(status=AnswerStatus.REFUSED, text=NOTHING_LEFT)
        deps.rejections.append(NOT_AN_ANSWER)
        raise ModelRetry(NOT_AN_ANSWER)
    says_missing = draft.status == AnswerStatus.REFUSED or (
        draft.status in {AnswerStatus.ANSWERED, AnswerStatus.PARTIAL}
        and ONLY_THREE.search(draft.text)
    )
    if says_missing and not deps.has_searched and not ctx.last_attempt:
        deps.rejections.append(SEARCH_FIRST)
        raise ModelRetry(SEARCH_FIRST)
    if NOT_PRINTED.search(draft.text) and not deps.has_searched_charts and not ctx.last_attempt:
        deps.rejections.append(SEARCH_THE_CHARTS)
        raise ModelRetry(SEARCH_THE_CHARTS)
    evidence, pages, artifacts = await _known(deps.tools)
    said = _said(deps, draft)
    problems = citations.check(draft.text, draft.status, evidence, deps.question, said, pages=pages)
    unknown = [a for a in draft.artifacts if a not in artifacts]
    if not problems and not unknown:
        return draft

    message = citations.explain(draft.text, problems) if problems else ""
    if unknown:
        message += f"\nThere is no artifact {', '.join(unknown)}. Known: {', '.join(artifacts)}."
    deps.rejections.append(message.strip())
    if not ctx.last_attempt:
        raise ModelRetry(message.strip())

    shown = [a for a in draft.artifacts if a in artifacts]
    if not problems:  # every line has its source, and only a chart or table it named is missing
        deps.warnings.append("A chart or table that this answer mentions wasn't made.")
        return draft.model_copy(update={"artifacts": shown})
    kept = citations.keep_supported(
        draft.text, draft.status, evidence, deps.question, said, pages=pages
    )
    return _last_resort(deps, draft, kept, shown)


def _last_resort(deps: Deps, draft: Draft, kept: str, shown: list[str]) -> Draft:
    """No tries left: what to say with only the lines that passed."""
    if draft.status == AnswerStatus.NEEDS_CLARIFICATION:
        left = Draft(status=draft.status, text=kept or WHICH_ONE)
    elif draft.status == AnswerStatus.NO_CLAIM and kept:
        left = Draft(status=draft.status, text=kept, artifacts=shown)
    elif citations.refs_in(kept) or shown:
        left = Draft(status=AnswerStatus.PARTIAL, text=kept, artifacts=shown)
    else:
        left = Draft(status=AnswerStatus.REFUSED, text=NOTHING_LEFT)
    deps.warnings.append(NOT_SHOWN if left.text in {WHICH_ONE, NOTHING_LEFT} else PARTLY_SHOWN)
    return left


def _said(deps: Deps, draft: Draft) -> str:
    """What a reply without claims may take numbers from: the user's words, and the output of code
    that has nothing to do with the census. The model writes that code and its own notes, so
    neither can vouch for a census figure."""
    if draft.status != AnswerStatus.NO_CLAIM:
        return ""
    talk = f"{deps.question} {draft.text}"
    places = (name for p in deps.tools.ontology.places for name in (p.name, *p.aliases))
    # Whole words only: "MP" is also inside "import" and "example".
    named = re.compile(rf"\b(?:{'|'.join(map(re.escape, places))})\b", re.I)
    about_census = CENSUS_WORDS.search(talk) or named.search(talk)
    runs = [] if about_census else [deps.tools.workspace.code_runs()]
    return "\n".join([*deps.asked_before, *runs])


async def _known(tools: ToolContext) -> tuple[dict[str, str], dict[str, int], list[str]]:
    """What each reference says, the PDF page it is on, and the charts and tables so far."""
    async with tools.sessions() as db:
        evidence = list(await db.scalars(owned(Evidence, tools.user_id, tools.session_id)))
        artifacts = await db.scalars(owned(Artifact, tools.user_id, tools.session_id))
        return (
            {e.ref: e.snippet for e in evidence},
            {e.ref: e.pdf_page for e in evidence if e.pdf_page is not None},
            [artifact_id(a.path) for a in artifacts],
        )


def artifact_id(path: str) -> str:
    """`artifacts/A1/chart.json` is known as A1."""
    match = re.match(r"artifacts/(A\d+)/", path)
    if not match:
        raise ValueError(f"unexpected artifact path: {path}")
    return match.group(1)
