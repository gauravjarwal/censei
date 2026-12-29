"""Compares ways to split, index, rank and rerank the passages. Needs the database, but no LLM.

python -m evals.trials.search_strategies --embedders none                   keyword search only
python -m evals.trials.search_strategies --embedders small base --rerankers minilm
python -m evals.trials.search_strategies ... --show-test                    once, to report

Only dev is printed, so that test stays an honest report. Nothing here changes the app's own tables.
"""

import argparse
import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

from censei.config import get_settings
from censei.contracts import ChunkKind
from censei.ingest import report as reader
from censei.ingest.markdown import load_sources
from censei.ingest.statements import columns_for
from censei.ontology.model import load_ontology
from censei.retrieval.search import CANDIDATES, fuse
from evals.golden import SearchQuestion, plain, search_questions

TOP_K = 5
EMBEDDERS = {
    "small": "BAAI/bge-small-en-v1.5",
    "base": "BAAI/bge-base-en-v1.5",
    "large": "BAAI/bge-large-en-v1.5",
    "arctic-m": "snowflake/snowflake-arctic-embed-m",
    "nomic": "nomic-ai/nomic-embed-text-v1.5",
    "gte": "thenlper/gte-base",
    "mxbai": "mixedbread-ai/mxbai-embed-large-v1",
}
RERANKERS = {
    "minilm": "Xenova/ms-marco-MiniLM-L-6-v2",
    "minilm12": "Xenova/ms-marco-MiniLM-L-12-v2",
    "bge-base": "BAAI/bge-reranker-base",
    "jina-turbo": "jinaai/jina-reranker-v1-turbo-en",
}


@dataclass(frozen=True)
class Item:
    document: str
    page: int
    text: str
    """What a search returns, and what has to contain the golden phrase."""
    indexed: str
    """What is searched."""


def split(words: int, with_state: bool, old_filter: bool = False, least: int = 5) -> list[Item]:
    """The reports as passages of up to `words` words, read the way the app reads them."""
    data = get_settings().data_dir
    ontology = load_ontology(data / "ontology.yaml")
    size, shortest = reader.MAX_CHUNK_WORDS, reader.MIN_CHUNK_WORDS
    is_title = reader.is_statement_title
    reader.MAX_CHUNK_WORDS, reader.MIN_CHUNK_WORDS = words, least
    if old_filter:
        reader.is_statement_title = lambda text: columns_for(text) is not None
    try:
        items = []
        for source in load_sources(data / "documents.yaml"):
            markdown = (data / "markdown" / f"{source.slug}.md").read_text()
            for chunk in reader.read_report(markdown, source, ontology).chunks:
                if chunk.kind != ChunkKind.CHART_DERIVED:
                    section = chunk.section
                    where = section if with_state else section.removeprefix(f"{source.state}. ")
                    indexed = f"{where}\n{chunk.text}"
                    items.append(Item(source.slug, chunk.page, chunk.text, indexed))
        return items
    finally:
        reader.MAX_CHUNK_WORDS, reader.MIN_CHUNK_WORDS = size, shortest
        reader.is_statement_title = is_title


class Keywords:
    """Postgres full text search as the app does it, and BM25 over the same stemmed words."""

    def __init__(self, db: psycopg.Connection, items: list[Item], queries: list[str]) -> None:
        db.execute("DROP TABLE IF EXISTS trial")
        db.execute("CREATE TEMP TABLE trial (id int, tsv tsvector)")
        with db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO trial VALUES (%s, to_tsvector('english', %s))",
                [(i, item.indexed) for i, item in enumerate(items)],
            )
        self.ts_rank: dict[str, list[int]] = {}
        for query in queries:
            rows = db.execute(
                "WITH q AS (SELECT to_tsquery('english', replace(plainto_tsquery('english', %s)"
                "::text, '&', '|')) AS words) SELECT id FROM trial, q WHERE tsv @@ words "
                "ORDER BY ts_rank(tsv, words, 1) DESC, id",
                [query],
            )
            self.ts_rank[query] = [row[0] for row in rows]
        counts: list[Counter[str]] = [Counter() for _ in items]
        for i, word, n in db.execute(
            "SELECT id, lexeme, cardinality(positions) FROM trial, unnest(tsv)"
        ):
            counts[i][word] = n or 1
        lengths = [sum(c.values()) for c in counts]
        mean = sum(lengths) / len(lengths)
        seen = Counter(word for c in counts for word in c)
        self.bm25: dict[str, list[int]] = {}
        for query in queries:
            words = [
                r[0]
                for r in db.execute(
                    "SELECT lexeme FROM unnest(to_tsvector('english', %s))", [query]
                )
            ]
            scores = [
                sum(
                    math.log(1 + (len(items) - seen[w] + 0.5) / (seen[w] + 0.5))
                    * c[w] * 2.2 / (c[w] + 1.2 * (0.25 + 0.75 * length / mean))
                    for w in words
                    if c[w]
                )
                for c, length in zip(counts, lengths, strict=True)
            ]  # fmt: skip
            order = sorted(range(len(items)), key=lambda i: (-scores[i], i))
            self.bm25[query] = [i for i in order if scores[i] > 0]


