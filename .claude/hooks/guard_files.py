#!/usr/bin/env python3
"""PreToolUse hook: stop the coding agent reading secrets or changing frozen eval data.

This prevents accidents. It is not a security boundary: a shell command can hide a
file name in ways a pattern can't see.
"""

import json
import re
import sys
from pathlib import Path

ENV_FILE = re.compile(r"^\.env(\..+)?$")
ENV_IN_COMMAND = re.compile(r"(?<![\w.-])\.env(?!\.example\b)(?![\w-])")
FROZEN_MARKER = ".frozen"


def is_secret(path: Path) -> bool:
    return bool(ENV_FILE.match(path.name)) and path.name != ".env.example"


def is_frozen(path: Path) -> bool:
    """A golden set folder is frozen once it contains a `.frozen` file."""
    return any((parent / FROZEN_MARKER).exists() for parent in path.parents)


def reason_to_block(tool: str, tool_input: dict[str, str]) -> str | None:
    if tool == "Bash":
        if ENV_IN_COMMAND.search(tool_input.get("command", "")):
            return "This command names .env, which holds API keys. Use .env.example instead."
        return None

    raw = tool_input.get("file_path") or tool_input.get("path") or ""
    if not raw:
        return None
    path = Path(raw).resolve()
    if is_secret(path):
        return f"{path.name} holds API keys. Use .env.example instead."
    if tool in {"Edit", "Write", "NotebookEdit"} and is_frozen(path):
        return "This golden set is frozen. Create a new version instead of editing it."
    return None


def main() -> None:
    event = json.load(sys.stdin)
    reason = reason_to_block(event.get("tool_name", ""), event.get("tool_input", {}))
    if reason:
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            sys.stdout,
        )


if __name__ == "__main__":
    main()
