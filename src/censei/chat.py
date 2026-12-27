"""One conversation turn, from question to saved answer.

Gathers what the agent should know, runs it, and saves the answer, its citations and its trace.
"""

import asyncio
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from textwrap import shorten

import structlog
from sqlalchemy import ColumnElement, case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from censei.agent.agent import Deps, Draft, artifact_id
from censei.agent.run import AgentFailedError, CensusAgent, Outcome, PastTurn
from censei.contracts import (
    Answer,
    AnswerStatus,
    ArtifactLink,
    Citation,
    Role,
    Step,
    StepKind,
    TurnStatus,
    Usage,
)
from censei.db.models import (
    Artifact,
    ChatSession,
    Document,
    Evidence,
    Message,
    Turn,
    TurnStep,
    User,
    owned,
)
from censei.ontology.model import Ontology
from censei.retrieval.embeddings import Embedder
from censei.sandbox.client import Sandbox
from censei.tools.context import ToolContext
from censei.verify.citations import refs_in
from censei.workspace import Workspace

NEW_TITLE = "New chat"
NOT_SAVED = "The answer couldn't be saved. Please ask again."
TITLE_LENGTH = 60
TURNS_SHOWN = 6
SNIPPET_SHOWN = 160
REFS_SHOWN = 60
NOTES_SHOWN = 4_000
POLL_SECONDS = 0.25
CONTEXT_TAG = re.compile(r"<\s*(/?)\s*context\b[^>]*>", re.I)
DEAD_AFTER = timedelta(seconds=20)
SERVER_DIED = "The server stopped before it could answer. Please ask again."
NOTHING_TO_SHOW = {AnswerStatus.REFUSED, AnswerStatus.NEEDS_CLARIFICATION}

log = structlog.get_logger()


class SessionNotFoundError(Exception):
    """There is no such conversation, or it belongs to someone else. Never say which."""


class SessionBusyError(Exception):
    """The conversation is still answering an earlier question."""


class TooManyQuestionsError(Exception):
    """The user has reached the limit for this minute."""


@dataclass
class Asked:
    """A question that has been accepted and saved."""

    turn_id: uuid.UUID
    number: int
    user_id: uuid.UUID
    session_id: uuid.UUID
    question: str
    is_new: bool = True


