"""The API's side of the sandbox."""

from typing import Protocol

import httpx2

from censei.sandbox.contract import SOCKET, TIME_LIMIT_SECONDS, RunRequest, RunResult


class SandboxUnavailableError(Exception):
    """The sandbox didn't answer. The generated code is not to blame."""


class Sandbox(Protocol):
    async def run(self, request: RunRequest) -> RunResult: ...


class SocketSandbox:
    def __init__(self, socket: str = SOCKET) -> None:
        # Twice the limit of one run, because a run may wait for others to finish first.
        self._http = httpx2.AsyncClient(
            transport=httpx2.AsyncHTTPTransport(uds=socket),
            base_url="http://sandbox",
            timeout=httpx2.Timeout(TIME_LIMIT_SECONDS * 2 + 10, connect=2),
        )

    async def run(self, request: RunRequest) -> RunResult:
        try:
            response = await self._http.post("/run", json=request.model_dump())
            response.raise_for_status()
        except httpx2.HTTPError as error:
            raise SandboxUnavailableError(type(error).__name__) from error
        return RunResult.model_validate_json(response.content)

    async def is_ready(self) -> bool:
        try:
            return (await self._http.get("/health", timeout=2)).is_success
        except httpx2.HTTPError:
            return False

    async def close(self) -> None:
        await self._http.aclose()
