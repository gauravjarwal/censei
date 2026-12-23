"""Keys must not leak: not through the coding agent's hooks, and not through settings errors."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from censei.config import Settings

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "guard_files.py"


def is_blocked(tool: str, **tool_input: str) -> bool:
    event = json.dumps({"tool_name": tool, "tool_input": tool_input})
    result = subprocess.run(
        [sys.executable, HOOK], input=event, capture_output=True, text=True, check=True
    )
    if not result.stdout:
        return False
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        "cat ./.env",
        "head -1 /some/where/.env",
        "cut -d= -f1 .env",
        "source .env && run",
        "cat '.env'",
        "cat .env.local",
        "git add .env",
        "cat <.env",
    ],
)
def test_shell_commands_naming_the_secrets_file_are_blocked(command):
    assert is_blocked("Bash", command=command)


@pytest.mark.parametrize(
    "command",
    [
        "cat .env.example",
        "docker compose --env-file /dev/null up",
        "python -c 'import os; os.environ'",
        "cat src/app.environment.py",
        "ls",
    ],
)
def test_ordinary_shell_commands_are_allowed(command):
    assert not is_blocked("Bash", command=command)


def test_file_tools_cannot_open_the_secrets_file(tmp_path):
    assert is_blocked("Read", file_path=str(tmp_path / ".env"))
    assert is_blocked("Edit", file_path=str(tmp_path / ".env"))
    assert is_blocked("Grep", path=str(tmp_path / ".env.production"))
    assert not is_blocked("Read", file_path=str(tmp_path / ".env.example"))


def test_a_frozen_golden_set_can_be_read_but_not_changed(tmp_path):
    golden = tmp_path / "v1"
    golden.mkdir()
    questions = str(golden / "questions.yaml")
    assert not is_blocked("Write", file_path=questions)

    (golden / ".frozen").touch()
    assert is_blocked("Write", file_path=questions)
    assert is_blocked("Edit", file_path=questions)
    assert not is_blocked("Read", file_path=questions)


def test_a_malformed_secrets_file_never_shows_its_content(tmp_path, monkeypatch, caplog):
    """A key pasted without a name in front of it must not end up in an error or a log."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / ".env").write_text("sk-pasted-without-a-name\nANTHROPIC_API_KEY=sk-named\n")

    settings = Settings(_env_file=tmp_path / ".env")

    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-named"
    assert "sk-" not in repr(settings)
    assert "sk-" not in caplog.text


def test_the_database_password_is_hidden_when_printed():
    settings = Settings(_env_file=None, postgres_password="hunter2")
    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings.database_url)
