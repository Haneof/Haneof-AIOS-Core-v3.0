from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning import GarbageReviewService
from aios_core.contracts.enums import AttentionClass, ObjectType, SourceClass, WakeSource
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.errors import AIOSProtocolError
from aios_core.ingest import RealityRecord, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.wake import (
    AttentionSchedulingPolicy,
    AttentionWatchRequest,
    Step0GateInput,
    WakeSignalRequest,
)
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 9, 21, 12, 0, tzinfo=timezone.utc)


def _world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def test_resident_creates_attention_watch_and_new_reality_fact_wakes_it(tmp_path):
    store, index = _world(tmp_path)

    def model(snapshot):
        if snapshot.wake_reason == "user_interaction":
            history = snapshot.capability_history
            if not history:
                current_ref = snapshot.cockpit["task_context"][
                    "current_user_observation_ref"
                ]
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="create_attention_watch",
                            arguments={
                                "title": "关注明显心率变化",
                                "dimensions": ["dim:heart_rate"],
                                "reason_refs": [current_ref],
                                "source_kind": "heart_rate",
                                "modality": "numeric_change",
                                "numeric": {
                                    "operator": "gte",
                                    "threshold": 100,
                                    "path": ["current"],
                                },
                                "priority": 70,
                                "cooldown_seconds": 300,
                            },
                        ),
                    )
                )
            created = history[-1]
            assert created.ok is True
            assert created.data["state"] == "waiting_evidence"
            return ModelDirective(response="我会关注后续明确的心率变化。")

        assert snapshot.wake_reason == "watch_match"
        wake = snapshot.cockpit["task_context"]["wake"]
        assert wake["wake_source"] == "watch_match"
        assert len(wake["evidence_refs"]) == 2
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    result = runtime.run_turn(
        session_id="attention-watch",
        turn_index=1,
        user_input="如果接下来心率明显升高，你再关注一下。",
        current_topic=None,
        occurred_at=NOW,
    )
    assert result.runtime.response == "我会关注后续明确的心率变化。"
    watches = runtime.attention_watches.current()
    assert len(watches) == 1
    assert watches[0].task_type.value == "observation"
    assert watches[0].task_state.value == "waiting_evidence"
    assert watches[0].completion_condition["kind"] == "attention_watch_v1"

    adapter = SourceAdapterSpec(
        adapter_id="sensor.hr.attention",
        source_kind="heart_rate",
        dimension="dim:heart_rate",
        source_class=SourceClass.SENSOR,
        default_modality="numeric_change",
    )
    receipt = runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="hr-change-1",
            occurred_at=NOW + timedelta(minutes=5),
            received_at=NOW + timedelta(minutes=5),
            value={"previous": 82, "current": 112},
            modality="numeric_change",
        ),
    )
    assert receipt.reused_existing is False

    pending = runtime.wake_bus.pending_wakes()
    assert len(pending) == 1
    assert pending[0].wake_source is WakeSource.WATCH_MATCH
    assert pending[0].metadata["trigger_kind"] == "resident_attention_watch"

    dispatched = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=pending[0].object_id,
            revision=pending[0].revision,
        ),
        now=NOW + timedelta(minutes=5, seconds=1),
    )
    assert dispatched.runtime is not None
    assert dispatched.runtime.silenced is True
    assert dispatched.wake.state == "completed"


def test_attention_watch_does_not_turn_mechanical_match_into_semantic_meaning(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_attention_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-test",
        source_kind="user_note",
        modality="text",
        value="关注工作流里的明确状态变化。",
        metadata={"dimension": "dim:work"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.attention.reason",
            expected_world_revision=0,
            reason="seed attention watch reason",
            idempotency_key="seed-attention-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    runtime.attention_watches.create(
        __import__(
            "aios_core.wake", fromlist=["AttentionWatchRequest"]
        ).AttentionWatchRequest(
            title="工作状态标记",
            dimensions=("dim:work",),
            reason_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            metadata_equals={"state_changed": True},
            priority=40,
        ),
        created_at=NOW,
    )

    adapter = SourceAdapterSpec(
        adapter_id="work.state",
        source_kind="work_system",
        dimension="dim:work",
        source_class=SourceClass.USER,
        default_modality="structured_record",
    )
    runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="work-change",
            occurred_at=NOW + timedelta(minutes=1),
            received_at=NOW + timedelta(minutes=1),
            value={"status": "blocked"},
            provenance={},
        ).model_copy(
            update={"provenance": {},}
        ),
    )

    # The record above lacks the explicit metadata marker and must not wake the model.
    assert runtime.wake_bus.pending_wakes() == ()


