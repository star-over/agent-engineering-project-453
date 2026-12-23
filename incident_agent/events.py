import hashlib
import json
from typing import Any


def to_json(value: object) -> str:
    """Serialize like JSON.stringify so digests and keys match the TypeScript reference."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(value: object) -> str:
    return hashlib.sha256(to_json(value).encode()).hexdigest()


def incident_key(event: Any) -> str:
    if not isinstance(event, dict):
        raise ValueError("INVALID_SDK_EVENT")
    exception = event.get("exception") or {}
    values = exception.get("values") if isinstance(exception, dict) else None
    tags = event.get("tags") or {}
    if not event.get("event_id") or not values or not isinstance(tags, dict) or not tags.get("route"):
        raise ValueError("INVALID_SDK_EVENT")
    last = values[-1]
    frames = (last.get("stacktrace") or {}).get("frames") or []
    frame = next(
        (item for item in reversed(frames) if item.get("in_app") or "/src/" in (item.get("filename") or "")),
        None,
    )
    filename = (frame or {}).get("filename")
    name = filename.split("/src/")[-1] if filename else "unknown"
    parts = [tags["route"], last.get("type") or "Error", name, (frame or {}).get("function") or "unknown"]
    return hashlib.sha256(to_json(parts).encode()).hexdigest()[:24]


def ingest(events: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    filters = filters or {}
    groups: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    rejected: list[dict[str, Any]] = []
    for index, line in enumerate(events.split("\n")):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            key = incident_key(event)
            if filters.get("runId") and event["tags"].get("run_id") != filters["runId"]:
                continue
            if filters.get("release") and event.get("release") != filters["release"]:
                continue
            if event["event_id"] in seen:
                continue
            seen.add(event["event_id"])
            exception = event["exception"]["values"][-1]
            incident = groups.setdefault(
                key,
                {
                    "key": key,
                    "route": event["tags"]["route"],
                    "type": exception.get("type") or "Error",
                    "message": exception.get("value") or "",
                    "events": [],
                },
            )
            incident["events"].append(event)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            rejected.append({"line": index + 1, "error": str(error) or "INVALID_LINE"})
    return {"incidents": list(groups.values()), "rejected": rejected}
