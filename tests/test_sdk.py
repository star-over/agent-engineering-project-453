import asyncio
from typing import Any

from agents import ModelResponse

from incident_agent.agent import run_agent
from incident_agent.model import create_model
from incident_agent.pipeline import DEFAULTS
from tests.conftest import REPORT, FixturePort

READ = {"id": "call-1", "name": "read_event", "arguments": {}}


def test_sdk_runner_executes_tool_calls_and_uses_the_final_response(port: FixturePort) -> None:
    model = create_model(
        {
            "provider": "scripted",
            "replies": [
                {"calls": [READ], "inputTokens": 2, "outputTokens": 1},
                {"calls": [], "report": REPORT, "inputTokens": 3, "outputTokens": 2},
            ],
        }
    )
    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    assert result["stop"] == "COMPLETE"
    assert port.executed == ["read_event"]
    assert result["report"] == REPORT
    assert result["turns"] == 2
    assert result["inputTokens"] == 5
    assert result["evidence"][0]["id"] == "event:e1"


def test_sdk_turns_share_a_global_model_call_budget(port: FixturePort) -> None:
    model = create_model({"provider": "scripted", "replies": [{"calls": [READ], "inputTokens": 0, "outputTokens": 0}]})
    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, {**DEFAULTS, "maxModelCalls": 1}))
    assert result["stop"] == "MODEL_BUDGET"
    assert model.calls == 1


def test_a_rejected_final_report_can_be_corrected_within_the_same_sdk_budget(port: FixturePort) -> None:
    attempts = []
    model = create_model(
        {"provider": "scripted", "replies": [{"calls": [], "report": REPORT, "inputTokens": 1, "outputTokens": 1}]}
    )

    def validate(report: Any, evidence: list[dict[str, Any]]) -> None:
        attempts.append(report)
        if len(attempts) == 1:
            raise ValueError("UNKNOWN_EVIDENCE")

    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS, validate))
    assert result["stop"] == "COMPLETE"
    assert result["validationErrors"] == ["UNKNOWN_EVIDENCE"]
    assert result["turns"] == 2


def test_malformed_json_is_returned_to_the_model_for_correction(port: FixturePort) -> None:
    model = create_model(
        {
            "provider": "scripted",
            "replies": [
                {"calls": [], "text": "not-json", "inputTokens": None, "outputTokens": None},
                {"calls": [], "report": REPORT, "inputTokens": 2, "outputTokens": 2},
            ],
        }
    )
    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    assert result["stop"] == "COMPLETE"
    assert result["validationErrors"] == ["INVALID_REPORT"]
    assert result["inputTokens"] is None
    assert result["outputTokens"] is None


def test_an_empty_model_reply_has_an_explicit_status(port: FixturePort) -> None:
    model = create_model({"provider": "scripted", "replies": [{"calls": [], "inputTokens": 0, "outputTokens": 0}]})
    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    assert result["stop"] == "EMPTY_MODEL_REPLY"


def test_partial_provider_usage_keeps_the_missing_counter_unknown(port: FixturePort) -> None:
    model = create_model(
        {"provider": "scripted", "replies": [{"calls": [], "report": REPORT, "inputTokens": 10, "outputTokens": 0}]}
    )
    original = model.sdk.get_response

    async def partial(*args: Any, **kwargs: Any) -> ModelResponse:
        response = await original(*args, **kwargs)
        response.raw_usage = {"prompt_tokens": 10}
        return response

    model.sdk.get_response = partial  # type: ignore[method-assign]
    result = asyncio.run(run_agent({"incidentKey": "key"}, model, port, DEFAULTS))
    assert result["inputTokens"] == 10
    assert result["outputTokens"] is None
