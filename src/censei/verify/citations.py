"""Checks that every claim in an answer has a source, and that its numbers are in that source.

An answer is checked line by line. A line's numbers must appear in the evidence cited on that line,
or, if it cites nothing, in the evidence cited by its paragraph or table.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from censei.contracts import AnswerStatus

REFS = re.compile(r"\[([SR]\d+(?:\s*[,;]\s*[SR]\d+)*)\]")
NUMBER = re.compile(
    r"(?<![\w.,])(\d[\d,]*(?:\.\d+)?)(?!\w)(?:\s*(thousand|lakh|million|crore|billion)s?\b)?", re.I
)
SCALE = {
    "": 1,
    "thousand": 10**3,
    "lakh": 10**5,
    "million": 10**6,
    "crore": 10**7,
    "billion": 10**9,
}
# Numbers that are names, not claims: census years, spans of years, the 0-6 age group, "per 1000".
NOT_CLAIMS = re.compile(
    r"\b(?:19|20)\d\d\s*[-\u2013/]\s*(?:\d{4}|\d\d)\b|\b(?:1991|2001|2011)\b"
    r"|\b0\s*[-\u2013]\s*6\b"
    r"|\bper\s+(?:1,?000|100)\b|^\s*\d+[.)]\s"
    # A rank in the first column of a table, and the number of a quoted section heading.
    r"|^\s*\|\s*\d{1,3}\s*\|(?=\s*[^\W\d])|(?<=[\"\u201c])\d{1,2}\.\s+(?=[A-Z])",
    re.I,
)
UNIT_IN_TITLE = re.compile(r"\bin\s+(thousand|lakh|million|crore|billion)s?\b", re.I)
ABOUT = re.compile(r"(?:\b(?:about|around|roughly|nearly|approximately|some)|~)\s*$", re.I)
ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
WORD_NUMBER = re.compile(
    rf"\b(?:({'|'.join(TENS)})(?:[\s-]({'|'.join(ONES[1:10])}))?|({'|'.join(ONES)}))"
    r"(?=\s+(?:per\s?cent|%|thousand|lakh|million|crore|billion)\b)",
    re.I,
)
# What the answer left out is about our work, not about the census. It has no source to name.
NOT_DONE = re.compile(
    r"^\W*(?:(?:what\s+)?I\s+(?:didn['\u2019]t|did\s+not|haven['\u2019]t|couldn['\u2019]t|could\s+not)"
    r"|not\s+checked)\b",
    re.I,
)
# Sentences that say what is missing, or speak to the user. The rest of a partial answer or a
# refusal is a claim like any other.
TO_THE_USER = re.compile(r"\b(?:I|you|your)\b", re.I)
# How a clarifying question helps the user to answer it. Its numbers are still checked.
HELPS_TO_ASK = re.compile(
    r"^\W*(?:for example|e\.g\.|such as|please|name|tell|say|give|pick|choose)\b"
    r"|^\W*(?:the|these|all)\s+(?:\w+\s+)?reports?\s+have\s+(?:many|several)\b",
    re.I,
)
ASKS = re.compile(r"\?[\"'\u201d\u2019)*]*$")
# What the reports are about, which helps someone ask a better question.
SCOPE = re.compile(
    r"^\W*(?:the|these|all)\s+(?:\w+\s+)?reports?\s+(?:only\s+)?(?:cover|include)", re.I
)
PAGE = re.compile(r"\bp(?:ages?|\.)?\s?(\d+)\b", re.I)
MISSING = re.compile(
    r"\b(?:no|not|none|neither|nor|cannot|missing|without|only)\b|n['\u2019]t\b", re.I
)
IN_THE_REPORTS = re.compile(
    r"\b(?:reports?|documents?|text|data|figures?|values?|tables?|charts?|census|available|given|"
    r"covered|covers?|found|listed|mentioned|published|included|provided)\b",
    re.I,
)
TOOL_AS_REF = re.compile(r"\[([a-z]+_[a-z_]+)\]")
NO_PAGES: Mapping[str, int] = {}
HEADING = re.compile(r"^\s*(?:#+\s.*|\*\*[^*]+\*\*:?)\s*$")
TABLE_FRAME = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


@dataclass(frozen=True)
class Problem:
    line: int
    message: str


@dataclass(frozen=True)
class Number:
    value: Decimal
    tolerance: Decimal
    """Half of the last digit shown, so 51.8 matches a printed 51.83."""
    text: str


def refs_in(text: str) -> list[str]:
    """Every reference, once, in order."""
    found = (ref for group in REFS.findall(text) for ref in re.split(r"\s*[,;]\s*", group))
    return list(dict.fromkeys(found))


def in_digits(match: re.Match[str]) -> str:
    """`ninety-two` as `92`."""
    tens, extra, small = (part and part.lower() for part in match.groups())
    if small:
        return str(ONES.index(small))
    return str((TENS.index(tens) + 2) * 10 + (ONES.index(extra) if extra else 0))


def numbers_in(text: str) -> list[Number]:
    """Numbers in digits, and those in words when a unit follows, such as `ninety percent`."""
    numbers = []
    text = WORD_NUMBER.sub(in_digits, text)
    for match in NUMBER.finditer(text):
        digits, word = match[1], match[2] or ""
        plain = digits.rstrip(",").replace(",", "")
        scale = SCALE[word.lower()]
        decimals = len(plain.partition(".")[2])
        last_digit = Decimal(1) / Decimal(10) ** decimals
        if not decimals and ABOUT.search(text[: match.start()]):
            # "about 373,700" is openly rounded to hundreds, so its zeros claim nothing.
            last_digit = (
                Decimal(10) ** (len(plain) - len(plain.rstrip("0"))) if int(plain) else Decimal(1)
            )
        numbers.append(
            Number(Decimal(plain) * scale, last_digit / 2 * scale, f"{digits} {word}".strip(" ,"))
        )
    return numbers


def numbers_shown(snippet: str) -> list[Number]:
    """A source may name its unit once, as in "Population (in lakhs)", and then print 368.0."""
    found = numbers_in(snippet)
    units = {SCALE[word.lower()] for word in UNIT_IN_TITLE.findall(snippet)}
    return found + [
        Number(n.value * unit, n.tolerance * unit, n.text) for unit in units for n in found
    ]


def supported(number: Number, evidence: list[Number]) -> bool:
    return any(abs(number.value - known.value) <= number.tolerance for known in evidence)


def blocks(lines: list[str]) -> list[list[int]]:
    """Line numbers of each paragraph, list or table."""
    found: list[list[int]] = [[]]
    for index, line in enumerate(lines):
        if line.strip():
            found[-1].append(index)
        elif found[-1]:
            found.append([])
    return [block for block in found if block]


def check(
    text: str,
    status: AnswerStatus,
    evidence: dict[str, str],
    question: str,
    chat: str = "",
    *,
    pages: Mapping[str, int] = NO_PAGES,
) -> list[Problem]:
    """`pages` maps references to the PDF page they are on, so an answer may name it.

    `evidence` maps each known reference to its snippet. An empty result means it passed.

    `chat` is what the user said earlier, and code that has nothing to do with the census. Only a
    reply that makes no claim about the reports may take numbers from it.
    """
    lines = text.splitlines()
    if status == AnswerStatus.NO_CLAIM:
        return check_no_claim(lines, evidence, f"{question}\n{chat}", pages)
    problems = []
    all_refs = refs_in(text)
    if status == AnswerStatus.ANSWERED and not all_refs:
        problems.append(Problem(0, "There are no citations. Put references such as [S1] in it."))
        return problems

    asked = numbers_in(question)
    paragraphs = blocks(lines)
    for position, block in enumerate(paragraphs):
        block_refs = refs_in("\n".join(lines[i] for i in block))
        is_table = any(lines[i].lstrip().startswith("|") for i in block)
        if is_table and not block_refs:  # its sources may be named just above or below it
            near = paragraphs[max(position - 1, 0) : position + 2]
            block_refs = refs_in("\n".join(lines[i] for part in near for i in part))
        for i in block:
            line = lines[i]
            if TABLE_FRAME.match(line):
                continue
            refs = refs_in(line) or (all_refs if HEADING.match(line) else block_refs)
            if unknown := [ref for ref in refs_in(line) if ref not in evidence]:
                problems.append(Problem(i, f"{', '.join(unknown)} doesn't exist."))
                continue
            if tool := TOOL_AS_REF.search(line):
                problems.append(Problem(i, f"{tool[1]} is not a reference. Leave it out."))
                continue
            snippets = [evidence[ref] for ref in refs if ref in evidence]
            known = [n for snippet in snippets for n in numbers_shown(snippet)]
            claims = claims_in(line, {pages[ref] for ref in refs if ref in pages})
            # The user's own number may be repeated, but not confirmed: "Yes, it was 62% [S1]"
            # needs 62 in S1. "No, it was 51.83%, not 62% [S1]" has something from S1 beside it.
            if not refs or any(supported(n, known) for n in claims):
                known += asked
            if missing := [n.text for n in claims if not supported(n, known)]:
                where = f"in {', '.join(refs)}" if refs else "backed by any reference"
                problems.append(Problem(i, f"{', '.join(missing)} is not {where}."))
            elif not refs and needs_source(line, status):
                problems.append(Problem(i, "This claim has no reference."))
    return problems


def claims_in(line: str, pages: set[int]) -> list[Number]:
    """Numbers that need a source. The page a cited source is on is right by definition."""
    line = REFS.sub(" ", line)
    line = PAGE.sub(lambda m: " " if int(m[1]) in pages else m[0], line)
    return numbers_in(NOT_CLAIMS.sub(" ", line))


def check_no_claim(
    lines: list[str], evidence: dict[str, str], chat: str, pages: Mapping[str, int]
) -> list[Problem]:
    """Small talk, or talk about the chat itself. Nothing to cite, but still no new numbers."""
    problems = []
    for i, line in enumerate(lines):
        refs = refs_in(line)
        if unknown := [ref for ref in refs if ref not in evidence]:
            problems.append(Problem(i, f"{', '.join(unknown)} doesn't exist."))
        known = numbers_in("\n".join([chat, *(evidence[ref] for ref in refs if ref in evidence)]))
        claims = claims_in(line, {pages[ref] for ref in refs if ref in pages})
        if missing := [n.text for n in claims if not supported(n, known)]:
            problems.append(
                Problem(
                    i,
                    f"{', '.join(missing)} did not come from the user. If it is a figure from the "
                    "reports, cite its reference, also when you gave it earlier.",
                )
            )
    return problems


def needs_source(line: str, status: AnswerStatus) -> bool:
    """Every claim must be sourced. Saying what is missing, or asking something, isn't a claim."""
    if HEADING.match(line) or NOT_DONE.match(line) or line.rstrip().endswith(":"):
        return False
    if status == AnswerStatus.ANSWERED:
        return not line.rstrip().endswith("?")
    sentences = re.split(r"(?<=[.!?])\s+", line.strip())
    if status == AnswerStatus.NEEDS_CLARIFICATION:
        sentences = [s for s in sentences if not (HELPS_TO_ASK.match(s) or ASKS.search(s))]
    return any(not is_about_the_gap(s) for s in sentences)


