"""Two small local models: one turns text into vectors, one rates passages. No API key needed."""

import hashlib
from functools import cached_property
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

MODEL = "BAAI/bge-small-en-v1.5"
RERANKER = "Xenova/ms-marco-MiniLM-L-6-v2"

Vector = list[float]


class Embedder:
    def __init__(self, model_dir: Path | None = None) -> None:
        self.model_dir = model_dir

    @cached_property
    def _model(self) -> TextEmbedding:
        return TextEmbedding(MODEL, cache_dir=str(self.model_dir) if self.model_dir else None)

    @cached_property
    def _reranker(self) -> TextCrossEncoder:
        return TextCrossEncoder(RERANKER, cache_dir=str(self.model_dir) if self.model_dir else None)

    def load(self) -> None:
        """Load both models now, not on the first question. Downloads them if they are missing."""
        self.query("x")
        self.rate("x", ["x"])

    def query(self, text: str) -> Vector:
        return [float(x) for x in next(iter(self._model.query_embed(text)))]

    def passages(self, texts: list[str]) -> list[Vector]:
        return [[float(x) for x in v] for v in self._model.passage_embed(texts)]

    def rate(self, query: str, texts: list[str]) -> list[float]:
        """How well each text answers the query. Reads both together, so slow but accurate."""
        return [float(x) for x in self._reranker.rerank(query, texts)]


def fingerprint(text: str) -> str:
    return hashlib.sha256(f"{MODEL}\n{text}".encode()).hexdigest()


class CachedVectors:
    """Vectors saved in a file, so a fresh machine doesn't have to compute them again.

    Each is stored under a hash of its text and model, so an edited text can't get an old vector.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._vectors: dict[str, np.ndarray] = {}
        if path.exists():
            with np.load(path, allow_pickle=False) as saved:
                self._vectors = dict(zip(saved["keys"].tolist(), saved["vectors"], strict=True))

    def get(self, texts: list[str], embedder: Embedder) -> list[Vector]:
        keys = [fingerprint(text) for text in texts]
        missing = {k: t for k, t in zip(keys, texts, strict=True) if k not in self._vectors}
        if missing:
            computed = embedder.passages(list(missing.values()))
            for key, vector in zip(missing, computed, strict=True):
                self._vectors[key] = np.asarray(vector, dtype=np.float32)
        return [[float(x) for x in self._vectors[key]] for key in keys]

    def save(self, texts: list[str]) -> None:
        """Keep only the vectors for these texts."""
        keys = sorted({fingerprint(text) for text in texts})
        np.savez_compressed(
            self.path, keys=np.array(keys), vectors=np.stack([self._vectors[k] for k in keys])
        )