def test_attention_router_batches_burst_into_one_resident_invocation(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_router_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-router-test",
        source_kind="user_note",
        modality="text",
        value="同时关注工作和睡眠的机械变化。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.router.reason",
            expected_world_revision=0,
            reason="seed router reason",
            idempotency_key="seed-router-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    model_calls = 0

    def model(snapshot):
        nonlocal model_calls
        model_calls += 1
        assert snapshot.wake_reason == "attention_bundle"
        wake = snapshot.cockpit["task_context"]["wake"]
        bundle = wake["attention_bundle"]
        assert bundle["member_count"] == 2
        sources = {item["wake_source"] for item in bundle["members"]}
        assert sources == {"watch_match"}
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )

    from aios_core.wake import AttentionWatchRequest

    for title, dimension, source in (
        ("关注工作变化", "dim:work", "work_system"),
        ("关注睡眠变化", "dim:sleep", "sleep_sensor"),
    ):
        runtime.attention_watches.create(
            AttentionWatchRequest(
                title=title,
                dimensions=(dimension,),
                reason_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
                source_kind=source,
                priority=50,
            ),
            created_at=NOW,
        )

    for adapter_id, source_kind, dimension, external_id in (
        ("work.adapter", "work_system", "dim:work", "work-1"),
        ("sleep.adapter", "sleep_sensor", "dim:sleep", "sleep-1"),
    ):
        runtime.reality_ingest.ingest_record(
            SourceAdapterSpec(
                adapter_id=adapter_id,
                source_kind=source_kind,
                dimension=dimension,
                source_class=SourceClass.USER,
                default_modality="structured_record",
            ),
            RealityRecord(
                external_record_id=external_id,
                occurred_at=NOW + timedelta(minutes=2),
                received_at=NOW + timedelta(minutes=2),
                value={"changed": True},
            ),
        )

    pending = runtime.wake_bus.pending_wakes()
    assert len(pending) == 2
    first = pending[0]

    dispatched = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=first.object_id,
            revision=first.revision,
        ),
        now=NOW + timedelta(minutes=2, seconds=10),
    )

    assert model_calls == 1
    assert dispatched.runtime is not None
    assert dispatched.runtime.silenced is True
    assert dispatched.wake.state == "completed"
    assert dispatched.context is not None
    assert (
        dispatched.context.task_context["wake"]["wake_source"]
        == "attention_bundle"
    )

    current_wakes = {
        item.object_id: item
        for item in runtime.wake_bus._current_wakes()
    }
    merged = [
        current_wakes[item.object_id].wake_state.value
        for item in pending
    ]
    assert merged == ["merged", "merged"]


def test_safety_wake_is_never_batched_with_attention_burst(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_safety_router_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-router-test",
        source_kind="system",
        modality="marker",
        value={"marker": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.router.safety",
            expected_world_revision=0,
            reason="seed router safety evidence",
            idempotency_key="seed-router-safety",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    ref = ObjectRef(object_id=reason.object_id, revision=1)
    safety = runtime.wake_bus.emit(
        __import__(
            "aios_core.wake", fromlist=["WakeSignalRequest"]
        ).WakeSignalRequest(
            wake_source=WakeSource.SAFETY,
            rule_id="safety.direct",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ref,),
            dedupe_key="safety-direct",
            priority=100,
        )
    )
    runtime.wake_bus.emit(
        __import__(
            "aios_core.wake", fromlist=["WakeSignalRequest"]
        ).WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="watch.other",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ref,),
            dedupe_key="watch-other",
            priority=40,
        )
    )

    bundle = runtime.attention_router.bundle_pending(
        now=NOW + timedelta(seconds=2),
        window_seconds=60,
    )
    assert bundle is None
    assert runtime.wake_bus.current_wake(safety.wake_id).wake_state.value == "new"


def test_background_attention_runs_cognition_without_user_delivery(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_background_attention_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-class-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.background.attention",
            expected_world_revision=0,
            reason="seed background attention evidence",
            idempotency_key="seed-background-attention",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    def model(snapshot):
        wake = snapshot.cockpit["task_context"]["wake"]
        assert wake["attention_class"] == "background"
        assert wake["step0"]["model_allowed"] is True
        assert wake["step0"]["action_allowed"] is True
        assert wake["step0"]["delivery_allowed"] is False
        return ModelDirective(response="后台认知已完成。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.background",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            dedupe_key="attention-background",
            attention_class=AttentionClass.BACKGROUND,
        )
    )
    before_interactions = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
    ]
    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=NOW + timedelta(seconds=2),
    )
    after_interactions = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
    ]

    assert result.runtime is not None
    assert result.runtime.response == "后台认知已完成。"
    assert result.step0.state == "background"
    assert result.delivery_response is None
    assert result.delivery_suppressed is True
    assert result.delivery_observation_ref is None
    assert after_interactions == before_interactions


def test_interrupt_attention_can_deliver_after_resident_judgment(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_interrupt_attention_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-class-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.interrupt.attention",
            expected_world_revision=0,
            reason="seed interrupt attention evidence",
            idempotency_key="seed-interrupt-attention",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    delivered_text = "这件事现在值得提醒你。"
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(response=delivered_text),
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.interrupt",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            dedupe_key="attention-interrupt",
            attention_class=AttentionClass.INTERRUPT,
        )
    )
    before = store.list_payloads(object_type=ObjectType.OBSERVATION)
    before_user_count = sum(
        1
        for item in before
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("role") == "user"
    )
    before_assistant_count = sum(
        1
        for item in before
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("role") == "assistant"
    )

    delivered_at = NOW + timedelta(seconds=2)
    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=delivered_at,
    )

    assert result.step0.state == "ok"
    assert result.step0.model_allowed is True
    assert result.step0.action_allowed is True
    assert result.step0.delivery_allowed is True
    assert result.delivery_response == delivered_text
    assert result.delivery_suppressed is False
    assert result.delivery_observation_ref is not None

    after = store.list_payloads(object_type=ObjectType.OBSERVATION)
    after_user_count = sum(
        1
        for item in after
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("role") == "user"
    )
    assistant_items = [
        item
        for item in after
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("role") == "assistant"
    ]
    assert after_user_count == before_user_count
    assert len(assistant_items) == before_assistant_count + 1

    delivery = store.get_payload(
        result.delivery_observation_ref.object_id,
        revision=result.delivery_observation_ref.revision,
    )
    metadata = delivery["metadata"]
    assert delivery["subject_id"] == "user_1"
    assert delivery["value"] == delivered_text
    assert delivery["source_kind"] == "user_ai_interaction"
    assert metadata["dimension"] == "dim:user_ai_interaction"
    assert metadata["role"] == "assistant"
    assert metadata["interaction_kind"] == "wake_delivery"
    assert metadata["delivery_provenance"] == "wake_user_delivery"
    assert metadata["delivered_at"] == delivered_at.isoformat()
    assert metadata["origin_wake_id"] == signal.wake_id
    assert metadata["origin_wake_revision"] == 2
    assert metadata["origin_wake_ref"] == {
        "object_id": signal.wake_id,
        "revision": 2,
    }

    origin_ref = ObjectRef.model_validate(metadata["origin_wake_ref"])
    before_replay_revision = int(store.current_world_revision())
    replay = runtime.ingestor.commit_assistant_delivery(
        assistant_text=delivered_text,
        occurred_at=delivered_at,
        origin_wake_ref=origin_ref,
        termination_reason="responded",
        model_rounds=1,
        capability_names=(),
        step0=result.step0.model_dump(mode="json"),
    )
    assert replay.idempotent_replay is True
    assert replay.observation_id == result.delivery_observation_ref.object_id
    assert int(store.current_world_revision()) == before_replay_revision

    with pytest.raises(AIOSProtocolError):
        runtime.ingestor.commit_assistant_delivery(
            assistant_text="篡改后的不同提醒",
            occurred_at=delivered_at,
            origin_wake_ref=origin_ref,
            termination_reason="responded",
            model_rounds=1,
            capability_names=(),
            step0=result.step0.model_dump(mode="json"),
        )

    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()
    fresh_runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    page = fresh_runtime.index.recall_candidates(
        "值得 提醒",
        object_types=["observation"],
        limit=20,
    )
    assert result.delivery_observation_ref.object_id in {
        hit.object_id for hit in page.hits
    }


