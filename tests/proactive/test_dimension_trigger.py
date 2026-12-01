"""Step-4 dimension-change trigger (optimisation plan §5 step 4).

The trigger is mechanical: a dimension's arrival rate (new
DimensionMembership facts per day) is compared against that
dimension's own history. The threshold is learned from the history
(mean + k·std, k scaled by sensitivity) and slides forward as history
accumulates. A signal only raises a Wake; the model judges contact
after dispatch, and the user rules gate delivery at Step-0.

Offline acceptance (this file): on a synthetic world with known
normal / anomalous splits, trigger recall on injected anomalies must
be 1.0 and the false-disturbance rate on normal traffic must be 0.0.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.contracts.enums import DimensionLifecycle
from aios_core.contracts.models import DimensionDefinition, DimensionMembership
from aios_core.contracts.refs import ObjectRef
from aios_core.proactive.rules import ProactiveUserRules
from aios_core.proactive.trigger import (
    DimensionChangeTriggerService,
    DimensionTriggerConfig,
)
from aios_core.storage import SQLiteWorldStore
from aios_core.wake.service import WakeBus

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
# Recent window is [NOW - 1d, NOW]; baseline is the 28 days before it.
BIRTH = NOW - timedelta(days=29)  # 2026-11-19 12:00 UTC

DIMENSIONS = ("dim:health", "dim:finance", "dim:imu", "dim:family")
NAMES = {
    "dim:health": "健康",
    "dim:finance": "财务",
    "dim:imu": "IMU",
    "dim:family": "家庭",
}

# Baseline daily counts (day index 0..27): health 1/day, finance 0/1
# alternating, imu 1/0 alternating, family 2/day.
BASELINE = {
    "dim:health": lambda d: 1,
    "dim:finance": lambda d: d % 2,
    "dim:imu": lambda d: 1 - d % 2,
    "dim:family": lambda d: 2,
}

# Recent-day counts used by the acceptance world: health 6 and imu 4
# are injected anomalies; finance 1 and family 3 are normal traffic.
RECENT_ANOMALOUS = {"dim:health": 6, "dim:finance": 1, "dim:imu": 4, "dim:family": 3}
RECENT_NORMAL = {"dim:health": 1, "dim:finance": 0, "dim:imu": 1, "dim:family": 2}


def _commit(store: SQLiteWorldStore, objects, *, key: str) -> None:
    store.commit(
        objects,
        OperationRequest(
            operation_name=f"test.proactive.trigger.{key}",
            expected_world_revision=store.current_world_revision(),
            reason="step 4 trigger fixture",
            idempotency_key=f"proactive-trigger-test-{key}",
            source_class=SourceClass.PLATFORM,
        ),
    )


def _build_dimension_world(
    tmp_path,
    *,
    baseline=BASELINE,
    recent=RECENT_ANOMALOUS,
    birth=BIRTH,
    lifecycles=None,
):
    """Commit dimension definitions + memberships over 28 baseline days
    plus one recent day. Baseline facts sit at 13:00 UTC on their day;
    recent facts at 06:00 UTC on the recent day (inside the window)."""
    store = SQLiteWorldStore(tmp_path / "world.db")
    lifecycles = lifecycles or {}
    dim_ids = {}
    pending: list = []
    for key in DIMENSIONS:
        did = new_object_id(ObjectType.DIMENSION_DEFINITION)
        dim_ids[key] = did
        pending.append(
            DimensionDefinition(
                object_id=did,
                subject_id="user_1",
                occurred=TemporalExtent.point(birth),
                learned_at=birth,
                recorded_at=birth,
                created_by="test.proactive",
                name=NAMES[key],
                description=f"{NAMES[key]} dimension",
                data_shape="observations",
                lifecycle=lifecycles.get(key, DimensionLifecycle.ACTIVE),
                metadata={"dimension_key": key},
            )
        )
    chunk = 0

    def _flush():
        nonlocal chunk
        if not pending:
            return
        _commit(store, pending, key=f"chunk-{chunk}")
        chunk += 1
        pending.clear()

    for day in range(28):
        at = (birth + timedelta(days=day)).replace(hour=13, minute=0)
        for key in DIMENSIONS:
            for _ in range(baseline[key](day)):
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
                        value=f"{key} day {day}",
                    )
                )
                pending.append(
                    DimensionMembership(
                        object_id=new_object_id(
                            ObjectType.DIMENSION_MEMBERSHIP
                        ),
                        subject_id="user_1",
                        occurred=TemporalExtent.point(at),
                        learned_at=at,
                        recorded_at=at,
                        created_by="test.proactive",
                        dimension_ref=ObjectRef(
                            object_id=dim_ids[key], revision=1
                        ),
                        member_ref=ObjectRef(
                            object_id=member_id, revision=1
                        ),
                    )
                )
        if len(pending) >= 100:
            _flush()
    recent_at = NOW - timedelta(hours=6)
    for key in DIMENSIONS:
        for _ in range(recent.get(key, 0)):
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
                    value=f"{key} recent",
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
                    dimension_ref=ObjectRef(
                        object_id=dim_ids[key], revision=1
                    ),
                    member_ref=ObjectRef(object_id=member_id, revision=1),
                )
            )
    _flush()
    return store, dim_ids


def _service(store: SQLiteWorldStore) -> DimensionChangeTriggerService:
    return DimensionChangeTriggerService(
        store=store,
        wake_bus=WakeBus(store=store, index=None, subject_id="user_1"),
        index=None,
        subject_id="user_1",
    )


# ---------------------------------------------------------------------------
# Offline acceptance: known normal / anomalous split
# ---------------------------------------------------------------------------


def test_trigger_detects_injected_anomalies_only(tmp_path):
    """Acceptance: recall 1.0 on injected anomalies, 0 false triggers."""
    store, _ids = _build_dimension_world(tmp_path)
    evaluation = _service(store).evaluate(now=NOW)

    signals = {s.dimension_key for s in evaluation.signals}
    assert signals == {"dim:health", "dim:imu"}
    by_key = {c.dimension_key: c for c in evaluation.checked}
    # health: mean 1.0, std floored 0.5, z = (6-1)/0.5 = 10.
    assert by_key["dim:health"].baseline_mean == 1.0
    assert by_key["dim:health"].baseline_std == 0.5
    assert by_key["dim:health"].z_score == 10.0
    assert by_key["dim:health"].triggered is True
    # imu: mean 0.5, std 0.5, z = (4-0.5)/0.5 = 7.
    assert by_key["dim:imu"].baseline_mean == 0.5
    assert by_key["dim:imu"].z_score == 7.0
    # finance: only 1 new fact, below the 2-fact minimum count.
    assert by_key["dim:finance"].triggered is False
    assert by_key["dim:finance"].reason == "below_min_count"
    # family: z = (3-2)/0.5 = 2.0, below the 3.0 bar.
    assert by_key["dim:family"].z_score == 2.0
    assert by_key["dim:family"].reason == "below_threshold"

    # Acceptance bars, stated plainly.
    injected = {"dim:health", "dim:imu"}
    detected = signals & injected
    assert len(detected) / len(injected) == 1.0  # recall
    normal = {"dim:finance", "dim:family"}
    assert len(signals & normal) / len(normal) == 0.0  # false disturbance


def test_no_trigger_on_pure_normal_traffic(tmp_path):
    store, _ids = _build_dimension_world(
        tmp_path, recent=RECENT_NORMAL
    )
    evaluation = _service(store).evaluate(now=NOW)
    assert evaluation.signals == ()
    assert all(not c.triggered for c in evaluation.checked)


def test_evaluate_is_read_only(tmp_path):
    store, _ids = _build_dimension_world(tmp_path)
    before = store.current_world_revision()
    _service(store).evaluate(now=NOW)
    assert store.current_world_revision() == before


# ---------------------------------------------------------------------------
# Threshold mechanics
# ---------------------------------------------------------------------------


def test_cold_start_dimension_never_triggers(tmp_path):
    """A dimension defined 3 days ago has no usable baseline."""
    store, _ids = _build_dimension_world(
        tmp_path, birth=NOW - timedelta(days=3)
    )
    evaluation = _service(store).evaluate(now=NOW)
    assert evaluation.signals == ()
    assert all(
        c.reason == "insufficient_baseline" for c in evaluation.checked
    )


def test_terminal_dimension_is_not_checked(tmp_path):
    store, _ids = _build_dimension_world(
        tmp_path,
        lifecycles={"dim:family": DimensionLifecycle.ARCHIVED},
    )
    evaluation = _service(store).evaluate(now=NOW)
    assert "dim:family" not in {
        c.dimension_key for c in evaluation.checked
    }
    assert {s.dimension_key for s in evaluation.signals} == {
        "dim:health",
        "dim:imu",
    }


def test_sensitivity_scales_the_threshold(tmp_path):
    # family recent 3: z = 2.0. Default bar 3.0 -> no trigger; with
    # sensitivity 2.0 the bar is 1.5 -> triggers.
    store, _ids = _build_dimension_world(tmp_path)
    evaluation = _service(store).evaluate(
        now=NOW,
        config=DimensionTriggerConfig(sensitivity={"dim:family": 2.0}),
    )
    assert "dim:family" in {s.dimension_key for s in evaluation.signals}

    # health recent 3: z = 4.0. Default bar 3.0 -> triggers; with
    # sensitivity 0.5 the bar is 6.0 -> no trigger.
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    store2, _ids2 = _build_dimension_world(
        second_dir,
        recent={"dim:health": 3, "dim:finance": 0, "dim:imu": 0, "dim:family": 0},
    )
    evaluation2 = _service(store2).evaluate(
        now=NOW,
        config=DimensionTriggerConfig(sensitivity={"dim:health": 0.5}),
    )
    assert "dim:health" not in {
        s.dimension_key for s in evaluation2.signals
    }
    by_key = {c.dimension_key: c for c in evaluation2.checked}
    assert by_key["dim:health"].threshold_z == 6.0
    assert by_key["dim:health"].reason == "below_threshold"


def test_single_new_fact_never_triggers(tmp_path):
    store, _ids = _build_dimension_world(
        tmp_path,
        recent={"dim:health": 1, "dim:finance": 0, "dim:imu": 0, "dim:family": 0},
    )
    evaluation = _service(store).evaluate(now=NOW)
    assert evaluation.signals == ()
    by_key = {c.dimension_key: c for c in evaluation.checked}
    assert by_key["dim:health"].reason == "below_min_count"


def test_blocked_dimension_suppressed_by_rules(tmp_path):
    store, _ids = _build_dimension_world(tmp_path)
    rules = ProactiveUserRules(
        enabled=True, blocked_dimensions=("dim:imu",)
    )
    evaluation = _service(store).evaluate(now=NOW, rules=rules)
    assert {s.dimension_key for s in evaluation.signals} == {"dim:health"}
    by_key = {c.dimension_key: c for c in evaluation.checked}
    assert by_key["dim:imu"].reason == "blocked_by_user_rules"


# ---------------------------------------------------------------------------
# Emit via the WakeBus: merge, cooldown, metadata
# ---------------------------------------------------------------------------


def test_emit_creates_interrupt_wake_with_signal_metadata(tmp_path):
    store, _ids = _build_dimension_world(tmp_path)
    service = _service(store)
    evaluation = service.evaluate(now=NOW)
    signal = next(
        s for s in evaluation.signals if s.dimension_key == "dim:health"
    )
    receipt = service.emit(signal, now=NOW)
    assert receipt.state == "new"
    assert receipt.merged is False

    bus = service.wake_bus
    wake = bus.current_wake(receipt.wake_id)
    assert wake.rule_id == "dimension_change:dim:health"
    assert wake.wake_source.value == "mechanical_change"
    assert bus.attention_class_for_wake(wake).value == "interrupt"
    assert wake.metadata["trigger_kind"] == "dimension_change"
    change = wake.metadata["dimension_change"]
    assert change["dimension_key"] == "dim:health"
    assert change["observed_count"] == 6
    assert change["z_score"] == 10.0
    # Evidence refs are pinned revisions of the recent memberships.
    assert len(wake.evidence_refs) == 1 + 6  # dimension ref + 6 memberships
    assert all(ref.revision == 1 for ref in wake.evidence_refs)


def test_emit_merges_same_day_and_cools_down(tmp_path):
    store, _ids = _build_dimension_world(tmp_path)
    service = _service(store)
    evaluation = service.evaluate(now=NOW)
    signal = next(
        s for s in evaluation.signals if s.dimension_key == "dim:health"
    )
    first = service.emit(signal, now=NOW)
    assert first.state == "new"
    assert first.merged is False

    # An exact retry of the same signal is idempotent, not a merge.
    retry = service.emit(signal, now=NOW)
    assert retry.wake_id == first.wake_id
    assert retry.merged is False
    assert retry.suppressed is False

    # A later hit in the same scope merges into the pending wake.
    merged = service.emit(signal, now=NOW + timedelta(hours=1))
    assert merged.merged is True
    assert merged.wake_id == first.wake_id

    # Complete the wake; a same-day re-emit is suppressed by cooldown.
    service.wake_bus.complete(
        first.wake_id,
        completed_at=NOW + timedelta(hours=1),
        termination_reason="test",
        model_rounds=0,
        delivery_allowed=False,
        step0_state="ok",
    )
    third = service.emit(signal, now=NOW + timedelta(hours=2))
    assert third.suppressed is True

    # Next day the same signal raises a fresh wake.
    fourth = service.emit(signal, now=NOW + timedelta(days=1, hours=2))
    assert fourth.suppressed is False
    assert fourth.merged is False
    assert fourth.wake_id != first.wake_id


def test_check_and_emit_roundtrip_is_json_safe(tmp_path):
    store, _ids = _build_dimension_world(tmp_path)
    run = _service(store).check_and_emit(now=NOW)
    assert {s.dimension_key for s in run.evaluation.signals} == {
        "dim:health",
        "dim:imu",
    }
    assert len(run.receipts) == 2
    assert all(r.state == "new" for r in run.receipts)
    # The status dict must survive JSON round-trip (DueWorkResult payload).
    assert json.loads(json.dumps(run.status_dict()))["signals"] == [
        "dim:health",
        "dim:imu",
    ]
