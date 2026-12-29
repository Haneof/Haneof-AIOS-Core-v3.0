"""M7 regression: Promise self-lineage must not launder later-confirmed garbage roots."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.cognition.ai_self import AISelfMindTracker
from aios_core.contracts.enums import ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


@pytest.mark.parametrize("transition", ["fulfill", "cancel"])
def test_promise_self_lineage_does_not_mask_confirmed_garbage_after_restart(
    tmp_path, transition
):
    db = tmp_path / f"promise-lineage-{transition}.sqlite"
    occurred_at = datetime.now(timezone.utc) - timedelta(minutes=2)

    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    turn = ingestor.commit_turn(
        session_id=f"synthetic-promise-lineage-{transition}",
        turn_index=1,
        user_text="[SYNTHETIC] a transient notification is used as promise context",
        assistant_text="[SYNTHETIC] this assistant observation is unrelated control evidence",
        occurred_at=occurred_at,
    )
    index = WorldSearchIndex(db, store=store)
    index.catch_up()

    claim_receipt = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="[SYNTHETIC] a transient notification was observed",
            evidence_refs=(ObjectRef(object_id=turn.user_observation_id, revision=1),),
            confidence=0.95,
            dimension=INTERACTION_DIMENSION,
            metadata={"synthetic_test_only": True},
        ),
        learned_at=occurred_at + timedelta(seconds=1),
    )
    context_ref = ObjectRef(object_id=claim_receipt.evidence_set_id, revision=1)

    tracker = AISelfMindTracker(store=store)
    promise = tracker.record_promise(
        description=f"[SYNTHETIC] {transition} transition retains exact prior Promise lineage",
        committed_at=occurred_at + timedelta(seconds=2),
        context_evidence_refs=(context_ref,),
    )
    transitioned_at = datetime.now(timezone.utc)
    if transition == "fulfill":
        tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note="[SYNTHETIC] fulfilled before the context source is retracted",
            fulfilled_at=transitioned_at,
        )
    else:
        tracker.cancel_promise(
            promise_id=promise.promise_id,
            cancellation_reason="[SYNTHETIC] cancelled before the context source is retracted",
            cancelled_at=transitioned_at,
        )

    promise_revision_two = store.get_payload(promise.promise_id, revision=2)
    assert promise_revision_two["revision"] == 2
    assert {
        (item["object_id"], item["revision"])
        for item in promise_revision_two["source_refs"]
    } >= {
        (promise.promise_id, 1),
        (context_ref.object_id, context_ref.revision),
    }

    promise_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("ai_agent_self", "user_1"),
        summary_subject_ids=("ai_agent_self", "user_1"),
    )
    assert promise_admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        promise_revision_two,
    )

    garbage = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = garbage.submit_candidate(
        claim_ref=ObjectRef(object_id=claim_receipt.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=turn.user_observation_id, revision=1),),
        candidate_reason="[SYNTHETIC] isolate a confirmed transient source",
        submitted_at=transitioned_at + timedelta(seconds=1),
    )
    confirmed = garbage.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="[SYNTHETIC] independent second pass confirms the exact transient source",
        reviewed_at=transitioned_at + timedelta(seconds=2),
        reviewer_id="synthetic_test_reviewer",
    )
    assert confirmed.review_state.value == "confirmed"

    source_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    )
    source_payload = store.get_payload(turn.user_observation_id, revision=1)
    assert not source_admission.is_admitted(
        turn.user_observation_id,
        ObjectType.OBSERVATION.value,
        source_payload,
    )

    unrelated_payload = store.get_payload(turn.assistant_observation_id, revision=1)

    # Reopen SQLite and rebuild all derived readers/admission state from durable data.
    del source_admission, promise_admission, garbage, tracker, index, store
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    reopened_admission = GarbageSourceAdmission(
        store=reopened_store,
        subject_ids=("ai_agent_self", "user_1"),
        summary_subject_ids=("ai_agent_self", "user_1"),
    )

    latest_promise = reopened_store.get_payload(promise.promise_id)
    assert latest_promise["revision"] == 2
    assert not reopened_admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        latest_promise,
    )

    reopened_unrelated = reopened_store.get_payload(
        turn.assistant_observation_id,
        revision=1,
    )
    assert reopened_admission.is_admitted(
        turn.assistant_observation_id,
        ObjectType.OBSERVATION.value,
        reopened_unrelated,
    )
    assert reopened_store.get_payload(promise.promise_id)["revision"] == 2
    assert reopened_store.get_payload(turn.user_observation_id, revision=1)["status"] == "active"
    assert unrelated_payload["object_id"] == reopened_unrelated["object_id"]
