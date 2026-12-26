"""The pictures of report pages, and where on them a quoted source is printed.

A highlight is only given when it is certain. Two of the three reports are scans with no text layer,
so their pages are shown without one.
"""

import gzip
import json
import re
from collections.abc import Collection
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

ROW = re.compile(r"(?:^|[.:] )([^.:;]+): [^:;]+ \d{4}, (?:total|rural|urban)")
CELL = re.compile(r": (-?[\d.,]*\d)(?=;|\. |$)")
ENOUGH = 0.7
"""How much of a passage has to be found on the page before it is marked."""
SHORTEST_RUN = 3


class Box(BaseModel):
    """An area of a page, as shares of its width and height from the top left."""

    left: float
    top: float
    right: float
    bottom: float
    exact: bool = False
    """The very figure that was quoted, not just the row or passage it is in."""


@dataclass(frozen=True)
class Word:
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


class PageImages:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def image(self, report: str, page: int) -> Path | None:
        path = self.folder / report / f"{page:03}.webp"
        return path if path.is_file() else None

    def highlight(
        self, report: str, page: int, snippet: str, figures: Collection[str] = ()
    ) -> list[Box]:
        """Where `snippet` is printed. `figures` are the numbers the answer gave from it."""
        words = _words(self.folder / report / "words.json.gz").get(page, [])
        if row := ROW.search(snippet):
            return _mark_row(words, row[1], CELL.findall(snippet))
        return _mark_passage(words, snippet, {_digits(f) for f in figures})


@lru_cache
def _words(path: Path) -> dict[int, list[Word]]:
    if not path.is_file():
        return {}
    pages = json.loads(gzip.decompress(path.read_bytes()))
    return {int(page): [Word(*word) for word in words] for page, words in pages.items()}


def _mark_row(words: list[Word], place: str, cells: list[str]) -> list[Box]:
    name = [_plain(part) for part in place.split() if _plain(part)]
    found = []
    for line in _lines(words):
        texts = [w.text for w in line]
        plain = [_plain(t) for t in texts]
        named = any(plain[i : i + len(name)] == name for i in range(len(plain)))
        if named and all(cell in texts for cell in cells):
            found.append(line)
    if len(found) != 1 or not cells:
        return []
    [line] = found
    texts = [w.text for w in line]
    # A figure printed twice in the row could be either one, so only the row is marked.
    return [_around(line)] + [
        _around([w], exact=True) for w in line if w.text in cells and texts.count(w.text) == 1
    ]


def _mark_passage(words: list[Word], snippet: str, figures: set[str]) -> list[Box]:
    printed = [w for w in words if _plain(w.text)]
    quoted = [plain for part in snippet.split() if (plain := _plain(part))]
    matches = SequenceMatcher(None, [_plain(w.text) for w in printed], quoted, autojunk=False)
    runs = [m for m in matches.get_matching_blocks() if m.size >= SHORTEST_RUN]
    if not quoted or sum(m.size for m in runs) < ENOUGH * len(quoted):
        return []
    marked = [word for m in runs for word in printed[m.a : m.a + m.size]]
    exact = [w for w in marked if _digits(w.text) in figures]
    return [_around(line) for line in _lines(marked)] + [_around([w], exact=True) for w in exact]


def _lines(words: list[Word]) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: w.middle):
        if lines and lines[-1][0].top < word.middle < lines[-1][0].bottom:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.left) for line in lines]


def _around(words: list[Word], exact: bool = False) -> Box:
    return Box(
        left=min(w.left for w in words),
        top=min(w.top for w in words),
        right=max(w.right for w in words),
        bottom=max(w.bottom for w in words),
        exact=exact,
    )


def _digits(text: str) -> str:
    """`9,844,439,` and `9844439` are the same figure. Empty if there is none."""
    return found[0].replace(",", "") if (found := re.search(r"\d(?:[\d,.]*\d)?", text)) else ""


def _plain(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()
