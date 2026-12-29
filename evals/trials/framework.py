"""A trial made before building: can Pydantic AI do the four things we chose it for?

    uv run python -m evals.trials.framework

Each scenario calls real models and is repeated. Results go to framework_results.json.
The tools are small stand-ins; the figures come from the Karnataka report's own summary.
"""

import asyncio
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelRetry, RunContext, UsageLimitExceeded, UsageLimits
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelResponse,
)
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.run import AgentRunResultEvent

from censei.agent.models import claude, nvidia
from censei.config import get_settings

LITERACY = {"Dakshina Kannada": 88.57, "Bangalore": 87.67, "Udupi": 86.24, "Yadgir": 51.83}
QUESTION = (
    "What is the gap in 2011 literacy rate between Dakshina Kannada and Yadgir districts? "
    "Compute it with code."
)
EXPECTED = "36.74"
NEW_RULE = "Write every citation with its page, like [S1, p. 23]"


class Answer(BaseModel):
    status: Literal["answered", "partial", "refused"]
    text: str = Field(description="The answer. Put a reference such as [S1] after each claim.")


@dataclass
class Run:
    fail_first_code_run: bool = False
    require_page_in_citation: bool = False
    code_runs: int = 0
    rejections: list[str] = field(default_factory=list)


agent = Agent(
    deps_type=Run,
    output_type=Answer,
    retries={"output": 2},
    instructions=(
        "You answer questions about census reports. Look figures up with query_facts and compute "
        "with run_python; never calculate in your head. Cite each claim with the ref a tool gave "
        "you. If the tools have no data for the question, use status 'refused' and say why."
    ),
)


@agent.tool_plain
def query_facts(measure: str, districts: list[str], year: int) -> dict[str, Any]:
    """Look up a measure for districts of Karnataka. Returns rows, each with a citation ref."""
    if year != 2011 or "litera" not in measure.lower():
        return {"rows": [], "note": f"No data for {measure} in {year}. Available: literacy, 2011."}
    names = list(LITERACY)
    return {
        "rows": [
            {"ref": f"S{names.index(d) + 1}", "district": d, "value": LITERACY[d], "page": 23}
            for d in districts
            if d in LITERACY
        ]
    }


