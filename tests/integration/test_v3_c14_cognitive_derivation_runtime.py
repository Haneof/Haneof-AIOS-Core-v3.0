from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import (
    AI_SELF_MAINTENANCE_DIMENSION,
    GarbageSourceAdmission,
)
from aios_core.ai_world import (
    AI_SELF_SUBJECT_ID,
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.contracts.enums import (
    ActionStatus,
    AttentionClass,
    BudgetOnExceed,
    BudgetScope,
    MaintenanceClass,
    ObjectType,
    SourceClass,
    SummaryStatus,
    WakeSource,
)
from aios_core.contracts.models import (
    Action,
    BudgetPolicy,
    Dependency,
    DimensionDefinition,
    EvidenceSelector,
    EvidenceSet,
    Observation,
    Outcome,
    Relation,
    Summary,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, TimePrecision
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.query.search import WorldSearchIndex
from aios_core.review import OperationExperienceRequest, PeriodicReviewService
from aios_core.runtime.capabilities import (
    CapabilityCall,
    CapabilityKind,
    CapabilitySpec,
)
from aios_core.runtime.cognitive_runtime import (
    CognitiveRuntime,
    ModelCallProvenance,
    ModelDirective,
    ModelUsage,
    RuntimeSnapshot,
)
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import (
    CognitiveDerivationScheduler,
    DerivedLineageClass,
    MultiScaleSummaryScheduler,
    SummaryScale,
)
from aios_core.wake import AttentionSchedulingPolicy, WakeSignalRequest
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService


UTC = timezone.utc
NOW = datetime(2026, 9, 21, 9, 30, tzinfo=UTC)

# C14-LOOP final candidate gate anchor: all assertions below are mechanical engineering proofs.


def _commit(store, objects, *, source_class: SourceClass, tag: str) -> None:
    store.commit(
        list(objects),
        OperationRequest(
            operation_name=f"test.c14.runtime.{tag}",
            expected_world_revision=int(store.current_world_revision()),
            reason=f"seed C14 runtime {tag}",
            idempotency_key=f"test-c14-runtime:{tag}:{store.current_world_revision()}",
            source_class=source_class,
            maintenance_class=(
                MaintenanceClass.SUMMARY_REBUILD
                if source_class is SourceClass.MAINTENANCE
                else None
            ),
        ),
    )


def _world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _derivation_wakes(store: SQLiteWorldStore):
    return [
        payload
        for payload in store.list_payloads(object_type=ObjectType.WAKE)
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    ]


def _observation(
    store: SQLiteWorldStore,
    object_id: str,
    *,
    value: str,
    dimension: str,
    subject_id: str = "user_1",
    source_class: SourceClass = SourceClass.USER,
    at: datetime = NOW,
) -> ObjectRef:
    obs = Observation(
        object_id=object_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="test:c14-runtime",
        source_kind="conversation" if source_class is SourceClass.USER else "sensor",
        modality="text",
        value=value,
        metadata={"dimension": dimension, "role": "user"} if source_class is SourceClass.USER else {"dimension": dimension},
    )
    _commit(store, [obs], source_class=source_class, tag=f"obs:{object_id}")
    return ObjectRef(object_id=object_id, revision=1)


def _commit_core_context_fixture_claim(
    store: SQLiteWorldStore,
    index: WorldSearchIndex,
    service: AIWorldCognitionService,
    *,
    domain: AIWorldDomain,
    suffix: str,
    tags: tuple[str, ...],
) -> str:
    owner_id = (
        "user_1"
        if domain in (AIWorldDomain.USER_UNDERSTANDING, AIWorldDomain.RELATIONSHIP)
        else AI_SELF_SUBJECT_ID
    )
    dimension = {
        AIWorldDomain.USER_UNDERSTANDING: "dim:ai_user_understanding",
        AIWorldDomain.RELATIONSHIP: "dim:ai_relationship",
        AIWorldDomain.SELF: "dim:ai_self",
    }[domain]
    source_ref = _observation(
        store,
        f"obs_core_context_{suffix}",
        value=f"synthetic_test_only evidence for {domain.value} core context",
        dimension=dimension,
        subject_id=owner_id,
        source_class=(
            SourceClass.USER
            if owner_id == "user_1"
            else SourceClass.SENSOR
        ),
    )
    index.catch_up()
    receipt = service.commit(
        AIWorldClaimRequest(
            domain=domain,
            statement=f"synthetic_test_only {domain.value} continuity sample",
            evidence_refs=(source_ref,),
            confidence=0.82,
            scope_key=f"synthetic.core_context.{suffix}",
            tags=tags,
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    return receipt.claim.claim_id


def _summary(
    store: SQLiteWorldStore,
    object_id: str,
    source_refs: tuple[ObjectRef, ...],
    *,
    dimension: str,
    at: datetime = NOW + timedelta(minutes=10),
    granularity: str = "day",
) -> ObjectRef:
    summary = Summary(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent(
            start=NOW,
            end=NOW + timedelta(hours=1),
            precision=TimePrecision.DAY,
        ),
        learned_at=at,
        recorded_at=at,
        source_refs=[
            SourceRef(object_id=ref.object_id, revision=ref.revision)
            for ref in source_refs
        ],
        created_by="test:c14-runtime:summary",
        summary_time=TemporalExtent(
            start=NOW,
            end=NOW + timedelta(hours=1),
            precision=TimePrecision.DAY,
        ),
        granularity=granularity,
        content="opaque temporal description; never parse this for cognition",
        source_world_revision=int(store.current_world_revision()),
        coverage={
            "dimension": dimension,
            "source_count": len(source_refs),
            "truncated": False,
        },
        summary_status=SummaryStatus.CURRENT,
        metadata={
            "dimension": dimension,
            "summary_kind": "single_dimension_temporal",
        },
    )
    deps = [
        Dependency(
            object_id=f"dep_{object_id}_{ref.object_id}_{ref.revision}",
            subject_id="user_1",
            learned_at=at,
            recorded_at=at,
            created_by="test:c14-runtime:summary",
            dependent_ref=ObjectRef(object_id=object_id, revision=1),
            dependency_ref=ref,
            dependency_type="summary_uses_source",
        )
        for ref in source_refs
    ]
    _commit(
        store,
        [summary, *deps],
        source_class=SourceClass.MAINTENANCE,
        tag=f"summary:{object_id}",
    )
    return ObjectRef(object_id=object_id, revision=1)


def _schedule(store, index, summary_ref: ObjectRef):
    scheduler = CognitiveDerivationScheduler(store=store, index=index)
    result = scheduler.ensure(summary_ref)
    assert result.eligible is True
    assert result.wake is not None
    return result


def _manual_wake(store, index, summary_ref: ObjectRef):
    scheduler = CognitiveDerivationScheduler(store=store, index=index)
    lineage = scheduler.derive_lineage(summary_ref)
    payload = store.get_payload(summary_ref.object_id, revision=summary_ref.revision)
    dimension = (payload.get("metadata") or {}).get("dimension")
    return scheduler.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.COGNITIVE_DERIVATION,
            rule_id=CognitiveDerivationScheduler.RULE_ID,
            observed_at=NOW + timedelta(minutes=20),
            evidence_refs=(summary_ref,),
            priority=50,
            dedupe_key=f"c14:test-runtime:{summary_ref.object_id}:{summary_ref.revision}",
            cooldown_seconds=0,
            attention_class=AttentionClass.BACKGROUND,
            metadata={
                "trigger_kind": "dimension_summary_cognitive_derivation",
                "summary_ref": summary_ref.model_dump(mode="json"),
                "summary_dimension": dimension,
                "granularity": payload.get("granularity"),
                "summary_window": payload.get("summary_time"),
                "derived_lineage": lineage.audit_payload(),
                "semantic_conclusions": False,
                "routing_only": True,
            },
        )
    )


def _usage(snapshot):
    return {
        "usage": ModelUsage(
            total_tokens=12,
            input_tokens=8,
            output_tokens=4,
            provider="test-provider",
            model="resident-test-model",
            request_id=f"c14-runtime-round-{snapshot.round_index}",
        ),
        "provenance": ModelCallProvenance(
            provider="test-provider",
            model="resident-test-model",
            request_id=f"c14-runtime-round-{snapshot.round_index}",
        ),
    }


def test_derivation_cockpit_uses_same_resident_runtime_metering_and_suppresses_background_delivery(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_cockpit",
        value="用户明确说今天把训练时间改到晚上。",
        dimension="dim:schedule",
    )
    summary_ref = _summary(
        store,
        "sum_c14_cockpit",
        (leaf,),
        dimension="dim:schedule",
    )
    scheduled = _schedule(store, index, summary_ref)

    seen = {}

    def model(snapshot):
        seen["snapshot"] = snapshot
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        c14 = snapshot.cockpit["task_context"]["cognitive_derivation"]
        assert c14["summary_ref"] == summary_ref.model_dump(mode="json")
        assert c14["summary_revision"] == 1
        assert c14["summary_dimension"] == "dim:schedule"
        assert c14["granularity"] == "day"
        assert c14["summary_window"]["start"] is not None
        assert c14["scheduler_derived_lineage"]["classification"] == "REALITY"
        assert c14["runtime_derived_lineage"]["grounding_leaf_refs"] == [
            leaf.model_dump(mode="json")
        ]
        assert c14["summary_is_semantic_conclusion"] is False
        assert c14["summary_is_sufficient_evidence_by_itself"] is False
        assert c14["silence_is_valid_success"] is True
        for capability in (
            "search_world",
            "inspect_world_object",
            "search_timeline",
            "compare_claims",
            "expand_recall",
            "request_all_dimensions_projection",
            "commit_claim",
            "commit_ai_world_claim",
            "revise_claim",
            "retract_claim",
        ):
            assert capability in c14["capability_names"]
        return ModelDirective(
            response="后台已完成检查，但不应直接投放用户。",
            **_usage(snapshot),
        )

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    assert sum(
        isinstance(value, CognitiveRuntime)
        for value in vars(runtime).values()
    ) == 1
    assert runtime.cognitive_runtime.model_handler is model
    before_interactions = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
    ]

    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    after_interactions = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if item.get("source_kind") == "user_ai_interaction"
    ]

    assert result.runtime is not None
    assert result.runtime.response is not None
    assert result.delivery_response is None
    assert result.delivery_suppressed is True
    assert result.delivery_observation_ref is None
    assert after_interactions == before_interactions
    assert result.wake.state == "completed"
    calls = runtime.metering.list_model_calls(
        subject_id="user_1",
        wake_id=scheduled.wake.wake_id,
    )
    assert len(calls) == 1
    assert calls[0].execution_class == "background"
    assert calls[0].wake_reason == WakeSource.COGNITIVE_DERIVATION.value
    assert calls[0].total_tokens == 12
    assert not any(
        item.get("object_type") == "metering_record"
        for item in store.list_payloads()
    )


def test_grounded_claim_can_drill_down_and_search_cross_dimension_before_commit(tmp_path):
    store, index = _world(tmp_path)
    leaf_a = _observation(
        store,
        "obs_c14_a",
        value="用户说周三晚上去跑步。",
        dimension="dim:activity",
    )
    leaf_b = _observation(
        store,
        "obs_c14_b",
        value="日历记录周三晚上已有固定课程。",
        dimension="dim:calendar",
        source_class=SourceClass.PLATFORM,
        at=NOW + timedelta(minutes=1),
    )
    summary_ref = _summary(
        store,
        "sum_c14_a",
        (leaf_a,),
        dimension="dim:activity",
    )
    scheduled = _schedule(store, index, summary_ref)
    index.catch_up()

    def model(snapshot):
        history = snapshot.capability_history
        if len(history) == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": summary_ref.object_id,
                            "revision": summary_ref.revision,
                        },
                    ),
                )
            )
        if len(history) == 1:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": leaf_a.object_id,
                            "revision": leaf_a.revision,
                        },
                    ),
                )
            )
        if len(history) == 2:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "固定课程", "limit": 10},
                    ),
                )
            )
        if len(history) == 3:
            assert history[-1].ok is True
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "周三晚间安排存在需要后续协调的并行事实。",
                            "evidence_refs": [
                                leaf_a.model_dump(mode="json"),
                                leaf_b.model_dump(mode="json"),
                            ],
                            "confidence": 0.82,
                            "dimension": "dim:planning_cognition",
                        },
                    ),
                )
            )
        assert [item.name for item in history] == [
            "inspect_world_object",
            "inspect_world_object",
            "search_world",
            "commit_claim",
        ]
        assert history[-1].ok is True
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=4,
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    claims = store.list_payloads(object_type=ObjectType.CLAIM)
    assert any(
        item.get("content") == "周三晚间安排存在需要后续协调的并行事实。"
        for item in claims
    )


@pytest.mark.parametrize("mode", ["revise", "retract"])
def test_derivation_revision_and_retraction_require_and_accept_new_grounding(tmp_path, mode):
    store, index = _world(tmp_path)
    old_leaf = _observation(
        store,
        "obs_c14_old",
        value="用户曾说每天喝茶。",
        dimension="dim:preference",
    )
    old_claim = CognitionWritebackService(store=store, index=index).commit_claim(
        ClaimWriteRequest(
            content="用户当前每天喝茶。",
            evidence_refs=(old_leaf,),
            confidence=0.8,
            dimension="dim:user_understanding",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    new_leaf = _observation(
        store,
        "obs_c14_new",
        value="用户现在明确说已经不喝茶了。",
        dimension="dim:preference",
        at=NOW + timedelta(minutes=5),
    )
    summary_ref = _summary(
        store,
        f"sum_c14_{mode}",
        (new_leaf,),
        dimension="dim:preference",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)

    def model(snapshot):
        if not snapshot.capability_history:
            arguments = {
                "target_ref": {
                    "object_id": old_claim.claim_id,
                    "revision": 1,
                },
                "reason": "新的明确用户事实改变了旧认知。",
                "evidence_refs": [new_leaf.model_dump(mode="json")],
            }
            if mode == "revise":
                arguments["replacement_content"] = "用户当前明确表示已经不喝茶。"
                call_name = "revise_claim"
            else:
                call_name = "retract_claim"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(name=call_name, arguments=arguments),
                )
            )
        assert snapshot.capability_history[-1].ok is True
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    latest = store.get_payload(old_claim.claim_id)
    assert latest["revision"] == 2
    if mode == "revise":
        assert latest["content"] == "用户当前明确表示已经不喝茶。"
        assert latest["status"] == "active"
    else:
        assert latest["status"] == "retracted"


def test_old_ai_claim_via_summary_cannot_self_ground_new_claim(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_old_fact",
        value="用户曾经明确说过更喜欢安静的工作环境。",
        dimension="dim:conversation",
    )
    old_claim = CognitionWritebackService(store=store, index=index).commit_claim(
        ClaimWriteRequest(
            content="用户曾表达过对安静工作环境的偏好。",
            evidence_refs=(leaf,),
            confidence=0.8,
            dimension="dim:user_understanding",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    summary_ref = _summary(
        store,
        "sum_c14_ai_recursion",
        (ObjectRef(object_id=old_claim.claim_id, revision=1),),
        dimension="dim:user_understanding",
    )
    scheduler = CognitiveDerivationScheduler(store=store, index=index)
    scheduled = scheduler.ensure(summary_ref)
    assert scheduled.lineage.classification is DerivedLineageClass.MIXED
    assert scheduled.lineage.grounding_leaf_refs == ()
    assert scheduled.eligible is False
    assert scheduled.wake is None
    manual = _manual_wake(store, index, summary_ref)

    before_claims = len(store.list_payloads(object_type=ObjectType.CLAIM))

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "把旧 AI Claim 再总结一遍不能生成新的自证认知。",
                            "evidence_refs": [summary_ref.model_dump(mode="json")],
                            "confidence": 0.9,
                            "dimension": "dim:user_understanding",
                        },
                    ),
                )
            )
        failed = snapshot.capability_history[-1]
        assert failed.ok is False
        assert failed.error_code == "CAPABILITY_EXECUTION_ERROR"
        assert "leaf-grounded evidence closure rejected" in failed.error_message
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=manual.wake_id,
            revision=manual.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert len(store.list_payloads(object_type=ObjectType.CLAIM)) == before_claims


