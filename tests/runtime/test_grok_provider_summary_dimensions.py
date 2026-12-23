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
