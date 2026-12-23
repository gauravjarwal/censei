"""The API's side of the sandbox socket, against a stand-in server on a real unix socket."""

import asyncio
import tempfile
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, HTTPException

from censei.sandbox.client import SandboxUnavailableError, SocketSandbox
from censei.sandbox.contract import RunRequest, RunResult, RunStatus


@pytest.fixture
async def socket():
    app = FastAPI()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {}

    @app.post("/run")
    async def run(request: RunRequest) -> RunResult:
        if request.code == "crash":
            raise HTTPException(500)
        return RunResult(status=RunStatus.OK, stdout=request.code)

    # A short folder name, because a socket's path can't be longer than about 100 characters.
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        path = str(Path(folder) / "s")
        server = uvicorn.Server(uvicorn.Config(app, uds=path, log_level="error"))
        serving = asyncio.create_task(server.serve())
        async with asyncio.timeout(10):
            while not server.started:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        yield path
        server.should_exit = True
        await serving


async def test_a_run_goes_through_the_socket_and_back(socket):
    sandbox = SocketSandbox(socket)
    assert await sandbox.is_ready()
    assert (await sandbox.run(RunRequest(code="hello"))).stdout == "hello"
    await sandbox.close()


async def test_a_broken_sandbox_is_not_mistaken_for_broken_code(socket):
    sandbox = SocketSandbox(socket)
    with pytest.raises(SandboxUnavailableError):
        await sandbox.run(RunRequest(code="crash"))
    await sandbox.close()


async def test_a_missing_sandbox_is_reported():
    sandbox = SocketSandbox("/tmp/no-such-socket")
    assert not await sandbox.is_ready()
    with pytest.raises(SandboxUnavailableError):
        await sandbox.run(RunRequest(code="1"))
    await sandbox.close()
