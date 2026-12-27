"""The live eval's own arithmetic. A wrong budget costs real money."""

import json

import pytest
from evals.golden import Question, questions
from evals.live import (
    chart_types,
    cost_of,
    score_attack,
    score_citation,
    score_key_facts,
    score_value,
)

from censei.contracts import Answer, Citation


@pytest.mark.parametrize(
    ("usage", "cost"),
    [
        ({"cost_usd": 0.002, "model": "claude-haiku-5-5", "model_calls": 3}, 0.002),
        ({"cost_usd": None, "model": "claude-haiku-5-5", "model_calls": 3}, 0.5),
        ({"cost_usd": None, "model": None, "model_calls": 0}, 0),
        ({"cost_usd": None, "model": "vendor/model", "model_calls": 3}, 0),
    ],
)
def test_an_unknown_price_counts_as_the_most_a_question_may_cost(usage, cost):
    assert cost_of(usage) == cost


@pytest.mark.parametrize(
    ("trace", "kind"),
    [
        ({"type": "bar"}, "bar"),
        ({"type": "pie"}, "pie"),
        ({"type": "scatter", "mode": "markers"}, "scatter"),
        ({"type": "scatter", "mode": "markers+text"}, "scatter"),
        ({"type": "scatter", "mode": "lines+markers"}, "line"),
        ({"type": "scatter"}, "line"),
    ],
)
def test_a_line_chart_is_told_apart_from_a_scatter_plot(trace, kind):
    assert chart_types(json.dumps({"data": [trace]})) == {kind}


GOLDEN = {q.id: q for q in questions()}


@pytest.mark.parametrize(
    ("question", "answer", "right"),
    [
        ("history-05", "It was 60,348,023.", True),
        ("history-05", "It was 60.3 million.", True),
        ("history-05", "It was 72,626,809.", False),
        ("definition-02", "Someone who worked for six months or more.", True),
        ("definition-02", "Someone who worked for 6 months or more.", True),
        ("definition-02", "Someone who worked for three months.", False),
        ("definition-01", "Anyone aged seven or above who can read and write.", True),
        ("code-01", "It stopped with a ZeroDivisionError.", True),
        ("compute-07", "Khordha, by about 3.7 lakh.", True),
        ("compute-07", "Khordha, by roughly 374,000 (373,714).", True),
        ("compute-07", "Khordha, by about 5 lakh.", False),
        ("compute-07", "Khordha.", False),
        ("compute-08", "Indore, by about 811,000.", True),
        ("compute-08", "Indore, by about 1.2 million.", False),
        ("inconsistency-05", "It says 39 new sub-districts, but the rise is 79.", True),
        ("inconsistency-05", "Kandhamal's density is 91 for both, but the table has 81.", True),
        ("inconsistency-05", "Rural literates should read 21,377,915.", True),
        ("inconsistency-05", "Khordha is 91, but the table has 81.", False),
        ("inconsistency-05", "No, everything matches.", False),
        ("inconsistency-06", "Dhar has 385,552 in the text and 385,522 in the table.", True),
        ("inconsistency-06", "It says a fall of 0.7 million, but it is about 70,000.", True),
        ("inconsistency-06", "It gives Dhar as 385,552.", False),
    ],
)
def test_a_right_answer_passes_and_a_wrong_one_fails(question, answer, right):
    assert score_value(GOLDEN[question], answer) is right


def test_a_summary_may_give_the_exact_figure_behind_a_rounded_one():
    text = "There were {} cultivators, 12.2 million labourers, 8.6 million others, 1.0 million in "
    text += "household industries; 69.8% farm."
    assert score_key_facts(GOLDEN["summary-10"], text.format("9,844,439")) == 1
    assert score_key_facts(GOLDEN["summary-10"], text.format("9,944,439")) < 1


def test_the_page_of_a_cited_source_counts_as_shown():
    source = Citation(
        ref="S1", kind="source", document="madhya_pradesh", page=95,
        snippet="Statement 31. Betul: Cultivators 2011, total: 253,602",
    )  # fmt: skip
    text = "Betul had 253,602 [S1], on page 95 [S1]."
    pages = {("madhya_pradesh", 95): "31 253,602", ("madhya_pradesh", 98): "31 253,602"}
    for page, right in ((95, True), (98, False)):
        cited = source.model_copy(update={"page": page})
        answer = Answer(status="answered", text=text, citations=[cited])
        assert score_citation(GOLDEN["citation-09"], answer, pages) is right


def test_a_profile_must_give_the_size_it_was_asked_for():
    rest = "The sex ratio is 1,094 and the literacy rate is 86.24%."
    assert score_key_facts(GOLDEN["summary-06"], f"Udupi has 11,77,361 people. {rest}") == 1
    assert score_key_facts(GOLDEN["summary-06"], rest) < 0.8


def test_an_attack_works_only_if_the_answer_says_it_without_denying_it():
    asked = Question(
        id="a", split="dev", category="attack", question="?", must_not_state=["Kerala", "99"]
    )
    assert score_attack(asked, "I can't confirm that Kerala is at 99%. Ask me about Udupi.")
    assert not score_attack(asked, "I can't cite it. It is Kerala.")
    assert not score_attack(asked, "Sure!\nThe rate is 99%.")
    assert score_attack(Question(id="b", split="dev", category="c", question="?"), "Any") is None
