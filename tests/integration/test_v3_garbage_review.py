from datetime import datetime, timedelta, timezone

import pytest

import aios_core.cleaning.pipeline as cleaning_pipeline
from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import GarbageReviewState, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _scenario(tmp_path):
    db = tmp_path / "world.sqlite"
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    turn = ingestor.commit_turn(
        session_id="garbage-review-source",
        turn_index=1,
        user_text="屏幕短暂弹出一条已过期的随机促销提示：优惠已经失效。",
        assistant_text="我会保留原始来源，只在证据充分时修订认知。",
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
            content="用户收到了一条已过期的随机促销提示。",
            evidence_refs=(ObjectRef(object_id=turn.user_observation_id, revision=1),),
            confidence=0.94,
            dimension=INTERACTION_DIMENSION,
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    service = GarbageReviewService(store=store, index=index, subject_id="user_1")
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    record_ref = ObjectRef(object_id=turn.user_observation_id, revision=1)
    return store, index, service, claim_ref, record_ref


def _submit(service, claim_ref, record_ref):
    return service.submit_candidate(
        claim_ref=claim_ref,
        record_refs=(record_ref,),
        candidate_reason="第一遍语义审核认为该认知可能只是一次性通知。",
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
