"""M4 regression: related dimension references cannot cross subject ownership."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import DimensionLifecycle, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 9, 20, 13, 20, tzinfo=timezone.utc)


def _seed_observation(store, *, subject_id, object_id):
    observed = NOW - timedelta(days=1)
    observation = Observation(
        object_id=object_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_related_ref_owner",
        source_kind="conversation",
        modality="text",
        value="Synthetic owner-scoped evidence for a dimension isolation regression.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.m4_related_ref_owner",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-scoped dimension evidence",
            idempotency_key=f"test:m4:related-ref-owner:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return observation


def _proposal(evidence, key):
    return DimensionProposalRequest(
        dimension_key=key,
        name=f"Synthetic {key}",
        description="Synthetic owner isolation fixture.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="Synthetic test-only distinct axis.",
        continuity_rationale="Fixed synthetic owner-scoped fixture.",
        user_value_rationale="No user value is asserted by this regression.",
        maintenance_cost_rationale="Temporary SQLite fixture only.",
        confidence=0.5,
        update_method="synthetic test",
        expected_value="verify related reference owner boundary",
    )


def test_dimension_transition_rejects_cross_subject_related_dimension_atomically(tmp_path):
    db = tmp_path / "related-dimension-owner-isolation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    evidence_a = _seed_observation(
        store, subject_id="user_a", object_id="obs_related_owner_a"
    )
    evidence_b = _seed_observation(
        store, subject_id="user_b", object_id="obs_related_owner_b"
    )
    index.rebuild()

    service_a = DimensionRegistryService(store=store, index=index, subject_id="user_a")
    service_b = DimensionRegistryService(store=store, index=index, subject_id="user_b")
    target_a = service_a.propose(
        _proposal(evidence_a, "dim:synthetic_related_owner_a"),
        proposed_at=NOW,
    )
    # MERGED is legal only from an active dimension; advance A through the
    # real state machine so the negative case reaches the related-owner guard.
    trial_a = service_a.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=target_a.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic test: enter trial before merge attempt.",
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(seconds=1),
    )
    active_a = service_a.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=target_a.dimension_id, revision=trial_a.new_revision),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic test: activate before merge attempt.",
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(seconds=2),
    )
    assert active_a.new_lifecycle == DimensionLifecycle.ACTIVE.value
    related_b = service_b.propose(
        _proposal(evidence_b, "dim:synthetic_related_owner_b"),
        proposed_at=NOW,
    )
    before_world_revision = store.current_world_revision()
    before_lifecycle_history = store.get_payload(target_a.dimension_id)["metadata"].get(
        "lifecycle_history", []
    )
    before_evidence_sets = {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    }
    before_dependencies = {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    }

    with pytest.raises(ValueError, match="related dimension reference crosses the runtime subject scope"):
        service_a.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=target_a.dimension_id,
                    revision=active_a.new_revision,
                ),
                new_lifecycle=DimensionLifecycle.MERGED,
                reason="Synthetic merge attempt must not attach another owner's dimension.",
                evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
                related_dimension_refs=(
                    ObjectRef(object_id=related_b.dimension_id, revision=1),
                ),
            ),
            changed_at=NOW + timedelta(minutes=1),
        )

    assert store.current_world_revision() == before_world_revision
    assert store.get_payload(target_a.dimension_id)["revision"] == active_a.new_revision
    assert store.get_payload(target_a.dimension_id)["lifecycle"] == DimensionLifecycle.ACTIVE.value
    assert store.get_payload(related_b.dimension_id)["revision"] == 1
    assert (
        store.get_payload(target_a.dimension_id)["metadata"].get("lifecycle_history", [])
        == before_lifecycle_history
    )
    assert {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    } == before_evidence_sets
    assert {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    } == before_dependencies
    assert all(
        ref["object_id"] != related_b.dimension_id
        for item in store.list_payloads(object_type=ObjectType.DIMENSION_DEFINITION)
        for transition in item.get("metadata", {}).get("lifecycle_history", [])
        for ref in transition.get("related_dimension_refs", [])
    )
