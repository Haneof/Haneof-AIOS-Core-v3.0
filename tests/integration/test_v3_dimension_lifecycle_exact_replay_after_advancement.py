"""M4: historical exact lifecycle replay stays write-free after later advancement."""

from datetime import timedelta, timezone

from aios_core.contracts.enums import DimensionLifecycle, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.dimensions import DimensionRegistryService, DimensionTransitionRequest
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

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


def test_historical_transition_exact_replay_after_later_advancement_is_write_free(tmp_path):
    db = tmp_path / "historical-lifecycle-exact-replay-after-advancement.sqlite"
    store, index, evidence = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposal = _request(evidence).model_copy(
        update={"dimension_key": "dim:synthetic_historical_replay_advancement"}
    )
    proposed = service.propose(proposal, proposed_at=NOW)
    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_synthetic_historical_replay_transition_evidence",
    )

    request_r1 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
        new_lifecycle=DimensionLifecycle.TRIAL,
        reason="synthetic_test_only first lifecycle transition",
        evidence_refs=(clean_ref,),
    )
    changed_at_r1 = NOW + timedelta(minutes=30)
    first = service.transition(request_r1, changed_at=changed_at_r1)
    assert first.new_revision == 2
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "trial"

    request_r2 = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
        new_lifecycle=DimensionLifecycle.ACTIVE,
        reason="synthetic_test_only second lifecycle transition",
        evidence_refs=(clean_ref,),
    )
    changed_at_r2 = NOW + timedelta(hours=1)
    second = service.transition(request_r2, changed_at=changed_at_r2)
    assert second.new_revision == 3
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "active"

    revision_after_second = store.current_world_revision()
    counts_after_second = _counts(store)
    history_after_second = store.get_payload(proposed.dimension_id)["metadata"][
        "lifecycle_history"
    ]
    evidence_ids_after_second = {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    }
    dependency_ids_after_second = {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    }

    # A fresh process replays R1 from its original Candidate@1 pin after the
    # same DimensionDefinition has already advanced through R2 to Active@3.
    del service, index, store
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    replay_first = service.transition(request_r1, changed_at=changed_at_r1)

    assert replay_first == first
    assert replay_first.new_revision == 2
    assert store.current_world_revision() == revision_after_second
    assert _counts(store) == counts_after_second
    assert store.get_payload(proposed.dimension_id)["revision"] == 3
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "active"
    assert store.get_payload(proposed.dimension_id)["metadata"]["lifecycle_history"] == (
        history_after_second
    )
    assert {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    } == evidence_ids_after_second
    assert {
        item["object_id"]
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    } == dependency_ids_after_second

    # R2 must also remain exactly replayable, without changing the current head.
    replay_second = service.transition(request_r2, changed_at=changed_at_r2)
    assert replay_second == second
    assert store.current_world_revision() == revision_after_second
    assert _counts(store) == counts_after_second
    assert store.get_payload(proposed.dimension_id)["revision"] == 3
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "active"

    # A changed request must fail closed even when it refers to R1's historical
    # Candidate@1 revision; it must not rewrite or downgrade the current state.
    changed_request = request_r1.model_copy(
        update={"reason": "synthetic_test_only altered historical replay"}
    )
    from aios_core.contracts.errors import ErrorCode, StoreError

    try:
        service.transition(changed_request, changed_at=changed_at_r1)
    except StoreError as exc:
        assert exc.code is ErrorCode.IDEMPOTENCY_CONFLICT
    else:
        raise AssertionError("changed historical replay must fail closed")
    assert store.current_world_revision() == revision_after_second
    assert _counts(store) == counts_after_second
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "active"
    assert store.get_payload(proposed.dimension_id)["revision"] == 3
