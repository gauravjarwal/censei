"""Reading the real reports: right pages, right meaning, and checks that catch mistakes."""

from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from censei.contracts import CheckStatus, Residence, Sex
from censei.ingest.checks import check
from censei.ingest.markdown import load_sources, split_pages
from censei.ingest.report import Report, read_report, table_chunks
from censei.ingest.statements import Column, columns_for, parse_number
from censei.ontology.model import load_ontology

DATA = Path(__file__).resolve().parents[2] / "data"
ONTOLOGY = load_ontology(DATA / "ontology.yaml")

# Read from the PDF pages, not from our parser.
STATEMENT_PAGES = {
    "karnataka": {"1": 23, "7": 32, "19": 50, "22": 55, "36": 70, "37": 71, "48": 82},
    "madhya_pradesh": {"1": 21, "19": 65, "25": 87, "26": 88, "27": 89, "30": 93, "48": 116},
    "odisha": {"1": 13, "11": 67, "19": 82, "48": 131},
}


@pytest.fixture(scope="module")
def reports() -> dict[str, Report]:
    return {
        source.slug: read_report(
            (DATA / "markdown" / f"{source.slug}.md").read_text(), source, ONTOLOGY
        )
        for source in load_sources(DATA / "documents.yaml")
    }


def value(report: Report, place: str, column: Column) -> Decimal:
    return next(v.number for v in report.values if v.place == place and v.column == column)


@pytest.mark.parametrize("slug", STATEMENT_PAGES)
def test_statements_are_on_their_real_pdf_page(reports, slug):
    found = {t.number: t.page for t in reports[slug].tables if t.number}
    assert {n: found[n] for n in STATEMENT_PAGES[slug]} == STATEMENT_PAGES[slug]


def test_every_report_has_all_48_statements_with_every_district(reports):
    districts = {"karnataka": 30, "madhya_pradesh": 50, "odisha": 30}
    for slug, report in reports.items():
        numbers = [t.number for t in report.tables if t.number]
        assert sorted(numbers, key=int) == [str(n) for n in range(1, 49)], slug
        per_table = Counter(v.table for v in report.values)
        rows = {t: len({v.row_index for v in report.values if v.table == t}) for t in per_table}
        numbered = [i for i, t in enumerate(report.tables) if t.number]
        assert {rows[i] for i in numbered} == {districts[slug] + 1}, slug  # districts + the state


def test_known_values(reports):
    """Spot values quoted in the reports' own prose or read from the PDF text."""
    karnataka, mp = reports["karnataka"], reports["madhya_pradesh"]
    assert value(karnataka, "yadgir", Column("literacy_rate", 2011)) == Decimal("51.83")
    assert value(karnataka, "karnataka", Column("population", 2011)) == 61095297
    assert value(karnataka, "udupi", Column("sc_share", 2011)) == Decimal("6.41")
    women = Column("main_workers", 2011, Residence.RURAL, Sex.FEMALES)
    assert value(mp, "sheopur", women) == 39302
    assert value(mp, "sheopur", Column("main_workers_share", 2001)) == Decimal("66.5")


def test_all_printed_values_agree_with_each_other(reports):
    for slug, report in reports.items():
        assert check(report.values, ONTOLOGY) == [], slug
        assert CheckStatus.PASSED in {v.status for v in report.values}


@pytest.mark.parametrize(
    ("column", "wrong", "reason"),
    [
        (Column("population", 2011), Decimal(1174272), "rural + urban"),
        (Column("literacy_rate", 2011), Decimal("52.83"), "literates aged 7+"),
        (Column("sex_ratio", 2011), Decimal(998), "females per 1000 males"),
        (Column("cultivators_share", 2011), Decimal("99.9"), "share"),
        (Column("total_workers", 2011), Decimal(5), "sum of parts"),
    ],
)
def test_a_planted_mistake_is_caught(column, wrong, reason):
    source = load_sources(DATA / "documents.yaml")[0]
    report = read_report((DATA / "markdown" / "karnataka.md").read_text(), source, ONTOLOGY)
    planted = [v for v in report.values if v.place == "yadgir" and v.column == column]
    for item in planted:
        item.number = wrong

    problems = check(report.values, ONTOLOGY)

    assert any(p.startswith("yadgir") and reason in p for p in problems)
    assert {v.status for v in planted} == {CheckStatus.FAILED}


def test_swapped_tables_are_caught(reports):
    """Male figures loaded as female figures: each row still adds up, but not across tables."""
    source = load_sources(DATA / "documents.yaml")[1]
    text = (DATA / "markdown" / "madhya_pradesh.md").read_text()
    text = text.replace(": 2011 (MALES)", ": 2011 (X)").replace(
        ": 2011 (FEMALES)", ": 2011 (MALES)"
    )
    report = read_report(text.replace(": 2011 (X)", ": 2011 (FEMALES)"), source, ONTOLOGY)
    assert len(check(report.values, ONTOLOGY)) > 50


def test_the_repeated_chapter_is_loaded_once(reports):
    assert len(reports["odisha"].repeated) == 10


