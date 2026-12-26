"""Citations: short labels in the text, and the printed page behind each one."""

import base64
import io
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

import streamlit as st
from PIL import Image

from censei.contracts import Answer, Citation, EvidenceKind, StepKind
from ui.client import Api

REFS = re.compile(r"(?:\s*\[[SR]\d+(?:\s*[,;]\s*[SR]\d+)*\])+")
CALCULATED = "calculated"
SHOWN_AT_ONCE = 5

type Pages = dict[tuple[str, int], list[Citation]]


def readable(answer: Answer, states: Mapping[str, str]) -> str:
    """The answer with `[S1]` shown as the page it stands for."""
    labels = {c.ref: _label(c, states) for c in answer.citations}

    def badge(match: re.Match[str]) -> str:
        found = dict.fromkeys(labels.get(ref, ref) for ref in re.findall(r"[SR]\d+", match[0]))
        return " " + " ".join(f":small[:orange-badge[{label}]]" for label in found)

    return REFS.sub(badge, harmless(answer.text))


def harmless(text: str) -> str:
    """Keeps tables, lists and bold text. Images and links could send data to another site."""
    text = text.replace("](", "]\\(").replace("]:", "]\\:").replace("$", "\\$").replace("~", "\\~")
    return re.sub(r"(https?):", r"\1\\:", text)


def _label(citation: Citation, states: Mapping[str, str]) -> str:
    if citation.kind == EvidenceKind.CODE_RUN:
        return CALCULATED
    return f"{states.get(citation.document or '', citation.document)} p. {citation.page}"


def show_buttons(
    api: Api, session_id: str, turn: int, answer: Answer, states: Mapping[str, str]
) -> None:
    """One button for each cited page, however many sources are on it."""
    pages: Pages = defaultdict(list)
    runs = []
    for citation in answer.citations:
        if citation.document and citation.page:
            pages[citation.document, citation.page].append(citation)
        else:
            runs.append(citation)

    def page_buttons(chosen: list[tuple[str, int]]) -> None:
        for report, page in chosen:
            cited = pages[report, page]
            if st.button(
                _label(cited[0], states),
                key=f"page-{turn}-{report}-{page}",
                icon=":material/description:",
                help="See it on the page",
            ):
                title = f"{states.get(report, report)}, page {page} of the PDF"
                drawer = st.dialog(title, width="large", position="right")
                drawer(show_page)(api, session_id, turn, cited)

    first, rest = list(pages)[:SHOWN_AT_ONCE], list(pages)[SHOWN_AT_ONCE:]
    page_buttons(first)
    if rest:
        with st.popover(f"{len(rest)} more"):
            page_buttons(rest)
    if runs and st.button(
        "Calculation", key=f"runs-{turn}", icon=":material/function:", help="See the code"
    ):
        drawer = st.dialog("How it was calculated", width="large", position="right")
        drawer(show_calculation)(api, session_id, turn, runs, states)


def show_page(api: Api, session_id: str, turn: int, cited: list[Citation]) -> None:
    report, page = cited[0].document or "", cited[0].page or 0
    boxes = [box for c in cited for box in api.highlight(session_id, turn, c.ref)]
    with st.container(border=True, height=180 if _length(cited) > 500 else "content"):
        for citation in cited:
            st.text(citation.snippet)
    if not boxes:
        st.caption("The line can't be marked on this page, because the report is a scanned image.")
    picture = page_with_marks(_page(api, report, page), boxes)
    # Nothing from a report or a model is in this HTML, only the picture and numbers.
    st.html(picture + (SCROLL if boxes else ""), unsafe_allow_javascript=True)


def _length(cited: list[Citation]) -> int:
    return sum(len(c.snippet) for c in cited)


@st.cache_data(show_spinner=False, max_entries=100)
def _page(_api: Api, report: str, number: int) -> bytes:
    return _api.page(report, number)


def page_with_marks(image: bytes, boxes: list[dict[str, Any]]) -> str:
    """The page with everything but the source gently dimmed, and the exact figures marked."""
    width, height = Image.open(io.BytesIO(image)).size

    def rect(box: dict[str, Any], look: str, pad: int) -> str:
        x, y = box["left"] * width - pad, box["top"] * height - pad
        right, bottom = box["right"] * width + pad, box["bottom"] * height + pad
        size = f'width="{right - x:.1f}" height="{bottom - y:.1f}"'
        return f'<rect x="{x:.1f}" y="{y:.1f}" {size} rx="4" {look}/>'

    bands = [b for b in boxes if not b["exact"]]
    exact = [b for b in boxes if b["exact"]]
    marks = ""
    if bands:
        holes = "".join(rect(b, 'fill="black"', 6) for b in bands)
        marks = (
            f'<mask id="rest"><rect width="100%" height="100%" fill="white"/>{holes}</mask>'
            '<rect width="100%" height="100%" fill="#1F2328" fill-opacity="0.2" mask="url(#rest)"/>'
            + "".join(rect(b, 'fill="#FFE2A0" style="mix-blend-mode:multiply"', 6) for b in bands)
            + "".join(rect(b, 'fill="#F9B73E" style="mix-blend-mode:multiply"', 3) for b in exact)
        )
    # The marks are part of the picture, because Streamlit removes SVG from HTML.
    picture = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">'
        f'<image width="{width}" height="{height}" href="{_data_url(image, "webp")}"/>{marks}</svg>'
    )
    top = 100 * min((b["top"] for b in bands), default=0)
    return (
        '<div style="position:relative">'
        f'<img alt="The cited page" src="{_data_url(picture.encode(), "svg+xml")}" '
        'style="width:100%;display:block;border-radius:8px"/>'
        f'<div id="cited" style="position:absolute;top:{top:.1f}%"></div></div>'
    )


SCROLL = """<script>
setTimeout(() => document.getElementById("cited")
  ?.scrollIntoView({behavior: "smooth", block: "center"}), 400);
</script>"""


def _data_url(content: bytes, kind: str) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(content).decode()}"


def show_calculation(
    api: Api, session_id: str, turn: int, runs: list[Citation], states: Mapping[str, str]
) -> None:
    code = {}
    asked: dict[str, str] = {}
    for step in api.trace(session_id, turn):
        if step.name == "run_python" and step.kind == StepKind.TOOL_CALL:
            asked[step.detail["id"]] = step.detail["input"].get("code", "")
        elif step.name == "run_python" and step.kind == StepKind.TOOL_RESULT:
            ref = step.detail["output"].get("ref")
            code[ref] = asked.get(step.detail["id"], "")
    for run in runs:
        if source := code.get(run.ref):
            st.code(source, language="python")
        else:
            st.caption("This was calculated for an earlier answer in this chat.")
        st.markdown("**It printed**")
        st.code(run.snippet, language=None)
        if run.source_refs:
            st.caption("The data came from the pages listed under the answer.")
