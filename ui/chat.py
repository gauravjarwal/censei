"""The conversation: asking, watching the answer being worked out, and reading it."""

import csv
import io
import json
import re
from collections.abc import Iterator, Mapping
from typing import Any

import plotly.graph_objects as go
import streamlit as st

from censei.api.schemas import ArtifactOut, DocumentOut, SessionDetail, TurnOut
from censei.contracts import Answer, AnswerStatus, ArtifactKind, Step, TurnStatus
from ui import sources, steps
from ui.client import Api, ApiError

ALL = "All reports"
EXAMPLES = {
    ALL: [
        "What was the literacy rate in Yadgir in 2011?",
        "Which of the three states has the highest gender ratio?",
        "Compare female literacy in the three states in a chart",
        "How is a cultivator different from an agricultural labourer?",
    ],
    "": [
        "Summarize the key findings in this report",
        "Which district had the highest gender ratio?",
        "Show me a chart comparing population growth across the districts",
        "Build a table of the urban vs rural breakdown from this report",
        "Does anything look inconsistent in the population numbers across these tables?",
    ],
}
"""Under "" are the ones for a single report."""
COLORS = {
    "#636efa": "#D97706",
    "#ef553b": "#0D9488",
    "#00cc96": "#6366F1",
    "#ab63fa": "#DB2777",
    "#ffa15a": "#65A30D",
    "#19d3f3": "#64748B",
}
BADGES = {
    AnswerStatus.REFUSED: ":gray-badge[:material/search_off: Not found in the reports]",
    AnswerStatus.PARTIAL: ":orange-badge[:material/contrast: Partly answered]",
}


def show(api: Api, session: SessionDetail | None, reports: list[DocumentOut]) -> None:
    states = {r.slug: r.state for r in reports}
    turns = session.turns if session else []
    running = bool(turns) and turns[-1].status == TurnStatus.RUNNING
    typed = st.chat_input(
        "Ask about the census reports", max_chars=2000, disabled=running, submit_mode="disable"
    )
    question = typed or st.session_state.pop("ask", None)

    # A slot of its own, so that the examples vanish as soon as one is clicked.
    start = st.empty()
    if session is None and not question:
        with start.container():
            _start(reports)
        return
    if session:
        about = states.get(session.document or "", ALL)
        st.caption(f":material/description: {about}")
        for turn in turns:
            _show_turn(api, session.id.hex, turn, states)
    if question:
        report = st.session_state.get("report")
        chat_id = session.id.hex if session else api.new_session(report).id.hex
        st.query_params["chat"] = chat_id
        st.chat_message("user").text(question)
        _watch(api, chat_id, len(turns) + 1, api.ask(chat_id, question))


def _ask(question: str) -> None:
    st.session_state.ask = question


def _start(reports: list[DocumentOut]) -> None:
    """A new chat: which report it is about, and something to click."""
    st.title("What would you like to know?", anchor=False)
    choice = st.segmented_control(
        "Report",
        [ALL, *(r.state for r in reports)],
        default=ALL,
        required=True,
        label_visibility="collapsed",
    )
    st.session_state.report = next((r.slug for r in reports if r.state == choice), None)
    st.caption("Try one of these, or type your own question.")
    for example in EXAMPLES[ALL if choice == ALL else ""]:
        st.button(example, on_click=_ask, args=(example,), icon=":material/chat_bubble:")


def _watch(api: Api, chat_id: str, number: int, happening: Iterator[Step]) -> None:
    """Shows each step live. Leaving the page is fine: the answer is finished and saved anyway."""
    with st.chat_message("assistant"), st.status(":shimmer[Working on it]", expanded=True):
        st.button(
            "Stop",
            key=f"stop-{number}",
            icon=":material/stop_circle:",
            on_click=_stop,
            args=(api, chat_id, number),
        )
        for step in happening:
            if line := steps.line_for(step):
                st.markdown(line)
    st.rerun()  # shows the saved answer, the same way as it will look tomorrow


def _stop(api: Api, chat_id: str, number: int) -> None:
    try:
        api.stop(chat_id, number)
    except ApiError as error:
        if error.status != 404:  # pressed before the question had even arrived
            raise


