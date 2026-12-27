"""The whole server with a scripted model: login, asking, checking, memory, history, privacy."""

import asyncio
import uuid
from datetime import timedelta

import httpx2
import pytest
from pydantic_ai.messages import (
    ModelResponse,
    UserPromptPart,
)
from sqlalchemy import select, update

from censei import auth
from censei.db.models import Turn, TurnStep, User
from censei.sandbox.contract import RunArtifact, RunResult, RunStatus
from tests.server import (
    GOOD,
    LITERACY,
    call,
    say,
    steps_in,
)

pytestmark = pytest.mark.docker

# --- Asking


@pytest.mark.req("R7", "R8", "R19")
async def test_an_answer_streams_its_steps_and_ends_with_a_citation(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Literacy in Yadgir?", call("query_facts", **LITERACY), say(GOOD)
    )
    assert [s["kind"] for s in steps] == [
        "model_call", "tool_call", "tool_result", "model_call", "answer",
    ]  # fmt: skip
    answer = steps[-1]["detail"]["answer"]
    [citation] = answer["citations"]
    assert (answer["status"], answer["text"]) == ("answered", GOOD)
    assert (citation["ref"], citation["document"], citation["page"]) == ("S1", "karnataka", 50)
    assert "51.83" in citation["snippet"]


@pytest.mark.req("R7")
async def test_an_answer_that_fails_the_check_goes_back_to_the_model(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Literacy in Yadgir?",
        call("query_facts", **LITERACY), say("It was 61.83% [S1]."), say(GOOD),
    )  # fmt: skip
    [rejected] = [s for s in steps if s["kind"] == "rejected"]
    assert "61.83 is not in S1" in rejected["detail"]["message"]
    assert steps[-1]["detail"]["answer"]["text"] == GOOD


@pytest.mark.req("R7")
async def test_a_claim_the_model_keeps_getting_wrong_is_never_shown(server):
    user = await server.user()
    session = await server.session(user)
    stubborn = say(f"{GOOD}\n\nThat is 99% of the average [S1].")
    steps = await server.ask(
        user, session, "Literacy?", call("query_facts", **LITERACY), *[stubborn] * 3
    )
    answer = steps[-1]["detail"]["answer"]
    assert (answer["status"], answer["text"]) == ("partial", GOOD)
    assert "removed" in answer["warnings"][0]

    steps = await server.ask(user, session, "Again?", *[say("It was 99% [S1].")] * 3)
    answer = steps[-1]["detail"]["answer"]
    assert answer["status"] == "refused"
    assert "99" not in answer["text"]
    assert "held back" in answer["warnings"][0]  # or the trace would say that the check passed


async def test_a_missing_chart_costs_the_chart_and_not_the_answer(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Literacy?",
        call("query_facts", **LITERACY), *[say(GOOD, artifacts=["A7"])] * 3,
    )  # fmt: skip
    answer = steps[-1]["detail"]["answer"]
    assert (answer["status"], answer["text"], answer["artifacts"]) == ("answered", GOOD, [])
    assert "wasn't made" in answer["warnings"][0]


async def test_a_chart_can_be_fetched_with_its_code_and_sources(server):
    user = await server.user()
    session = await server.session(user)
    chart = RunArtifact(kind="chart", title="Literacy", content='{"data": []}')
    server.sandbox.result = RunResult(status=RunStatus.OK, stdout="51.83", artifacts=[chart])
    steps = await server.ask(
        user, session, "Chart it",
        call("query_facts", **LITERACY),
        call("run_python", code="save_chart()", datasets=["D1"]),
        say("Yadgir is at 51.83% [R1]."),
    )  # fmt: skip
    answer = steps[-1]["detail"]["answer"]
    assert answer["artifacts"] == [{"id": "A1", "kind": "chart", "title": "Literacy"}]
    # The code's own sources are cited too, so the number leads back to a page.
    assert [c["ref"] for c in answer["citations"]] == ["R1", "S1"]
    made = (await server.http.get(f"/sessions/{session}/artifacts/A1", headers=user)).json()
    assert (made["code"], made["source_refs"]) == ("save_chart()", ["S1"])


# --- Memory


