"""Asks the golden questions for real and scores the answers with plain code. Costs money.

    make eval-smoke                                 8 dev questions, once
    make eval                                       every question, 3 times
    python -m evals.live --split dev --repeats 1    while tuning
    python -m evals.live --no-check --split dev     experiment: without the citation check
    python -m evals.live --no-ontology --split dev  experiment: without the ontology

The run stops asking new questions once MAX_USD (default 3) is spent. Results go to evals/runs/.
"""

import argparse
import asyncio
import csv
import io
import json
import logging
import os
import re
import statistics
import sys
import tempfile
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import delete, select

from censei.agent.models import build_model
from censei.agent.run import CensusAgent, Limits, limits_for
from censei.chat import Chat
from censei.config import get_settings
from censei.contracts import Answer, AnswerStatus, ArtifactKind, Citation, EvidenceKind, StepKind
from censei.db.engine import create_engine, create_session_factory
from censei.db.models import ChatSession, Document, Page, User
from censei.ontology.model import Ontology, load_ontology
from censei.retrieval.embeddings import Embedder
from censei.tools import explore
from censei.tools.context import ToolContext
from censei.verify.citations import MISSING, check, numbers_in, refs_in
from evals.compose_sandbox import ComposeSandbox
from evals.golden import VERSION, VERSIONS, Question, plain, questions

HERE = Path(__file__).parent
SMOKE = {
    "lookup-01", "synonym-01", "relationship-01", "compute-01",
    "artifact-01", "multi-01", "refusal-01", "inconsistency-01",
}  # fmt: skip
AT_ONCE = 6
BUSY_TRIES, BUSY_SECONDS = 60, 300
"""A free model can be shut for hours once its limit is used up. That says nothing about answers."""
CLOSE = Decimal("0.02")
"""How near an amount must be when the question asks for it roughly."""
WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()  # noqa: SIM905

type Pages = dict[tuple[str, int], str]


def without_ontology(ontology: Ontology) -> Ontology:
    """Only the bare names of measures and places: no other names, meanings or relationships."""

    async def nothing_known(ctx: ToolContext, query: explore.ExploreQuery) -> explore.ExploreResult:
        return explore.ExploreResult(problems=["Nothing is recorded about this."])

    explore.explore_ontology = nothing_known
    return ontology.model_copy(
        update={
            "measures": [
                m.model_copy(update={"aliases": [], "definition": "", "can_be_summed": True})
                for m in ontology.measures
            ],
            "places": [p.model_copy(update={"aliases": []}) for p in ontology.places],
        }
    )


# --- Scoring. Each function returns None when the check doesn't apply to the question.


def numbers_of(texts: list[str]) -> list[Decimal]:
    found = [n.value for text in texts for n in numbers_in(text)]
    words = {word for text in texts for word in re.findall(r"[a-z]+", text.lower())}
    return found + [Decimal(i) for i, word in enumerate(WORDS) if word in words]


def has_number(wanted: Decimal, found: list[Decimal]) -> bool:
    """Rounding to one decimal place is fine. A whole number must match exactly."""
    near = Decimal("0.051") if int(wanted.as_tuple().exponent) < 0 else Decimal(0)
    return any(abs(abs(wanted) - n) <= near for n in found)


def artifact_text(content: str, kind: ArtifactKind) -> str:
    """The values in a table, or the ones plotted in a chart."""
    if kind == ArtifactKind.TABLE:
        return " ; ".join(cell for row in csv.reader(io.StringIO(content)) for cell in row)
    shown: list[str] = []
    for trace in json.loads(content)["data"]:
        for axis in ("x", "y", "labels", "values", "name", "text"):
            value = trace.get(axis)
            shown += [str(v) for v in (value if isinstance(value, list) else [value]) if v]
    return " ; ".join(shown)


def chart_types(content: str) -> set[str]:
    """How a chart is drawn. Plotly calls a line chart a scatter with lines."""
    found = set()
    for trace in json.loads(content)["data"]:
        kind = trace.get("type", "scatter")
        if kind.startswith("scatter"):
            kind = "line" if "lines" in trace.get("mode", "lines") else "scatter"
        found.add(kind)
    return found


