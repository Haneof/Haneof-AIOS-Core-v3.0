from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import aios_core.cleaning.pipeline as cleaning_pipeline
from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain, AI_SELF_SUBJECT_ID
from aios_core.contracts.enums import (
    ClaimType,
    GarbageReviewState,
    KnowledgeState,
    ObjectType,
    SourceClass,
)
from aios_core.contracts.models import (
    Claim,
    Dependency,
    EvidenceCoverage,
    EvidenceSet,
    GarbageReviewCandidate,
    Observation,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _scenario(tmp_path, *, synthetic_test_only=False):
    db = tmp_path / ("synthetic_test_only_world.sqlite" if synthetic_test_only else "world.sqlite")
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    turn = ingestor.commit_turn(
        session_id=(
            "synthetic_test_only-garbage-review-source"
            if synthetic_test_only
            else "garbage-review-source"
        ),
        turn_index=1,
        user_text=(
            "synthetic_test_only 一次性过期提示广告噪声"
            if synthetic_test_only
            else "屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。"
        ),
        assistant_text=(
            "synthetic_test_only 保留原始来源并等待两阶段确认"
            if synthetic_test_only
            else "我会保留原始来源，只在证据充分时修订认知。"
        ),
        occurred_at=NOW,
    )
    index = WorldSearchIndex(db, store=store)
    index.catch_up()
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content=(
                "synthetic_test_only 用户收到了一条已过期提示广告噪声。"
                if synthetic_test_only
                else "用户收到了一条已过期的随机促销提示。"
            ),
            evidence_refs=(ObjectRef(object_id=turn.user_observation_id, revision=1),),
            confidence=0.94,
            dimension=INTERACTION_DIMENSION,
            metadata=({"synthetic_test_only": True} if synthetic_test_only else {}),
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    service = GarbageReviewService(store=store, index=index, subject_id="user_1")
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    record_ref = ObjectRef(object_id=turn.user_observation_id, revision=1)
    return store, index, service, claim_ref, record_ref


def _submit(service, claim_ref, record_ref, *, synthetic_test_only=False):
    return service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=(record_ref,),
        candidate_reason=(
            "synthetic_test_only 第一阶段判断此来源可能是一次性广告噪声"
            if synthetic_test_only
            else "第一遍语义审核认为该认知可能只是一次性通知。"
        ),
        submitted_at=NOW + timedelta(minutes=2),
    )


def test_rejected_candidate_is_audited_without_retracting_claim_or_source(tmp_path):
    store, _index, service, claim_ref, record_ref = _scenario(tmp_path)
    candidate_ref = _submit(service, claim_ref, record_ref)

    reviewed = service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=lambda payload: {
            "decision": "reject",
            "reason": "来源上下文尚有复盘价值，不能认定为垃圾。",
        },
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-semantic-reviewer",
    )

    assert reviewed.review_state is GarbageReviewState.REJECTED
    assert reviewed.revision == 2
    original = service.get_candidate(
        ObjectRef(object_id=candidate_ref.object_id, revision=1)
    )
    assert original.review_state is GarbageReviewState.PENDING
    assert store.get_payload(candidate_ref.object_id)["review_state"] == "rejected"
    rejected_dependencies = [
        item for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item["dependent_ref"] == {
            "object_id": candidate_ref.object_id,
            "revision": 2,
        }
    ]
    assert {item["dependency_type"] for item in rejected_dependencies} == {
        "garbage_review_candidate_targets_claim",
        "garbage_review_candidate_targets_record",
    }
    assert {item["dependency_ref"]["object_id"] for item in rejected_dependencies} == {
        claim_ref.object_id,
        record_ref.object_id,
    }
    assert store.get_payload(claim_ref.object_id)["revision"] == 1
    assert store.get_payload(claim_ref.object_id)["status"] == "active"
    assert store.get_payload(record_ref.object_id, revision=1)["value"] == "屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。"
    assert GarbageSourceAdmission(store=store, subject_ids=("user_1",)).is_admitted(
        record_ref.object_id,
        ObjectType.OBSERVATION.value,
        store.get_payload(record_ref.object_id, revision=1),
    )

    replayed = service.review_candidate(
        candidate_ref=candidate_ref,
        decision="reject",
        reason=reviewed.review_reason,
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-semantic-reviewer",
    )
    assert replayed.revision == 2
    with pytest.raises(ValueError, match="opposite terminal decision"):
        service.review_candidate(
            candidate_ref=candidate_ref,
            decision="confirm",
            reason="must not reverse a recorded decision",
            reviewed_at=NOW + timedelta(minutes=4),
        )


