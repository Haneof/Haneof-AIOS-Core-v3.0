"""M7 regression: typed AI-world owner boundaries survive process restart."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import (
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


NOW = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
DOMAINS = (
    AIWorldDomain.USER_UNDERSTANDING,
    AIWorldDomain.RELATIONSHIP,
    AIWorldDomain.SELF,
)


def _seed(tmp_path):
    db = tmp_path / "ai-world-cross-user-restart.sqlite"
    store = SQLiteWorldStore(db)
    facts = {
        "user_A": Observation(
            object_id="obs_m7_restart_user_a",
            subject_id="user_A",
            occurred=TemporalExtent.point(NOW - timedelta(days=2)),
            learned_at=NOW - timedelta(days=2),
            recorded_at=NOW - timedelta(days=2),
            created_by="synthetic_test_only:m7_ai_world_restart",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] user A's private evidence",
            metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
        ),
        "user_B": Observation(
            object_id="obs_m7_restart_user_b",
            subject_id="user_B",
            occurred=TemporalExtent.point(NOW - timedelta(days=1)),
            learned_at=NOW - timedelta(days=1),
            recorded_at=NOW - timedelta(days=1),
            created_by="synthetic_test_only:m7_ai_world_restart",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] user B's private evidence",
            metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
        ),
    }
    store.commit(
        list(facts.values()),
        OperationRequest(
            operation_name="test.m7.ai_world_cross_user_restart.seed",
            expected_world_revision=0,
            reason="seed two synthetic users for post-restart typed-view isolation",
            idempotency_key="m7-ai-world-cross-user-restart-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return db, store, index, facts


def _commit(service, *, domain, evidence, statement, scope_key):
    return service.commit(
        AIWorldClaimRequest(
            domain=domain,
            statement=statement,
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            confidence=0.9,
            scope_key=scope_key,
            tags=("core_context",),
        ),
        learned_at=NOW,
    )


def _ids_by_domain(mapping):
    return {
        domain: {item["object_id"] for item in items}
        for domain, items in mapping.items()
    }


def test_ai_world_user_private_and_shared_self_views_survive_sqlite_restart(tmp_path):
    db, store, index, facts = _seed(tmp_path)
    writer_a = AIWorldCognitionService(store=store, index=index, user_id="user_A")

    user_claim = _commit(
        writer_a,
        domain=AIWorldDomain.USER_UNDERSTANDING,
        evidence=facts["user_A"],
        statement="[SYNTHETIC] User A's private long-term preference.",
        scope_key="synthetic.user_a.preference",
    )
    relationship_claim = _commit(
        writer_a,
        domain=AIWorldDomain.RELATIONSHIP,
        evidence=facts["user_A"],
        statement="[SYNTHETIC] User A's private relationship context.",
        scope_key="synthetic.user_a.relationship",
    )
    self_claim = _commit(
        writer_a,
        domain=AIWorldDomain.SELF,
        evidence=facts["user_A"],
        statement="[SYNTHETIC] Shared resident self-calibration principle.",
        scope_key="synthetic.shared.self_calibration",
    )

    private_ids = {user_claim.claim.claim_id, relationship_claim.claim.claim_id}
    shared_self_id = self_claim.claim.claim_id
    exact_self_evidence = [
        {"object_id": facts["user_A"].object_id, "revision": 1}
    ]
    self_payload_before_restart = store.get_payload(shared_self_id, revision=1)
    assert self_payload_before_restart["subject_id"] == "ai_agent_self"
    assert self_payload_before_restart["evidence_refs"] == exact_self_evidence

    world_revision_before_close = store.current_world_revision()
    del writer_a, index, store

    # Simulate a fresh process: reopen durable World storage and rebuild projections.
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    reader_a = AIWorldCognitionService(
        store=reopened,
        index=reopened_index,
        user_id="user_A",
    )
    reader_b = AIWorldCognitionService(
        store=reopened,
        index=reopened_index,
        user_id="user_B",
    )

    reads_before = reopened.current_world_revision()
    current_a = reader_a.current(domains=DOMAINS)
    current_b = reader_b.current(domains=DOMAINS)
    current_a_ids = {item.object_id for item in current_a}
    current_b_ids = {item.object_id for item in current_b}
    assert current_a_ids == private_ids | {shared_self_id}
    assert current_b_ids == {shared_self_id}

    # New-session core context is partitioned by owner but shares the AI Self axis.
    core_a = _ids_by_domain(reader_a.core_context(per_domain=10))
    core_b = _ids_by_domain(reader_b.core_context(per_domain=10))
    assert core_a[AIWorldDomain.USER_UNDERSTANDING.value] == {
        user_claim.claim.claim_id
    }
    assert core_a[AIWorldDomain.RELATIONSHIP.value] == {
        relationship_claim.claim.claim_id
    }
    assert core_a[AIWorldDomain.SELF.value] == {shared_self_id}
    assert core_b[AIWorldDomain.USER_UNDERSTANDING.value] == set()
    assert core_b[AIWorldDomain.RELATIONSHIP.value] == set()
    assert core_b[AIWorldDomain.SELF.value] == {shared_self_id}

    snapshot_a = _ids_by_domain(reader_a.snapshot(per_domain=10))
    snapshot_b = _ids_by_domain(reader_b.snapshot(per_domain=10))
    assert snapshot_a[AIWorldDomain.USER_UNDERSTANDING.value] == {
        user_claim.claim.claim_id
    }
    assert snapshot_a[AIWorldDomain.RELATIONSHIP.value] == {
        relationship_claim.claim.claim_id
    }
    assert snapshot_a[AIWorldDomain.SELF.value] == {shared_self_id}
    assert snapshot_b[AIWorldDomain.USER_UNDERSTANDING.value] == set()
    assert snapshot_b[AIWorldDomain.RELATIONSHIP.value] == set()
    assert snapshot_b[AIWorldDomain.SELF.value] == {shared_self_id}

    # Both fresh services see the same exact shared Self revision and evidence closure.
    self_view_a = next(item for item in current_a if item.object_id == shared_self_id)
    self_view_b = next(item for item in current_b if item.object_id == shared_self_id)
    assert self_view_a.revision == self_view_b.revision == 1
    assert [
        ref.model_dump(mode="json") for ref in self_view_a.evidence_refs
    ] == exact_self_evidence
    assert [
        ref.model_dump(mode="json") for ref in self_view_b.evidence_refs
    ] == exact_self_evidence
    assert reopened.get_payload(shared_self_id, revision=1) == self_payload_before_restart

    # Typed current/core/snapshot reads are strictly read-only.
    assert reopened.current_world_revision() == reads_before == world_revision_before_close
