from typing import Any

import pytest


class FixturePort:
    """A tool port that records executed tools and returns event evidence."""

    def __init__(self) -> None:
        self.executed: list[str] = []

    async def list(self) -> list[dict[str, Any]]:
        return [{"name": "read_event", "description": "Read event", "inputSchema": {"type": "object"}}]

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.executed.append(name)
        return {"ok": True, "data": "event", "evidence": [{"id": "event:e1", "kind": "event", "value": "event"}]}

    def close(self) -> None:
        return None


@pytest.fixture
def port() -> FixturePort:
    return FixturePort()


REPORT: dict[str, Any] = {
    "incidentKey": "key",
    "title": "Incident",
    "facts": [],
    "hypotheses": [],
    "questions": [],
    "action": "inspect",
}