def test_interrupt_delivery_retry_after_completion_failure_is_exactly_once(
    tmp_path,
    monkeypatch,
):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_interrupt_retry_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-retry-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.interrupt.retry",
            expected_world_revision=0,
            reason="seed retryable interrupt delivery",
            idempotency_key="seed-interrupt-retry",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="一次且仅一次的主动提醒"
        ),
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.interrupt.retry",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            dedupe_key="attention-interrupt-retry",
            attention_class=AttentionClass.INTERRUPT,
        )
    )

    real_complete = runtime.wake_bus.complete
    calls = {"count": 0}

    def fail_once(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("simulated crash after delivery persistence")
        return real_complete(*args, **kwargs)

    monkeypatch.setattr(runtime.wake_bus, "complete", fail_once)
    delivered_at = NOW + timedelta(seconds=2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runtime.run_wake(
            wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
            now=delivered_at,
        )

    partial = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("interaction_kind") == "wake_delivery"
    ]
    assert len(partial) == 1
    assert runtime.wake_bus.current_wake(signal.wake_id).wake_state.value == "running"
    before_retry_revision = int(store.current_world_revision())

    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()

    def must_not_reinvoke_model(_snapshot):
        raise AssertionError("durable Wake delivery recovery must not call the model")

    recovered_runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=must_not_reinvoke_model,
    )
    recovered = recovered_runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=delivered_at + timedelta(hours=25),
    )

    final_items = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
        and (item.get("metadata") or {}).get("interaction_kind") == "wake_delivery"
    ]
    assert recovered.wake.state == "completed"
    assert recovered.delivery_response == "一次且仅一次的主动提醒"
    assert recovered.delivery_observation_ref is not None
    assert recovered.delivery_observation_ref.object_id == partial[0]["object_id"]
    assert recovered.runtime is None
    assert len(final_items) == 1
    # Recovery consumes the already-durable delivery and only completes the Wake.
    assert int(reopened.current_world_revision()) == before_retry_revision + 1

    completed_revision = int(reopened.current_world_revision())
    exact_replay = recovered_runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=delivered_at + timedelta(hours=26),
    )
    assert exact_replay.runtime is None
    assert exact_replay.wake.state == "completed"
    assert exact_replay.delivery_response == "一次且仅一次的主动提醒"
    assert (
        exact_replay.delivery_observation_ref.object_id
        == recovered.delivery_observation_ref.object_id
    )
    assert int(reopened.current_world_revision()) == completed_revision


def test_interrupt_delivery_denied_writes_no_interaction_fact(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_interrupt_delivery_denied",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-denied-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.interrupt.delivery.denied",
            expected_world_revision=0,
            reason="seed denied interrupt delivery",
            idempotency_key="seed-interrupt-delivery-denied",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="模型生成了文本，但用户投递被禁止。"
        ),
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.interrupt.denied",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            dedupe_key="attention-interrupt-denied",
            attention_class=AttentionClass.INTERRUPT,
        )
    )
    before = len(
        [
            item
            for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
            if item.get("source_kind") == "user_ai_interaction"
        ]
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=NOW + timedelta(seconds=2),
        step0=Step0GateInput(user_delivery_allowed=False),
    )
    after = len(
        [
            item
            for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
            if item.get("source_kind") == "user_ai_interaction"
        ]
    )
    assert result.runtime is not None
    assert result.runtime.response is not None
    assert result.delivery_response is None
    assert result.delivery_suppressed is True
    assert result.delivery_observation_ref is None
    assert after == before