@pytest.mark.parametrize(
    ("title", "first"),
    [
        ("Statement 4 : Sex Ratio (Number of females per 1000 males) by residence", "sex_ratio"),
        ("Sex Ratio among Scheduled Tribes by residence : 2001 - 2011", "st_sex_ratio"),
        ("Child Sex Ratio (0-6 years) by residence", "child_sex_ratio"),
        ("Marginal Workers (3-6 months) and percentage to total", "marginal_3_6_months"),
        ("Marginal Workers and percentage to Total Workers", "marginal_workers"),
    ],
)
def test_titles_decide_what_a_table_means(title, first):
    columns = columns_for(title)
    assert columns is not None
    assert columns[0].measure == first
    assert columns[0].sex == Sex.PERSONS


def test_both_comma_styles_are_read():
    assert parse_number("6,10,95,297") == parse_number("61,095,297") == 61095297
    assert parse_number("-0.26") == Decimal("-0.26")
    assert parse_number("-") is None
    with pytest.raises(ValueError, match="not a number"):
        parse_number("12.3x")


def test_wrong_page_counts_are_refused():
    source = load_sources(DATA / "documents.yaml")[0].model_copy(update={"page_count": 80})
    with pytest.raises(ValueError, match="markers don't fit"):
        split_pages((DATA / "markdown" / "karnataka.md").read_text(), source)


def test_a_split_table_keeps_each_value_under_its_own_header():
    """The state tables switch from years to total, rural and urban partway down."""
    rows = [["", "2001", "2011"], *[[f"Towns {n}", "1", "2"] for n in range(14)]]
    rows += [["Decadal change 2001-2011", "Absolute", ""], ["", "Total", "Rural"]]
    rows += [["Persons", "50", "60"], *[[f"Group {n}", "3", "4"] for n in range(20)]]
    first, second, third = table_chunks(rows, "KARNATAKA")
    assert "2001 | 2011" in first
    for later in (second, third):
        assert later.startswith(
            "KARNATAKA\nDecadal change 2001-2011 | Absolute | \n | Total | Rural\n"
        )
        assert "2001 | 2011" not in later
    values = [line for piece in (first, second, third) for line in piece.splitlines()]
    assert all(" | ".join(row) in values for row in rows)


def test_a_row_between_sections_keeps_the_years_it_was_printed_with(reports):
    """Madhya Pradesh p17: 932 is the child sex ratio of 2001 and 918 that of 2011. Under "Total",
    932 was given as the figure for 2011. Karnataka p16 looks the same, and means total and rural.
    """

    def above(state: str, page: int, row: str) -> str:
        [text] = [c.text for c in reports[state].chunks if c.page == page and row in c.text]
        lines = text.splitlines()
        return lines[lines.index(row) - 1]

    child = above("madhya_pradesh", 17, "Child Sex Ratio |  | 932 | 918 |  |  |  | ")
    assert child == " |  | 2001 | 2011 | Increase |  |  | "
    both = above("madhya_pradesh", 17, "Sex Ratio |  | 919 | 931 |  |  |  | ")
    assert both == " |  | 2001 | 2011 | Increase |  |  | "
    assert "2001" not in above("karnataka", 16, "Child Sex Ratio |  | 948 | 950 | 946 |  |  | ")


def test_a_chart_is_stored_with_its_title_and_its_numbers_together(reports):
    """Kept apart, a search found the title and the agent said the numbers weren't there."""
    [chunk] = [
        c
        for c in reports["odisha"].chunks
        if c.page == 14 and "Population (in lakhs) by residence: 1961-2011" in c.text
    ]
    assert "1961 | 175.5 | 164.4 | 11.1" in chunk.text
    assert "2011 | 419.7 | 349.7 | 70.0" in chunk.text


def test_numbers_read_from_charts_are_marked_even_after_a_long_description(reports):
    """Odisha p59 describes its charts over many lines. One misreads a district as Ajmer."""
    for report in reports.values():
        for chunk in report.chunks:
            if "Ajmer" in chunk.text or "Census year | " in chunk.text:
                assert chunk.kind == "chart_derived", (chunk.page, chunk.text[:80])
    rural, urban = (
        next(c.text for c in reports["odisha"].chunks if c.page == 59 and f"2011 ({r})" in c.text)
        for r in ("RURAL", "URBAN")
    )
    assert "ODISHA | 13.2" in rural
    assert "ODISHA | 10.8" in urban


def test_a_paragraph_that_mentions_a_statement_stays_searchable(reports):
    """Taken for titles, 20 paragraphs on children and the sex ratio were missing from search."""
    for state, page, phrase in (
        ("karnataka", 8, "Sex Ratio is defined as the number of females"),
        ("karnataka", 9, "nominal increase of 2 points from 946"),
        ("madhya_pradesh", 9, "increased marginally by 27,181"),
        ("odisha", 8, "fall in child sex ratio"),
    ):
        texts = [c.text for c in reports[state].chunks if c.page == page and c.kind == "prose"]
        assert any(phrase in text for text in texts), (state, page, phrase)


def test_statement_titles_and_chapter_covers_are_not_passages(reports):
    prose = [c.text for r in reports.values() for c in r.chunks if c.kind == "prose"]
    assert not any("by residence : 2011 (PERSONS)" in text for text in prose)
    assert not any("(Population, Size and Decadal Change)" in text for text in prose)


def test_every_passage_of_printed_text_names_its_state(reports):
    for report in reports.values():
        printed = [c for c in report.chunks if c.kind != "chart_derived"]
        assert all(c.section.startswith(f"{report.source.state}. ") for c in printed)