def _show_turn(api: Api, chat_id: str, turn: TurnOut, states: Mapping[str, str]) -> None:
    st.chat_message("user").text(turn.question)
    if turn.status == TurnStatus.RUNNING:
        _watch(api, chat_id, turn.number, api.rejoin(chat_id, turn.number))
        return
    with st.chat_message("assistant"):
        if turn.answer:
            _show_answer(api, chat_id, turn.number, turn.answer, states)
        elif turn.status == TurnStatus.CANCELLED:
            st.markdown(":gray[You stopped this one.]")
        else:
            st.error(turn.error or "This one failed.", icon=":material/error:")
        with st.container(horizontal=True, vertical_alignment="center"):
            if not turn.answer:
                st.button(
                    "Ask again", key=f"again-{turn.number}", on_click=_ask, args=(turn.question,),
                    icon=":material/refresh:",
                )  # fmt: skip
            if turn.answer and turn.answer.citations:
                sources.show_buttons(api, chat_id, turn.number, turn.answer, states)
            took = f"{(turn.latency_ms or 0) / 1000:.1f} s"
            if st.button(
                f"{took} · {steps.cost(turn.cost_usd)}",
                key=f"trace-{turn.number}",
                type="tertiary",
                icon=":material/account_tree:",
                help="See every step: model calls, tools, code and results",
            ):
                drawer = st.dialog("How this was answered", width="large", position="right")
                drawer(steps.show_trace)(api, chat_id, turn)


def _show_answer(
    api: Api, chat_id: str, number: int, answer: Answer, states: Mapping[str, str]
) -> None:
    if badge := BADGES.get(answer.status):
        st.markdown(badge)
    st.markdown(sources.readable(answer, states))
    for link in answer.artifacts:
        _show_artifact(_artifact(api, api.token or "", chat_id, link.id), f"{number}-{link.id}")
    for warning in answer.warnings:
        st.caption(f":material/info: {warning}")


@st.cache_data(show_spinner=False, max_entries=200)
def _artifact(_api: Api, token: str, chat_id: str, artifact_id: str) -> ArtifactOut:
    """`token` is part of the key, so that nobody is served what was fetched for someone else."""
    return _api.artifact(chat_id, artifact_id)


def _show_artifact(artifact: ArtifactOut, key: str) -> None:
    if artifact.kind == ArtifactKind.CHART:
        figure = go.Figure(json.loads(_recolored(artifact.content)))
        figure.update_traces(cliponaxis=False, selector={"type": "bar"})  # labels past the end
        st.plotly_chart(figure, key=f"chart-{key}")
        return
    header, *rows = csv.reader(io.StringIO(artifact.content))
    columns = {name: _column([row[i] for row in rows]) for i, name in enumerate(header)}
    big = [
        name
        for name, cells in columns.items()
        if any(isinstance(cell, int | float) and abs(cell) >= 10_000 for cell in cells)
    ]
    st.markdown(f"**{sources.harmless(artifact.title)}**")
    st.dataframe(
        columns,
        key=f"table-{key}",
        hide_index=True,
        column_config={name: st.column_config.NumberColumn(format="localized") for name in big},
    )
    st.download_button(
        "Download CSV",
        artifact.content,
        file_name=f"{artifact.title}.csv",
        key=f"csv-{key}",
        icon=":material/download:",
        on_click="ignore",
    )


def _recolored(chart: str) -> str:
    """Plotly writes its own default colours into every chart. These fit the app, light or dark."""
    for theirs, ours in COLORS.items():
        chart = re.sub(theirs, ours, chart, flags=re.I)
    return chart


def _column(cells: list[str]) -> list[Any]:
    """As numbers if they all are, `9,621,551` included, so that sorting works."""
    try:
        numbers = [float(cell.replace(",", "")) if cell else None for cell in cells]
    except ValueError:
        return list(cells)
    if all(n is None or n.is_integer() for n in numbers) and not any("." in c for c in cells):
        return [None if n is None else int(n) for n in numbers]
    return list(numbers)
