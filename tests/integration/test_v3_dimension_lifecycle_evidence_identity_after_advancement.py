"""M4: changed evidence refs cannot impersonate a historical lifecycle operation."""

from datetime import timedelta

from aios_core.contracts.enums import DimensionLifecycle, ErrorCode, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.dimensions import DimensionRegistryService, DimensionTransitionRequest
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError

from tests.integration.test_v3_dimension_registry import (
    NOW,
    _request,
    _seed,
    _seed_clean_observation,
)


def _counts(store):
    return {
        kind: len(store.list_payloads(object_type=kind))
        for kind in (
            ObjectType.DIMENSION_DEFINITION,
            ObjectType.EVIDENCE_SET,
            ObjectType.DIMENSION_DERIVATION,
            ObjectType.DEPENDENCY,
        )
    }


def _ids(store, kind):
    return {
        item["object_id"]
        for item in store.list_payloads(object_type=kind)
    }


def test_changed_evidence_ref_conflicts_with_historical_transition_after_restart(tmp_path):
    db = tmp_path / "world.db"
    store, index, source = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposal = service.propose(
        _request(source).model_copy(
            update={"dimension_key": "dim:synthetic_changed_evidence_replay"}
        ),
        proposed_at=NOW,
    )

    evidence_a = _seed_clean_observation(
        store,
        object_id="obs_synthetic_changed_evidence_replay_a",
    )
    evidence_b = _seed_clean_observation(
        store,
        object_id="obs_synthetic_changed_evidence_replay_b",
    )
    assert evidence_a != evidence_b

    request_r1 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=1),
        new_lifecycle=DimensionLifecycle.TRIAL,
        reason="synthetic_test_only first lifecycle operation",
        evidence_refs=(evidence_a,),
    )
    changed_at_r1 = NOW + timedelta(minutes=30)
    first = service.transition(request_r1, changed_at=changed_at_r1)

    request_r2 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=2),
        new_lifecycle=DimensionLifecycle.ACTIVE,
        reason="synthetic_test_only second lifecycle operation",
        evidence_refs=(evidence_a,),
    )
    changed_at_r2 = NOW + timedelta(hours=1)
    second = service.transition(request_r2, changed_at=changed_at_r2)

    assert (first.new_revision, second.new_revision) == (2, 3)
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "active"

    world_revision = store.current_world_revision()
    counts = _counts(store)
    evidence_ids = _ids(store, ObjectType.EVIDENCE_SET)
    dependency_ids = _ids(store, ObjectType.DEPENDENCY)
    derivation_ids = _ids(store, ObjectType.DIMENSION_DERIVATION)
    definition_before = store.get_payload(proposal.dimension_id)
    history_before = definition_before["metadata"]["lifecycle_history"]

    # Reconstruct persistence, index, and registry before challenging R1 identity.
    del service, index, store
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)

    changed_evidence_request = request_r1.model_copy(
        update={"evidence_refs": (evidence_b,)}
    )
    try:
        service.transition(
            changed_evidence_request,
            changed_at=changed_at_r1,
        )
    except StoreError as exc:
        assert exc.code is ErrorCode.IDEMPOTENCY_CONFLICT
    else:
        raise AssertionError(
            "changed evidence_refs alone must conflict with the historical operation identity"
        )

    assert store.current_world_revision() == world_revision
    assert _counts(store) == counts
    assert _ids(store, ObjectType.EVIDENCE_SET) == evidence_ids
    assert _ids(store, ObjectType.DEPENDENCY) == dependency_ids
    assert _ids(store, ObjectType.DIMENSION_DERIVATION) == derivation_ids
    assert store.get_payload(proposal.dimension_id) == definition_before
    assert store.get_payload(proposal.dimension_id)["metadata"]["lifecycle_history"] == history_before
    assert store.get_payload(proposal.dimension_id)["revision"] == 3
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "active"

    # The original requests still replay to their original receipts without writes.
    replay_first = service.transition(request_r1, changed_at=changed_at_r1)
    assert replay_first == first
    replay_second = service.transition(request_r2, changed_at=changed_at_r2)
    assert replay_second == second
    assert store.current_world_revision() == world_revision
    assert _counts(store) == counts
    assert _ids(store, ObjectType.EVIDENCE_SET) == evidence_ids
    assert _ids(store, ObjectType.DEPENDENCY) == dependency_ids
    assert _ids(store, ObjectType.DIMENSION_DERIVATION) == derivation_ids
    assert store.get_payload(proposal.dimension_id) == definition_before
