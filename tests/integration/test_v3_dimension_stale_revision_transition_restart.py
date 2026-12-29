"""M4: stale lifecycle clients cannot fork a DimensionDefinition revision chain."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import DimensionLifecycle, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import DimensionProposalRequest, DimensionRegistryService, DimensionTransitionRequest
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 12, 30, 7, 30, tzinfo=timezone.utc)
OWNER = "synthetic_stale_dimension_client_owner"
KEY = "dim:synthetic_stale_revision_restart"


def _open(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, DimensionRegistryService(store=store, index=index, subject_id=OWNER)


def _seed(store):
    at = NOW - timedelta(minutes=1)
    obs = Observation(
        object_id="obs_stale_dimension_revision_seed",
        subject_id=OWNER,
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_test_only:m4_stale_revision",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence for stale dimension revision test.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [obs],
        OperationRequest(
            operation_name="test.m4.stale_revision.seed",
            expected_world_revision=store.current_world_revision(),
            reason="synthetic fixture",
            idempotency_key="test:m4:stale-revision:seed",
            source_class=SourceClass.USER,
        ),
    )
    return obs


def test_stale_dimension_revision_cannot_fork_lifecycle_after_restart(tmp_path):
    db = tmp_path / "stale-dimension-revision.sqlite"
    store_a, index_a, client_a = _open(db)
    obs = _seed(store_a)
    proposed = client_a.propose(
        DimensionProposalRequest(
            dimension_key=KEY,
            name="Synthetic stale revision dimension",
            description="Test-only dimension.",
            data_shape="synthetic time-indexed observations",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="Isolated test axis.",
            continuity_rationale="Synthetic fixture only.",
            user_value_rationale="No user value asserted.",
            maintenance_cost_rationale="Temporary SQLite only.",
            confidence=0.5,
            update_method="synthetic",
            expected_value="exercise stale lifecycle reference rejection",
        ),
        proposed_at=NOW,
    )
    stale_ref = ObjectRef(object_id=proposed.dimension_id, revision=1)

    # A second independent Registry instance observes the same Candidate revision.
    store_b, index_b, client_b = _open(db)
    assert client_b.find_by_key(KEY).revision == stale_ref.revision

    advanced = client_a.transition(
        DimensionTransitionRequest(
            dimension_ref=stale_ref,
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic client A advances Candidate to Trial.",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=1),
    )
    assert advanced.new_revision == 2

    # Reconstruct client B after the durable revision change, retaining only its stale ref.
    del client_b, index_b, store_b, client_a, index_a, store_a
    store_b, index_b, client_b = _open(db)
    before_world = store_b.current_world_revision()
    before_evidence = store_b.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    before_definitions = store_b.list_payloads(object_type=ObjectType.DIMENSION_DEFINITION)
    before_dependencies = store_b.list_payloads(object_type=ObjectType.DEPENDENCY)
    before_derivations = store_b.list_payloads(object_type=ObjectType.DIMENSION_DERIVATION)

    with pytest.raises(
        ValueError,
        match="only the current DimensionDefinition revision may transition",
    ):
        client_b.transition(
            DimensionTransitionRequest(
                dimension_ref=stale_ref,
                new_lifecycle=DimensionLifecycle.REJECTED,
                reason="Synthetic stale client B must not fork Candidate into Rejected.",
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(minutes=2),
        )

    assert store_b.current_world_revision() == before_world
    assert store_b.list_payloads(object_type=ObjectType.EVIDENCE_SET) == before_evidence
    assert store_b.list_payloads(object_type=ObjectType.DIMENSION_DEFINITION) == before_definitions
    assert store_b.list_payloads(object_type=ObjectType.DEPENDENCY) == before_dependencies
    assert store_b.list_payloads(object_type=ObjectType.DIMENSION_DERIVATION) == before_derivations

    del client_b, index_b, store_b
    store, index, service = _open(db)
    assert store.get_payload(proposed.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposed.dimension_id, revision=2)["lifecycle"] == "trial"
    assert store.get_payload(proposed.dimension_id)["revision"] == 2
    assert service.find_by_key(KEY).revision == 2
    assert service.find_by_key(KEY).lifecycle is DimensionLifecycle.TRIAL

    # A valid transition from the actual current revision remains possible.
    active = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic current client advances Trial to Active.",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=3),
    )
    assert active.new_revision == 3
    assert store.get_payload(proposed.dimension_id, revision=3)["lifecycle"] == "active"
    assert [
        (item["from"], item["to"])
        for item in store.get_payload(proposed.dimension_id)["metadata"]["lifecycle_history"]
    ] == [("candidate", "trial"), ("trial", "active")]
