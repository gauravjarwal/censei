"""What the agent did: one line for each step while it works, and all of it afterwards."""

import json
from typing import Any

import streamlit as st

from censei.api.schemas import TurnOut
from censei.contracts import Step, StepKind
from ui.client import Api

SKILLS = {
    "lookup": "how to look things up",
    "compute": "how to calculate",
    "chart": "how to draw a chart",
    "table": "how to build a table",
    "summarize": "how to summarize",
    "check-consistency": "how to check for contradictions",
}


def line_for(step: Step) -> str | None:  # noqa: PLR0911
    """What to tell the user while they wait. None for steps that would only be noise."""
    if step.kind == StepKind.REJECTED:
        return ":material/rule: Citation check: something wasn't backed by a source. Fixing it"
    if step.kind == StepKind.ARTIFACT:
        return f":material/check: Made: {step.name}"
    if step.kind != StepKind.TOOL_CALL:
        return None
    asked = step.detail.get("input", {})
    match step.name:
        case "query_facts":
            places = [*asked.get("places", []), *asked.get("districts_of", [])]
            what = _listed(asked.get("measures", []))
            return f":material/table_rows: Looking up {what} for {_listed(places)}"
        case "search_docs":
            return f":material/search: Searching the reports for “{asked.get('query', '')}”"
        case "run_python":
            return ":material/terminal: Running code"
        case "read_skill":
            name = asked.get("name", "")
            return f":material/menu_book: Reading {SKILLS.get(name, name)}"
        case "explore_ontology":
            return ":material/hub: Checking how places and measures are related"
        case "read_workspace":
            return ":material/history: Looking at earlier work in this chat"
        case "save_note":
            return ":material/edit_note: Saving a note"
    return f":material/build: {step.name}"


def _listed(names: list[Any]) -> str:
    shown = ", ".join(str(n).replace("_", " ") for n in names[:3])
    return f"{shown} and {len(names) - 3} more" if len(names) > 3 else shown


def cost(usd: float | None) -> str:
    return "unknown" if usd is None else f"${usd:.4f}"


def show_trace(api: Api, session_id: str, turn: TurnOut) -> None:
    steps = api.trace(session_id, turn.number)
    with st.container(horizontal=True):
        st.metric("Time", f"{(turn.latency_ms or 0) / 1000:.1f} s")
        st.metric("Model calls", turn.model_calls)
        st.metric("Tool calls", turn.tool_calls)
        st.metric("Tokens in / out", f"{turn.input_tokens:,} / {turn.output_tokens:,}")
        st.metric("Cost", cost(turn.cost_usd))
    results = {s.detail["id"]: s for s in steps if s.kind == StepKind.TOOL_RESULT}
    for step in steps:
        if step.kind != StepKind.TOOL_RESULT:  # shown together with its call
            _show_step(step, results)
    st.download_button(
        "Download as JSON",
        json.dumps([s.model_dump(mode="json") for s in steps], indent=2, ensure_ascii=False),
        file_name=f"trace-{turn.number}.json",
        icon=":material/download:",
        on_click="ignore",
    )


def _show_step(step: Step, results: dict[str, Step]) -> None:
    at = f"{step.at_ms / 1000:.1f} s"
    match step.kind:
        case StepKind.MODEL_CALL:
            tools = ", ".join(step.detail.get("tools", []))
            then = f"asked for {tools}" if tools else "wrote an answer"
            with st.expander(f"{at} · **Model** {then}", icon=":material/neurology:"):
                _show_model_call(step)
        case StepKind.TOOL_CALL:
            result = results.get(step.detail.get("id", ""))
            took = f" · {(result.at_ms - step.at_ms) / 1000:.1f} s" if result else ""
            with st.expander(f"{at} · **{step.name}**{took}", icon=":material/build:"):
                _show_tool(step, result)
        case StepKind.REJECTED:
            with st.expander(f"{at} · **Citation check** sent it back", icon=":material/rule:"):
                st.text(step.detail.get("message", ""))
        case StepKind.ERROR:
            st.error(f"{at} · {step.detail.get('message', 'It failed.')}")
        case StepKind.ANSWER:
            if warnings := step.detail.get("answer", {}).get("warnings"):
                st.warning(f"{at} · {' '.join(warnings)}", icon=":material/rule:")
            else:
                st.success(f"{at} · The citation check passed", icon=":material/verified:")


def _show_model_call(step: Step) -> None:
    detail = step.detail
    st.caption(
        f"{step.name} · {detail.get('input_tokens', 0):,} tokens in "
        f"({detail.get('cached_tokens', 0):,} cached) · {detail.get('output_tokens', 0):,} out"
    )
    if thinking := detail.get("thinking"):
        st.markdown("**Thinking**")
        st.text(thinking)
    if text := detail.get("text"):
        st.markdown("**Wrote**")
        st.text(text)


def _show_tool(call: Step, result: Step | None) -> None:
    given = dict(call.detail.get("input", {}))
    code = given.pop("code", None)
    st.markdown("**Input**")
    if code:
        st.code(code, language="python")
    if given:
        st.json(given)
    if result is None:
        st.caption("It didn't finish.")
        return
    output = dict(result.detail.get("output", {}))
    # These are text with line breaks, which JSON would squash into one line.
    texts = {k: output.pop(k) for k in ("rows", "stdout", "stderr", "text") if output.get(k)}
    st.markdown("**Output**")
    st.json({k: v for k, v in output.items() if v not in (None, [], "", {})})
    for name, text in texts.items():
        st.caption(name)
        st.code(str(text), language=None)