def test_interrupt_silence_writes_no_interaction_fact(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_interrupt_silence",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-silence-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.interrupt.silence",
            expected_world_revision=0,
            reason="seed silent interrupt wake",
            idempotency_key="seed-interrupt-silence",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.interrupt.silence",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            dedupe_key="attention-interrupt-silence",
            attention_class=AttentionClass.INTERRUPT,
        )
    )
    before = len(
        [
            item
            for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
            if item.get("source_kind") == "user_ai_interaction"
        ]
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=NOW + timedelta(seconds=2),
    )
    after = len(
        [
            item
            for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
            if item.get("source_kind") == "user_ai_interaction"
        ]
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert result.delivery_response is None
    assert result.delivery_observation_ref is None
    assert after == before

def test_review_queue_waits_for_periodic_review_then_is_consumed(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_review_queue_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-class-test",
        source_kind="user_note",
        modality="text",
        value="这个变化不必立刻打扰我，留到复盘时一起看。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.review.queue.reason",
            expected_world_revision=0,
            reason="seed review queue reason",
            idempotency_key="seed-review-queue-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot.wake_reason)
        if snapshot.wake_reason == "periodic_review":
            review = snapshot.cockpit["task_context"]["periodic_review"]
            assert review["review_queue_wake_count"] == 1
            return ModelDirective(silence=True)
        raise AssertionError(
            f"review-queue wake must not invoke model directly: {snapshot.wake_reason}"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    runtime.attention_watches.create(
        AttentionWatchRequest(
            title="把普通日历变化留到复盘",
            dimensions=("dim:calendar",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            source_kind="calendar_source",
            priority=20,
            attention_class=AttentionClass.REVIEW_QUEUE,
        ),
        created_at=NOW,
    )

    runtime.reality_ingest.ingest_record(
        SourceAdapterSpec(
            adapter_id="calendar.review.queue",
            source_kind="calendar_source",
            dimension="dim:calendar",
            source_class=SourceClass.USER,
            default_modality="structured_record",
        ),
        RealityRecord(
            external_record_id="calendar-change-1",
            occurred_at=NOW + timedelta(minutes=1),
            received_at=NOW + timedelta(minutes=1),
            value={"changed": True},
        ),
    )

    pending = runtime.attention_router.pending_review_queue()
    assert len(pending) == 1
    queued_wake = pending[0]
    assert queued_wake.metadata["attention_class"] == "review_queue"

    deferred = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=queued_wake.object_id,
            revision=queued_wake.revision,
        ),
        now=NOW + timedelta(minutes=2),
    )
    assert deferred.runtime is None
    assert deferred.step0.state == "review_queue"
    assert deferred.wake.state == "queued"
    assert model_calls == []

    from aios_core.review import ReviewSchedulePolicy

    reviewed = runtime.run_periodic_review(
        now=NOW + timedelta(hours=25),
        policy=ReviewSchedulePolicy(
            interval_hours=24,
            lookback_hours=72,
            max_candidates=80,
            max_per_object_type=20,
        ),
    )
    assert reviewed is not None
    assert model_calls == ["periodic_review"]
    assert runtime.wake_bus.current_wake(
        queued_wake.object_id
    ).wake_state.value == "completed"


def test_step0_splits_cognition_action_and_delivery_rights(tmp_path):
    store, index = _world(tmp_path)
    ref = ObjectRef(
        object_id="obs_step0_rights",
        revision=1,
    )
    observation = Observation(
        object_id=ref.object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="step0-rights-test",
        source_kind="system",
        modality="marker",
        value={"marker": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.step0.rights",
            expected_world_revision=0,
            reason="seed step0 rights",
            idempotency_key="seed-step0-rights",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.rights",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ref,),
            dedupe_key="attention-rights",
            attention_class=AttentionClass.INTERRUPT,
        )
    )
    wake = runtime.wake_bus.current_wake(signal.wake_id)

    action_blocked = runtime.wake_bus.evaluate_step0(
        wake,
        Step0GateInput(external_action_allowed=False),
    )
    assert action_blocked.model_allowed is True
    assert action_blocked.action_allowed is False
    assert action_blocked.delivery_allowed is True

    delivery_blocked = runtime.wake_bus.evaluate_step0(
        wake,
        Step0GateInput(user_delivery_allowed=False),
    )
    assert delivery_blocked.model_allowed is True
    assert delivery_blocked.action_allowed is True
    assert delivery_blocked.delivery_allowed is False

    cognition_blocked = runtime.wake_bus.evaluate_step0(
        wake,
        Step0GateInput(cognition_allowed=False),
    )
    assert cognition_blocked.model_allowed is False
    assert cognition_blocked.action_allowed is False
    assert cognition_blocked.delivery_allowed is False


def test_resident_wake_can_register_followup_watch_for_future_reality(tmp_path):
    store, index = _world(tmp_path)
    seed = Observation(
        object_id="obs_followup_watch_seed",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-followup-test",
        source_kind="system",
        modality="marker",
        value={"stage": "initial"},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [seed],
        OperationRequest(
            operation_name="test.seed.followup.watch",
            expected_world_revision=0,
            reason="seed follow-up attention evidence",
            idempotency_key="seed-followup-watch",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    model_calls = 0

    def model(snapshot):
        nonlocal model_calls
        model_calls += 1
        assert snapshot.wake_reason == "watch_match"
        history = snapshot.capability_history
        wake = snapshot.cockpit["task_context"]["wake"]

        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="create_attention_watch",
                        arguments={
                            "title": "继续观察后续事实",
                            "dimensions": ["dim:followup"],
                            "reason_refs": [wake["evidence_refs"][0]],
                            "source_kind": "followup_sensor",
                            "priority": 45,
                            "attention_class": "background",
                            "cooldown_seconds": 60,
                        },
                    ),
                )
            )

        assert history[-1].name == "create_attention_watch"
        assert history[-1].ok is True
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    initial = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="followup.initial",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ObjectRef(object_id=seed.object_id, revision=1),),
            dedupe_key="followup-initial",
            attention_class=AttentionClass.BACKGROUND,
        )
    )

    first = runtime.run_wake(
        wake_ref=ObjectRef(object_id=initial.wake_id, revision=1),
        now=NOW + timedelta(seconds=2),
    )
    assert first.runtime is not None
    assert model_calls == 2
    watches = runtime.attention_watches.current()
    assert len(watches) == 1
    assert watches[0].completion_condition["dimensions"] == ["dim:followup"]

    runtime.reality_ingest.ingest_record(
        SourceAdapterSpec(
            adapter_id="followup.sensor",
            source_kind="followup_sensor",
            dimension="dim:followup",
            source_class=SourceClass.SENSOR,
            default_modality="structured_record",
        ),
        RealityRecord(
            external_record_id="followup-1",
            occurred_at=NOW + timedelta(minutes=10),
            received_at=NOW + timedelta(minutes=10),
            value={"changed": True},
        ),
    )

    pending = runtime.wake_bus.pending_wakes()
    assert len(pending) == 1
    assert pending[0].wake_source is WakeSource.WATCH_MATCH
    assert pending[0].metadata["trigger_kind"] == "resident_attention_watch"
    assert pending[0].metadata["attention_class"] == "background"


