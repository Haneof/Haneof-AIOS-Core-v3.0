"""M4 regression: a temporarily low-activity dimension remains recoverable."""

from datetime import timedelta

from aios_core.contracts.enums import DimensionLifecycle
from aios_core.contracts.refs import ObjectRef
from aios_core.dimensions import DimensionTransitionRequest, DimensionRegistryService


def test_active_dimension_recovers_from_low_activity_with_auditable_revisions(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)

    transitions = []
    current_revision = 1
    for offset, target, reason in (
        (1, DimensionLifecycle.TRIAL, "Synthetic AI decision: begin trial."),
        (2, DimensionLifecycle.ACTIVE, "Synthetic AI decision: activate."),
        (3, DimensionLifecycle.LOW_ACTIVITY, "Synthetic AI decision: mark temporary low activity."),
        (4, DimensionLifecycle.ACTIVE, "Synthetic AI decision: resume active maintenance."),
    ):
        receipt = service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=current_revision),
                new_lifecycle=target,
                reason=reason,
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(days=offset),
        )
        current_revision = receipt.new_revision
        transitions.append(receipt)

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
    assert len({receipt.evidence_set_id for receipt in transitions}) == 4
    for receipt, entry in zip(transitions, history):
        evidence = store.get_payload(receipt.evidence_set_id, revision=1)
        assert evidence["member_refs"] == [{"object_id": obs.object_id, "revision": 1}]
        assert entry["evidence_set_ref"] == {"object_id": receipt.evidence_set_id, "revision": 1}

    assert final["lifecycle"] == DimensionLifecycle.ACTIVE.value
    assert final["revision"] == 5
    current = service.current_dimensions()
    assert [(item.object_id, item.revision, item.lifecycle) for item in current] == [
        (proposed.dimension_id, 5, DimensionLifecycle.ACTIVE)
    ]
    hits = index.recall_candidates("学习能力", object_types=["dimension_definition"])
    matching = [hit for hit in hits.hits if hit.object_id == proposed.dimension_id]
    assert matching and matching[0].revision == 5
