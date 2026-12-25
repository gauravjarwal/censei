"""Scores saved runs again by today's golden answers and rules. No model is called.

Only totals are printed, so no failed test question is named.
Run from the project folder: uv run python -m evals.trials.rescore
"""

import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from evals.golden import questions
from evals.live import score_key_facts

type Record = dict[str, Any]
RUNS = Path("evals/runs")
GOLDEN = {q.id: q for q in questions()}


def load(name: str) -> list[Record]:
    [path] = RUNS.glob(f"*-{name}.json")
    records: list[Record] = json.loads(path.read_text())["records"]
    return records


def scores_today(record: Record) -> dict[str, Any]:
    """Rescores what a run holds enough for: key facts, and page numbers in citations.

    A value can be inside a chart or table, which isn't saved in a run, so its score is kept.
    """
    question, scores = GOLDEN[record["id"]], dict(record["scores"])
    scores["key_facts"] = score_key_facts(question, record["text"])
    if scores["citation"] is False and question.numbers:
        # The page of a cited source now counts as shown.
        pages = {int(p) for cited in record["cited"] for p in re.findall(r" p(\d+)", cited)}
        scores["citation"] = all(n in pages for n in question.numbers)
    checks = ("value", "citation", "refusal", "tools", "artifact")
    parts = [scores[c] for c in checks if scores[c] is not None]
    if scores["key_facts"] is not None:
        parts.append(scores["key_facts"] >= 0.8)
    return scores | {"passed": all(parts)}


def show(name: str, records: list[Record]) -> None:
    for split in ("dev", "test"):
        by_repeat = defaultdict(list)
        for record in records:
            if record["split"] == split:
                by_repeat[record["repeat"]].append(scores_today(record)["passed"])
        if rates := [mean(passed) for passed in by_repeat.values()]:
            print(f"{name:26} {split:5} {mean(rates):.3f} ({min(rates):.3f} to {max(rates):.3f})")


def main() -> None:
    full = load("v4-full")
    show("v1 to v3, before", load("v3-full"))
    show("v1 to v3, after", [r for r in full if r["added_in"] != "v4"])
    show("v4, before", load("v4-before"))
    show("v4, after", [r for r in full if r["added_in"] == "v4"])
    show("everything, after", full)


if __name__ == "__main__":
    main()
