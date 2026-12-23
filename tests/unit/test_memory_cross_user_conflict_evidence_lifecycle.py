"""Cross-user isolation and shared AI-self conflict-evidence lifecycle tests."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import (
    AI_SELF_SUBJECT_ID,
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 20, 13, 10, tzinfo=timezone.utc)


def _observation(
    object_id: str,
    *,
    subject_id: str,
    value: str,
    learned_at: datetime,
) -> Observation:
    return Observation(
        object_id=object_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="memory-cross-user-conflict-lifecycle-test",
        source_kind="conversation",
        modality="text",
        value=value,
        metadata={"dimension": "dim:user_ai_interaction"},
    )


def _commit_observation(
    store: SQLiteWorldStore,
    observation: Observation,
    *,
    operation_name: str,
    idempotency_key: str,
) -> None:
    store.commit(
        [observation],
        OperationRequest(
            operation_name=operation_name,
            expected_world_revision=store.current_world_revision(),
            reason="seed pinned direct user evidence for lifecycle test",
            idempotency_key=idempotency_key,
            source_class=SourceClass.USER,
        ),
    )


def test_user_claim_conflict_stales_shared_ai_self_calibration_then_rereads_by_subject(
    tmp_path,
):
    db = tmp_path / "memory_cross_user_conflict_evidence_lifecycle.db"
    store = SQLiteWorldStore(db)

    old_user_a = _observation(
        "obs_memory_conflict_user_a_old",
        subject_id="user_A",
        value="我之前明确偏好简短回答。",
        learned_at=NOW - timedelta(days=2),
    )
    user_b_evidence = _observation(
        "obs_memory_conflict_user_b",
        subject_id="user_B",
        value="我偏好详细、完整的解释。",
        learned_at=NOW - timedelta(days=1),
    )
    store.commit(
        [old_user_a, user_b_evidence],
        OperationRequest(
            operation_name="test.memory_conflict.seed_two_users",
            expected_world_revision=0,
            reason="seed User A and User B private evidence",
            idempotency_key="memory-conflict-seed-two-users",
            source_class=SourceClass.USER,
        ),
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service_a = AIWorldCognitionService(
        store=store,
        index=index,
        user_id="user_A",
    )
    service_b = AIWorldCognitionService(
        store=store,
        index=index,
        user_id="user_B",
    )

    user_a_claim = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户当前偏好简短回答。",
            evidence_refs=(ObjectRef(object_id=old_user_a.object_id, revision=1),),
            confidence=0.94,
            scope_key="communication.detail_level",
        ),
        learned_at=NOW - timedelta(days=1),
    )
    user_b_claim = service_b.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户偏好详细、完整的解释。",
            evidence_refs=(ObjectRef(object_id=user_b_evidence.object_id, revision=1),),
            confidence=0.93,
            scope_key="communication.detail_level",
        ),
        learned_at=NOW,
    )

    calibration = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.CALIBRATION,
            statement="我曾把用户沟通偏好固定为简短回答，需要根据新反馈持续校准。",
            evidence_refs=(
                ObjectRef(object_id=user_a_claim.claim.claim_id, revision=1),
                ObjectRef(object_id=old_user_a.object_id, revision=1),
            ),
            confidence=0.84,
            scope_key="calibration.communication_detail_level",
        ),
        learned_at=NOW + timedelta(seconds=1),
    )
    user_a_claim_id = user_a_claim.claim.claim_id
    user_b_claim_id = user_b_claim.claim.claim_id
    calibration_id = calibration.claim.claim_id

    correction = _observation(
        "obs_memory_conflict_user_a_correction",
        subject_id="user_A",
        value="我现在明确要求回答更完整详细，不再偏好简短回答。",
        learned_at=NOW + timedelta(minutes=1),
    )
    _commit_observation(
        store,
        correction,
        operation_name="test.memory_conflict.user_a_correction",
        idempotency_key="memory-conflict-user-a-correction",
    )
    index.catch_up()

    corrected_user_claim = service_a.revise(
        target_ref=ObjectRef(object_id=user_a_claim_id, revision=1),
        evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
        counter_evidence_refs=(ObjectRef(object_id=old_user_a.object_id, revision=1),),
        replacement_statement=(
            "用户当前明确要求回答更完整详细，不再偏好简短回答。"
        ),
        reason="新的直接反馈与此前的简短回答偏好相反。",
        confidence=0.98,
        changed_at=NOW + timedelta(minutes=2),
    )

    assert corrected_user_claim.previous_revision == 1
    assert corrected_user_claim.new_revision == 2
    assert store.get_payload(user_a_claim_id, revision=1)["content"] == (
        "用户当前偏好简短回答。"
    )
    current_user_a = store.get_payload(user_a_claim_id)
    assert current_user_a["revision"] == 2
    assert current_user_a["status"] == "active"

    user_a_counter_ref = current_user_a["counter_evidence_set_refs"][0]
    user_a_counter_set = store.get_payload(
        user_a_counter_ref["object_id"],
        revision=user_a_counter_ref["revision"],
    )
    assert {
        "object_id": old_user_a.object_id,
        "revision": 1,
    } in user_a_counter_set["member_refs"]

    # The AI-self Claim depends on User A's exact superseded Claim revision.
    # Propagation must preserve history while making the current calibration
    # unavailable until the resident model explicitly reviews it.
    calibration_v1 = store.get_payload(calibration_id, revision=1)
    calibration_v2 = store.get_payload(calibration_id)
    assert calibration_v1["subject_id"] == AI_SELF_SUBJECT_ID
    assert calibration_v1["status"] == "active"
    assert calibration_v2["revision"] == 2
    assert calibration_v2["status"] == "stale_review_required"
    assert {
        "object_id": user_a_claim_id,
        "revision": 1,
    } in calibration_v2["metadata"]["stale_due_to_refs"]
    assert (calibration_id, 1) in corrected_user_claim.stale_refs

    # stale_review_required is retained as a review candidate, not supplied as
    # an active Claim card to the ordinary T2' maintenance pass.
    active_calibration_cards = service_a.current(
        domains=[AIWorldDomain.CALIBRATION],
    )
    assert all(item.object_id != calibration_id for item in active_calibration_cards)
    assert store.get_payload(calibration_id)["status"] == "stale_review_required"

    # Re-evaluation is an explicit new AI-self revision with pinned current and
    # counter evidence; it is not an in-place rewrite of either historical Claim.
    recalibrated = service_a.revise(
        target_ref=ObjectRef(object_id=calibration_id, revision=2),
        evidence_refs=(
            ObjectRef(object_id=user_a_claim_id, revision=2),
            ObjectRef(object_id=correction.object_id, revision=1),
        ),
        counter_evidence_refs=(
            ObjectRef(object_id=old_user_a.object_id, revision=1),
        ),
        replacement_statement=(
            "我必须把用户沟通偏好视为随新证据更新的状态；"
            "用户目前明确要求回答更完整详细，不应继续沿用旧的简短偏好判断。"
        ),
        reason="依据 User A 的新旧证据重新评估 AI Self Calibration。",
        confidence=0.97,
        changed_at=NOW + timedelta(minutes=3),
    )

    assert recalibrated.previous_revision == 2
    assert recalibrated.new_revision == 3
    calibration_v3 = store.get_payload(calibration_id)
    assert calibration_v3["revision"] == 3
    assert calibration_v3["status"] == "active"
    assert calibration_v3["subject_id"] == AI_SELF_SUBJECT_ID
    assert "更完整详细" in calibration_v3["content"]

    support_ref = calibration_v3["support_evidence_set_refs"][0]
    support_set = store.get_payload(
        support_ref["object_id"],
        revision=support_ref["revision"],
    )
    assert {
        "object_id": user_a_claim_id,
        "revision": 2,
    } in support_set["member_refs"]
    assert {
        "object_id": correction.object_id,
        "revision": 1,
    } in support_set["member_refs"]

    calibration_counter_ref = calibration_v3["counter_evidence_set_refs"][0]
    calibration_counter_set = store.get_payload(
        calibration_counter_ref["object_id"],
        revision=calibration_counter_ref["revision"],
    )
    assert {
        "object_id": old_user_a.object_id,
        "revision": 1,
    } in calibration_counter_set["member_refs"]

    # A's private User Understanding must not be visible to B. B sees B's
    # own private claim plus the shared AI-self calibration, never A's claim.
    current_a = service_a.current(
        domains=[
            AIWorldDomain.USER_UNDERSTANDING,
            AIWorldDomain.CALIBRATION,
        ]
    )
    current_b = service_b.current(
        domains=[
            AIWorldDomain.USER_UNDERSTANDING,
            AIWorldDomain.CALIBRATION,
        ]
    )
    visible_a = {item.object_id: item for item in current_a}
    visible_b = {item.object_id: item for item in current_b}

    assert user_a_claim_id in visible_a
    assert user_b_claim_id not in visible_a
    assert calibration_id in visible_a

    assert user_b_claim_id in visible_b
    assert user_a_claim_id not in visible_b
    assert calibration_id in visible_b
    assert visible_b[calibration_id].subject_id == AI_SELF_SUBJECT_ID
    assert visible_b[calibration_id].revision == 3
    assert "更完整详细" in visible_b[calibration_id].statement