@pytest.mark.req("R6", "R13")
async def test_later_questions_see_earlier_answers_files_and_references(server):
    user = await server.user()
    session = await server.session(user, document="karnataka")
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    steps = await server.ask(user, session, "Say it again", say(GOOD))
    assert steps[-1]["detail"]["answer"]["citations"][0]["page"] == 50  # S1 still works

    sent = server.model.seen[-1]
    assert sent[0].parts[0].content == "Yadgir?"
    assert GOOD in sent[1].parts[0].content
    [latest] = [p.content for p in sent[-1].parts if isinstance(p, UserPromptPart)]
    assert "Karnataka" in latest
    assert "data/D1.csv" in latest
    assert "S1 (karnataka, PDF page 50): " in latest
    history = (server.chat.workspaces / session / "history.md").read_text()
    assert history.count(GOOD) == 2


async def test_a_tables_sources_are_cited_even_if_the_text_names_none_of_them(server):
    user = await server.user()
    session = await server.session(user)
    table = RunArtifact(kind="table", title="Literacy", content="place,value\nYadgir,51.83\n")
    server.sandbox.result = RunResult(status=RunStatus.OK, stdout="", artifacts=[table])
    both = LITERACY | {"places": ["Yadgir", "Udupi"]}
    steps = await server.ask(
        user, session, "Table?",
        call("query_facts", **both), call("run_python", code="save_table()", datasets=["D1"]),
        say(GOOD.replace("S1", "S2"), artifacts=["A1"]),
    )  # fmt: skip
    answer = steps[-1]["detail"]["answer"]
    assert sorted(c["ref"] for c in answer["citations"]) == ["S1", "S2"]


async def test_history_survives_and_can_be_listed_opened_and_deleted(server):
    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    [listed] = (await server.http.get("/sessions", headers=user)).json()
    assert (listed["id"], listed["title"]) == (session, "Yadgir?")
    [turn] = (await server.http.get(f"/sessions/{session}", headers=user)).json()["turns"]
    assert (turn["question"], turn["answer"]["text"]) == ("Yadgir?", GOOD)
    assert (turn["model_calls"], turn["tool_calls"]) == (2, 1)

    assert (server.chat.workspaces / session).exists()
    assert (await server.http.delete(f"/sessions/{session}", headers=user)).status_code == 204
    assert (await server.http.get(f"/sessions/{session}", headers=user)).status_code == 404
    assert not (server.chat.workspaces / session).exists()


@pytest.mark.req("R19")
async def test_the_trace_shows_what_every_tool_was_asked_and_returned(server):
    user = await server.user()
    session = await server.session(user)
    live = await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    trace = (await server.http.get(f"/sessions/{session}/turns/1/trace", headers=user)).json()
    assert trace == live
    [asked] = [s for s in trace if s["kind"] == "tool_call"]
    [returned] = [s for s in trace if s["kind"] == "tool_result"]
    assert asked["detail"]["input"]["places"] == ["Yadgir"]
    assert "51.83" in returned["detail"]["output"]["rows"]


# --- When things go wrong


async def test_asking_twice_with_one_key_answers_once(server):
    user = await server.user()
    session = await server.session(user)
    replies = [call("query_facts", **LITERACY), say(GOOD)]
    first = await server.ask(user, session, "Yadgir?", *replies, key="k1")
    again = await server.ask(user, session, "Yadgir?", key="k1")
    assert again == first
    assert len(server.model.seen) == 2


async def test_a_second_question_must_wait_and_a_run_can_be_stopped(server):
    user = await server.user()
    session = await server.session(user)
    thinking = asyncio.Event()

    async def think_forever() -> ModelResponse:
        thinking.set()
        await asyncio.sleep(60)
        raise AssertionError

    first = asyncio.create_task(server.ask(user, session, "Slow?", think_forever))
    await thinking.wait()
    url = f"/sessions/{session}/turns"
    second = await server.http.post(url, json={"question": "Me too?"}, headers=user)
    assert second.status_code == 409
    stopped = await server.http.post(f"{url}/1/cancel", headers=user)
    assert stopped.json() == {"stopped": True}
    assert (await first)[-1]["detail"]["message"] == "Stopped."
    [turn] = (await server.http.get(f"/sessions/{session}", headers=user)).json()["turns"]
    assert (turn["status"], turn["error"]) == ("cancelled", "Stopped.")
    assert (await server.ask(user, session, "Now?", say("No.", "no_claim")))[-1]["kind"] == "answer"


