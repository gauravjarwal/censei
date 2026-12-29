"""What the LLM judge is given, and how it is held to the hand labels."""

import random

import yaml
from evals.judge import relevancy
from evals.judge.claims import ALTERED, REAL, Claim, alter, claims_of, pick
from evals.judge.judge import compare, prompt_for

SOURCES = [
    {"ref": "S1", "document": "karnataka", "page": 50, "text": "Yadgir: Literacy 2011: 51.83"},
    {"ref": "R1", "document": None, "page": None, "text": "51.83"},
]


def record(text: str, name: str = "lookup-01", split: str = "dev") -> dict:
    return {
        "id": name, "repeat": 0, "split": split, "question": "Yadgir?", "text": text,
        "evidence": SOURCES,
    }  # fmt: skip


def test_every_cited_line_is_a_claim_with_its_own_sources():
    text = "### Literacy\nYadgir was at 51.83% in 2011 [S1].\nThat is low [R1].\n\nAsk me more!"
    claims = claims_of(record(text))
    assert [(c.text.split()[0], [s.ref for s in c.sources]) for c in claims] == [
        ("Yadgir", ["S1"]),
        ("That", ["R1"]),
    ]


def test_a_table_row_keeps_its_header():
    claims = claims_of(record("| Place | Literacy |\n|---|---|\n| Yadgir | 51.83 [S1] |"))
    assert [c.text for c in claims] == ["| Place | Literacy |\n| Yadgir | 51.83 [S1] |"]


def test_altering_changes_the_claim_but_not_its_table_header():
    [claim] = claims_of(record("| Place | 2011 |\n|---|---|\n| highest: Yadgir | 51.83 [S1] |"))
    changed = alter(claim, random.Random(1))
    assert changed.text == "| Place | 2011 |\n| lowest: Yadgir | 51.83 [S1] |"
    assert changed.altered == "highest -> lowest"
    assert (
        alter(claim.model_copy(update={"text": "Nothing to swap [S1]"}), random.Random(1)) is None
    )


def test_the_labelled_set_mixes_real_and_altered_claims_from_dev_only():
    records = [record("It was 51.83% in 2011 [S1].", f"q-{i}") for i in range(80)]
    records += [record("Secret in 2011 [S1].", f"t-{i}", "test") for i in range(80)]
    picked = pick(records)
    assert sum(c.altered is not None for c in picked) == ALTERED
    assert sum(c.altered is None for c in picked) == REAL
    assert not any(c.id.startswith("t-") for c in picked)
    assert len({c.id for c in picked}) == len(picked)


def test_the_judge_is_not_told_that_a_claim_was_altered():
    claim = Claim(
        id="x", question="?", text="It fell [S1].", sources=SOURCES, altered="rose -> fell"
    )
    assert "rose" not in prompt_for(claim)


def test_the_judge_is_trusted_only_if_it_catches_enough_and_flags_little():
    labels = {f"w{i}": "contradicted" for i in range(10)} | {
        f"r{i}": "supported" for i in range(20)
    }
    labels["odd"] = "unsure"
    perfect = labels | {"odd": "supported"}
    assert compare(labels, perfect)["can_be_trusted"]
    assert compare(labels, perfect)["labelled"] == 30  # the unsure one doesn't count
    says_yes_to_everything = dict.fromkeys(labels, "supported")
    result = compare(labels, says_yes_to_everything)
    assert (result["caught"], result["can_be_trusted"]) == ("0 of 10 wrong claims", False)
    assert not compare(labels, dict.fromkeys(labels, "not_shown"))["can_be_trusted"]


def test_a_wrong_claim_counts_as_caught_under_either_name():
    labels = {"a": "contradicted", "b": "not_shown", "c": "supported"}
    result = compare(labels, {"a": "not_shown", "b": "not_shown", "c": "supported"})
    assert (result["caught"], result["kind_right"]) == ("2 of 2 wrong claims", "1 of 2 caught")
    assert result["can_be_trusted"]


def test_the_relevancy_judge_never_sees_the_label_and_knows_what_came_before():
    records = [
        {"id": "multi-01", "repeat": 0, "split": "dev", "question": "And Raichur?", "text": "59%"},
        {"id": "x", "repeat": 0, "split": "dev", "question": "?", "error": "busy"},
    ]
    [reply] = relevancy.replies_of(records)
    assert "Udupi" in reply.before
    labelled = reply.model_copy(update={"complete": False, "made": ["chart"]})
    shown = relevancy.prompt_for(labelled)
    assert "chart" in shown
    assert "complete" not in shown
    assert "False" not in shown


def test_the_relevancy_judge_is_tested_on_both_kinds():
    items = yaml.safe_load((relevancy.HERE / "relevancy.yaml").read_text())
    labels = [relevancy.Reply.model_validate(item).complete for item in items]
    assert labels.count(True) >= 10
    assert labels.count(False) >= 10