class Meaning:
    """Rankings by one embedding model. Vectors are kept in a file, because they are slow."""

    def __init__(self, name: str, cache: Path) -> None:
        self.name, self.file = name, cache / f"{name}.npz"
        self.known: dict[str, np.ndarray] = {}
        if self.file.exists():
            with np.load(self.file) as saved:
                self.known = {key: saved[key] for key in saved.files}
        self.model: TextEmbedding | None = None

    def vectors(self, texts: list[str], kind: str) -> np.ndarray:
        keys = [hashlib.sha256(f"{kind}\n{text}".encode()).hexdigest() for text in texts]
        missing = {k: t for k, t in zip(keys, texts, strict=True) if k not in self.known}
        if missing:
            if self.model is None:
                self.model = TextEmbedding(
                    EMBEDDERS[self.name], cache_dir=str(get_settings().model_dir)
                )
            embed = self.model.query_embed if kind == "query" else self.model.passage_embed
            for key, vector in zip(missing, embed(list(missing.values())), strict=True):
                self.known[key] = vector / np.linalg.norm(vector)
            np.savez(self.file, **self.known)  # type: ignore[arg-type]
        return np.stack([self.known[key] for key in keys])

    def rankings(self, items: list[Item], queries: list[str]) -> dict[str, list[int]]:
        passages = self.vectors([i.indexed for i in items], "passage")
        near = self.vectors(queries, "query") @ passages.T
        return {
            q: [int(i) for i in np.argsort(-row, kind="stable")]
            for q, row in zip(queries, near, strict=True)
        }


def fuse_weighted(first: list[int], second: list[int], weight: float, k: int) -> list[int]:
    scores: dict[int, float] = {}
    for ranking, share in ((first, 1.0), (second, weight)):
        for position, i in enumerate(ranking, start=1):
            scores[i] = scores.get(i, 0.0) + share / (k + position)
    return sorted(scores, key=lambda i: (-scores[i], i))


Rankings = dict[str, list[int]]
"""For each query, the passages from best to worst."""


def score(items: list[Item], asked: list[SearchQuestion], ranked: Rankings) -> dict[str, Any]:
    """Share with a right passage in the top 5, and how high it is (mean reciprocal rank)."""
    ranks: dict[str, int | None] = {}
    for question in asked:
        ranks[question.id] = None
        for position, i in enumerate(ranked[question.query][:CANDIDATES], start=1):
            item = items[i]
            if any(
                item.document == e.document
                and item.page == e.page
                and plain(e.phrase) in plain(item.text)
                for e in question.evidence
            ):
                ranks[question.id] = position
                break
    result: dict[str, Any] = {}
    for part in ("dev", "test"):
        found = [ranks[q.id] for q in asked if q.split == part]
        hits = sum(r is not None and r <= TOP_K for r in found)
        result[part] = {
            "hits": hits, "asked": len(found), "recall": round(hits / max(len(found), 1), 3),
            "mrr": round(sum(1 / r for r in found if r) / max(len(found), 1), 3),
        }  # fmt: skip
        result[f"{part}_missed"] = [
            q.id for q in asked if q.split == part and (ranks[q.id] or 99) > TOP_K
        ]
    return result


