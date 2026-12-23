#!/usr/bin/env python3
"""PostToolUse hook: format and lint a Python file right after it is edited."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    path = Path(json.load(sys.stdin).get("tool_input", {}).get("file_path", ""))
    if path.suffix != ".py" or ROOT not in path.resolve().parents or not path.exists():
        return 0
    ruff = ["uv", "run", "--no-sync", "ruff"]
    subprocess.run([*ruff, "format", "-q", str(path)], cwd=ROOT, check=False)
    # Unused imports are left alone: the code using them may come in the next edit.
    lint = subprocess.run(
        [*ruff, "check", "-q", "--fix", "--unfixable", "F401", "--ignore", "F401", str(path)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if lint.returncode:
        print(lint.stdout or lint.stderr, file=sys.stderr)
        return 2  # shows the problems to the agent
    return 0


if __name__ == "__main__":
    sys.exit(main())
