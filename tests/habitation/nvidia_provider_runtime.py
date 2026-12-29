"""NVIDIA OpenAI-compatible Chat Completions adapter for P16.

Qwen4 requests omit provider-specific reasoning_effort unless explicitly configured.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from typing import Any, Mapping, Sequence

from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelCallProvenance, ModelDirective, ModelUsage

from .provider_runtime import (
    ProviderClient, ProviderProtocolError, ProviderTransportError,
    ProviderRequestRecord, _canonical_json, _safe_json_value, _utc_now,
    _arguments, _terminal_directive, _resident_system_instruction,
    _summary_system_instruction, _dimension_summary_system_instruction,
    _snapshot_prompt, _result_payload, capability_input_json_schema,
)

NVIDIA_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"


@dataclass(frozen=True, slots=True)
class NVIDIAProviderConfig:
    provider: str
    model: str
    endpoint: str = NVIDIA_ENDPOINT
    api_key_env: str = "NVIDIA_API_KEY"
    max_output_tokens: int = 4096
    timeout_seconds: float = 120.0
    temperature: float | None = None
    reasoning_effort: str | None = None
    store: bool = False

    def __post_init__(self) -> None:
        if self.provider != "nvidia":
            raise ValueError("NVIDIA config provider must be 'nvidia'")
        if not self.model.strip():
            raise ValueError("model must be non-blank")
        if self.max_output_tokens < 1 or self.timeout_seconds <= 0:
            raise ValueError("invalid token or timeout limit")
        if self.reasoning_effort not in (None, "low", "medium", "high"):
            raise ValueError("reasoning_effort must be low, medium, high, or omitted")

    @property
    def model_id(self) -> str:
        return f"nvidia/{self.model}"

    def public_config(self) -> dict[str, Any]:
        return {
            "provider": self.provider, "model": self.model,
            "model_id": self.model_id, "endpoint": self.endpoint,
            "api_key_env": self.api_key_env,
            "max_output_tokens": self.max_output_tokens,
            "timeout_seconds": self.timeout_seconds,
            "temperature": self.temperature,
            "reasoning_effort": self.reasoning_effort, "store": False,
        }

    @property
    def config_fingerprint(self) -> str:
        return "sha256:" + hashlib.sha256(
            _canonical_json(self.public_config()).encode("utf-8")
        ).hexdigest()


def nvidia_tools(catalog: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for item in catalog:
        name, description = item.get("name"), item.get("description")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("capability catalog entry missing name")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"capability {name} missing description")
        result.append({
            "type": "function",
            "function": {
                "name": name, "description": description,
                "parameters": capability_input_json_schema(item.get("input_schema", {})),
            },
        })
    return result


def _usage(response: Mapping[str, Any], model: str) -> ModelUsage | None:
    raw = response.get("usage")
    if not isinstance(raw, Mapping):
        return None
    prompt, completion = raw.get("prompt_tokens"), raw.get("completion_tokens")
    total = raw.get("total_tokens")
    if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0
               for x in (prompt, completion, total)):
        return None
    rid = response.get("id")
    return ModelUsage(total_tokens=total, input_tokens=prompt,
                      output_tokens=completion, provider="nvidia",
                      model=model, request_id=rid if isinstance(rid, str) else None)


class NVIDIAProviderClient(ProviderClient):
    """Reuse secret-safe transport/provenance; only auth differs."""

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def complete_text(self, *, system_instruction: str, input_text: str, purpose: str) -> str:
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": input_text},
            ],
            "max_tokens": self.config.max_output_tokens,
            "stream": False,
        }
        if self.config.temperature is not None:
            body["temperature"] = self.config.temperature
        if self.config.reasoning_effort:
            body["reasoning_effort"] = self.config.reasoning_effort
        response = self.request(body, purpose=purpose)
        text = _choice_message(response).get("content")
        if not isinstance(text, str) or not text.strip():
            raise ProviderProtocolError(f"{purpose} provider returned no usable terminal text")
        return text.strip()


def _choice_message(response: Mapping[str, Any]) -> Mapping[str, Any]:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
        raise ProviderProtocolError("NVIDIA response missing choices[0]")
    message = choices[0].get("message")
    if not isinstance(message, Mapping):
        raise ProviderProtocolError("NVIDIA response missing assistant message")
    return message


class NVIDIAProviderResidentHandler:
    def __init__(self, client: NVIDIAProviderClient) -> None:
        self.client = client
        self.model_id = client.config.model_id
        self._messages: list[dict[str, Any]] = []
        self._history_sent = 0

    def provenance_snapshot(self) -> dict[str, Any]:
        return self.client.provenance_snapshot()

    def __call__(self, snapshot: Any) -> ModelDirective:
        history = snapshot.capability_history
        history_length = len(history)
        # P16 continuation: the per-segment history cursor, not round_index alone,
        # decides whether provider-side conversation state can be reused.
        if snapshot.round_index == 0 or history_length <= self._history_sent:
            # Round indices span budget-resumed segments; a history rewind starts
            # a new provider conversation even when round_index remains nonzero.
            self._messages = [
                {"role": "system", "content": _resident_system_instruction()},
                {"role": "user", "content": _snapshot_prompt(snapshot)},
            ]
            self._history_sent = history_length
        else:
            results = history[self._history_sent:]
            self._history_sent = history_length
            if not results:
                raise ProviderProtocolError("NVIDIA continuation has no new capability results")
            for result in results:
                if not result.call_id:
                    raise ProviderProtocolError("NVIDIA tool result is missing call_id")
                self._messages.append({
                    "role": "tool", "tool_call_id": result.call_id,
                    "content": _canonical_json(_result_payload(result)),
                })

        body: dict[str, Any] = {
            "model": self.client.config.model,
            "messages": _safe_json_value(self._messages),
            "tools": nvidia_tools(snapshot.capability_catalog),
            "tool_choice": "auto",
            "parallel_tool_calls": False,
            "max_tokens": self.client.config.max_output_tokens,
            "stream": False,
        }
        if self.client.config.temperature is not None:
            body["temperature"] = self.client.config.temperature
        if self.client.config.reasoning_effort:
            body["reasoning_effort"] = self.client.config.reasoning_effort

        response = self.client.request(body, purpose="resident")
        message = _choice_message(response)
        response_id = response.get("id")
        request_id = response_id if isinstance(response_id, str) else None
        provenance = ModelCallProvenance(provider="nvidia", model=self.client.config.model,
                                         request_id=request_id)
        usage = _usage(response, self.client.config.model)
        tool_calls = message.get("tool_calls")
        calls = []
        if isinstance(tool_calls, list):
            for item in tool_calls:
                if not isinstance(item, Mapping):
                    continue
                call_id = item.get("id")
                function = item.get("function")
                if not isinstance(call_id, str) or not call_id.strip():
                    raise ProviderProtocolError("NVIDIA tool call missing id")
                if not isinstance(function, Mapping):
                    raise ProviderProtocolError("NVIDIA tool call missing function")
                name = function.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise ProviderProtocolError("NVIDIA tool call missing function name")
                calls.append(CapabilityCall(name=name,
                                            arguments=_arguments(function.get("arguments", "{}")),
                                            call_id=call_id))
        if calls:
            self._messages.append(_safe_json_value(message))
            return ModelDirective(capability_calls=tuple(calls), usage=usage, provenance=provenance)
        text = message.get("content")
        if not isinstance(text, str):
            text = ""
        return _terminal_directive(text, usage=usage, provenance=provenance)


class NVIDIARoundSummaryHandler:
    def __init__(self, client: NVIDIAProviderClient) -> None:
        self.client = client
        self.model_id = client.config.model_id

    def provenance_snapshot(self) -> dict[str, Any]:
        return self.client.provenance_snapshot()

    def __call__(self, request: Any) -> str:
        model_input = request.as_model_input() if hasattr(request, "as_model_input") else _safe_json_value(request)
        purpose = ("dimension_summary" if hasattr(request, "granularity") and hasattr(request, "sources")
                   else "round_summary")
        return self.client.complete_text(
            system_instruction=_dimension_summary_system_instruction() if purpose == "dimension_summary"
            else _summary_system_instruction(),
            input_text=_canonical_json(model_input), purpose=purpose,
        )


def make_nvidia_provider_handlers(config: NVIDIAProviderConfig, *, transport=None, api_key=None):
    client = NVIDIAProviderClient(config, transport=transport, api_key=api_key)
    return NVIDIAProviderResidentHandler(client), NVIDIARoundSummaryHandler(client)


def list_nvidia_models(api_key: str | None = None, timeout: float = 20.0) -> list[str]:
    """Return model IDs advertised by NVIDIA's public model catalog."""
    from urllib.request import Request, urlopen
    key = api_key if api_key is not None else os.getenv("NVIDIA_API_KEY")
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = Request("https://integrate.api.nvidia.com/v1/models", headers=headers)
    try:
        with urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise ProviderTransportError(f"NVIDIA model catalog request failed: {type(exc).__name__}") from exc
    data = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(data, list):
        raise ProviderProtocolError("NVIDIA model catalog missing data array")
    return sorted({item["id"] for item in data if isinstance(item, Mapping)
                   and isinstance(item.get("id"), str)})
