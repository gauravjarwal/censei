"""Picks the claims a person labels, to find out whether the judge can be trusted.

    python -m evals.judge.claims evals/runs/<run>.json

Real answers are nearly always right, and a judge that says yes to everything would look perfect.
So some claims are altered here by a fixed rule. Neither the person nor the judge is told which.
"""

import argparse
import json
import random
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from censei.verify.citations import HEADING, TABLE_FRAME, blocks, refs_in

HERE = Path(__file__).parent
CLAIMS = HERE / "claims.json"
REAL, ALTERED = 30, 20
SEED = 20261226
SWAPS = [
    ("2011", "2001"), ("highest", "lowest"), ("rural", "urban"), ("female", "male"),
    ("increased", "decreased"), ("rose", "fell"), ("higher", "lower"), ("more", "fewer"),
    ("above", "below"), ("all", "some"), ("Karnataka", "Odisha"), ("main", "marginal"),
]  # fmt: skip


class Source(BaseModel):
    ref: str
    document: str | None
    page: int | None
    text: str

    @property
    def where(self) -> str:
        return f"{self.document} report, page {self.page}" if self.page else "calculation"


class Claim(BaseModel):
    id: str
    question: str
    text: str
    """One line of an answer. A table row comes with the table's header."""
    sources: list[Source]
    altered: str | None = None
    """What was changed. Never shown while labelling."""


def claims_of(record: dict[str, Any]) -> list[Claim]:
    """Each line that cites something, with what it cites. The same unit the code check uses."""
    known = {source["ref"]: Source.model_validate(source) for source in record["evidence"]}
    lines = record["text"].splitlines()
    found = []
    for block in blocks(lines):
        block_refs = refs_in("\n".join(lines[i] for i in block))
        is_table = lines[block[0]].lstrip().startswith("|")
        for i in block:
            line = lines[i].strip()
            if TABLE_FRAME.match(line) or HEADING.match(line) or (is_table and i == block[0]):
                continue
            sources = [known[ref] for ref in refs_in(line) or block_refs if ref in known]
            text = f"{lines[block[0]].strip()}\n{line}" if is_table else line
            if sources:
                found.append(
                    Claim(
                        id=f"{record['id']}.{record['repeat']}.{i}",
                        question=record["question"],
                        text=text,
                        sources=sources,
                    )
                )
    return found


def alter(claim: Claim, rng: random.Random) -> Claim | None:
    """The claim with one word changed for its opposite. None if no rule fits."""
    body = claim.text.rpartition("\n")[2]
    options = [
        (old, new)
        for pair in SWAPS
        for old, new in (pair, pair[::-1])
        if re.search(rf"\b{old}\b", body)
    ]
    if not options:
        return None
    old, new = rng.choice(options)
    changed = re.sub(rf"\b{old}\b", new, body, count=1)
    text = claim.text.removesuffix(body) + changed
    return claim.model_copy(update={"text": text, "altered": f"{old} -> {new}"})


def pick(records: list[dict[str, Any]]) -> list[Claim]:
    """At most one claim from each question, so that no kind of answer dominates."""
    rng = random.Random(SEED)  # noqa: S311
    by_question: dict[str, list[Claim]] = {}
    for record in records:
        if record.get("evidence") and record["split"] == "dev":
            by_question.setdefault(record["id"], []).extend(claims_of(record))
    chosen = [rng.choice(claims) for claims in by_question.values() if claims]
    rng.shuffle(chosen)
    altered: list[Claim] = []
    real: list[Claim] = []
    for claim in chosen:
        changed = alter(claim, rng) if len(altered) < ALTERED else None
        if changed:
            altered.append(changed)
        elif len(real) < REAL:
            real.append(claim)
    picked = real + altered
    rng.shuffle(picked)
    return picked


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    records = json.loads(parser.parse_args().run.read_text())["records"]
    if CLAIMS.exists():
        raise SystemExit(f"{CLAIMS} exists. Labels belong to it, so it is never replaced.")
    picked = pick(records)
    CLAIMS.write_text(json.dumps([c.model_dump() for c in picked], indent=1) + "\n")
    print(f"{len(picked)} claims, {sum(c.altered is not None for c in picked)} of them altered")


if __name__ == "__main__":
    main()