def test_confirmed_candidate_retracts_only_claim_and_excludes_exact_source_revision(tmp_path):
    store, _index, service, claim_ref, record_ref = _scenario(tmp_path)
    candidate_ref = _submit(service, claim_ref, record_ref)

    confirmed = service.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason=(
            "Independent second pass: the claim is an isolated one-off notification "
            "with no durable relevance."
        ),
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-semantic-reviewer",
    )

    assert confirmed.review_state is GarbageReviewState.CONFIRMED
    assert confirmed.revision == 3
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim_ref.object_id,
        revision=2,
    )
    assert store.get_payload(claim_ref.object_id, revision=1)["status"] == "active"
    assert store.get_payload(claim_ref.object_id, revision=2)["status"] == "retracted"
    confirmed_dependencies = [
        item for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item["dependent_ref"] == {
            "object_id": candidate_ref.object_id,
            "revision": 3,
        }
    ]
    assert {item["dependency_type"] for item in confirmed_dependencies} == {
        "garbage_review_candidate_targets_claim",
        "garbage_review_candidate_targets_record",
        "garbage_review_candidate_confirmed_by_retraction",
    }
    assert {item["dependency_ref"]["object_id"] for item in confirmed_dependencies} == {
        claim_ref.object_id,
        record_ref.object_id,
    }

    raw = store.get_payload(record_ref.object_id, revision=1)
    assert raw["value"] == "屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。"
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert not admission.is_admitted(
        record_ref.object_id,
        ObjectType.OBSERVATION.value,
        raw,
    )

    replayed = service.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason=confirmed.review_reason,
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-semantic-reviewer",
    )
    assert replayed.revision == 3
    assert store.get_payload(claim_ref.object_id)["revision"] == 2



def test_confirming_candidate_recovers_after_sqlite_restart_without_reviewer_replay(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    db = tmp_path / "synthetic_test_only_world.sqlite"
    store, _index, service, claim_ref, record_ref = _scenario(
        tmp_path, synthetic_test_only=True
    )
    candidate_ref = _submit(
        service, claim_ref, record_ref, synthetic_test_only=True
    )
    original_retraction_service = cleaning_pipeline.GarbageRetractionService

    class CrashAfterDurableRetraction:
        def __init__(self, **kwargs):
            self.inner = original_retraction_service(**kwargs)

        def record_confirmation(self, **kwargs):
            return self.inner.record_confirmation(**kwargs)

        def retract(self, **kwargs):
            self.inner.retract(**kwargs)
            raise RuntimeError(
                "synthetic_test_only process lost after durable Claim retraction"
            )

    monkeypatch.setattr(
        cleaning_pipeline,
        "GarbageRetractionService",
        CrashAfterDurableRetraction,
    )
    reviewer_calls = []

    def reviewer(_payload):
        reviewer_calls.append("called")
        return {
            "decision": "confirm",
            "reason": "synthetic_test_only independent review confirms this exact transient source",
        }

    with pytest.raises(RuntimeError, match="synthetic_test_only process lost"):
        service.review_candidate_with_model(
            candidate_ref=candidate_ref,
            reviewer=reviewer,
            reviewed_at=NOW + timedelta(minutes=3),
            reviewer_id="synthetic_test_only_reviewer",
        )

    confirming = store.get_payload(candidate_ref.object_id)
    retracted = store.get_payload(claim_ref.object_id)
    assert confirming["review_state"] == GarbageReviewState.CONFIRMING.value
    assert int(confirming["revision"]) == 2
    assert int(retracted["revision"]) == 2
    assert retracted["status"] == "retracted"
    assert reviewer_calls == ["called"]

    # Discard every original service/index/store object and recover only from
    # the durable SQLite database, as a fresh process would.
    del service
    del _index
    del store
    monkeypatch.setattr(
        cleaning_pipeline,
        "GarbageRetractionService",
        original_retraction_service,
    )
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    recovered_service = GarbageReviewService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_1",
    )

    recovered = recovered_service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=reviewer,
        reviewed_at=NOW + timedelta(minutes=4),
        reviewer_id="synthetic_test_only_reviewer",
    )

    assert recovered.review_state is GarbageReviewState.CONFIRMED
    assert recovered.revision == 3
    assert recovered.retraction_claim_ref == ObjectRef(
        object_id=claim_ref.object_id,
        revision=2,
    )
    # The persisted CONFIRMING intent is sufficient to resume locally: the
    # semantic reviewer is not called again after restart.
    assert reviewer_calls == ["called"]
    # Retry must reuse the one durable Claim retraction, never create revision 3.
    assert reopened_store.get_payload(claim_ref.object_id)["revision"] == 2
    assert reopened_store.get_payload(claim_ref.object_id, revision=1)["status"] == "active"
    assert reopened_store.get_payload(claim_ref.object_id, revision=2)["status"] == "retracted"

    # Source facts are never physically deleted: only the exact confirmed
    # Observation revision is denied to downstream memory admission.
    original_observation = reopened_store.get_payload(
        record_ref.object_id,
        revision=record_ref.revision,
    )
    assert original_observation["status"] == "active"
    assert original_observation["value"].startswith("synthetic_test_only")
    admission = GarbageSourceAdmission(
        store=reopened_store,
        subject_ids=("user_1",),
    )
    assert not admission.is_admitted(
        record_ref.object_id,
        ObjectType.OBSERVATION.value,
        original_observation,
    )
    unrelated = next(
        payload
        for payload in reopened_store.list_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if payload["object_id"] != record_ref.object_id
    )
    assert admission.is_admitted(
        unrelated["object_id"],
        ObjectType.OBSERVATION.value,
        unrelated,
    )