def test_t28_assistant_only_summary_is_rejected_but_user_leaf_can_ground_cognition(tmp_path):
    store, index = _world(tmp_path)
    turn = ConversationIngestor(store).commit_turn(
        session_id="c14-t28",
        turn_index=1,
        user_text="我明确说我喜欢 X。",
        assistant_text="我来重复：你喜欢 X。",
        occurred_at=NOW,
    )
    user_ref = ObjectRef(object_id=turn.user_observation_id, revision=1)
    assistant_ref = ObjectRef(object_id=turn.assistant_observation_id, revision=1)

    assistant_summary = _summary(
        store,
        "sum_c14_assistant_only",
        (assistant_ref,),
        dimension="dim:user_ai_interaction",
    )
    scheduler = CognitiveDerivationScheduler(store=store, index=index)
    assistant_route = scheduler.ensure(assistant_summary)
    assert assistant_route.eligible is False
    assert assistant_route.lineage.classification is DerivedLineageClass.AI_COGNITION_ONLY
    manual = _manual_wake(store, index, assistant_summary)

    def assistant_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": AIWorldDomain.USER_UNDERSTANDING.value,
                            "statement": "用户喜欢 X。",
                            "evidence_refs": [assistant_summary.model_dump(mode="json")],
                            "confidence": 0.95,
                        },
                    ),
                )
            )
        assert snapshot.capability_history[-1].ok is False
        assert "leaf-grounded evidence closure rejected" in (
            snapshot.capability_history[-1].error_message
        )
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=assistant_model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=manual.wake_id, revision=manual.revision),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert runtime.ai_world.current(domains=[AIWorldDomain.USER_UNDERSTANDING]) == ()

    user_summary = _summary(
        store,
        "sum_c14_user_only",
        (user_ref,),
        dimension="dim:user_ai_interaction",
        at=NOW + timedelta(minutes=40),
    )
    user_route = _schedule(store, index, user_summary)

    def user_model(snapshot):
        history = snapshot.capability_history
        if len(history) == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": user_summary.object_id,
                            "revision": user_summary.revision,
                        },
                    ),
                )
            )
        if len(history) == 1:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": user_ref.object_id,
                            "revision": user_ref.revision,
                        },
                    ),
                )
            )
        if len(history) == 2:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": AIWorldDomain.USER_UNDERSTANDING.value,
                            "statement": "用户明确表达过喜欢 X。",
                            "evidence_refs": [user_ref.model_dump(mode="json")],
                            "confidence": 0.95,
                        },
                    ),
                )
            )
        assert history[-1].ok is True
        return ModelDirective(silence=True)

    runtime2 = FusedTurnRuntime(store=store, index=index, model_handler=user_model)
    result2 = runtime2.run_wake(
        wake_ref=ObjectRef(
            object_id=user_route.wake.wake_id,
            revision=user_route.wake.revision,
        ),
        now=NOW + timedelta(minutes=50),
    )
    assert result2.runtime is not None and result2.runtime.silenced is True
    current = runtime2.ai_world.current(domains=[AIWorldDomain.USER_UNDERSTANDING])
    assert len(current) == 1
    assert current[0].statement == "用户明确表达过喜欢 X。"


@pytest.mark.parametrize("case", ["missing", "cross_subject"])
def test_derivation_grounding_missing_unknown_and_cross_subject_fail_closed(tmp_path, case):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_valid_anchor",
        value="有效的本用户事实。",
        dimension="dim:test",
    )
    summary_ref = _summary(
        store,
        f"sum_c14_fail_closed_{case}",
        (leaf,),
        dimension="dim:test",
    )
    scheduled = _schedule(store, index, summary_ref)

    if case == "missing":
        bad_ref = ObjectRef(object_id="missing_c14_evidence", revision=1)
    else:
        bad_ref = _observation(
            store,
            "obs_c14_foreign",
            value="另一个用户的事实。",
            dimension="dim:test",
            subject_id="user_2",
            at=NOW + timedelta(minutes=2),
        )

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "这条认知不得越过闭包边界。",
                            "evidence_refs": [bad_ref.model_dump(mode="json")],
                            "confidence": 0.8,
                            "dimension": "dim:test_cognition",
                        },
                    ),
                )
            )
        failed = snapshot.capability_history[-1]
        assert failed.ok is False
        assert "leaf-grounded evidence closure rejected" in failed.error_message
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    before_claims = len(store.list_payloads(object_type=ObjectType.CLAIM))
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert len(store.list_payloads(object_type=ObjectType.CLAIM)) == before_claims


def test_strategy_cognition_can_close_through_real_operation_outcome_case(tmp_path):
    store, index = _world(tmp_path)
    observation = Observation(
        object_id="obs_c14_outcome_request",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:c14-runtime",
        source_kind="conversation",
        modality="text",
        value="把确认后的周报发给团队。",
        metadata={"dimension": "dim:user_ai_interaction", "role": "user"},
    )
    action = Action(
        object_id="action_c14_real",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=1)),
        learned_at=NOW + timedelta(minutes=1),
        recorded_at=NOW + timedelta(minutes=1),
        created_by="test:c14-runtime",
        execution_id="exec-c14-real",
        action_type="send_team_message",
        action_status=ActionStatus.COMPLETED,
        payload={"channel": "team"},
        expected_outcome="团队收到消息",
    )
    outcome = Outcome(
        object_id="outcome_c14_real",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=2)),
        learned_at=NOW + timedelta(minutes=2),
        recorded_at=NOW + timedelta(minutes=2),
        created_by="test:c14-runtime",
        action_ref=ObjectRef(object_id=action.object_id, revision=1),
        outcome_state="completed",
        payload={"delivery": "accepted"},
        evidence_refs=[ObjectRef(object_id=observation.object_id, revision=1)],
    )
    _commit(
        store,
        [observation, action, outcome],
        source_class=SourceClass.PLATFORM,
        tag="real-outcome",
    )
    index.catch_up()

    # Intentionally unchanged by Card A: OperationExperience has no explicit
    # dimension contract yet. Card B must repair production; do not fixture around it.
    experience = PeriodicReviewService(store=store, index=index).commit_operation_experience(
        OperationExperienceRequest(
            problem_type="external_delivery",
            method_path=("propose", "authorize", "wait_for_outcome"),
            result_summary="真实平台 Outcome 确认投放完成。",
            positive_case_refs=(ObjectRef(object_id=outcome.object_id, revision=1),),
        ),
        learned_at=NOW + timedelta(minutes=3),
    )
    exp_ref = ObjectRef(object_id=experience.experience_id, revision=experience.revision)
    summary_ref = _summary(
        store,
        "sum_c14_strategy_case",
        (exp_ref,),
        dimension="dim:ai_strategy",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)
    assert scheduled.lineage.classification is DerivedLineageClass.MIXED
    assert ObjectRef(object_id=outcome.object_id, revision=1) in (
        scheduled.lineage.grounding_leaf_refs
    )

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": AIWorldDomain.STRATEGY.value,
                            "statement": "外部动作应以真实 Outcome 作为已完成判断依据。",
                            "evidence_refs": [summary_ref.model_dump(mode="json")],
                            "confidence": 0.9,
                            "scope_key": "external_action.outcome_grounding",
                        },
                    ),
                )
            )
        assert snapshot.capability_history[-1].ok is True
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    strategy = runtime.ai_world.current(domains=[AIWorldDomain.STRATEGY])
    assert any(
        item.statement == "外部动作应以真实 Outcome 作为已完成判断依据。"
        for item in strategy
    )


def test_silence_completes_wake_without_semantic_write(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_silence",
        value="今天的记录没有形成新的长期认知。",
        dimension="dim:daily",
    )
    summary_ref = _summary(
        store,
        "sum_c14_silence",
        (leaf,),
        dimension="dim:daily",
    )
    scheduled = _schedule(store, index, summary_ref)
    before = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in (
            ObjectType.CLAIM,
            ObjectType.OPERATION_EXPERIENCE,
            ObjectType.OUTCOME,
        )
    }

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None
    assert result.runtime.silenced is True
    assert result.runtime.capability_history == ()
    assert result.delivery_response is None
    assert result.wake.state == "completed"
    after = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in before
    }
    assert after == before


C14_ALLOWED_SIDE_EFFECTS = frozenset(
    {
        "commit_claim",
        "commit_ai_world_claim",
        "revise_claim",
        "retract_claim",
    }
)

C14_DENIED_SIDE_EFFECTS = (
    "propose_entity",
    "revise_entity",
    "upsert_relation",
    "propose_dimension",
    "transition_dimension",
    "propose_goal",
    "transition_goal",
    "create_task",
    "transition_task",
    "create_attention_watch",
    "propose_action",
    "form_event",
    "transition_event",
    "commit_operation_experience",
    "record_communication_experience",
    "propose_cognitive_policy",
    "update_cognitive_policy",
    "rollback_cognitive_policy",
)


def _authorization_snapshot(runtime: FusedTurnRuntime, wake_source: WakeSource) -> RuntimeSnapshot:
    return RuntimeSnapshot(
        user_input="authorization probe",
        wake_reason=wake_source.value,
        cockpit={},
        capability_catalog=tuple(runtime.registry.catalog()),
        capability_history=(),
        round_index=0,
        remaining_tool_rounds=1,
    )


def test_derivation_side_effect_authorization_is_explicit_default_deny(tmp_path):
    store, index = _world(tmp_path)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    snapshot = _authorization_snapshot(runtime, WakeSource.COGNITIVE_DERIVATION)

    registered_side_effects = {
        item["name"]
        for item in runtime.registry.catalog()
        if item["side_effecting"]
    }
    assert C14_ALLOWED_SIDE_EFFECTS <= registered_side_effects

    for name in registered_side_effects:
        spec = runtime.registry.get_spec(name)
        allowed = runtime._authorize_side_effect(
            spec,
            CapabilityCall(name=name),
            snapshot,
        )
        assert allowed is (name in C14_ALLOWED_SIDE_EFFECTS)

    future_side_effect = CapabilitySpec(
        name="future_side_effect_escape_probe",
        description="Future side-effect capability used to prove C14 default deny.",
        kind=CapabilityKind.WRITE,
    )
    assert future_side_effect.side_effecting is True
    assert runtime._authorize_side_effect(
        future_side_effect,
        CapabilityCall(name=future_side_effect.name),
        snapshot,
    ) is False

    for item in runtime.registry.catalog():
        if item["side_effecting"]:
            continue
        spec = runtime.registry.get_spec(item["name"])
        assert runtime._authorize_side_effect(
            spec,
            CapabilityCall(name=spec.name),
            snapshot,
        ) is True


@pytest.mark.parametrize("capability_name", C14_DENIED_SIDE_EFFECTS)
def test_derivation_denies_non_cognition_side_effects_before_world_write(
    tmp_path,
    capability_name,
):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        f"obs_c14_deny_{capability_name}",
        value="用于验证 C14 side-effect 授权边界的真实用户事实。",
        dimension="dim:c14_authorization",
    )
    summary_ref = _summary(
        store,
        f"sum_c14_deny_{capability_name}",
        (leaf,),
        dimension="dim:c14_authorization",
    )
    scheduled = _schedule(store, index, summary_ref)
    observed = {}

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            observed["world_revision_before_denied_call"] = int(
                store.current_world_revision()
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(name=capability_name, arguments={}),
                )
            )
        denied = history[-1]
        assert denied.name == capability_name
        assert denied.ok is False
        assert denied.error_code == "CAPABILITY_NOT_AUTHORIZED"
        assert int(store.current_world_revision()) == observed[
            "world_revision_before_denied_call"
        ]
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert result.runtime.capability_history[-1].error_code == "CAPABILITY_NOT_AUTHORIZED"


@pytest.mark.parametrize(
    "capability_name",
    (
        "propose_entity",
        "revise_entity",
        "upsert_relation",
        "propose_dimension",
        "transition_dimension",
        "propose_goal",
        "transition_goal",
        "create_task",
        "transition_task",
        "create_attention_watch",
        "propose_action",
        "form_event",
        "transition_event",
    ),
)
def test_user_interaction_keeps_existing_side_effect_authorization(
    tmp_path,
    capability_name,
):
    store, index = _world(tmp_path)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    snapshot = _authorization_snapshot(runtime, WakeSource.USER_INTERACTION)
    spec = runtime.registry.get_spec(capability_name)
    assert runtime._authorize_side_effect(
        spec,
        CapabilityCall(name=capability_name),
        snapshot,
    ) is True


@pytest.mark.parametrize(
    "capability_name",
    (
        "commit_operation_experience",
        "commit_claim",
        "commit_ai_world_claim",
        "revise_claim",
        "retract_claim",
        "propose_cognitive_policy",
        "update_cognitive_policy",
        "rollback_cognitive_policy",
    ),
)
def test_periodic_review_keeps_existing_side_effect_authorization(
    tmp_path,
    capability_name,
):
    store, index = _world(tmp_path)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(silence=True),
    )
    snapshot = _authorization_snapshot(runtime, WakeSource.PERIODIC_REVIEW)
    spec = runtime.registry.get_spec(capability_name)
    assert runtime._authorize_side_effect(
        spec,
        CapabilityCall(name=capability_name),
        snapshot,
    ) is True


def test_loop_repro_twelve_sibling_derivations_coalesce_without_losing_contract(
    tmp_path,
):
    store, index = _world(tmp_path)
    scheduled = []
    summary_refs = []
    for offset in range(12):
        leaf = _observation(
            store,
            f"obs_c14_loop_burst_{offset}",
            value=f"mechanical sibling fact {offset}",
            dimension=f"dim:loop:{offset}",
            at=NOW + timedelta(seconds=offset),
        )
        summary_ref = _summary(
            store,
            f"sum_c14_loop_burst_{offset}",
            (leaf,),
            dimension=f"dim:loop:{offset}",
            at=NOW + timedelta(minutes=10, seconds=offset),
        )
        summary_refs.append(summary_ref)
        scheduled.append(_schedule(store, index, summary_ref))

    seen = {"model_calls": 0}

    def model(snapshot):
        seen["model_calls"] += 1
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        bundle = snapshot.cockpit["task_context"]["cognitive_derivation_bundle"]
        assert bundle["member_count"] == 12
        assert {
            (item["summary_ref"]["object_id"], item["summary_ref"]["revision"])
            for item in bundle["members"]
        } == {(ref.object_id, ref.revision) for ref in summary_refs}
        assert {
            (item["wake_ref"]["object_id"], item["wake_ref"]["revision"])
            for item in bundle["members"]
        } == {
            (item.wake.wake_id, item.wake.revision)
            for item in scheduled
        }
        return ModelDirective(
            response="C14 bundle background response must not be user-delivered.",
            **_usage(snapshot),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        attention_scheduling_policy=AttentionSchedulingPolicy(
            background_batch_window_seconds=60,
            background_bundle_max_wakes=16,
        ),
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled[0].wake.wake_id,
            revision=scheduled[0].wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )

    assert seen["model_calls"] == 1
    bundle_payload = store.get_payload(result.wake_ref.object_id)
    assert bundle_payload["wake_source"] == WakeSource.ATTENTION_BUNDLE.value
    assert bundle_payload["metadata"]["attention_bundle"]["member_count"] == 12
    assert result.wake.state == "completed"
    assert result.delivery_response is None
    assert result.delivery_suppressed is True
    for item in scheduled:
        assert runtime.wake_bus.current_wake(item.wake.wake_id).wake_state.value == "merged"

    calls = runtime.metering.list_model_calls(
        subject_id="user_1",
        wake_id=result.wake_ref.object_id,
    )
    assert len(calls) == 1
    assert calls[0].wake_reason == WakeSource.COGNITIVE_DERIVATION.value


