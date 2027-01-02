"""M4: constitutional Revised lifecycle path remains evidence-backed over restart."""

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
OWNER = "synthetic_revised_lifecycle_owner"
KEY = "dim:synthetic_revised_lifecycle_restart"


def _open(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, DimensionRegistryService(
        store=store, index=index, subject_id=OWNER
    )


def _seed(store):
    observed = NOW - timedelta(days=1)
    observation = Observation(
        object_id="obs_synthetic_revised_lifecycle",
        subject_id=OWNER,
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_revised_lifecycle",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence for explicit Revised lifecycle path.",
        metadata={"dimension": "dim:user_ai_interaction", "dimension_key": KEY},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.m4.revised_lifecycle",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence",
            idempotency_key="test:m4:revised-lifecycle:seed",
            source_class=SourceClass.USER,
        ),
    )
    return observation


def _proposal(observation):
    return DimensionProposalRequest(
        dimension_key=KEY,
        name="Synthetic Revised lifecycle dimension",
        description="Synthetic state-machine regression.",
        data_shape="synthetic text observations",
        evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="Synthetic regression fixture.",
        continuity_rationale="Verify explicit lifecycle path.",
        user_value_rationale="No real user value is asserted.",
        maintenance_cost_rationale="Temporary SQLite only.",
        confidence=0.5,
        update_method="synthetic test",
        expected_value="verify Revised transition durability",
    )


def _transition(service, dimension_id, target, index, reason):
    return service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=dimension_id, revision=index),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id="obs_synthetic_revised_lifecycle", revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=index),
    )


def test_revised_lifecycle_path_is_evidence_backed_and_continues_after_restart(tmp_path):
    db = tmp_path / "revised-lifecycle-restart.sqlite"
    store, index, service = _open(db)
    observation = _seed(store)
    proposal = service.propose(_proposal(observation), proposed_at=NOW)
    dimension_id = proposal.dimension_id
    evidence_ids = []

    for revision, target in (
        (1, DimensionLifecycle.TRIAL),
        (2, DimensionLifecycle.ACTIVE),
        (3, DimensionLifecycle.REVISED),
    ):
        receipt = _transition(
            service, dimension_id, target, revision,
            f"Synthetic transition to {target.value}.",
        )
        assert receipt.new_revision == revision + 1
        evidence_ids.append(receipt.evidence_set_id)
        del service, index, store
        store, index, service = _open(db)
        current = service.find_by_key(KEY)
        assert current.object_id == dimension_id
        assert current.revision == revision + 1
        assert current.lifecycle is target

    world_revision_at_revised = store.current_world_revision()
    counts_at_revised = {
        kind: len(store.list_payloads(object_type=kind))
        for kind in (ObjectType.EVIDENCE_SET, ObjectType.DEPENDENCY)
    }
    with pytest.raises(ValueError):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=dimension_id, revision=4),
                new_lifecycle=DimensionLifecycle.CANDIDATE,
                reason="Synthetic forbidden backward edge.",
                evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(minutes=4),
        )
    assert store.current_world_revision() == world_revision_at_revised
    assert {
        kind: len(store.list_payloads(object_type=kind))
        for kind in counts_at_revised
    } == counts_at_revised

    final = _transition(
        service, dimension_id, DimensionLifecycle.TRIAL, 4,
        "Synthetic continuation from Revised to Trial after restart.",
    )
    assert final.new_revision == 5
    evidence_ids.append(final.evidence_set_id)
    del service, index, store
    store, index, service = _open(db)

    expected = [
        DimensionLifecycle.CANDIDATE.value,
        DimensionLifecycle.TRIAL.value,
        DimensionLifecycle.ACTIVE.value,
        DimensionLifecycle.REVISED.value,
        DimensionLifecycle.TRIAL.value,
    ]
    for revision, state in enumerate(expected, start=1):
        assert store.get_payload(dimension_id, revision=revision)["lifecycle"] == state

    current = service.find_by_key(KEY)
    assert current.revision == 5
    assert current.lifecycle is DimensionLifecycle.TRIAL
    assert [item.object_id for item in service.current_dimensions()] == [dimension_id]
    indexed = index.recall_candidates(
        KEY,
        subject=OWNER,
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    assert [(hit.object_id, hit.revision) for hit in indexed.hits if hit.object_id == dimension_id] == [
        (dimension_id, 5)
    ]
    assert all(hit.subject_id == OWNER for hit in indexed.hits)
    foreign_owner_indexed = index.recall_candidates(
        KEY,
        subject="synthetic_foreign_revised_lifecycle_owner",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    assert foreign_owner_indexed.hits == []
    non_definition_indexed = index.recall_candidates(
        KEY,
        subject=OWNER,
        object_types=[ObjectType.OBSERVATION.value],
    )
    assert non_definition_indexed.hits == []

    definition = store.get_payload(dimension_id)
    history = definition["metadata"]["lifecycle_history"]
    assert len(history) == 4
    assert [(entry["from"], entry["to"]) for entry in history] == [
        ("candidate", "trial"),
        ("trial", "active"),
        ("active", "revised"),
        ("revised", "trial"),
    ]
    assert [entry["evidence_set_ref"] for entry in history] == [
        {"object_id": evidence_id, "revision": 1} for evidence_id in evidence_ids
    ]
    assert [entry["changed_at"] for entry in history] == [
        (NOW + timedelta(minutes=i)).isoformat() for i in range(1, 5)
    ]
    assert all(entry["related_dimension_refs"] == [] for entry in history)

    for evidence_id in evidence_ids:
        evidence = store.get_payload(evidence_id)
        assert evidence["subject_id"] == OWNER
        assert evidence["member_refs"] == [
            {"object_id": observation.object_id, "revision": 1}
        ]
        edges = [
            item for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
            if item.get("dependent_ref") == {"object_id": dimension_id, "revision": evidence_ids.index(evidence_id) + 2}
            and item.get("dependency_ref") == {"object_id": evidence_id, "revision": 1}
        ]
        assert len(edges) == 1
        assert edges[0]["subject_id"] == OWNER
