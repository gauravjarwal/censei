"""Check that every requirement marked `done` in docs/REQUIREMENTS.md still has its proof.

uv run python -m scripts.audit           fails if a `done` requirement lost its proof
uv run python -m scripts.audit --final   also fails if any requirement is still open
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIN_FILE_CHARS = 200
MIN_PASS_RATE = 0.8


@dataclass(frozen=True)
class Requirement:
    id: str
    text: str
    proofs: tuple[str, ...]
    done: bool


@dataclass(eq=False)  # pytest keeps its plugins in sets
class TestResults:
    """pytest plugin that records the outcome of every test, grouped by requirement id."""

    __test__ = False  # not a test class itself

    passed: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    not_passed: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    _ids: dict[str, set[str]] = field(default_factory=dict)

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        for item in items:
            self._ids[item.nodeid] = {r for m in item.iter_markers("req") for r in m.args}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        for req in self._ids.get(report.nodeid, ()):
            if report.outcome != "passed":
                self.not_passed[req].append(f"{report.nodeid} {report.outcome}")
            elif report.when == "call":
                self.passed[req] += 1


def parse_requirements(markdown: str) -> list[Requirement]:
    requirements = []
    for line in markdown.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not re.fullmatch(r"R\d+", cells[0]):
            continue
        req_id, text, _where, proof, status = cells
        if status not in {"open", "done"}:
            raise ValueError(f"{req_id}: status must be 'open' or 'done', not {status!r}")
        proofs = tuple(part.strip() for part in proof.split("+"))
        requirements.append(Requirement(req_id, text, proofs, status == "done"))
    return requirements


def missing_proof(
    requirement: Requirement, tests: TestResults, baseline: dict[str, Any], root: Path = ROOT
) -> list[str]:
    """Explain what is missing. An empty list means the requirement is proven."""
    problems = []
    for proof in requirement.proofs:
        kind, _, target = proof.partition(":")
        if kind == "test":
            if requirement.id in tests.not_passed:
                problems.append(f"not passing: {tests.not_passed[requirement.id][0]}")
            elif not tests.passed.get(requirement.id):
                problems.append("no test")
        elif kind == "eval":
            result = baseline.get("categories", {}).get(target, {})
            if not result.get("total"):
                problems.append(f"no eval result for {target}")
            elif result["passed"] / result["total"] < MIN_PASS_RATE:
                problems.append(f"{target}: only {result['passed']} of {result['total']} passed")
        elif kind == "file":
            path = root / target
            content = path.read_text() if path.exists() else ""
            if len(content) < MIN_FILE_CHARS or "TODO" in content:
                problems.append(f"{target} missing or unfinished")
        else:
            raise ValueError(f"{requirement.id}: unknown proof type {proof!r}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--final", action="store_true", help="fail if anything is still open")
    args = parser.parse_args()

    results = TestResults()
    tests_failed = pytest.main(["-q", "--no-header", str(ROOT / "tests")], plugins=[results]) != 0

    baseline_file = ROOT / "evals" / "baseline.json"
    baseline = json.loads(baseline_file.read_text()) if baseline_file.exists() else {}
    requirements = parse_requirements((ROOT / "docs" / "REQUIREMENTS.md").read_text())

    failures = 0
    print("\nRequirements")
    for requirement in requirements:
        problems = missing_proof(requirement, results, baseline)
        if requirement.done and problems:
            label, failures = "BROKEN", failures + 1
        elif requirement.done:
            label = "proven"
        else:
            label = "open" if problems else "ready"  # ready: proof exists, can be marked done
            failures += args.final
        detail = f"  ({'; '.join(problems)})" if problems else ""
        print(f"  {label:7} {requirement.id:4} {requirement.text}{detail}")

    proven = sum(r.done for r in requirements)
    print(f"\n{proven} of {len(requirements)} marked done, {failures} problem(s)")
    return int(tests_failed or failures > 0)


if __name__ == "__main__":
    sys.exit(main())
