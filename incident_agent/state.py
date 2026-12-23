import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from incident_agent.events import incident_key


class StateError(Exception):
    pass


def identity(run_input: dict[str, Any]) -> str:
    github = run_input.get("github") or {}
    target = github.get("repository") or run_input["repository"].get("url") or "local"
    return f"{target}:{incident_key(run_input['event'])}:{run_input['event'].get('release') or ''}"


def load_state(path: str | None, run_input: dict[str, Any]) -> dict[str, Any] | None:
    if not path:
        return None
    try:
        state: dict[str, Any] = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None
    if state.get("identity") != identity(run_input):
        raise StateError("STATE_INPUT_MISMATCH")
    return state


def checkpoint(path: str | None, run_input: dict[str, Any], run: dict[str, Any]) -> None:
    """Save the stage and external links atomically, without secrets."""
    if not path or run_input.get("dryRun"):
        return
    previous = load_state(path, run_input)
    previous_publication = (previous or {}).get("publication")
    publication = run.get("publication")
    state: dict[str, Any] = {
        "identity": identity(run_input),
        "stage": run["stop"],
        "baseSha": run["baseSha"],
        "updatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    if publication or previous_publication:
        state["publication"] = {**(previous_publication or {}), **(publication or {})}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{uuid.uuid4()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)
    temporary.replace(target)
