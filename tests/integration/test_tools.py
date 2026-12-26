"""The agent's tools, on the real reports in a real database."""

import asyncio
import csv
import io
import json
import re
import uuid

import pytest
from evals.golden import chart_searches
from sqlalchemy import select

from censei.contracts import CheckStatus, EvidenceKind, TurnStatus
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import Artifact, ChatSession, Evidence, Fact, Page, Turn, User
from censei.ingest.markdown import clean
from censei.ontology.model import load_ontology
from censei.sandbox.contract import RunArtifact, RunResult, RunStatus
from censei.tools.context import ToolContext
from censei.tools.evidence import NotYourSessionError
from censei.tools.explore import ExploreQuery, explore_ontology
from censei.tools.facts import ASK_THE_TEXT, FactQuery, query_facts
from censei.tools.memory import (
    ReadSkill,
    ReadWorkspace,
    SaveNote,
    read_skill,
    read_workspace,
    save_note,
)
from censei.tools.python import RunPython, run_python
from censei.tools.search import SearchQuery, search_docs
from censei.workspace import Workspace, to_csv
from tests.fakes import DATA, FakeSandbox, NoModel

pytestmark = pytest.mark.docker


@pytest.fixture
async def factory(reports_db):
    engine = create_engine(reports_db)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def ctx(factory, tmp_path):
    user = User(id=uuid.uuid4(), email=f"{uuid.uuid4()}@example.com", password_hash="x")
    async with factory.begin() as db:
        db.add(user)
        await db.flush()
        chat = ChatSession(user_id=user.id, title="Test")
        db.add(chat)
        await db.flush()
        turn = Turn(session_id=chat.id, number=1, status=TurnStatus.RUNNING, idempotency_key="k")
        db.add(turn)
    yield ToolContext(
        sessions=factory,
        user_id=user.id,
        session_id=chat.id,
        turn_id=turn.id,
        workspace=Workspace(tmp_path / "workspace", chat.id),
        ontology=load_ontology(DATA / "ontology.yaml"),
        embedder=NoModel(DATA),
        sandbox=FakeSandbox(),
        skills=tmp_path / "skills",
    )
    async with factory.begin() as db:
        await db.delete(await db.get(User, user.id))


async def saved(ctx, kind=EvidenceKind.SOURCE) -> dict[str, Evidence]:
    async with ctx.sessions() as db:
        query = select(Evidence).where(Evidence.session_id == ctx.session_id, Evidence.kind == kind)
        return {e.ref: e for e in await db.scalars(query)}


def rows(result) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.rows)))


# --- query_facts


@pytest.mark.req("R15")
async def test_a_figure_comes_with_its_page_and_the_printed_row(ctx):
    result = await query_facts(
        ctx, FactQuery(measures=["literacy"], places=["Yadgir"], years=[2011])
    )
    [row] = rows(result)
    assert (row["place"], row["value"], result.problems) == ("Yadgir", "51.83", [])
    source = (await saved(ctx))[row["ref"]]
    assert source.pdf_page == 50
    assert "Yadgir" in source.snippet
    assert "51.83" in source.snippet


async def test_everyday_names_find_the_reports_names(ctx):
    query = FactQuery(measures=["gender ratio"], places=["Bengaluru", "Orissa"], years=[2011])
    assert {r["place"]: r["value"] for r in rows(await query_facts(ctx, query))} == {
        "Bangalore": "916",
        "Odisha": "979",
    }


async def test_all_districts_of_a_state_can_be_ranked(ctx):
    query = FactQuery(
        measures=["sex ratio"], districts_of=["Karnataka"], years=[2011], sort="highest"
    )
    result = await query_facts(ctx, query)
    assert result.row_count == 30
    assert rows(result)[0]["place"] == "Udupi"
    assert "Never add up or average" in result.notes[0]


async def test_a_district_s_source_shows_its_rank_among_all_the_others(ctx):
    query = FactQuery(measures=["sex ratio"], districts_of=["Karnataka"], years=[2011])
    refs = {r["place"]: r["ref"] for r in rows(await query_facts(ctx, query))}
    sources = await saved(ctx)
    ours = "Our ranking of all districts of Karnataka: {} for Sex ratio 2011, total"
    assert sources[refs["Udupi"]].snippet.endswith(ours.format("highest"))
    assert sources[refs["Dakshina Kannada"]].snippet.endswith(ours.format("2nd highest"))
    assert sources[refs["Bangalore"]].snippet.endswith(ours.format("lowest"))


