"""Step-4 model judgment contract (optimisation plan §5 step 4).

The resident model decides contact-or-not from a deterministic brief
and answers with a typed verdict. These tests lock the contract: the
brief carries only store-backed numbers and pinned refs (nothing
model-generated), and a contact verdict always needs a draft message.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.refs import ObjectRef
from aios_core.proactive.judgment import (
    DimensionContactVerdict,
    build_dimension_change_brief,
    parse_dimension_contact_verdict,
)
from aios_core.proactive.rules import ProactiveUserRules
from aios_core.proactive.trigger import DimensionChangeSignal

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def _signal() -> DimensionChangeSignal:
    return DimensionChangeSignal(
        dimension_key="dim:health",
        dimension_name="健康",
        dimension_ref=ObjectRef(object_id="dimdef_health", revision=1),
        observed_count=6,
        baseline_mean=1.0,
        baseline_std=0.5,
        z_score=10.0,
        ratio=6.0,
        sensitivity=1.0,
        threshold_z=3.0,
        recent_window_days=1,
        baseline_window_days=28,
        baseline_days=28,
        recent_window_start=NOW - timedelta(days=1),
        recent_window_end=NOW,
        evidence_refs=(
            ObjectRef(object_id="mem_1", revision=1),
            ObjectRef(object_id="mem_2", revision=1),
        ),
    )


def test_brief_carries_only_store_backed_numbers():
    brief = build_dimension_change_brief(
        _signal(), rules=ProactiveUserRules()
    )
    assert "dim:health" in brief
    assert "6 new facts" in brief
    assert "mean 1.00" in brief
    assert "z-score: 10.00" in brief
    assert "mem_1@1" in brief
    assert "mem_2@1" in brief
    assert "23:00" in brief  # quiet hours from the user rules
    assert "contact=false" in brief  # doubt defaults to no contact


def test_verdict_contact_requires_draft():
    ok = DimensionContactVerdict(
        contact=True,
        reason="sustained spike",
        draft_message="过去一天新增 6 条健康记录，平时每天约 1 条，要不要看一下？",
        evidence_refs=(ObjectRef(object_id="mem_1", revision=1),),
    )
    assert ok.contact is True

    with pytest.raises(ValueError):
        DimensionContactVerdict(contact=True, reason="sustained spike")
    with pytest.raises(ValueError):
        DimensionContactVerdict(
            contact=True, reason="sustained spike", draft_message="   "
        )


def test_verdict_no_contact_needs_no_draft():
    verdict = DimensionContactVerdict(
        contact=False, reason="single-day blip, likely routine"
    )
    assert verdict.contact is False
    assert verdict.draft_message is None


def test_verdict_refs_must_pin_revisions():
    with pytest.raises(ValueError):
        DimensionContactVerdict(
            contact=False,
            reason="x",
            evidence_refs=(ObjectRef(object_id="mem_1", revision=None),),
        )


def test_parse_verdict_from_model_payload():
    verdict = parse_dimension_contact_verdict(
        {
            "contact": False,
            "reason": "not worth interrupting",
            "evidence_refs": [
                {"object_id": "mem_1", "revision": 1},
            ],
        }
    )
    assert verdict.contact is False
    with pytest.raises(ValueError):
        parse_dimension_contact_verdict({"contact": True, "reason": "x"})
    with pytest.raises(ValueError):
        parse_dimension_contact_verdict(
            {"contact": False, "reason": "x", "surprise_field": 1}
        )
