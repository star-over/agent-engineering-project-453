import base64
import json
import os
import sys
import time
import tomllib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from agents import Model as SdkModel
from agents import ModelResponse, ModelSettings, ModelTracing, OpenAIProvider, Tool, TResponseInputItem, Usage
from agents.agent_output import AgentOutputSchemaBase
from agents.handoffs import Handoff
from agents.items import TResponseOutputItem, TResponseStreamEvent
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
from openai.types.responses.response_prompt_param import ResponsePromptParam

CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
DEFAULT_CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"


class RunStop(Exception):
    """A stop reason that ends a run with an explicit status."""


class ScriptedModel(SdkModel):
    """Replaces model responses only. The SDK Runner and the real tools still execute."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = replies
        self.index = 0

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
        if not self.replies:
            raise RunStop("EMPTY_SCRIPT")
        reply = self.replies[min(self.index, len(self.replies) - 1)]
        self.index += 1
        calls = reply.get("calls") or []
        if not calls and not reply.get("report") and not reply.get("text"):
            raise RunStop("EMPTY_MODEL_REPLY")
        output: list[TResponseOutputItem]
        if calls:
            output = [
                ResponseFunctionToolCall(
                    type="function_call",
                    call_id=call["id"],
                    name=call["name"],
                    arguments=json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                    status="completed",
                )
                for call in calls
            ]
        else:
            text = reply.get("text") or json.dumps(reply.get("report") or {}, ensure_ascii=False)
            output = [
                ResponseOutputMessage(
                    id=f"scripted-{self.index}",
                    type="message",
                    role="assistant",
                    status="completed",
                    content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
                )
            ]
        raw_usage: dict[str, Any] = {}
        if reply.get("inputTokens") is not None:
            raw_usage["input_tokens"] = reply["inputTokens"]
        if reply.get("outputTokens") is not None:
            raw_usage["output_tokens"] = reply["outputTokens"]
        if isinstance(reply.get("costUsd"), int | float):
            raw_usage["cost"] = reply["costUsd"]
        return ModelResponse(
            output=output,
            usage=Usage(
                requests=1,
                input_tokens=reply.get("inputTokens") or 0,
                output_tokens=reply.get("outputTokens") or 0,
            ),
            response_id=None,
            raw_usage=raw_usage,
        )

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


def jwt_exp(token: str) -> int | None:
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part.encode()))
        exp = payload.get("exp")
        return int(exp) if isinstance(exp, int | float) else None
    except IndexError, ValueError, TypeError:
        return None


class CodexResponsesModel(SdkModel):
    """Uses the local Codex CLI ChatGPT session to serve the SDK Runner through Codex Responses SSE."""

    def __init__(
        self,
        model_id: str,
        auth_path: Path | None = None,
        base_url: str | None = None,
        cache_path: Path | None = None,
    ) -> None:
        self.model_id = model_id
        self.auth_path = auth_path or Path(os.environ.get("CODEX_AUTH_FILE") or Path.home() / ".codex" / "auth.json")
        self.base_url = (base_url or os.environ.get("CODEX_BASE_URL") or DEFAULT_CODEX_BASE_URL).rstrip("/")
        self.cache_path = cache_path or Path(
            os.environ.get("CODEX_TOKEN_CACHE") or Path("var") / "codex-token-cache.json"
        )

    def _read_json(self, path: Path) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data

    async def _access_token(self) -> tuple[str, str]:
        candidates = [self.cache_path, self.auth_path]
        tokens: dict[str, Any] = {}
        for path in candidates:
            try:
                stored = self._read_json(path).get("tokens") or {}
            except OSError, ValueError:
                continue
            access = str(stored.get("access_token") or "")
            exp = jwt_exp(access)
            if access and (exp is None or exp - int(time.time()) > 60):
                return access, str(stored.get("account_id") or "")
            if not tokens and stored:
                tokens = stored
        refresh = str(tokens.get("refresh_token") or "")
        if not refresh:
            raise RunStop("CODEX_AUTH_MISSING")
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                "https://auth.openai.com/oauth/token",
                json={"client_id": CODEX_CLIENT_ID, "grant_type": "refresh_token", "refresh_token": refresh},
            )
        if response.status_code != 200:
            raise RunStop(f"CODEX_REFRESH_HTTP_{response.status_code}")
        fresh: dict[str, Any] = response.json()
        access = str(fresh.get("access_token") or "")
        if not access:
            raise RunStop("CODEX_REFRESH_EMPTY")
        account_id = str(tokens.get("account_id") or "")
        if account_id:
            account_id_new = self._account_from_jwt(access)
            account_id = account_id_new or account_id
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(
                {
                    "tokens": {
                        "access_token": access,
                        "account_id": account_id,
                        "refresh_token": fresh.get("refresh_token") or refresh,
                    }
                }
            ),
            encoding="utf-8",
        )
        return access, account_id

    @staticmethod
    def _account_from_jwt(token: str) -> str | None:
        try:
            part = token.split(".")[1]
            part += "=" * (-len(part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(part.encode()))
            auth_claim = payload.get("https://api.openai.com/auth") or {}
            value = auth_claim.get("chatgpt_account_id")
            return str(value) if value else None
        except IndexError, ValueError, TypeError:
            return None

    @staticmethod
    def _convert_input(value: str | list[TResponseInputItem]) -> list[dict[str, Any]]:
        if isinstance(value, str):
            return [{"role": "user", "content": value}]
        items: list[dict[str, Any]] = []
        for raw in value:
            item: dict[str, Any] = dict(raw) if isinstance(raw, dict) else dict(raw.model_dump(exclude_none=True))
            kind = item.get("type")
            if kind == "reasoning":
                continue
            if item.get("role"):
                items.append({"role": item["role"], "content": item.get("content", "")})
            elif kind == "function_call":
                items.append(
                    {
                        "type": "function_call",
                        "name": item.get("name"),
                        "arguments": item.get("arguments") or "{}",
                        "call_id": item.get("call_id"),
                    }
                )
            elif kind == "function_call_output":
                output = item.get("output")
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": item.get("call_id"),
                        "output": output if isinstance(output, str) else json.dumps(output, ensure_ascii=False),
                    }
                )
            else:
                items.append(dict(item))
        return items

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
        access, account_id = await self._access_token()
        tool_specs: list[dict[str, Any]] = []
        for tool in tools:
            name = getattr(tool, "name", None)
            schema = getattr(tool, "params_json_schema", None)
            if name and isinstance(schema, dict):
                tool_specs.append(
                    {
                        "type": "function",
                        "name": str(name),
                        "description": str(getattr(tool, "description", "") or ""),
                        "parameters": schema,
                        "strict": False,
                    }
                )
        body: dict[str, Any] = {
            "model": self.model_id,
            "instructions": system_instructions or "You are a helpful assistant.",
            "input": self._convert_input(input),
            "tools": tool_specs,
            "tool_choice": "auto",
            "parallel_tool_calls": True,
            "store": False,
            "stream": True,
        }
        headers = {
            "Authorization": f"Bearer {access}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "originator": "codex_cli_rs",
            "User-Agent": "codex_cli_rs/0.1.0",
            "OpenAI-Beta": "responses=experimental",
        }
        if account_id:
            headers["chatgpt-account-id"] = account_id

        timeout = httpx.Timeout(connect=20.0, read=240.0, write=30.0, pool=30.0)
        items_by_key: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        completed_response: dict[str, Any] = {}
        async with (
            httpx.AsyncClient(timeout=timeout) as client,
            client.stream("POST", f"{self.base_url}/responses", json=body, headers=headers) as response,
        ):
            if response.status_code != 200:
                raw = (await response.aread()).decode("utf-8", errors="replace")[:400]
                print(f"Codex backend HTTP {response.status_code}: {raw}", file=sys.stderr)
                raise RunStop(f"CODEX_HTTP_{response.status_code}")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload_text = line[5:].strip()
                if not payload_text or payload_text == "[DONE]":
                    continue
                try:
                    event: dict[str, Any] = json.loads(payload_text)
                except ValueError:
                    continue
                event_type = event.get("type")
                if event_type == "response.output_item.done":
                    item = event.get("item") or {}
                    item_type = item.get("type")
                    if item_type not in ("function_call", "message"):
                        continue
                    key = str(item.get("call_id") or item.get("id") or uuid.uuid4().hex)
                    if key not in items_by_key:
                        items_by_key[key] = item
                        order.append(key)
                elif event_type == "response.completed":
                    completed_response = event.get("response") or {}
                elif event_type in ("response.failed", "response.incomplete"):
                    reason = json.dumps(event.get("response") or {}, ensure_ascii=False)[:300]
                    print(f"Codex response failed: {reason}", file=sys.stderr)
                    raise RunStop("CODEX_RESPONSE_FAILED")

        output: list[TResponseOutputItem] = []
        for key in order:
            item = items_by_key[key]
            if item.get("type") == "function_call":
                output.append(
                    ResponseFunctionToolCall(
                        type="function_call",
                        id=item.get("id"),
                        call_id=str(item.get("call_id") or key),
                        name=str(item.get("name")),
                        arguments=str(item.get("arguments") or "{}"),
                        status="completed",
                    )
                )
            else:
                content = item.get("content") or []
                text = "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict) and part.get("type") in ("output_text", "text")
                )
                output.append(
                    ResponseOutputMessage(
                        id=str(item.get("id") or f"codex-{uuid.uuid4().hex}"),
                        type="message",
                        role="assistant",
                        status="completed",
                        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
                    )
                )
        usage_data = completed_response.get("usage")
        usage_dict: dict[str, Any] = usage_data if isinstance(usage_data, dict) else {}
        raw_usage: dict[str, Any] = {}
        if isinstance(usage_dict.get("input_tokens"), int):
            raw_usage["input_tokens"] = usage_dict["input_tokens"]
        if isinstance(usage_dict.get("output_tokens"), int):
            raw_usage["output_tokens"] = usage_dict["output_tokens"]
        if isinstance(usage_dict.get("cost"), int | float):
            raw_usage["cost"] = usage_dict["cost"]
        return ModelResponse(
            output=output,
            usage=Usage(
                requests=1,
                input_tokens=int(usage_dict.get("input_tokens") or 0),
                output_tokens=int(usage_dict.get("output_tokens") or 0),
            ),
            response_id=str(completed_response.get("id") or "") or None,
            raw_usage=raw_usage,
        )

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


def default_codex_model_id() -> str:
    config_path = Path.home() / ".codex" / "config.toml"
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        value = data.get("model")
        if isinstance(value, str) and value:
            return value
    except OSError, ValueError:
        pass
    return "gpt-6.3-astra"


@dataclass
class Model:
    sdk: SdkModel
    mode: str
    id: str
    calls: int = 0


def create_model(options: dict[str, Any]) -> Model:
    provider = options.get("provider")
    if provider == "scripted":
        return Model(sdk=ScriptedModel(options.get("replies") or []), mode="mock", id=options.get("id") or "scripted")
    if provider == "codex":
        model_id = options.get("id") or default_codex_model_id()
        auth_path = Path(os.environ["CODEX_AUTH_FILE"]) if os.environ.get("CODEX_AUTH_FILE") else None
        sdk = CodexResponsesModel(model_id, auth_path=auth_path, base_url=options.get("baseUrl"))
        return Model(sdk=sdk, mode="live", id=model_id)
    if provider not in ("openai", "compatible"):
        raise RunStop("UNKNOWN_MODEL_PROVIDER")
    key = os.environ.get("MODEL_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RunStop("MODEL_API_KEY_REQUIRED")
    if not options.get("id"):
        raise RunStop("MODEL_ID_REQUIRED")
    sdk_provider = OpenAIProvider(
        api_key=key,
        base_url=options.get("baseUrl") or os.environ.get("MODEL_BASE_URL"),
        use_responses=provider == "openai",
    )
    # Resolve once and share the same model between investigation and repair.
    return Model(sdk=sdk_provider.get_model(options["id"]), mode="live", id=options["id"])