async def test_no_rank_is_given_when_some_districts_were_not_asked_for(ctx):
    query = FactQuery(measures=["sex ratio"], places=["Udupi", "Bangalore"], years=[2011])
    refs = [r["ref"] for r in rows(await query_facts(ctx, query))]
    sources = await saved(ctx)
    assert not any("ranking" in sources[ref].snippet for ref in refs)


async def test_the_full_result_is_saved_for_code_when_only_part_is_shown(ctx):
    query = FactQuery(
        measures=["population"], districts_of=["Karnataka", "Odisha"], residences=["rural", "urban"]
    )
    result = await query_facts(ctx, query)
    assert result.row_count == 120
    assert len(rows(result)) == 60
    assert len(ctx.workspace.dataset(result.dataset).splitlines()) == 121


@pytest.mark.req("R15")
async def test_what_is_missing_is_named_along_with_what_exists(ctx):
    query = FactQuery(measures=["literacy rate"], places=["Yadgir"], years=[2021])
    result = await query_facts(ctx, query)
    assert result.dataset is None
    assert result.problems == ["No Literacy rate for year 2021. The reports have: 2001, 2011."]


async def test_a_missing_2001_count_leads_to_the_printed_change(ctx):
    query = FactQuery(measures=["population"], places=["Nayagarh"], years=[2001, 2011])
    result = await query_facts(ctx, query)
    assert result.row_count == 1
    assert result.problems[-1] == "For the change since 2001, look up population_decadal_change."


async def test_a_state_s_missing_2001_count_leads_to_both_ways_of_getting_it(ctx):
    query = FactQuery(measures=["population"], places=["Madhya Pradesh"], years=[2001])
    hint = (await query_facts(ctx, query)).problems[-1]
    # `make eval-fast` checks that these words really bring up the pages with the figures.
    in_text, in_charts = re.findall(r"'([^']+)'", hint)
    assert {in_text, in_charts} == {s.query for s in chart_searches() if s.id.startswith("h")}


async def test_an_unknown_name_gets_suggestions_and_no_guess(ctx):
    result = await query_facts(ctx, FactQuery(measures=["literacy rate"], places=["Yadgeer"]))
    assert result.dataset is None
    assert result.problems == [
        "Place 'Yadgeer' isn't in the tables. Did you mean: Yadgir? " + ASK_THE_TEXT
    ]
    result = await query_facts(ctx, FactQuery(measures=["income"], places=["Yadgir"]))
    assert "Measure 'income' isn't in the tables." in result.problems[0]


async def test_a_partly_answerable_question_gets_both_the_figures_and_the_gap(ctx):
    query = FactQuery(measures=["literacy rate"], places=["Udupi", "Atlantis"], years=[2011])
    result = await query_facts(ctx, query)
    assert result.row_count == 1
    assert "Atlantis" in result.problems[0]


async def test_a_conversation_about_one_report_stays_inside_it(ctx):
    ctx.document = "karnataka"
    query = FactQuery(measures=["literacy rate"], places=["Udupi", "Bhopal"], years=[2011])
    result = await query_facts(ctx, query)
    assert [r["place"] for r in rows(result)] == ["Udupi"]
    assert "limited to the karnataka report" in result.problems[0]
    assert "Bhopal" in result.problems[0]


async def test_a_value_that_failed_its_check_is_flagged(ctx):
    where = (Fact.place_id == "kolar", Fact.measure_id == "population_density", Fact.year == 2011)
    async with ctx.sessions.begin() as db:
        fact = await db.scalar(select(Fact).where(*where))
        before, fact.check_status = fact.check_status, CheckStatus.FAILED
    try:
        query = FactQuery(measures=["density"], places=["Kolar"], years=[2011])
        result = await query_facts(ctx, query)
    finally:
        async with ctx.sessions.begin() as db:
            (await db.scalar(select(Fact).where(*where))).check_status = before
    assert rows(result)[0]["check"] == "failed"
    assert any("fail our arithmetic checks" in note for note in result.notes)


