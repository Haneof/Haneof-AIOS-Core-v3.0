"""Step-4 outbound channel (optimisation plan §5 step 4).

The channel is a pluggable transport for already-approved proactive
messages. The default is a no-op channel (delivers nothing); the
in-memory channel captures messages for tests. Which real transport
to use in production is a deployment decision, not made here.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aios_core.proactive.channel import (
    InMemoryProactiveChannel,
    NoOpProactiveChannel,
    ProactiveMessage,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def _message() -> ProactiveMessage:
    return ProactiveMessage(
        dimension_key="dim:health",
        subject="健康维度有新变化",
        body="过去 24 小时新增 6 条健康记录，平时每天约 1 条。",
        verdict_reason="change is large and sustained",
        triggered_at=NOW,
    )


def test_noop_channel_delivers_nothing():
    channel = NoOpProactiveChannel()
    assert channel.name == "noop"
    receipt = channel.send(_message())
    assert receipt.channel == "noop"
    assert receipt.status == "dropped_noop"
    assert receipt.message_id == _message().stable_id()


def test_in_memory_channel_captures_messages():
    channel = InMemoryProactiveChannel()
    assert channel.name == "in_memory"
    receipt = channel.send(_message())
    assert receipt.status == "captured"
    assert len(channel.sent) == 1
    assert channel.sent[0].dimension_key == "dim:health"
    channel.send(_message())
    assert len(channel.sent) == 2


def test_message_stable_id_is_deterministic():
    assert _message().stable_id() == _message().stable_id()
    changed = _message().model_copy(update={"body": "different body"})
    assert changed.stable_id() != _message().stable_id()


def test_message_validation():
    with pytest.raises(ValueError):
        ProactiveMessage(
            dimension_key="health",
            subject="x",
            body="y",
            verdict_reason="z",
            triggered_at=NOW,
        )
    with pytest.raises(ValueError):
        ProactiveMessage(
            dimension_key="dim:health",
            subject="x",
            body="y",
            verdict_reason="z",
            triggered_at=NOW.replace(tzinfo=None),
        )
