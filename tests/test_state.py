from pathlib import Path
from typing import Any

import pytest

from incident_agent.state import StateError, checkpoint, load_state

RUN_INPUT: dict[str, Any] = {
    "repository": {"files": {}},
    "event": {
        "event_id": "e",
        "timestamp": 0,
        "release": "r1",
        "tags": {"route": "/api/search"},
        "exception": {"values": [{"type": "Error"}]},
    },
    "model": {"provider": "scripted"},
    "github": {"repository": "student/app"},
}
RUN: dict[str, Any] = {
    "mode": "mock",
    "model": "scripted",
    "incidentKey": "key",
    "baseSha": "base",
    "stop": "ISSUE_OPENED",
    "durationMs": 0,
    "configHash": "config",
    "inputHash": "input",
    "publication": {"issueNumber": 1, "issueUrl": "https://example.test/1"},
}


def test_state_survives_a_restart_keeps_publication_and_rejects_a_different_input(tmp_path: Path) -> None:
    path = str(tmp_path / "state.json")
    checkpoint(path, RUN_INPUT, RUN)
    published = {**RUN["publication"], "prUrl": "https://example.test/pr/2", "commitSha": "published"}
    checkpoint(path, RUN_INPUT, {**RUN, "stop": "PR_OPENED", "publication": published})
    checkpoint(path, RUN_INPUT, {**RUN, "stop": "ISSUE_OPENED"})
    state = load_state(path, RUN_INPUT)
    assert state is not None
    assert state["publication"]["commitSha"] == "published"
    assert state["publication"]["issueNumber"] == 1
    checkpoint(path, RUN_INPUT, {**RUN, "publication": None, "stop": "MODEL_BUDGET"})
    state = load_state(path, RUN_INPUT)
    assert state is not None
    assert state["publication"]["issueNumber"] == 1
    with pytest.raises(StateError, match="STATE_INPUT_MISMATCH"):
        load_state(path, {**RUN_INPUT, "event": {**RUN_INPUT["event"], "release": "other"}})
    before = Path(path).read_text()
    checkpoint(path, {**RUN_INPUT, "dryRun": True}, {**RUN, "stop": "DRY_RUN"})
    assert Path(path).read_text() == before