def test_candidate_requires_claim_support_evidence_and_reviewer_output_is_validated(tmp_path):
    store, _index, service, claim_ref, record_ref = _scenario(tmp_path)
    # The assistant Observation exists in the World but is not evidence for this Claim.
    assistant_observation = next(
        payload
        for payload in store.list_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if payload["object_id"] != record_ref.object_id
    )
    with pytest.raises(ValueError, match="not pinned support evidence"):
        service.submit_candidate(
            claim_ref=claim_ref,
            record_refs=(
                ObjectRef(object_id=assistant_observation["object_id"], revision=1),
            ),
            candidate_reason="unrelated source must be rejected",
            submitted_at=NOW + timedelta(minutes=2),
        )

    candidate_ref = _submit(service, claim_ref, record_ref)
    with pytest.raises(ValueError, match="exactly decision and reason"):
        service.review_candidate_with_model(
            candidate_ref=candidate_ref,
            reviewer=lambda _payload: {
                "decision": "confirm",
                "reason": "test",
                "extra": True,
            },
            reviewed_at=NOW + timedelta(minutes=3),
        )
    assert service.get_candidate(candidate_ref).review_state is GarbageReviewState.PENDING
    assert store.get_payload(claim_ref.object_id)["status"] == "active"


def test_confirming_candidate_recovers_after_claim_retraction_before_final_receipt(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    store, _index, service, claim_ref, record_ref = _scenario(tmp_path)
    candidate_ref = _submit(service, claim_ref, record_ref)
    original_service = cleaning_pipeline.GarbageRetractionService

    class CrashAfterDurableRetraction:
        def __init__(self, **kwargs):
            self.inner = original_service(**kwargs)

        def record_confirmation(self, **kwargs):
            return self.inner.record_confirmation(**kwargs)

        def retract(self, **kwargs):
            self.inner.retract(**kwargs)
            raise RuntimeError("simulated interruption after durable Claim retraction")

    monkeypatch.setattr(
        cleaning_pipeline,
        "GarbageRetractionService",
        CrashAfterDurableRetraction,
    )
    decision_reason = "Second pass confirms this isolated notice is non-durable noise."
    reviewer_calls = []

    def reviewer(_payload):
        reviewer_calls.append(True)
        return {"decision": "confirm", "reason": decision_reason}

    with pytest.raises(RuntimeError, match="simulated interruption"):
        service.review_candidate_with_model(
            candidate_ref=candidate_ref,
            reviewer=reviewer,
            reviewed_at=NOW + timedelta(minutes=3),
        )

    intent = GarbageReviewState.CONFIRMING
    latest_candidate = store.get_payload(candidate_ref.object_id)
    assert latest_candidate["review_state"] == intent.value
    assert store.get_payload(claim_ref.object_id)["revision"] == 2
    assert store.get_payload(claim_ref.object_id)["status"] == "retracted"

    monkeypatch.setattr(
        cleaning_pipeline,
        "GarbageRetractionService",
        original_service,
    )
    recovered = service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=reviewer,
        reviewed_at=NOW + timedelta(minutes=4),
    )
    assert recovered.review_state is GarbageReviewState.CONFIRMED
    assert len(reviewer_calls) == 1
    assert recovered.revision == 3
    # Exact retry replays the first durable retraction instead of making Claim revision 3.
    assert store.get_payload(claim_ref.object_id)["revision"] == 2
    assert store.get_payload(record_ref.object_id, revision=1)["status"] == "active"


