"""What the API accepts and returns."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from censei.contracts import Answer, ArtifactKind, TurnStatus


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(Request):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


class Login(Request):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)


class Token(BaseModel):
    token: str
    email: str


class DocumentOut(BaseModel):
    slug: str
    title: str
    state: str
    page_count: int


class NewSession(Request):
    document: str | None = Field(default=None, description="A report's slug. Empty means all")


class SessionOut(BaseModel):
    id: uuid.UUID
    title: str
    document: str | None
    updated_at: datetime


class TurnOut(BaseModel):
    number: int
    question: str
    status: TurnStatus
    answer: Answer | None
    error: str | None
    model: str | None
    model_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    latency_ms: int | None


class SessionDetail(SessionOut):
    turns: list[TurnOut]


class NewTurn(Request):
    question: str = Field(min_length=1, max_length=2_000)


class ArtifactOut(BaseModel):
    id: str
    kind: ArtifactKind
    title: str
    content: str
    """Plotly JSON for a chart, CSV for a table."""
    code: str
    source_refs: list[str]


class Check(BaseModel):
    name: str
    ok: bool
    fix: str | None = None


class Readiness(BaseModel):
    ready: bool
    checks: list[Check]
