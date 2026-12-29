"""Choosing a provider, and keeping conversations with Claude append-only."""

import json
import time
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.profiles.openai import OpenAIJsonSchemaTransformer

from censei.agent.models import NoProviderKeyError, build_model, claude, http, nvidia
from censei.agent.run import Limits, limits_for
from censei.config import Settings


def settings(**keys: str) -> Settings:
    blank = dict.fromkeys(("anthropic_api_key", "nvidia_api_key"), "")
    return Settings(_env_file=None, **(blank | keys))


def test_claude_is_preferred_and_nvidia_is_the_backup():
    model = build_model(settings(anthropic_api_key="a", nvidia_api_key="b"))
    assert isinstance(model, FallbackModel)
    assert [m.system for m in model.models] == ["anthropic", "nvidia", "nvidia"]


def test_one_key_of_either_kind_is_enough():
    assert build_model(settings(anthropic_api_key="a")).system == "anthropic"
    free = build_model(settings(nvidia_api_key="b"))
    assert isinstance(free, FallbackModel)
    assert [m.model_name.split("/")[0] for m in free.models] == ["nvidia", "qwen"]


async def test_a_refused_free_model_hands_over_to_the_next_one():
    """NVIDIA answers 429 for one model while another still works with the same key."""
    asked = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        name = json.loads(request.content)["model"]
        asked.append(name)
        if name == "first":
            return httpx2.Response(429, json={"title": "Too Many Requests"})
        message = {"role": "assistant", "content": "Hello"}
        return httpx2.Response(200, json={
            "id": "1", "object": "chat.completion", "created": 1, "model": name,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        })  # fmt: skip

    client = http(httpx2.MockTransport(respond))
    models = FallbackModel(nvidia("first", "k", client), nvidia("second", "k", client))
    assert (await Agent(models).run("Hi")).output == "Hello"
    assert asked[-1] == "second"


def test_no_key_gives_a_clear_error():
    with pytest.raises(NoProviderKeyError, match="ANTHROPIC_API_KEY"):
        build_model(settings())


def test_a_free_model_gets_more_time_and_claude_keeps_its_own_limits():
    assert limits_for(settings(anthropic_api_key="a", nvidia_api_key="b")) == Limits()
    assert limits_for(settings(nvidia_api_key="b")).seconds > Limits().seconds


def test_only_qwen_gets_the_stricter_tool_format():
    qwen = nvidia("qwen/some-model", "k").profile["json_schema_transformer"]
    assert qwen is OpenAIJsonSchemaTransformer
    assert claude("claude-haiku-5-5", "k").profile["json_schema_transformer"] is not qwen


class Reply(BaseModel):
    text: str


def without_cache_markers(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: without_cache_markers(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [without_cache_markers(v) for v in value]
    return value


@pytest.mark.parametrize("name", ["claude-haiku-5-5", "claude-sonnet-5-6"])
async def test_sending_an_answer_back_only_adds_to_the_conversation(name):
    """Claude ties its reasoning to the exact conversation, so earlier parts must never change."""
    requests: list[dict[str, Any]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(without_cache_markers(json.loads(request.content)))
        text = json.dumps({"text": "bad" if len(requests) == 1 else "good"})
        return httpx2.Response(
            200,
            json={
                "id": f"msg_{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": name,
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
    agent = Agent(claude(name, "test-key", client), output_type=Reply, instructions="Be brief.")

    @agent.output_validator
    def reject_the_first(reply: Reply) -> Reply:
        if reply.text == "bad":
            raise ModelRetry("Try again.")
        return reply

    result = await agent.run("Hello")

    assert result.output.text == "good"
    first, second = requests
    assert second["system"] == first["system"]
    assert second["messages"][: len(first["messages"])] == first["messages"]


@pytest.mark.parametrize("wait", ["120", "Wed, 30 Dec 2026 07:28:00 GMT"])
async def test_a_rate_limited_provider_hands_over_to_the_backup_at_once(wait):
    asked = []

    def rate_limited(request: httpx2.Request) -> httpx2.Response:
        asked.append(request)
        error = {"type": "rate_limit_error", "message": "Slow down."}
        return httpx2.Response(
            429, headers={"retry-after": wait}, json={"type": "error", "error": error}
        )

    def backup(request: httpx2.Request) -> httpx2.Response:
        message = {"role": "assistant", "content": "Hello from the backup."}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        body = {"id": "1", "object": "chat.completion", "created": 1, "model": "m"}
        return httpx2.Response(200, json=body | {"choices": [choice]})

    first = claude("claude-haiku-5-5", "key", http(httpx2.MockTransport(rate_limited)))
    second = nvidia("m", "key", http(httpx2.MockTransport(backup)))
    started = time.monotonic()
    result = await Agent(FallbackModel(first, second)).run("Hello")
    assert result.output == "Hello from the backup."
    assert len(asked) == 1
    assert time.monotonic() - started < 2


async def test_a_silent_provider_leaves_time_for_the_backup():
    waited = []

    def silent(request: httpx2.Request) -> httpx2.Response:
        waited.append(request.extensions["timeout"]["read"])
        raise httpx2.ReadTimeout("no answer", request=request)

    def backup(request: httpx2.Request) -> httpx2.Response:
        message = {"role": "assistant", "content": "Hello from the backup."}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        body = {"id": "1", "object": "chat.completion", "created": 1, "model": "m"}
        return httpx2.Response(200, json=body | {"choices": [choice]})

    first = claude("claude-haiku-5-5", "key", http(httpx2.MockTransport(silent)))
    second = nvidia("m", "key", http(httpx2.MockTransport(backup)))
    result = await Agent(FallbackModel(first, second)).run("Hello")
    assert result.output == "Hello from the backup."
    assert sum(waited) <= Limits().seconds / 3


async def test_a_short_hiccup_is_simply_tried_again():
    replies = [
        httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error"}}),
        httpx2.Response(
            200,
            json={
                "id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": "Hello."}], "stop_reason": "end_turn",
                "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        ),
    ]  # fmt: skip
    transport = httpx2.MockTransport(lambda _: replies.pop(0))
    result = await Agent(claude("claude-haiku-5-5", "key", http(transport))).run("Hello")
    assert result.output == "Hello."
