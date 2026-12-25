"""Everything the web app asks of the API, with typed answers."""

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any

import httpx2
from pydantic import TypeAdapter

from censei.api.schemas import ArtifactOut, DocumentOut, Readiness, SessionDetail, SessionOut, Token
from censei.contracts import Step

RECONNECTS = 3
LONGEST_SILENCE = 180
"""Seconds. Longer than the agent's own time limit, so the API is the one to give up first."""

Opened = Callable[[], AbstractContextManager[httpx2.Response]]


class ApiError(Exception):
    """The API said no. The message is written for the user."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class LoggedOutError(ApiError):
    pass


class ApiDownError(Exception):
    pass


def connect(url: str) -> httpx2.Client:
    return httpx2.Client(base_url=url, timeout=httpx2.Timeout(20, read=LONGEST_SILENCE))


class Api:
    def __init__(self, http: httpx2.Client, token: str | None = None) -> None:
        self.http = http
        self.token = token

    # --- Accounts

    def demo(self) -> Token:
        return Token.model_validate(self._json("POST", "/auth/demo"))

    def login(self, email: str, password: str) -> Token:
        body = {"email": email, "password": password}
        return Token.model_validate(self._json("POST", "/auth/login", json=body))

    def register(self, email: str, password: str) -> Token:
        body = {"email": email, "password": password}
        return Token.model_validate(self._json("POST", "/auth/register", json=body))

    def logout(self) -> None:
        self._send("POST", "/auth/logout")

    # --- Reports and conversations

    def readiness(self) -> Readiness:
        try:
            reply = self.http.get("/health/ready")
            return Readiness.model_validate(reply.json())
        except (httpx2.TransportError, ValueError) as error:
            raise ApiDownError from error

    def documents(self) -> list[DocumentOut]:
        return TypeAdapter(list[DocumentOut]).validate_python(self._json("GET", "/documents"))

    def page(self, report: str, number: int) -> bytes:
        return self._send("GET", f"/documents/{report}/pages/{number}.webp").content

    def sessions(self) -> list[SessionOut]:
        return TypeAdapter(list[SessionOut]).validate_python(self._json("GET", "/sessions"))

    def session(self, session_id: str) -> SessionDetail:
        return SessionDetail.model_validate(self._json("GET", f"/sessions/{session_id}"))

    def new_session(self, report: str | None) -> SessionOut:
        body = {"document": report}
        return SessionOut.model_validate(self._json("POST", "/sessions", json=body))

    def delete_session(self, session_id: str) -> None:
        self._send("DELETE", f"/sessions/{session_id}")

    def artifact(self, session_id: str, artifact_id: str) -> ArtifactOut:
        found = self._json("GET", f"/sessions/{session_id}/artifacts/{artifact_id}")
        return ArtifactOut.model_validate(found)

    def highlight(self, session_id: str, turn: int, ref: str) -> list[dict[str, Any]]:
        path = f"/sessions/{session_id}/turns/{turn}/sources/{ref}/highlight"
        boxes: list[dict[str, Any]] = self._json("GET", path)
        return boxes

    def trace(self, session_id: str, turn: int) -> list[Step]:
        found = self._json("GET", f"/sessions/{session_id}/turns/{turn}/trace")
        return TypeAdapter(list[Step]).validate_python(found)

    # --- Asking

    def ask(self, session_id: str, question: str) -> Iterator[Step]:
        """Each step as it happens. If the connection drops, it carries on where it was."""
        path = f"/sessions/{session_id}/turns"
        # The same key each time, so that asking again joins the running answer.
        headers = self._headers() | {"Idempotency-Key": str(uuid.uuid4())}
        body = {"question": question}
        return self._follow(lambda: self.http.stream("POST", path, json=body, headers=headers))

    def rejoin(self, session_id: str, turn: int) -> Iterator[Step]:
        path = f"/sessions/{session_id}/turns/{turn}/stream"
        return self._follow(lambda: self.http.stream("GET", path, headers=self._headers()))

    def stop(self, session_id: str, turn: int) -> None:
        self._send("POST", f"/sessions/{session_id}/turns/{turn}/cancel")

    # --- Shared

    def _follow(self, opened: Opened) -> Iterator[Step]:
        seen = 0
        for attempt in range(RECONNECTS + 1):
            try:
                with opened() as reply:
                    if reply.is_error:
                        reply.read()
                        _raise_for(reply)
                    for number, step in enumerate(_steps(reply), start=1):
                        if number > seen:
                            seen = number
                            yield step
                return
            except httpx2.TransportError as error:
                if attempt == RECONNECTS:
                    raise ApiDownError from error

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _json(self, method: str, path: str, **options: Any) -> Any:
        return self._send(method, path, **options).json()

    def _send(self, method: str, path: str, **options: Any) -> httpx2.Response:
        try:
            reply = self.http.request(method, path, headers=self._headers(), **options)
        except httpx2.TransportError as error:
            raise ApiDownError from error
        _raise_for(reply)
        return reply


def _steps(reply: httpx2.Response) -> Iterator[Step]:
    for line in reply.iter_lines():
        if line.startswith("data:"):
            yield Step.model_validate(json.loads(line[5:]))


def _raise_for(reply: httpx2.Response) -> None:
    if not reply.is_error:
        return
    try:
        detail = reply.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    if isinstance(detail, list):  # which field was wrong, from request validation
        detail = " ".join(f"{str(d['loc'][-1]).capitalize()}: {d['msg']}." for d in detail)
    message = detail or "Something went wrong on the server. Please try again."
    if reply.status_code == 401 and not str(reply.url).endswith("/auth/login"):
        raise LoggedOutError(401, "Your login has ended. Please log in again.")
    raise ApiError(reply.status_code, message)
