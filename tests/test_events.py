import json

from incident_agent.events import ingest


def test_keeps_valid_sdk_events_next_to_a_corrupt_line() -> None:
    event = {
        "event_id": "e1",
        "timestamp": 1792929900,
        "tags": {"route": "/api/search"},
        "exception": {"values": [{"type": "Error", "value": "failed"}]},
    }
    result = ingest(json.dumps(event) + "\nnot-json\n")
    assert len(result["incidents"]) == 1
    assert len(result["rejected"]) == 1
