"""The sandbox's only entrance: a local socket that only the API's group can open."""

from fastapi import FastAPI

from censei.sandbox import supervisor
from censei.sandbox.contract import RunRequest, RunResult

app = FastAPI(title="Censei sandbox", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/run")
async def run(request: RunRequest) -> RunResult:
    return await supervisor.run(request)
