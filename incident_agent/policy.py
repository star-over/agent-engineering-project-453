from typing import Any


class PolicyError(Exception):
    pass


def validate_report(report: Any, evidence: list[dict[str, Any]], key: str) -> dict[str, Any]:
    if (
        not isinstance(report, dict)
        or report.get("incidentKey") != key
        or not isinstance(report.get("title"), str)
        or not report["title"].strip()
        or len(report["title"]) > 200
        or not isinstance(report.get("facts"), list)
        or not report["facts"]
        or not isinstance(report.get("hypotheses"), list)
        or not isinstance(report.get("questions"), list)
        or not isinstance(report.get("action"), str)
    ):
        raise PolicyError("INVALID_REPORT")
    if report.get("decision") and report["decision"] not in ("repair", "needs_context"):
        raise PolicyError("INVALID_REPORT")
    ids = {item["id"] for item in evidence}
    for item in [*report["facts"], *report["hypotheses"]]:
        refs = item.get("refs") if isinstance(item, dict) else None
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("claim"), str)
            or not item["claim"]
            or not isinstance(refs, list)
            or not refs
            or any(ref not in ids for ref in refs)
        ):
            raise PolicyError("UNKNOWN_EVIDENCE")
    if not any(isinstance(ref, str) and ref.startswith("event:") for fact in report["facts"] for ref in fact["refs"]):
        raise PolicyError("EVENT_EVIDENCE_REQUIRED")
    return report