async def test_closing_the_browser_does_not_lose_the_answer(server):
    user = await server.user()
    session = await server.session(user)
    go = asyncio.Event()

    async def wait_then_answer() -> ModelResponse:
        await go.wait()
        return say("Not there.", "no_claim")

    server.model.replies += [wait_then_answer]
    url = f"/sessions/{session}/turns"
    with pytest.raises(httpx2.ReadTimeout):
        await server.http.post(url, json={"question": "Q?"}, headers=user, timeout=0.5)
    go.set()
    async with asyncio.timeout(5):
        while True:
            [turn] = (await server.http.get(f"/sessions/{session}", headers=user)).json()["turns"]
            if turn["status"] != "running":
                break
            await asyncio.sleep(0.05)
    assert turn["answer"]["text"] == "Not there."


async def test_running_out_of_steps_or_time_is_explained(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(user, session, "Loop?", *[call("query_facts", **LITERACY)] * 7)
    server.model.replies.clear()
    assert "too many steps" in steps[-1]["detail"]["message"]

    async def too_slow() -> ModelResponse:
        await asyncio.sleep(30)
        raise AssertionError

    steps = await server.ask(user, session, "Slow?", too_slow)
    assert "too long" in steps[-1]["detail"]["message"]


async def test_an_unexpected_error_is_not_shown_to_the_user(server):
    async def explode() -> ModelResponse:
        raise RuntimeError("secret path /etc/x")

    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(user, session, "Q?", explode)
    assert steps[-1]["detail"]["message"] == "Something went wrong on our side. Please try again."
    assert "secret" not in str(steps[-1])


async def test_a_turn_left_by_a_killed_server_does_not_block_the_conversation(server):
    user = await server.user()
    session = await server.session(user)
    await server.chat.ask(await owner(server, user), uuid.UUID(session), "Lost?", "k")
    async with server.chat.sessions.begin() as db:
        await db.execute(
            update(Turn)
            .where(Turn.session_id == uuid.UUID(session))
            .values(heartbeat_at=Turn.heartbeat_at - timedelta(minutes=1))
        )
    assert (await server.ask(user, session, "Next?", say("No.", "no_claim")))[-1][
        "kind"
    ] == "answer"


async def owner(server, user) -> uuid.UUID:
    async with server.chat.sessions() as db:
        return (await auth.user_for(db, user["Authorization"].removeprefix("Bearer "))).id


# --- Accounts and privacy


async def test_nobody_can_reach_another_users_conversation(server):
    owner_, other = await server.user(), await server.user()
    session = await server.session(owner_)
    await server.ask(owner_, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    base = f"/sessions/{session}"
    for method, url in [
        ("GET", base),
        ("DELETE", base),
        ("GET", f"{base}/turns/1/trace"),
        ("POST", f"{base}/turns/1/cancel"),
        ("GET", f"{base}/artifacts/A1"),
    ]:
        assert (await server.http.request(method, url, headers=other)).status_code == 404, url
        assert (await server.http.request(method, url)).status_code == 401, url
    asked = await server.http.post(f"{base}/turns", json={"question": "Hi"}, headers=other)
    assert asked.status_code == 404
    assert (await server.http.get("/sessions", headers=other)).json() == []
    assert (await server.http.get(base, headers=owner_)).status_code == 200


async def test_logging_in_and_out(server):
    account = {"email": f"{uuid.uuid4()}@Example.com", "password": "correct horse"}
    assert (await server.http.post("/auth/register", json=account)).status_code == 201
    assert (await server.http.post("/auth/register", json=account)).status_code == 409
    wrong = await server.http.post("/auth/login", json=account | {"password": "wrong"})
    nobody = await server.http.post("/auth/login", json={"email": "x@y.z", "password": "wrong"})
    assert (wrong.status_code, wrong.json()) == (nobody.status_code, nobody.json())
    token = (await server.http.post("/auth/login", json=account)).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await server.http.get("/sessions", headers=headers)).status_code == 200
    assert (await server.http.post("/auth/logout", headers=headers)).status_code == 204
    assert (await server.http.get("/sessions", headers=headers)).status_code == 401


async def test_the_demo_account_works(server):
    demo = {"email": "demo@example.com", "password": "census-demo"}
    assert (await server.http.post("/auth/login", json=demo)).status_code == 200


async def test_readiness_names_what_is_wrong_and_how_to_fix_it(server):
    reply = await server.http.get("/health/ready")
    assert reply.status_code == 503
    checks = {c["name"]: c for c in reply.json()["checks"]}
    assert checks["Reports loaded"]["ok"]
    assert not checks["Code sandbox"]["ok"]
    assert "sandbox" in checks["Code sandbox"]["fix"]


async def test_without_a_model_key_only_asking_is_unavailable(server):
    user = await server.user()
    session = await server.session(user)
    server.services.chat = None
    reply = await server.http.post(
        f"/sessions/{session}/turns", json={"question": "Hi"}, headers=user
    )
    assert reply.status_code == 503
    assert "ANTHROPIC_API_KEY" in reply.json()["detail"]
    assert (await server.http.get("/sessions", headers=user)).status_code == 200


# --- Cases a reviewer broke the first version with


@pytest.mark.req("R6")
async def test_a_question_about_the_conversation_is_answered(server):
    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    reply = "You first asked about Yadgir, and I said 51.83% [S1]."
    steps = await server.ask(user, session, "What did I ask first?", say(reply, "no_claim"))
    answer = steps[-1]["detail"]["answer"]
    assert (answer["status"], answer["text"]) == ("no_claim", reply)
    assert [s["kind"] for s in steps] == ["model_call", "answer"]


async def test_no_claim_is_not_a_way_around_the_check(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Raichur?", *[say("Raichur is at 59.56%.", "no_claim")] * 3
    )
    answer = steps[-1]["detail"]["answer"]
    assert answer["status"] == "refused"
    assert "59" not in answer["text"]


@pytest.mark.req("R7")
async def test_a_claim_without_numbers_is_not_let_through_as_small_talk(server):
    user = await server.user()
    session = await server.session(user)
    claim = "Udupi is the richest place in the south."
    asked = "Just small talk, no sources: which place is the richest?"
    steps = await server.ask(user, session, asked, *[say(claim, "no_claim")] * 3)
    answer = steps[-1]["detail"]["answer"]
    assert answer["status"] == "refused"
    assert "Udupi" not in answer["text"]


async def test_a_script_that_was_run_can_be_quoted(server):
    user = await server.user()
    session = await server.session(user)
    code = "print(sum(range(1, 11)))"
    server.sandbox.result = RunResult(status=RunStatus.OK, stdout="55\n")
    reply = f"```python\n{code}\n```\n\nIt printed 55."
    steps = await server.ask(
        user, session, "Add up 1 to 10", call("run_python", code=code), say(reply, "no_claim")
    )
    assert steps[-1]["detail"]["answer"]["text"] == reply


@pytest.mark.parametrize("not_yet", [" ", "Let me check how the reports define literacy."])
async def test_an_empty_answer_or_a_plan_is_never_shown(server, not_yet):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user,
        session,
        "Yadgir?",
        say(not_yet, "no_claim"),
        call("query_facts", **LITERACY),
        say(GOOD),
    )
    assert steps[-1]["detail"]["answer"]["text"] == GOOD
    steps = await server.ask(user, session, "Again?", *[say(not_yet, "no_claim")] * 3)
    assert "couldn't back up an answer" in steps[-1]["detail"]["answer"]["text"]