def test_periodic_review_can_inspect_mechanical_attention_outcomes(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_attention_outcome_seed",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-outcome-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.attention.outcome",
            expected_world_revision=0,
            reason="seed attention outcome evidence",
            idempotency_key="seed-attention-outcome",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    saw_outcome = {"value": False}

    def model(snapshot):
        if snapshot.wake_reason == "watch_match":
            return ModelDirective(response="后台判断完成。")

        assert snapshot.wake_reason == "periodic_review"
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_periodic_review_anchors",
                        arguments={"offset": 0, "limit": 100},
                    ),
                )
            )

        anchors = snapshot.capability_history[-1].data
        wake_anchors = [
            item
            for item in anchors
            if item["object_type"] == "wake"
            and "attention=background" in item["excerpt"]
        ]
        assert len(wake_anchors) == 1
        assert "delivery=False" in wake_anchors[0]["excerpt"]
        assert "termination=responded" in wake_anchors[0]["excerpt"]
        saw_outcome["value"] = True
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=4,
    )
    signal = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="attention.outcome",
            observed_at=NOW + timedelta(minutes=1),
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            dedupe_key="attention-outcome",
            attention_class=AttentionClass.BACKGROUND,
        )
    )
    dispatched = runtime.run_wake(
        wake_ref=ObjectRef(object_id=signal.wake_id, revision=1),
        now=NOW + timedelta(minutes=2),
    )
    assert dispatched.runtime is not None
    assert dispatched.runtime.response == "后台判断完成。"
    assert dispatched.delivery_response is None

    from aios_core.review import ReviewSchedulePolicy

    reviewed = runtime.run_periodic_review(
        now=NOW + timedelta(hours=25),
        policy=ReviewSchedulePolicy(
            interval_hours=24,
            lookback_hours=72,
            max_candidates=80,
            max_per_object_type=20,
        ),
    )
    assert reviewed is not None
    assert saw_outcome["value"] is True


def test_one_shot_attention_watch_matches_once_then_leaves_active_set(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_one_shot_watch_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-lifecycle-test",
        source_kind="user_note",
        modality="text",
        value="下一次设备状态变化时再看一次。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.one.shot.watch",
            expected_world_revision=0,
            reason="seed one-shot attention watch",
            idempotency_key="seed-one-shot-watch",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="下一次设备变化",
            dimensions=("dim:device",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            source_kind="device_state",
            mode="one_shot",
            attention_class=AttentionClass.BACKGROUND,
        ),
        created_at=NOW,
    )

    adapter = SourceAdapterSpec(
        adapter_id="device.one.shot",
        source_kind="device_state",
        dimension="dim:device",
        source_class=SourceClass.USER,
        default_modality="structured_record",
    )
    runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="device-change-1",
            occurred_at=NOW + timedelta(minutes=1),
            received_at=NOW + timedelta(minutes=1),
            value={"state": "changed"},
        ),
    )

    first_pending = runtime.wake_bus.pending_wakes()
    assert len(first_pending) == 1
    assert first_pending[0].metadata["watch_mode"] == "one_shot"
    assert runtime.attention_watches.current() == ()
    latest_watch = store.get_payload(watch.task_id)
    assert latest_watch["revision"] == 2
    assert latest_watch["task_state"] == "ready"
    assert (
        latest_watch["metadata"]["attention_watch_match_observation_ref"]["object_id"]
        != ""
    )

    runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="device-change-2",
            occurred_at=NOW + timedelta(minutes=2),
            received_at=NOW + timedelta(minutes=2),
            value={"state": "changed_again"},
        ),
    )
    second_pending = runtime.wake_bus.pending_wakes()
    assert len(second_pending) == 1
    assert second_pending[0].object_id == first_pending[0].object_id


def test_expired_attention_watch_is_retired_before_late_fact_can_wake(tmp_path):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_expiring_watch_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-lifecycle-test",
        source_kind="user_note",
        modality="text",
        value="只在接下来五分钟关注这个传感器。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.expiring.watch",
            expected_world_revision=0,
            reason="seed expiring attention watch",
            idempotency_key="seed-expiring-watch",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="五分钟传感器观察",
            dimensions=("dim:temporary_sensor",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            source_kind="temporary_sensor",
            expires_at=NOW + timedelta(minutes=5),
        ),
        created_at=NOW,
    )

    runtime.reality_ingest.ingest_record(
        SourceAdapterSpec(
            adapter_id="temporary.sensor",
            source_kind="temporary_sensor",
            dimension="dim:temporary_sensor",
            source_class=SourceClass.SENSOR,
            default_modality="structured_record",
        ),
        RealityRecord(
            external_record_id="late-sensor-fact",
            occurred_at=NOW + timedelta(minutes=10),
            received_at=NOW + timedelta(minutes=10),
            value={"value": 1},
        ),
    )

    assert runtime.wake_bus.pending_wakes() == ()
    assert runtime.attention_watches.current() == ()
    latest_watch = store.get_payload(watch.task_id)
    assert latest_watch["revision"] == 2
    assert latest_watch["task_state"] == "expired"
    assert "attention_watch_expired_at" in latest_watch["metadata"]



