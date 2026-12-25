"""What the API and the sandbox say to each other."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from censei.contracts import ArtifactKind

SOCKET = "/run/sandbox/sandbox.sock"

TIME_LIMIT_SECONDS = 20
WAIT_LIMIT_SECONDS = 25
"""For a free slot, when other runs are going."""
CALLER_WAITS_SECONDS = WAIT_LIMIT_SECONDS + TIME_LIMIT_SECONDS + 10
OUTPUT_LIMIT_BYTES = 64 * 1024
ARTIFACT_LIMIT_BYTES = 4 * 1024 * 1024


class RunStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    """The code failed. The traceback is in stderr."""
    TIMEOUT = "timeout"
    KILLED = "killed"
    """Stopped by the system, nearly always for using too much memory."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunRequest(Strict):
    code: str = Field(max_length=50_000)
    datasets: dict[str, str] = Field(default_factory=dict)
    """CSV text by handle, such as `D1`. The code reads each as `data["D1"]`."""


class RunArtifact(Strict):
    kind: ArtifactKind
    title: str = Field(min_length=1, max_length=200)
    content: str
    """Plotly JSON for a chart, CSV for a table."""


class RunResult(Strict):
    status: RunStatus
    stdout: str = ""
    stderr: str = ""
    output_cut: bool = False
    """True if stdout or stderr went over the limit and lost its end."""
    artifacts: list[RunArtifact] = Field(default_factory=list)
    duration_ms: int = 0