@dataclass
class Chat:
    sessions: async_sessionmaker[AsyncSession]
    agent: CensusAgent
    ontology: Ontology
    embedder: Embedder
    sandbox: Sandbox
    skills: Path
    workspaces: Path
    check_citations: bool = True
    questions_per_minute: int | None = None
    """For each user, across all servers. None means no limit."""

    async def ask(
        self, user_id: uuid.UUID, session_id: uuid.UUID, question: str, idempotency_key: str
    ) -> Asked:
        """Save the question. Asking again with the same key returns the first one."""
        try:
            async with self.sessions.begin() as db:
                chat = await owned_session(db, user_id, session_id)
                same_key = select(Turn, Message.content).join(Message).where(
                    Turn.session_id == session_id,
                    Turn.idempotency_key == idempotency_key,
                    Message.role == Role.USER,
                )  # fmt: skip
                if found := (await db.execute(same_key)).first():
                    turn, text = found
                    return Asked(turn.id, turn.number, user_id, session_id, text, is_new=False)
                if self.questions_per_minute:
                    await _count_question(db, user_id, self.questions_per_minute)
                await _close_if_dead(db, Turn.session_id == session_id)
                last = await db.scalar(
                    select(func.max(Turn.number)).where(Turn.session_id == session_id)
                )
                turn = Turn(
                    session_id=session_id,
                    number=(last or 0) + 1,
                    idempotency_key=idempotency_key,
                    status=TurnStatus.RUNNING,
                )
                db.add(turn)
                await db.flush()
                db.add(Message(turn_id=turn.id, role=Role.USER, content=question))
                chat.updated_at = datetime.now(UTC)
                if chat.title == NEW_TITLE:
                    chat.title = shorten(question, TITLE_LENGTH, placeholder="…") or NEW_TITLE
                return Asked(turn.id, turn.number, user_id, session_id, question)
        except IntegrityError as error:  # the database allows one running turn per conversation
            raise SessionBusyError from error

    async def follow(self, turn_id: uuid.UUID) -> AsyncIterator[Step]:
        """Every step from the start, then new ones as they come, whichever server is answering."""
        seen = 0
        while True:
            async with self.sessions.begin() as db:
                await _close_if_dead(db, Turn.id == turn_id)
                # The status first: once it says finished, the last step is saved as well.
                status = await db.scalar(select(Turn.status).where(Turn.id == turn_id))
                new = await steps_of(db, turn_id, after=seen)
            for step in new:
                yield step
            seen += len(new)
            if status != TurnStatus.RUNNING:
                return
            await asyncio.sleep(POLL_SECONDS)

    async def heartbeat(self, turn_id: uuid.UUID) -> bool:
        """Says that this server is still answering. False if it should stop."""
        async with self.sessions.begin() as db:
            stop = await db.scalar(
                update(Turn)
                .where(Turn.id == turn_id, Turn.status == TurnStatus.RUNNING)
                .values(heartbeat_at=func.now())
                .returning(Turn.stop_requested)
            )
        return stop is False

    async def stop(self, turn_id: uuid.UUID) -> bool:
        """Ask whichever server is answering to stop, and wait until it has."""
        async with self.sessions.begin() as db:
            running = await db.scalar(
                update(Turn)
                .where(Turn.id == turn_id, Turn.status == TurnStatus.RUNNING)
                .values(stop_requested=True)
                .returning(Turn.id)
            )
        if running is None:
            return False
        async for _ in self.follow(turn_id):
            pass
        return True

    async def _record(self, asked: Asked, number: int, step: Step) -> None:
        async with self.sessions.begin() as db:
            db.add(_row(asked.turn_id, number, step))

    async def answer(self, asked: Asked) -> AsyncIterator[Step]:
        """Yields every step. The last one is the answer, or an error that is safe to show."""
        started = time.monotonic()
        steps: list[Step] = []
        answer: Answer | None = None
        deps: Deps | None = None
        # What it stays if we are stopped from outside. Every other ending sets its own.
        status, problem = TurnStatus.CANCELLED, "Stopped."
        workspace = Workspace(self.workspaces, asked.session_id)

        def note(step: Step) -> Step:
            step.at_ms = round((time.monotonic() - started) * 1000)
            steps.append(step)
            return step

        try:
            async with asyncio.timeout(self.agent.limits.seconds):
                deps, prompt, history = await self._prepare(asked, workspace)
                async for event in self.agent.run(deps, prompt, history):
                    if isinstance(event, Outcome):
                        answer = await self._finish(deps, event.draft)
                        status = TurnStatus.COMPLETED
                    else:
                        step = note(event)
                        await self._record(asked, len(steps) - 1, step)
                        yield step
        except TimeoutError:
            status = TurnStatus.FAILED
            problem = "This question took too long, so I stopped. Try a narrower question."
        except AgentFailedError as error:
            log.warning("agent_failed", turn_id=str(asked.turn_id), cause=repr(error.__cause__))
            status, problem = TurnStatus.FAILED, str(error)
        except Exception:
            log.exception("turn_failed", turn_id=str(asked.turn_id))
            status = TurnStatus.FAILED
            problem = "Something went wrong on our side. Please try again."
        finally:
            usage = deps.spent if deps else Usage()
            used = {"usage": usage.model_dump(mode="json")}
            if answer:
                detail = {"answer": answer.model_dump(mode="json")} | used
                last = note(Step(kind=StepKind.ANSWER, detail=detail))
            else:
                last = note(Step(kind=StepKind.ERROR, detail={"message": problem} | used))
            # Saved even if the request is being cancelled, or the turn would look stuck forever.
            try:
                await asyncio.shield(self._save(asked, workspace, status, answer, usage, steps))
            except Exception:
                log.exception("turn_not_saved", turn_id=str(asked.turn_id))
                last = Step(
                    kind=StepKind.ERROR, at_ms=last.at_ms, detail={"message": NOT_SAVED} | used
                )
                await asyncio.shield(self._close_unsaved(asked, len(steps) - 1, last))
        yield last

    async def _close_unsaved(self, asked: Asked, number: int, last: Step) -> None:
        """Frees the conversation for the next question. If the database is what failed, this
        fails too, and `_close_if_dead` frees it later."""
        try:
            async with self.sessions.begin() as db:
                closed = await db.scalar(
                    update(Turn)
                    .where(Turn.id == asked.turn_id, Turn.status == TurnStatus.RUNNING)
                    .values(status=TurnStatus.FAILED, error=NOT_SAVED, finished_at=func.now())
                    .returning(Turn.id)
                )
                if closed:
                    db.add(_row(asked.turn_id, number, last))
        except Exception:
            log.exception("turn_not_closed", turn_id=str(asked.turn_id))

    async def _prepare(
        self, asked: Asked, workspace: Workspace
    ) -> tuple[Deps, str, list[PastTurn]]:
        async with self.sessions() as db:
            chat = await owned_session(db, asked.user_id, asked.session_id)
            document = await db.get(Document, chat.document_id) if chat.document_id else None
            answers = [answer for _, answer in await _turns(db, asked.session_id)]
            questions = [question for question, _ in await _turns(db, asked.session_id)]
            unanswered = await _unanswered(db, asked)
        history = [
            PastTurn(
                without_tags(q),
                Draft(status=a.status, text=a.text, artifacts=[x.id for x in a.artifacts]),
            )
            for q, a in zip(questions, answers, strict=True)
        ][-TURNS_SHOWN:]
        tools = ToolContext(
            sessions=self.sessions,
            user_id=asked.user_id,
            session_id=asked.session_id,
            turn_id=asked.turn_id,
            workspace=workspace,
            ontology=self.ontology,
            embedder=self.embedder,
            sandbox=self.sandbox,
            skills=self.skills,
            document=document.slug if document else None,
        )
        # Numbered, so that "you have asked 3 questions" has something behind it.
        asked_all = [*questions, *([unanswered] if unanswered else []), asked.question]
        deps = Deps(
            tools,
            asked.question,
            check_citations=self.check_citations,
            asked_before=[f"{n}. {q}" for n, q in enumerate(asked_all, start=1)],
        )
        prompt = prompt_for(
            asked.question,
            document.title if document else None,
            workspace,
            answers,
            unanswered=unanswered,
            older=questions[:-TURNS_SHOWN],
        )
        return deps, prompt, history

    async def _finish(self, deps: Deps, draft: Draft) -> Answer:
        """Attach what each reference points to, and the charts and tables to show."""
        tools = deps.tools
        async with self.sessions() as db:
            rows = await db.execute(
                owned(Evidence, tools.user_id, tools.session_id)
                .outerjoin(Document, Document.id == Evidence.document_id)
                .add_columns(Document.slug)
            )
            known = {
                e.ref: Citation(
                    ref=e.ref, kind=e.kind, document=slug, page=e.pdf_page,
                    snippet=e.snippet, source_refs=e.source_refs,
                )
                for e, slug in rows
            }  # fmt: skip
            made = {
                artifact_id(a.path): a
                for a in await db.scalars(
                    owned(Artifact, tools.user_id, tools.session_id).order_by(Artifact.created_at)
                )
            }
        new = [name for name, a in made.items() if a.turn_id == tools.turn_id]
        shown = [a for a in draft.artifacts if a in made]
        if not shown and draft.status not in NOTHING_TO_SHOW:
            shown = new[-1:]  # the model drew it but forgot to list it
        cited = [known[ref] for ref in refs_in(draft.text) if ref in known]
        # What a cited calculation, or a chart or table, was made from. Those are claims as well.
        made_from = [c.source_refs for c in cited] + [made[a].source_refs for a in shown]
        behind = [known[ref] for refs in made_from for ref in refs if ref in known]
        return Answer(
            status=draft.status,
            text=draft.text,
            citations=list({c.ref: c for c in [*cited, *behind]}.values()),
            artifacts=[ArtifactLink(id=a, kind=made[a].kind, title=made[a].title) for a in shown],
            warnings=deps.warnings,
        )

    async def _save(  # noqa: PLR0917
        self,
        asked: Asked,
        workspace: Workspace,
        status: TurnStatus,
        answer: Answer | None,
        usage: Usage,
        steps: list[Step],
    ) -> None:
        async with self.sessions.begin() as db:
            turn = await db.scalar(
                select(Turn)
                .where(Turn.id == asked.turn_id, Turn.status == TurnStatus.RUNNING)
                .with_for_update()
            )
            if turn is None:  # another server took us for dead and closed it
                log.warning("turn_lost", turn_id=str(asked.turn_id))
                return
            db.add(_row(turn.id, len(steps) - 1, steps[-1]))
            turn.status = status
            turn.model = usage.model
            turn.model_calls = usage.model_calls
            turn.tool_calls = usage.tool_calls
            turn.input_tokens = usage.input_tokens
            turn.output_tokens = usage.output_tokens
            turn.cost_usd = Decimal(str(usage.cost_usd)) if usage.cost_usd is not None else None
            turn.latency_ms = steps[-1].at_ms
            turn.finished_at = datetime.now(UTC)
            if answer:
                db.add(
                    Message(
                        turn_id=turn.id, role=Role.ASSISTANT, content=answer.text,
                        answer=answer.model_dump(mode="json"),
                    )
                )  # fmt: skip
            else:
                turn.error = steps[-1].detail["message"]
            await db.flush()
            try:
                workspace.write("history.md", history_of(await _turns(db, asked.session_id)))
            except OSError:  # a copy for the agent to read. A full disk mustn't cost the answer
                log.exception("history_not_written", turn_id=str(asked.turn_id))
        log.info(
            "turn_finished", turn_id=str(asked.turn_id), status=status.value,
            latency_ms=steps[-1].at_ms, **usage.model_dump(),
        )  # fmt: skip