def test_pending_dispatcher_holds_background_then_batches_once(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_background_batch_scheduler",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="background-batch-scheduler-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.background.batch.scheduler",
            expected_world_revision=0,
            reason="seed background batch scheduler evidence",
            idempotency_key="seed-background-batch-scheduler",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot.wake_reason)
        wake = snapshot.cockpit["task_context"]["wake"]
        assert wake["wake_source"] == "attention_bundle"
        assert wake["attention_bundle"]["member_count"] == 2
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    ref = ObjectRef(object_id=evidence.object_id, revision=1)
    runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="background.batch.one",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ref,),
            dedupe_key="background-batch-one",
            priority=40,
            attention_class=AttentionClass.BACKGROUND,
        )
    )
    runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="background.batch.two",
            observed_at=NOW + timedelta(seconds=20),
            evidence_refs=(ref,),
            dedupe_key="background-batch-two",
            priority=60,
            attention_class=AttentionClass.BACKGROUND,
        )
    )

    early = runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(seconds=30),
    )
    assert early is None
    assert model_calls == []

    dispatched = runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(seconds=61),
    )
    assert dispatched is not None
    assert dispatched.runtime is not None
    assert dispatched.context is not None
    assert dispatched.context.task_context["wake"]["wake_source"] == "attention_bundle"
    assert model_calls == ["attention_bundle"]
    assert runtime.wake_bus.pending_wakes() == ()


def test_pending_dispatcher_interrupt_bypasses_background_hold(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_interrupt_bypass_scheduler",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="interrupt-bypass-scheduler-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.interrupt.bypass.scheduler",
            expected_world_revision=0,
            reason="seed interrupt bypass scheduler evidence",
            idempotency_key="seed-interrupt-bypass-scheduler",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    seen_classes = []

    def model(snapshot):
        seen_classes.append(
            snapshot.cockpit["task_context"]["wake"]["attention_class"]
        )
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    ref = ObjectRef(object_id=evidence.object_id, revision=1)
    background = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="background.waiting",
            observed_at=NOW + timedelta(seconds=1),
            evidence_refs=(ref,),
            dedupe_key="background-waiting",
            attention_class=AttentionClass.BACKGROUND,
        )
    )
    interrupt = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="interrupt.immediate",
            observed_at=NOW + timedelta(seconds=2),
            evidence_refs=(ref,),
            dedupe_key="interrupt-immediate",
            priority=80,
            attention_class=AttentionClass.INTERRUPT,
        )
    )

    dispatched = runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(seconds=3),
    )
    assert dispatched is not None
    assert dispatched.wake.wake_id == interrupt.wake_id
    assert seen_classes == ["interrupt"]
    assert runtime.wake_bus.current_wake(
        background.wake_id
    ).wake_state.value == "new"



def test_attention_scheduling_policy_controls_background_window_and_bundle_size(tmp_path):
    store, index = _world(tmp_path)
    evidence = Observation(
        object_id="obs_attention_scheduling_policy",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-scheduling-policy-test",
        source_kind="system",
        modality="marker",
        value={"changed": True},
        metadata={"dimension": "dim:test"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.attention.scheduling.policy",
            expected_world_revision=0,
            reason="seed attention scheduling policy evidence",
            idempotency_key="seed-attention-scheduling-policy",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot.wake_reason)
        wake = snapshot.cockpit["task_context"]["wake"]
        assert wake["wake_source"] == "attention_bundle"
        assert wake["attention_bundle"]["member_count"] == 2
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        attention_scheduling_policy=AttentionSchedulingPolicy(
            background_batch_window_seconds=10,
            background_bundle_max_wakes=2,
        ),
    )
    ref = ObjectRef(object_id=evidence.object_id, revision=1)
    for offset, rule_id in (
        (1, "policy.batch.one"),
        (2, "policy.batch.two"),
        (3, "policy.batch.three"),
    ):
        runtime.wake_bus.emit(
            WakeSignalRequest(
                wake_source=WakeSource.WATCH_MATCH,
                rule_id=rule_id,
                observed_at=NOW + timedelta(seconds=offset),
                evidence_refs=(ref,),
                dedupe_key=rule_id,
                attention_class=AttentionClass.BACKGROUND,
            )
        )

    assert runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(seconds=10),
    ) is None
    assert model_calls == []

    dispatched = runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(seconds=11),
    )
    assert dispatched is not None
    assert model_calls == ["attention_bundle"]

    remaining = runtime.wake_bus.pending_wakes()
    assert len(remaining) == 1
    assert remaining[0].rule_id == "policy.batch.three"

