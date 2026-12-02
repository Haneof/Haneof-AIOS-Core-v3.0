"""Step-4 headless wiring (optimisation plan §5 step 4).

`HeadlessCore.process_due_work` runs the dimension-trigger check
before dispatch when the proactive feature is enabled, and passes a
Step-0 provider to the dispatch loop so user rules gate delivery for
dimension-change Wakes only. Everything else keeps its default gate.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.contracts.enums import (
    AttentionClass,
    DimensionLifecycle,
    WakeSource,
)
from aios_core.contracts.models import DimensionDefinition, DimensionMembership
from aios_core.contracts.refs import ObjectRef
from aios_core.headless import HeadlessConfig, HeadlessCore
from aios_core.proactive.rules import ProactiveUserRules
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.storage import SQLiteWorldStore
from aios_core.wake.service import WakeSignalRequest

UTC = timezone.utc
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)  # 20:00 SGT, not quiet
BIRTH = NOW - timedelta(days=29)


class CountingHandler:
    def __init__(self, response: str = "ok") -> None:
        self.calls = 0
        self.response = response

    def __call__(self, _snapshot):
        self.calls += 1
        return ModelDirective(response=self.response)


def _build_world(tmp_path):
    """Two dimensions: health 1/day + 6 on the recent day (triggers),
    finance 0/day + 0 (does not)."""
    store = SQLiteWorldStore(tmp_path / "world.db")
    dim_ids = {}
    pending: list = []
    for key, name in (("dim:health", "健康"), ("dim:finance", "财务")):
        did = new_object_id(ObjectType.DIMENSION_DEFINITION)
        dim_ids[key] = did
        pending.append(
            DimensionDefinition(
                object_id=did,
                subject_id="user_1",
                occurred=TemporalExtent.point(BIRTH),
                learned_at=BIRTH,
                recorded_at=BIRTH,
                created_by="test.proactive",
                name=name,
                description=f"{name} dimension",
                data_shape="observations",
                lifecycle=DimensionLifecycle.ACTIVE,
                metadata={"dimension_key": key},
            )
        )
    for day in range(28):
        at = (BIRTH + timedelta(days=day)).replace(hour=13, minute=0)
        member_id = new_object_id(ObjectType.OBSERVATION)
        pending.append(
            Observation(
                object_id=member_id,
                subject_id="user_1",
                occurred=TemporalExtent.point(at),
                learned_at=at,
                recorded_at=at,
                created_by="test.proactive",
                source_kind="conversation",
                modality="text",
                value=f"dim:health day {day}",
            )
        )
        pending.append(
            DimensionMembership(
                object_id=new_object_id(ObjectType.DIMENSION_MEMBERSHIP),
                subject_id="user_1",
                occurred=TemporalExtent.point(at),
                learned_at=at,
                recorded_at=at,
                created_by="test.proactive",
                dimension_ref=ObjectRef(object_id=dim_ids["dim:health"], revision=1),
                member_ref=ObjectRef(object_id=member_id, revision=1),
            )
        )
    recent_at = NOW - timedelta(hours=6)
    for _ in range(6):
        member_id = new_object_id(ObjectType.OBSERVATION)
        pending.append(
            Observation(
                object_id=member_id,
                subject_id="user_1",
                occurred=TemporalExtent.point(recent_at),
                learned_at=recent_at,
                recorded_at=recent_at,
                created_by="test.proactive",
                source_kind="conversation",
                modality="text",
                value="dim:health recent",
            )
        )
        pending.append(
            DimensionMembership(
                object_id=new_object_id(ObjectType.DIMENSION_MEMBERSHIP),
                subject_id="user_1",
                occurred=TemporalExtent.point(recent_at),
                learned_at=recent_at,
                recorded_at=recent_at,
                created_by="test.proactive",
                dimension_ref=ObjectRef(object_id=dim_ids["dim:health"], revision=1),
                member_ref=ObjectRef(object_id=member_id, revision=1),
            )
        )
    store.commit(
        pending,
        OperationRequest(
            operation_name="test.proactive.wiring",
            expected_world_revision=store.current_world_revision(),
            reason="step 4 headless wiring fixture",
            idempotency_key="proactive-wiring-test",
            source_class=SourceClass.PLATFORM,
        ),
    )
    return store


def _config(tmp_path, **overrides):
    kwargs = {
        "world_path": tmp_path / "world.db",
        "index_path": tmp_path / "index.sqlite",
        "vector_index_enabled": False,
    }
    kwargs.update(overrides)
    return HeadlessConfig(**kwargs)


def _due_kwargs():
    return {
        "now": NOW,
        "max_wakes": 2,
        "include_periodic_review": False,
        "include_dimension_summaries": False,
    }


def test_headless_proactive_defaults_off(tmp_path):
    _build_world(tmp_path)
    core = HeadlessCore(
        config=_config(tmp_path), model_handler=CountingHandler()
    )
    assert core.config.proactive_enabled is False
    with core.start():
        status = core.status()
        assert status["proactive_enabled"] is False
        assert status["proactive_pending_dimension_wakes"] == 0


def test_process_due_work_skips_trigger_when_disabled(tmp_path):
    _build_world(tmp_path)
    handler = CountingHandler()
    core = HeadlessCore(config=_config(tmp_path), model_handler=handler)
    with core.start():
        due = core.process_due_work(**_due_kwargs())
        assert due.dimension_trigger == {
            "skipped": True,
            "reason": "proactive_disabled",
        }
        assert due.wakes == ()
        assert handler.calls == 0


def test_trigger_check_and_dispatch_when_enabled(tmp_path):
    _build_world(tmp_path)
    handler = CountingHandler()
    core = HeadlessCore(
        config=_config(
            tmp_path,
            proactive_enabled=True,
            proactive_rules=ProactiveUserRules(enabled=True),
        ),
        model_handler=handler,
    )
    with core.start():
        due = core.process_due_work(**_due_kwargs())
        assert due.dimension_trigger["signals"] == ["dim:health"]
        assert len(due.wakes) == 1
        result = due.wakes[0]
        assert core.runtime is not None
        wake = core.runtime.wake_bus.current_wake(result.wake.wake_id)
        assert wake.rule_id == "dimension_change:dim:health"
        assert result.wake.state == "completed"
        assert result.step0.delivery_allowed is True
        assert result.delivery_suppressed is False
        assert handler.calls == 1
        # The dispatched wake is gone from the pending count.
        assert core.status()["proactive_pending_dimension_wakes"] == 0


def test_quiet_hours_suppress_delivery_but_run_the_model(tmp_path):
    _build_world(tmp_path)
    handler = CountingHandler()
    rules = ProactiveUserRules(
        enabled=True,
        quiet_start=time(19, 0),
        quiet_end=time(21, 0),
    )
    core = HeadlessCore(
        config=_config(
            tmp_path, proactive_enabled=True, proactive_rules=rules
        ),
        model_handler=handler,
    )
    with core.start():
        due = core.process_due_work(**_due_kwargs())
        assert due.dimension_trigger["signals"] == ["dim:health"]
        assert len(due.wakes) == 1
        result = due.wakes[0]
        assert result.step0.state == "quiet"
        assert result.step0.delivery_allowed is False
        assert result.delivery_suppressed is True
        # The model still ran (background work); only delivery is blocked.
        assert handler.calls == 1


def test_trigger_emits_without_dispatch_when_max_wakes_zero(tmp_path):
    _build_world(tmp_path)
    core = HeadlessCore(
        config=_config(
            tmp_path,
            proactive_enabled=True,
            proactive_rules=ProactiveUserRules(enabled=True),
        ),
        model_handler=CountingHandler(),
    )
    with core.start():
        due = core.process_due_work(
            now=NOW,
            max_wakes=0,
            include_periodic_review=False,
            include_dimension_summaries=False,
        )
        assert due.dimension_trigger["signals"] == ["dim:health"]
        assert due.wakes == ()
        assert core.status()["proactive_pending_dimension_wakes"] == 1


def test_non_dimension_wake_keeps_default_gate(tmp_path):
    _build_world(tmp_path)
    handler = CountingHandler()
    rules = ProactiveUserRules(
        enabled=True,
        quiet_start=time(19, 0),
        quiet_end=time(21, 0),
    )
    core = HeadlessCore(
        config=_config(
            tmp_path, proactive_enabled=True, proactive_rules=rules
        ),
        model_handler=handler,
    )
    with core.start():
        assert core.runtime is not None
        # An INTERRUPT wake from another source: immediately dispatchable,
        # and its default Step-0 gate allows delivery. MECHANICAL_CHANGE
        # defaults to BACKGROUND (bundled, never delivered), so the class
        # is set explicitly here.
        core.runtime.wake_bus.emit(
            WakeSignalRequest(
                wake_source=WakeSource.MECHANICAL_CHANGE,
                rule_id="other",
                observed_at=NOW,
                priority=50,
                dedupe_key="other",
                attention_class=AttentionClass.INTERRUPT,
            )
        )
        due = core.process_due_work(**_due_kwargs())
        assert due.dimension_trigger["signals"] == ["dim:health"]
        assert core.runtime is not None
        by_rule = {
            core.runtime.wake_bus.current_wake(r.wake.wake_id).rule_id: r
            for r in due.wakes
        }
        # Dimension wake (priority 95) dispatches first, its gate is
        # the quiet-hours gate.
        assert by_rule["dimension_change:dim:health"].step0.delivery_allowed is False
        # The plain wake keeps the default Step-0 gate (delivery allowed).
        assert by_rule["other"].step0.delivery_allowed is True
        assert handler.calls == 2
