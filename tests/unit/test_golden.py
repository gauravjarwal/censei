"""The golden set must stay well formed, balanced, and tied to places and measures we know."""

from collections import Counter
from pathlib import Path

from evals.golden import questions, search_questions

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
        assert q.refuse or q.numbers or q.either or q.mentions or q.key_facts or q.note, q.id
        assert q.refuse or q.no_claim or q.facts or q.evidence, f"{q.id} has no source"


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
