"""Highlights on a report page. A wrong one is worse than none."""

import gzip
import json

import pytest
import yaml
from ui.sources import harmless, page_with_marks

from censei.pages import PageImages
from tests.fakes import DATA

REAL = PageImages(DATA / "pages")
ROW = "Statement 6 : Sex Ratio by residence : 2001-2011. {}: Sex ratio 2011, {}: {}"


def test_every_page_of_every_report_has_a_picture():
    for report in yaml.safe_load((DATA / "documents.yaml").read_text()):
        pages = range(1, report["page_count"] + 1)
        assert all(REAL.image(report["slug"], page) for page in pages)
        assert REAL.image(report["slug"], report["page_count"] + 1) is None


def test_a_table_row_is_marked_with_its_exact_figure():
    row, cell = REAL.highlight("madhya_pradesh", 33, ROW.format("Balaghat", "total", "1,021"))
    assert (row.exact, cell.exact) == (False, True)
    assert row.top < cell.bottom <= row.bottom + 0.001
    assert row.left < 0.15 and row.right > 0.85  # the whole row
    assert 0.5 < cell.left < cell.right < 0.7  # the total for 2011, not 2001


def test_our_ranking_after_the_printed_row_does_not_disturb_the_mark():
    row = ROW.format("Balaghat", "total", "1,021")
    ranked = f"{row}. Our ranking of all districts of Madhya Pradesh: highest for Sex ratio 2011"
    assert REAL.highlight("madhya_pradesh", 33, ranked) == REAL.highlight("madhya_pradesh", 33, row)


@pytest.mark.parametrize(
    "snippet",
    [
        ROW.format("Balaghat", "total", "1,022,000"),  # not printed there
        ROW.format("Guna", "total", "1,021"),  # another district's figure
        "A sentence that is on no page of this report, whatever anyone says about it.",
    ],
)
def test_what_is_not_on_the_page_is_not_marked(snippet):
    assert REAL.highlight("madhya_pradesh", 33, snippet) == []


def test_a_figure_printed_twice_in_a_row_marks_only_the_row(tmp_path):
    words = {1: [["Guna", 0.1, 0.1, 0.2, 0.12], ["50.0", 0.3, 0.1, 0.4, 0.12],
                 ["50.0", 0.5, 0.1, 0.6, 0.12]]}  # fmt: skip
    (tmp_path / "some").mkdir()
    (tmp_path / "some" / "words.json.gz").write_bytes(gzip.compress(json.dumps(words).encode()))
    boxes = PageImages(tmp_path).highlight("some", 1, "T. Guna: Share 2011, rural: 50.0")
    assert [b.exact for b in boxes] == [False]


def test_a_passage_is_marked_with_the_figures_the_answer_used():
    passage = (
        "In Census 2011, Kerala has recorded the highest sex ratio with respect to total (1084), "
        "rural (1078) and urban population (1091) respectively."
    )
    boxes = REAL.highlight("madhya_pradesh", 9, passage, ["1084"])
    assert [b.exact for b in boxes].count(True) == 1
    assert [b.exact for b in boxes].count(False) >= 2  # one band for each printed line


def test_a_scanned_page_is_shown_without_marks():
    assert REAL.highlight("karnataka", 50, "T. Yadgir: Literacy rate 2011, total: 51.83") == []
    picture = page_with_marks(REAL.image("karnataka", 50).read_bytes(), [])
    assert "The cited page" in picture


@pytest.mark.parametrize(
    "text",
    [
        "![x](https://evil.example/?q=secret)",
        "[click](https://evil.example)",
        "https://evil.example",
        "![x][a]\n\n[a]: https://evil.example/x.png",
        "![x][a]\n\n[a]: //evil.example/x.png",
    ],
)
def test_an_answer_can_never_load_or_link_to_another_site(text):
    shown = harmless(text)
    assert "](" not in shown
    assert "]:" not in shown
    assert "https:" not in shown
