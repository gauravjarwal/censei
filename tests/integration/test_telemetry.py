"""Traces, as a collector would receive them."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from tests.server import GOOD, LITERACY, a_server, call, say

pytestmark = pytest.mark.docker


@pytest.fixture
def collector(monkeypatch):
    """Keeps every request it is sent."""
    received: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{http.server_port}")
    yield received
    http.shutdown()


@pytest.mark.req("R19")
async def test_a_question_becomes_one_trace_without_what_was_said(collector, reports_db, tmp_path):
    async with a_server(reports_db, tmp_path) as server:
        user = await server.user()
        session = await server.session(user)
        question = "Literacy in Yadgir?"
        await server.ask(user, session, question, call("query_facts", **LITERACY), say(GOOD))
        await server.http.get("/health/live")

    spans = [
        span
        for body in collector
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]
    [answering] = [s for s in spans if s.name == "answer a question"]
    ours = [s.name for s in spans if s.trace_id == answering.trace_id]
    assert "POST /sessions/{session_id}/turns" in ours
    assert any("query_facts" in name for name in ours)
    assert sum(name.startswith("chat") for name in ours) == 2  # two model calls
    assert not any("health" in s.name for s in spans)
    sent = b"".join(collector)
    assert question.encode() not in sent
    assert b"51.83" not in sent