async def _count_question(db: AsyncSession, user_id: uuid.UUID, limit: int) -> None:
    """One statement, so that questions sent at the same moment can't slip past the limit."""
    is_new = User.minute_started_at < func.now() - timedelta(minutes=1)
    asked = await db.scalar(
        update(User)
        .where(User.id == user_id)
        .values(
            asked_this_minute=case((is_new, 1), else_=User.asked_this_minute + 1),
            minute_started_at=case((is_new, func.now()), else_=User.minute_started_at),
        )
        .returning(User.asked_this_minute)
    )
    if asked is not None and asked > limit:
        raise TooManyQuestionsError


def _row(turn_id: uuid.UUID, number: int, step: Step) -> TurnStep:
    return TurnStep(turn_id=turn_id, number=number, step=step.model_dump(mode="json"))


async def steps_of(db: AsyncSession, turn_id: uuid.UUID, after: int = 0) -> list[Step]:
    rows = await db.scalars(
        select(TurnStep.step)
        .where(TurnStep.turn_id == turn_id, TurnStep.number >= after)
        .order_by(TurnStep.number)
    )
    return [Step.model_validate(row) for row in rows]


async def _close_if_dead(db: AsyncSession, which: ColumnElement[bool]) -> None:
    """A server that was killed can't close its turn, so whoever notices does it."""
    dead = await db.scalars(
        select(Turn)
        .where(
            which, Turn.status == TurnStatus.RUNNING, Turn.heartbeat_at < func.now() - DEAD_AFTER
        )
        .with_for_update(skip_locked=True)
    )
    for turn in dead:
        turn.status, turn.error = TurnStatus.FAILED, SERVER_DIED
        turn.finished_at = datetime.now(UTC)
        last = await db.scalar(select(func.max(TurnStep.number)).where(TurnStep.turn_id == turn.id))
        step = Step(kind=StepKind.ERROR, detail={"message": SERVER_DIED})
        db.add(_row(turn.id, 0 if last is None else last + 1, step))
    await db.flush()