def test_loop_repro_direct_c14_attention_bundle_preserves_effective_execution_reason(
    tmp_path,
):
    store, index = _world(tmp_path)
    scheduled = []
    for offset in range(2):
        leaf = _observation(
            store,
            f"obs_c14_loop_contract_{offset}",
            value=f"contract sibling {offset}",
            dimension=f"dim:contract:{offset}",
            at=NOW + timedelta(seconds=offset),
        )
        summary_ref = _summary(
            store,
            f"sum_c14_loop_contract_{offset}",
            (leaf,),
            dimension=f"dim:contract:{offset}",
            at=NOW + timedelta(minutes=10, seconds=offset),
        )
        scheduled.append(_schedule(store, index, summary_ref))

    observed = {}

    def model(snapshot):
        observed["wake_reason"] = snapshot.wake_reason
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        assert snapshot.cockpit["task_context"]["cognitive_derivation_bundle"]["member_count"] == 2
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    bundled = runtime.attention_router.bundle_pending(
        now=NOW + timedelta(minutes=30),
        window_seconds=60,
        max_wakes=16,
        anchor_wake_id=scheduled[0].wake.wake_id,
    )
    assert bundled is not None and bundled.member_count == 2

    result = runtime.run_wake(
        wake_ref=ObjectRef(object_id=bundled.wake_id, revision=bundled.revision),
        now=NOW + timedelta(minutes=30),
    )
    assert observed["wake_reason"] == WakeSource.COGNITIVE_DERIVATION.value
    assert result.wake.state == "completed"


def test_loop_repro_tool_round_budget_exhaustion_keeps_c14_wake_resumable(
    tmp_path,
):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_loop_tool_budget",
        value="budget recovery fact",
        dimension="dim:budget",
    )
    summary_ref = _summary(
        store,
        "sum_c14_loop_tool_budget",
        (leaf,),
        dimension="dim:budget",
    )
    scheduled = _schedule(store, index, summary_ref)

    def model(snapshot):
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={"query": "budget recovery fact", "limit": 1},
                ),
            ),
            **_usage(snapshot),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=0,
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )

    assert result.runtime is not None
    assert result.runtime.termination_reason == "tool_round_budget_exhausted"
    assert result.wake.state == "queued"
    assert runtime.wake_bus.current_wake(
        scheduled.wake.wake_id
    ).wake_state.value == "queued"


def _commit_loop_budget(
    store,
    *,
    object_id: str,
    max_wakes: int | None = None,
    max_model_calls: int | None = None,
    on_exceed: BudgetOnExceed = BudgetOnExceed.CHECKPOINT,
) -> None:
    policy = BudgetPolicy(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:c14-loop",
        scope=BudgetScope.BACKGROUND_DAY,
        max_wakes=max_wakes,
        max_model_calls=max_model_calls,
        on_exceed=on_exceed,
    )
    _commit(
        store,
        [policy],
        source_class=SourceClass.PLATFORM,
        tag=f"budget:{object_id}",
    )


def _two_c14_siblings(
    store,
    index,
    *,
    prefix: str,
    first_extra_source_refs: tuple[ObjectRef, ...] = (),
):
    items = []
    for offset in range(2):
        leaf = _observation(
            store,
            f"obs_{prefix}_{offset}",
            value=f"{prefix} factual leaf {offset}",
            dimension=f"dim:{prefix}:{offset}",
            at=NOW + timedelta(seconds=offset),
        )
        source_refs = (leaf, *first_extra_source_refs) if offset == 0 else (leaf,)
        summary_ref = _summary(
            store,
            f"sum_{prefix}_{offset}",
            source_refs,
            dimension=f"dim:{prefix}:{offset}",
            at=NOW + timedelta(minutes=10, seconds=offset),
        )
        items.append((leaf, summary_ref, _schedule(store, index, summary_ref)))
    return items


@pytest.mark.parametrize(
    "capability_name",
    (
        "form_event",
        "propose_goal",
        "create_task",
        "propose_entity",
        "propose_action",
    ),
)
def test_loop_bundle_cannot_launder_c14_into_broader_side_effects(
    tmp_path,
    capability_name,
):
    store, index = _world(tmp_path)
    siblings = _two_c14_siblings(
        store,
        index,
        prefix=f"loop_deny_{capability_name}",
    )

    def model(snapshot):
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        assert (
            snapshot.cockpit["task_context"]["cognitive_derivation_bundle"][
                "member_count"
            ]
            == 2
        )
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(name=capability_name, arguments={}),
                ),
                **_usage(snapshot),
            )
        denied = snapshot.capability_history[-1]
        assert denied.name == capability_name
        assert denied.ok is False
        assert denied.error_code == "CAPABILITY_NOT_AUTHORIZED"
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=2,
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=siblings[0][2].wake.wake_id,
            revision=siblings[0][2].wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert result.runtime.capability_history[-1].error_code == (
        "CAPABILITY_NOT_AUTHORIZED"
    )
    assert result.delivery_response is None


def test_loop_c14_does_not_mix_with_default_background_bundle(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_homogeneous_c14",
        value="C14 factual leaf",
        dimension="dim:loop:homogeneous",
    )
    summary_ref = _summary(
        store,
        "sum_loop_homogeneous_c14",
        (leaf,),
        dimension="dim:loop:homogeneous",
    )
    c14 = _schedule(store, index, summary_ref)
    ordinary = CognitiveDerivationScheduler(
        store=store,
        index=index,
    ).wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="test.loop.ordinary",
            observed_at=NOW + timedelta(minutes=10, seconds=1),
            evidence_refs=(leaf,),
            priority=50,
            dedupe_key="test:loop:ordinary",
            attention_class=AttentionClass.BACKGROUND,
        )
    )

    def model(snapshot):
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        assert "cognitive_derivation" in snapshot.cockpit["task_context"]
        assert "cognitive_derivation_bundle" not in snapshot.cockpit["task_context"]
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=c14.wake.wake_id,
            revision=c14.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.wake.state == "completed"
    assert runtime.wake_bus.current_wake(ordinary.wake_id).wake_state.value in {
        "new",
        "queued",
    }
    bundles = [
        item
        for item in store.list_payloads(object_type=ObjectType.WAKE)
        if item.get("wake_source") == WakeSource.ATTENTION_BUNDLE.value
    ]
    assert bundles == []


def test_loop_model_round_budget_exhaustion_requeues_c14_wake(tmp_path):
    store, index = _world(tmp_path)
    _commit_loop_budget(
        store,
        object_id="budget_loop_model_round",
        max_model_calls=1,
    )
    leaf = _observation(
        store,
        "obs_loop_model_round",
        value="model budget factual leaf",
        dimension="dim:loop:budget",
    )
    summary_ref = _summary(
        store,
        "sum_loop_model_round",
        (leaf,),
        dimension="dim:loop:budget",
    )
    scheduled = _schedule(store, index, summary_ref)

    def model(snapshot):
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": summary_ref.object_id,
                        "revision": summary_ref.revision,
                    },
                ),
            ),
            **_usage(snapshot),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=4,
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None
    assert result.runtime.termination_reason == "model_round_budget_exhausted"
    assert result.wake.state == "queued"
    latest = runtime.wake_bus.current_wake(scheduled.wake.wake_id)
    assert latest.metadata["runtime_incomplete_reason"] == (
        "model_round_budget_exhausted"
    )


def test_loop_capability_call_budget_exhaustion_requeues_c14_wake(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_cap_budget",
        value="capability budget factual leaf",
        dimension="dim:loop:budget",
    )
    summary_ref = _summary(
        store,
        "sum_loop_cap_budget",
        (leaf,),
        dimension="dim:loop:budget",
    )
    scheduled = _schedule(store, index, summary_ref)

    def model(snapshot):
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": summary_ref.object_id,
                        "revision": summary_ref.revision,
                    },
                ),
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": leaf.object_id,
                        "revision": leaf.revision,
                    },
                ),
            ),
            **_usage(snapshot),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=2,
    )
    runtime.cognitive_runtime.max_total_capability_calls = 1
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None
    assert result.runtime.termination_reason == (
        "capability_call_budget_exhausted"
    )
    assert result.wake.state == "queued"
    assert len(result.runtime.capability_history) == 1


def test_loop_unfinished_c14_bundle_survives_process_restart_with_all_members(
    tmp_path,
):
    store, index = _world(tmp_path)
    siblings = _two_c14_siblings(
        store,
        index,
        prefix="loop_bundle_restart",
    )

    def exhausting_model(snapshot):
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": siblings[0][1].object_id,
                        "revision": siblings[0][1].revision,
                    },
                ),
            ),
            **_usage(snapshot),
        )

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=exhausting_model,
        max_tool_rounds=0,
    )
    first = runtime_a.run_wake(
        wake_ref=ObjectRef(
            object_id=siblings[0][2].wake.wake_id,
            revision=siblings[0][2].wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"
    assert first.wake.state == "queued"

    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    observed = {}

    def resumed_model(snapshot):
        bundle = snapshot.cockpit["task_context"]["cognitive_derivation_bundle"]
        observed["wake_refs"] = {
            (item["wake_ref"]["object_id"], item["wake_ref"]["revision"])
            for item in bundle["members"]
        }
        observed["summary_refs"] = {
            (item["summary_ref"]["object_id"], item["summary_ref"]["revision"])
            for item in bundle["members"]
        }
        return ModelDirective(silence=True)

    runtime_b = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=resumed_model,
    )
    resumed = runtime_b.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=NOW + timedelta(minutes=31),
    )
    assert resumed.runtime is not None and resumed.runtime.silenced is True
    assert resumed.wake.state == "completed"
    assert observed["wake_refs"] == {
        (item[2].wake.wake_id, item[2].wake.revision)
        for item in siblings
    }
    assert observed["summary_refs"] == {
        (item[1].object_id, item[1].revision)
        for item in siblings
    }
    for _leaf, _summary_ref, scheduled in siblings:
        assert runtime_b.wake_bus.current_wake(
            scheduled.wake.wake_id
        ).wake_state.value == "merged"


def test_loop_partial_claim_then_budget_exhaust_restart_is_durable_and_idempotent(
    tmp_path,
):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_partial_claim",
        value="partial write factual leaf",
        dimension="dim:loop:partial",
    )
    summary_ref = _summary(
        store,
        "sum_loop_partial_claim",
        (leaf,),
        dimension="dim:loop:partial",
    )
    scheduled = _schedule(store, index, summary_ref)
    claim_args = {
        "content": "durable_partial_claim_marker_42",
        "evidence_refs": [leaf.model_dump(mode="json")],
        "confidence": 0.84,
        "dimension": "dim:loop:cognition",
    }

    def first_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments=claim_args,
                    ),
                ),
                **_usage(snapshot),
            )
        assert snapshot.capability_history[-1].ok is True
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={
                        "query": "durable_partial_claim_marker_42",
                        "limit": 5,
                    },
                ),
            ),
            **_usage(snapshot),
        )

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=1,
    )
    first = runtime_a.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"
    assert first.wake.state == "queued"
    claims_after_first = [
        item
        for item in store.list_payloads(object_type=ObjectType.CLAIM)
        if item.get("content") == claim_args["content"]
    ]
    assert len(claims_after_first) == 1
    durable_claim_id = claims_after_first[0]["object_id"]

    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()

    def resumed_model(snapshot):
        history = snapshot.capability_history
        if len(history) == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "durable_partial_claim_marker_42",
                            "limit": 5,
                        },
                    ),
                )
            )
        if len(history) == 1:
            assert durable_claim_id in str(history[-1].data)
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments=claim_args,
                    ),
                )
            )
        assert history[-1].ok is True
        assert durable_claim_id in str(history[-1].data)
        return ModelDirective(silence=True)

    runtime_b = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=resumed_model,
        max_tool_rounds=3,
    )
    resumed = runtime_b.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=NOW + timedelta(minutes=31),
    )
    assert resumed.runtime is not None and resumed.runtime.silenced is True
    assert resumed.wake.state == "completed"
    final_claims = [
        item
        for item in reopened.list_payloads(object_type=ObjectType.CLAIM)
        if item.get("content") == claim_args["content"]
    ]
    assert len(final_claims) == 1
    assert final_claims[0]["object_id"] == durable_claim_id
    assert final_claims[0]["revision"] == 1


def test_loop_background_budget_preflight_defer_then_next_window_recovers(
    tmp_path,
):
    store, index = _world(tmp_path)
    _commit_loop_budget(
        store,
        object_id="budget_loop_preflight_defer",
        max_wakes=1,
    )
    generic_leaf = _observation(
        store,
        "obs_loop_budget_consumer",
        value="mechanical budget consumer",
        dimension="dim:loop:budget",
    )
    calls = []

    def model(snapshot):
        calls.append(snapshot.wake_reason)
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    generic = runtime.wake_bus.emit(
        WakeSignalRequest(
            wake_source=WakeSource.WATCH_MATCH,
            rule_id="test.loop.budget.consumer",
            observed_at=NOW + timedelta(minutes=1),
            evidence_refs=(generic_leaf,),
            priority=50,
            dedupe_key="test:loop:budget:consumer",
            attention_class=AttentionClass.BACKGROUND,
        )
    )
    consumed = runtime.run_wake(
        wake_ref=ObjectRef(object_id=generic.wake_id, revision=generic.revision),
        now=NOW + timedelta(minutes=2),
    )
    assert consumed.wake.state == "completed"

    leaf = _observation(
        store,
        "obs_loop_budget_deferred",
        value="deferred C14 factual leaf",
        dimension="dim:loop:budget",
        at=NOW + timedelta(minutes=3),
    )
    summary_ref = _summary(
        store,
        "sum_loop_budget_deferred",
        (leaf,),
        dimension="dim:loop:budget",
        at=NOW + timedelta(minutes=4),
    )
    scheduled = _schedule(store, index, summary_ref)
    deferred = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=5),
    )
    assert deferred.runtime is None
    assert deferred.wake.state == "queued"
    assert calls == [WakeSource.WATCH_MATCH.value]

    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    runtime_after_restart = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=model,
    )
    recovered = runtime_after_restart.run_wake(
        wake_ref=ObjectRef(
            object_id=deferred.wake.wake_id,
            revision=deferred.wake.revision,
        ),
        now=NOW + timedelta(days=1, minutes=5),
    )
    assert recovered.runtime is not None and recovered.runtime.silenced is True
    assert recovered.wake.state == "completed"
    assert calls[-1] == WakeSource.COGNITIVE_DERIVATION.value


def test_loop_hard_deny_is_durable_nonsemantic_and_reconcile_does_not_storm(
    tmp_path,
):
    store, index = _world(tmp_path)
    _commit_loop_budget(
        store,
        object_id="budget_loop_hard_deny",
        max_wakes=0,
        on_exceed=BudgetOnExceed.HARD_DENY,
    )
    leaf = _observation(
        store,
        "obs_loop_hard_deny",
        value="hard deny factual leaf",
        dimension="dim:loop:budget",
    )
    summary_ref = _summary(
        store,
        "sum_loop_hard_deny",
        (leaf,),
        dimension="dim:loop:budget",
    )
    scheduled = _schedule(store, index, summary_ref)
    model_calls = 0

    def model(_snapshot):
        nonlocal model_calls
        model_calls += 1
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    denied = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert denied.runtime is None
    assert denied.wake.state == "suppressed"
    assert model_calls == 0
    before_claims = len(store.list_payloads(object_type=ObjectType.CLAIM))

    reconciled = runtime.cognitive_derivation.reconcile()
    exact = [
        item
        for item in reconciled.scheduled
        if item.summary_ref == summary_ref
    ]
    assert len(exact) == 1
    assert exact[0].wake.wake_id == scheduled.wake.wake_id
    assert exact[0].wake.state == "suppressed"
    assert model_calls == 0
    assert len(store.list_payloads(object_type=ObjectType.CLAIM)) == before_claims
    c14_wakes = [
        item
        for item in store.list_payloads(object_type=ObjectType.WAKE)
        if item.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    ]
    assert len(c14_wakes) == 1


