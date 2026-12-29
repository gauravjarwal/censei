"""Stand-ins for the slow or paid parts."""

from pathlib import Path

from censei.retrieval.embeddings import Embedder
from censei.sandbox.client import SandboxUnavailableError
from censei.sandbox.contract import RunRequest, RunResult, RunStatus

DATA = Path(__file__).resolve().parents[1] / "data"


class NoModel(Embedder):
    """Meaning search returns the same direction for every query, and the reranker changes nothing.

    Keywords do the work here.
    """

    def query(self, text: str) -> list[float]:
        return [1.0] + [0.0] * 383

    def passages(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError(f"{len(texts)} vectors are missing. Run `make ingest`.")

    def rate(self, query: str, texts: list[str]) -> list[float]:
        return [0.0] * len(texts)


class FakeSandbox:
    """Answers with a prepared result and remembers what it was asked."""

    def __init__(self) -> None:
        self.result: RunResult | None = RunResult(status=RunStatus.OK, stdout="42\n")
        self.request: RunRequest | None = None

    async def run(self, request: RunRequest) -> RunResult:
        self.request = request
        if self.result is None:
            raise SandboxUnavailableError
        return self.result
