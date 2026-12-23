"""Typed vocabulary shared by every part of the system.

Nothing here imports a framework, so any module can depend on it.
"""

from enum import StrEnum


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