def strategies(words: Keywords, meanings: dict[str, Rankings]) -> Iterator[tuple[str, Rankings]]:
    keywords = {"ts_rank": words.ts_rank, "bm25": words.bm25}
    yield from keywords.items()
    for name, near in meanings.items():
        yield name, near
        for label, ranked in keywords.items():
            both = {q: fuse([ranked[q][:CANDIDATES], near[q][:CANDIDATES]]) for q in near}
            yield f"{name}+{label}", both
        yield (
            f"{name}x2+bm25 k10",
            {
                q: fuse_weighted(words.bm25[q][:CANDIDATES], near[q][:CANDIDATES], 2.0, 10)
                for q in near
            },
        )


class Rater:
    """A reranker that remembers its ratings, because several strategies find the same passages."""

    def __init__(self, name: str) -> None:
        self.model = TextCrossEncoder(RERANKERS[name], cache_dir=str(get_settings().model_dir))
        self.known: dict[tuple[str, str], float] = {}

    def rerank(self, items: list[Item], ranked: Rankings) -> Rankings:
        result = {}
        for query, order in ranked.items():
            top = order[:CANDIDATES]
            new = [i for i in top if (query, items[i].indexed) not in self.known]
            rates = self.model.rerank(query, [items[i].indexed for i in new]) if new else []
            for i, rate in zip(new, rates, strict=True):
                self.known[query, items[i].indexed] = rate
            result[query] = sorted(top, key=lambda i, q=query: -self.known[q, items[i].indexed])  # type: ignore[misc]
        return result


SPLITS: dict[str, dict[str, Any]] = {
    "old filter, 220": {"words": 220, "with_state": False, "old_filter": True},
    "220": {"words": 220, "with_state": False},
    "220 state": {"words": 220, "with_state": True},
    "220 state no covers": {"words": 220, "with_state": True, "least": 8},
    "old filter, 220 state": {"words": 220, "with_state": True, "old_filter": True},
    "120": {"words": 120, "with_state": False},
    "120 state": {"words": 120, "with_state": True},
    "1 paragraph": {"words": 1, "with_state": False},
    "1 paragraph state": {"words": 1, "with_state": True},
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--embedders", nargs="+", default=["small"])
    parser.add_argument("--rerankers", nargs="*", default=[])
    parser.add_argument("--rerank-on", default="", help="only strategies whose name has this")
    parser.add_argument("--splits", nargs="+", default=list(SPLITS))
    parser.add_argument("--cache", type=Path, default=Path("evals/private/trial-vectors"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--show-test", action="store_true")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)

    asked = search_questions()
    queries = [q.query for q in asked]
    embedders = [Meaning(n, args.cache) for n in args.embedders if n != "none"]
    rerankers = {name: Rater(name) for name in args.rerankers}
    results: list[dict[str, Any]] = []
    url = get_settings().database_url.set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False)) as db:
        for name in args.splits:
            items = split(**SPLITS[name])
            about = {"split": name, "passages": len(items)}
            meanings = {m.name: m.rankings(items, queries) for m in embedders}
            for label, ranked in strategies(Keywords(db, items, queries), meanings):
                results.append(about | {"search": label} | score(items, asked, ranked))
                for reranker, rater in rerankers.items():
                    if args.rerank_on in label:
                        again = score(items, asked, rater.rerank(items, ranked))
                        results.append(about | {"search": f"{label} > {reranker}"} | again)
    results.sort(key=lambda r: (-r["dev"]["hits"], -r["dev"]["mrr"]))
    if args.out:
        args.out.write_text(json.dumps(results, indent=1) + "\n")
    for r in results:
        test = f" | test {r['test']['hits']}/{r['test']['asked']} mrr {r['test']['mrr']}"
        print(f"dev {r['dev']['hits']}/{r['dev']['asked']} mrr {r['dev']['mrr']:.3f} | "
              f"{r['split']} ({r['passages']}) | {r['search']}"
              f"{test if args.show_test else ''} | {' '.join(r['dev_missed'])}")  # fmt: skip


if __name__ == "__main__":
    with suppress(BrokenPipeError):
        main()