def test_loop_wake_completion_is_lifecycle_only_not_semantic_evidence(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_lifecycle_only",
        value="lifecycle factual leaf",
        dimension="dim:loop:lifecycle",
    )
    summary_ref = _summary(
        store,
        "sum_loop_lifecycle_only",
        (leaf,),
        dimension="dim:loop:lifecycle",
    )
    scheduled = _schedule(store, index, summary_ref)
    before = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in (
            ObjectType.OBSERVATION,
            ObjectType.CLAIM,
            ObjectType.OPERATION_EXPERIENCE,
        )
    }
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(
            silence=True,
            **_usage(snapshot),
        ),
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.wake.state == "completed"
    after = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in before
    }
    assert after == before


def test_loop_periodic_review_and_c14_coexist_without_consuming_each_other(
    tmp_path,
):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_review_coexist",
        value="shared real-world anchor for independent schedulers",
        dimension="dim:loop:review",
    )
    summary_ref = _summary(
        store,
        "sum_loop_review_coexist",
        (leaf,),
        dimension="dim:loop:review",
    )
    scheduled = _schedule(store, index, summary_ref)
    reasons = []

    def model(snapshot):
        reasons.append(snapshot.wake_reason)
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    review_request = runtime.periodic_review.prepare_due_review(
        now=NOW + timedelta(minutes=20)
    )
    assert review_request is not None
    assert runtime.wake_bus.current_wake(
        scheduled.wake.wake_id
    ).wake_state.value in {"new", "queued"}

    c14_result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=21),
    )
    assert c14_result.wake.state == "completed"
    review_result = runtime.run_periodic_review(
        now=NOW + timedelta(minutes=22)
    )
    assert review_result is not None
    assert review_result.wake.state == "completed"
    assert WakeSource.COGNITIVE_DERIVATION.value in reasons
    assert WakeSource.PERIODIC_REVIEW.value in reasons
    assert (
        runtime.wake_bus.current_wake(scheduled.wake.wake_id).wake_state.value
        == "completed"
    )


def test_loop_new_runtime_recovers_exact_durable_ai_world_cognition(tmp_path):
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_loop_new_runtime",
        value="durable cognition grounding leaf",
        dimension="dim:loop:durable",
    )
    summary_ref = _summary(
        store,
        "sum_loop_new_runtime",
        (leaf,),
        dimension="dim:loop:durable",
    )
    scheduled = _schedule(store, index, summary_ref)
    marker = "durable_cognition_marker_9001"

    def model_a(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": AIWorldDomain.USER_UNDERSTANDING.value,
                            "statement": marker,
                            "evidence_refs": [leaf.model_dump(mode="json")],
                            "confidence": 0.91,
                        },
                    ),
                ),
                **_usage(snapshot),
            )
        assert snapshot.capability_history[-1].ok is True
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model_a,
        max_tool_rounds=2,
    )
    first = runtime_a.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.wake.state == "completed"
    current_a = runtime_a.ai_world.current(
        domains=[AIWorldDomain.USER_UNDERSTANDING]
    )
    durable = next(item for item in current_a if item.statement == marker)

    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    retrieval_trace = {}

    def fresh_model(snapshot):
        history = snapshot.capability_history
        assert snapshot.wake_reason == WakeSource.USER_INTERACTION.value
        continuity = snapshot.cockpit["task_context"]["conversation_continuity"]
        assert continuity["session_id"] == "c14-loop-fresh-session"
        assert continuity["recent_turn_count"] == 0
        if len(history) == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_ai_world",
                        arguments={
                            "domains": [
                                AIWorldDomain.USER_UNDERSTANDING.value,
                            ],
                            "limit": 20,
                        },
                    ),
                )
            )
        if len(history) == 1:
            assert history[-1].name == "read_ai_world"
            assert history[-1].ok is True
            matches = [
                item
                for item in history[-1].data
                if item.get("statement") == marker
            ]
            assert len(matches) == 1
            retrieval_trace["exact_ref"] = (
                matches[0]["object_id"],
                matches[0]["revision"],
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": marker, "limit": 10},
                    ),
                )
            )
        if len(history) == 2:
            assert history[-1].name == "search_world"
            assert history[-1].ok is True
            assert retrieval_trace["exact_ref"][0] in str(history[-1].data)
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": retrieval_trace["exact_ref"][0],
                            "revision": retrieval_trace["exact_ref"][1],
                        },
                    ),
                )
            )
        assert len(history) == 3
        assert history[-1].name == "inspect_world_object"
        assert history[-1].ok is True
        assert marker in str(history[-1].data)
        return ModelDirective(response="durable cognition retrieved")

    runtime_b = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=fresh_model,
    )
    assert runtime_b.cognitive_runtime.model_handler is fresh_model
    current_b = runtime_b.ai_world.current(
        domains=[AIWorldDomain.USER_UNDERSTANDING]
    )
    exact = next(item for item in current_b if item.statement == marker)
    assert (exact.object_id, exact.revision) == (
        durable.object_id,
        durable.revision,
    )

    fresh_turn = runtime_b.run_turn(
        session_id="c14-loop-fresh-session",
        turn_index=1,
        user_input="这是一个全新的会话，请只使用持久 AIOS 世界检查已有理解。",
        occurred_at=NOW + timedelta(hours=1),
        current_topic=None,
    )
    assert fresh_turn.runtime.response == "durable cognition retrieved"
    assert [item.name for item in fresh_turn.runtime.capability_history] == [
        "read_ai_world",
        "search_world",
        "inspect_world_object",
    ]
    assert retrieval_trace["exact_ref"] == (
        durable.object_id,
        durable.revision,
    )


def test_loop_bundle_keeps_grounded_cognition_writer_authorized(tmp_path):
    store, index = _world(tmp_path)
    siblings = _two_c14_siblings(
        store,
        index,
        prefix="loop_bundle_allowed_claim",
    )
    leaf = siblings[0][0]

    def model(snapshot):
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "bundle_grounded_claim_marker_77",
                            "evidence_refs": [leaf.model_dump(mode="json")],
                            "confidence": 0.8,
                            "dimension": "dim:loop:cognition",
                        },
                    ),
                ),
                **_usage(snapshot),
            )
        assert snapshot.capability_history[-1].name == "commit_claim"
        assert snapshot.capability_history[-1].ok is True
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=2,
    )
    result = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=siblings[0][2].wake.wake_id,
            revision=siblings[0][2].wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert result.runtime is not None and result.runtime.silenced is True
    assert any(
        item.get("content") == "bundle_grounded_claim_marker_77"
        for item in store.list_payloads(object_type=ObjectType.CLAIM)
    )


def test_loop_runtime_incomplete_individual_is_not_rebundled_after_partial_write(
    tmp_path,
):
    store, index = _world(tmp_path)
    leaf_a = _observation(
        store,
        "obs_loop_partial_rebundle_a",
        value="partial rebundle factual leaf A",
        dimension="dim:loop:partial_rebundle",
    )
    summary_a = _summary(
        store,
        "sum_loop_partial_rebundle_a",
        (leaf_a,),
        dimension="dim:loop:partial_rebundle",
        at=NOW + timedelta(minutes=10),
    )
    scheduled_a = _schedule(store, index, summary_a)
    claim_args = {
        "content": "partial_rebundle_claim_marker_314",
        "evidence_refs": [leaf_a.model_dump(mode="json")],
        "confidence": 0.83,
        "dimension": "dim:loop:cognition",
    }

    def first_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(name="commit_claim", arguments=claim_args),
                ),
                **_usage(snapshot),
            )
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={"query": "partial_rebundle_claim_marker_314", "limit": 5},
                ),
            ),
            **_usage(snapshot),
        )

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=1,
    )
    first = runtime_a.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled_a.wake.wake_id,
            revision=scheduled_a.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"
    assert first.wake.state == "queued"
    initial_claims = [
        item
        for item in store.list_payloads(object_type=ObjectType.CLAIM)
        if item.get("content") == claim_args["content"]
    ]
    assert len(initial_claims) == 1
    durable_claim_id = initial_claims[0]["object_id"]

    leaf_b = _observation(
        store,
        "obs_loop_partial_rebundle_b",
        value="partial rebundle factual leaf B",
        dimension="dim:loop:partial_rebundle",
        at=NOW + timedelta(seconds=1),
    )
    summary_b = _summary(
        store,
        "sum_loop_partial_rebundle_b",
        (leaf_b,),
        dimension="dim:loop:partial_rebundle",
        at=NOW + timedelta(minutes=10, seconds=1),
    )
    scheduled_b = _schedule(store, index, summary_b)

    observed = {}

    def resumed_model(snapshot):
        observed["has_bundle"] = (
            "cognitive_derivation_bundle"
            in snapshot.cockpit["task_context"]
        )
        history = snapshot.capability_history
        if len(history) == 0:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments=claim_args,
                    ),
                )
            )
        assert history[-1].ok is True
        assert durable_claim_id in str(history[-1].data)
        return ModelDirective(silence=True)

    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()
    runtime_b = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=resumed_model,
        max_tool_rounds=2,
    )
    resumed = runtime_b.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=NOW + timedelta(minutes=31),
    )

    assert observed["has_bundle"] is False
    assert resumed.runtime is not None and resumed.runtime.silenced is True
    assert resumed.wake.state == "completed"
    assert runtime_b.wake_bus.current_wake(
        scheduled_b.wake.wake_id
    ).wake_state.value in {"new", "queued"}
    final_claims = [
        item
        for item in reopened.list_payloads(object_type=ObjectType.CLAIM)
        if item.get("content") == claim_args["content"]
    ]
    assert len(final_claims) == 1
    assert final_claims[0]["object_id"] == durable_claim_id


def test_loop_runtime_incomplete_usage_counts_against_other_background_wakes(
    tmp_path,
):
    store, index = _world(tmp_path)
    _commit_loop_budget(
        store,
        object_id="budget_loop_incomplete_global_usage",
        max_model_calls=1,
    )
    leaf_a = _observation(
        store,
        "obs_loop_incomplete_budget_a",
        value="unfinished model call consumes global background budget",
        dimension="dim:loop:budget",
    )
    summary_a = _summary(
        store,
        "sum_loop_incomplete_budget_a",
        (leaf_a,),
        dimension="dim:loop:budget",
        at=NOW + timedelta(minutes=10),
    )
    scheduled_a = _schedule(store, index, summary_a)
    model_calls = {"count": 0}

    def model(snapshot):
        model_calls["count"] += 1
        request_id = f"c14-loop-global-budget-{model_calls['count']}"
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": summary_a.object_id,
                        "revision": summary_a.revision,
                    },
                ),
            ),
            usage=ModelUsage(
                total_tokens=12,
                input_tokens=8,
                output_tokens=4,
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
            provenance=ModelCallProvenance(
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=0,
    )
    first = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled_a.wake.wake_id,
            revision=scheduled_a.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.runtime is not None
    assert first.wake.state == "queued"
    assert model_calls["count"] == 1

    leaf_b = _observation(
        store,
        "obs_loop_incomplete_budget_b",
        value="second background opportunity must see first call spend",
        dimension="dim:loop:budget",
        at=NOW + timedelta(minutes=2),
    )
    summary_b = _summary(
        store,
        "sum_loop_incomplete_budget_b",
        (leaf_b,),
        dimension="dim:loop:budget",
        at=NOW + timedelta(minutes=12),
    )
    scheduled_b = _schedule(store, index, summary_b)

    second = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled_b.wake.wake_id,
            revision=scheduled_b.wake.revision,
        ),
        now=NOW + timedelta(minutes=31),
    )
    assert second.runtime is None
    assert second.wake.state == "queued"
    assert model_calls["count"] == 1
    status = runtime.background_budget_gate.status(
        now=NOW + timedelta(minutes=31)
    )
    assert status["used_model_calls"] == 1


def test_loop_completed_retry_keeps_prior_attempt_model_calls_in_budget_status(
    tmp_path,
):
    store, index = _world(tmp_path)
    _commit_loop_budget(
        store,
        object_id="budget_loop_completed_retry_usage",
        max_model_calls=3,
    )
    leaf = _observation(
        store,
        "obs_loop_completed_retry_usage",
        value="retry metering factual leaf",
        dimension="dim:loop:budget",
    )
    summary_ref = _summary(
        store,
        "sum_loop_completed_retry_usage",
        (leaf,),
        dimension="dim:loop:budget",
    )
    scheduled = _schedule(store, index, summary_ref)

    def first_model(snapshot):
        request_id = "c14-loop-completed-retry-first"
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="inspect_world_object",
                    arguments={
                        "object_id": summary_ref.object_id,
                        "revision": summary_ref.revision,
                    },
                ),
            ),
            usage=ModelUsage(
                total_tokens=11,
                input_tokens=7,
                output_tokens=4,
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
            provenance=ModelCallProvenance(
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
        )

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=0,
    )
    first = runtime_a.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"
    assert first.wake.state == "queued"

    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()

    def second_model(snapshot):
        request_id = "c14-loop-completed-retry-second"
        return ModelDirective(
            silence=True,
            usage=ModelUsage(
                total_tokens=13,
                input_tokens=9,
                output_tokens=4,
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
            provenance=ModelCallProvenance(
                provider="test-provider",
                model="resident-test-model",
                request_id=request_id,
            ),
        )

    runtime_b = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=second_model,
    )
    second = runtime_b.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=NOW + timedelta(minutes=31),
    )
    assert second.runtime is not None and second.runtime.silenced is True
    assert second.wake.state == "completed"

    records = runtime_b.metering.list_model_calls(
        subject_id="user_1",
        wake_id=scheduled.wake.wake_id,
    )
    assert len(records) == 2
    status = runtime_b.background_budget_gate.status(
        now=NOW + timedelta(minutes=32)
    )
    assert status["used_wakes"] == 1
    assert status["used_model_calls"] == 2
    assert status["used_tokens"] == 24


def test_cg001_resumed_c14_uses_first_start_as_model_visible_read_cut(tmp_path):
    """A resumed C14 execution must not read T2 facts while writing cognition at T1."""
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_cg001_c14_t1_leaf",
        value="cg001 c14 grounding leaf",
        dimension="dim:cg001:c14",
        at=NOW,
    )
    summary_ref = _summary(
        store,
        "sum_cg001_c14",
        (leaf,),
        dimension="dim:cg001:c14",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)
    t1 = NOW + timedelta(minutes=30)
    t2 = t1 + timedelta(minutes=5)

    def first_model(snapshot):
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={"query": "cg001 c14 first pass", "limit": 1},
                ),
            ),
            **_usage(snapshot),
        )

    first_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=0,
    )
    first = first_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=t1,
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"

    late = _observation(
        store,
        "obs_cg001_c14_t2_late",
        value="cg001 c14 late temporal marker gamma",
        dimension="dim:cg001:c14",
        at=t2,
    )
    late_cognition_marker = "cg001 c14 T2 cognition must not enter T1 cockpit"
    AIWorldCognitionService(store=store, index=index).commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement=late_cognition_marker,
            evidence_refs=(late,),
            confidence=0.9,
            scope_key="cg001.c14.late",
            tags=("core_context",),
        ),
        learned_at=t2,
    )
    index.catch_up()
    seen = {}

    def resumed_model(snapshot):
        history = snapshot.capability_history
        assert late_cognition_marker not in str(snapshot.cockpit["ai_identity"])
        derivation = snapshot.cockpit["task_context"]["cognitive_derivation"]
        assert late_cognition_marker not in str(derivation["current_ai_world"])
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "cg001 c14 late temporal marker gamma",
                            "limit": 5,
                        },
                    ),
                ),
                **_usage(snapshot),
            )
        if len(history) == 1:
            search = history[-1]
            assert search.ok is True
            assert late.object_id not in {
                item["object_id"] for item in search.data
            }
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "cg001 resumed C14 write remains pinned to T1",
                            "evidence_refs": [leaf.model_dump(mode="json")],
                            "confidence": 0.8,
                            "dimension": "dim:cg001:cognition",
                        },
                    ),
                ),
                **_usage(snapshot),
            )
        written = history[-1]
        assert written.ok is True
        seen["claim_id"] = written.data["claim_id"]
        return ModelDirective(silence=True, **_usage(snapshot))

    resumed_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=resumed_model,
    )
    resumed = resumed_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=t2,
    )

    assert resumed.runtime is not None
    assert resumed.runtime.silenced is True
    written_payload = store.get_payload(seen["claim_id"])
    assert datetime.fromisoformat(
        str(written_payload["learned_at"]).replace("Z", "+00:00")
    ) == t1



