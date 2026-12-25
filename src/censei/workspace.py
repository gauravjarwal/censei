"""The agent's working memory for one conversation: a folder it can list, read and add to.

    notes.md             what the agent chose to remember
    data/D1.csv          results of lookups
    runs/01.py, 01.out   code it ran, and what came out
    artifacts/A1/        a chart or table, the code behind it, and where its numbers came from
    history.md           the conversation so far, rewritten after each turn
    traces/turn_01.jsonl every step taken to answer a question

Postgres stays the permanent record of messages, evidence and ownership.
"""

import csv
import io
import json
import uuid
from pathlib import Path
from typing import Any

NOTES_LIMIT = 40_000


class WorkspaceError(Exception):
    """Something the agent asked for isn't possible. The message is written for the agent."""


class Workspace:
    def __init__(self, root: Path, session_id: uuid.UUID) -> None:
        self.folder = (root / str(session_id)).resolve()
        for name in ("data", "runs", "artifacts"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)

    # --- Reading

    def path(self, name: str) -> Path:
        """A path inside this workspace. Follows links before checking, so none can lead out."""
        path = (self.folder / name).resolve()
        if not path.is_relative_to(self.folder):
            raise WorkspaceError("That path is outside this conversation's workspace.")
        return path

    def files(self) -> list[str]:
        found = (p for p in self.folder.rglob("*") if p.is_file() and not p.is_symlink())
        return sorted(str(p.relative_to(self.folder)) for p in found)

    def read(self, name: str) -> str:
        path = self.path(name)
        if not path.is_file():
            raise WorkspaceError(f"There is no file '{name}'. Files: {', '.join(self.files())}")
        return path.read_text(errors="replace")

    def datasets(self) -> list[str]:
        return sorted((p.stem for p in (self.folder / "data").glob("D*.csv")), key=_number)

    def dataset(self, handle: str) -> str:
        if handle not in self.datasets():
            known = ", ".join(self.datasets()) or "none yet"
            raise WorkspaceError(f"There is no dataset '{handle}'. Datasets: {known}.")
        return (self.folder / "data" / f"{handle}.csv").read_text()

    def code_runs(self) -> str:
        """All code that was run in this conversation, and what it printed."""
        return "\n".join(self.read(name) for name in self.files() if name.startswith("runs/"))

    # --- Writing

    def add_dataset(self, rows: list[dict[str, Any]]) -> str:
        handle = f"D{_next(self.datasets())}"
        (self.folder / "data" / f"{handle}.csv").write_text(to_csv(rows))
        return handle

    def add_run(self, code: str, output: str) -> str:
        number = _next([p.stem for p in (self.folder / "runs").glob("*.py")])
        name = f"{number:02d}"
        (self.folder / "runs" / f"{name}.py").write_text(code)
        (self.folder / "runs" / f"{name}.out").write_text(output)
        return name

    def add_artifact(self, file_name: str, content: str, code: str, about: dict[str, Any]) -> str:
        """Returns the path of the chart or table inside the workspace, such as `artifacts/A1/…`."""
        parent = self.folder / "artifacts"
        folder = parent / f"A{_next([p.name for p in parent.iterdir()])}"
        folder.mkdir()
        (folder / file_name).write_text(content)
        (folder / "code.py").write_text(code)
        (folder / "meta.json").write_text(json.dumps(about, indent=2))
        return str((folder / file_name).relative_to(self.folder))

    def write(self, name: str, text: str) -> None:
        """For files the system keeps for the agent: the history and the traces."""
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def add_note(self, text: str) -> None:
        notes = self.folder / "notes.md"
        existing = notes.read_text() if notes.exists() else ""
        if len(existing) + len(text) > NOTES_LIMIT:
            raise WorkspaceError("The notes are full. Work with what is already there.")
        notes.write_text(f"{existing}- {text.strip()}\n")


def to_csv(rows: list[dict[str, Any]]) -> str:
    text = io.StringIO()
    columns = list(dict.fromkeys(key for row in rows for key in row))  # some rows have extra ones
    writer = csv.DictWriter(text, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue()


def _number(name: str) -> int:
    return int(name.lstrip("AD"))


def _next(names: list[str]) -> int:
    return max((_number(n) for n in names), default=0) + 1
