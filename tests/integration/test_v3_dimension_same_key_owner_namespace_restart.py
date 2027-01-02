"""M4 regression: identical dimension keys are namespaced by owner across restarts."""

from datetime import datetime, timedelta, timezone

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

UTC = timezone.utc
NOW = datetime(2026, 9, 20, 13, 20, tzinfo=UTC)
DIMENSION_KEY = "dim:synthetic_same_key_owner_namespace"


def _seed_observation(store, *, owner, object_id):
    observed = NOW - timedelta(days=1)
    item = Observation(
        object_id=object_id,
        subject_id=owner,
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_same_key_owner_namespace",
        source_kind="conversation",
        modality="text",
        value=f"Synthetic evidence owned only by {owner}.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [item],
        OperationRequest(
            operation_name="test.seed.m4.same_key_owner_namespace",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-scoped dimension proposal evidence",
            idempotency_key=f"test:m4:same-key-owner:{owner}",
            source_class=SourceClass.USER,
        ),
    )
    return item


def _proposal(evidence):
    return DimensionProposalRequest(
        dimension_key=DIMENSION_KEY,
        name="Synthetic same-key owner namespace",
        description="One synthetic dimension key independently proposed by two owners.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="Synthetic namespace isolation fixture.",
        continuity_rationale="Same key is intentionally reused by two distinct owners.",
        user_value_rationale="No real user value is asserted.",
        maintenance_cost_rationale="Temporary SQLite regression only.",
        confidence=0.5,
        update_method="synthetic owner-scoped test",
        expected_value="prove independent owner identity and lifecycle",
    )


def _services(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return (
        store,
        index,
        DimensionRegistryService(store=store, index=index, subject_id="user_a"),
        DimensionRegistryService(store=store, index=index, subject_id="user_b"),
    )


def test_same_dimension_key_is_owner_namespaced_and_lifecycle_isolated_after_restart(tmp_path):
    db = tmp_path / "same-dimension-key-owner-namespace.sqlite"
    store = SQLiteWorldStore(db)
    evidence_a = _seed_observation(
        store, owner="user_a", object_id="obs_same_key_owner_a"
    )
    evidence_b = _seed_observation(
        store, owner="user_b", object_id="obs_same_key_owner_b"
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service_a = DimensionRegistryService(store=store, index=index, subject_id="user_a")
    service_b = DimensionRegistryService(store=store, index=index, subject_id="user_b")

    proposal_a = service_a.propose(_proposal(evidence_a), proposed_at=NOW)
    proposal_b = service_b.propose(_proposal(evidence_b), proposed_at=NOW)
    assert proposal_a.dimension_key == proposal_b.dimension_key == DIMENSION_KEY
    assert proposal_a.dimension_id != proposal_b.dimension_id

    payload_a = store.get_payload(proposal_a.dimension_id)
    payload_b = store.get_payload(proposal_b.dimension_id)
    assert payload_a["subject_id"] == "user_a"
    assert payload_b["subject_id"] == "user_b"
    assert payload_a["source_refs"] == [{"object_id": evidence_a.object_id, "revision": 1, "source_locator": None}]
    assert payload_b["source_refs"] == [{"object_id": evidence_b.object_id, "revision": 1, "source_locator": None}]

    evidence_set_a = store.get_payload(proposal_a.evidence_set_id)
    evidence_set_b = store.get_payload(proposal_b.evidence_set_id)
    assert evidence_set_a["subject_id"] == "user_a"
    assert evidence_set_b["subject_id"] == "user_b"
    assert evidence_set_a["member_refs"] == [{"object_id": evidence_a.object_id, "revision": 1}]
    assert evidence_set_b["member_refs"] == [{"object_id": evidence_b.object_id, "revision": 1}]

    _, _, service_a, service_b = _services(db)
    current_a = service_a.find_by_key(DIMENSION_KEY)
    current_b = service_b.find_by_key(DIMENSION_KEY)
    assert current_a is not None and current_a.object_id == proposal_a.dimension_id
    assert current_b is not None and current_b.object_id == proposal_b.dimension_id
    assert [item.object_id for item in service_a.current_dimensions()] == [proposal_a.dimension_id]
    assert [item.object_id for item in service_b.current_dimensions()] == [proposal_b.dimension_id]

    transition = service_a.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal_a.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic test: advance only owner A's dimension.",
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=1),
    )
    assert transition.new_revision == 2

    store, _, service_a, service_b = _services(db)
    recovered_a = store.get_payload(proposal_a.dimension_id)
    recovered_b = store.get_payload(proposal_b.dimension_id)
    assert recovered_a["revision"] == 2
    assert recovered_a["lifecycle"] == DimensionLifecycle.TRIAL.value
    assert recovered_b["revision"] == 1
    assert recovered_b["lifecycle"] == DimensionLifecycle.CANDIDATE.value
    assert recovered_b.get("metadata", {}).get("lifecycle_history", []) == []

    current_a = service_a.find_by_key(DIMENSION_KEY)
    current_b = service_b.find_by_key(DIMENSION_KEY)
    assert current_a is not None and current_a.object_id == proposal_a.dimension_id
    assert current_a.lifecycle is DimensionLifecycle.TRIAL
    assert current_b is not None and current_b.object_id == proposal_b.dimension_id
    assert current_b.lifecycle is DimensionLifecycle.CANDIDATE
    assert current_b.revision == 1

    assert store.get_payload(proposal_a.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposal_b.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposal_b.dimension_id) == recovered_b

    all_definitions = store.list_payloads(
        object_type=ObjectType.DIMENSION_DEFINITION
    )
    assert len([item for item in all_definitions if item["object_id"] == proposal_a.dimension_id]) == 1
    assert len([item for item in all_definitions if item["object_id"] == proposal_b.dimension_id]) == 1
    for transition_entry in recovered_a["metadata"]["lifecycle_history"]:
        assert all(
            ref["object_id"] != evidence_b.object_id
            for ref in transition_entry.get("related_dimension_refs", [])
        )
