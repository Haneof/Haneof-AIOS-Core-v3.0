"""M4: changing only changed_at cannot impersonate a historical lifecycle replay."""

from datetime import timedelta

from aios_core.contracts.enums import DimensionLifecycle, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.dimensions import DimensionRegistryService, DimensionTransitionRequest
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.contracts.errors import ErrorCode, StoreError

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


def test_changed_timestamp_conflicts_with_historical_transition_identity_after_advancement_and_restart(tmp_path):
    db = tmp_path / "world.db"
    store, index, source = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposal = service.propose(
        _request(source).model_copy(
            update={"dimension_key": "dim:synthetic_changed_timestamp_replay"}
        ),
        proposed_at=NOW,
    )
    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_synthetic_changed_timestamp_replay_evidence",
    )

    request_r1 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=1),
        new_lifecycle=DimensionLifecycle.TRIAL,
        reason="synthetic_test_only first lifecycle operation",
        evidence_refs=(clean_ref,),
    )
    changed_at_r1 = NOW + timedelta(minutes=30)
    first = service.transition(request_r1, changed_at=changed_at_r1)

    request_r2 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=2),
        new_lifecycle=DimensionLifecycle.ACTIVE,
        reason="synthetic_test_only second lifecycle operation",
        evidence_refs=(clean_ref,),
    )
    changed_at_r2 = NOW + timedelta(hours=1)
    second = service.transition(request_r2, changed_at=changed_at_r2)
    assert (first.new_revision, second.new_revision) == (2, 3)
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "active"

    world_revision = store.current_world_revision()
    counts = _counts(store)
    evidence_ids = _ids(store, ObjectType.EVIDENCE_SET)
    dependency_ids = _ids(store, ObjectType.DEPENDENCY)
    history = store.get_payload(proposal.dimension_id)["metadata"]["lifecycle_history"]
    assert len(history) == 2

    # Reconstruct every stateful object before challenging the original operation identity.
    del service, index, store
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)

    try:
        service.transition(
            request_r1,
            changed_at=changed_at_r1 + timedelta(seconds=1),
        )
    except StoreError as exc:
        assert exc.code is ErrorCode.IDEMPOTENCY_CONFLICT
    else:
        raise AssertionError("changed_at alone must conflict with the historical operation identity")

    assert store.current_world_revision() == world_revision
    assert _counts(store) == counts
    assert _ids(store, ObjectType.EVIDENCE_SET) == evidence_ids
    assert _ids(store, ObjectType.DEPENDENCY) == dependency_ids
    assert store.get_payload(proposal.dimension_id)["metadata"]["lifecycle_history"] == history
    assert store.get_payload(proposal.dimension_id)["revision"] == 3
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "active"

    # The original R1 and R2 must still return their original receipts without writes.
    replay_first = service.transition(request_r1, changed_at=changed_at_r1)
    assert replay_first == first
    replay_second = service.transition(request_r2, changed_at=changed_at_r2)
    assert replay_second == second
    assert store.current_world_revision() == world_revision
    assert _counts(store) == counts
    assert _ids(store, ObjectType.EVIDENCE_SET) == evidence_ids
    assert _ids(store, ObjectType.DEPENDENCY) == dependency_ids
    assert store.get_payload(proposal.dimension_id)["revision"] == 3
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "active"