# --- References


async def test_the_same_source_keeps_its_reference(ctx):
    query = FactQuery(measures=["literacy"], places=["Yadgir"], years=[2011])
    first = rows(await query_facts(ctx, query))[0]["ref"]
    other = FactQuery(measures=["literacy"], places=["Udupi"], years=[2011])
    assert first == "S1"
    assert rows(await query_facts(ctx, other))[0]["ref"] == "S2"
    assert rows(await query_facts(ctx, query))[0]["ref"] == first


async def test_tools_called_at_the_same_time_get_different_references(ctx):
    places = ["Udupi", "Kolar", "Bidar", "Hassan", "Mandya"]
    queries = [FactQuery(measures=["literacy"], places=[p], years=[2011]) for p in places]
    results = await asyncio.gather(*(query_facts(ctx, q) for q in queries))
    assert len({rows(r)[0]["ref"] for r in results}) == 5
    assert len({r.dataset for r in results}) == 5


@pytest.mark.req("R15")
async def test_nobody_can_add_evidence_to_someone_elses_conversation(ctx):
    ctx.user_id = uuid.uuid4()
    with pytest.raises(NotYourSessionError):
        await query_facts(ctx, FactQuery(measures=["literacy"], places=["Yadgir"]))
    assert await saved(ctx) == {}


# --- search_docs


@pytest.mark.req("R15")
async def test_passages_can_be_cited_and_really_are_on_their_page(ctx):
    # All 12, because the stand-in embedder adds noise. `make eval-fast` measures the ranking.
    query = SearchQuery(query="new districts created after 2001", report="Karnataka", top_k=12)
    result = await search_docs(ctx, query)
    assert any("Three new Districts" in p.text and p.page == 7 for p in result.passages)
    sources = await saved(ctx)
    async with ctx.sessions() as db:
        for passage in result.passages:
            source = sources[passage.ref]
            page = await db.get(Page, (source.document_id, source.pdf_page))
            assert source.snippet.splitlines()[0][:60] in clean(page.text.replace("\n", " "))


async def test_search_respects_the_chosen_report(ctx):
    ctx.document = "odisha"
    found = await search_docs(ctx, SearchQuery(query="literacy rate"))
    assert {p.report for p in found.passages} == {"odisha"}
    other = await search_docs(ctx, SearchQuery(query="literacy rate", report="Karnataka"))
    assert other.passages == []
    assert "limited to odisha" in other.problems[0]
    unknown = await search_docs(ctx, SearchQuery(query="literacy rate", report="Kerala"))
    assert "Kerala" in unknown.problems[0]


async def test_text_read_from_images_carries_a_warning(ctx):
    query = SearchQuery(query="bar chart decadal change literacy", include_charts=True, top_k=12)
    warned = [p for p in (await search_docs(ctx, query)).passages if p.warning]
    assert warned


async def test_a_table_of_shares_says_what_they_are_shares_of(ctx):
    query = SearchQuery(query="total other workers percentage to total workers", report="MP")
    tables = [
        p for p in (await search_docs(ctx, query)).passages if "Percentage to total" in p.text
    ]
    assert tables
    assert all("of all urban workers" in (p.warning or "") for p in tables)


# --- explore_ontology


async def test_new_districts_lead_to_the_ones_they_came_from(ctx):
    result = await explore_ontology(ctx, ExploreQuery(name="Yadgir"))
    [relation] = result.relations
    assert (relation.text, relation.page) == ("yadgir created from gulbarga", 7)
    assert "bifurcating the erstwhile" in (await saved(ctx))[relation.ref].snippet


async def test_a_total_leads_to_its_parts(ctx):
    result = await explore_ontology(ctx, ExploreQuery(name="workforce"))
    parts = {r.text.split(" part of ")[0] for r in result.relations}
    assert {"main_workers", "marginal_workers", "cultivators", "other_workers"} <= parts


async def test_a_description_finds_places_and_admits_it_may_be_incomplete(ctx):
    result = await explore_ontology(ctx, ExploreQuery(name="malnad"))
    assert {r.text.split()[0] for r in result.relations} == {"chikmagalur", "kodagu"}
    assert "incomplete" in result.notes[0]


