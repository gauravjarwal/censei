"""Reads one report: which tables hold facts, and which text should be searchable."""

import re
from dataclasses import dataclass, field

from censei.contracts import ChunkKind, PlaceKind
from censei.ingest.checks import Value
from censei.ingest.markdown import Block, DocumentSource, split_blocks, split_pages
from censei.ingest.statements import Column, columns_for, parse_number, statement_number
from censei.ontology.model import Ontology

MAX_CHUNK_WORDS = 220
MAX_CHUNK_ROWS = 15
MIN_CHUNK_WORDS = 8
"""Leaves out chapter covers and copyright lines, which match any question about their state."""
MIN_CHART_WORDS = 5
TITLE_LOOKBACK = 4
MAX_CAPTION_CHARS = 150
MAX_CHART_CAPTION_CHARS = 300

FROM_IMAGE = re.compile(
    r"^(this (map|chart|graph|bar)|(a |the )?(\w+ )?(map|legend|photograph|bar chart|line graph|"
    r"pie chart|graph|chart) (of|for|show|titled|depict|display))",
    re.IGNORECASE,
)
CHART_TITLE = re.compile(r"^\W*(graph|map|chart)\W*\d*", re.IGNORECASE)


@dataclass
class ParsedTable:
    page: int
    number: str | None
    title: str
    columns: list[str]
    rows: list[list[str]]
    is_chart_derived: bool


@dataclass
class ParsedChunk:
    page: int
    section: str
    kind: ChunkKind
    text: str


@dataclass
class Report:
    source: DocumentSource
    pages: dict[int, str]
    tables: list[ParsedTable] = field(default_factory=list)
    values: list[Value] = field(default_factory=list)
    chunks: list[ParsedChunk] = field(default_factory=list)
    repeated: list[str] = field(default_factory=list)
    """Titles of statement tables that the report prints a second time."""


def district_rows(table: Block, ontology: Ontology) -> list[tuple[int, str]]:
    """(row index, place id) for each row whose code and name both match a known place.

    Karnataka prints "-" instead of a code for the state itself.
    """
    states = {p.name.lower(): p for p in ontology.places if p.kind == PlaceKind.STATE}
    found = []
    for index, row in enumerate(table.rows):
        code, name = row[0], row[1].lower() if len(row) > 1 else ""
        place = states.get(name) if code == "-" else ontology.place_by_code.get(code)
        if place and place.name.lower() == name:
            found.append((index, place.id))
    return found


def find_number(blocks: list[Block], position: int, title: str) -> str | None:
    """The statement number, printed either in the title or on a line of its own above it."""
    if number := statement_number(title):
        return number
    for block in reversed(blocks[max(0, position - TITLE_LOOKBACK) : position]):
        if block.kind == "table":
            return None
        if number := statement_number(block.text):
            return number
    return None


def find_title(blocks: list[Block], position: int) -> str | None:
    """The nearest text above a table that names a district statement."""
    for block in reversed(blocks[max(0, position - TITLE_LOOKBACK) : position]):
        if block.kind == "table":
            return None
        if block.kind != "image" and columns_for(block.text):
            return block.text
    return None


def is_statement_title(text: str) -> bool:
    """A title, and not a paragraph about the same thing, which has to stay searchable."""
    is_sentence = len(text) >= MAX_CAPTION_CHARS or text.endswith(".")
    return not is_sentence and columns_for(text) is not None


def read_values(
    table: Block, places: list[tuple[int, str]], columns: list[Column], table_index: int, title: str
) -> list[Value]:
    values = []
    for row_index, place in places:
        cells = table.rows[row_index]
        if len(cells) != len(columns) + 2:
            raise ValueError(f"{title}: row {cells[:2]} has {len(cells)} cells")
        for offset, column in enumerate(columns, start=2):
            number = parse_number(cells[offset])
            if number is not None:
                values.append(Value(place, column, number, table_index, row_index, offset))
    return values


def is_contents(table: Block) -> bool:
    """A table of contents, which would match every search and answer nothing."""
    first = " ".join(cell for row in table.rows[:2] for cell in row).lower()
    listed = sum(
        bool(re.match(r"^\W*(statement|map|graph)\W*\d+$", r[0], re.I)) for r in table.rows
    )
    return "preface" in first or listed > len(table.rows) / 2


def has_data(blocks: list[Block], position: int) -> bool:
    """True for an image whose values follow in a table, before any other image or heading."""
    if blocks[position].kind != "image":
        return False
    following = (b.kind for b in blocks[position + 1 :] if b.kind != "text")
    return next(following, None) == "table"


def is_header(row: list[str]) -> bool:
    """Names its columns instead of giving values. A year can be part of a column's name."""
    return not any(re.search(r"\d", re.sub(r"\b(19|20)\d\d\b", "", cell)) for cell in row[1:])


def fills(row: list[str], header: str) -> bool:
    """Has a value for each kind of column, such as Total, Rural and Urban."""
    kinds = {name for name in header.split(" | ")[1:] if name.strip()}
    return sum(bool(cell.strip()) for cell in row[1:]) >= len(kinds)


