import pytest
from scripts.audit import Requirement, TestResults, missing_proof, parse_requirements

ROW = "| R1 | Answer questions | `tools/` | test + eval:lookup | {status} |"


def results(passed=(), not_passed=()):
    recorded = TestResults()
    for req in passed:
        recorded.passed[req] += 1
    for req in not_passed:
        recorded.not_passed[req].append("test_x skipped")
    return recorded


def test_pytest_can_keep_the_recorder_in_a_set():
    recorded = TestResults()
    assert recorded in {recorded}


def test_reads_the_requirements_table():
    parsed = parse_requirements("| Id | Requirement |\n|---|---|\n" + ROW.format(status="done"))
    assert parsed == [Requirement("R1", "Answer questions", ("test", "eval:lookup"), True)]


def test_rejects_an_unknown_status():
    with pytest.raises(ValueError, match="nearly"):
        parse_requirements(ROW.format(status="nearly"))


def test_a_test_only_counts_when_it_passes():
    requirement = Requirement("R1", "", ("test",), True)
    assert missing_proof(requirement, results(), {}) == ["no test"]
    assert missing_proof(requirement, results(passed=["R1"]), {}) == []
    # One skipped or failed test is enough to lose the proof, even if others passed.
    assert missing_proof(requirement, results(passed=["R1"], not_passed=["R1"]), {}) != []


def test_an_eval_only_counts_when_it_has_results():
    requirement = Requirement("R1", "", ("eval:lookup",), True)
    assert missing_proof(requirement, results(), {}) != []
    assert missing_proof(requirement, results(), {"categories": {"lookup": {"total": 0}}}) != []
    for passed, proven in ((9, True), (5, False)):
        lookup = {"passed": passed, "total": 9}
        problems = missing_proof(requirement, results(), {"categories": {"lookup": lookup}})
        assert (problems == []) == proven


def test_an_unfinished_file_does_not_count(tmp_path):
    requirement = Requirement("R1", "", ("file:DESIGN.md",), True)
    assert missing_proof(requirement, results(), {}, tmp_path) != []
    (tmp_path / "DESIGN.md").write_text("x" * 500 + " TODO")
    assert missing_proof(requirement, results(), {}, tmp_path) != []
    (tmp_path / "DESIGN.md").write_text("x" * 500)
    assert missing_proof(requirement, results(), {}, tmp_path) == []
