"""The web app, clicked through like a user would, on the real API with a scripted model."""

import asyncio
import json
import re
import uuid
from types import SimpleNamespace

import httpx2
import pytest
from streamlit.testing.v1 import AppTest

from censei.sandbox.contract import RunArtifact, RunResult, RunStatus
from tests.fakes import DATA
from tests.server import GOOD, LITERACY, call, say

pytestmark = pytest.mark.docker

APP = DATA.parent / "ui" / "app.py"
CHART = {"data": [{"type": "bar", "x": ["Yadgir"], "y": [51.83], "marker": {"color": "#636efa"}}]}


class App:
    """One browser tab. `cookies` are what the browser had when the page was opened."""

    def __init__(self, server, cookies: dict[str, str] | None = None) -> None:
        self.cookies = cookies or {}
        self.model = server.model
        self.page = AppTest.from_file(str(APP), default_timeout=20)

    async def run(self) -> None:
        with pytest.MonkeyPatch.context() as patch:
            # Streamlit's test page has no browser behind it, and so no cookies.
            browser = SimpleNamespace(cookies=self.cookies)
            patch.setattr("streamlit.runtime.context._get_client_context", lambda: browser)
            # In a thread, because the server it talks to is in this one.
            await asyncio.to_thread(self.page.run)
        assert not self.page.exception, self.page.exception

    async def click(self, label: str) -> None:
        [button] = [b for b in self.page.button if b.label == label]
        button.click()
        await self.run()

    async def ask(self, question: str, *replies) -> None:
        self.model.replies += replies
        self.page.chat_input[0].set_value(question)
        await self.run()

    @property
    def cookie_it_set(self) -> dict[str, str]:
        scripts = [h.proto.body for h in self.page.get("html") if "document.cookie" in h.proto.body]
        name, value = re.search(r'cookie = "(\w+)=([^;]*);', scripts[-1]).groups()
        return {name: value}

    @property
    def buttons(self) -> list[str]:
        return [b.label for b in self.page.button]

    @property
    def text(self) -> str:
        parts = (
            self.page.title, self.page.markdown, self.page.caption, self.page.text,
            self.page.error, self.page.info, self.page.code, self.page.success,
        )  # fmt: skip
        return "\n".join(str(element.value) for kind in parts for element in kind)


@pytest.fixture
async def app(server, monkeypatch):
    async def running() -> bool:
        return True

    monkeypatch.setenv("API_URL", str(server.http.base_url))
    monkeypatch.setattr(server.services.sandbox, "is_ready", running)
    app = App(server)
    await app.run()
    return app


@pytest.fixture
async def in_a_chat(app):
    """A user of its own: the demo account is shared, and so are its chats."""
    app.page.segmented_control[0].set_value("Sign up")
    await app.run()
    email = f"{uuid.uuid4()}@example.com"
    app.page.text_input[0].set_value(email)
    app.page.text_input[1].set_value("correct horse")
    await app.click("Sign up")
    assert email in app.text
    return app


@pytest.mark.req("R8")
async def test_one_click_is_enough_to_start(app):
    await app.click("Try it now")
    assert "What would you like to know?" in app.text
    assert "What was the literacy rate in Yadgir in 2011?" in app.buttons


async def test_a_wrong_password_says_so(app):
    app.page.text_input[0].set_value("nobody@example.com")
    app.page.text_input[1].set_value("wrong password")
    await app.click("Log in")
    assert "Wrong email or password." in app.text


@pytest.mark.req("R8")
async def test_an_example_question_is_asked_with_one_click(in_a_chat):
    in_a_chat.model.replies += [call("query_facts", **LITERACY), say(GOOD)]
    await in_a_chat.click("What was the literacy rate in Yadgir in 2011?")
    assert "literacy rate was 51.83% in 2011 :small[:orange-badge[Karnataka p. 50]]" in (
        in_a_chat.text
    )
    assert "Karnataka p. 50" in in_a_chat.buttons
    assert "What was the literacy rate in Yadgir in 2011?" in in_a_chat.buttons  # the history