def table_chunks(rows: list[list[str]], caption: str) -> list[str]:
    """A table as text, in pieces that each start with the caption and the headers that apply.

    Some tables change their headers partway down. Repeating the first one on every piece would
    put values under the wrong column, such as a rural figure under "2011".

    A row between sections that doesn't fill the section's columns goes back to the ones the table
    began with. Madhya Pradesh prints "Child Sex Ratio | 932 | 918" below Total, Rural and Urban,
    but means 2001 and 2011. Karnataka gives three values there, and means the section's columns.
    """
    pieces: list[list[str]] = [[]]
    header: list[str] = []
    first_header: list[str] = []
    after_values = True
    for row in rows:
        line = " | ".join(row)
        if is_header(row):
            header = [line] if after_values else [*header, line]
            after_values = False
            continue
        first_header = first_header or header
        if after_values and row[0] and header != first_header and not fills(row, header[-1]):
            header, after_values = first_header, False
        starts_section = not after_values
        after_values = True
        if len(pieces[-1]) + (len(header) if starts_section else 0) >= MAX_CHUNK_ROWS:
            pieces.append([])
            starts_section = True
        pieces[-1] += [*header, line] if starts_section else [line]
    if not after_values:
        pieces[-1] += header
    return ["\n".join([caption, *piece]) for piece in pieces if piece]


def prose_chunks(paragraphs: list[str]) -> list[str]:
    """Pack paragraphs together up to the size limit, without splitting any of them."""
    chunks: list[list[str]] = []
    size = 0
    for paragraph in paragraphs:
        words = len(paragraph.split())
        if not chunks or size + words > MAX_CHUNK_WORDS:
            chunks.append([])
            size = 0
        chunks[-1].append(paragraph)
        size += words
    return ["\n".join(chunk) for chunk in chunks]


class ReportReader:
    """Walks through a report page by page, sorting its content into facts and searchable text."""

    def __init__(self, source: DocumentSource, ontology: Ontology, pages: dict[int, str]) -> None:
        self.ontology = ontology
        self.report = Report(source, pages)
        self.section = source.title
        self.seen_statements: set[str] = set()
        self.seen_text: set[str] = set()

    def read(self) -> Report:
        for page, text in self.report.pages.items():
            self.read_page(page, split_blocks(text))
        return self.report

    def read_page(self, page: int, blocks: list[Block]) -> None:
        image_text = {b.text for b in blocks if b.kind == "image"}
        with_data = {b.text for i, b in enumerate(blocks) if has_data(blocks, i)}
        paragraphs: list[str] = []
        caption, after_image, chart = self.section, False, ""

        for position, block in enumerate(blocks):
            if block.kind == "table":
                if not self.add_statement(page, blocks, position) and not is_contents(block):
                    title = f"{caption}. {chart}" if chart else caption
                    self.add_other_table(page, block, title, after_image)
            elif block.text in with_data:
                # Kept with its values below, or a search would find the title and not the numbers.
                after_image, chart = True, block.text[:MAX_CHART_CAPTION_CHARS]
            elif block.kind == "image":
                after_image, chart = True, ""
                self.add_chunks(page, ChunkKind.CHART_DERIVED, [block.text])
            elif block.kind == "heading":
                self.add_chunks(page, ChunkKind.PROSE, prose_chunks(paragraphs))
                paragraphs, after_image, chart = [], False, ""
                self.section = caption = block.text or self.section
            elif block.text in image_text or FROM_IMAGE.match(block.text) or after_image:
                self.add_chunks(page, ChunkKind.CHART_DERIVED, [block.text])
            else:
                caption = block.text if len(block.text) < MAX_CAPTION_CHARS else caption
                if not is_statement_title(block.text) and not CHART_TITLE.match(block.text):
                    paragraphs.append(block.text)
        self.add_chunks(page, ChunkKind.PROSE, prose_chunks(paragraphs))

    def add_statement(self, page: int, blocks: list[Block], position: int) -> bool:
        """Load a district table as facts. False if this table isn't one."""
        table = blocks[position]
        places = district_rows(table, self.ontology)
        title = find_title(blocks, position)
        # The table of all Indian states has a similar title, but its shares are shares of India.
        if not title or len(places) < len(table.rows) / 2:
            return False
        columns = columns_for(title) or []
        key = re.sub(r"\W+", "", title).lower()
        if key in self.seen_statements:
            self.report.repeated.append(title)
            return True
        self.seen_statements.add(key)
        index = len(self.report.tables)
        self.report.values.extend(read_values(table, places, columns, index, title))
        self.report.tables.append(
            ParsedTable(
                page=page,
                number=find_number(blocks, position, title),
                title=title,
                columns=["Code", "Place", *(c.label for c in columns)],
                rows=table.rows,
                is_chart_derived=False,
            )
        )
        return True

    def add_other_table(self, page: int, table: Block, caption: str, after_image: bool) -> None:
        header = table.rows[0] if table.rows else [""]
        by_census = header[0].lower() == "census year"  # only charts go back over many censuses
        drawn = after_image or by_census or bool(CHART_TITLE.match(caption))
        self.report.tables.append(ParsedTable(page, None, caption, header, table.rows, drawn))
        kind = ChunkKind.CHART_DERIVED if drawn else ChunkKind.TABLE
        self.add_chunks(page, kind, table_chunks(table.rows, caption))

    def add_chunks(self, page: int, kind: ChunkKind, texts: list[str]) -> None:
        # The reports say "the State", so the passage needs its name to be found by it.
        # Not for charts: most of their titles have it already, and there it made search worse.
        section, least = f"{self.report.source.state}. {self.section}", MIN_CHUNK_WORDS
        if kind == ChunkKind.CHART_DERIVED:
            section, least = self.section, MIN_CHART_WORDS
        for text in texts:
            fingerprint = re.sub(r"\W+", "", text).lower()
            if len(text.split()) >= least and fingerprint not in self.seen_text:
                self.seen_text.add(fingerprint)
                self.report.chunks.append(ParsedChunk(page, section, kind, text))


def read_report(markdown: str, source: DocumentSource, ontology: Ontology) -> Report:
    return ReportReader(source, ontology, split_pages(markdown, source)).read()