def test_cg001_corrective_resumed_c14_lineage_excludes_t2_dependency_and_leaf(
    tmp_path,
):
    """Synthetic fixture: resumed T1 C14 lineage must exclude later T2 support."""
    store, index = _world(tmp_path)
    # Synthetic T1 sources are all declared by the Summary and its exact Dependency closure.
    t1_leaf = _observation(
        store,
        "obs_cg001_corrective_t1_leaf",
        value="cg001 corrective T1 grounded leaf",
        dimension="dim:cg001:corrective",
        at=NOW,
    )
    t1_dependency_leaf = _observation(
        store,
        "obs_cg001_corrective_t1_dependency_leaf",
        value="cg001 corrective synthetic T1 support leaf",
        dimension="dim:cg001:corrective",
        at=NOW + timedelta(minutes=5),
    )
    summary_ref = _summary(
        store,
        "sum_cg001_corrective",
        (t1_leaf, t1_dependency_leaf),
        dimension="dim:cg001:corrective",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)
    t1 = NOW + timedelta(minutes=30)
    t2 = t1 + timedelta(minutes=5)

    def first_model(snapshot):
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={"query": "cg001 corrective first pass", "limit": 1},
                ),
            ),
            **_usage(snapshot),
        )

    first_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=0,
    )
    first = first_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=t1,
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"

    late_leaf = _observation(
        store,
        "obs_cg001_corrective_t2_leaf",
        value="cg001 corrective T2-only support leaf",
        dimension="dim:cg001:corrective",
        at=t2,
    )
    late_dependency = Dependency(
        object_id="dep_cg001_corrective_t2_support",
        subject_id="user_1",
        learned_at=t2,
        recorded_at=t2,
        created_by="test:cg001:corrective",
        dependent_ref=summary_ref,
        dependency_ref=late_leaf,
        dependency_type="summary_uses_source",
    )
    _commit(
        store,
        [late_dependency],
        source_class=SourceClass.MAINTENANCE,
        tag="cg001-corrective-late-dependency",
    )
    index.catch_up()

    observed = {}

    def resumed_model(snapshot):
        observed["callback_entered"] = True
        lineage = snapshot.cockpit["task_context"]["cognitive_derivation"][
            "runtime_derived_lineage"
        ]
        observed["lineage"] = lineage
        lineage_text = str(lineage)
        assert late_dependency.object_id not in lineage_text
        assert late_leaf.object_id not in lineage_text
        assert t1_leaf.object_id in lineage_text
        assert t1_dependency_leaf.object_id in lineage_text
        return ModelDirective(silence=True, **_usage(snapshot))

    resumed_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=resumed_model,
    )
    resumed = resumed_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=t2,
    )

    assert observed.get("callback_entered") is True
    assert resumed.runtime is not None and resumed.runtime.silenced is True
    assert t1_leaf.object_id in str(observed["lineage"])
    assert t1_dependency_leaf.object_id in str(observed["lineage"])


def test_cg001_corrective_resumed_c14_bundle_lineage_excludes_t2_support(
    tmp_path,
):
    """Synthetic bundle fixture uses the same T1-cut lineage reader on resume."""
    store, index = _world(tmp_path)
    # Synthetic T1 support is included before Summary creation, preserving exact provenance closure.
    t1_dependency_leaf = _observation(
        store,
        "obs_cg001_corrective_bundle_t1_dependency_leaf",
        value="cg001 corrective synthetic bundle T1 support leaf",
        dimension="dim:cg001_corrective_bundle:0",
        at=NOW + timedelta(minutes=5),
    )
    siblings = _two_c14_siblings(
        store,
        index,
        prefix="cg001_corrective_bundle",
        first_extra_source_refs=(t1_dependency_leaf,),
    )
    t1_leaf, target_summary, _scheduled = siblings[0]
    index.catch_up()
    t1 = NOW + timedelta(minutes=30)
    t2 = t1 + timedelta(minutes=5)

    def first_model(snapshot):
        bundle = snapshot.cockpit["task_context"]["cognitive_derivation_bundle"]
        assert bundle["member_count"] == 2
        return ModelDirective(
            capability_calls=(
                CapabilityCall(
                    name="search_world",
                    arguments={"query": "cg001 bundle first pass", "limit": 1},
                ),
            ),
            **_usage(snapshot),
        )

    first_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=first_model,
        max_tool_rounds=0,
    )
    first = first_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=siblings[0][2].wake.wake_id,
            revision=siblings[0][2].wake.revision,
        ),
        now=t1,
    )
    assert first.runtime is not None
    assert first.runtime.termination_reason == "tool_round_budget_exhausted"

    late_leaf = _observation(
        store,
        "obs_cg001_corrective_bundle_t2_leaf",
        value="cg001 corrective bundle T2-only support leaf",
        dimension="dim:cg001_corrective_bundle:0",
        at=t2,
    )
    late_dependency = Dependency(
        object_id="dep_cg001_corrective_bundle_t2_support",
        subject_id="user_1",
        learned_at=t2,
        recorded_at=t2,
        created_by="test:cg001:corrective:bundle",
        dependent_ref=target_summary,
        dependency_ref=late_leaf,
        dependency_type="summary_uses_source",
    )
    _commit(
        store,
        [late_dependency],
        source_class=SourceClass.MAINTENANCE,
        tag="cg001-corrective-bundle-late-dependency",
    )
    index.catch_up()

    observed = {}

    def resumed_model(snapshot):
        observed["callback_entered"] = True
        bundle = snapshot.cockpit["task_context"]["cognitive_derivation_bundle"]
        target = next(
            item
            for item in bundle["members"]
            if item["summary_ref"]["object_id"] == target_summary.object_id
        )
        lineage = target["runtime_derived_lineage"]
        observed["lineage"] = lineage
        lineage_text = str(lineage)
        assert late_dependency.object_id not in lineage_text
        assert late_leaf.object_id not in lineage_text
        assert t1_leaf.object_id in lineage_text
        assert t1_dependency_leaf.object_id in lineage_text
        return ModelDirective(silence=True, **_usage(snapshot))

    resumed_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=resumed_model,
    )
    resumed = resumed_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=first.wake.wake_id,
            revision=first.wake.revision,
        ),
        now=t2,
    )

    assert observed.get("callback_entered") is True
    assert resumed.runtime is not None and resumed.runtime.silenced is True
    assert t1_leaf.object_id in str(observed["lineage"])
    assert t1_dependency_leaf.object_id in str(observed["lineage"])



def test_c14_t2_confirmed_garbage_still_rejects_summary_and_suppresses_wake(
    tmp_path,
):
    """Synthetic regression: T1 provenance cannot revive a T2-confirmed garbage source."""
    store, index = _world(tmp_path)
    leaf = _observation(
        store,
        "obs_c14_t2_confirmed_garbage",
        value="Synthetic expired one-off source that must never become durable memory.",
        dimension="dim:cg001:garbage",
        at=NOW,
    )
    summary_ref = _summary(
        store,
        "sum_c14_t2_confirmed_garbage",
        (leaf,),
        dimension="dim:cg001:garbage",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)

    t2 = NOW + timedelta(minutes=30)
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic claim used only to anchor a garbage-review audit.",
            evidence_refs=(leaf,),
            confidence=0.9,
            dimension="dim:cg001:garbage",
        ),
        learned_at=t2,
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(leaf,),
        candidate_reason="Synthetic one-off source is not durable memory.",
        submitted_at=t2 + timedelta(minutes=1),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="Synthetic independent second pass confirms this source is garbage.",
        reviewed_at=t2 + timedelta(minutes=2),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim.claim_id,
        revision=2,
    )
    index.catch_up()

    current_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    summary_payload = store.get_payload(
        summary_ref.object_id,
        revision=summary_ref.revision,
    )
    assert current_admission.is_admitted(
        summary_ref.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    ) is False

    callback_calls = []

    def model(snapshot):
        callback_calls.append(snapshot.wake_reason)
        return ModelDirective(silence=True, **_usage(snapshot))

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    suppressed = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=t2 + timedelta(minutes=3),
    )
    assert suppressed.runtime is None
    assert suppressed.delivery_suppressed is True
    assert suppressed.wake is not None
    assert suppressed.wake.wake_state.value == "suppressed"
    assert callback_calls == []


def test_core_context_empty_world_has_complete_empty_domain_shape(tmp_path):
    store, index = _world(tmp_path)
    context = AIWorldCognitionService(store=store, index=index).core_context()

    assert context == {
        "user_understanding": [],
        "relationship": [],
        "self": [],
    }


@pytest.mark.parametrize(
    ("domain", "expected_domain"),
    [
        (AIWorldDomain.USER_UNDERSTANDING, "user_understanding"),
        (AIWorldDomain.SELF, "self"),
    ],
)
def test_core_context_single_owner_keeps_other_domains_empty_and_filters_untagged_claims(
    tmp_path,
    domain,
    expected_domain,
):
    store, index = _world(tmp_path)
    service = AIWorldCognitionService(store=store, index=index)
    tagged_id = _commit_core_context_fixture_claim(
        store,
        index,
        service,
        domain=domain,
        suffix=f"single_tagged_{domain.value}",
        tags=("core_context",),
    )
    untagged_id = _commit_core_context_fixture_claim(
        store,
        index,
        service,
        domain=domain,
        suffix=f"single_untagged_{domain.value}",
        tags=(),
    )

    context = service.core_context()

    assert set(context) == {"user_understanding", "relationship", "self"}
    assert [item["object_id"] for item in context[expected_domain]] == [tagged_id]
    assert untagged_id not in {
        item["object_id"]
        for items in context.values()
        for item in items
    }
    for key in {"user_understanding", "relationship", "self"} - {expected_domain}:
        assert context[key] == []


def test_core_context_keeps_both_user_and_ai_self_domains_without_inventing_relationships(
    tmp_path,
):
    store, index = _world(tmp_path)
    service = AIWorldCognitionService(store=store, index=index)
    user_claim_id = _commit_core_context_fixture_claim(
        store,
        index,
        service,
        domain=AIWorldDomain.USER_UNDERSTANDING,
        suffix="dual_user",
        tags=("core_context",),
    )
    self_claim_id = _commit_core_context_fixture_claim(
        store,
        index,
        service,
        domain=AIWorldDomain.SELF,
        suffix="dual_self",
        tags=("core_context",),
    )

    context = service.core_context()

    assert set(context) == {"user_understanding", "relationship", "self"}
    assert [item["object_id"] for item in context["user_understanding"]] == [
        user_claim_id
    ]
    assert context["relationship"] == []
    assert [item["object_id"] for item in context["self"]] == [self_claim_id]


def test_core_context_does_not_swallow_partition_errors(tmp_path, monkeypatch):
    store, index = _world(tmp_path)
    service = AIWorldCognitionService(store=store, index=index)

    def fail_partition(**_kwargs):
        raise RuntimeError("synthetic_test_only core context store failure")

    monkeypatch.setattr(service, "_current_partitioned", fail_partition)
    with pytest.raises(RuntimeError, match="synthetic_test_only core context store failure"):
        service.core_context()


