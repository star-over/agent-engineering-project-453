import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol

from agents import (
    Agent,
    FunctionTool,
    MaxTurnsExceeded,
    ModelResponse,
    ModelSettings,
    ModelTracing,
    RunConfig,
    Runner,
    Tool,
    TResponseInputItem,
    set_tracing_disabled,
)
from agents import Model as SdkModel
from agents.agent_output import AgentOutputSchemaBase
from agents.handoffs import Handoff
from agents.items import TResponseStreamEvent
from agents.tool_context import ToolContext
from openai.types.responses.response_prompt_param import ResponsePromptParam

from incident_agent.events import to_json
from incident_agent.guard import Guard
from incident_agent.model import Model, RunStop

set_tracing_disabled(True)

type Validate = Callable[[Any, list[dict[str, Any]]], None]

TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "from": {"type": "integer"},
        "to": {"type": "integer"},
        "content": {"type": "string"},
    },
    "additionalProperties": False,
}
INPUT_COUNTERS = ("input_tokens", "prompt_tokens", "inputTokens")
OUTPUT_COUNTERS = ("output_tokens", "completion_tokens", "outputTokens")


class ToolPort(Protocol):
    async def list(self) -> list[dict[str, Any]]: ...

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]: ...

    def close(self) -> None: ...


def has_count(raw: dict[str, Any] | None, names: tuple[str, ...]) -> bool:
    return isinstance(raw, dict) and any(isinstance(raw.get(name), int) for name in names)


def stop_reason(error: BaseException) -> str:
    """Find the workflow stop reason, also when the SDK wraps a tool error."""
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, RunStop):
            return str(current)
        if isinstance(current, MaxTurnsExceeded):
            return "TURN_BUDGET"
        current = current.__cause__
    return str(error) or "MODEL_OR_TOOL_ERROR"


class Usage:
    def __init__(self) -> None:
        self.turns = 0
        self.input_tokens: int | None = 0
        self.output_tokens: int | None = 0
        self.cost_usd: float | None = 0.0

    def add(self, response: ModelResponse) -> None:
        raw = response.raw_usage
        if self.input_tokens is not None:
            self.input_tokens = (
                self.input_tokens + response.usage.input_tokens if has_count(raw, INPUT_COUNTERS) else None
            )
        if self.output_tokens is not None:
            self.output_tokens = (
                self.output_tokens + response.usage.output_tokens if has_count(raw, OUTPUT_COUNTERS) else None
            )
        cost = raw.get("cost") if isinstance(raw, dict) else None
        if self.cost_usd is not None:
            self.cost_usd = self.cost_usd + cost if isinstance(cost, int | float) else None


class BudgetModel(SdkModel):
    """Shares the model-call budget across agents and counts usage of every turn."""

    def __init__(self, model: Model, config: dict[str, Any], usage: Usage) -> None:
        self.model = model
        self.config = config
        self.usage = usage

    async def get_response(
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],
        model_settings: ModelSettings,
        tools: list[Tool],
        output_schema: AgentOutputSchemaBase | None,
        handoffs: list[Handoff],
        tracing: ModelTracing,
        *,
        previous_response_id: str | None,
        conversation_id: str | None,
        prompt: ResponsePromptParam | None,
    ) -> ModelResponse:
        if self.model.calls >= self.config["maxModelCalls"]:
            raise RunStop("MODEL_BUDGET")
        if self.usage.turns >= self.config["maxTurns"]:
            raise RunStop("TURN_BUDGET")
        self.model.calls += 1
        self.usage.turns += 1
        response = await self.model.sdk.get_response(
            system_instructions,
            input,
            model_settings,
            tools,
            output_schema,
            handoffs,
            tracing,
            previous_response_id=previous_response_id,
            conversation_id=conversation_id,
            prompt=prompt,
        )
        self.usage.add(response)
        return response

    def stream_response(
        self,
        system_instructions: str | None,
        input: str | list[TResponseInputItem],
        model_settings: ModelSettings,
        tools: list[Tool],
        output_schema: AgentOutputSchemaBase | None,
        handoffs: list[Handoff],
        tracing: ModelTracing,
        *,
        previous_response_id: str | None,
        conversation_id: str | None,
        prompt: ResponsePromptParam | None,
    ) -> AsyncIterator[TResponseStreamEvent]:
        raise RunStop("STREAMING_NOT_USED")


def make_tool(definition: dict[str, Any], guard: Guard) -> FunctionTool:
    name = definition["name"]

    async def invoke(context: ToolContext[Any], arguments: str) -> str:
        args = json.loads(arguments or "{}")
        return to_json(await guard.call(name, args if isinstance(args, dict) else {}))

    return FunctionTool(
        name=name,
        description=definition["description"],
        params_json_schema=TOOL_PARAMETERS,
        on_invoke_tool=invoke,
        strict_json_schema=False,
    )


async def run_agent(
    context: dict[str, Any],
    model: Model,
    port: ToolPort,
    config: dict[str, Any],
    validate: Validate | None = None,
) -> dict[str, Any]:
    guard = Guard(port.call, config)
    descriptions = await port.list()
    usage = Usage()
    validation_errors: list[str] = []

    def finish(stop: str, report: Any = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "stop": stop,
            "validationErrors": validation_errors,
            "evidence": list(guard.evidence.values()),
            "trace": guard.trace,
            "calls": guard.count,
            "turns": usage.turns,
            "inputTokens": usage.input_tokens,
            "outputTokens": usage.output_tokens,
            "costUsd": usage.cost_usd if usage.turns else None,
            "toolsHash": hashlib.sha256(to_json(descriptions).encode()).hexdigest(),
        }
        if report is not None:
            result["report"] = report
        return result

    agent = Agent(
        name="Incident investigator",
        instructions=config["system"],
        model=BudgetModel(model, config, usage),
        model_settings=ModelSettings(preserve_raw_usage=True),
        tools=[make_tool(definition, guard) for definition in descriptions],
    )
    run_config = RunConfig(tracing_disabled=True)
    history: list[TResponseInputItem] = [{"role": "user", "content": to_json(context)}]

    async def loop() -> dict[str, Any]:
        nonlocal history
        # The SDK owns the tool loop. The workflow only retries rejected final reports.
        while usage.turns < config["maxTurns"]:
            result = await Runner.run(agent, history, max_turns=config["maxTurns"] - usage.turns, run_config=run_config)
            try:
                report = json.loads(str(result.final_output))
                if validate is not None:
                    validate(report, list(guard.evidence.values()))
            except json.JSONDecodeError:
                reason = "INVALID_REPORT"
            except Exception as error:
                reason = str(error) or "INVALID_REPORT"
            else:
                return finish("COMPLETE", report)
            validation_errors.append(reason)
            history = [
                *result.to_input_list(),
                {
                    "role": "user",
                    "content": f"Report rejected: {reason}. Correct it. Use only obtained evidence: "
                    f"{to_json(list(guard.evidence))}. Earlier validated investigation evidence is in context.",
                },
            ]
        return finish("TURN_BUDGET")

    try:
        return await asyncio.wait_for(loop(), config["timeoutMs"] / 1000)
    except TimeoutError:
        return finish("TIME_BUDGET")
    except Exception as error:
        return finish(stop_reason(error))


__all__ = ["Awaitable", "ToolPort", "run_agent"]