def test_runtime_exposes_candidate_submission_and_independent_review_capabilities(tmp_path):
    store, index, _service, claim_ref, record_ref = _scenario(tmp_path)
    reviewer_calls = []

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="submit_garbage_review_candidate",
                        arguments={
                            "claim_ref": claim_ref.model_dump(mode="json"),
                            "record_refs": [record_ref.model_dump(mode="json")],
                            "candidate_reason": "第一遍模型判断这可能只是一次性通知。",
                        },
                    ),
                )
            )
        if len(history) == 1:
            submitted = history[-1]
            assert submitted.ok is True
            assert submitted.data["review_state"] == "pending"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="review_garbage_review_candidate",
                        arguments={"candidate_ref": submitted.data["candidate_ref"]},
                    ),
                )
            )
        if len(history) == 2:
            reviewed = history[-1]
            assert reviewed.ok is True
            assert reviewed.data["review_state"] == "rejected"
            return ModelDirective(response="候选已被独立审核拒绝，原始记忆保持不变。")
        raise AssertionError("unexpected capability round")

    def fake_reviewer(payload):
        reviewer_calls.append(payload)
        return {
            "decision": "reject",
            "reason": "原始通知仍可能对后续复盘有用，拒绝撤回。",
        }

    model.review_garbage_candidate = fake_reviewer  # type: ignore[attr-defined]
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=3,
    )
    review_spec = runtime.registry.get_spec("review_garbage_review_candidate")
    assert runtime._authorize_side_effect(
        review_spec, None, type("Snapshot", (), {"wake_reason": "user_interaction"})()
    )
    assert not runtime._authorize_side_effect(
        review_spec, None, type("Snapshot", (), {"wake_reason": "periodic_review"})()
    )
    assert not runtime._authorize_side_effect(
        review_spec, None, type("Snapshot", (), {"wake_reason": "cognitive_derivation"})()
    )
    result = runtime.run_turn(
        session_id="garbage-review-runtime",
        turn_index=1,
        user_input="请核验当前候选，不要丢掉原始事实。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=5),
    )

    assert [item.name for item in result.runtime.capability_history] == [
        "submit_garbage_review_candidate",
        "review_garbage_review_candidate",
    ]
    assert len(reviewer_calls) == 1
    assert store.get_payload(claim_ref.object_id)["status"] == "active"
    assert store.get_payload(record_ref.object_id, revision=1)["value"] == (
        "屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。"
    )
    assert "list_pending_garbage_review_candidates" in {
        item["name"] for item in runtime.registry.catalog()
    }


def _ai_self_scenario(tmp_path, suffix: str):
    db = tmp_path / f"world-ai-self-{suffix}.sqlite"
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    turn = ingestor.commit_turn(
        session_id=f"garbage-review-ai-self-{suffix}",
        turn_index=1,
        user_text="请在这次协作中按约定先核验来源和证据。",
        assistant_text="我会在本次任务中先核验来源，再决定是否持久化结论。",
        occurred_at=NOW,
    )
    index = WorldSearchIndex(db, store=store)
    index.catch_up()
    claim = AIWorldCognitionService(store=store, index=index).commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement=f"AI Self 可审计候选 {suffix}：我会先核验来源。",
            evidence_refs=(
                ObjectRef(object_id=turn.user_observation_id, revision=1),
                ObjectRef(object_id=turn.assistant_observation_id, revision=1),
            ),
            confidence=0.9,
            tags=("core_context",),
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    service = GarbageReviewService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        evidence_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    claim_ref = ObjectRef(object_id=claim.claim.claim_id, revision=1)
    record_refs = (
        ObjectRef(object_id=turn.user_observation_id, revision=1),
        ObjectRef(object_id=turn.assistant_observation_id, revision=1),
    )
    return store, index, service, claim_ref, record_refs


def test_ai_self_garbage_review_supports_cross_subject_evidence_and_preserves_sources(tmp_path):
    store, _index, service, claim_ref, record_refs = _ai_self_scenario(tmp_path, "reject")
    candidate_ref = service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=record_refs,
        candidate_reason="第一遍认为这条模型自我承诺可能只是一次性表述。",
        submitted_at=NOW + timedelta(minutes=2),
    )
    rejected = service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=lambda _payload: {
            "decision": "reject",
            "reason": "该自我承诺与用户明确要求及本轮实际回应有关，具有持续维护价值。",
        },
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-ai-self-reviewer",
    )
    assert rejected.review_state is GarbageReviewState.REJECTED
    assert store.get_payload(claim_ref.object_id)["subject_id"] == AI_SELF_SUBJECT_ID
    assert store.get_payload(claim_ref.object_id)["status"] == "active"
    for ref in record_refs:
        assert store.get_payload(ref.object_id, revision=ref.revision)["subject_id"] == "user_1"