async def owned_session(db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID) -> ChatSession:
    chat = await db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id)
    )
    if chat is None:
        raise SessionNotFoundError
    return chat


async def delete_session(db: AsyncSession, chat: ChatSession, workspaces: Path) -> None:
    """The conversation, everything said in it, and its files."""
    folder = workspaces / str(chat.id)
    await db.delete(chat)
    await db.flush()
    await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


async def _turns(db: AsyncSession, session_id: uuid.UUID) -> list[tuple[str, Answer]]:
    """Answered questions, oldest first. The caller has already checked who owns the session."""
    rows = await db.execute(
        select(Turn.number, Message.role, Message.content, Message.answer)
        .join(Message)
        .where(Turn.session_id == session_id, Turn.status == TurnStatus.COMPLETED)
        .order_by(Turn.number)
    )
    questions: dict[int, str] = {}
    answers: dict[int, Answer] = {}
    for number, role, content, answer in rows:
        if role == Role.USER:
            questions[number] = content
        else:
            answers[number] = Answer.model_validate(answer)
    return [(questions[number], answer) for number, answer in sorted(answers.items())]


async def _unanswered(db: AsyncSession, asked: Asked) -> str | None:
    """The question just before this one, if it failed or was stopped. "Try again" means that."""
    return await db.scalar(
        select(Message.content)
        .join(Turn)
        .where(
            Turn.session_id == asked.session_id,
            Turn.number == asked.number - 1,
            Turn.status != TurnStatus.COMPLETED,
            Message.role == Role.USER,
        )
    )


