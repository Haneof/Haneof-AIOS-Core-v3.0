"""M7 regression: confirmed private-source garbage stays excluded after SQLite restart."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import AI_SELF_SUBJECT_ID, AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.cleaning import GarbageReviewService
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)


def _seed_world(db):
    store = SQLiteWorldStore(db)
    facts = {
        "user_A": Observation(
            object_id="obs_ai_self_garbage_restart_user_a_001",
            subject_id="user_A",
            occurred=TemporalExtent.point(NOW),
            learned_at=NOW,
            recorded_at=NOW,
            created_by="synthetic_m7_ai_self_garbage_restart",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] private source owned by user A",
            metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
        ),
        "user_B": Observation(
            object_id="obs_ai_self_garbage_restart_user_b_001",
            subject_id="user_B",
            occurred=TemporalExtent.point(NOW + timedelta(minutes=1)),
            learned_at=NOW + timedelta(minutes=1),
            recorded_at=NOW + timedelta(minutes=1),
            created_by="synthetic_m7_ai_self_garbage_restart",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] unrelated private source owned by user B",
            metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
        ),
    }
    store.commit(
        list(facts.values()),
        OperationRequest(
            operation_name="test.m7.ai_self_garbage_restart.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic private evidence for two owners",
            idempotency_key="m7-ai-self-garbage-restart-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, facts


def test_ai_self_claim_is_owner_local_and_hidden_after_private_source_garbage_and_restart(tmp_path):
    db = tmp_path / "shared-ai-self-garbage-restart.sqlite"
    store, index, facts = _seed_world(db)
    service_a = AIWorldCognitionService(store=store, index=index, user_id="user_A")
    service_b_before = AIWorldCognitionService(store=store, index=index, user_id="user_B")

    shared_claim = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement="[SYNTHETIC] User A's owner-local AI-self learning derived from one private source.",
            evidence_refs=(ObjectRef(object_id=facts["user_A"].object_id, revision=1),),
            confidence=0.9,
            scope_key="synthetic.ai_self.private_source_garbage_restart",
            tags=("core_context", "synthetic_test_only"),
        ),
        learned_at=NOW,
    )
    shared_claim_id = shared_claim.claim.claim_id
    assert shared_claim.subject_id == AI_SELF_SUBJECT_ID
    assert {
        view.object_id
        for view in service_a.current(domains=[AIWorldDomain.SELF])
    } == {shared_claim_id}
    assert {
        item["object_id"]
        for item in service_a.core_context(per_domain=10)[AIWorldDomain.SELF.value]
    } == {shared_claim_id}
    assert {
        item["object_id"]
        for item in service_a.snapshot(per_domain=10)[AIWorldDomain.SELF.value]
    } == {shared_claim_id}

    # A different account on the same device cannot read User A's AI-self Claim,
    # even before the private source is reviewed as garbage.
    assert service_b_before.current(domains=[AIWorldDomain.SELF]) == ()
    assert service_b_before.core_context(per_domain=10)[AIWorldDomain.SELF.value] == []
    assert service_b_before.snapshot(per_domain=10)[AIWorldDomain.SELF.value] == []

    source_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_A",
    ).commit_claim(
        ClaimWriteRequest(
            content="[SYNTHETIC] Private source claim deliberately confirmed as garbage.",
            evidence_refs=(ObjectRef(object_id=facts["user_A"].object_id, revision=1),),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
            metadata={"synthetic_test_only": True},
        ),
        learned_at=NOW + timedelta(seconds=1),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_A")
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=source_claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=facts["user_A"].object_id, revision=1),),
        candidate_reason="synthetic private source is deliberately marked as garbage",
        submitted_at=NOW + timedelta(seconds=2),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="synthetic test confirms this exact user-owned source is garbage",
        reviewed_at=NOW + timedelta(seconds=3),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    stored_shared_claim = store.get_payload(shared_claim_id, revision=1)
    assert stored_shared_claim["subject_id"] == AI_SELF_SUBJECT_ID

    revision_before_restart = store.current_world_revision()
    del review, service_b_before, service_a, index, store

    # Cold start: rebuild every in-memory component and query as a different owner.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    service_a_after = AIWorldCognitionService(
        store=reopened_store,
        index=reopened_index,
        user_id="user_A",
    )
    service_b_after = AIWorldCognitionService(
        store=reopened_store,
        index=reopened_index,
        user_id="user_B",
    )

    persisted_shared_claim = reopened_store.get_payload(shared_claim_id, revision=1)
    assert persisted_shared_claim["subject_id"] == AI_SELF_SUBJECT_ID
    assert persisted_shared_claim["metadata"]["ai_self_owner_id"] == "user_A"

    # Garbage admission is independent of account visibility: the owner can no
    # longer read the Claim after its exact private source was confirmed garbage.
    assert service_a_after.current(domains=[AIWorldDomain.SELF]) == ()
    assert service_a_after.core_context(per_domain=10)[AIWorldDomain.SELF.value] == []
    assert service_a_after.snapshot(per_domain=10)[AIWorldDomain.SELF.value] == []

    # The other account remains isolated after a cold restart as well.
    assert service_b_after.current(domains=[AIWorldDomain.SELF]) == ()
    assert service_b_after.core_context(per_domain=10)[AIWorldDomain.SELF.value] == []
    assert service_b_after.snapshot(per_domain=10)[AIWorldDomain.SELF.value] == []
    assert reopened_store.current_world_revision() == revision_before_restart
