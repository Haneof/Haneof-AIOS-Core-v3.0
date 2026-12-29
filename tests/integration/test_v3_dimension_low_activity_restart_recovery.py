"""M4 regression: LOW_ACTIVITY recovery survives store/index/service restart."""

from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import DimensionLifecycle, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import DimensionProposalRequest, DimensionRegistryService, DimensionTransitionRequest
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 9, 20, 13, 20, tzinfo=timezone.utc)


def _seed(db):
    store = SQLiteWorldStore(db)
    observed = NOW - timedelta(days=1)
    evidence = Observation(
        object_id="obs_synthetic_low_activity_restart_recovery",
        subject_id="user_1",
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_low_activity_restart_recovery",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence for low-activity restart recovery regression.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.m4_low_activity_restart_recovery",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for M4 restart recovery",
            idempotency_key="test:m4:low-activity-restart-recovery:evidence",
            source_class=SourceClass.USER,
        ),
    )
    return store, evidence


def _proposal(evidence):
    return DimensionProposalRequest(
        dimension_key="dim:synthetic_low_activity_restart_recovery",
        name="Synthetic low-activity restart recovery",
        description="Synthetic dimension for restart recovery regression only.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="A distinct synthetic test axis.",
        continuity_rationale="One synthetic dimension is followed across a restart.",
        user_value_rationale="No user value is asserted by this test.",
        maintenance_cost_rationale="Temporary SQLite fixture only.",
        confidence=0.5,
        update_method="synthetic test fixture",
        expected_value="verify LOW_ACTIVITY recovery after restart",
    )


def _transition(service, dimension_id, revision, evidence, target, reason, changed_at):
    return service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=dimension_id, revision=revision),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        ),
        changed_at=changed_at,
    )


def test_low_activity_dimension_recovers_after_store_and_index_restart(tmp_path):
    db = tmp_path / "low-activity-restart-recovery.sqlite"
    store, evidence = _seed(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_proposal(evidence), proposed_at=NOW)

    first = _transition(service, proposed.dimension_id, 1, evidence, DimensionLifecycle.TRIAL,
                        "Synthetic: enter trial.", NOW + timedelta(days=1))
    second = _transition(service, proposed.dimension_id, first.new_revision, evidence, DimensionLifecycle.ACTIVE,
                         "Synthetic: activate dimension.", NOW + timedelta(days=2))
    third = _transition(service, proposed.dimension_id, second.new_revision, evidence, DimensionLifecycle.LOW_ACTIVITY,
                        "Synthetic: temporarily lower activity.", NOW + timedelta(days=3))

    # Simulate a new process: discard service objects and reconstruct from SQLite.
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    recovered = store.get_payload(proposed.dimension_id)
    assert recovered["revision"] == third.new_revision == 4
    assert recovered["lifecycle"] == DimensionLifecycle.LOW_ACTIVITY.value
    assert len(recovered["metadata"]["lifecycle_history"]) == 3
    assert recovered["metadata"]["lifecycle_history"][-1]["evidence_set_ref"] == {
        "object_id": third.evidence_set_id, "revision": 1,
    }
    assert [store.get_payload(proposed.dimension_id, revision=n)["lifecycle"] for n in (1, 2, 3)] == [
        "candidate", "trial", "active",
    ]

    fourth = _transition(service, proposed.dimension_id, recovered["revision"], evidence, DimensionLifecycle.ACTIVE,
                         "Synthetic: resume active maintenance after restart.", NOW + timedelta(days=4))

    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    final = store.get_payload(proposed.dimension_id)
    assert final["revision"] == fourth.new_revision == 5
    assert final["lifecycle"] == DimensionLifecycle.ACTIVE.value
    history = final["metadata"]["lifecycle_history"]
    assert [(item["from"], item["to"]) for item in history] == [
        ("candidate", "trial"), ("trial", "active"),
        ("active", "low_activity"), ("low_activity", "active"),
    ]
    assert [item["reason"] for item in history] == [
        "Synthetic: enter trial.", "Synthetic: activate dimension.",
        "Synthetic: temporarily lower activity.",
        "Synthetic: resume active maintenance after restart.",
    ]
    assert [item["changed_at"] for item in history] == [
        (NOW + timedelta(days=day)).isoformat() for day in (1, 2, 3, 4)
    ]

    receipts = (first, second, third, fourth)
    assert len({receipt.evidence_set_id for receipt in receipts}) == 4
    dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    source_ref = {"object_id": evidence.object_id, "revision": 1}
    for revision, (receipt, entry) in enumerate(zip(receipts, history, strict=True), start=2):
        evidence_ref = {"object_id": receipt.evidence_set_id, "revision": 1}
        dimension_ref = {"object_id": proposed.dimension_id, "revision": revision}
        assert entry["evidence_set_ref"] == evidence_ref
        evidence_payload = store.get_payload(receipt.evidence_set_id, revision=1)
        assert evidence_payload["object_type"] == ObjectType.EVIDENCE_SET.value
        assert evidence_payload["member_refs"] == [source_ref]
        assert evidence_payload["support_refs"] == [source_ref]
        assert any(row.get("dependent_ref") == dimension_ref and row.get("dependency_ref") == evidence_ref
                   and row.get("dependency_type") == "dimension_lifecycle_uses_evidence_set"
                   for row in dependencies)
        assert any(row.get("dependent_ref") == evidence_ref and row.get("dependency_ref") == source_ref
                   and row.get("dependency_type") == "dimension_transition_evidence_contains_source"
                   for row in dependencies)

    current = [item for item in service.current_dimensions() if item.object_id == proposed.dimension_id]
    assert [(item.revision, item.lifecycle) for item in current] == [(5, DimensionLifecycle.ACTIVE)]
    recalled = index.recall_candidates(
        "Synthetic low-activity restart recovery",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    matching = [hit for hit in recalled.hits if hit.object_id == proposed.dimension_id]
    assert len(matching) == 1 and matching[0].revision == 5
