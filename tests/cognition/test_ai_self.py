from datetime import datetime, timedelta, timezone
import pytest

from aios_core.cognition.ai_self import (
    AISelfMindTracker,
    PromiseStatus,
    SymbioticPosture,
)
from aios_core.contracts.models import ObjectRef
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 10, 19, 10, 0, tzinfo=timezone.utc)


def test_record_promise_and_active_liabilities(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    receipt = tracker.record_promise(
        description="明天早上7点提醒您空腹服药",
        due_time=NOW + timedelta(hours=21),
        committed_at=NOW,
    )

    assert receipt.revision == 1
    assert receipt.status == PromiseStatus.PROMISED
    assert "空腹服药" in receipt.description

    active = tracker.get_active_promises()
    assert len(active) == 1
    assert active[0].status == PromiseStatus.PROMISED
    assert active[0].red_line_offset_receipt == "DEBIT_LIABILITY"


def test_fulfill_promise_with_red_line_offset(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    p = tracker.record_promise(
        description="下午3点整理好项目周报",
        due_time=NOW + timedelta(hours=5),
        committed_at=NOW,
    )

    # Fulfill with red-line credit offset
    fulfilled = tracker.fulfill_promise(
        promise_id=p.promise_id,
        fulfilment_note="已于 14:50 提前交付周报",
        fulfilled_at=NOW + timedelta(hours=4, minutes=50),
    )

    assert fulfilled.revision == 2
    assert fulfilled.status == PromiseStatus.FULFILLED

    # Active liabilities cleared
    active = tracker.get_active_promises()
    assert len(active) == 0

    all_p = tracker.get_all_promises()
    assert len(all_p) == 1
    assert all_p[0].status == PromiseStatus.FULFILLED
    assert all_p[0].red_line_offset_receipt == "CREDIT_RED_LINE_OFFSET"


def test_cancel_promise_offset(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    p = tracker.record_promise(
        description="今晚预约羽毛球馆",
        committed_at=NOW,
    )

    cancelled = tracker.cancel_promise(
        promise_id=p.promise_id,
        cancellation_reason="用户临时出差，取消预订要求",
        cancelled_at=NOW + timedelta(hours=2),
    )

    assert cancelled.revision == 2
    assert cancelled.status == PromiseStatus.CANCELLED

    active = tracker.get_active_promises()
    assert len(active) == 0


def test_rapport_and_posture_evaluation(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    # Initial state: no promises
    initial_rapport = tracker.evaluate_rapport()
    assert initial_rapport.rapport_score == 0.5
    assert initial_rapport.current_posture == SymbioticPosture.OLD_FRIEND

    # Fulfill 3 promises sequentially
    for i in range(1, 4):
        rec = tracker.record_promise(
            description=f"承诺事项 {i}",
            committed_at=NOW + timedelta(hours=i),
        )
        tracker.fulfill_promise(
            promise_id=rec.promise_id,
            fulfilled_at=NOW + timedelta(hours=i, minutes=30),
        )

    high_rapport = tracker.evaluate_rapport()
    # 0.5 + 3 * 0.1 = 0.8 >= 0.75 -> COMRADE
    assert high_rapport.rapport_score >= 0.75
    assert high_rapport.current_posture == SymbioticPosture.COMRADE
    assert "平等战友" in high_rapport.summary

    # Export mind summary for ModelContextBundle
    summary = tracker.get_mind_summary()
    assert summary["posture"] == SymbioticPosture.COMRADE.value
    assert summary["rapport_score"] >= 0.75
    assert len(summary["ethical_invariants"]) == 4
    assert "铁律二" in summary["ethical_invariants"][1]


def test_tracker_construction_bootstraps_ai_self_dimensions_without_a_promise(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")

    tracker = AISelfMindTracker(store=store)
    summary = tracker.get_mind_summary()

    assert summary["ai_self_subject"] == "ai_agent_self"
    for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth"):
        payload = store.get_payload(key)
        assert payload["subject_id"] == "ai_agent_self"
        assert payload["metadata"]["dimension_key"] == key


def test_tracker_construction_repairs_a_partially_bootstrapped_ai_world(tmp_path):
    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.models import DimensionDefinition
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent

    store = SQLiteWorldStore(tmp_path / "world.db")
    now = NOW
    only_promises = DimensionDefinition(
        object_id="dim:ai_promises_ledger",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:partial_ai_self_bootstrap",
        name="AI承诺负债与兑现账本",
        description="partial bootstrap fixture",
        data_shape="text",
        metadata={"dimension_key": "dim:ai_promises_ledger"},
    )
    store.commit(
        [only_promises],
        OperationRequest(
            operation_name="test.seed_partial_ai_self_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed one of two mandatory AI-self dimensions",
            idempotency_key="test:partial-ai-self-world",
            source_class=SourceClass.MAINTENANCE,
        ),
    )

    # Construction must discover the missing rapport axis instead of assuming
    # that the presence of the promises ledger means bootstrap is complete.
    tracker = AISelfMindTracker(store=store)
    assert store.get_payload("dim:ai_promises_ledger")["revision"] == 1
    rapport = store.get_payload("dim:ai_rapport_depth")
    assert rapport["subject_id"] == "ai_agent_self"
    assert rapport["metadata"]["dimension_key"] == "dim:ai_rapport_depth"
    assert tracker.get_mind_summary()["ai_self_subject"] == "ai_agent_self"


def test_seed_dimensions_carry_dimension_key_and_repair_existing_worlds(tmp_path):
    """FIX-DIMENSION-SEED-NOT-VISIBLE.

    `_world_map_context` indexes DIMENSION_DEFINITION objects by
    `metadata["dimension_key"]` and drops any definition without one, so a seed
    dimension stored with empty metadata is invisible to the resident model: the
    WORLD MAP shows only observation-derived channel dimensions. Fresh worlds must
    carry the key at creation, and worlds bootstrapped before the fix must be
    repaired in place instead of staying broken forever.
    """
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.enums import SourceClass, MaintenanceClass

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    tracker._ensure_ai_dimensions()

    for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth"):
        payload = store.get_payload(key)
        assert payload["metadata"]["dimension_key"] == key

    # Simulate a world bootstrapped by the old code: strip the key back out.
    legacy = {
        key: store.get_payload(key) for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth")
    }
    from aios_core.contracts.models import DimensionDefinition

    for key, payload in legacy.items():
        store.commit(
            [
                DimensionDefinition.model_validate(
                    {**payload, "metadata": {}, "revision": int(payload["revision"]) + 1}
                )
            ],
            OperationRequest(
                operation_name="test.strip_dimension_key",
                arguments={"dimension_key": key},
                expected_world_revision=store.current_world_revision(),
                reason="regression: simulate legacy empty metadata",
                idempotency_key=f"strip:{key}",
                source_class=SourceClass.MAINTENANCE,
                maintenance_class=MaintenanceClass.INDEX_META,
            ),
        )
        assert not store.get_payload(key)["metadata"].get("dimension_key")

    tracker._ensure_ai_dimensions()
    for key in legacy:
        assert store.get_payload(key)["metadata"]["dimension_key"] == key


def test_mind_summary_respects_historical_knowledge_cutoff(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    promise = tracker.record_promise(
        description="为后续工程班次补做记忆链路验证。",
        committed_at=NOW + timedelta(hours=2),
    )

    before_promise = tracker.get_mind_summary(as_of=NOW + timedelta(hours=1))
    assert before_promise["outstanding_promises"] == []
    assert before_promise["rapport_score"] == 0.5

    during_promise = tracker.get_mind_summary(as_of=NOW + timedelta(hours=3))
    assert [item["promise_id"] for item in during_promise["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert during_promise["rapport_score"] == 0.45

    tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="验证已经完成。",
        fulfilled_at=NOW + timedelta(hours=4),
    )

    before_fulfilment = tracker.get_mind_summary(as_of=NOW + timedelta(hours=3, minutes=30))
    assert [item["promise_id"] for item in before_fulfilment["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert before_fulfilment["rapport_score"] == 0.45

    after_fulfilment = tracker.get_mind_summary(as_of=NOW + timedelta(hours=5))
    assert after_fulfilment["outstanding_promises"] == []
    assert after_fulfilment["rapport_score"] == 0.6
