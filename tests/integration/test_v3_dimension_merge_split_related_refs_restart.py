"""M4 regression: Merge/Split related DimensionDefinition refs survive restart."""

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

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _seed(tmp_path):
    db = tmp_path / "merge-split-related-refs.sqlite"
    store = SQLiteWorldStore(db)
    at = NOW - timedelta(days=1)
    obs = Observation(
        object_id="obs_m4_merge_split_synthetic",
        subject_id="user_1",
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_test_only:m4_merge_split_related_refs",
        source_kind="conversation",
        modality="text",
        value="Synthetic evidence for Merge/Split lifecycle persistence.",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [obs],
        OperationRequest(
            operation_name="test.m4.merge_split.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic merge split evidence",
            idempotency_key="test:m4:merge-split:seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return db, store, index, obs


def _proposal(obs, key):
    return DimensionProposalRequest(
        dimension_key=key,
        name=f"Synthetic {key}",
        description="Synthetic dimension for Merge/Split persistence regression.",
        data_shape="time-indexed synthetic observations",
        evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="A distinct synthetic observation axis.",
        continuity_rationale="One synthetic axis remains independently addressable.",
        user_value_rationale="No user value is asserted by this fixture.",
        maintenance_cost_rationale="Temporary SQLite only.",
        confidence=0.5,
        update_method="synthetic evidence-backed lifecycle transitions",
        expected_value="verify durable related dimension references",
    )


def _make_active(service, obs, key, offset):
    proposed = service.propose(_proposal(obs, key), proposed_at=NOW + timedelta(minutes=offset))
    evidence = ObjectRef(object_id=obs.object_id, revision=1)
    trial = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic fixture enters trial.",
            evidence_refs=(evidence,),
        ),
        changed_at=NOW + timedelta(hours=offset + 1),
    )
    active = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=trial.new_revision),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic fixture becomes active.",
            evidence_refs=(evidence,),
        ),
        changed_at=NOW + timedelta(hours=offset + 2),
    )
    return proposed.dimension_id, active.new_revision


@pytest.mark.parametrize(
    ("target_lifecycle", "related_keys"),
    [
        (DimensionLifecycle.MERGED, ("dim:merge_target",)),
        (DimensionLifecycle.SPLIT, ("dim:split_target_a", "dim:split_target_b")),
    ],
)
def test_merge_and_split_keep_exact_related_dimension_revisions_after_restart(
    tmp_path, target_lifecycle, related_keys
):
    db, store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    source_id, source_revision = _make_active(
        service, obs, f"dim:source_{target_lifecycle.value}", 1
    )
    related = [
        _make_active(service, obs, key, 10 + i * 5)
        for i, key in enumerate(related_keys)
    ]
    related_refs = tuple(
        ObjectRef(object_id=dimension_id, revision=revision)
        for dimension_id, revision in related
    )
    request = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=source_id, revision=source_revision),
        new_lifecycle=target_lifecycle,
        reason=f"Synthetic evidence-backed {target_lifecycle.value} transition.",
        evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        related_dimension_refs=related_refs,
    )
    changed_at = NOW + timedelta(days=2)
    receipt = service.transition(request, changed_at=changed_at)
    assert receipt.previous_revision == source_revision
    assert receipt.new_revision == source_revision + 1
    assert receipt.new_lifecycle == target_lifecycle.value

    world_revision_after_transition = store.current_world_revision()
    replay = service.transition(request, changed_at=changed_at)
    assert replay == receipt
    assert store.current_world_revision() == world_revision_after_transition

    del service, index, store
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)

    prior = store.get_payload(source_id, revision=source_revision)
    current = store.get_payload(source_id, revision=receipt.new_revision)
    assert prior["lifecycle"] == DimensionLifecycle.ACTIVE.value
    assert current["lifecycle"] == target_lifecycle.value
    history = current["metadata"]["lifecycle_history"]
    transition = history[-1]
    assert transition["from"] == DimensionLifecycle.ACTIVE.value
    assert transition["to"] == target_lifecycle.value
    assert transition["reason"] == request.reason
    assert datetime.fromisoformat(transition["changed_at"]) == changed_at
    assert transition["evidence_set_ref"]["revision"] == 1
    assert transition["related_dimension_refs"] == [
        {"object_id": ref.object_id, "revision": ref.revision}
        for ref in related_refs
    ]

    for dimension_id, revision in related:
        related_payload = store.get_payload(dimension_id, revision=revision)
        assert related_payload["lifecycle"] == DimensionLifecycle.ACTIVE.value
        assert related_payload["revision"] == revision

    assert not [
        item for item in service.current_dimensions(include_terminal=False)
        if item.object_id == source_id
    ]
    terminal = [
        item for item in service.current_dimensions(include_terminal=True)
        if item.object_id == source_id
    ]
    assert len(terminal) == 1
    assert terminal[0].revision == receipt.new_revision
    assert terminal[0].lifecycle == target_lifecycle

    # Explicit registry inspection does not make this terminal record an
    # ordinary memory source. The exception is current, typed and owner-local.
    terminal_payload = store.get_payload(source_id)
    assert service.source_admission.is_admitted(
        source_id,
        ObjectType.DIMENSION_DEFINITION.value,
        terminal_payload,
    ) is False
    assert service._is_merge_split_terminal_registry_readable(
        source_id,
        terminal_payload,
    )
    assert source_id not in {
        item.object_id for item in service.current_dimensions()
    }

    stale_terminal_payload = {
        **terminal_payload,
        "revision": terminal_payload["revision"] - 1,
    }
    assert not service._is_merge_split_terminal_registry_readable(
        source_id,
        stale_terminal_payload,
    )
    wrong_type_payload = {
        **terminal_payload,
        "object_type": ObjectType.OBSERVATION.value,
    }
    assert not service._is_merge_split_terminal_registry_readable(
        source_id,
        wrong_type_payload,
    )

    foreign_service = DimensionRegistryService(
        store=store,
        index=index,
        subject_id="user_2",
    )
    assert source_id not in {
        item.object_id
        for item in foreign_service.current_dimensions(include_terminal=True)
    }
    assert not foreign_service._is_merge_split_terminal_registry_readable(
        source_id,
        terminal_payload,
    )

    found_by_key = service.find_by_key(
        str(terminal[0].metadata.get("dimension_key") or "")
    )
    assert found_by_key is not None
    assert found_by_key.object_id == source_id
    assert found_by_key.revision == receipt.new_revision
    assert found_by_key.lifecycle == target_lifecycle

    world_revision_before_reversal = store.current_world_revision()
    evidence_before_reversal = store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    dependencies_before_reversal = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    with pytest.raises(
        ValueError,
        match=f"illegal dimension lifecycle transition: {target_lifecycle.value} -> active",
    ):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=source_id, revision=receipt.new_revision),
                new_lifecycle=DimensionLifecycle.ACTIVE,
                reason="Synthetic forbidden reversal from terminal Merge/Split state.",
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=changed_at + timedelta(days=1),
        )
    assert store.current_world_revision() == world_revision_before_reversal
    assert store.list_payloads(object_type=ObjectType.EVIDENCE_SET) == evidence_before_reversal
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY) == dependencies_before_reversal
    assert store.get_payload(source_id)["revision"] == receipt.new_revision
    assert store.get_payload(source_id)["lifecycle"] == target_lifecycle.value
