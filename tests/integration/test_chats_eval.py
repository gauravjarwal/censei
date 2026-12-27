"""The checks that run on real chats after they happened."""

from datetime import UTC, datetime, timedelta

from evals.chats import summarize, turns_since

from tests.server import GOOD, LITERACY, call, say


async def test_real_chats_can_be_checked_after_they_happened(server):
    start = datetime.now(UTC)
    user = await server.user()
    session = await server.session(user)
    await server.ask(user, session, "Yadgir?", call("query_facts", **LITERACY), say(GOOD))

    async def explode():
        raise RuntimeError

    await server.ask(user, session, "And Udupi?", explode)
    async with server.chat.sessions() as db:
        records = await turns_since(db, start, datetime.now(UTC) + timedelta(minutes=1))
    records = [r for r in records if str(r["session"]) == str(session)]
    answered, failed = records
    assert (answered["question"], answered["text"]) == ("Yadgir?", GOOD)
    assert answered["quotes_not_on_page"] == answered["check_problems"] == []
    assert [e["page"] for e in answered["evidence"]] == [50]
    assert failed["outcome"] == "failed"
    summary = summarize(records)
    assert (summary["questions"], summary["lines_to_judge"]) == (2, 1)