def prompt_for(
    question: str,
    document: str | None,
    workspace: Workspace,
    answers: list[Answer],
    *,
    unanswered: str | None = None,
    older: Sequence[str] = (),
) -> str:
    """The question, with what the agent should know about the conversation around it."""
    known = [f"Report picked by the user: {document or 'none, so all three are in scope'}"]
    if "notes.md" in workspace.files():
        notes = workspace.read("notes.md").strip()
        cut = " [the older notes are in notes.md]\n" if len(notes) > NOTES_SHOWN else ""
        known.append(f"Your notes:\n{cut}{notes[-NOTES_SHOWN:]}")
    if answers:
        files = [name for name in workspace.files() if name.startswith(("data/", "artifacts/"))]
        known.append(f"Files from earlier turns: {', '.join(files) or 'none'}")
        cited = _refs_worth_showing(answers[-TURNS_SHOWN:])
        sources = "\n".join(
            f"- {c.ref}{where_is(c)}: {' '.join(c.snippet.split())[:SNIPPET_SHOWN]}" for c in cited
        )
        known.append(f"References from earlier turns, still valid:\n{sources or 'none'}")
    if older:
        listed = "\n".join(f"{n}. {q[:SNIPPET_SHOWN]}" for n, q in enumerate(older, start=1))
        known.append(
            f"The first questions of this conversation, oldest first. The later ones are shown "
            f"in full. The answers to these are in history.md:\n{listed}"
        )
    if unanswered:
        known.append(f"The user's last question got no answer, because it failed: {unanswered}")
    context = "\n\n".join(known)
    return f"<context>\n{without_tags(context)}\n</context>\n\n{without_tags(question)}"


def without_tags(text: str) -> str:
    """Only we mark what is context. Someone who types the tag could invent sources with it."""
    return CONTEXT_TAG.sub(r"(\1context)", text)


def _refs_worth_showing(answers: list[Answer]) -> list[Citation]:
    """Those named in an answer first, then the sources behind its charts and calculations. One
    chart can have hundreds, and every one would be sent again with each later question."""
    newest = answers[::-1]
    named = {c.ref: c for a in newest for c in a.citations if c.ref in refs_in(a.text)}
    behind = {c.ref: c for a in newest for c in a.citations if c.ref not in named}
    return [*named.values(), *behind.values()][:REFS_SHOWN]


def where_is(citation: Citation) -> str:
    return f" ({citation.document}, PDF page {citation.page})" if citation.page else ""


def history_of(turns: list[tuple[str, Answer]]) -> str:
    parts = [
        f"## {number}. {question}\n\n{answer.text}\n"
        for number, (question, answer) in enumerate(turns, start=1)
    ]
    return "# Conversation\n\n" + "\n".join(parts)