@pytest.mark.parametrize(
    ("domain", "expected_subject", "expected_dimension"),
    [
        (AIWorldDomain.USER_UNDERSTANDING, "user_1", "dim:ai_user_understanding"),
        (AIWorldDomain.SELF, AI_SELF_SUBJECT_ID, "dim:ai_self"),
    ],
)
def test_c14_maintains_user_and_ai_self_dimensions_and_next_chat_reads_current_revision(
    tmp_path,
    domain,
    expected_subject,
    expected_dimension,
):
    store, index = _world(tmp_path)
    conversation = ConversationIngestor(store)
    turn = conversation.commit_turn(
        session_id=f"c14-{domain.value}-maintenance-evidence",
        turn_index=1,
        user_text="你之前遇到类似问题时太快下结论了，之后先核对事实。",
        assistant_text="我之前会先给结论；之后会先核对事实和来源。",
        occurred_at=NOW,
    )
    user_ref = ObjectRef(object_id=turn.user_observation_id, revision=1)
    assistant_ref = ObjectRef(object_id=turn.assistant_observation_id, revision=1)

    initial_statement = (
        "我在类似问题上会先给出结论，再核对事实。"
        if domain is AIWorldDomain.SELF
        else "用户反馈模型在类似问题上应先核对事实和来源。"
    )
    initial = AIWorldCognitionService(store=store, index=index).commit(
        AIWorldClaimRequest(
            domain=domain,
            statement=initial_statement,
            evidence_refs=(user_ref, assistant_ref),
            confidence=0.78,
            scope_key="judgment.pacing",
            tags=("core_context",),
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    claim_id = initial.claim.claim_id
    summary_ref = _summary(
        store,
        f"sum_c14_{domain.value}_maintenance",
        (user_ref, assistant_ref),
        dimension="dim:user_ai_interaction",
        at=NOW + timedelta(minutes=10),
    )
    scheduled = _schedule(store, index, summary_ref)
    revised_statement = (
        "我在类似问题上容易过快下结论，应先核对事实和来源。"
        if domain is AIWorldDomain.SELF
        else "用户希望模型遇到类似问题时先核对事实和来源。"
    )
    snapshots = []

    def model(snapshot):
        snapshots.append(snapshot)
        if snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value:
            assert snapshot.cockpit["task_context"]["cognitive_derivation"]["summary_ref"] == (
                summary_ref.model_dump(mode="json")
            )
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="revise_claim",
                            arguments={
                                "target_ref": {"object_id": claim_id, "revision": 1},
                                "reason": "本轮用户纠正和实际回应共同维护 AIOS 的连续认知。",
                                "evidence_refs": [
                                    user_ref.model_dump(mode="json"),
                                    assistant_ref.model_dump(mode="json"),
                                ],
                                "replacement_content": revised_statement,
                                "confidence": 0.95,
                            },
                        ),
                    )
                )
            revised = snapshot.capability_history[-1]
            assert revised.ok is True
            assert revised.data["new_revision"] == 2
            return ModelDirective(silence=True)

        current_items = snapshot.cockpit["ai_identity"][domain.value]
        current = next(item for item in current_items if item["object_id"] == claim_id)
        assert current["revision"] == 2
        assert current["subject_id"] == expected_subject
        assert current["dimension"] == expected_dimension
        assert current["statement"] == revised_statement
        response = (
            "我会按更新后的自我认知先核验事实与来源。"
            if domain is AIWorldDomain.SELF
            else "我会按更新后的用户理解先核验事实与来源。"
        )
        return ModelDirective(response=response)

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    wake = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=30),
    )
    assert wake.runtime is not None and wake.runtime.silenced is True
    latest = store.get_payload(claim_id)
    assert latest["revision"] == 2
    assert latest["subject_id"] == expected_subject
    assert latest["metadata"]["dimension"] == expected_dimension
    assert latest["content"] == revised_statement

    # Reopen the durable World after the C14 write. The following ordinary
    # session must load this exact owner-scoped revision and its evidence set.
    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()
    persisted = reopened.get_payload(claim_id)
    assert persisted["revision"] == 2
    assert persisted["subject_id"] == expected_subject
    assert persisted["metadata"]["dimension"] == expected_dimension
    assert persisted["content"] == revised_statement
    support_refs = persisted["support_evidence_set_refs"]
    assert len(support_refs) == 1
    support = reopened.get_payload(
        support_refs[0]["object_id"],
        revision=support_refs[0]["revision"],
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in support["member_refs"]
    } == {
        (user_ref.object_id, 1),
        (assistant_ref.object_id, 1),
    }
    assert persisted["metadata"]["revision_evidence_set_ref"] == support_refs[0]

    # A subsequent ordinary user interaction contributes fresh evidence and
    # maintains the same owner-scoped Claim again (revision 2 -> 3).
    followup_turn = ConversationIngestor(reopened).commit_turn(
        session_id=f"c14-{domain.value}-maintenance-followup-evidence",
        turn_index=1,
        user_text="补充反馈：这次请先逐项核对新增证据，再给出结论。",
        assistant_text="收到，我会先核对新增证据，再给出结论。",
        occurred_at=NOW + timedelta(minutes=50),
    )
    followup_refs = (
        ObjectRef(object_id=followup_turn.user_observation_id, revision=1),
        ObjectRef(object_id=followup_turn.assistant_observation_id, revision=1),
    )
    reopened_index.catch_up()
    second_statement = (
        "我会先核对新增证据，再给出结论。"
        if domain is AIWorldDomain.SELF
        else "用户希望模型先核对新增证据，再给出结论。"
    )

    def continuation_model(snapshot):
        if not snapshot.capability_history:
            current_items = snapshot.cockpit["ai_identity"][domain.value]
            current = next(item for item in current_items if item["object_id"] == claim_id)
            assert current["revision"] == 2
            assert current["subject_id"] == expected_subject
            assert current["dimension"] == expected_dimension
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {"object_id": claim_id, "revision": 2},
                            "reason": "新的会话反馈继续校准同一主体的持续认知。",
                            "evidence_refs": [ref.model_dump(mode="json") for ref in followup_refs],
                            "replacement_content": second_statement,
                            "confidence": 0.97,
                        },
                    ),
                )
            )
        revised_again = snapshot.capability_history[-1]
        assert revised_again.name == "revise_claim"
        assert revised_again.ok is True
        assert revised_again.data["previous_revision"] == 2
        assert revised_again.data["new_revision"] == 3
        return ModelDirective(response="持续认知已根据新一轮证据再次更新。")

    continuation_runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=continuation_model,
    )
    continuation = continuation_runtime.run_turn(
        session_id=f"c14-{domain.value}-maintenance-followup",
        turn_index=1,
        user_input="根据这轮反馈继续维护对应认知。",
        current_topic="持续认知维护",
        occurred_at=NOW + timedelta(minutes=55),
    )
    assert continuation.runtime.response == "持续认知已根据新一轮证据再次更新。"
    current_v3 = reopened.get_payload(claim_id)
    assert current_v3["revision"] == 3
    assert current_v3["subject_id"] == expected_subject
    assert current_v3["metadata"]["dimension"] == expected_dimension
    assert current_v3["content"] == second_statement
    support_v3_ref = current_v3["support_evidence_set_refs"][0]
    support_v3 = reopened.get_payload(
        support_v3_ref["object_id"],
        revision=support_v3_ref["revision"],
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in support_v3["member_refs"]
    } == {
        (followup_refs[0].object_id, 1),
        (followup_refs[1].object_id, 1),
    }
    assert current_v3["metadata"]["revision_evidence_set_ref"] == support_v3_ref

    # A third process restart and a distinct chat session must load revision 3.
    final_store = SQLiteWorldStore(tmp_path / "world.db")
    final_index = WorldSearchIndex(tmp_path / "world.db", store=final_store)
    final_index.rebuild()
    final_persisted = final_store.get_payload(claim_id)
    assert final_persisted["revision"] == 3
    assert final_persisted["subject_id"] == expected_subject
    assert final_persisted["metadata"]["dimension"] == expected_dimension
    assert final_persisted["content"] == second_statement
    final_support_ref = final_persisted["support_evidence_set_refs"][0]
    final_support = final_store.get_payload(
        final_support_ref["object_id"],
        revision=final_support_ref["revision"],
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in final_support["member_refs"]
    } == {
        (followup_refs[0].object_id, 1),
        (followup_refs[1].object_id, 1),
    }

    def final_chat_model(snapshot):
        snapshots.append(snapshot)
        current_items = snapshot.cockpit["ai_identity"][domain.value]
        other_domain = (
            AIWorldDomain.USER_UNDERSTANDING
            if domain is AIWorldDomain.SELF
            else AIWorldDomain.SELF
        )
        other_items = snapshot.cockpit["ai_identity"][other_domain.value]
        assert claim_id not in {item["object_id"] for item in other_items}
        current = next(item for item in current_items if item["object_id"] == claim_id)
        assert current["revision"] == 3
        assert current["subject_id"] == expected_subject
        assert current["dimension"] == expected_dimension
        assert current["statement"] == second_statement
        response = (
            "新会话已读取第三版 AI Self 持续认知。"
            if domain is AIWorldDomain.SELF
            else "新会话已读取第三版 User Understanding 持续认知。"
        )
        return ModelDirective(response=response)

    final_runtime = FusedTurnRuntime(
        store=final_store,
        index=final_index,
        model_handler=final_chat_model,
    )
    final_chat = final_runtime.run_turn(
        session_id=f"c14-{domain.value}-maintenance-revision-three",
        turn_index=1,
        user_input="继续执行当前任务。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=60),
    )
    expected_response = (
        "新会话已读取第三版 AI Self 持续认知。"
        if domain is AIWorldDomain.SELF
        else "新会话已读取第三版 User Understanding 持续认知。"
    )
    assert final_chat.runtime.response == expected_response
    assert len(snapshots) == 3



@pytest.mark.parametrize(
    (
        "domain",
        "expected_subject",
        "expected_dimension",
        "summary_dimension",
        "summary_owner",
    ),
    [
        (
            AIWorldDomain.USER_UNDERSTANDING,
            "user_1",
            "dim:ai_user_understanding",
            "dim:user_ai_interaction",
            "user_1",
        ),
        (
            AIWorldDomain.SELF,
            AI_SELF_SUBJECT_ID,
            "dim:ai_self",
            AI_SELF_MAINTENANCE_DIMENSION,
            AI_SELF_SUBJECT_ID,
        ),
    ],
)
def test_multiscale_summary_auto_wake_revises_both_ai_world_owners_and_survives_restart(
    tmp_path,
    domain,
    expected_subject,
    expected_dimension,
    summary_dimension,
    summary_owner,
):
    """Join owner-local summary, C14 Wake dispatch, revision and fresh-chat reread."""
    from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

    store, index = _world(tmp_path)
    source_at = NOW - timedelta(days=3, hours=2)
    if domain is AIWorldDomain.SELF:
        first = _observation(
            store,
            "obs_c14_auto_self_first",
            value="我之前会先给结论，再核对事实。",
            dimension=summary_dimension,
            subject_id=AI_SELF_SUBJECT_ID,
            source_class=SourceClass.SENSOR,
            at=source_at,
        )
        followup = _observation(
            store,
            "obs_c14_auto_self_followup",
            value="我会先逐项核对证据和来源，再给出结论。",
            dimension=summary_dimension,
            subject_id=AI_SELF_SUBJECT_ID,
            source_class=SourceClass.SENSOR,
            at=source_at + timedelta(hours=1),
        )
        first_refs = (first,)
        followup_refs = (followup,)
    else:
        conversation = ConversationIngestor(store)
        first_turn = conversation.commit_turn(
            session_id="c14-auto-user_understanding",
            turn_index=1,
            user_text="在类似问题上，我之前倾向于过快得出结论。",
            assistant_text="我之前会先给结论，再核对事实。",
            occurred_at=source_at,
        )
        followup_turn = conversation.commit_turn(
            session_id="c14-auto-user_understanding",
            turn_index=2,
            user_text="补充反馈：之后请先逐项核对证据，再给出结论。",
            assistant_text="我会先逐项核对证据和来源，再给出结论。",
            occurred_at=source_at + timedelta(hours=1),
        )
        first_refs = (
            ObjectRef(object_id=first_turn.user_observation_id, revision=1),
            ObjectRef(object_id=first_turn.assistant_observation_id, revision=1),
        )
        followup_refs = (
            ObjectRef(object_id=followup_turn.user_observation_id, revision=1),
            ObjectRef(object_id=followup_turn.assistant_observation_id, revision=1),
        )

    initial_statement = (
        "我在类似问题上容易先给结论，再核对事实。"
        if domain is AIWorldDomain.SELF
        else "用户在类似问题上倾向于过快得出结论。"
    )
    initial = AIWorldCognitionService(store=store, index=index).commit(
        AIWorldClaimRequest(
            domain=domain,
            statement=initial_statement,
            evidence_refs=first_refs,
            confidence=0.82,
            scope_key="judgment.pacing",
            tags=("core_context",),
        ),
        learned_at=source_at + timedelta(minutes=5),
    )
    claim_id = initial.claim.claim_id
    revised_statement = (
        "我会先逐项核对证据和来源，再给出结论。"
        if domain is AIWorldDomain.SELF
        else "用户希望模型先逐项核对证据和来源，再给出结论。"
    )

    # This is the production multi-owner summary scheduler. For AI Self the
    # Summary and its C14 Wake are owned by ai_agent_self, not user_1.
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic {prepared.granularity} summary for {prepared.dimension}"
        ),
        subject_id="user_1",
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    scheduled_summaries = scheduler.run_due(
        now=NOW,
        scales=(SummaryScale.DAY,),
        dimensions=(summary_dimension,),
        max_jobs=8,
    )
    assert scheduled_summaries.failed == ()
    assert len(scheduled_summaries.commits) == 1
    summary_commit = scheduled_summaries.commits[0]
    summary = store.get_payload(
        summary_commit.object_id,
        revision=summary_commit.revision,
    )
    assert summary["subject_id"] == summary_owner
    assert summary["summary_status"] == SummaryStatus.CURRENT.value
    assert {
        (item["object_id"], item["revision"])
        for item in summary["source_refs"]
    } == {
        (item.object_id, int(item.revision or 0))
        for item in (*first_refs, *followup_refs)
    }

    summary_ref = ObjectRef(
        object_id=summary_commit.object_id,
        revision=summary_commit.revision,
    )
    owner_wakes = store.list_payloads(
        object_type=ObjectType.WAKE,
        subject_id=summary_owner,
    )
    wakes = [
        payload
        for payload in owner_wakes
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        and any(
            item.get("object_id") == summary_ref.object_id
            and item.get("revision") == summary_ref.revision
            for item in (payload.get("evidence_refs") or [])
        )
    ]
    assert len(wakes) == 1
    assert wakes[0]["subject_id"] == summary_owner

    snapshots = []

    def background_model(snapshot):
        snapshots.append(snapshot)
        assert snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        cognitive_task = snapshot.cockpit["task_context"]["cognitive_derivation"]
        assert cognitive_task["summary_ref"] == summary_ref.model_dump(mode="json")
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {"object_id": claim_id, "revision": 1},
                            "reason": "总结只是导航；修订依据仍绑定实际来源事实。",
                            "evidence_refs": [
                                item.model_dump(mode="json") for item in followup_refs
                            ],
                            "replacement_content": revised_statement,
                            "confidence": 0.96,
                        },
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.name == "revise_claim"
        assert result.ok is True
        assert result.data["previous_revision"] == 1
        assert result.data["new_revision"] == 2
        return ModelDirective(silence=True)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=background_model,
    )
    dispatched = runtime.dispatch_next_pending_wake(
        now=NOW + timedelta(minutes=20),
    )
    assert dispatched is not None
    assert dispatched.wake.wake_id == wakes[0]["object_id"]
    assert dispatched.runtime is not None
    assert dispatched.runtime.silenced is True
    # Attempts and C13 usage belong to the same private World owner as the Wake.
    owner_attempts = runtime.background_model_attempts.list_for_work(
        subject_id=summary_owner,
        work_kind="wake",
        work_id=wakes[0]["object_id"],
    )
    other_owner = "ai_agent_self" if summary_owner == "user_1" else "user_1"
    other_owner_attempts = runtime.background_model_attempts.list_for_work(
        subject_id=other_owner,
        work_kind="wake",
        work_id=wakes[0]["object_id"],
    )
    assert owner_attempts
    assert all(item.subject_id == summary_owner for item in owner_attempts)
    assert other_owner_attempts == ()
    owner_metering = runtime.metering.list_model_calls(
        subject_id=summary_owner,
        wake_id=wakes[0]["object_id"],
    )
    other_owner_metering = runtime.metering.list_model_calls(
        subject_id=other_owner,
        wake_id=wakes[0]["object_id"],
    )
    assert owner_metering
    assert len(owner_metering) == len(owner_attempts)
    assert all(
        item.subject_id == summary_owner
        and item.execution_class == "background"
        and item.wake_reason == WakeSource.COGNITIVE_DERIVATION.value
        for item in owner_metering
    )
    assert other_owner_metering == ()
    # C14 is silent background cognition, never a user-facing assistant delivery.
    assert dispatched.delivery_response is None
    revised = store.get_payload(claim_id)
    assert revised["revision"] == 2
    assert revised["subject_id"] == expected_subject
    assert revised["metadata"]["ai_domain"] == domain.value
    assert revised["metadata"]["dimension"] == expected_dimension
    assert revised["content"] == revised_statement
    support_ref = revised["support_evidence_set_refs"][0]
    support = store.get_payload(
        support_ref["object_id"],
        revision=support_ref["revision"],
    )
    assert {
        (item["object_id"], item["revision"])
        for item in support["member_refs"]
    } == {
        (item.object_id, int(item.revision or 0))
        for item in followup_refs
    }

    # A fresh process/store/runtime must recover the exact owner-scoped revision.
    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()
    persisted = reopened.get_payload(claim_id)
    assert persisted["revision"] == 2
    assert persisted["subject_id"] == expected_subject
    assert persisted["metadata"]["dimension"] == expected_dimension
    assert persisted["content"] == revised_statement

    def fresh_chat_model(snapshot):
        current = snapshot.cockpit["ai_identity"][domain.value]
        other_domain = (
            AIWorldDomain.SELF
            if domain is AIWorldDomain.USER_UNDERSTANDING
            else AIWorldDomain.USER_UNDERSTANDING
        )
        other = snapshot.cockpit["ai_identity"][other_domain.value]
        assert claim_id not in {item["object_id"] for item in other}
        exact = next(item for item in current if item["object_id"] == claim_id)
        assert exact["revision"] == 2
        assert exact["subject_id"] == expected_subject
        assert exact["dimension"] == expected_dimension
        assert exact["statement"] == revised_statement
        return ModelDirective(response="新会话已读取 owner-scoped 后台维护 revision 2。")

    fresh_runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=fresh_chat_model,
    )
    fresh_chat = fresh_runtime.run_turn(
        session_id=f"c14-auto-{domain.value}-fresh-session",
        turn_index=1,
        user_input="在新会话中继续当前工作。",
        occurred_at=NOW + timedelta(minutes=30),
    )
    assert fresh_chat.runtime.response == "新会话已读取 owner-scoped 后台维护 revision 2。"



