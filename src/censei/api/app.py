"""Builds the server.

uvicorn --factory censei.api.app:create_app
"""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from censei import auth, telemetry
from censei.agent.models import NoProviderKeyError, build_model
from censei.agent.run import CensusAgent, limits_for
from censei.api.routes import router
from censei.api.runs import Runs
from censei.api.services import Services
from censei.chat import Chat
from censei.config import Settings, get_settings
from censei.db.engine import create_engine, create_session_factory
from censei.ontology.model import load_ontology
from censei.pages import PageImages
from censei.retrieval.embeddings import Embedder
from censei.sandbox.client import SocketSandbox

log = structlog.get_logger()


def create_app(settings: Settings | None = None) -> FastAPI:
    chosen = settings or get_settings()
    app = FastAPI(title="Censei", lifespan=lambda app: lifespan(app, chosen))
    app.include_router(router)
    app.middleware("http")(add_request_id)
    app.state.traces = telemetry.start(app)
    return app


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI, settings: Settings) -> AsyncIterator[None]:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            telemetry.add_trace_id,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ]
    )
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    sandbox = SocketSandbox(str(settings.sandbox_socket))
    runs = Runs()
    app.state.services = Services(
        sessions=sessions,
        chat=build_chat(settings, sessions, sandbox),
        sandbox=sandbox,
        runs=runs,
        workspaces=settings.workspace_dir,
        pages=PageImages(settings.data_dir / "pages"),
        demo_email=settings.demo_email if settings.demo_user else None,
    )
    password = settings.demo_password.get_secret_value() if settings.demo_user else None
    async with sessions.begin() as db:
        await auth.set_demo(db, settings.demo_email, password)
    try:
        yield
    finally:
        await runs.stop_all()
        await sandbox.close()
        await engine.dispose()
        if app.state.traces:
            await asyncio.to_thread(app.state.traces.shutdown)  # sends what is still waiting


def build_chat(
    settings: Settings, sessions: async_sessionmaker[AsyncSession], sandbox: SocketSandbox
) -> Chat | None:
    try:
        model = build_model(settings)
    except NoProviderKeyError as error:
        log.error("no_model_key", problem=str(error))
        return None
    embedder = Embedder(settings.model_dir)
    embedder.query("load the model now, not on the first question")
    return Chat(
        sessions=sessions,
        agent=CensusAgent(model, settings.skills_dir, limits_for(settings)),
        ontology=load_ontology(settings.data_dir / "ontology.yaml"),
        embedder=embedder,
        sandbox=sandbox,
        skills=settings.skills_dir,
        workspaces=settings.workspace_dir,
        questions_per_minute=settings.questions_per_minute,
    )


async def add_request_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """The same id is in every log line about a request and in its response."""
    request_id = uuid.uuid4().hex[:12]
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response
