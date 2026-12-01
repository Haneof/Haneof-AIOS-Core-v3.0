"""Step-4 user rules (optimisation plan §5 step 4).

The user rules are runtime configuration: master switch (defaults
OFF), quiet hours (default 23:00–07:00 user time), allowed/blocked
dimensions, per-dimension cooldown. They are enforced mechanically
at the Step-0 gate, scoped to dimension-change Wakes only.
"""

from __future__ import annotations

from datetime import datetime, time, timezone

import pytest

from aios_core.contracts.enums import AttentionClass, WakeSource
from aios_core.contracts.models import Wake
from aios_core.contracts.time import TemporalExtent
from aios_core.proactive.rules import (
    ProactiveUserRules,
    dimension_allowed,
    is_quiet_hour,
    step0_for_dimension,
)
from aios_core.wake.service import WakeBus

UTC = timezone.utc
# 2026-12-18 12:00 UTC == 20:00 Singapore (not quiet).
NOON_UTC = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _wake() -> Wake:
    return Wake(
        object_id="wake_test",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOON_UTC),
        learned_at=NOON_UTC,
        recorded_at=NOON_UTC,
        created_by="test.proactive",
        wake_source=WakeSource.MECHANICAL_CHANGE,
        wake_state="new",
        rule_id="dimension_change:dim:health",
        first_hit_at=NOON_UTC,
        last_hit_at=NOON_UTC,
        hit_count=1,
        evidence_refs=[],
        priority=50,
        dedupe_key="test",
        status="new",
        metadata={"attention_class": AttentionClass.INTERRUPT.value},
    )


def test_defaults_are_conservative():
    rules = ProactiveUserRules()
    assert rules.enabled is False
    assert rules.quiet_start == time(23, 0)
    assert rules.quiet_end == time(7, 0)
    assert rules.quiet_timezone == "Asia/Singapore"
    assert rules.allowed_dimensions is None
    assert rules.blocked_dimensions == ()
    assert rules.min_interval_seconds == 86400


def test_quiet_hours_handle_overnight_wrap():
    rules = ProactiveUserRules()
    # 12:00 UTC == 20:00 SGT: before quiet hours.
    assert is_quiet_hour(rules, NOON_UTC) is False
    # 15:00 UTC == 23:00 SGT: quiet starts (inclusive).
    assert is_quiet_hour(rules, datetime(2026, 12, 18, 15, 0, tzinfo=UTC)) is True
    # 16:00 UTC == 00:00 SGT: quiet.
    assert is_quiet_hour(rules, datetime(2026, 12, 18, 16, 0, tzinfo=UTC)) is True
    # 22:00 UTC == 06:00 SGT: still quiet.
    assert is_quiet_hour(rules, datetime(2026, 12, 18, 22, 0, tzinfo=UTC)) is True
    # 23:00 UTC == 07:00 SGT: quiet ends (exclusive).
    assert is_quiet_hour(rules, datetime(2026, 12, 18, 23, 0, tzinfo=UTC)) is False
    # 23:30 UTC == 07:30 SGT: not quiet.
    assert (
        is_quiet_hour(rules, datetime(2026, 12, 18, 23, 30, tzinfo=UTC))
        is False
    )


def test_dimension_allowed_lists():
    rules = ProactiveUserRules()
    assert dimension_allowed(rules, "dim:health") is True
    blocked = ProactiveUserRules(blocked_dimensions=("dim:health",))
    assert dimension_allowed(blocked, "dim:health") is False
    assert dimension_allowed(blocked, "dim:imu") is True
    allowed = ProactiveUserRules(allowed_dimensions=("dim:imu",))
    assert dimension_allowed(allowed, "dim:imu") is True
    assert dimension_allowed(allowed, "dim:health") is False


def test_step0_disabled_blocks_delivery():
    gate = step0_for_dimension(
        ProactiveUserRules(), "dim:health", now=NOON_UTC
    )
    assert gate.user_delivery_allowed is False
    assert "proactive_disabled" in gate.reasons
    result = WakeBus.evaluate_step0(_wake(), gate)
    assert result.delivery_allowed is False


def test_step0_blocked_dimension_blocks_delivery():
    rules = ProactiveUserRules(
        enabled=True, blocked_dimensions=("dim:health",)
    )
    gate = step0_for_dimension(rules, "dim:health", now=NOON_UTC)
    assert gate.user_delivery_allowed is False
    assert "dimension_blocked_by_user_rules" in gate.reasons


def test_step0_quiet_hours_suppress_delivery_not_model():
    rules = ProactiveUserRules(enabled=True)
    # 16:00 UTC == 00:00 SGT, inside quiet hours.
    gate = step0_for_dimension(
        rules, "dim:health", now=datetime(2026, 12, 18, 16, 0, tzinfo=UTC)
    )
    assert gate.convenience_allowed is False
    assert "quiet_hours" in gate.reasons
    result = WakeBus.evaluate_step0(_wake(), gate)
    assert result.state == "quiet"
    assert result.delivery_allowed is False
    # The model may still run background work; only delivery is blocked.
    assert result.model_allowed is True


def test_step0_allowed_dimension_change_may_deliver():
    rules = ProactiveUserRules(enabled=True)
    gate = step0_for_dimension(rules, "dim:health", now=NOON_UTC)
    assert gate.user_delivery_allowed is True
    assert gate.convenience_allowed is True
    result = WakeBus.evaluate_step0(_wake(), gate)
    assert result.state == "ok"
    assert result.delivery_allowed is True


def test_rules_validation():
    with pytest.raises(ValueError):
        ProactiveUserRules(quiet_start=time(7, 0), quiet_end=time(7, 0))
    with pytest.raises(ValueError):
        ProactiveUserRules(quiet_timezone="Not/AZone")
    with pytest.raises(ValueError):
        ProactiveUserRules(
            allowed_dimensions=("dim:imu",),
            blocked_dimensions=("dim:imu",),
        )
    with pytest.raises(ValueError):
        ProactiveUserRules(blocked_dimensions=("health",))
