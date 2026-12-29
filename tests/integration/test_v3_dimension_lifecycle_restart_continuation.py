"""M4 regression: lifecycle transitions survive process/store/index reconstruction."""

from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import DimensionLifecycle, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

UTC = timezone.utc
START = datetime(2026, 9, 20, 13, 20, tzinfo=UTC)


def _seed_evidence(store):
    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.models import Observation
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent

    evidence = Observation(
        object_id="obs_synthetic_dormant_reactivation_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(START - timedelta(days=1)),
        learned_at=START - timedelta(days=1),
        recorded_at=START - timedelta(days=1),
        created_by="synthetic_test_only:m4_dormant_reactivation",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence supporting a lifecycle audit regression only.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.m4_dormant_reactivation",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for M4 lifecycle audit regression",
            idempotency_key="test:m4:dormant-reactivation:evidence",
            source_class=SourceClass.USER,
        ),
    )
    return evidence


def test_dimension_lifecycle_continues_after_each_store_and_index_restart(tmp_path):
    db = tmp_path / "dimension-dormant-reactivation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    evidence = _seed_evidence(store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)

    proposal = DimensionProposalRequest(
        dimension_key="dim:synthetic_dormant_reactivation",
        name="Synthetic dormant reactivation audit",
        description="A synthetic observation axis for lifecycle regression testing.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="Synthetic test-only distinct observation axis.",
        continuity_rationale="The test follows one fixed synthetic axis across lifecycle states.",
        user_value_rationale="No user value is asserted; this is a mechanism regression.",
        maintenance_cost_rationale="Temporary SQLite fixture with no external resources.",
        confidence=0.5,
        update_method="synthetic test fixture",
        expected_value="verify durable lifecycle provenance",
    )
    proposed = service.propose(proposal, proposed_at=START)
    assert proposed.lifecycle == DimensionLifecycle.CANDIDATE.value

    transitions = (
        (DimensionLifecycle.TRIAL, "synthetic test: begin trial", 1),
        (DimensionLifecycle.DORMANT, "synthetic test: lower maintenance while dormant", 2),
        (DimensionLifecycle.REACTIVATED, "synthetic test: new evidence warrants reactivation", 3),
        (DimensionLifecycle.ACTIVE, "synthetic test: resume active observation", 4),
    )
    receipts = []
    expected_states = [
        ("candidate", "trial"),
        ("trial", "dormant"),
        ("dormant", "reactivated"),
        ("reactivated", "active"),
    ]
    for target, reason, minute in transitions:
        store = SQLiteWorldStore(db)
        index = WorldSearchIndex(db, store=store)
        index.rebuild()
        service = DimensionRegistryService(store=store, index=index)
        previous = store.get_payload(proposed.dimension_id)
        request = DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=previous["revision"]),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        )
        receipt = service.transition(request, changed_at=START + timedelta(minutes=minute))
        receipts.append(receipt)

        store = SQLiteWorldStore(db)
        index = WorldSearchIndex(db, store=store)
        index.rebuild()
        service = DimensionRegistryService(store=store, index=index)
        recovered = store.get_payload(proposed.dimension_id)
        assert recovered["revision"] == minute + 1
        assert recovered["lifecycle"] == target.value
        assert len(recovered["metadata"]["lifecycle_history"]) == minute
        assert recovered["metadata"]["lifecycle_history"][-1]["evidence_set_ref"] == {
            "object_id": receipt.evidence_set_id, "revision": 1
        }
        evidence_payload = store.get_payload(receipt.evidence_set_id, revision=1)
        assert evidence_payload["object_type"] == ObjectType.EVIDENCE_SET.value
        assert evidence_payload["member_refs"] == [{"object_id": evidence.object_id, "revision": 1}]
        assert evidence_payload["support_refs"] == [{"object_id": evidence.object_id, "revision": 1}]
        assert any(
            row.get("dependency_ref") == {"object_id": receipt.evidence_set_id, "revision": 1}
            and row.get("dependent_ref") == {"object_id": proposed.dimension_id, "revision": minute + 1}
            for row in store.list_payloads(object_type=ObjectType.DEPENDENCY)
        )
        current_rows = [item for item in service.current_dimensions(include_terminal=True) if item.object_id == proposed.dimension_id]
        assert len(current_rows) == 1 and current_rows[0].revision == minute + 1
        recalled = index.recall_candidates(
            "synthetic dormant reactivation audit",
            object_types=[ObjectType.DIMENSION_DEFINITION.value],
        )
        assert [hit.revision for hit in recalled.hits if hit.object_id == proposed.dimension_id] == [minute + 1]

    current = store.get_payload(proposed.dimension_id)
    assert current["revision"] == 5
    assert current["lifecycle"] == DimensionLifecycle.ACTIVE.value

    expected_states = [
        ("candidate", "trial"),
        ("trial", "dormant"),
        ("dormant", "reactivated"),
        ("reactivated", "active"),
    ]
    history = current["metadata"]["lifecycle_history"]
    assert len(history) == 4

    evidence_set_ids = [receipt.evidence_set_id for receipt in receipts]
    assert len(set(evidence_set_ids)) == 4
    for index_in_history, (entry, expected, receipt, transition) in enumerate(
        zip(history, expected_states, receipts, transitions, strict=True),
        start=1,
    ):
        target, reason, minute = transition
        assert (entry["from"], entry["to"]) == expected
        assert entry["reason"] == reason
        assert entry["changed_at"] == (
            START + timedelta(minutes=minute)
        ).isoformat()
        assert entry["evidence_set_ref"] == {
            "object_id": receipt.evidence_set_id,
            "revision": 1,
        }
        assert entry["related_dimension_refs"] == []

        evidence_payload = store.get_payload(
            receipt.evidence_set_id,
            revision=1,
        )
        assert evidence_payload["object_type"] == ObjectType.EVIDENCE_SET.value
        assert evidence_payload["member_refs"] == [
            {"object_id": evidence.object_id, "revision": 1}
        ]
        assert evidence_payload["support_refs"] == [
            {"object_id": evidence.object_id, "revision": 1}
        ]
        assert evidence_payload["metadata"]["dimension_registry_mode"] == "transition"

        dependency_rows = store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
        )
        assert any(
            row.get("dependency_ref") == {
                "object_id": receipt.evidence_set_id,
                "revision": 1,
            }
            and row.get("dependent_ref") == {
                "object_id": proposed.dimension_id,
                "revision": index_in_history + 1,
            }
            for row in dependency_rows
        )

    expected_lifecycles = [
        "candidate",
        "trial",
        "dormant",
        "reactivated",
        "active",
    ]
    for revision, lifecycle in enumerate(expected_lifecycles, start=1):
        historical = store.get_payload(proposed.dimension_id, revision=revision)
        assert historical["lifecycle"] == lifecycle

    current_dimensions = service.current_dimensions(include_terminal=True)
    matching = [
        item for item in current_dimensions
        if item.object_id == proposed.dimension_id
    ]
    assert len(matching) == 1
    assert matching[0].revision == 5
    assert matching[0].lifecycle is DimensionLifecycle.ACTIVE

    recalled = index.recall_candidates(
        "synthetic dormant reactivation audit",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    hits = [hit for hit in recalled.hits if hit.object_id == proposed.dimension_id]
    assert len(hits) == 1
    assert hits[0].revision == 5
