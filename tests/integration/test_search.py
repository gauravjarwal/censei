"""Search over a few small passages in a real database."""

import pytest
from sqlalchemy import select

from censei.contracts import ChunkKind, DocumentStatus
from censei.db.models import Chunk, Document, Page
from censei.retrieval.embeddings import Embedder
from censei.retrieval.search import SearchMode, fuse, search

pytestmark = pytest.mark.docker
CHART = "quokka chart\nyear | quokkas\n2001 | 7"


def direction(axis: int) -> list[float]:
    return [1.0 if i == axis else 0.0 for i in range(384)]


class FixedEmbedder(Embedder):
    """Every query points the same way, so the nearest passage is known."""

    def query(self, text: str) -> list[float]:
        return direction(0)

    def rate(self, query: str, texts: list[str]) -> list[float]:
        return [float(text.count("best")) for text in texts]


@pytest.fixture
async def reports(session):
    """Two reports, `a` and `b`, with one passage each, plus text read from a chart in `a`."""
    for slug in ("test-a", "test-b"):
        document = Document(
            slug=slug, title=slug, state=slug, sha256=slug, page_count=1,
            status=DocumentStatus.READY,
        )  # fmt: skip
        session.add(document)
        await session.flush()
        session.add(Page(document_id=document.id, pdf_page=1, text="", has_text_layer=True))
        await session.flush()
        where = {"document_id": document.id, "pdf_page": 1, "section": "Zebra"}
        session.add(
            Chunk(**where, kind=ChunkKind.PROSE, text=f"quokka in {slug}", embedding=direction(1))
        )
        if slug == "test-a":
            chart = CHART
            session.add(
                Chunk(**where, kind=ChunkKind.CHART_DERIVED, text=chart, embedding=direction(0))
            )
    await session.flush()


async def find(session, query: str, **options) -> list[str]:
    return [p.text for p in await search(session, FixedEmbedder(), query, **options)]


async def test_search_stays_inside_the_chosen_report(session, reports):
    found = await find(session, "quokka", document="test-b")
    assert found == ["quokka in test-b"]


async def test_text_read_from_charts_is_left_out_unless_asked_for(session, reports):
    chart = CHART
    assert chart not in await find(session, "quokka", document="test-a")
    assert chart in await find(session, "quokka", document="test-a", include_charts=True)


async def test_half_of_the_places_go_to_charts_that_hold_figures(session, reports):
    page = await session.scalar(select(Page).join(Document).where(Document.slug == "test-a"))
    where = {"document_id": page.document_id, "pdf_page": 1, "section": "Zebra"}
    title = Chunk(
        **where, kind=ChunkKind.CHART_DERIVED, text="QUOKKA QUOKKA", embedding=direction(0)
    )
    more = Chunk(**where, kind=ChunkKind.PROSE, text="quokka quokka", embedding=direction(0))
    session.add_all([title, more])
    await session.flush()
    found = await find(session, "quokka", document="test-a", include_charts=True, top_k=2)
    assert found == [CHART, "quokka quokka"]


async def test_keyword_search_needs_only_one_matching_word(session, reports):
    options = {"document": "test-a", "mode": SearchMode.KEYWORD}
    assert await find(session, "where do quokkas sleep", **options) == ["quokka in test-a"]
    assert await find(session, "volcano", **options) == []


async def test_punctuation_and_stop_words_do_not_break_search(session, reports):
    for query in ("the", "a & b | !c", "':*", ""):
        assert await find(session, query, document="test-a") == ["quokka in test-a"]


def test_a_passage_both_searches_like_beats_one_that_only_one_likes():
    assert fuse([[1, 2, 3], [4, 2, 5]])[0] == 2


async def test_the_reranker_decides_the_order_and_ties_keep_it(session, reports):
    page = await session.scalar(select(Page).join(Document).where(Document.slug == "test-a"))
    where = {"document_id": page.document_id, "pdf_page": 1, "section": "Zebra"}
    texts = ("quokka one", "quokka two", "the best quokka")
    session.add_all(
        Chunk(**where, kind=ChunkKind.PROSE, text=t, embedding=direction(i + 1))
        for i, t in enumerate(texts)
    )
    await session.flush()
    by_rank = await find(session, "quokka", document="test-a", mode=SearchMode.KEYWORD)
    assert by_rank[0] != "the best quokka"
    found = await find(session, "quokka", document="test-a")
    assert found[0] == "the best quokka"
    assert await find(session, "quokka", document="test-a", top_k=1) == ["the best quokka"]
