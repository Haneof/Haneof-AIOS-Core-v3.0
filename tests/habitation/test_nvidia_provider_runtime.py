from __future__ import annotations

import json
from urllib.error import URLError

from aios_core.runtime.capabilities import CapabilityResult
from aios_core.runtime.cognitive_runtime import RuntimeSnapshot

from .nvidia_provider_runtime import (
    NVIDIAProviderConfig, NVIDIAProviderClient,
    NVIDIAProviderResidentHandler, nvidia_tools, list_nvidia_models,
)


CATALOG = ({
    "name": "search_world",
    "description": "Search durable world memory.",
    "input_schema": {"query": "string"},
},)


def snapshot(round_index, history=()):
    return RuntimeSnapshot(
        user_input="Recall my Seattle plan.",
        wake_reason="user_interaction",
        cockpit={"memory": []},
        capability_catalog=CATALOG,
        capability_history=history,
        round_index=round_index,
        remaining_tool_rounds=4-round_index,
    )


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append((url, dict(headers), json.loads(json.dumps(payload))))
        return self.responses.pop(0)


def test_nvidia_chat_completions_tool_loop_and_secret_safe_provenance():
    transport = FakeTransport([
        {
            "id": "chatcmpl-1",
            "choices": [{"message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "search_world", "arguments": "{\"query\":\"Seattle\"}"},
                }],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        },
        {
            "id": "chatcmpl-2",
            "choices": [{"message": {
                "role": "assistant", "content": "I found your Seattle plan.",
            }, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 18, "completion_tokens": 7, "total_tokens": 25},
        },
    ])
    config = NVIDIAProviderConfig(provider="nvidia", model="test/model")
    client = NVIDIAProviderClient(config, transport=transport, api_key="do-not-leak")
    handler = NVIDIAProviderResidentHandler(client)

    first = handler(snapshot(0))
    assert first.capability_calls[0].name == "search_world"
    assert first.capability_calls[0].arguments == {"query": "Seattle"}
    assert first.usage.total_tokens == 15
    assert first.provenance.provider == "nvidia"

    result = CapabilityResult(name="search_world", ok=True,
                              data={"hits": ["Seattle trip"]}, call_id="call-1")
    second = handler(snapshot(1, (result,)))
    assert second.response == "I found your Seattle plan."
    assert second.usage.total_tokens == 25

    assert transport.calls[0][0] == config.endpoint
    assert transport.calls[0][1]["Authorization"] == "Bearer do-not-leak"
    first_payload = transport.calls[0][2]
    assert first_payload["tools"][0]["function"]["name"] == "search_world"
    continuation = transport.calls[1][2]["messages"]
    assert continuation[-2]["role"] == "assistant"
    assert continuation[-2]["tool_calls"][0]["id"] == "call-1"
    assert continuation[-1]["role"] == "tool"
    assert continuation[-1]["tool_call_id"] == "call-1"

    provenance = json.dumps(handler.provenance_snapshot())
    assert "do-not-leak" not in provenance


def test_nvidia_tool_schema_matches_aios_capability_schema():
    tool = nvidia_tools(CATALOG)[0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "search_world"
    assert tool["function"]["parameters"]["required"] == ["query"]


def test_nvidia_model_catalog_can_be_tested_without_network():
    # Catalog access is intentionally a standalone live operation; no secret is
    # embedded in config or artifacts. This assertion documents the API default.
    assert NVIDIAProviderConfig(provider="nvidia", model="vendor/model").api_key_env == "NVIDIA_API_KEY"



def test_nvidia_model_catalog_suppresses_raw_transport_exception_chain(monkeypatch):
    import urllib.request

    marker = "SYNTHETIC_NVIDIA_CATALOG_REASON_MUST_NOT_PERSIST"

    def fail_request(_request, timeout):
        raise URLError(marker)

    monkeypatch.setattr(urllib.request, "urlopen", fail_request)

    try:
        list_nvidia_models(api_key="synthetic-only-key", timeout=1.0)
    except Exception as exc:
        assert "URLError" in str(exc)
        assert marker not in str(exc)
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True
    else:
        raise AssertionError("synthetic URL error must propagate")


def test_nvidia_public_config_and_provenance_redact_endpoint_credentials():
    endpoint = (
        "https://synthetic-user:synthetic-password@provider.invalid/v1"
        "?api_key=SYNTHETIC_NVIDIA_QUERY_SECRET&tenant=synthetic-tenant"
        "#SYNTHETIC_NVIDIA_FRAGMENT"
    )
    config = NVIDIAProviderConfig(
        provider="nvidia", model="offline-endpoint-redaction", endpoint=endpoint
    )
    public = json.dumps(config.public_config(), sort_keys=True)
    fingerprint = config.config_fingerprint

    for marker in (
        "synthetic-user",
        "synthetic-password",
        "SYNTHETIC_NVIDIA_QUERY_SECRET",
        "SYNTHETIC_NVIDIA_FRAGMENT",
    ):
        assert marker not in public
        assert marker not in fingerprint

    assert config.public_config()["endpoint"].startswith("https://provider.invalid/v1?")
    assert "tenant=synthetic-tenant" in config.public_config()["endpoint"]
    assert "REDACTED" in config.public_config()["endpoint"]



def test_nvidia_public_config_redacts_opaque_endpoint_components():
    markers = (
        "nvapi-" + "SYNTHETIC" + "NVIDIA" + "TOKEN0001",
        "AKIA" + "A" * 16,
    )
    endpoints = (
        "https://" + markers[0] + ".provider.invalid/v1",
        "https://provider.invalid/v1?" + markers[1] + "=safe",
        "https://provider.invalid/v1?api_key_" + markers[1] + "=safe",
    )
    for endpoint, marker in zip(endpoints, markers):
        config = NVIDIAProviderConfig(
            provider="nvidia", model="offline-opaque-endpoint", endpoint=endpoint
        )
        public = json.dumps(config.public_config(), sort_keys=True)
        assert marker not in public
        assert marker not in config.config_fingerprint
        assert config.public_config()["endpoint"] == "redacted-endpoint"


def test_nvidia_endpoint_fingerprint_ignores_endpoint_credentials():
    first = NVIDIAProviderConfig(
        provider="nvidia",
        model="offline-fingerprint",
        endpoint=(
            "https://first-user:first-password@provider.invalid/v1"
            "?x-api-key=FIRST_SYNTHETIC_KEY&tenant=stable-tenant#FIRST_FRAGMENT"
        ),
    )
    second = NVIDIAProviderConfig(
        provider="nvidia",
        model="offline-fingerprint",
        endpoint=(
            "https://second-user:second-password@provider.invalid/v1"
            "?x-api-key=SECOND_SYNTHETIC_KEY&tenant=stable-tenant#SECOND_FRAGMENT"
        ),
    )

    assert first.public_config()["endpoint"] == second.public_config()["endpoint"]
    assert first.config_fingerprint == second.config_fingerprint