async def test_a_question_about_one_report_is_limited_to_it(in_a_chat):
    in_a_chat.page.segmented_control[0].set_value("Odisha")
    await in_a_chat.run()
    assert "Summarize the key findings in this report" in in_a_chat.buttons
    await in_a_chat.ask(
        "Literacy in Yadgir?",
        call("query_facts", **LITERACY),
        call("search_docs", query="Yadgir"),
        say("Yadgir isn't in this report.", "refused"),
    )
    assert "limited to the odisha report" in str(in_a_chat.model.seen[-1])
    assert "Not found in the reports" in in_a_chat.text


@pytest.mark.req("R7")
async def test_a_citation_opens_the_page_with_its_quote(in_a_chat):
    await in_a_chat.ask("Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    await in_a_chat.click("Karnataka p. 50")
    assert "Yadgir: Literacy rate 2011, total: 51.83" in in_a_chat.text
    assert "scanned image" in in_a_chat.text


@pytest.mark.req("R3")
async def test_charts_and_tables_are_shown_inside_the_chat(server, in_a_chat):
    table = 'Place,Population,Literacy (%)\nBangalore,"9,621,551",87.67\nYadgir,"1,174,271",51.83'
    server.sandbox.result = RunResult(
        status=RunStatus.OK,
        stdout="51.83",
        artifacts=[
            RunArtifact(kind="chart", title="Literacy", content=json.dumps(CHART)),
            RunArtifact(kind="table", title="Two districts", content=table),
        ],
    )
    await in_a_chat.ask(
        "Chart and table, please",
        call("query_facts", **LITERACY),
        call("run_python", code="save_chart()", datasets=["D1"]),
        say("Yadgir is at 51.83% [R1].", artifacts=["A1", "A2"]),
    )
    [chart] = in_a_chat.page.get("plotly_chart")
    assert "#D97706" in chart.proto.spec  # our colour, not Plotly's
    [shown] = in_a_chat.page.dataframe
    assert shown.value["Population"].tolist() == [9621551, 1174271]  # numbers, so it sorts
    await in_a_chat.click("Calculation")
    assert "save_chart()" in in_a_chat.text


@pytest.mark.req("R19")
async def test_the_trace_shows_every_call_and_what_it_returned(server, in_a_chat):
    server.sandbox.result = RunResult(status=RunStatus.ERROR, stderr="KeyError: 'x'")
    await in_a_chat.ask(
        "Yadgir?",
        call("query_facts", **LITERACY),
        call("run_python", code="data['x']", datasets=["D1"]),
        say("It was 61.83% [S1]."),
        say(GOOD),
    )
    [steps] = [b for b in in_a_chat.buttons if re.match(r"[\d.]+ s · ", b)]
    await in_a_chat.click(steps)
    titles = [e.label for e in in_a_chat.page.expander]
    assert [t.partition("**")[2].partition("**")[0] for t in titles] == [
        "Model", "query_facts", "Model", "run_python", "Model", "Citation check", "Model",
    ]  # fmt: skip
    for shown in ("data['x']", "KeyError: 'x'", "61.83 is not in S1", "51.83"):
        assert shown in in_a_chat.text


async def test_a_reload_opens_the_same_chat_and_a_stranger_cannot(server, in_a_chat, monkeypatch):
    await in_a_chat.ask("Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    chat = in_a_chat.page.query_params["chat"]

    again = App(server, in_a_chat.cookie_it_set)
    again.page.query_params["chat"] = chat
    await again.run()
    assert "51.83%" in again.text

    stranger = App(server)
    stranger.page.query_params["chat"] = chat
    await stranger.run()
    await stranger.click("Try it now")
    assert "51.83%" not in stranger.text


async def test_an_answer_that_is_still_being_worked_out_is_picked_up_after_a_reload(
    server, in_a_chat
):
    await in_a_chat.ask("Hello", say("Hello.", "no_claim"))
    go = asyncio.Event()

    async def when_told():
        await go.wait()
        return say(GOOD)

    async def let_go():
        await asyncio.sleep(1)
        go.set()

    login = in_a_chat.page.session_state["login"]
    user = {"Authorization": f"Bearer {login.token}"}
    chat = in_a_chat.page.query_params["chat"]
    elsewhere = asyncio.create_task(
        server.ask(user, chat, "Yadgir?", call("query_facts", **LITERACY), when_told)
    )
    await asyncio.sleep(0.5)
    letting_go = asyncio.create_task(let_go())
    await in_a_chat.run()
    assert "51.83%" in in_a_chat.text
    await asyncio.gather(elsewhere, letting_go)


async def test_a_failed_question_can_be_asked_again_with_one_click(in_a_chat):
    async def broken():
        raise RuntimeError("the model is down")

    await in_a_chat.ask("Yadgir?", broken)
    assert "51.83%" not in in_a_chat.text
    in_a_chat.model.replies += [call("query_facts", **LITERACY), say(GOOD)]
    await in_a_chat.click("Ask again")
    assert "51.83%" in in_a_chat.text


async def test_a_deleted_chat_is_gone(in_a_chat):
    await in_a_chat.ask("Hello", say("Hello.", "no_claim"))
    await in_a_chat.click("Delete")
    assert "Hello" not in in_a_chat.buttons
    assert "What would you like to know?" in in_a_chat.text


async def test_logging_out_ends_the_login_for_good(server, in_a_chat):
    login = in_a_chat.page.session_state["login"]
    await in_a_chat.click("Log out")
    assert "Try it now" in in_a_chat.buttons
    assert in_a_chat.cookie_it_set == {"censei_login": ""}
    reply = await server.http.get("/sessions", headers={"Authorization": f"Bearer {login.token}"})
    assert reply.status_code == 401


@pytest.mark.req("R23")
async def test_the_setup_check_names_what_is_missing_and_the_fix(server, app):
    server.services.chat = None
    fresh = App(server)
    await fresh.run()
    assert "**Model key** needs attention" in fresh.text
    assert "NVIDIA_API_KEY" in fresh.text


async def test_it_says_how_to_start_the_api_when_it_is_down(monkeypatch, server):
    monkeypatch.setenv("API_URL", "http://127.0.0.1:1")
    app = App(server)
    await app.run()
    assert "docker compose up -d api" in app.text


async def test_a_dropped_connection_carries_on_without_repeating_steps(server):
    from ui.client import Api, connect

    class Dropping(httpx2.HTTPTransport):
        """Cuts the first stream after two steps."""

        cut = False

        def handle_request(self, request):
            reply = super().handle_request(request)
            if request.url.path.endswith("/turns") and not self.cut:
                self.cut = True
                return httpx2.Response(200, stream=Cut(reply.stream))
            return reply

    class Cut(httpx2.SyncByteStream):
        def __init__(self, stream) -> None:
            self.stream = stream

        def __iter__(self):
            sent = b""
            for part in self.stream:
                sent += part
                yield part
                if sent.count(b"data:") >= 2:
                    raise httpx2.ReadError("cut")

    user = await server.user()
    chat = await server.session(user)
    http = connect(str(server.http.base_url))
    http._transport = Dropping()
    api = Api(http, user["Authorization"].removeprefix("Bearer "))
    server.model.replies += [call("query_facts", **LITERACY), say(GOOD)]
    steps = await asyncio.to_thread(lambda: list(api.ask(chat, "Yadgir?")))
    assert [s.kind for s in steps] == [
        "model_call", "tool_call", "tool_result", "model_call", "answer",
    ]  # fmt: skip
