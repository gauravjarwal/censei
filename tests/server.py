"""The real API on a real port, with a scripted model in place of Claude."""

import asyncio
import json
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx2
import uvicorn
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from censei.agent.run import CensusAgent, Limits
from censei.api.app import create_app
from censei.api.services import Services
from censei.chat import Chat
from censei.config import Settings
from censei.ontology.model import load_ontology
from tests.fakes import DATA, FakeSandbox, NoModel

SKILLS = DATA.parent / "skills"
LITERACY = {"measures": ["literacy rate"], "places": ["Yadgir"], "years": [2011]}
GOOD = "Yadgir's literacy rate was 51.83% in 2011 [S1]."


def call(tool: str, **args) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(tool, args)])


def say(text: str, status: str = "answered", artifacts: list[str] | None = None) -> ModelResponse:
    draft = {"status": status, "text": text, "artifacts": artifacts or []}
    return ModelResponse(parts=[TextPart(json.dumps(draft))])


@dataclass
class ScriptedModel:
    """Plays back replies in order, and keeps every conversation it was sent."""

    replies: list[ModelResponse | Callable] = field(default_factory=list)
    seen: list[list[ModelMessage]] = field(default_factory=list)

    async def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.seen.append(messages)
        reply = self.replies.pop(0)
        return await reply() if callable(reply) else reply


@dataclass
class Server:
    http: httpx2.AsyncClient
    model: ScriptedModel
    sandbox: FakeSandbox
    chat: Chat
    services: Services

    async def user(self) -> dict[str, str]:
        body = {"email": f"{uuid.uuid4()}@example.com", "password": "correct horse"}
        reply = await self.http.post("/auth/register", json=body)
        return {"Authorization": f"Bearer {reply.json()['token']}"}

    async def session(self, user: dict[str, str], **body) -> str:
        reply = await self.http.post("/sessions", json=body, headers=user)
        return reply.json()["id"]

    async def ask(self, user, session: str, question: str, *replies, key: str | None = None):
        """The steps, in order. `replies` is what the model will say."""
        self.model.replies += replies
        headers = user | ({"Idempotency-Key": key} if key else {})
        reply = await self.http.post(
            f"/sessions/{session}/turns", json={"question": question}, headers=headers
        )
        assert reply.status_code == 200, reply.text
        return steps_in(reply.text)


def steps_in(stream: str) -> list[dict]:
    return [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]


@asynccontextmanager
async def a_server(reports_db, tmp_path):
    settings = Settings(
        _env_file=None,
        anthropic_api_key="",
        nvidia_api_key="",
        postgres_host=reports_db.host,
        postgres_port=reports_db.port,
        postgres_user=reports_db.username,
        postgres_password=reports_db.password,
        postgres_db=reports_db.database,
        data_dir=DATA,
        skills_dir=SKILLS,
        workspace_dir=tmp_path,
        sandbox_socket="/nowhere",
    )
    app = create_app(settings)
    running = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    serving = asyncio.create_task(running.serve())
    async with asyncio.timeout(20):
        while not running.started:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    port = running.servers[0].sockets[0].getsockname()[1]
    model, sandbox = ScriptedModel(), FakeSandbox()
    services = app.state.services
    chat = Chat(
        sessions=services.sessions,
        agent=CensusAgent(FunctionModel(model), SKILLS, Limits(model_calls=6, seconds=5)),
        ontology=load_ontology(DATA / "ontology.yaml"),
        embedder=NoModel(DATA),
        sandbox=sandbox,
        skills=SKILLS,
        workspaces=tmp_path,
    )
    services.chat = chat
    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=20) as http:
        yield Server(http, model, sandbox, chat, services)
    running.should_exit = True
    await serving
