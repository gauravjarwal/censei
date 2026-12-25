"""run_python: calculations, charts and tables, in the sandbox."""

import csv
import io
from collections.abc import Iterable

from pydantic import BaseModel, Field

from censei.contracts import ArtifactKind
from censei.db.models import Artifact
from censei.sandbox.client import SandboxUnavailableError
from censei.sandbox.contract import TIME_LIMIT_SECONDS, RunRequest, RunResult, RunStatus
from censei.tools.context import ToolContext, ToolInput, ToolResult
from censei.tools.evidence import add_code_run, unknown_refs
from censei.workspace import WorkspaceError

OUTPUT_SHOWN = 8_000
ERROR_SHOWN = 3_000
FILE_NAMES = {ArtifactKind.CHART: "chart.json", ArtifactKind.TABLE: "table.csv"}


class RunPython(ToolInput):
    code: str = Field(
        min_length=1,
        max_length=20_000,
        description="Python. Read a dataset with data['D1'], a pandas DataFrame. pd, np, px and go "
        "are ready to use. Print results. Call save_chart(figure, title) or save_table(df, title)",
    )
    datasets: list[str] = Field(
        default_factory=list, max_length=10, description="Dataset handles the code reads"
    )
    sources: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="S references for numbers typed into the code, not read from a dataset",
    )


class SavedArtifact(BaseModel):
    id: str
    kind: ArtifactKind
    title: str


class PythonResult(ToolResult):
    status: RunStatus | None = None
    """Empty if the code never ran."""
    ref: str | None = None
    """What an answer cites for a number this code printed."""
    stdout: str = ""
    stderr: str = ""
    artifacts: list[SavedArtifact] = Field(default_factory=list)


async def run_python(ctx: ToolContext, request: RunPython) -> PythonResult:
    try:
        datasets = {handle: ctx.workspace.dataset(handle) for handle in request.datasets}
    except WorkspaceError as error:
        return PythonResult(problems=[str(error)])
    async with ctx.saving() as db:
        if unknown := await unknown_refs(ctx, db, request.sources):
            return PythonResult(problems=[f"Unknown sources: {', '.join(unknown)}."])

    try:
        run = await ctx.sandbox.run(RunRequest(code=request.code, datasets=datasets))
    except SandboxUnavailableError:
        return PythonResult(
            problems=["Code can't be run right now. This isn't a problem with your code."]
        )

    async with ctx.saving() as db:
        ctx.workspace.add_run(request.code, _log(run))
        result = PythonResult(
            status=run.status,
            stdout=_shorten(run.stdout, OUTPUT_SHOWN),
            stderr=run.stderr[-ERROR_SHOWN:],
            problems=_problems(run),
        )
        if run.status != RunStatus.OK:
            return result
        refs = list(dict.fromkeys([*request.sources, *_refs_in(datasets.values())]))
        if not refs:
            result.problems.append(
                "This code used no dataset and named no sources, so its output can't be cited and "
                "its charts and tables were not saved. If it has nothing to do with the census, "
                "answer with status no_claim."
            )
            return result
        if run.stdout.strip():
            result.ref = await add_code_run(ctx, db, result.stdout, refs)
        for made in run.artifacts:
            about = {"title": made.title, "kind": made.kind, "sources": refs}
            path = ctx.workspace.add_artifact(
                FILE_NAMES[made.kind], made.content, request.code, about
            )
            db.add(
                Artifact(
                    session_id=ctx.session_id, turn_id=ctx.turn_id, kind=made.kind,
                    title=made.title, path=path, source_refs=refs,
                )
            )  # fmt: skip
            result.artifacts.append(
                SavedArtifact(id=path.split("/")[1], kind=made.kind, title=made.title)
            )
    return result


def _refs_in(datasets: Iterable[str]) -> list[str]:
    """Every dataset row carries the reference it came from."""
    return [row["ref"] for text in datasets for row in csv.DictReader(io.StringIO(text))]


def _problems(run: RunResult) -> list[str]:
    problems = {
        RunStatus.ERROR: ["The code failed. Read stderr, fix the cause and run it again."],
        RunStatus.TIMEOUT: [f"Stopped after {TIME_LIMIT_SECONDS} seconds. Make it do less work."],
        RunStatus.KILLED: ["Stopped by the system, probably for using too much memory."],
        RunStatus.OK: [],
    }[run.status]
    if run.status == RunStatus.OK and not run.stdout.strip() and not run.artifacts:
        problems.append("The code ran but printed and saved nothing. Use print().")
    if run.output_cut or len(run.stdout) > OUTPUT_SHOWN:
        problems.append("The output was too long and lost its end. Print less.")
    return problems


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n[cut]"


def _log(run: RunResult) -> str:
    made = "".join(f"\n[{a.kind}] {a.title}" for a in run.artifacts)
    status = f"{run.status}"
    if run.status == RunStatus.TIMEOUT:
        status += f", stopped after {TIME_LIMIT_SECONDS} seconds"
    return f"status: {status}\n--- stdout\n{run.stdout}\n--- stderr\n{run.stderr}{made}\n"