async def test_exploring_something_unknown_says_so(ctx):
    result = await explore_ontology(ctx, ExploreQuery(name="100%"))
    assert result.relations == []
    assert "isn't in the tables" in result.problems[0]


# --- run_python


async def lookup(ctx) -> str:
    query = FactQuery(measures=["literacy"], places=["Udupi", "Yadgir"], years=[2011])
    return (await query_facts(ctx, query)).dataset


@pytest.mark.req("R15")
async def test_code_output_can_be_cited_and_leads_back_to_its_sources(ctx):
    result = await run_python(ctx, RunPython(code="print(42)", datasets=[await lookup(ctx)]))
    assert (result.ref, result.stdout, result.problems) == ("R1", "42\n", [])
    assert "Udupi" in ctx.sandbox.request.datasets["D1"]
    run = (await saved(ctx, EvidenceKind.CODE_RUN))["R1"]
    assert (run.snippet, run.source_refs) == ("42\n", ["S1", "S2"])
    assert ctx.workspace.read("runs/01.py") == "print(42)"


@pytest.mark.req("R10")
async def test_failed_code_is_explained_and_cannot_be_cited(ctx):
    ctx.sandbox.result = RunResult(status=RunStatus.ERROR, stderr="KeyError: 'x'")
    result = await run_python(ctx, RunPython(code="data['x']", datasets=[await lookup(ctx)]))
    assert result.status == RunStatus.ERROR
    assert (result.ref, result.stderr) == (None, "KeyError: 'x'")
    assert await saved(ctx, EvidenceKind.CODE_RUN) == {}
    assert "KeyError" in ctx.workspace.read("runs/01.out")


async def test_a_chart_is_saved_with_its_code_and_sources(ctx):
    chart = RunArtifact(kind="chart", title="Literacy", content='{"data": []}')
    ctx.sandbox.result = RunResult(status=RunStatus.OK, artifacts=[chart])
    result = await run_python(ctx, RunPython(code="save_chart()", datasets=[await lookup(ctx)]))
    [made] = result.artifacts
    assert (made.id, made.title, result.ref) == ("A1", "Literacy", None)
    async with ctx.sessions() as db:
        [row] = await db.scalars(select(Artifact).where(Artifact.session_id == ctx.session_id))
    assert (row.path, row.source_refs) == ("artifacts/A1/chart.json", ["S1", "S2"])
    assert json.loads(ctx.workspace.read(row.path)) == {"data": []}
    assert ctx.workspace.read("artifacts/A1/code.py") == "save_chart()"


async def test_numbers_from_nowhere_are_not_citable(ctx):
    chart = RunArtifact(kind="chart", title="Made up", content="{}")
    ctx.sandbox.result = RunResult(status=RunStatus.OK, stdout="99", artifacts=[chart])
    result = await run_python(ctx, RunPython(code="print(99)"))
    assert (result.ref, result.artifacts) == (None, [])
    assert "can't be cited" in result.problems[0]
    unknown = await run_python(ctx, RunPython(code="print(99)", sources=["S7"]))
    assert unknown.problems == ["Unknown sources: S7."]


async def test_asking_for_a_missing_dataset_lists_the_real_ones(ctx):
    await lookup(ctx)
    result = await run_python(ctx, RunPython(code="1", datasets=["D9"]))
    assert result.problems == ["There is no dataset 'D9'. Datasets: D1."]
    assert ctx.sandbox.request is None


async def test_a_sandbox_that_is_down_is_not_blamed_on_the_code(ctx):
    ctx.sandbox.result = None
    result = await run_python(ctx, RunPython(code="1", datasets=[await lookup(ctx)]))
    assert result.status is None
    assert "isn't a problem with your code" in result.problems[0]


