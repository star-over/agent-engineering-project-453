import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from incident_agent.events import to_json
from incident_agent.model import RunStop

type ToolCall = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class Guard:
    """Counts tool calls, enforces the time budget and records evidence and trace."""

    def __init__(self, call: ToolCall, config: dict[str, Any]) -> None:
        self.port_call = call
        self.config = config
        self.started = time.monotonic()
        self.evidence: dict[str, dict[str, Any]] = {}
        self.trace: list[dict[str, Any]] = []
        self.count = 0

    def remaining_ms(self) -> float:
        limit = float(self.config["timeoutMs"])
        return max(0.0, limit - (time.monotonic() - self.started) * 1000)

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.count >= self.config["maxToolCalls"]:
            raise RunStop("TOOL_BUDGET")
        remaining = self.remaining_ms()
        if remaining <= 0:
            raise RunStop("TIME_BUDGET")
        self.count += 1
        try:
            result = await asyncio.wait_for(self.port_call(name, args), remaining / 1000)
        except TimeoutError as error:
            raise RunStop("TOOL_TIMEOUT") from error
        # Large results are withheld, not sliced into invalid JSON or accepted as evidence.
        if len(to_json(result).encode()) > self.config["outputBytes"]:
            result = {"ok": False, "error": "OUTPUT_LIMIT: request a narrower range", "truncated": True}
        for item in result.get("evidence") or []:
            self.evidence[item["id"]] = item
        self.trace.append({"name": name, "args": args, "result": result})
        return result
