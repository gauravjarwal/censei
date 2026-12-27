"""Runs the agent on one question and reports each step in our own terms."""

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic_ai import Agent, UsageLimitExceeded, UsageLimits
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.exceptions import AgentRunError, FallbackExceptionGroup, ModelHTTPError
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.instrumented import InstrumentationSettings
from pydantic_ai.usage import RunUsage

from censei.agent.agent import Deps, Draft, build_agent
from censei.config import Settings
from censei.contracts import Step, StepKind, Usage
from censei.tools.python import PythonResult

# Which model and tool ran, how long and how many tokens. Not what anyone said: traces may go to
# another company, and the full steps are in our own database.
TRACED = InstrumentationSettings(include_content=False)


@dataclass(frozen=True)
class Limits:
    model_calls: int = 12
    cost_usd: Decimal = Decimal("0.50")
    seconds: float = 180


FREE_MODEL = Limits(seconds=360)
"""Free models are several times slower. In the evals, their long questions ran out of time."""


def limits_for(settings: Settings) -> Limits:
    """More time if a free model answers everything. Nothing changes when Claude does."""
    return Limits() if settings.anthropic_api_key else FREE_MODEL


class AgentFailedError(Exception):
    """No answer. The message is safe to show to the user."""


@dataclass
class Outcome:
    draft: Draft
    usage: Usage


@dataclass(frozen=True)
class PastTurn:
    question: str
    answer: Draft


class CensusAgent:
    """The one door to the agent. Nothing outside this package sees the framework."""

    def __init__(self, model: Model, skills: Path, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self._model = model
        self._agent = build_agent(skills)

    async def run(
        self, deps: Deps, prompt: str, history: list[PastTurn]
    ) -> AsyncIterator[Step | Outcome]:
        """Yields each step, then the outcome. Raises AgentFailedError if there is none."""
        usage = RunUsage()
        reported = 0
        models: list[str] = []
        try:
            async with self._agent.iter(
                prompt,
                model=self._model,
                deps=deps,
                message_history=_messages(history),
                usage=usage,
                capabilities=[Instrumentation(settings=TRACED)],
                usage_limits=UsageLimits(
                    request_limit=self.limits.model_calls, cost_limit=self.limits.cost_usd
                ),
            ) as run:
                asked = time.monotonic()
                async for node in run:
                    for message in deps.rejections[reported:]:
                        yield Step(kind=StepKind.REJECTED, detail={"message": message})
                    reported = len(deps.rejections)
                    if Agent.is_call_tools_node(node):
                        response = node.model_response
                        models.append(response.model_name or "unknown")
                        deps.spent = usage_of(usage, models)
                        yield _model_step(response, round((time.monotonic() - asked) * 1000))
                        async with node.stream(run.ctx) as events:
                            async for event in events:
                                for step in _tool_steps(event):
                                    yield step
                        asked = time.monotonic()
                result = run.result
        except UsageLimitExceeded as error:
            raise AgentFailedError(
                "This question took too many steps, so I stopped. Try a narrower question."
            ) from error
        except (AgentRunError, FallbackExceptionGroup) as error:
            raise AgentFailedError(what_went_wrong(error)) from error
        finally:
            deps.spent = usage_of(usage, models)
        if result is None:
            raise AgentFailedError(
                "The language model stopped without an answer. Please try again."
            )
        yield Outcome(result.output, usage_of(usage, models))


def what_went_wrong(error: Exception) -> str:
    """Says what the user can do about it. With a backup, the first provider's problem counts."""
    first = error.exceptions[0] if isinstance(error, FallbackExceptionGroup) else error
    if isinstance(first, ModelHTTPError):
        if first.status_code in {401, 403}:
            return (
                "The model provider rejected the key. Check ANTHROPIC_API_KEY or NVIDIA_API_KEY, "
                "then run: docker compose up -d api"
            )
        if first.status_code == 402 or "credit balance" in str(first.body).lower():
            return "The model provider says this account has no credit left."
        if first.status_code in {429, 529}:
            return "The model provider is busy. Please try again in a minute."
    return "The language model didn't return a usable answer. Please try again."


def usage_of(usage: RunUsage, models: list[str]) -> Usage:
    return Usage(
        model=" + ".join(dict.fromkeys(models)) or None,
        model_calls=usage.requests,
        tool_calls=usage.tool_calls,
        input_tokens=usage.input_tokens,
        cached_tokens=usage.cache_read_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=float(usage.cost) if usage.cost is not None else None,
    )


def _messages(history: list[PastTurn]) -> list[ModelMessage]:
    """Earlier questions and answers. Answers keep the shape the model writes them in."""
    messages: list[ModelMessage] = []
    for turn in history:
        messages.append(ModelRequest(parts=[UserPromptPart(turn.question)]))
        messages.append(ModelResponse(parts=[TextPart(turn.answer.model_dump_json())]))
    return messages


def _model_step(response: ModelResponse, took_ms: int) -> Step:
    thinking = "\n".join(p.content for p in response.parts if isinstance(p, ThinkingPart))
    text = "\n".join(p.content for p in response.parts if isinstance(p, TextPart))
    return Step(
        kind=StepKind.MODEL_CALL,
        name=response.model_name or "unknown",
        detail={
            "thinking": thinking,
            "text": text,
            "tools": [p.tool_name for p in response.tool_calls],
            "input_tokens": response.usage.input_tokens,
            "cached_tokens": response.usage.cache_read_tokens,
            "output_tokens": response.usage.output_tokens,
            "took_ms": took_ms,
        },
    )


def _tool_steps(event: Any) -> list[Step]:
    if isinstance(event, FunctionToolCallEvent):
        call = event.part
        detail = {"id": call.tool_call_id, "input": call.args_as_dict()}
        return [Step(kind=StepKind.TOOL_CALL, name=call.tool_name, detail=detail)]
    if not isinstance(event, FunctionToolResultEvent):
        return []
    part = event.part
    if isinstance(part.content, BaseModel):
        output = part.content.model_dump(mode="json")
    else:  # such as "retried", when the model's input didn't fit the tool
        output = {part.outcome: str(part.content)}
    detail = {"id": part.tool_call_id, "output": output}
    steps = [Step(kind=StepKind.TOOL_RESULT, name=part.tool_name, detail=detail)]
    if isinstance(part.content, PythonResult):
        steps += [
            Step(kind=StepKind.ARTIFACT, name=made.title, detail=made.model_dump(mode="json"))
            for made in part.content.artifacts
        ]
    return steps
