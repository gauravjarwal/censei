"""The sandbox's only entrance: a local socket that only the API's group can open."""

from fastapi import FastAPI, HTTPException

from censei.sandbox import supervisor
from censei.sandbox.contract import RunRequest, RunResult

app = FastAPI(title="Censei sandbox", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/run")
async def run(request: RunRequest) -> RunResult:
    try:
        return await supervisor.run(request)
    except supervisor.BusyError as error:
        raise HTTPException(503, "Too many other runs are waiting.") from error
