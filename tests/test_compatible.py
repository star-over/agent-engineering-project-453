import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from incident_agent.agent import run_agent
from incident_agent.model import create_model
from incident_agent.pipeline import DEFAULTS
from tests.conftest import REPORT, FixturePort


def test_a_compatible_http_provider_uses_the_sdk_tool_loop_and_preserves_partial_usage(
    port: FixturePort, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            requests.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            first = len(requests) == 1
            message: dict[str, Any] = (
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "call-event", "type": "function", "function": {"name": "read_event", "arguments": "{}"}}
                    ],
                }
                if first
                else {"role": "assistant", "content": json.dumps(REPORT)}
            )
            body = json.dumps(
                {
                    "id": f"chat-{len(requests)}",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "fixture-model",
                    "choices": [{"index": 0, "finish_reason": "tool_calls" if first else "stop", "message": message}],
                    "usage": {"prompt_tokens": 3},
                }
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("MODEL_API_KEY", "local-fixture-key")
    try:
        model = create_model(
            {
                "provider": "compatible",
                "id": "fixture-model",
                "baseUrl": f"http://127.0.0.1:{server.server_address[1]}/v1",
            }
        )
        result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    finally:
        server.shutdown()
    assert result["stop"] == "COMPLETE"
    assert port.executed == ["read_event"]
    assert len(requests) == 2
    assert requests[0]["model"] == "fixture-model"
    assert any(message["role"] == "tool" for message in requests[1]["messages"])
    assert result["inputTokens"] == 6
    assert result["outputTokens"] is None