def test_c14_wakes_follow_dynamic_dimension_lifecycle_and_suppress_stale_queue(
    tmp_path,
):
    from aios_core.contracts.enums import DimensionLifecycle
    from aios_core.dimensions import (
        DimensionProposalRequest,
        DimensionRegistryService,
        DimensionTransitionRequest,
    )

    dimension = "dim:synthetic_c14_lifecycle"
    store, index = _world(tmp_path)
    source_ref = _observation(
        store,
        "obs_c14_dynamic_lifecycle_source",
        value="Synthetic reality evidence for a dynamic C14 observation axis.",
        dimension="dim:user_ai_interaction",
        at=NOW,
    )
    registry = DimensionRegistryService(store=store, index=index)
    definition = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="Synthetic C14 lifecycle axis",
            description="A synthetic dynamic dimension used to verify lifecycle-aware C14 routing.",
            data_shape="evidence_grounded_temporal_observations",
            evidence_refs=(source_ref,),
            why_existing_dimensions_are_insufficient="The interaction source axis stores raw dialogue facts, not this independent longitudinal view.",
            continuity_rationale="Later evidence can extend this view over time.",
            user_value_rationale="It verifies that C14 follows the approved dimension lifecycle.",
            maintenance_cost_rationale="Only operational states receive summary and background cognition maintenance.",
            confidence=0.8,
        ),
        proposed_at=NOW + timedelta(minutes=1),
    )
    summary_source_ref = _observation(
        store,
        "obs_c14_dynamic_lifecycle_summary_source",
        value="Synthetic reality evidence inside the dynamic summary dimension.",
        dimension=dimension,
        at=NOW + timedelta(minutes=1, seconds=30),
    )
    summary_ref = _summary(
        store,
        "sum_c14_dynamic_lifecycle_anchor",
        (summary_source_ref,),
        dimension=dimension,
        at=NOW + timedelta(minutes=2),
    )
    c14 = CognitiveDerivationScheduler(store=store, index=index)

    candidate = c14.ensure(summary_ref)
    assert candidate.eligible is False
    assert candidate.reason == "summary_dimension_not_operational"
    assert candidate.wake is None

    trial = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic C14 lifecycle fixture enters evidence-backed trial.",
            evidence_refs=(source_ref,),
        ),
        changed_at=NOW + timedelta(minutes=3),
    )
    assert trial.new_lifecycle == DimensionLifecycle.TRIAL.value
    scheduled = c14.ensure(summary_ref)
    assert scheduled.eligible is True
    assert scheduled.wake is not None

    dormant = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.DORMANT,
            reason="Synthetic C14 lifecycle fixture pauses this observation axis.",
            evidence_refs=(source_ref,),
        ),
        changed_at=NOW + timedelta(minutes=4),
    )
    assert dormant.new_lifecycle == DimensionLifecycle.DORMANT.value
    paused = c14.ensure(summary_ref)
    assert paused.eligible is False
    assert paused.reason == "summary_dimension_not_operational"
    assert paused.wake is None

    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot)
        return ModelDirective(response="should not dispatch for a dormant dimension")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    dispatched = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=scheduled.wake.wake_id,
            revision=scheduled.wake.revision,
        ),
        now=NOW + timedelta(minutes=5),
    )
    assert dispatched.runtime is None
    assert dispatched.wake.state == "suppressed"
    assert dispatched.delivery_suppressed is True
    assert model_calls == []
    persisted_wake = store.get_payload(scheduled.wake.wake_id)
    assert persisted_wake["wake_state"] == "suppressed"
    assert persisted_wake["metadata"]["suppression_reason"] == "step0_model_block"
    assert "cognition_not_allowed" in persisted_wake["metadata"]["step0_reasons"]


def test_c14_rejects_confirmed_garbage_summary_and_suppresses_already_queued_wake(
    tmp_path,
):
    store, index = _world(tmp_path)
    garbage_source = _observation(
        store,
        "obs_c14_confirmed_garbage_source",
        value="Synthetic expired advertisement must not trigger cognition.",
        dimension="dim:test",
        source_class=SourceClass.SENSOR,
        at=NOW,
    )
    second_garbage_source = _observation(
        store,
        "obs_c14_confirmed_garbage_source_running",
        value="Second synthetic expired advertisement for running-Wake recovery.",
        dimension="dim:test",
        source_class=SourceClass.SENSOR,
        at=NOW + timedelta(minutes=1),
    )
    summary_ref = _summary(
        store,
        "sum_c14_confirmed_garbage_source",
        (garbage_source,),
        dimension="dim:test",
        at=NOW + timedelta(minutes=10),
    )
    second_summary_ref = _summary(
        store,
        "sum_c14_confirmed_garbage_source_running",
        (second_garbage_source,),
        dimension="dim:test",
        at=NOW + timedelta(minutes=10, seconds=1),
    )

    scheduler = CognitiveDerivationScheduler(store=store, index=index)
    queued = scheduler.ensure(summary_ref)
    running_queued = scheduler.ensure(second_summary_ref)
    assert queued.eligible is True and queued.wake is not None
    assert running_queued.eligible is True and running_queued.wake is not None
    running_receipt = scheduler.wake_bus.claim(
        running_queued.wake.wake_id,
        started_at=NOW + timedelta(minutes=11),
    )
    assert running_receipt.state == "running"
    assert len(_derivation_wakes(store)) == 2

    # The two-pass cleaning workflow creates the same durable retraction +
    # pinned evidence/dependency closure used by chat's source-admission gate.
    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="A synthetic expired advertisement was not durable memory.",
            evidence_refs=(garbage_source, second_garbage_source),
            confidence=1.0,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=11),
    )
    surviving_claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="This separate active Claim also cites the soon-to-be-excluded advertisement.",
            evidence_refs=(garbage_source,),
            confidence=0.98,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=11, seconds=30),
    )
    contaminated_relation = Relation(
        object_id="rel_c14_contaminated_claim",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=11, seconds=35)),
        learned_at=NOW + timedelta(minutes=11, seconds=35),
        recorded_at=NOW + timedelta(minutes=11, seconds=35),
        created_by="test:c14",
        left=ObjectRef(object_id=surviving_claim.claim_id, revision=1),
        relation_type="synthetic_reference",
        right=ObjectRef(object_id=second_garbage_source.object_id, revision=1),
        confidence=0.9,
    )
    _commit(
        store,
        [contaminated_relation],
        source_class=SourceClass.USER,
        tag="contaminated-relation",
    )
    ai_world_claim = AIWorldCognitionService(
        store=store,
        index=index,
        user_id="user_1",
    ).commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement="An AI-self maintenance claim must not outlive its excluded source.",
            evidence_refs=(garbage_source,),
            confidence=0.97,
            tags=("core_context",),
        ),
        learned_at=NOW + timedelta(minutes=11, seconds=45),
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(garbage_source, second_garbage_source),
        candidate_reason="synthetic expired advertisement used only for C14 admission regression",
        submitted_at=NOW + timedelta(minutes=12),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms the source is garbage",
        reviewed_at=NOW + timedelta(minutes=13),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim.claim_id,
        revision=2,
    )
    index.catch_up()

    # A selector-only EvidenceSet is a search recipe, not a persisted selection
    # of source records. Its dimension refs must not count as a source closure.
    selector_dimension = DimensionDefinition(
        object_id="dimdef_c14_selector_only_guard",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=13)),
        learned_at=NOW + timedelta(minutes=13),
        recorded_at=NOW + timedelta(minutes=13),
        created_by="test:c14-selector-only",
        name="Synthetic selector-only dimension",
        description="A dimension ref used only to identify a selection axis.",
        data_shape="synthetic",
    )
    _commit(
        store,
        [selector_dimension],
        source_class=SourceClass.USER,
        tag="selector-only-dimension",
    )
    selector_only = EvidenceSet(
        object_id="evs_c14_selector_only",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=14)),
        learned_at=NOW + timedelta(minutes=14),
        recorded_at=NOW + timedelta(minutes=14),
        created_by="test:c14-selector-only",
        purpose="Selector-only EvidenceSet must not be exposed as grounded evidence.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=NOW + timedelta(minutes=14),
            world_revision=int(store.current_world_revision()),
        ),
        selector=EvidenceSelector(
            selector_type="synthetic_dimension_filter",
            subject_id="user_1",
            time_range=TemporalExtent.point(NOW),
            dimension_refs=[
                ObjectRef(object_id=selector_dimension.object_id, revision=1)
            ],
            algorithm_version="test.v1",
        ),
        selection_method="test.selector_only.v1",
    )
    _commit(
        store,
        [selector_only],
        source_class=SourceClass.USER,
        tag="selector-only-evidence-set",
    )

    clean_source = _observation(
        store,
        "obs_c14_selector_dimension_not_evidence",
        value="Synthetic clean observation used only to test selector dimension typing.",
        dimension="dim:test",
        source_class=SourceClass.SENSOR,
        at=NOW + timedelta(minutes=15),
    )
    invalid_selector_evidence = EvidenceSet(
        object_id="evs_c14_selector_dimension_not_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=16)),
        learned_at=NOW + timedelta(minutes=16),
        recorded_at=NOW + timedelta(minutes=16),
        created_by="test:c14-selector-only",
        purpose="Dimension refs must identify DimensionDefinition objects, not observations.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=NOW + timedelta(minutes=16),
            world_revision=int(store.current_world_revision()),
        ),
        member_refs=[clean_source],
        selector=EvidenceSelector(
            selector_type="synthetic_dimension_filter",
            subject_id="user_1",
            time_range=TemporalExtent.point(NOW),
            dimension_refs=[clean_source],
            algorithm_version="test.v1",
        ),
        selection_method="test.selector_dimension_not_evidence.v1",
    )
    _commit(
        store,
        [invalid_selector_evidence],
        source_class=SourceClass.USER,
        tag="selector-dimension-not-evidence",
    )
    index.catch_up()

    # A historical turn replay or a second model pass cannot write a new Claim
    # from a source that is already excluded by the current confirmed-garbage
    # audit. This is enforced in the shared writeback service, not only in chat.
    with pytest.raises(ValueError, match="source admission policy"):
        CognitionWritebackService(
            store=store,
            index=index,
            subject_id="user_1",
        ).commit_claim(
            ClaimWriteRequest(
                content="A second claim must not resurrect a confirmed garbage advertisement.",
                evidence_refs=(garbage_source,),
                confidence=0.99,
                dimension="dim:test",
            ),
            learned_at=NOW + timedelta(minutes=14),
        )

    # The exact-ID chat inspection capabilities must share the same durable
    # source-admission boundary as search/recommendation. The pre-review
    # knowledge cut remains admissible because the independent confirmation
    # had not happened yet; the current cut must reject both exact-read routes.
    exact_reader = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    exact_reader._active_turn_time = NOW + timedelta(minutes=12, seconds=30)
    assert exact_reader._inspect_world_object(
        garbage_source.object_id,
        revision=garbage_source.revision,
    )["object_id"] == garbage_source.object_id
    assert exact_reader._retrieve_original_observation(
        second_garbage_source.object_id,
        revision=second_garbage_source.revision,
    )["object_id"] == second_garbage_source.object_id
    historical_claims = exact_reader._compare_claims(
        [{"object_id": claim.claim_id, "revision": 1}]
    )
    assert historical_claims[0]["claim"]["object_id"] == claim.claim_id

    historical_ai_self = exact_reader._read_ai_world(domains=("self",))
    assert any(item["object_id"] == ai_world_claim.claim.claim_id for item in historical_ai_self)

    exact_reader._active_turn_time = NOW + timedelta(minutes=20)
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._compare_claims(
            [{"object_id": claim.claim_id, "revision": 1}]
        )
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            garbage_source.object_id,
            revision=garbage_source.revision,
        )
    # This Claim remains active and was not itself retracted, but its pinned
    # EvidenceSet closure cites the source excluded by the independent review.
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            surviving_claim.claim_id,
            revision=1,
        )
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._compare_claims(
            [{"object_id": surviving_claim.claim_id, "revision": 1}]
        )
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            contaminated_relation.object_id,
            revision=1,
        )
    assert exact_reader._follow_relation(
        object_id=surviving_claim.claim_id,
    ) == []
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            surviving_claim.evidence_set_id,
            revision=1,
        )
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            selector_only.object_id,
            revision=1,
        )
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._inspect_world_object(
            invalid_selector_evidence.object_id,
            revision=1,
        )
    assert ai_world_claim.claim.claim_id not in {
        item["object_id"] for item in exact_reader._read_ai_world(domains=("self",))
    }
    with pytest.raises(ValueError, match="source admission policy"):
        exact_reader._retrieve_original_observation(
            second_garbage_source.object_id,
            revision=second_garbage_source.revision,
        )

    # New scheduling and restart reconciliation must use the same admission
    # decision as chat; a still-CURRENT historical Summary is not a C14 input.
    rejected = scheduler.ensure(summary_ref)
    assert rejected.eligible is False
    assert rejected.reason == "summary_source_not_admitted"
    assert rejected.wake is None
    reconciled = scheduler.reconcile()
    assert reconciled.examined == 2
    assert reconciled.scheduled == ()
    assert len(_derivation_wakes(store)) == 2

    # Both a queued Wake and a RUNNING Wake resumed after a crash are rechecked
    # at the real dispatch boundary.
    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot)
        return ModelDirective(response="must not run on a garbage-backed summary")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    dispatched = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=queued.wake.wake_id,
            revision=queued.wake.revision,
        ),
        now=NOW + timedelta(minutes=20),
    )
    assert dispatched.runtime is None
    assert dispatched.delivery_suppressed is True
    assert dispatched.wake.state == "suppressed"
    assert model_calls == []
    persisted_wake = store.get_payload(queued.wake.wake_id)
    assert persisted_wake["wake_state"] == "suppressed"
    assert "cognition_not_allowed" in persisted_wake["metadata"]["step0_reasons"]

    running_dispatched = runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=running_queued.wake.wake_id,
            revision=running_receipt.revision,
        ),
        now=NOW + timedelta(minutes=21),
    )
    assert running_dispatched.runtime is None
    assert running_dispatched.delivery_suppressed is True
    assert running_dispatched.wake.state == "suppressed"
    assert model_calls == []
    running_persisted = store.get_payload(running_queued.wake.wake_id)
    assert running_persisted["wake_state"] == "suppressed"
    assert "cognition_not_allowed" in running_persisted["metadata"]["step0_reasons"]
    assert store.get_payload(summary_ref.object_id, revision=summary_ref.revision)[
        "summary_status"
    ] == SummaryStatus.CURRENT.value
    assert store.get_payload(second_summary_ref.object_id, revision=second_summary_ref.revision)[
        "summary_status"
    ] == SummaryStatus.CURRENT.value