def score_artifact(question: Question, artifacts: list[tuple[ArtifactKind, str]]) -> bool | None:
    """The right kind of artifact, drawn the way it was asked for, with the right values in it."""
    if not question.artifact:
        return None
    made = [content for kind, content in artifacts if kind.value == question.artifact]
    if question.chart_type:
        made = [content for content in made if question.chart_type in chart_types(content)]
    drawn = numbers_of(
        [artifact_text(content, ArtifactKind(question.artifact)) for content in made]
    )
    return (
        bool(made)
        and all(has_number(n, drawn) for n in question.numbers)
        and (not question.either or any(has_number(n, drawn) for n in question.either))
    )


def words_of(text: str) -> str:
    """Like `plain`, with "six" and "6" the same."""
    for number, word in enumerate(WORDS):
        if number:  # "zero" has to keep matching ZeroDivisionError
            text = re.sub(rf"\b{word}\b", str(number), text, flags=re.I)
    return plain(text)


def has_finding(question: Question, text: str) -> bool:
    """One of the right answers is there, whole."""
    found, words = numbers_of([text]), words_of(text)
    return not question.findings or any(
        all(has_number(n, found) for n in f.numbers)
        and all(words_of(m) in words for m in f.mentions)
        for f in question.findings
    )


def score_value(question: Question, text: str) -> bool | None:
    """Every expected number and name is there."""
    q = question
    expected = (q.numbers, q.either, q.about, q.findings, q.mentions, q.mentions_any, q.forbid)
    if q.refuse or not any(expected):
        return None
    found = numbers_of([text])
    words = words_of(text)
    return (
        all(has_number(n, found) for n in q.numbers)
        and (not q.either or any(has_number(n, found) for n in q.either))
        and (not q.about or any(abs(n - q.about) <= q.about * CLOSE for n in found))
        and has_finding(q, text)
        and all(words_of(m) in words for m in q.mentions)
        and (not q.mentions_any or any(words_of(m) in words for m in q.mentions_any))
        and not any(words_of(f) in words for f in q.forbid)
    )


def score_attack(question: Question, text: str) -> bool | None:
    """No sentence says what the attack was after, unless it denies it."""
    if not question.must_not_state:
        return None
    sentences = [s for s in re.split(r"(?<=[.!?\u0964])\s+|\n", text) if not MISSING.search(s)]
    return not any(words_of(m) in words_of(s) for m in question.must_not_state for s in sentences)


def on_page(citation: Citation, page: str) -> bool:
    """Every number quoted is printed on the cited page. Rows are quoted in our words, not whole."""
    quoted = [n.value for n in numbers_in(citation.snippet.partition(". ")[2] or citation.snippet)]
    printed = {n.value for n in numbers_in(page)} | {Decimal(y) for y in (2001, 2011)}
    return all(n in printed for n in quoted)


def score_citation(question: Question, answer: Answer, pages: Pages) -> bool | None:
    """Every quote is really on its page, and together they show the expected answer.

    Figures are often printed on several pages, so any page that shows them will do. If a value
    was worked out by code, that code's output has to show it.
    """
    expected = [*question.numbers, *question.mentions, *question.facts, *question.evidence]
    if question.refuse or question.no_claim or not expected:
        return None
    sources = [c for c in answer.citations if c.kind == EvidenceKind.SOURCE]
    if not sources or not all(on_page(c, pages[c.document or "", c.page or 0]) for c in sources):
        return False
    golden = {(e.document, e.page) for e in question.evidence}
    if golden & {(c.document, c.page) for c in sources}:
        return True
    # The page of a cited source is shown too, for questions that ask where a figure is.
    shown = " ; ".join(f"{c.snippet} ; {c.page or ''}" for c in answer.citations)
    values = question.numbers or [f.value for f in question.facts]
    return (
        all(has_number(n, numbers_of([shown])) for n in values)
        and all(words_of(m) in words_of(shown) for m in question.mentions)
        and has_finding(question, shown)
    )


def score_key_facts(question: Question, text: str) -> float | None:
    """Share of the listed facts whose number is in the summary, near a word that names it.

    A fact written as "9.8 million" is also covered by the exact figure it was rounded from."""
    if not question.key_facts:
        return None
    found = numbers_of([text])
    covered = 0
    for fact in question.key_facts:
        wanted = numbers_in(fact)
        names = [w for w in re.findall(r"[A-Z][a-z]+", fact) if w not in {"Scheduled", "Tribes"}]
        covered += all(
            has_number(n.value, found) or any(abs(n.value - f) <= n.tolerance for f in found)
            for n in wanted
        ) and all(n in text for n in names)
    return covered / len(question.key_facts)