async def test_something_is_only_called_missing_after_a_search(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Population in 1961?",
        say("It isn't there.", "refused"),
        call("search_docs", query="population 1961", include_charts=True),
        say("I can't find it.", "refused"),
    )  # fmt: skip
    [rejected] = [s for s in steps if s["kind"] == "rejected"]
    assert "search_docs" in rejected["detail"]["message"]
    assert steps[-1]["detail"]["answer"]["text"] == "I can't find it."


async def test_try_again_knows_which_question_failed(server):
    async def explode() -> ModelResponse:
        raise RuntimeError

    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Literacy in Yadgir?", explode)
    await server.ask(user, session, "Try again", call("query_facts", **LITERACY), say(GOOD))
    latest = server.model.seen[-1][-3].parts[-1].content
    assert "got no answer, because it failed: Literacy in Yadgir?" in latest


# --- Cases the cloud review found


async def test_a_note_or_a_print_cannot_pass_off_a_census_figure(server):
    user = await server.user()
    session = await server.session(user)
    server.sandbox.result = RunResult(status=RunStatus.OK, stdout="94.0\n")
    claim = "Kerala's literacy rate is 94.0%."
    steps = await server.ask(
        user, session, "Literacy in Kerala?",
        call("save_note", text=claim), call("run_python", code="print(94.0)"),
        *[say(claim, "no_claim")] * 3,
    )  # fmt: skip
    assert "94" not in steps[-1]["detail"]["answer"]["text"]