def test_ai_self_garbage_review_confirmation_retracts_self_claim_not_user_observations(tmp_path):
    store, _index, service, claim_ref, record_refs = _ai_self_scenario(tmp_path, "confirm")
    candidate_ref = service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=record_refs,
        candidate_reason="第一遍认为这条候选不是持续有效的自我认知。",
        submitted_at=NOW + timedelta(minutes=2),
    )
    confirmed = service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=lambda _payload: {
            "decision": "confirm",
            "reason": "独立复核表明该说法只针对单次任务，不应保留为持续自我维度主张。",
        },
        reviewed_at=NOW + timedelta(minutes=3),
        reviewer_id="fake-ai-self-reviewer",
    )
    assert confirmed.review_state is GarbageReviewState.CONFIRMED
    retraction = store.get_payload(claim_ref.object_id, revision=claim_ref.revision + 1)
    retracted_at = datetime.fromisoformat(
        retraction["learned_at"].replace("Z", "+00:00")
    )
    assert confirmed.learned_at > retracted_at
    assert confirmed.recorded_at > retracted_at
    claim = store.get_payload(claim_ref.object_id)
    assert claim["subject_id"] == AI_SELF_SUBJECT_ID
    assert claim["status"] == "retracted"
    for ref in record_refs:
        raw = store.get_payload(ref.object_id, revision=ref.revision)
        assert raw["subject_id"] == "user_1"
        assert raw["status"] == "active"
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    for ref in record_refs:
        raw = store.get_payload(ref.object_id, revision=ref.revision)
        assert admission.is_admitted(ref.object_id, ObjectType.OBSERVATION.value, raw)

    # The AI-Self Claim was judged non-durable; that does not make its User-owned
    # source dialogue garbage. The original User observations remain summary- and
    # chat-readable, while only the AI-Self Claim revision is retracted.
    from aios_core.summaries.dimension_summary import DimensionSummaryService

    retained_turn = ConversationIngestor(store).commit_turn(
        session_id="garbage-review-ai-self-retained-user-source",
        turn_index=1,
        user_text="这条后续用户交互没有被 AI Self 垃圾审核引用。",
        assistant_text="我会继续保留这条独立的后续来源。",
        occurred_at=NOW + timedelta(minutes=5),
    )
    _index.catch_up()
    summary_service = DimensionSummaryService(
        store=store,
        index=_index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        admission_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    window_start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = window_start + timedelta(days=1) - timedelta(microseconds=1)
    prepared = summary_service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=window_start,
        window_end=window_end,
    )
    assert {source.object_id for source in prepared.sources} == {
        *(ref.object_id for ref in record_refs),
        retained_turn.user_observation_id,
        retained_turn.assistant_observation_id,
    }

    # Verify the same owner-scoped result through the model-facing chat path.
    observed = {}

    def recall_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "按约定先核验来源和证据", "limit": 20},
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        observed["ids"] = {item["object_id"] for item in result.data}
        assert record_refs[0].object_id in observed["ids"]
        return ModelDirective(response="AI-Self garbage review did not suppress User-owned chat memory.")

    recall_runtime = FusedTurnRuntime(
        store=store,
        index=_index,
        model_handler=recall_model,
        subject_id="user_1",
    )
    recalled = recall_runtime.run_turn(
        session_id="ai-self-garbage-user-memory-remains-readable",
        turn_index=1,
        user_input="请读取此前按约定先核验来源和证据的对话。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=10),
    )
    assert recalled.runtime.termination_reason == "responded"
    assert record_refs[0].object_id in observed["ids"]