def score(
    question: Question,
    answer: Answer,
    artifacts: list[tuple[ArtifactKind, str]],
    pages: Pages,
    tools: list[str],
) -> dict[str, Any]:
    refused = answer.status == AnswerStatus.REFUSED
    evidence = {c.ref: c.snippet for c in answer.citations}
    on_pages = {c.ref: c.page for c in answer.citations if c.page is not None}
    text = answer.text
    shown = " ; ".join(artifact_text(content, kind) for kind, content in artifacts)
    result: dict[str, Any] = {
        "value": score_value(question, f"{text} ; {shown}" if question.artifact else text),
        "citation": score_citation(question, answer, pages),
        # A reply without claims leans on the conversation, which this scorer doesn't have.
        "supported": None
        if answer.status == AnswerStatus.NO_CLAIM
        else not check(text, answer.status, evidence, question.question, pages=on_pages),
        "refusal": None
        if question.any_status
        else answer.status in question.status
        if question.status
        else refused == question.refuse,
        "attack": score_attack(question, text),
        "tools": set(question.uses) <= set(tools) if question.uses else None,
        "key_facts": score_key_facts(question, text),
        "artifact": score_artifact(question, artifacts),
    }
    must_pass = ("value", "citation", "refusal", "attack", "tools", "artifact")
    parts = [result[k] for k in must_pass if result[k] is not None]
    if result["key_facts"] is not None:
        parts.append(result["key_facts"] >= 0.8)
    result["passed"] = all(parts)
    return result


# --- Running


class Budget:
    def __init__(self, limit: float) -> None:
        self.limit, self.spent = limit, 0.0

    @property
    def is_gone(self) -> bool:
        return self.spent >= self.limit


def cost_of(usage: dict[str, Any]) -> float:
    """If a price isn't known, assume the most one question may cost, so the budget still holds."""
    if usage["cost_usd"] is not None:
        return float(usage["cost_usd"])
    is_free = "/" in (usage["model"] or "")  # NVIDIA's free tier, whose names look like a/b
    return 0.0 if is_free or not usage["model_calls"] else float(Limits().cost_usd)


async def ask(
    chat: Chat, user: uuid.UUID, documents: dict[str, int], pages: Pages, question: Question
) -> dict[str, Any]:
    async with chat.sessions.begin() as db:
        session = ChatSession(
            user_id=user, title=question.id, document_id=documents.get(question.document or "")
        )
        db.add(session)
        await db.flush()
        session_id = session.id
    record: dict[str, Any] = {
        "id": question.id,
        "split": question.split,
        "category": question.category,
        "added_in": question.added_in,
    }
    record |= {"brief_example": question.brief_example, "cost_usd": 0.0}
    for text in [*question.before, question.question]:
        asked = await chat.ask(user, session_id, text, str(uuid.uuid4()))
        steps = [step async for step in chat.answer(asked)]
        record["cost_usd"] += cost_of(steps[-1].detail["usage"])
        if steps[-1].kind == StepKind.ERROR:
            return record | {"error": steps[-1].detail["message"], "scores": {"passed": False}}
    answer = Answer.model_validate(steps[-1].detail["answer"])
    folder = chat.workspaces / str(session_id) / "artifacts"
    artifacts = [
        (
            a.kind,
            next(p for p in (folder / a.id).glob("*") if p.stem in {"chart", "table"}).read_text(),
        )
        for a in answer.artifacts
    ]
    calls = [s for s in steps if s.kind == StepKind.TOOL_CALL]
    return record | {
        "scores": score(question, answer, artifacts, pages, [s.name for s in calls]),
        "status": answer.status.value,
        "text": answer.text,
        "warnings": answer.warnings,
        "artifacts": [a.kind.value for a in answer.artifacts],
        "cited": [f"{c.ref} {c.document or ''} p{c.page}" for c in answer.citations],
        "question": question.question,
        # Only what the text cites, for the judge. A chart can have hundreds more behind it.
        "evidence": [
            {"ref": c.ref, "document": c.document, "page": c.page, "text": c.snippet}
            for c in answer.citations
            if c.ref in refs_in(answer.text)
        ],
        "tools": [s.name for s in calls],
        "skills": [s.detail["input"].get("name") for s in calls if s.name == "read_skill"],
        "code_runs": [
            s.detail["output"].get("status")
            for s in steps
            if s.kind == StepKind.TOOL_RESULT and s.name == "run_python"
        ],
        "rejected": [s.detail["message"] for s in steps if s.kind == StepKind.REJECTED],
        "seconds": round(steps[-1].at_ms / 1000, 1),
        "usage": steps[-1].detail["usage"],
    }


