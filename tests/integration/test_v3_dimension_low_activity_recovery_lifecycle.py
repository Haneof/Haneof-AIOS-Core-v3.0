"""M4 regression: a temporarily low-activity dimension remains recoverable."""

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


def _seed(tmp_path):
    db = tmp_path / "low-activity-recovery.sqlite"
    store = SQLiteWorldStore(db)
    observed = NOW - timedelta(days=1)
    obs = Observation(
        object_id="obs_synthetic_low_activity_recovery",
        subject_id="user_1",
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_low_activity_recovery",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence for low-activity recovery lifecycle regression.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [obs],
        OperationRequest(
            operation_name="test.seed.m4_low_activity_recovery",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for M4 low-activity recovery",
            idempotency_key="test:m4:low-activity-recovery:evidence",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, obs


def _request(obs):
    return DimensionProposalRequest(
        dimension_key="dim:synthetic_low_activity_recovery",
        name="Synthetic low-activity recovery",
        description="A synthetic dimension used only for lifecycle regression.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="A distinct synthetic test axis.",
        continuity_rationale="The regression follows one fixed synthetic axis.",
        user_value_rationale="No user value is asserted by this test.",
        maintenance_cost_rationale="Temporary SQLite fixture only.",
        confidence=0.5,
        update_method="synthetic test fixture",
        expected_value="verify recoverable low-activity lifecycle",
    )


def test_active_dimension_recovers_from_low_activity_with_auditable_revisions(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)

    transitions = []
    current_revision = 1
    transition_times = []
    for offset, target, reason in (
        (1, DimensionLifecycle.TRIAL, "Synthetic AI decision: begin trial."),
        (2, DimensionLifecycle.ACTIVE, "Synthetic AI decision: activate."),
        (3, DimensionLifecycle.LOW_ACTIVITY, "Synthetic AI decision: mark temporary low activity."),
        (4, DimensionLifecycle.ACTIVE, "Synthetic AI decision: resume active maintenance."),
    ):
        changed_at = NOW + timedelta(days=offset)
        receipt = service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=current_revision),
                new_lifecycle=target,
                reason=reason,
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=changed_at,
        )
        current_revision = receipt.new_revision
        transitions.append(receipt)
        transition_times.append(changed_at)

    expected = ["candidate", "trial", "active", "low_activity", "active"]
    for revision, lifecycle in enumerate(expected, start=1):
        historical = store.get_payload(proposed.dimension_id, revision=revision)
        assert historical["revision"] == revision
        assert historical["lifecycle"] == lifecycle

    final = store.get_payload(proposed.dimension_id)
    history = final["metadata"]["lifecycle_history"]
    assert [(entry["from"], entry["to"]) for entry in history] == [
        ("candidate", "trial"), ("trial", "active"),
        ("active", "low_activity"), ("low_activity", "active"),
    ]
    assert [entry["reason"] for entry in history] == [
        "Synthetic AI decision: begin trial.",
        "Synthetic AI decision: activate.",
        "Synthetic AI decision: mark temporary low activity.",
        "Synthetic AI decision: resume active maintenance.",
    ]
    assert [entry["changed_at"] for entry in history] == [
        changed_at.isoformat() for changed_at in transition_times
    ]
    assert len({receipt.evidence_set_id for receipt in transitions}) == 4

    dependency_rows = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    for revision, (receipt, entry) in enumerate(zip(transitions, history, strict=True), start=2):
        evidence = store.get_payload(receipt.evidence_set_id, revision=1)
        evidence_ref = {"object_id": receipt.evidence_set_id, "revision": 1}
        dimension_ref = {"object_id": proposed.dimension_id, "revision": revision}
        source_ref = {"object_id": obs.object_id, "revision": 1}
        assert evidence["member_refs"] == [source_ref]
        assert evidence["support_refs"] == [source_ref]
        assert entry["evidence_set_ref"] == evidence_ref
        assert any(
            row.get("dependent_ref") == dimension_ref
            and row.get("dependency_ref") == evidence_ref
            and row.get("dependency_type") == "dimension_lifecycle_uses_evidence_set"
            for row in dependency_rows
        )
        assert any(
            row.get("dependent_ref") == evidence_ref
            and row.get("dependency_ref") == source_ref
            and row.get("dependency_type") == "dimension_transition_evidence_contains_source"
            for row in dependency_rows
        )

    assert final["lifecycle"] == DimensionLifecycle.ACTIVE.value
    assert final["revision"] == 5
    current = service.current_dimensions()
    assert [(item.object_id, item.revision, item.lifecycle) for item in current] == [
        (proposed.dimension_id, 5, DimensionLifecycle.ACTIVE)
    ]
    hits = index.recall_candidates(
        "Synthetic low-activity recovery",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    matching = [hit for hit in hits.hits if hit.object_id == proposed.dimension_id]
    assert matching and matching[0].revision == 5
