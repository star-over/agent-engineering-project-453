"""HTTP adapter for the contract check. It calls the same code as the working CLI."""

import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from incident_agent.agent import run_agent
from incident_agent.events import incident_key, ingest
from incident_agent.github import Github
from incident_agent.model import create_model
from incident_agent.pipeline import DEFAULTS, run_pipeline
from incident_agent.policy import validate_report
from incident_agent.workspace import WorkspaceTools, create_workspace

INPUT_LIMIT = 4 * 1024 * 1024


class OperationError(Exception):
    pass


async def execute(request: dict[str, Any]) -> Any:
    operation = request.get("operation")
    config = {**DEFAULTS, **(request.get("config") or {})}
    if operation == "ingest":
        return ingest(request.get("events") or "", request.get("filters"))
    if operation == "run":
        return await run_pipeline(request["input"])
    if operation == "publish_issue":
        report = validate_report(request.get("report"), request.get("evidence") or [], request.get("incidentKey") or "")
        return await Github(request.get("github") or {}).issue(report)
    if operation in ("tools", "investigate"):
        work = await create_workspace(request["repository"])
        port = WorkspaceTools(work, request["event"], operation == "tools")
        try:
            if operation == "tools":
                results = [await port.call(call["name"], call.get("arguments") or {}) for call in request["calls"]]
                return {"results": results, "changedFiles": await work.changed(), "baseSha": work.base_sha}
            return await run_agent(
                {"incidentKey": incident_key(request["event"]), "phase": "investigate"},
                create_model(request["model"]),
                port,
                config,
            )
        finally:
            port.close()
            await work.close()
    raise OperationError("UNKNOWN_OPERATION")


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send(200, {"status": "ok"})
        else:
            self.send(404, {"error": "NOT_FOUND"})

    def do_POST(self) -> None:
        if self.path != "/check":
            self.send(404, {"error": "NOT_FOUND"})
            return
        try:
            size = int(self.headers.get("content-length") or 0)
            if size > INPUT_LIMIT:
                raise OperationError("INPUT_LIMIT")
            request = json.loads(self.rfile.read(size))
            self.send(200, asyncio.run(execute(request)))
        except Exception as error:
            self.send(200, {"error": str(error) or "REQUEST_FAILED"})

    def log_message(self, format: str, *args: Any) -> None:
        return None


def main() -> None:
    server = ThreadingHTTPServer((os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080"))), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