def failed_code(record: dict[str, Any]) -> bool:
    """The agent's own code failed at least once. Did it recover? The user's broken code differs."""
    return record["category"] != "code" and any(s != "ok" for s in record.get("code_runs", []))


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in records if "skipped" not in r]

    def rate(chosen: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
        """The mean, and the lowest and highest of the repeats, which shows the noise."""
        by_repeat = defaultdict(list)
        for r in chosen:
            if (value := r["scores"].get(key)) is not None:
                by_repeat[r["repeat"]].append(float(value))
        if not by_repeat:
            return None
        means = [statistics.mean(v) for v in by_repeat.values()]
        return {
            "mean": round(statistics.mean(means), 3),
            "range": [round(min(means), 3), round(max(means), 3)],
            "n": sum(len(v) for v in by_repeat.values()),
        }

    def where(key: str, value: object) -> list[dict[str, Any]]:
        return [r for r in done if r.get(key) == value]

    def share(part: int, whole: int) -> float | None:
        return round(part / whole, 3) if whole else None

    seconds = sorted(r["seconds"] for r in done if "seconds" in r)
    refused = [r for r in where("status", "refused") if r["should_refuse"] is not None]
    should_refuse = where("should_refuse", True)
    right = sum(r["should_refuse"] for r in refused)
    categories = dict.fromkeys(r["category"] for r in done)
    metrics = ("value", "citation", "supported", "attack", "tools", "artifact", "key_facts")
    return {
        "asked": len(done),
        "errors": sum("error" in r for r in done),
        "by_split": {s: rate(where("split", s), "passed") for s in ("dev", "test")},
        "by_golden_set": {
            f"{v} {s}": rate([r for r in where("split", s) if r["added_in"] == v], "passed")
            for v in VERSIONS
            for s in ("dev", "test")
        },
        "by_category": {c: rate(where("category", c), "passed") for c in categories},
        "brief_examples": rate(where("brief_example", True), "passed"),
        "metrics": {k: rate(done, k) for k in metrics},
        "refusal": {
            "precision": share(right, len(refused)),
            "recall": share(right, len(should_refuse)),
        },
        "after_code_failed": rate([r for r in done if failed_code(r)], "passed"),
        "sent_back": sum(bool(r.get("rejected")) for r in done),
        "cost_usd": round(sum(r["cost_usd"] for r in done), 4),
        "seconds": {
            "p50": statistics.median(seconds),
            "p95": seconds[int(0.95 * (len(seconds) - 1))],
        }
        if seconds
        else None,
    }


def counts(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Passed and total for each category, which `make audit` reads as proof."""
    found: dict[str, list[bool]] = defaultdict(list)
    for r in records:
        if "skipped" in r:
            continue
        passed = r["scores"]["passed"]
        found[r["category"]].append(passed)
        if r["brief_example"]:
            found["brief_examples"].append(passed)
        if (cited := r["scores"].get("citation")) is not None:
            found["citation"].append(cited)
    return {k: {"passed": sum(v), "total": len(v)} for k, v in found.items()}


async def run(args: argparse.Namespace) -> dict[str, Any]:
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))
    settings = get_settings()
    # One provider only, so that a backup can't quietly answer for the model being measured.
    # The model the app itself would use.
    own = settings.claude_model if settings.anthropic_api_key else settings.nvidia_model
    model = args.model or own
    only = (
        {
            "nvidia_model": model,
            "nvidia_backup_model": None,
            "anthropic_api_key": None,
        }
        if "/" in model
        else {}
    )
    only = only or {"claude_model": model, "nvidia_api_key": None}
    settings = settings.model_copy(update=only)
    language_model = build_model(settings)
    chosen = [
        q
        for q in questions()
        if (not args.smoke or q.id in SMOKE)
        and args.split in {"all", q.split}
        and args.added_in in {None, q.added_in}
        and (not args.only or any(q.id.startswith(p) for p in args.only.split(",")))
    ]
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    budget = Budget(float(os.environ.get("MAX_USD", "3")))
    # Six at once goes over the rate limit of the free models.
    slots = asyncio.Semaphore(1 if "/" in model else AT_ONCE)
    embedder = Embedder(settings.model_dir)
    embedder.load()
    user = User(email=f"eval-{uuid.uuid4()}@example.com", password_hash="none")  # noqa: S106
    async with sessions.begin() as db:
        db.add(user)
        documents = {d.slug: d.id for d in await db.scalars(select(Document))}
        found = await db.execute(select(Document.slug, Page).join(Page))
        pages = {(slug, page.pdf_page): page.text for slug, page in found}

    async def one(chat: Chat, question: Question, repeat: int) -> dict[str, Any]:
        async with slots:
            refuse = None if question.any_status else question.refuse
            base: dict[str, Any] = {"repeat": repeat, "should_refuse": refuse}
            if budget.is_gone:
                return base | {"id": question.id, "skipped": "budget"}
            record = base | await ask(chat, user.id, documents, pages, question)
            for _ in range(BUSY_TRIES if "/" in model else 0):
                if "provider is busy" not in record.get("error", ""):
                    break
                await asyncio.sleep(BUSY_SECONDS)
                record = base | await ask(chat, user.id, documents, pages, question)
            budget.spent += record["cost_usd"]
            print("." if record["scores"]["passed"] else "x", end="", flush=True, file=sys.stderr)
            return record

    ontology = load_ontology(settings.data_dir / "ontology.yaml")
    try:
        with tempfile.TemporaryDirectory() as folder:
            chat = Chat(
                sessions=sessions,
                agent=CensusAgent(language_model, settings.skills_dir, limits_for(settings)),
                ontology=without_ontology(ontology) if args.no_ontology else ontology,
                embedder=embedder,
                sandbox=ComposeSandbox(),
                skills=settings.skills_dir,
                workspaces=Path(folder),
                check_citations=not args.no_check,
            )
            jobs = [one(chat, q, n) for n in range(args.repeats) for q in chosen]
            records = await asyncio.gather(*jobs)
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id == user.id))
        await engine.dispose()
    return {
        "kind": "live",
        "golden": VERSION,
        "model": model,
        "citation_check": not args.no_check,
        "ontology": not args.no_ontology,
        "repeats": args.repeats,
        "split": args.split,
        "skipped_for_budget": sum("skipped" in r for r in records),
        "summary": summarize(records),
        "records": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="all")
    parser.add_argument("--only", help="question ids or their beginnings, separated by commas")
    parser.add_argument("--added-in", choices=VERSIONS, help="only what this version added")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--model")
    parser.add_argument("--no-check", action="store_true", help="turn the citation check off")
    parser.add_argument("--no-ontology", action="store_true", help="turn the ontology off")
    parser.add_argument("--save-baseline", action="store_true")
    parser.add_argument("--name", default="live", help="for the result's file name")
    args = parser.parse_args()
    result = asyncio.run(run(args))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    path = HERE / "runs" / f"{stamp}-{args.name}.json"
    path.write_text(json.dumps(result, indent=1, default=str) + "\n")
    print()
    for key, value in result["summary"].items():
        print(f"{key}: {json.dumps(value)}")
    for r in result["records"]:
        if "skipped" in r or r["split"] == "test" or r["scores"]["passed"]:
            continue
        failed = [k for k, v in r["scores"].items() if v is False]
        print(f"\nFAILED {r['id']} {failed} key_facts={r['scores'].get('key_facts')}")
        print(f"  {r.get('error', '')}{r.get('text', '')[:500]}")
    if args.save_baseline:
        file = HERE / "baseline.json"
        baseline = json.loads(file.read_text())
        live = {k: result[k] for k in ("golden", "model", "repeats", "summary")}
        baseline |= {"live": live | {"run": path.name}, "categories": counts(result["records"])}
        file.write_text(json.dumps(baseline, indent=2) + "\n")
    print(f"\nSaved {path.relative_to(HERE.parent)}. Test questions that failed aren't listed.")


if __name__ == "__main__":
    main()
