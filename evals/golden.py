"""Reads the golden set. Its answers come from the PDF pages, never from our own parser."""

import re
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from censei.contracts import Residence, Sex

VERSION = "v2"
"""Everything in v1, which is frozen, and the questions that v2 adds."""
FOLDER = Path(__file__).parent / "golden"

Split = Literal["dev", "test"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GoldenFact(Strict):
    """A table cell, and the PDF page it was read from."""

    place: str
    measure: str
    value: Decimal
    page: int
    year: int = 2011
    residence: Residence = Residence.TOTAL
    sex: Sex = Sex.PERSONS


class Evidence(Strict):
    document: str
    page: int
    phrase: str


class Question(Strict):
    id: str
    added_in: str = "v1"
    split: Split
    category: str
    question: str
    before: list[str] = Field(default_factory=list)
    """Earlier questions in the same conversation."""
    document: str | None = None
    brief_example: bool = False
    refuse: bool = False
    artifact: Literal["chart", "table"] | None = None
    numbers: list[Decimal] = Field(default_factory=list)
    either: list[Decimal] = Field(default_factory=list)
    """Different ways to print one answer. One of them is enough."""
    mentions: list[str] = Field(default_factory=list)
    forbid: list[str] = Field(default_factory=list)
    """Known wrong claims."""
    no_claim: bool = False
    """The answer says nothing about the census, so it needs no source."""
    key_facts: list[str] = Field(default_factory=list)
    facts: list[GoldenFact] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    note: str = ""


class SearchQuestion(Strict):
    id: str
    split: Split
    query: str
    evidence: list[Evidence]


def questions() -> list[Question]:
    return [
        Question.model_validate(item | {"added_in": version})
        for version in ("v1", VERSION)
        for item in yaml.safe_load((FOLDER / version / "questions.yaml").read_text())
    ]


def search_questions() -> list[SearchQuestion]:
    items = yaml.safe_load((FOLDER / "v1" / "retrieval.yaml").read_text())
    return [SearchQuestion.model_validate(item) for item in items]


def plain(text: str) -> str:
    """For comparing quotes: ignores case, spacing and punctuation."""
    return re.sub(r"\W+", "", text).lower()
