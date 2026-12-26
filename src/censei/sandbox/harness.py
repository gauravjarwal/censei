"""Runs one piece of generated code. Started by the supervisor as a throwaway user.

It limits itself before touching the code, and an unprivileged process can't raise its limits again.
Nothing here is trusted by the supervisor: the code can change anything in this process.
"""

import base64
import json
import os
import resource
import sys
import tempfile
import traceback
from io import StringIO
from pathlib import Path
from typing import Any

MEMORY = 1024 * 1024 * 1024
LIMITS = {
    resource.RLIMIT_AS: MEMORY,
    resource.RLIMIT_CPU: 20,
    resource.RLIMIT_FSIZE: 16 * 1024 * 1024,
    resource.RLIMIT_NOFILE: 64,
    resource.RLIMIT_NPROC: 16,
    resource.RLIMIT_CORE: 0,
}


def limit_myself() -> None:
    for kind, value in LIMITS.items():
        resource.setrlimit(kind, (value, value))
    # If the container runs out of memory, the kernel should stop this process, not the supervisor.
    Path("/proc/self/oom_score_adj").write_text("1000")


def plain_numbers(node: Any) -> Any:
    """Plotly packs arrays as base64. Unpack them, so plotted values can be read and checked."""
    import numpy as np  # noqa: PLC0415

    if isinstance(node, dict):
        if set(node) >= {"dtype", "bdata"}:
            array = np.frombuffer(base64.b64decode(node["bdata"]), dtype=node["dtype"])
            shape = [int(n) for n in str(node.get("shape", array.size)).split(",")]
            return array.reshape(shape).tolist()
        return {key: plain_numbers(value) for key, value in node.items()}
    return [plain_numbers(value) for value in node] if isinstance(node, list) else node


def plain_table(table: Any) -> Any:
    """One header row with a different name for each column, and row labels as columns.

    A pivot has several header rows, and its labels aren't in any column. Without this, the app
    would show fewer columns than were saved, or figures with nothing to say what they are.
    """
    import pandas as pd  # noqa: PLC0415

    table = table.copy()
    table.columns = [
        " ".join(str(part) for part in name if str(part)) if isinstance(name, tuple) else str(name)
        for name in table.columns
    ]
    # Whole numbers without a name are only the row numbers left over from sorting or filtering.
    is_row_number = table.index.names == [None] and pd.api.types.is_integer_dtype(table.index)
    if not is_row_number:
        labels = table.index.to_frame(index=False)
        labels.columns = [str(name) if name is not None else "" for name in table.index.names]
        table = pd.concat([labels, table.reset_index(drop=True)], axis=1)
    if repeated := sorted({name for name in table.columns if list(table.columns).count(name) > 1}):
        raise ValueError(f"save_table needs a different name for each column: {repeated}")
    return table


def run(code: str, datasets: dict[str, str], artifacts: list[dict[str, str]]) -> None:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415
    import plotly.express as px  # noqa: PLC0415
    import plotly.graph_objects as go  # noqa: PLC0415

    def save_chart(figure: Any, title: str) -> None:
        if not isinstance(figure, go.Figure):
            raise TypeError("save_chart needs a Plotly figure")
        content = json.dumps(plain_numbers(json.loads(figure.to_json())))
        artifacts.append({"kind": "chart", "title": str(title), "content": content})

    def save_table(table: Any, title: str) -> None:
        if not isinstance(table, pd.DataFrame):
            raise TypeError("save_table needs a pandas DataFrame")
        if table.empty:
            raise ValueError("save_table was given an empty table")
        content = plain_table(table).to_csv(index=False)
        artifacts.append({"kind": "table", "title": str(title), "content": content})

    names = {
        "__name__": "__main__",
        "pd": pd,
        "np": np,
        "px": px,
        "go": go,
        "data": {handle: pd.read_csv(StringIO(csv)) for handle, csv in datasets.items()},
        "save_chart": save_chart,
        "save_table": save_table,
    }
    exec(compile(code, "code.py", "exec"), names)  # noqa: S102


def explain(error: BaseException) -> str:
    """The traceback, starting at the generated code instead of at this file."""
    frames = error.__traceback__
    while frames and frames.tb_frame.f_code.co_filename != "code.py":
        frames = frames.tb_next
    return "".join(traceback.format_exception(type(error), error, frames))


def main() -> int:
    artifact_pipe = int(sys.argv[1])
    request = json.load(sys.stdin)
    limit_myself()
    os.chdir(tempfile.mkdtemp())
    Path("code.py").write_text(request["code"])  # so that tracebacks can show the failing line
    artifacts: list[dict[str, str]] = []
    try:
        run(request["code"], request["datasets"], artifacts)
    except SystemExit as stop:
        if stop.code not in {None, 0}:
            sys.stdout.flush()
            sys.stderr.write(f"The code stopped itself with sys.exit({stop.code!r})")
            return 1
    except BaseException as error:
        sys.stdout.flush()
        sys.stderr.write(explain(error))
        return 1
    with os.fdopen(artifact_pipe, "w") as pipe:
        json.dump(artifacts, pipe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
