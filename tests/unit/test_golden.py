"""The golden set must stay well formed, balanced, and tied to places and measures we know."""

from collections import Counter
from pathlib import Path

import yaml
from evals.golden import FOLDER, VERSIONS, corrections, questions, search_questions

from censei.contracts import Residence, Sex
from censei.ontology.model import load_ontology

ONTOLOGY = load_ontology(Path(__file__).resolve().parents[2] / "data" / "ontology.yaml")


def test_ids_are_unique():
    ids = [q.id for q in questions()] + [q.id for q in search_questions()]
    assert [name for name, count in Counter(ids).items() if count > 1] == []


def test_every_category_is_in_both_splits():
    splits: dict[str, set[str]] = {}
    for question in questions():
        splits.setdefault(question.category, set()).add(question.split)
    assert {c for c, found in splits.items() if found != {"dev", "test"}} == set()


def test_every_answer_can_be_scored():
    for q in questions():
        assert (
            q.refuse
            or q.status
            or q.numbers
            or q.either
            or q.findings
            or q.mentions
            or q.mentions_any
            or q.key_facts
            or q.note
            or q.must_not_state
        ), q.id
        needs_none = q.refuse or q.no_claim or q.any_status or q.category == "clarify"
        assert needs_none or q.facts or q.evidence, f"{q.id} has no source"


def test_no_kind_of_question_rests_on_one_case():
    counts = Counter((q.category, q.split) for q in questions())
    assert {k: n for k, n in counts.items() if n < 2} == {}


def test_facts_cover_every_sex_and_residence_and_all_three_reports():
    facts = [f for q in questions() for f in q.facts]
    state = {p.id: p.state or p.id for p in ONTOLOGY.places}
    assert {f.sex for f in facts} == set(Sex)
    assert {f.residence for f in facts} == set(Residence)
    assert min(Counter(state[f.place] for f in facts).values()) >= 20


def test_earlier_versions_are_frozen():
    folder = Path(__file__).resolve().parents[2] / "evals" / "golden"
    assert all((folder / v / ".frozen").exists() for v in VERSIONS[:-1])


def test_every_correction_changes_an_item_we_have_and_says_why():
    frozen = {
        item["id"]: item
        for path in FOLDER.glob("v*/*.yaml")
        for item in yaml.safe_load(path.read_text())
    }
    assert corrections()
    for name, correction in corrections().items():
        assert correction.why, name
        assert "split" not in correction.change, name
        for field, value in correction.change.items():
            assert frozen[name].get(field) != value, f"{name}: {field} is not changed"


def test_the_six_kinds_of_example_question_are_covered():
    examples = [q for q in questions() if q.brief_example]
    assert len(examples) >= 6
    assert {q.artifact for q in examples} == {None, "chart", "table"}


def test_facts_use_known_places_and_measures():
    places = {p.id for p in ONTOLOGY.places}
    for question in questions():
        for fact in question.facts:
            assert fact.place in places, question.id
            assert fact.measure in ONTOLOGY.measure_by_id, question.id