def test_runtime_routes_garbage_review_capabilities_to_ai_self_subject(tmp_path):
    store, index, _service, claim_ref, record_refs = _ai_self_scenario(
        tmp_path,
        "runtime",
    )
    reviewer_calls = []

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="submit_garbage_review_candidate",
                        arguments={
                            "claim_ref": claim_ref.model_dump(mode="json"),
                            "record_refs": [
                                ref.model_dump(mode="json") for ref in record_refs
                            ],
                            "candidate_reason": "第一遍认为这条 AI Self 可能只是单次任务承诺。",
                        },
                    ),
                )
            )
        if len(history) == 1:
            submitted = history[-1]
            assert submitted.ok is True
            assert submitted.data["review_state"] == "pending"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_pending_garbage_review_candidates",
                        arguments={"limit": 10},
                    ),
                )
            )
        if len(history) == 2:
            listed = history[-1]
            assert listed.ok is True
            candidate = next(
                item
                for item in listed.data["candidates"]
                if item["target_claim_ref"]["object_id"] == claim_ref.object_id
            )
            assert candidate["subject_id"] == AI_SELF_SUBJECT_ID
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="review_garbage_review_candidate",
                        arguments={"candidate_ref": candidate["candidate_ref"]},
                    ),
                )
            )
        reviewed = history[-1]
        assert reviewed.ok is True
        assert reviewed.data["review_state"] == GarbageReviewState.REJECTED.value
        return ModelDirective(response="AI Self 候选已被独立审核，原始主体和证据均已保留。")

    def fake_reviewer(payload):
        reviewer_calls.append(payload)
        return {
            "decision": "reject",
            "reason": "该自我承诺有用户反馈和模型回应双侧证据，保留为持续自我维度记忆。",
        }

    model.review_garbage_candidate = fake_reviewer  # type: ignore[attr-defined]
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=4,
    )
    result = runtime.run_turn(
        # _ai_self_scenario already ingested the seed dialogue at turn 1.
        # Use a distinct runtime session so idempotency correctly admits this test turn.
        session_id="garbage-review-ai-self-runtime-review",
        turn_index=1,
        user_input="检查这条 AI Self 候选。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=5),
    )
    assert result.runtime.response.startswith("AI Self 候选已被独立审核")
    assert [
        item.name for item in result.runtime.capability_history
    ] == [
        "submit_garbage_review_candidate",
        "list_pending_garbage_review_candidates",
        "review_garbage_review_candidate",
    ]
    assert len(reviewer_calls) == 1
    assert store.get_payload(claim_ref.object_id)["subject_id"] == AI_SELF_SUBJECT_ID
    assert store.get_payload(claim_ref.object_id)["status"] == "active"
    for ref in record_refs:
        raw = store.get_payload(ref.object_id, revision=ref.revision)
        assert raw["subject_id"] == "user_1"
        assert raw["status"] == "active"


def test_ai_self_candidate_listing_isolated_to_the_evidence_user(tmp_path):
    store, index, owner_service, claim_ref, record_refs = _ai_self_scenario(
        tmp_path,
        "tenant-isolation",
    )
    candidate_ref = owner_service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=record_refs,
        candidate_reason="AI Self claim sourced from User One's conversation.",
        submitted_at=NOW + timedelta(minutes=2),
    )
    assert [item.object_id for item in owner_service.list_pending_candidates()] == [
        candidate_ref.object_id
    ]

    other_user_service = GarbageReviewService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        evidence_subject_ids=("user_2", AI_SELF_SUBJECT_ID),
    )
    assert other_user_service.list_pending_candidates() == ()
    with pytest.raises(ValueError, match="evidence subject scope"):
        other_user_service.get_candidate(candidate_ref)


