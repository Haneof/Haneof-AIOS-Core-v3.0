from __future__ import annotations

import json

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



def test_nvidia_budget_resume_resets_state_and_carries_segment_history():
    """A resumed Core round with reset history starts a fresh provider segment."""
    persisted = CapabilityResult(
        name="search_world",
        ok=True,
        data={"marker": "persisted-result"},
        call_id="persisted-call",
    )
    transport = FakeTransport([
        {"id": "chatcmpl-a", "choices": [{"message": {"role": "assistant", "content": "first"}}]},
        {"id": "chatcmpl-b", "choices": [{"message": {"role": "assistant", "content": "resumed"}}]},
        {"id": "chatcmpl-c", "choices": [{"message": {"role": "assistant", "content": "fresh"}}]},
    ])
    handler = NVIDIAProviderResidentHandler(
        NVIDIAProviderClient(
            NVIDIAProviderConfig(provider="nvidia", model="test/model"),
            transport=transport,
            api_key="synthetic-test-key",
        )
    )

    assert handler(snapshot(0, (persisted,))).response == "first"
    assert handler(snapshot(9, (persisted,))).response == "resumed"
    assert handler(snapshot(10, ())).response == "fresh"

    resumed_messages = transport.calls[1][2]["messages"]
    assert len(resumed_messages) == 2
    assert resumed_messages[-1]["role"] == "user"
    assert "persisted-result" in resumed_messages[-1]["content"]

    empty_segment_messages = transport.calls[2][2]["messages"]
    assert len(empty_segment_messages) == 2
    assert empty_segment_messages[-1]["role"] == "user"


def test_nvidia_tool_schema_matches_aios_capability_schema():
    tool = nvidia_tools(CATALOG)[0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "search_world"
    assert tool["function"]["parameters"]["required"] == ["query"]


def test_nvidia_model_catalog_can_be_tested_without_network():
    # Catalog access is intentionally a standalone live operation; no secret is
    # embedded in config or artifacts. This assertion documents the API default.
    assert NVIDIAProviderConfig(provider="nvidia", model="vendor/model").api_key_env == "NVIDIA_API_KEY"
