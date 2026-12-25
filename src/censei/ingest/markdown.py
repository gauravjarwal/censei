"""Splits a report's markdown into pages with correct PDF page numbers, then into blocks."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

MARKER = re.compile(r"^(?:\{(\d+)\}-*|<!--\s*page\s+(\d+)\s*-->)\s*$")
SKIPPED = re.compile(r"Skipped:\s*\[([\d,\s]*)\]")
IMAGE = re.compile(r"^!\[(.*)\]\([^)]*\)\s*$", re.DOTALL)


IMAGE_START_TO_END = re.compile(r"!\[.*?\]\([^)\s]*\)", re.DOTALL)
EMBEDDED_TABLE = re.compile(r"<table.*?</table>", re.DOTALL)


class PageMapping(StrEnum):
    MARKER_PLUS_ONE = "marker_plus_one"
    SKIPPED_LIST = "skipped_list"


class DocumentSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    slug: str
    title: str
    state: str
    page_count: int
    page_mapping: PageMapping
    pages_without_text_layer: Literal["all"] | list[int]
    drive_id: str
    pdf_sha256: str

    def has_text_layer(self, page: int) -> bool:
        without = self.pages_without_text_layer
        return without != "all" and page not in without


def load_sources(path: Path) -> list[DocumentSource]:
    return [DocumentSource.model_validate(item) for item in yaml.safe_load(path.read_text())]


def clean(cell: str) -> str:
    """Plain text of a markdown line or table cell."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>|\*\*?|`", " ", cell)).strip(" #")


@dataclass
class Block:
    """A paragraph, heading, image description or table, in reading order."""

    kind: Literal["text", "heading", "image", "table"]
    text: str
    rows: list[list[str]] = field(default_factory=list)


def split_pages(markdown: str, source: DocumentSource) -> dict[int, str]:
    """Text of each page, by real PDF page number."""
    parts: list[tuple[int, list[str]]] = []
    for line in markdown.splitlines():
        if marker := MARKER.match(line):
            parts.append((int(marker[1] or marker[2]), []))
        elif parts:
            parts[-1][1].append(line)

    if source.page_mapping == PageMapping.MARKER_PLUS_ONE:
        numbers = [marker + 1 for marker, _ in parts]
    else:
        listed = SKIPPED.search(markdown)
        if not listed:
            raise ValueError(f"{source.slug}: the header has no list of skipped pages")
        skipped = {int(n) for n in listed[1].split(",")}
        numbers = [page for page in range(1, source.page_count + 1) if page not in skipped]

    if len(numbers) != len(parts) or numbers != sorted(set(numbers)):
        raise ValueError(f"{source.slug}: {len(parts)} markers don't fit {len(numbers)} pages")
    if numbers and numbers[-1] > source.page_count:
        raise ValueError(f"{source.slug}: page {numbers[-1]} is past the end of the PDF")
    return {n: "\n".join(lines).strip() for n, (_, lines) in zip(numbers, parts, strict=True)}


def on_one_line(image: re.Match[str]) -> str:
    """Some descriptions run over many lines and repeat the table that follows them."""
    return " ".join(EMBEDDED_TABLE.sub(" ", image[0]).split())


def split_blocks(page: str) -> list[Block]:
    page = IMAGE_START_TO_END.sub(on_one_line, page)
    blocks: list[Block] = []
    paragraph: list[str] = []

    def end_paragraph() -> None:
        if text := clean(" ".join(paragraph)):
            blocks.append(Block("text", text))
        paragraph.clear()

    for line in page.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            end_paragraph()
            cells = [clean(c) for c in stripped.strip("|").split("|")]
            if not blocks or blocks[-1].kind != "table":
                blocks.append(Block("table", ""))
            if set("".join(cells)) - set("-: "):
                blocks[-1].rows.append(cells)
        elif not stripped:
            end_paragraph()
        elif stripped.startswith("#"):
            end_paragraph()
            blocks.append(Block("heading", clean(stripped)))
        elif image := IMAGE.match(stripped):
            end_paragraph()
            blocks.append(Block("image", clean(image[1])))
        else:
            if re.match(r"^([-*•]|\(?[a-z0-9]{1,3}[.)])\s", stripped):
                end_paragraph()
            paragraph.append(stripped)
    end_paragraph()
    return blocks