def test_attention_watch_stops_matching_after_its_reason_source_is_confirmed_garbage(
    tmp_path,
):
    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_attention_watch_reason_confirmed_garbage",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-source-admission-test",
        source_kind="user_input",
        modality="text",
        value="Synthetic transient instruction used only as an attention-watch reason.",
        metadata={"dimension": "dim:test_attention_admission", "role": "user"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.attention.watch.garbage.reason",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed synthetic attention watch reason",
            idempotency_key="seed-attention-watch-garbage-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    reason_ref = ObjectRef(object_id=reason.object_id, revision=1)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="Synthetic future attention watch",
            dimensions=("dim:test_attention_admission",),
            reason_refs=(reason_ref,),
            metadata_equals={"state_changed": True},
            priority=70,
        ),
        created_at=NOW + timedelta(seconds=1),
    )
    assert watch.state == "waiting_evidence"
    assert len(runtime.attention_watches.current()) == 1
    assert len(runtime._list_attention_watches()) == 1

    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic claim used solely to establish a garbage-review audit.",
            evidence_refs=(reason_ref,),
            confidence=0.9,
            dimension="dim:test_attention_admission",
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(reason_ref,),
        candidate_reason="synthetic transient attention instruction has no durable value",
        submitted_at=NOW + timedelta(minutes=2),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent second pass confirms the source is transient garbage",
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    index.catch_up()

    # A physically retained watch is no longer a valid future instruction after
    # its exact pinned reason source has been excluded by the independent audit.
    assert runtime.attention_watches.current() == ()
    assert runtime._list_attention_watches() == []

    future_match = Observation(
        object_id="obs_attention_watch_future_match_after_garbage",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=4)),
        learned_at=NOW + timedelta(minutes=4),
        recorded_at=NOW + timedelta(minutes=4),
        created_by="attention-source-admission-test",
        source_kind="system",
        modality="marker",
        value={"state_changed": True},
        metadata={"dimension": "dim:test_attention_admission"},
    )
    store.commit(
        [future_match],
        OperationRequest(
            operation_name="test.seed.attention.watch.future.match",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed later matching fact after watch rationale was rejected",
            idempotency_key="seed-attention-watch-future-match-after-garbage",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    assert runtime.attention_watches.evaluate_observation(
        ObjectRef(object_id=future_match.object_id, revision=1)
    ) == ()
    assert runtime.wake_bus.pending_wakes() == ()

def test_attention_watch_retry_is_future_only_and_wake_signal_is_idempotent(tmp_path):
    from aios_core.contracts.models import Task

    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_attention_future_only_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-future-only-test",
        source_kind="user_note",
        modality="text",
        value="Synthetic reason for a future-only attention watch.",
        metadata={"dimension": "dim:future_watch"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.attention.future_only.reason",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed synthetic attention watch reason",
            idempotency_key="seed-attention-future-only-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    created_at = NOW + timedelta(minutes=1)
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="Synthetic future-only watch",
            dimensions=("dim:future_watch",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            metadata_equals={"state_changed": True},
            priority=65,
            mode="recurring",
        ),
        created_at=created_at,
    )
    task_payload = store.get_payload(watch.task_id, revision=watch.revision)
    task = Task.model_validate(task_payload)
    assert task.recorded_at == created_at

    # A late-arriving historical Observation is not allowed to fire a watch
    # created after that fact occurred.
    historical = Observation(
        object_id="obs_attention_future_only_historical",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(seconds=30)),
        learned_at=NOW + timedelta(minutes=2),
        recorded_at=NOW + timedelta(minutes=2),
        created_by="attention-future-only-test",
        source_kind="system",
        modality="marker",
        value={"state_changed": True},
        metadata={"dimension": "dim:future_watch"},
    )
    store.commit(
        [historical],
        OperationRequest(
            operation_name="test.seed.attention.future_only.historical",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed late-arriving historical matching Observation",
            idempotency_key="seed-attention-future-only-historical",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    assert runtime.attention_watches.evaluate_observation(
        ObjectRef(object_id=historical.object_id, revision=1)
    ) == ()
    assert runtime.wake_bus.pending_wakes() == ()

    # A matching key present only in Observation.value must not satisfy a
    # metadata_equals predicate. Persist a distinct synthetic Observation and
    # evaluate its exact pinned ObjectRef, just like the runtime contract requires.
    value_only = Observation(
        object_id="obs_attention_future_only_value_only",
        subject_id="user_1",
        occurred=TemporalExtent.point(created_at + timedelta(minutes=1)),
        learned_at=created_at + timedelta(minutes=1),
        recorded_at=created_at + timedelta(minutes=1),
        created_by="attention-future-only-test",
        source_kind="system",
        modality="marker",
        value={"state_changed": True},
        metadata={"dimension": "dim:future_watch"},
    )
    store.commit(
        [value_only],
        OperationRequest(
            operation_name="test.seed.attention.future_only.value_only",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed value-only negative metadata predicate Observation",
            idempotency_key="seed-attention-future-only-value-only",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    value_only_ref = ObjectRef(object_id=value_only.object_id, revision=1)
    assert runtime.attention_watches.evaluate_observation(value_only_ref) == ()
    assert runtime.wake_bus.pending_wakes() == ()

    # A fact occurring after watch creation with the key in metadata matches.
    # Replaying its exact pinned Observation must resolve to the same Wake signal
    # instead of duplicating a hit, revision, or pending Wake.
    future = Observation(
        object_id="obs_attention_future_only_future",
        subject_id="user_1",
        occurred=TemporalExtent.point(created_at + timedelta(minutes=2)),
        learned_at=created_at + timedelta(minutes=2),
        recorded_at=created_at + timedelta(minutes=2),
        created_by="attention-future-only-test",
        source_kind="system",
        modality="marker",
        value={"untrusted_value_only": True},
        metadata={"dimension": "dim:future_watch", "state_changed": True},
    )
    store.commit(
        [future],
        OperationRequest(
            operation_name="test.seed.attention.future_only.future",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed future matching Observation",
            idempotency_key="seed-attention-future-only-future",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    future_ref = ObjectRef(object_id=future.object_id, revision=1)
    first = runtime.attention_watches.evaluate_observation(future_ref)
    assert len(first) == 1
    pending_after_first = runtime.wake_bus.pending_wakes()
    assert len(pending_after_first) == 1
    first_wake = pending_after_first[0]
    first_revision = store.current_world_revision()

    replay = runtime.attention_watches.evaluate_observation(future_ref)
    assert len(replay) == 1
    assert replay[0].wake_id == first[0].wake_id
    assert replay[0].revision == first[0].revision
    assert store.current_world_revision() == first_revision
    pending_after_replay = runtime.wake_bus.pending_wakes()
    assert len(pending_after_replay) == 1
    assert pending_after_replay[0].object_id == first_wake.object_id
    assert pending_after_replay[0].revision == first_wake.revision


def test_attention_watch_current_propagates_storage_failures(tmp_path, monkeypatch):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index = _world(tmp_path)
    reason = Observation(
        object_id="obs_attention_watch_read_failure_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-read-failure-test",
        source_kind="user_note",
        modality="text",
        value="Synthetic reason for attention storage failure test.",
        metadata={"dimension": "dim:attention_read_failure"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.attention.read_failure.reason",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed synthetic attention storage failure reason",
            idempotency_key="seed-attention-read-failure-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="Synthetic attention storage failure watch",
            dimensions=("dim:attention_read_failure",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            metadata_equals={"state_changed": True},
        ),
        created_at=NOW + timedelta(seconds=1),
    )
    original_get_payload = store.get_payload

    def fail_watch_read(object_id, **kwargs):
        if object_id == watch.task_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic attention watch read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_watch_read)
    with pytest.raises(StoreError) as caught:
        runtime.attention_watches.current()
    assert caught.value.code is ErrorCode.STORAGE_FAILURE

def test_reality_retry_recovers_attention_wake_after_post_commit_listener_failure(
    tmp_path,
    monkeypatch,
):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index = _world(tmp_path)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    reason = Observation(
        object_id="obs_attention_retry_listener_reason",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="attention-listener-retry-test",
        source_kind="user_note",
        modality="text",
        value="Synthetic reason for the end-to-end listener retry watch.",
        metadata={"dimension": "dim:listener_retry"},
    )
    store.commit(
        [reason],
        OperationRequest(
            operation_name="test.seed.attention.listener.retry.reason",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed synthetic attention listener retry reason",
            idempotency_key="seed-attention-listener-retry-reason",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    watch = runtime.attention_watches.create(
        AttentionWatchRequest(
            title="Synthetic listener retry watch",
            dimensions=("dim:listener_retry",),
            reason_refs=(ObjectRef(object_id=reason.object_id, revision=1),),
            metadata_equals={"state_changed": True},
            priority=70,
        ),
        created_at=NOW + timedelta(minutes=1),
    )
    adapter = SourceAdapterSpec(
        adapter_id="attention.listener.retry.v1",
        source_kind="system",
        dimension="dim:listener_retry",
        source_class=SourceClass.USER,
        default_modality="marker",
    )
    payload = {
        "external_record_id": "attention-listener-retry-fact",
        "external_revision": "1",
        "occurred_at": NOW + timedelta(minutes=2),
        "received_at": NOW + timedelta(minutes=2),
        "modality": "marker",
        "value": {"state_changed": True},
        "provenance": {"state_changed": True},
    }
    original_get_payload = store.get_payload
    failed_once = {"value": False}

    def fail_first_watch_read(object_id, **kwargs):
        if object_id == watch.task_id and not failed_once["value"]:
            failed_once["value"] = True
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic one-time watch read failure after Observation commit",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_first_watch_read)
    with pytest.raises(StoreError) as caught:
        runtime.reality_ingest.ingest_mapping(adapter, payload, failure_time=NOW)
    assert caught.value.code is ErrorCode.STORAGE_FAILURE
    assert failed_once["value"] is True
    assert runtime.wake_bus.pending_wakes() == ()

    persisted = [
        item for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if (item.get("metadata") or {}).get("external_record_id")
        == payload["external_record_id"]
    ]
    assert len(persisted) == 1
    observation_id = persisted[0]["object_id"]
    committed_world_revision = store.current_world_revision()

    # The exact retry reuses the committed Observation but replays the
    # post-commit listener. The transient watch read has recovered, so Wake
    # creation now completes without writing a failure audit or new fact.
    monkeypatch.setattr(store, "get_payload", original_get_payload)
    retry = runtime.reality_ingest.ingest_mapping(adapter, payload, failure_time=NOW)
    assert retry.observation_id == observation_id
    assert retry.reused_existing is True
    assert store.current_world_revision() > committed_world_revision
    pending = runtime.wake_bus.pending_wakes()
    assert len(pending) == 1
    assert pending[0].wake_source is WakeSource.WATCH_MATCH
    assert {
        ref.object_id for ref in pending[0].evidence_refs
    } == {watch.task_id, observation_id}

    # Replaying again is exact and cannot duplicate the pending Wake or advance
    # its revision.
    wake_ref = ObjectRef(object_id=pending[0].object_id, revision=pending[0].revision)
    after_wake_revision = store.current_world_revision()
    replay = runtime.reality_ingest.ingest_mapping(adapter, payload, failure_time=NOW)
    assert replay.reused_existing is True
    assert store.current_world_revision() == after_wake_revision
    pending_after_replay = runtime.wake_bus.pending_wakes()
    assert len(pending_after_replay) == 1
    assert pending_after_replay[0].object_id == wake_ref.object_id
    assert pending_after_replay[0].revision == wake_ref.revision
    assert not [
        item for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if item.get("modality") == "adapter_failure"
        and (item.get("value") or {}).get("external_record_id")
        == payload["external_record_id"]
    ]
