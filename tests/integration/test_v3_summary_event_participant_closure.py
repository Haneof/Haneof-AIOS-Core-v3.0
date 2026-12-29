"""M4 regression: Summary admission traverses EventAnchor participant provenance."""

from datetime import timedelta

from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import ClaimType, KnowledgeState, ObjectType, SourceClass
from aios_core.contracts.models import Claim, EventAnchor
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

from tests.integration.test_v3_dimension_summary import (
    DAY,
    _commit_read_admission_observation,
    _commit_read_admission_summary,
)


def test_summary_event_participant_garbage_closure_survives_restart(tmp_path):
    db = tmp_path / "summary-event-participant-garbage-closure.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)

    participant = _commit_read_admission_observation(
        store,
        object_id="obs_event_participant_garbage_closure",
        subject_id="user_1",
        dimension="dim:events",
        value="synthetic transient participant noise",
    )
    clean_evidence = _commit_read_admission_observation(
        store,
        object_id="obs_event_clean_evidence_garbage_closure",
        subject_id="user_1",
        dimension="dim:events",
        value="synthetic clean evidence independent from participant",
    )
    event_at = DAY + timedelta(hours=9)
    event = EventAnchor(
        object_id="evt_participant_garbage_closure",
        subject_id="user_1",
        occurred=TemporalExtent.point(event_at),
        learned_at=event_at,
        recorded_at=event_at,
        created_by="synthetic_m4_participant_closure_test",
        title="Synthetic event with an independent evidence source",
        interpretation="The participant is referenced only through participant_refs.",
        event_time=TemporalExtent.point(event_at),
        participant_refs=[participant],
        evidence_set_refs=[],
        confidence=0.91,
        metadata={"dimension": "dim:events", "synthetic_test_only": True},
    )
    event_ref = ObjectRef(object_id=event.object_id, revision=1)
    store.commit(
        [event],
        OperationRequest(
            operation_name="test.seed.event_participant_garbage_closure",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic EventAnchor participant provenance",
            idempotency_key="test:event-participant-garbage-closure:event",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    # Keep independent evidence as a separate current source, not an EventAnchor
    # evidence edge, so only participant_refs can carry the target noise reference.
    assert store.get_payload(event.object_id)["participant_refs"] == [
        participant.model_dump(mode="json")
    ]
    assert clean_evidence.object_id != participant.object_id

    summary = _commit_read_admission_summary(
        store,
        object_id="sum_event_participant_garbage_closure",
        subject_id="user_1",
        dimension="dim:events",
        granularity="day",
        source_refs=(event_ref,),
        generated_at=DAY + timedelta(hours=10),
    )
    admission_before = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert admission_before.is_admitted(
        summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(summary.object_id),
    ) is True

    claim_at = DAY + timedelta(hours=11)
    claim = Claim(
        object_id="clm_event_participant_garbage_closure",
        subject_id="user_1",
        occurred=TemporalExtent.point(claim_at),
        learned_at=claim_at,
        recorded_at=claim_at,
        created_by="synthetic_m4_participant_closure_test",
        claimant_id="synthetic_test_claimant",
        claim_type=ClaimType.FACT,
        content="Synthetic review-only claim grounded in participant noise.",
        asserted_at=claim_at,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=0.9,
        metadata={"dimension": "dim:events", "synthetic_test_only": True},
    )
    store.commit(
        [claim],
        OperationRequest(
            operation_name="test.seed.participant_garbage_claim",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic claim for garbage review",
            idempotency_key="test:event-participant-garbage-closure:claim",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.object_id, revision=1),
        record_refs=(participant,),
        candidate_reason="synthetic participant noise only",
        submitted_at=DAY + timedelta(hours=12),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic independent review confirms transient participant noise",
        reviewed_at=DAY + timedelta(hours=13),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert result.review_state.value == "confirmed"

    admission_after = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert admission_after.is_admitted(
        summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(summary.object_id),
    ) is False
    assert store.get_payload(event.object_id)["participant_refs"] == [
        participant.model_dump(mode="json")
    ]
    assert store.get_payload(event.object_id)["evidence_set_refs"] == []

    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    reopened_admission = GarbageSourceAdmission(
        store=reopened,
        subject_ids=("user_1",),
    )
    assert reopened_admission.is_admitted(
        summary.object_id,
        ObjectType.SUMMARY.value,
        reopened.get_payload(summary.object_id),
    ) is False
    assert reopened.get_payload(event.object_id)["participant_refs"] == [
        participant.model_dump(mode="json")
    ]
