"""Typed vocabulary shared by every part of the system.

Nothing here imports a framework, so any module can depend on it.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Sex(StrEnum):
    PERSONS = "persons"
    MALES = "males"
    FEMALES = "females"


class Residence(StrEnum):
    TOTAL = "total"
    RURAL = "rural"
    URBAN = "urban"


class PlaceKind(StrEnum):
    STATE = "state"
    DISTRICT = "district"


class DocumentStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


class ChunkKind(StrEnum):
    PROSE = "prose"
    TABLE = "table"
    CHART_DERIVED = "chart_derived"
    """Read from a chart or map image. Known to contain mistakes, so not searched by default."""


class CheckStatus(StrEnum):
    """Result of the arithmetic checks run when a value is loaded."""

    PASSED = "passed"
    FAILED = "failed"
    NOT_CHECKED = "not_checked"


class RelationKind(StrEnum):
    PART_OF = "part_of"
    CREATED_FROM = "created_from"
    DESCRIBED_AS = "described_as"


class TurnStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class EvidenceKind(StrEnum):
    SOURCE = "source"
    """A passage or table row from a document (`S#`)."""
    CODE_RUN = "code_run"
    """Output of code the agent ran (`R#`)."""


class ArtifactKind(StrEnum):
    CHART = "chart"
    TABLE = "table"


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    """Some of the question is answered, and the text says what is missing."""
    REFUSED = "refused"
    """The reports don't have it."""
    NEEDS_CLARIFICATION = "needs_clarification"
    NO_CLAIM = "no_claim"
    """Says nothing about the census: a greeting, or a reply about the conversation itself."""


class Citation(BaseModel):
    """What a reference such as [S3] or [R1] in an answer points to."""

    ref: str
    kind: EvidenceKind
    document: str | None = None
    page: int | None = None
    snippet: str
    source_refs: list[str] = Field(default_factory=list)
    """For a code run: the sources its data came from. They are cited too."""


class ArtifactLink(BaseModel):
    id: str
    """Its name in the conversation, such as A1."""
    kind: ArtifactKind
    title: str


class Answer(BaseModel):
    """What the user gets. Every reference in `text` has a citation here."""

    status: AnswerStatus
    text: str
    citations: list[Citation] = Field(default_factory=list)
    artifacts: list[ArtifactLink] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Usage(BaseModel):
    model: str | None = None
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None


class StepKind(StrEnum):
    MODEL_CALL = "model_call"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    ARTIFACT = "artifact"
    REJECTED = "rejected"
    """The citation check sent an answer back."""
    ANSWER = "answer"
    ERROR = "error"


class Step(BaseModel):
    """One thing that happened while answering. Shown live, and saved as the trace."""

    kind: StepKind
    name: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)
    at_ms: int = 0
    """Milliseconds since the question was asked."""
