"""Reaches the sandbox from the host, for tests and evals.

It has no network, and a Mac can't open a socket inside Docker's virtual machine, so this goes in
through `docker compose exec`.
"""

import asyncio

from censei.sandbox.client import SandboxUnavailableError
from censei.sandbox.contract import RunRequest, RunResult


class ComposeSandbox:
    def __init__(self, project: str = "censei") -> None:
        self.command = ["docker", "compose", "-p", project, "exec", "-T", "sandbox"]

    async def run(self, request: RunRequest) -> RunResult:
        process = await asyncio.create_subprocess_exec(
            *self.command, "python", "-m", "censei.sandbox.call",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        stdout, stderr = await process.communicate(request.model_dump_json().encode())
        if process.returncode != 0:
            raise SandboxUnavailableError((stderr or stdout).decode()[-500:])
        return RunResult.model_validate_json(stdout)
