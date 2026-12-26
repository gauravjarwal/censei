"""What the model is told about the conversation so far."""

import uuid

from censei.chat import NOTES_SHOWN, REFS_SHOWN, prompt_for
from censei.contracts import Answer, AnswerStatus, Citation, EvidenceKind
from censei.workspace import Workspace


def source(number: int) -> Citation:
    return Citation(
        ref=f"S{number}", kind=EvidenceKind.SOURCE, document="odisha", page=13, snippet="x" * 500
    )


def test_a_chart_with_hundreds_of_sources_does_not_fill_every_later_prompt(tmp_path):
    chart = [source(n) for n in range(1, 246)]
    answer = Answer(status=AnswerStatus.ANSWERED, text="Highest is Ganjam [S240].", citations=chart)
    workspace = Workspace(tmp_path, uuid.uuid4())
    workspace.write("notes.md", "old\n" * 5_000 + "the newest note")
    prompt = prompt_for("And Udupi?", None, workspace, [answer])
    assert prompt.count("- S") == REFS_SHOWN
    assert "- S240 (odisha, PDF page 13)" in prompt  # named in the answer, so always there
    assert "the newest note" in prompt
    assert len(prompt) < NOTES_SHOWN + REFS_SHOWN * 220