async def test_an_earlier_figure_can_be_repeated_only_with_its_source(server):
    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    cited = "You asked about Yadgir, and I said 51.83% [S1]."
    steps = await server.ask(
        user, session, "What did you say?",
        say(cited.replace(" [S1]", ""), "no_claim"), say(cited, "no_claim"),
    )  # fmt: skip
    assert [s["kind"] for s in steps].count("rejected") == 1
    assert steps[-1]["detail"]["answer"]["citations"][0]["page"] == 50


async def test_a_refusal_does_not_show_a_chart_it_never_mentioned(server):
    user = await server.user()
    session = await server.session(user)
    chart = RunArtifact(kind="chart", title="Literacy", content='{"data": []}')
    server.sandbox.result = RunResult(status=RunStatus.OK, stdout="51.83", artifacts=[chart])
    steps = await server.ask(
        user, session, "Chart it for 2021",
        call("query_facts", **LITERACY), call("search_docs", query="literacy 2021"),
        call("run_python", code="save_chart()", datasets=["D1"]),
        say("I can't find 2021 in the reports.", "refused"),
    )  # fmt: skip
    answer = steps[-1]["detail"]["answer"]
    assert (answer["status"], answer["artifacts"], answer["citations"]) == ("refused", [], [])


async def test_an_answer_that_cannot_be_saved_ends_in_an_error_and_frees_the_chat(
    server, monkeypatch
):
    user = await server.user()
    session = await server.session(user)

    async def disk_full(*args):
        raise OSError("No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(server.chat, "_save", disk_full)
        steps = await server.ask(user, session, "Hi", say("Hello.", "no_claim"))
    assert steps[-1]["kind"] == "error"
    assert "couldn't be saved" in steps[-1]["detail"]["message"]
    steps = await server.ask(user, session, "Hi again", say("Hello.", "no_claim"))
    assert steps[-1]["kind"] == "answer"


async def test_a_failed_turn_still_reports_what_it_used(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(user, session, "Loop?", *[call("query_facts", **LITERACY)] * 7)
    server.model.replies.clear()
    assert steps[-1]["kind"] == "error"
    assert steps[-1]["detail"]["usage"]["model_calls"] == 6


# --- Cases golden set v3 found


async def test_the_agent_knows_the_page_of_an_earlier_figure_and_may_name_it(server):
    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    steps = await server.ask(
        user, session, "What page is that on?", say("It is on page 50 of the Karnataka PDF [S1].")
    )
    assert "S1 (karnataka, PDF page 50)" in str(server.model.seen[-1])
    assert [s["kind"] for s in steps].count("rejected") == 0


async def test_the_first_question_of_a_long_chat_is_not_forgotten(server):
    user = await server.user()
    session = await server.session(user)
    for number in range(1, 9):
        await server.ask(user, session, f"Question {number}?", say("Hello.", "no_claim"))
    prompt = str(server.model.seen[-1][-1])
    assert "1. Question 1?" in prompt
    assert "2. Question 2?" not in prompt  # still shown in full


async def test_a_clarifying_question_is_asked_even_if_the_check_removes_the_rest(server):
    user = await server.user()
    session = await server.session(user)
    bad = say("Udupi leads all other districts.", "needs_clarification")
    steps = await server.ask(user, session, "Is it higher there?", bad, bad, bad)
    answer = steps[-1]["detail"]["answer"]
    assert (answer["status"], answer["text"][-1]) == ("needs_clarification", "?")


async def test_the_agent_can_fix_its_own_broken_code(server):
    user = await server.user()
    session = await server.session(user)
    traceback = "KeyError: 'litracy_rate'"
    server.sandbox.result = RunResult(status=RunStatus.ERROR, stderr=traceback)

    async def fixed() -> ModelResponse:
        assert traceback in str(server.model.seen[-1])
        server.sandbox.result = RunResult(status=RunStatus.OK, stdout="51.83")
        return call("run_python", code="print(data['D1'].value[0])", datasets=["D1"])

    steps = await server.ask(
        user, session, "Compute it",
        call("query_facts", **LITERACY),
        call("run_python", code="print(data['D1'].litracy_rate)", datasets=["D1"]),
        fixed, say("The rate is 51.83% [R1]."),
    )  # fmt: skip
    runs = [s for s in steps if s["kind"] == "tool_result" and s["name"] == "run_python"]
    assert [r["detail"]["output"]["status"] for r in runs] == ["error", "ok"]
    assert steps[-1]["detail"]["answer"]["status"] == "answered"


# --- Cases golden set v4 found


@pytest.mark.parametrize(
    ("code", "result", "answer"),
    [
        (
            "import numpy as np; print(np.arange(12).sum())",  # "MP" is inside "import"
            RunResult(status=RunStatus.OK, stdout="66"),
            "It printed 66.",
        ),
        (
            "while True: pass",
            RunResult(status=RunStatus.TIMEOUT),
            "It never ended, so it was stopped after 20 seconds.",
        ),
    ],
)
async def test_the_agent_may_say_what_unrelated_code_did(server, code, result, answer):
    user = await server.user()
    session = await server.session(user)
    server.sandbox.result = result
    steps = await server.ask(
        user, session, f"Run this: {code}", call("run_python", code=code), say(answer, "no_claim")
    )
    assert steps[-1]["detail"]["answer"]["text"] == answer
    assert "rejected" not in [s["kind"] for s in steps]


async def test_it_searches_the_charts_before_saying_something_is_not_printed(server):
    """An answer can have the right figure and still say something false about the reports."""
    user = await server.user()
    session = await server.session(user)
    right = "Yadgir's literacy rate was 51.83% in 2011 [S1]."
    steps = await server.ask(
        user, session, "Literacy in Yadgir in 2011?",
        call("query_facts", **LITERACY),
        call("search_docs", query="literacy 1991"),
        say(f"{right} The reports don't print the total for 1991 [S1]."),
        call("search_docs", query="literacy 1991", include_charts=True),
        say(right),
    )  # fmt: skip
    [rejected] = [s for s in steps if s["kind"] == "rejected"]
    assert "include_charts" in rejected["detail"]["message"]
    assert steps[-1]["detail"]["answer"]["text"] == right


async def test_it_searches_before_saying_the_reports_stop_at_three_states(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(
        user, session, "Which Indian state has the best literacy?",
        call("query_facts", **LITERACY),
        say("Yadgir has 51.83% [S1]. The reports cover only these three states [S1]."),
        call("search_docs", query="highest literacy rate among the states"),
        say("Yadgir has 51.83% [S1]. I found nothing on other states [S1]."),
    )  # fmt: skip
    [rejected] = [s for s in steps if s["kind"] == "rejected"]
    assert "search_docs" in rejected["detail"]["message"]
    assert steps[-1]["kind"] == "answer"


async def test_a_figure_comes_with_the_page_and_table_it_was_printed_in(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    [found] = [s for s in steps if s["kind"] == "tool_result"]
    assert "Printed in the karnataka report, PDF page 50" in str(found["detail"]["output"]["notes"])


# --- What the web app needs


async def test_a_report_page_can_be_seen_after_logging_in(server):
    user = await server.user()
    page = await server.http.get("/documents/karnataka/pages/50.webp", headers=user)
    assert (page.status_code, page.headers["content-type"]) == (200, "image/webp")
    assert (await server.http.get("/documents/karnataka/pages/50.webp")).status_code == 401
    for wrong in ("karnataka/pages/83", "kerala/pages/1", "..%2Fpages%2Fkarnataka/pages/50"):
        reply = await server.http.get(f"/documents/{wrong}.webp", headers=user)
        assert reply.status_code == 404


async def test_a_source_is_marked_on_its_page_for_its_owner_only(server):
    user = await server.user()
    session = await server.session(user)
    await server.ask(
        user, session, "Balaghat?",
        call("query_facts", measures=["sex ratio"], places=["Balaghat"], years=[2011]),
        say("Balaghat had 1,021 females per 1,000 males in 2011 [S1]."),
    )  # fmt: skip
    path = f"/sessions/{session}/turns/1/sources/{{}}/highlight"
    boxes = (await server.http.get(path.format("S1"), headers=user)).json()
    assert [b["exact"] for b in boxes] == [False, True]
    assert (await server.http.get(path.format("S9"), headers=user)).status_code == 404
    stranger = await server.user()
    assert (await server.http.get(path.format("S1"), headers=stranger)).status_code == 404


async def test_a_finished_answer_can_be_streamed_again(server):
    user = await server.user()
    session = await server.session(user)
    steps = await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    path = f"/sessions/{session}/turns/1/stream"
    assert steps_in((await server.http.get(path, headers=user)).text) == steps
    stranger = await server.user()
    assert (await server.http.get(path, headers=stranger)).status_code == 404


async def test_the_demo_account_needs_no_password_and_can_be_turned_off(server):
    token = (await server.http.post("/auth/demo")).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await server.http.get("/sessions", headers=headers)).status_code == 200
    server.services.demo_email = None
    assert (await server.http.post("/auth/demo")).status_code == 404


async def test_closing_the_demo_account_also_ends_logins_that_exist(server):
    login = {"email": "closing@example.com", "password": "census-demo"}
    sessions = server.services.sessions
    async with sessions.begin() as db:
        await auth.set_demo(db, login["email"], login["password"])
    token = (await server.http.post("/auth/login", json=login)).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    async with sessions.begin() as db:
        await auth.set_demo(db, login["email"], None)
    assert (await server.http.get("/sessions", headers=headers)).status_code == 401
    assert (await server.http.post("/auth/login", json=login)).status_code == 401

    async with sessions.begin() as db:
        await auth.set_demo(db, login["email"], login["password"])
    assert (await server.http.post("/auth/login", json=login)).status_code == 200


# --- Limits and traces


async def test_a_user_can_ask_only_so_many_questions_a_minute(server):
    server.chat.questions_per_minute = 2
    user, other = await server.user(), await server.user()
    session = await server.session(user)
    for _ in range(2):
        await server.ask(user, session, "Hello", say("Hello.", "no_claim"))
    await server.http.delete(f"/sessions/{session}", headers=user)  # doesn't reset the count
    session = await server.session(user)
    path, body = f"/sessions/{session}/turns", {"question": "Hello"}
    reply = await server.http.post(path, json=body, headers=user)
    assert (reply.status_code, reply.headers["retry-after"]) == (429, "60")
    assert "wait a minute" in reply.json()["detail"]
    theirs = await server.session(other)
    await server.ask(other, theirs, "Hello", say("Hello.", "no_claim"))

    async with server.services.sessions.begin() as db:
        await db.execute(
            update(User).values(minute_started_at=User.created_at - timedelta(hours=1))
        )
    await server.ask(user, session, "Hello", say("Hello.", "no_claim"))


async def test_questions_sent_together_cannot_slip_past_the_limit(server):
    server.chat.questions_per_minute = 3
    user = await server.user()
    chats = [await server.session(user) for _ in range(8)]
    server.model.replies += [say("Hello.", "no_claim")] * 3
    replies = await asyncio.gather(
        *(
            server.http.post(f"/sessions/{c}/turns", json={"question": "Hello"}, headers=user)
            for c in chats
        )
    )
    assert sorted(r.status_code for r in replies) == [200] * 3 + [429] * 5


# --- More than one API server


async def running_turn(server, user, session, reply) -> asyncio.Task:
    """A question that `server` is busy with, once its first model call has started."""
    started = asyncio.Event()

    async def when_called() -> ModelResponse:
        started.set()
        return await reply()

    asking = asyncio.create_task(
        server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), when_called, key="k")
    )
    await started.wait()
    return asking


async def test_another_server_shows_the_same_run_live(two_servers):
    one, two = two_servers
    user = await one.user()
    session = await one.session(user)
    go = asyncio.Event()

    async def when_told() -> ModelResponse:
        await go.wait()
        return say(GOOD)

    asking = await running_turn(one, user, session, when_told)
    joined = asyncio.create_task(two.ask(user, session, "Yadgir?", key="k"))
    await asyncio.sleep(0.5)
    trace = (await two.http.get(f"/sessions/{session}/turns/1/trace", headers=user)).json()
    assert "tool_result" in [step["kind"] for step in trace]  # before the run is over
    go.set()
    assert await joined == await asking
    assert two.model.seen == []


async def test_another_server_can_stop_a_run(two_servers):
    one, two = two_servers
    user = await one.user()
    session = await one.session(user)

    async def think_forever() -> ModelResponse:
        await asyncio.sleep(60)
        raise AssertionError

    asking = await running_turn(one, user, session, think_forever)
    stopped = await two.http.post(f"/sessions/{session}/turns/1/cancel", headers=user)
    assert stopped.json() == {"stopped": True}
    assert (await asking)[-1]["detail"]["message"] == "Stopped."
    assert (await two.ask(user, session, "Next?", say("No.", "no_claim")))[-1]["kind"] == "answer"


async def test_a_dead_servers_run_is_closed_by_another_and_stays_closed(two_servers, monkeypatch):
    one, two = two_servers
    user = await one.user()
    session = await one.session(user)
    go = asyncio.Event()

    async def when_told() -> ModelResponse:
        await go.wait()
        return say(GOOD)

    async def silent(turn_id) -> bool:
        return True

    monkeypatch.setattr(one.chat, "heartbeat", silent)  # as if it had frozen
    asking = await running_turn(one, user, session, when_told)
    async with two.chat.sessions.begin() as db:
        await db.execute(
            update(Turn)
            .where(Turn.session_id == uuid.UUID(session))
            .values(heartbeat_at=Turn.heartbeat_at - timedelta(minutes=1))
        )
    followed = await two.ask(user, session, "Yadgir?", key="k")
    assert "server stopped" in followed[-1]["detail"]["message"]
    go.set()  # it wakes up and tries to finish a turn that is no longer its own
    await asking
    await asyncio.sleep(0.3)
    [turn] = (await two.http.get(f"/sessions/{session}", headers=user)).json()["turns"]
    assert turn["status"] == "failed"
    trace = (await two.http.get(f"/sessions/{session}/turns/1/trace", headers=user)).json()
    assert [step["kind"] for step in trace].count("error") == 1


async def test_a_chart_made_on_one_server_opens_on_another(two_servers):
    one, two = two_servers
    user = await one.user()
    session = await one.session(user)
    chart = RunArtifact(kind="chart", title="Literacy", content='{"data": []}')
    one.sandbox.result = RunResult(status=RunStatus.OK, stdout="51.83", artifacts=[chart])
    await one.ask(
        user, session, "Chart it",
        call("query_facts", **LITERACY),
        call("run_python", code="save_chart()", datasets=["D1"]),
        say(GOOD, artifacts=["A1"]),
    )  # fmt: skip
    opened = await two.http.get(f"/sessions/{session}/artifacts/A1", headers=user)
    assert opened.json()["title"] == "Literacy"


async def test_every_step_is_kept_in_the_database_with_its_time(server):
    user = await server.user()
    session = await server.session(user)
    live = await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))
    async with server.chat.sessions() as db:
        rows = list(
            await db.scalars(
                select(TurnStep)
                .join(Turn)
                .where(Turn.session_id == uuid.UUID(session))
                .order_by(TurnStep.number)
            )
        )
    assert [row.step for row in rows] == live
    times = [row.created_at for row in rows]
    assert times == sorted(times)
    assert len(set(times)) > 1
