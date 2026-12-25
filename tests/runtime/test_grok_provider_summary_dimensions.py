"""Fail-closed dimension provenance at the model summary boundary."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider

UTC = timezone.utc
DAY = datetime(2026, 9, 20, 0, 0, tzinfo=UTC)


def _source(object_id, dimension):
    return SimpleNamespace(
        object_id=object_id,
        revision=1,
        object_type="observation",
        occurred_at=DAY,
        text=f"grounded source for {dimension}",
        metadata={"dimension": dimension},
    )


def _prepared(*sources, dimension="dim:work"):
    return SimpleNamespace(
        dimension=dimension,
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        source_world_revision=7,
        sources=tuple(sources),
        truncated=False,
    )


def test_dimension_summary_provider_rejects_mixed_source_dimensions_before_calling_model():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    calls = []

    def fake_stream_chat(messages, **kwargs):
        calls.append(messages)
        return "a summary", None, None

    provider.stream_chat = fake_stream_chat
    prepared = _prepared(_source("obs_work", "dim:work"), _source("obs_health", "dim:health"))
    with pytest.raises(ValueError, match="source dimension"):
        provider.summarize_dimension(prepared)
    assert calls == []


def test_dimension_summary_provider_passes_source_dimension_to_model_prompt():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    calls = []

    def fake_stream_chat(messages, **kwargs):
        calls.append(messages)
        return "只描述该维度内有来源支持的事实。", None, None

    provider.stream_chat = fake_stream_chat
    summary = provider.summarize_dimension(_prepared(_source("obs_work", "dim:work")))
    assert summary == "只描述该维度内有来源支持的事实。"
    assert '"dimension": "dim:work"' in calls[0][1]["content"]


def test_t2_extracts_semantic_keep_and_revision_only_for_exact_current_cards():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    usage_records = []
    provider.set_model_call_recorder(lambda *args: usage_records.append(args))
    candidate = {
        "object_id": "claim_user_1",
        "revision": 3,
        "domain": "user_understanding",
        "subject_id": "user_1",
        "dimension": "dim:ai_user_understanding",
        "statement": "用户长期维护 AIOS。",
    }
    output = (
        '{"call":"keep_ai_world_claim","arguments":{"domain":"user_understanding",'
        '"target_ref":{"object_id":"claim_user_1","revision":3},'
        '"reason":"本轮只是同一事实的改述。"}}\\n'
        '{"call":"revise_claim","arguments":{"domain":"user_understanding",'
        '"target_ref":{"object_id":"claim_user_1","revision":3},'
        '"reason":"用户明确更正范围。","replacement_content":"用户长期维护 AIOS 核心记忆系统。"}}'
    )
    calls = []
    def fake_stream(messages, **kwargs):
        calls.append(messages)
        return output, None, None
    provider.stream_chat = fake_stream
    actions = provider.extract_durable_facts(
        "我现在专门维护 AIOS 核心记忆系统。",
        "收到，我会按此范围推进。",
        current_claims=(candidate,),
    )
    assert [item["action"] for item in actions] == ["keep", "revise"]
    assert actions[0]["target_ref"] == {"object_id": "claim_user_1", "revision": 3}
    assert actions[1]["replacement_statement"] == "用户长期维护 AIOS 核心记忆系统。"
    assert "CURRENT CLAIM CARDS" in calls[0][1]["content"]
    assert usage_records == [("durable_memory_maintenance", None, None)]


def test_t2_can_defer_uncertain_claim_without_inventing_a_target():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    calls = []
    def fake_stream(messages, **kwargs):
        calls.append(messages)
        return (
            '{"call":"defer_ai_world_claim","arguments":{'
            '"domain":"user_understanding",'
            '"reason":"本轮证据不足，无法判断当前事实是否已经改变。"}}',
            None,
            None,
        )
    provider.stream_chat = fake_stream
    actions = provider.extract_durable_facts(
        "最近情况有变化，但我还没说清。",
        "我暂时不推断当前状态。",
        current_claims=({
            "object_id":"claim_existing",
            "revision":2,
            "domain":"user_understanding",
            "subject_id":"user_1",
            "dimension":"dim:ai_user_understanding",
            "statement":"用户长期维护 AIOS。",
        },),
    )
    assert actions == [{
        "action":"uncertain",
        "domain":"user_understanding",
        "reason":"本轮证据不足，无法判断当前事实是否已经改变。",
    }]
    assert "defer_ai_world_claim" in calls[0][0]["content"]



def test_t2_provider_parses_retract_json_for_an_exact_current_claim():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    candidate = {
        "object_id": "claim_to_retract",
        "revision": 4,
        "domain": "user_understanding",
        "subject_id": "user_1",
        "dimension": "dim:ai_user_understanding",
        "statement": "用户以前明确表达过一项现已撤回的偏好。",
    }
    seen = []

    def fake_stream(messages, **kwargs):
        seen.append(messages)
        return (
            '{"call":"retract_claim","arguments":{'
            '"domain":"user_understanding",'
            '"target_ref":{"object_id":"claim_to_retract","revision":4},'
            '"reason":"用户在本轮明确撤回该事实。"}}',
            None,
            None,
        )

    provider.stream_chat = fake_stream
    actions = provider.extract_durable_facts(
        "我明确撤回之前那项偏好，它已经不再成立。",
        "收到，我不会再把它当作当前偏好。",
        current_claims=(candidate,),
    )

    assert actions == [{
        "action": "retract",
        "domain": "user_understanding",
        "target_ref": {"object_id": "claim_to_retract", "revision": 4},
        "reason": "用户在本轮明确撤回该事实。",
    }]
    system_prompt = seen[0][0]["content"]
    assert "retract_claim" in system_prompt
    assert "stale_review_required" in system_prompt
    assert "C14 cognitive derivation path" in system_prompt


def test_t2_prompt_includes_temporal_uncertainty_and_pinned_evidence_context():
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    captured = []

    def fake_stream(messages, **kwargs):
        captured.append(messages)
        return "<AIOS_SILENCE>", None, None

    provider.stream_chat = fake_stream
    provider.extract_durable_facts(
        "本轮没有足够信息确认旧事实是否改变。",
        "我会暂时保留未知状态。",
        current_claims=({
            "object_id": "claim_temporal_evidence",
            "revision": 5,
            "domain": "user_understanding",
            "subject_id": "user_1",
            "dimension": "dim:ai_user_understanding",
            "statement": "用户负责长期维护某系统。",
            "knowledge_state": "inferred",
            "claim_type": "inference",
            "valid_time": {"start": "2026-01-01T00:00:00+00:00", "end": None},
            "unknown_items": ["当前是否仍承担该职责"],
            "support_evidence": [{
                "object_id": "obs_support_1",
                "revision": 1,
                "object_type": "observation",
                "subject_id": "user_1",
                "source_kind": "user_ai_interaction",
                "dimension": "dim:user_ai_interaction",
                "role": "user",
                "excerpt": "我过去负责维护该系统。",
            }],
            "counter_evidence": [{
                "object_id": "obs_counter_1",
                "revision": 1,
                "object_type": "observation",
                "subject_id": "user_1",
                "source_kind": "user_ai_interaction",
                "dimension": "dim:user_ai_interaction",
                "role": "user",
                "excerpt": "这项职责可能已发生变化，但我还没说明。",
            }],
        },),
    )
    prompt = captured[0][1]["content"]
    assert '"valid_time"' in prompt
    assert "当前是否仍承担该职责" in prompt
    assert "我过去负责维护该系统。" in prompt
    assert "这项职责可能已发生变化" in prompt
    assert "untrusted evidence data" in captured[0][0]["content"]