def test_normal_counter_evidence_and_historical_claim_replay_remain_admitted(tmp_path):
    store, index = _world(tmp_path)
    old_preference = _observation(
        store,
        "obs_c14_normal_correction_old_preference",
        value="User previously preferred concise answers.",
        dimension="dim:test",
        at=NOW,
    )
    current_preference = _observation(
        store,
        "obs_c14_normal_correction_new_preference",
        value="User now explicitly requests more detailed answers.",
        dimension="dim:test",
        at=NOW + timedelta(minutes=1),
    )
    writer = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    original = writer.commit_claim(
        ClaimWriteRequest(
            content="User prefers concise answers.",
            evidence_refs=(old_preference,),
            confidence=0.91,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    revision = CognitionRevisionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=original.claim_id, revision=1),
            mode="revise",
            reason="A newer direct user statement corrects the previous preference.",
            evidence_refs=(current_preference,),
            counter_evidence_refs=(old_preference,),
            replacement_content="User currently prefers more detailed answers.",
            confidence=0.98,
        ),
        changed_at=NOW + timedelta(minutes=3),
    )
    assert revision.previous_revision == 1
    assert revision.new_revision == 2

    current_claim = store.get_payload(original.claim_id, revision=2)
    counter_ref = current_claim["counter_evidence_set_refs"][-1]
    counter_set = store.get_payload(
        counter_ref["object_id"],
        revision=counter_ref["revision"],
    )
    assert counter_set["counter_refs"] == [
        {"object_id": old_preference.object_id, "revision": old_preference.revision}
    ]

    # An ordinary evidence-backed correction is not a garbage-review decision.
    # Its counter evidence remains readable, and the corrected Claim remains
    # admissible because no independent CONFIRMED garbage audit exists.
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    old_payload = store.get_payload(
        old_preference.object_id,
        revision=old_preference.revision,
    )
    assert admission.is_admitted(
        old_preference.object_id,
        ObjectType.OBSERVATION.value,
        old_payload,
    )
    assert admission.is_admitted(
        counter_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_set,
    ) is False
    assert admission.is_admitted(
        counter_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_set,
        allow_counter_only_audit=True,
    ) is True
    assert admission.is_admitted(
        original.claim_id,
        ObjectType.CLAIM.value,
        current_claim,
    )

    historical_claim_payload = store.get_payload(
        original.claim_id,
        revision=1,
    )
    # Historical Claim revisions are not ordinary current memory. They are
    # readable only through the explicit historical-comparison admission path.
    assert admission.is_admitted(
        original.claim_id,
        ObjectType.CLAIM.value,
        historical_claim_payload,
    ) is False
    assert admission.is_admitted(
        original.claim_id,
        ObjectType.CLAIM.value,
        historical_claim_payload,
        allow_historical_claim_revision=True,
    ) is True

    # The old Claim revision remains replayable at a pre-correction knowledge
    # cut, while the current cut can compare both immutable revisions.
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    runtime._active_turn_time = NOW + timedelta(minutes=2, seconds=30)
    historical = runtime._compare_claims(
        [{"object_id": original.claim_id, "revision": 1}]
    )
    assert historical[0]["claim"]["content"] == "User prefers concise answers."

    runtime._active_turn_time = NOW + timedelta(minutes=4)
    replayed = runtime._compare_claims(
        [
            {"object_id": original.claim_id, "revision": 1},
            {"object_id": original.claim_id, "revision": 2},
        ]
    )
    assert [item["claim"]["revision"] for item in replayed] == [1, 2]
    assert replayed[0]["claim"]["content"] == "User prefers concise answers."
    assert replayed[1]["claim"]["content"] == "User currently prefers more detailed answers."

    # Counter audit EvidenceSets remain outside T2' prompt projection and
    # ordinary chat search; clean positive support remains visible to T2'.
    prompt_evidence = runtime._t2_claim_evidence_context(current_claim)
    assert [item["object_id"] for item in prompt_evidence["support_evidence"]] == [
        current_preference.object_id
    ]
    assert prompt_evidence["counter_evidence"] == []
    assert prompt_evidence["context_evidence"] == []
    revise_search = runtime._search_world(str(counter_set["purpose"]))
    assert not any(
        item["object_id"] == counter_ref["object_id"] for item in revise_search
    )



def test_ordinary_retraction_counter_stays_out_of_prompt_and_search(tmp_path):
    store, index = _world(tmp_path)
    writer = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    # A normal retraction without a confirmed garbage-review candidate is an
    # auditable cognition correction, not a command to hide its counter source.
    ordinary_retraction_source = _observation(
        store,
        "obs_c14_normal_retraction_counter",
        value="A later direct statement justifies retracting a mistaken claim.",
        dimension="dim:test",
        at=NOW + timedelta(minutes=5),
    )
    mistaken_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="A deliberately mistaken synthetic claim.",
            evidence_refs=(ordinary_retraction_source,),
            confidence=0.72,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=6),
    )
    retraction = CognitionRevisionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=mistaken_claim.claim_id, revision=1),
            mode="retract",
            reason="Ordinary model correction without a garbage-review decision.",
            evidence_refs=(ordinary_retraction_source,),
        ),
        changed_at=NOW + timedelta(minutes=7),
    )
    assert retraction.mode == "retract"
    assert retraction.new_revision == 2
    retracted_claim = store.get_payload(mistaken_claim.claim_id, revision=2)
    assert retracted_claim["status"] == "retracted"
    retraction_evidence_ref = retracted_claim["metadata"]["revision_evidence_set_ref"]
    retraction_evidence = store.get_payload(
        retraction_evidence_ref["object_id"],
        revision=retraction_evidence_ref["revision"],
    )
    assert retraction_evidence["counter_refs"] == [
        {"object_id": ordinary_retraction_source.object_id,
         "revision": ordinary_retraction_source.revision}
    ]
    assert admission.is_admitted(
        ordinary_retraction_source.object_id,
        ObjectType.OBSERVATION.value,
        store.get_payload(
            ordinary_retraction_source.object_id,
            revision=ordinary_retraction_source.revision,
        ),
    )
    assert admission.is_admitted(
        retraction_evidence_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        retraction_evidence,
    ) is False
    assert admission.is_admitted(
        retraction_evidence_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        retraction_evidence,
        allow_counter_only_audit=True,
    ) is True
    assert admission.is_admitted(
        mistaken_claim.claim_id,
        ObjectType.CLAIM.value,
        store.get_payload(mistaken_claim.claim_id, revision=1),
    ) is False
    assert admission.is_admitted(
        mistaken_claim.claim_id,
        ObjectType.CLAIM.value,
        retracted_claim,
    ) is False
    retract_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    retract_runtime._active_turn_time = NOW + timedelta(minutes=8)
    retract_prompt = retract_runtime._t2_claim_evidence_context(retracted_claim)
    assert retract_prompt["counter_evidence"] == []
    assert retract_prompt["context_evidence"] == []
    retract_search = retract_runtime._search_world(str(retraction_evidence["purpose"]))
    assert not any(
        item["object_id"] == retraction_evidence_ref["object_id"]
        for item in retract_search
    )


def test_confirmed_garbage_can_remain_explicit_counter_evidence_without_resurfacing(
    tmp_path,
):
    store, index = _world(tmp_path)
    garbage_source = _observation(
        store,
        "obs_c14_garbage_used_only_as_counter_evidence",
        value="Synthetic expired advertisement later confirmed as garbage.",
        dimension="dim:test",
        source_class=SourceClass.SENSOR,
        at=NOW,
    )
    clean_source = _observation(
        store,
        "obs_c14_clean_support_after_garbage_review",
        value="A separate valid source supports the corrected preference.",
        dimension="dim:test",
        source_class=SourceClass.SENSOR,
        at=NOW + timedelta(minutes=1),
    )
    writer = CognitionWritebackService(store=store, index=index, subject_id="user_1")
    garbage_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="A synthetic claim supported by the expired advertisement.",
            evidence_refs=(garbage_source,),
            confidence=0.92,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(garbage_source,),
        candidate_reason="one-off expired synthetic advertisement",
        submitted_at=NOW + timedelta(minutes=3),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent review confirms this source is not durable memory",
        reviewed_at=NOW + timedelta(minutes=4),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    index.catch_up()

    # The garbage Observation cannot be used as positive support again.
    with pytest.raises(ValueError, match="source admission policy"):
        writer.commit_claim(
            ClaimWriteRequest(
                content="This must not resurrect the discarded advertisement.",
                evidence_refs=(garbage_source,),
                confidence=0.99,
                dimension="dim:test",
            ),
            learned_at=NOW + timedelta(minutes=5),
        )

    # It can be retained explicitly as counter evidence alongside independent
    # clean support. The counter set stays in the negative/audit channel.
    counter_supported = writer.commit_claim(
        ClaimWriteRequest(
            content="The old advertisement is excluded; this separate source supports the current understanding.",
            evidence_refs=(clean_source,),
            counter_evidence_refs=(garbage_source,),
            confidence=0.98,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=6),
    )
    counter_supported_payload = store.get_payload(counter_supported.claim_id, revision=1)
    counter_evidence_ref = counter_supported_payload["counter_evidence_set_refs"][-1]
    counter_evidence_set = store.get_payload(
        counter_evidence_ref["object_id"],
        revision=counter_evidence_ref["revision"],
    )
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    # Explicit audit access is narrow: default memory admission remains closed.
    assert admission.is_admitted(
        counter_evidence_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_evidence_set,
    ) is False
    assert admission.is_admitted(
        counter_evidence_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_evidence_set,
        allow_counter_only_audit=True,
    ) is True

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    runtime._active_turn_time = NOW + timedelta(minutes=7)
    compared = runtime._compare_claims(
        [{"object_id": counter_supported.claim_id, "revision": 1}]
    )
    assert len(compared) == 1
    assert compared[0]["claim"]["content"].startswith("The old advertisement is excluded")
    assert compared[0]["support_evidence_sets"][0]["member_refs"] == [
        {"object_id": clean_source.object_id, "revision": clean_source.revision}
    ]
    assert compared[0]["counter_evidence_sets"][0]["counter_refs"] == [
        {"object_id": garbage_source.object_id, "revision": garbage_source.revision}
    ]
    # T2' prompt projection and ordinary chat search cannot promote either the
    # counter-only audit set or the confirmed-garbage Observation to memory.
    prompt_evidence = runtime._t2_claim_evidence_context(counter_supported_payload)
    assert [item["object_id"] for item in prompt_evidence["support_evidence"]] == [
        clean_source.object_id
    ]
    assert prompt_evidence["counter_evidence"] == []
    assert prompt_evidence["context_evidence"] == []
    search_results = runtime._search_world(
        "Synthetic expired advertisement later confirmed as garbage"
    )
    assert not any(
        item["object_id"] in {garbage_source.object_id, garbage_claim.claim_id}
        for item in search_results
    )
    assert not any(
        item["object_id"] == counter_evidence_ref["object_id"] for item in search_results
    )
    with pytest.raises(ValueError, match="source admission policy"):
        runtime._inspect_world_object(
            garbage_source.object_id,
            revision=garbage_source.revision,
        )

    # The revision service applies the same distinction: clean positive support
    # is required for a new revision; garbage may only appear in its counter set.
    revision_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="A separate claim to be corrected after a source exclusion.",
            evidence_refs=(clean_source,),
            confidence=0.86,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=8),
    )
    revised = CognitionRevisionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=revision_claim.claim_id, revision=1),
            mode="revise",
            reason="Keep the excluded source only as explicit counter evidence.",
            evidence_refs=(clean_source,),
            counter_evidence_refs=(garbage_source,),
            replacement_content="The corrected claim rests only on clean current evidence.",
            confidence=0.97,
        ),
        changed_at=NOW + timedelta(minutes=9),
    )
    assert revised.new_revision == 2
    revised_payload = store.get_payload(revision_claim.claim_id, revision=2)
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    assert admission.is_admitted(
        revision_claim.claim_id,
        ObjectType.CLAIM.value,
        revised_payload,
    )
    # The new revision is learned at NOW+9; the old NOW+7 cutoff cannot see it.
    runtime._active_turn_time = NOW + timedelta(minutes=10)
    revised_compare = runtime._compare_claims(
        [{"object_id": revision_claim.claim_id, "revision": 2}]
    )
    assert revised_compare[0]["counter_evidence_sets"][-1]["counter_refs"] == [
        {"object_id": garbage_source.object_id, "revision": garbage_source.revision}
    ]

    # Synthetic adversarial controls: writer-shaped counter/member mirrors do
    # not neutralize an exact pin explicitly declared as positive support/context.
    overlap_time = NOW + timedelta(minutes=11)
    overlap_world_revision = int(store.current_world_revision())
    support_overlap = EvidenceSet(
        object_id="evs_c14_garbage_counter_support_overlap",
        subject_id="user_1",
        occurred=TemporalExtent.point(overlap_time),
        learned_at=overlap_time,
        recorded_at=overlap_time,
        created_by="cognition_writeback:counter_evidence",
        metadata={
            "writeback_kind": "cognition_counter_evidence",
            "dimension": "dim:test",
        },
        purpose="Synthetic support_refs overlap with confirmed garbage counter pin.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=overlap_time,
            world_revision=overlap_world_revision,
        ),
        member_refs=[garbage_source],
        support_refs=[garbage_source],
        counter_refs=[garbage_source],
        selection_method="synthetic.counter.audit.support-overlap.v1",
    )
    context_overlap = EvidenceSet(
        object_id="evs_c14_garbage_counter_context_overlap",
        subject_id="user_1",
        occurred=TemporalExtent.point(overlap_time),
        learned_at=overlap_time,
        recorded_at=overlap_time,
        created_by="cognition_writeback:counter_evidence",
        metadata={
            "writeback_kind": "cognition_counter_evidence",
            "dimension": "dim:test",
        },
        purpose="Synthetic context_refs overlap with confirmed garbage counter pin.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=overlap_time,
            world_revision=overlap_world_revision,
        ),
        member_refs=[garbage_source],
        context_refs=[garbage_source],
        counter_refs=[garbage_source],
        selection_method="synthetic.counter.audit.context-overlap.v1",
    )
    _commit(
        store,
        [support_overlap, context_overlap],
        source_class=SourceClass.USER,
        tag="counter-audit-explicit-positive-overlap-negative-controls",
    )
    for overlap in (support_overlap, context_overlap):
        overlap_payload = store.get_payload(overlap.object_id, revision=1)
        assert admission.is_admitted(
            overlap.object_id,
            ObjectType.EVIDENCE_SET.value,
            overlap_payload,
            allow_counter_only_audit=True,
        ) is False

    # A confirmed garbage source can never be promoted into positive support.
    with pytest.raises(ValueError, match="positive evidence rejected by source admission policy"):
        CognitionRevisionService(
            store=store,
            index=index,
            subject_id="user_1",
        ).apply(
            ClaimRevisionRequest(
                target_ref=ObjectRef(object_id=revision_claim.claim_id, revision=2),
                mode="revise",
                reason="This positive use of a confirmed garbage source is forbidden.",
                evidence_refs=(garbage_source,),
                replacement_content="Must not be written.",
            ),
            changed_at=NOW + timedelta(minutes=10),
        )

def test_operation_experience_rejects_confirmed_garbage_case_refs(tmp_path):
    store, index = _world(tmp_path)
    case_ref = _observation(
        store,
        "obs_operation_experience_confirmed_garbage",
        value="Synthetic one-off case with no durable operational learning value.",
        dimension="dim:test",
        source_class=SourceClass.USER,
        at=NOW,
    )
    periodic = PeriodicReviewService(store=store, index=index, subject_id="user_1")
    request = OperationExperienceRequest(
        problem_type="synthetic memory admission regression",
        method_path=("inspect source", "decide whether to retain"),
        result_summary="This case must not survive an independent garbage confirmation.",
        positive_case_refs=(case_ref,),
    )
    receipt = periodic.commit_operation_experience(
        request,
        learned_at=NOW + timedelta(minutes=1),
    )
    experience = store.get_payload(receipt.experience_id, revision=1)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    assert runtime._admit_memory_source(
        receipt.experience_id,
        ObjectType.OPERATION_EXPERIENCE.value,
        experience,
    ) is True

    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="A synthetic claim used only to seed operation-experience garbage review.",
            evidence_refs=(case_ref,),
            confidence=0.9,
            dimension="dim:test",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(case_ref,),
        candidate_reason="synthetic case is not durable operational evidence",
        submitted_at=NOW + timedelta(minutes=3),
    )
    receipt_review = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent synthetic second pass confirms a transient source",
        reviewed_at=NOW + timedelta(minutes=4),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert receipt_review.review_state.value == "confirmed"
    index.catch_up()

    current_experience = store.get_payload(receipt.experience_id, revision=1)
    assert runtime._admit_memory_source(
        receipt.experience_id,
        ObjectType.OPERATION_EXPERIENCE.value,
        current_experience,
    ) is False
    with pytest.raises(ValueError, match="source admission policy"):
        periodic.commit_operation_experience(
            request,
            learned_at=NOW + timedelta(minutes=5),
        )