def is_about_the_gap(sentence: str) -> bool:
    """`Odisha has no coastal districts` is a claim. `The reports have no figure for it` isn't."""
    if sentence.endswith("?") or TO_THE_USER.search(sentence) or SCOPE.match(sentence):
        return True
    return bool(MISSING.search(sentence) and IN_THE_REPORTS.search(sentence))


def explain(text: str, problems: list[Problem]) -> str:
    """What to send back to the model."""
    lines = text.splitlines() or [""]
    found = "\n".join(f'- "{lines[p.line].strip()[:200]}": {p.message}' for p in problems)
    return (
        f"The citation check rejected this answer:\n{found}\n"
        "Cite the reference that contains each number, on the same line. Get a number you worked "
        "out yourself from run_python and cite its R reference. Keep a line that sums up the "
        "rest by adding the references behind it. Delete only what you can't support."
    )


def without(text: str, problems: list[Problem]) -> str:
    """The answer with every line that failed taken out."""
    failed = {p.line for p in problems}
    kept = [line for i, line in enumerate(text.splitlines()) if i not in failed]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def keep_supported(
    text: str,
    status: AnswerStatus,
    evidence: dict[str, str],
    question: str,
    chat: str = "",
    *,
    pages: Mapping[str, int] = NO_PAGES,
) -> str:
    """What is left once every failed line is gone. Checked again after each cut, because a line
    may have leaned on a reference in the line that was removed."""
    while text and (problems := check(text, status, evidence, question, chat, pages=pages)):
        text = without(text, problems)
    return text