@pytest.mark.req("R10", "R15")
async def test_a_lookup_becomes_a_chart_in_the_real_sandbox(ctx, sandbox):
    ctx.sandbox = sandbox
    code = """
df = data["D1"]
print(round(df["value"].max() - df["value"].min(), 2))
save_chart(px.bar(df, x="place", y="value"), "Literacy rate, 2011")
"""
    result = await run_python(ctx, RunPython(code=code, datasets=[await lookup(ctx)]))
    assert (result.stdout, result.ref, result.problems) == ("34.41\n", "R1", [])
    figure = json.loads(ctx.workspace.read("artifacts/A1/chart.json"))
    [bars] = figure["data"]
    assert dict(zip(bars["x"], bars["y"], strict=True)) == {"Udupi": 86.24, "Yadgir": 51.83}


# --- Working memory and skills


@pytest.mark.req("R13")
async def test_notes_and_results_can_be_read_back(ctx):
    dataset = await lookup(ctx)
    await save_note(ctx, SaveNote(text="The user cares about Udupi"))
    listing = (await read_workspace(ctx, ReadWorkspace())).text
    assert listing.splitlines() == [f"data/{dataset}.csv", "notes.md"]
    assert "cares about Udupi" in (await read_workspace(ctx, ReadWorkspace(path="notes.md"))).text


async def test_a_long_file_is_read_in_parts(ctx):
    ctx.workspace.add_run("x" * 30_000, "")
    first = await read_workspace(ctx, ReadWorkspace(path="runs/01.py"))
    assert (len(first.text), first.problems) == (
        12_000,
        ["There is more. Continue with start=12000."],
    )
    last = await read_workspace(ctx, ReadWorkspace(path="runs/01.py", start=24_000))
    assert (len(last.text), last.problems) == (6_000, [])


async def test_no_path_leads_out_of_the_workspace(ctx, tmp_path):
    (tmp_path / "secret.txt").write_text("key")
    (ctx.workspace.folder / "link").symlink_to(tmp_path / "secret.txt")
    neighbour = ctx.workspace.folder.with_name(ctx.workspace.folder.name + "0")
    neighbour.mkdir()
    (neighbour / "a").write_text("key")
    for path in (
        "../../secret.txt",
        str(tmp_path / "secret.txt"),
        "link",
        f"../{neighbour.name}/a",
    ):
        result = await read_workspace(ctx, ReadWorkspace(path=path))
        assert result.text == "", path
        assert "outside" in result.problems[0], path


@pytest.mark.req("R12")
async def test_skills_are_found_on_disk_when_asked_for(ctx):
    folder = ctx.skills / "chart"
    folder.mkdir(parents=True)
    text = "---\nname: chart\ndescription: Draw a chart\n---\n\nUse a bar chart.\n\n---\nEnd."
    (folder / "SKILL.md").write_text(text)
    result = await read_skill(ctx, ReadSkill(name="chart"))
    assert result.text == "Use a bar chart.\n\n---\nEnd."
    missing = await read_skill(ctx, ReadSkill(name="../chart"))
    assert missing.problems == ["There is no such skill. Skills: chart."]


# --- Cases the cloud review found


async def test_relations_stay_inside_the_report_the_user_picked(ctx):
    everywhere = await explore_ontology(ctx, ExploreQuery(name="coastal"))
    ctx.document = "madhya_pradesh"
    result = await explore_ontology(ctx, ExploreQuery(name="coastal"))
    assert everywhere.relations
    assert result.relations == []


def test_rows_with_a_failed_check_can_follow_rows_without_one():
    rows = [{"ref": "S1", "value": 1}, {"ref": "S2", "value": 2, "check": "failed"}]
    assert to_csv(rows) == "ref,value,check\nS1,1,\nS2,2,failed\n"


async def test_every_measure_can_be_looked_up_by_every_name_in_every_state(ctx):
    """The golden set asks about some measures. This covers the rest, without a model."""
    states = [p.name for p in ctx.ontology.places if p.state is None]
    for measure in ctx.ontology.measures:
        # The share of people who live in towns or villages has no total.
        residence = ["urban"] if measure.id == "residence_share" else ["total"]
        for name in (measure.id, measure.name, *measure.aliases):
            result = await query_facts(
                ctx, FactQuery(measures=[name], places=states, residences=residence)
            )
            rows = list(csv.DictReader(io.StringIO(result.rows)))
            assert {row["measure"] for row in rows} == {measure.id}, f"{name}: {result.problems}"