@agent.tool
async def run_python(ctx: RunContext[Run], code: str) -> dict[str, Any]:
    """Run Python code. Print the result. Returns stdout, stderr, the exit code and a ref."""
    ctx.deps.code_runs += 1
    if ctx.deps.fail_first_code_run and ctx.deps.code_runs == 1:
        return {"exit_code": 1, "stdout": "", "stderr": "TimeoutError: worker was busy, try again"}
    process = await asyncio.create_subprocess_exec(
        *[
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--memory",
            "256m",
            "--pids-limit",
            "64",
        ],
        *["censei-api", "timeout", "10", "python", "-I", "-"],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate(code.encode())
    return {
        "exit_code": process.returncode,
        "stdout": out.decode()[-2000:],
        "stderr": err.decode()[-2000:],
        "ref": f"R{ctx.deps.code_runs}",
    }


@agent.output_validator
def check_citations(ctx: RunContext[Run], answer: Answer) -> Answer:
    problem = None
    if answer.status == "answered" and not re.search(r"\[[SR]\d+", answer.text):
        problem = "There are no citations. Add the refs the tools returned."
    elif ctx.deps.require_page_in_citation and not re.search(r"\[S\d+, p\. 23\]", answer.text):
        problem = NEW_RULE
    if problem:
        ctx.deps.rejections.append(problem)
        raise ModelRetry(problem)
    return answer


class FailsAfter(WrapperModel):
    """Works for a number of requests, then behaves like an overloaded provider."""

    def __init__(self, wrapped: Model, requests: int) -> None:
        super().__init__(wrapped)
        self.remaining = requests

    def _use_one(self) -> None:
        if self.remaining == 0:
            raise ModelHTTPError(status_code=529, model_name=self.model_name, body="overloaded")
        self.remaining -= 1

    async def request(self, *args: Any, **kwargs: Any) -> ModelResponse:
        self._use_one()
        return await super().request(*args, **kwargs)

    def request_stream(self, *args: Any, **kwargs: Any) -> Any:
        self._use_one()
        return super().request_stream(*args, **kwargs)


def models_used(messages: list[ModelMessage]) -> list[str]:
    return [m.model_name or "?" for m in messages if isinstance(m, ModelResponse)]


async def ask(model: Model, question: str, deps: Run, **options: Any) -> dict[str, Any]:
    start = time.perf_counter()
    events: list[str] = []
    first_event = None
    result = None
    async with agent.run_stream_events(question, model=model, deps=deps, **options) as stream:
        async for event in stream:
            if isinstance(event, FunctionToolCallEvent):
                events.append(f"call {event.part.tool_name}")
                first_event = first_event or time.perf_counter() - start
            elif isinstance(event, FunctionToolResultEvent):
                events.append("result")
            elif isinstance(event, AgentRunResultEvent):
                result = event.result
                events.append("answer")
    assert result is not None
    usage = result.usage
    return {
        "output": result.output,
        "messages": result.all_messages(),
        "models": models_used(result.new_messages()),
        "events": events,
        "first_event_s": round(first_event or 0, 1),
        "seconds": round(time.perf_counter() - start, 1),
        "requests": usage.requests,
        "input_tokens": usage.input_tokens,
        "cached_tokens": usage.cache_read_tokens,
        "output_tokens": usage.output_tokens,
        "cost_usd": float(usage.cost) if usage.cost is not None else None,
        "rejections": deps.rejections,
    }


async def tools_and_code_error(model: Model) -> dict[str, Any]:
    """Uses both tools and recovers when its first code run fails."""
    deps = Run(fail_first_code_run=True)
    run = await ask(model, QUESTION, deps)
    ordered = run["events"][0].startswith("call") and run["events"][-1] == "answer"
    run["passed"] = EXPECTED in run["output"].text and deps.code_runs >= 2 and ordered
    return run


async def rejected_answer(model: Model) -> dict[str, Any]:
    """Fixes its answer after the citation check rejects it."""
    run = await ask(model, QUESTION, Run(require_page_in_citation=True))
    run["passed"] = (
        EXPECTED in run["output"].text
        and "p. 23]" in run["output"].text
        and run["rejections"] == [NEW_RULE]
    )
    return run


async def refusal_and_memory(model: Model) -> dict[str, Any]:
    """Refuses what isn't in the data, then uses the earlier turn to resolve 'that district'."""
    first = await ask(model, "What was the literacy rate of Udupi in 2011?", Run())
    second = await ask(
        model, "And in 2021 for that district?", Run(), message_history=first["messages"]
    )
    second["passed"] = (
        "86.24" in first["output"].text
        and second["output"].status == "refused"
        and "Udupi" in second["output"].text
    )
    return second


async def provider_fails_midway(primary: Model, backup: Model) -> dict[str, Any]:
    """The first provider fails after one step; the backup finishes the same conversation."""
    run = await ask(FallbackModel(FailsAfter(primary, 1), backup), QUESTION, Run())
    run["passed"] = EXPECTED in run["output"].text and len(set(run["models"])) == 2
    return run


async def call_limit(model: Model) -> dict[str, Any]:
    """Stops at the call limit instead of running on."""
    try:
        run = await ask(model, QUESTION, Run(), usage_limits=UsageLimits(request_limit=1))
    except UsageLimitExceeded as error:
        return {"passed": True, "stopped": str(error)[:80]}
    return run | {"passed": False}


async def main() -> None:
    settings = get_settings()
    assert settings.anthropic_api_key
    assert settings.nvidia_api_key
    claude_key = settings.anthropic_api_key.get_secret_value()
    haiku = claude("claude-haiku-5-5", claude_key)
    sonnet = claude("claude-sonnet-5-6", claude_key)
    nemotron = nvidia(settings.nvidia_model, settings.nvidia_api_key.get_secret_value())

    jobs = {
        ("tools + code error", "haiku"): (lambda: tools_and_code_error(haiku), 3),
        ("tools + code error", "sonnet"): (lambda: tools_and_code_error(sonnet), 2),
        ("tools + code error", "nvidia"): (lambda: tools_and_code_error(nemotron), 2),
        ("rejected answer", "haiku"): (lambda: rejected_answer(haiku), 3),
        ("rejected answer", "sonnet"): (lambda: rejected_answer(sonnet), 2),
        ("refusal + memory", "haiku"): (lambda: refusal_and_memory(haiku), 3),
        ("fallback midway", "haiku>nvidia"): (lambda: provider_fails_midway(haiku, nemotron), 3),
        ("fallback midway", "nvidia>haiku"): (lambda: provider_fails_midway(nemotron, haiku), 2),
        ("call limit", "haiku"): (lambda: call_limit(haiku), 1),
    }
    claude_slots, nvidia_slots = asyncio.Semaphore(6), asyncio.Semaphore(3)

    async def attempt(key: tuple[str, str], job: Any) -> tuple[tuple[str, str], dict[str, Any]]:
        async with nvidia_slots if "nvidia" in key[1] else claude_slots:
            try:
                return key, await asyncio.wait_for(job(), 80)
            except Exception as error:  # the trial records every kind of failure
                return key, {"passed": False, "error": f"{type(error).__name__}: {error}"[:400]}

    results: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pending = [attempt(key, job) for key, (job, repeats) in jobs.items() for _ in range(repeats)]
    for (scenario, model), run in await asyncio.gather(*pending):
        run.pop("messages", None)
        if "output" in run:
            run["output"] = run["output"].model_dump()
        results[f"{scenario} / {model}"].append(run)

    for name, runs in results.items():
        passed = sum(r["passed"] for r in runs)
        cost = sum(r.get("cost_usd") or 0 for r in runs)
        print(f"{name:36} {passed}/{len(runs)}  {[r.get('seconds') for r in runs]}  ${cost:.4f}")
        for run in runs:
            if not run["passed"]:
                print("    FAILED", json.dumps(run)[:700])
    Path(__file__).with_name("framework_results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
