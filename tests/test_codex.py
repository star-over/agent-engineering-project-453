import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from incident_agent.agent import run_agent
from incident_agent.model import create_model
from incident_agent.pipeline import DEFAULTS
from tests.conftest import REPORT, FixturePort

READ = {"id": "codex-call-1", "name": "read_event", "arguments": "{}"}


def _sse_chunk(event: dict[str, Any]) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


def test_codex_model_streams_tool_calls_and_usage_through_sdk_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = FixturePort()
    bodies: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            assert self.path.endswith("/responses")
            assert self.headers.get("authorization", "").startswith("Bearer ")
            bodies.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            first = len(bodies) == 1
            if first:
                chunk = _sse_chunk(
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "function_call",
                            "id": "fc_1",
                            "call_id": READ["id"],
                            "name": READ["name"],
                            "arguments": READ["arguments"],
                            "status": "completed",
                        },
                    }
                )
            else:
                chunk = _sse_chunk(
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "message",
                            "id": "msg_1",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": json.dumps(REPORT), "annotations": []}],
                        },
                    }
                )
            body = (
                chunk
                + _sse_chunk(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp_{len(bodies)}",
                            "usage": {"input_tokens": 12 if first else 20, "output_tokens": 4},
                        },
                    }
                )
                + b"data: [DONE]\n\n"
            )
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"tokens": {"access_token": "header.payload.sig", "account_id": "acct-1"}}))
    monkeypatch.setenv("CODEX_AUTH_FILE", str(auth_file))
    monkeypatch.setenv("CODEX_TOKEN_CACHE", str(tmp_path / "cache.json"))
    try:
        model = create_model(
            {
                "provider": "codex",
                "id": "fixture-codex",
                "baseUrl": f"http://127.0.0.1:{server.server_address[1]}/backend-api/codex",
            }
        )
        result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    finally:
        server.shutdown()

    assert result["stop"] == "COMPLETE"
    assert port.executed == ["read_event"]
    assert result["report"] == REPORT
    assert result["inputTokens"] == 32
    assert result["outputTokens"] == 8
    assert len(bodies) == 2
    assert bodies[0]["stream"] is True
    assert bodies[0]["store"] is False
    assert bodies[0]["model"] == "fixture-codex"
    assert any(tool["name"] == "read_event" for tool in bodies[0]["tools"])
    assert any(item.get("type") == "function_call_output" for item in bodies[1]["input"])
