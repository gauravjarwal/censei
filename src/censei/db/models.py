"""Database tables.

Three groups:
- documents: what the reports say (documents, pages, source tables, facts, chunks)
- ontology: how measures and places relate (measures, places, relations)
- conversations: who asked what, and the evidence behind each answer
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    Numeric,
    Select,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from censei.contracts import (
    ArtifactKind,
    CheckStatus,
    ChunkKind,
    DocumentStatus,
    EvidenceKind,
    PlaceKind,
    RelationKind,
    Residence,
    Role,
    Sex,
    TurnStatus,
)

EMBEDDING_DIMENSIONS = 384


def enum_column(enum: type[StrEnum], name: str) -> Enum:
    """Store the enum's value as text with a CHECK constraint.

    Adding a value later is then an ordinary migration, unlike a native Postgres enum.
    """
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
    )


def on_page() -> ForeignKeyConstraint:
    """Link (document_id, pdf_page) to a page that really exists."""
    return ForeignKeyConstraint(
        ["document_id", "pdf_page"], ["pages.document_id", "pages.pdf_page"], ondelete="CASCADE"
    )


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        str: Text,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[str]: ARRAY(Text),
    }


# --- Documents -------------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    slug: Mapped[str] = mapped_column(unique=True)
    title: Mapped[str]
    state: Mapped[str | None]
    sha256: Mapped[str] = mapped_column(unique=True)
    page_count: Mapped[int]
    status: Mapped[DocumentStatus] = mapped_column(enum_column(DocumentStatus, "status"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Page(Base):
    __tablename__ = "pages"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    pdf_page: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    """1-based page of the PDF file, the number a PDF viewer shows."""
    printed_page: Mapped[str | None]
    text: Mapped[str]
    has_text_layer: Mapped[bool]


class SourceTable(Base):
    """A table as printed, so a cited row can always be shown exactly as it appears."""

    __tablename__ = "source_tables"
    __table_args__ = (on_page(), Index(None, "document_id", "pdf_page"))

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    document_id: Mapped[int]
    pdf_page: Mapped[int]
    number: Mapped[str | None]
    """Statement number. It means different things in different reports, so never look up by it."""
    title: Mapped[str]
    is_chart_derived: Mapped[bool]
    columns: Mapped[list[str]]
    rows: Mapped[list[list[str]]] = mapped_column(JSONB)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        on_page(),
        Index(None, "document_id", "pdf_page"),
        Index(None, "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    document_id: Mapped[int]
    pdf_page: Mapped[int]
    section: Mapped[str]
    kind: Mapped[ChunkKind] = mapped_column(enum_column(ChunkKind, "kind"))
    text: Mapped[str]
    bbox: Mapped[dict[str, Any] | None]
    embedding: Mapped[list[float]] = mapped_column(VECTOR(EMBEDDING_DIMENSIONS))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', section || ' ' || text)", persisted=True)
    )


# --- Ontology --------------------------------------------------------------------------------


class Measure(Base):
    __tablename__ = "measures"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    aliases: Mapped[list[str]]
    definition: Mapped[str]
    formula: Mapped[str | None]
    unit: Mapped[str]
    can_be_summed: Mapped[bool]
    """False for rates and ratios: averaging or adding them across places gives wrong answers."""


class Place(Base):
    __tablename__ = "places"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    aliases: Mapped[list[str]]
    kind: Mapped[PlaceKind] = mapped_column(enum_column(PlaceKind, "kind"))
    census_code: Mapped[str] = mapped_column(unique=True)
    state_id: Mapped[str | None] = mapped_column(ForeignKey("places.id"), index=True)


class Relation(Base):
    """A relationship stated in a report, with the page that states it."""

    __tablename__ = "relations"
    __table_args__ = (on_page(), UniqueConstraint("kind", "subject", "object", "document_id"))

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    kind: Mapped[RelationKind] = mapped_column(enum_column(RelationKind, "kind"))
    subject: Mapped[str] = mapped_column(index=True)
    object: Mapped[str] = mapped_column(index=True)
    document_id: Mapped[int]
    pdf_page: Mapped[int]
    snippet: Mapped[str]


class Fact(Base):
    """One number from one table cell."""

    __tablename__ = "facts"
    __table_args__ = (
        UniqueConstraint("source_table_id", "row_index", "column_index"),
        Index(None, "measure_id", "place_id", "year"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source_table_id: Mapped[int] = mapped_column(ForeignKey("source_tables.id", ondelete="CASCADE"))
    row_index: Mapped[int]
    column_index: Mapped[int]
    measure_id: Mapped[str] = mapped_column(ForeignKey("measures.id"))
    place_id: Mapped[str] = mapped_column(ForeignKey("places.id"), index=True)
    sex: Mapped[Sex] = mapped_column(enum_column(Sex, "sex"))
    residence: Mapped[Residence] = mapped_column(enum_column(Residence, "residence"))
    year: Mapped[int]
    """For growth between two censuses, the later year."""
    value: Mapped[Decimal] = mapped_column(Numeric)
    bbox: Mapped[dict[str, Any] | None]
    check_status: Mapped[CheckStatus] = mapped_column(enum_column(CheckStatus, "check_status"))


# --- Users and conversations -----------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    minute_started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    asked_this_minute: Mapped[int] = mapped_column(server_default="0")
    """Kept here, not counted from the questions, because a user can delete those."""


class AuthToken(Base):
    """A login. Only the token's hash is stored, so a database leak can't be used to log in."""

    __tablename__ = "auth_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]


class ChatSession(Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str]
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    """The report picked in the UI. Empty means all of them."""
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Turn(Base):
    """One question and everything it took to answer it."""

    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("session_id", "number"),
        UniqueConstraint("session_id", "idempotency_key"),
        # The database itself refuses a second running turn, even with several API replicas.
        Index(
            "uq_turns_one_running_per_session",
            "session_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    number: Mapped[int]
    idempotency_key: Mapped[str]
    status: Mapped[TurnStatus] = mapped_column(enum_column(TurnStatus, "status"))
    model: Mapped[str | None]
    model_calls: Mapped[int] = mapped_column(server_default="0")
    tool_calls: Mapped[int] = mapped_column(server_default="0")
    input_tokens: Mapped[int] = mapped_column(server_default="0")
    output_tokens: Mapped[int] = mapped_column(server_default="0")
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None]
    error: Mapped[str | None]
    heartbeat_at: Mapped[datetime] = mapped_column(server_default=func.now())
    """Kept fresh by the server that is answering. Old means that server died."""
    stop_requested: Mapped[bool] = mapped_column(server_default=text("false"))
    """Any server can set it. The one that is answering sees it with its next heartbeat."""
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class TurnStep(Base):
    """Every model call, tool call and result, saved as it happens. The raw history of a turn, and
    what any server reads to show a run that another one is working on."""

    __tablename__ = "turn_steps"

    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True
    )
    number: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    step: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("turn_id", "role"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    turn_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"))
    role: Mapped[Role] = mapped_column(enum_column(Role, "role"))
    content: Mapped[str]
    answer: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Evidence(Base):
    """What a citation such as [S3] or [R1] points to. Refs stay valid for the whole session."""

    __tablename__ = "evidence"
    __table_args__ = (
        UniqueConstraint("session_id", "ref"),
        # No cascade: reloading a report must never delete what users were shown.
        ForeignKeyConstraint(["document_id", "pdf_page"], ["pages.document_id", "pages.pdf_page"]),
        CheckConstraint("kind <> 'source' OR pdf_page IS NOT NULL", name="source_has_page"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    ref: Mapped[str]
    kind: Mapped[EvidenceKind] = mapped_column(enum_column(EvidenceKind, "kind"))
    document_id: Mapped[int | None]
    pdf_page: Mapped[int | None]
    snippet: Mapped[str]
    bbox: Mapped[dict[str, Any] | None]
    source_refs: Mapped[list[str]]


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ArtifactKind] = mapped_column(enum_column(ArtifactKind, "kind"))
    title: Mapped[str]
    path: Mapped[str]
    source_refs: Mapped[list[str]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


def owned[T: (Evidence, Artifact)](
    kind: type[T], user_id: uuid.UUID, session_id: uuid.UUID
) -> Select[T]:
    """A conversation's evidence or artifacts, and nothing if it belongs to someone else."""
    return (
        select(kind)
        .join(ChatSession, ChatSession.id == kind.session_id)
        .where(ChatSession.id == session_id, ChatSession.user_id == user_id)
    )