def test_runtime_garbage_review_uses_provider_sse_and_records_auxiliary_metering(tmp_path):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider

    store, index, _service, claim_ref, record_ref = _scenario(tmp_path)
    response_id = "garbage-review-provider-001"
    model_id = "grok-garbage-review-local"
    usage = {
        "prompt_tokens": 72,
        "completion_tokens": 13,
        "total_tokens": 85,
        "completion_tokens_details": {"reasoning_tokens": 0},
        "prompt_tokens_details": {"cached_tokens": 24},
    }
    events = [
        {"id": response_id, "model": model_id, "choices": [{"delta": {"content": (
            '{"decision":"confirm","reason":"来源是已失效的一次性促销通知；'
            '仅撤回派生 Claim，保留原始观察。"}'
        )}}]},
        {"id": response_id, "model": model_id, "choices": [{"delta": {}, "finish_reason": "stop"}]},
        {"id": response_id, "model": model_id, "usage": usage},
    ]
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            requests.append(json.loads(self.rfile.read(length) or b"{}"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in events:
                self.wfile.write(
                    b"data: " + json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n\n"
                )
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        provider = GrokStreamingProvider(
            GrokProviderConfig(
                base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                api_key="test-only-local-token",
                timeout_seconds=3.0,
            )
        )

        def model(snapshot):
            history = snapshot.capability_history
            if not history:
                return ModelDirective(
                    capability_calls=(CapabilityCall(
                        name="submit_garbage_review_candidate",
                        arguments={
                            "claim_ref": claim_ref.model_dump(mode="json"),
                            "record_refs": [record_ref.model_dump(mode="json")],
                            "candidate_reason": "第一遍模型判断这可能是一次性失效广告。",
                        },
                    ),)
                )
            if len(history) == 1:
                submitted = history[-1]
                assert submitted.ok is True
                return ModelDirective(
                    capability_calls=(CapabilityCall(
                        name="review_garbage_review_candidate",
                        arguments={"candidate_ref": submitted.data["candidate_ref"]},
                    ),)
                )
            if len(history) == 2:
                reviewed = history[-1]
                assert reviewed.ok is True
                assert reviewed.data["review_state"] == "confirmed"
                return ModelDirective(response="已完成独立复核与认知清洗。")
            raise AssertionError("unexpected garbage-review capability round")

        model.review_garbage_candidate = provider.review_garbage_candidate
        model.set_model_call_recorder = provider.set_model_call_recorder

        runtime = FusedTurnRuntime(
            store=store,
            index=index,
            model_handler=model,
            max_tool_rounds=3,
        )
        result = runtime.run_turn(
            session_id="garbage-review-provider-runtime",
            turn_index=1,
            user_input="请对这条疑似垃圾记忆做独立复核。",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=5),
        )

        assert result.runtime.response == "已完成独立复核与认知清洗。"
        assert len(requests) == 1
        assert "pinned" in json.dumps(requests[0], ensure_ascii=False).lower()
        latest_claim = store.get_payload(claim_ref.object_id)
        assert latest_claim["revision"] == 2
        assert latest_claim["status"] == "retracted"
        original_claim = store.get_payload(claim_ref.object_id, revision=1)
        assert original_claim["status"] == "active"
        original_source = store.get_payload(record_ref.object_id, revision=1)
        assert original_source["value"] == "屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。"
        assert GarbageSourceAdmission(store=store, subject_ids=("user_1",)).is_admitted(
            record_ref.object_id,
            ObjectType.OBSERVATION.value,
            original_source,
        ) is False

        garbage_records = [
            row for row in runtime.metering.list_model_calls(subject_id="user_1")
            if row.wake_reason == "garbage_review"
        ]
        assert len(garbage_records) == 1
        meter = garbage_records[0]
        assert meter.provider_request_id == response_id
        assert meter.model == model_id
        assert meter.execution_class == "user_interaction"
        assert meter.usage_source == "provider_reported"
        assert meter.input_tokens == 72
        assert meter.output_tokens == 13
        assert meter.total_tokens == 85
        assert meter.cached_input_tokens == 24
        assert meter.reasoning_tokens == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_forged_garbage_candidate_cannot_bypass_support_role_on_read_or_review(tmp_path):
    store, _index, service, claim_ref, support_ref = _scenario(tmp_path)
    context_payload = next(
        item
        for item in store.list_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if item["object_id"] != support_ref.object_id
    )
    context_ref = ObjectRef(object_id=context_payload["object_id"], revision=1)
    created_at = NOW + timedelta(minutes=2)
    candidate = GarbageReviewCandidate(
        object_id="grc_forged_context_only",
        subject_id="user_1",
        learned_at=created_at,
        recorded_at=created_at,
        created_by="test.forged-garbage-candidate",
        target_claim_ref=claim_ref,
        record_refs=[context_ref],
        candidate_reason="low-level storage must not bypass support-role admission",
        review_state=GarbageReviewState.PENDING,
    )
    candidate_ref = ObjectRef(object_id=candidate.object_id, revision=1)
    edges = [
        Dependency(
            object_id=f"dep_forged_garbage_{suffix}",
            subject_id="user_1",
            learned_at=created_at,
            recorded_at=created_at,
            created_by="test.forged-garbage-candidate",
            dependent_ref=candidate_ref,
            dependency_ref=target_ref,
            dependency_type=kind,
        )
        for suffix, kind, target_ref in (
            ("claim", "garbage_review_candidate_targets_claim", claim_ref),
            ("context", "garbage_review_candidate_targets_record", context_ref),
        )
    ]
    store.commit(
        [candidate, *edges],
        OperationRequest(
            operation_name="test.seed_forged_garbage_candidate",
            expected_world_revision=store.current_world_revision(),
            reason="seed a low-level forged candidate whose source is only context",
            idempotency_key="test:forged-garbage-context-only",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    with pytest.raises(ValueError, match="not pinned support evidence"):
        service.get_candidate(candidate_ref)
    with pytest.raises(ValueError, match="not pinned support evidence"):
        service.review_candidate(
            candidate_ref=candidate_ref,
            decision="confirm",
            reason="must not retract a Claim based on context-only evidence",
            reviewed_at=NOW + timedelta(minutes=3),
            reviewer_id="test-direct-reviewer",
        )
    assert all(
        item.object_id != candidate.object_id
        for item in service.list_pending_candidates()
    )
    assert store.get_payload(claim_ref.object_id)["status"] == "active"
    assert store.get_payload(claim_ref.object_id)["revision"] == 1


def test_garbage_candidate_accepts_only_explicit_support_role_not_other_members(tmp_path):
    store, _index, service, _original_claim_ref, support_ref = _scenario(tmp_path)
    context_payload = next(
        item
        for item in store.list_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
        if item["object_id"] != support_ref.object_id
    )
    context_ref = ObjectRef(object_id=context_payload["object_id"], revision=1)
    learned = NOW + timedelta(minutes=1)
    evidence_id = "evs_garbage_role_contract"

    # The EvidenceSet inventory intentionally contains both source records, but
    # only one is explicitly SUPPORT; the other is CONTEXT. Treating member_refs
    # as support would allow review to retract cognition on the wrong source.
    evidence = EvidenceSet(
        object_id=evidence_id,
        subject_id="user_1",
        learned_at=learned,
        recorded_at=learned,
        created_by="test.role-aware-garbage-evidence",
        purpose="role-aware garbage candidate regression",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=learned,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[support_ref, context_ref],
        support_refs=[support_ref],
        context_refs=[context_ref],
        selection_method="explicit_test_roles",
        coverage=EvidenceCoverage(
            expected_count=2,
            observed_count=2,
            coverage_ratio=1.0,
        ),
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    claim = Claim(
        object_id="claim_garbage_role_contract",
        subject_id="user_1",
        learned_at=learned,
        recorded_at=learned,
        created_by="test.role-aware-garbage-evidence",
        claimant_id="resident_ai",
        claim_type=ClaimType.INFERENCE,
        content="synthetic claim supported by one observation with separate context",
        occurred=TemporalExtent.point(learned),
        valid_time=TemporalExtent.point(NOW),
        asserted_at=learned,
        knowledge_state=KnowledgeState.INFERRED,
        confidence=0.9,
        support_evidence_set_refs=[ObjectRef(object_id=evidence_id, revision=1)],
    )
    store.commit(
        [evidence, claim],
        OperationRequest(
            operation_name="test.seed_role_aware_garbage_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed support and context members with distinct evidence roles",
            idempotency_key="test:role-aware-garbage-evidence",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    claim_ref = ObjectRef(object_id=claim.object_id, revision=1)

    with pytest.raises(ValueError, match="not pinned support evidence"):
        service.submit_candidate(
            claim_ref=claim_ref,
            record_refs=(context_ref,),
            candidate_reason="context-only source must not justify Claim retraction",
            submitted_at=NOW + timedelta(minutes=2),
        )

    accepted = service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=(support_ref,),
        candidate_reason="the explicitly marked support source may be reviewed",
        submitted_at=NOW + timedelta(minutes=2),
    )
    assert service.get_candidate(accepted).record_refs == [support_ref]


def test_synthetic_two_pass_garbage_confirmation_is_reflected_in_projection(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    store, index, service, claim_ref, record_ref = _scenario(
        tmp_path, synthetic_test_only=True
    )
    projection = AllDimensionsProjectionService(
        store=store, index=index, subject_id="user_1",
        allowed_subject_ids=("user_1",),
    )
    start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    window = {
        "dimensions": [INTERACTION_DIMENSION],
        "window_start": start,
        "window_end": start + timedelta(days=1) - timedelta(microseconds=1),
        "object_types": ("observation",),
    }
    def projected():
        return {
            item.object_id
            for item in projection.project(**window).slices[0].items
        }

    assert record_ref.object_id in projected()
    candidate_ref = _submit(
        service, claim_ref, record_ref, synthetic_test_only=True
    )
    assert service.get_candidate(candidate_ref).review_state is GarbageReviewState.PENDING
    assert record_ref.object_id in projected()

    original_service = cleaning_pipeline.GarbageRetractionService
    class CrashAfterDurableRetraction:
        def __init__(self, **kwargs):
            self.inner = original_service(**kwargs)
        def record_confirmation(self, **kwargs):
            return self.inner.record_confirmation(**kwargs)

        def retract(self, **kwargs):
            self.inner.retract(**kwargs)
            raise RuntimeError("synthetic_test_only interrupted after retraction")
    monkeypatch.setattr(cleaning_pipeline, "GarbageRetractionService", CrashAfterDurableRetraction)
    calls = []
    def reviewer(_payload):
        calls.append(True)
        return {
            "decision": "confirm",
            "reason": "synthetic_test_only independent second pass confirms this exact source",
        }
    with pytest.raises(RuntimeError, match="synthetic_test_only interrupted"):
        service.review_candidate_with_model(
            candidate_ref=candidate_ref,
            reviewer=reviewer,
            reviewed_at=NOW + timedelta(minutes=3),
            reviewer_id="synthetic_test_only_reviewer",
        )
    assert service.get_candidate(candidate_ref).review_state is GarbageReviewState.CONFIRMING
    assert record_ref.object_id in projected()

    monkeypatch.setattr(cleaning_pipeline, "GarbageRetractionService", original_service)
    confirmed = service.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=reviewer,
        reviewed_at=NOW + timedelta(minutes=4),
        reviewer_id="synthetic_test_only_reviewer",
    )
    assert confirmed.review_state is GarbageReviewState.CONFIRMED
    assert calls == [True]
    assert record_ref.object_id not in projected()
