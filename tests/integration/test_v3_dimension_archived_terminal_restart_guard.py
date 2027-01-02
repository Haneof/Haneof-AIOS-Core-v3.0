"""M4 regression: Archived remains terminal and history survives process restart."""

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

UTC = timezone.utc
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
DIMENSION_KEY = "dim:synthetic_archived_terminal_guard"


def _seed(db_path):
    store = SQLiteWorldStore(db_path)
    observed_at = NOW - timedelta(days=1)
    observation = Observation(
        object_id="obs_synthetic_archived_terminal_guard",
        subject_id="user_1",
        occurred=TemporalExtent.point(observed_at),
        learned_at=observed_at,
        recorded_at=observed_at,
        created_by="synthetic_test_only:m4_archived_terminal_guard",
        source_kind="conversation",
        modality="text",
        value="Synthetic source for Archived terminal-state restart regression.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.m4.archived_terminal_guard.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for Archived terminal guard",
            idempotency_key="test:m4:archived-terminal-guard:seed",
            source_class=SourceClass.USER,
        ),
    )
    return store, observation


def _proposal(observation):
    return DimensionProposalRequest(
        dimension_key=DIMENSION_KEY,
        name="Synthetic Archived Terminal Guard",
        description="Synthetic dimension for terminal-state lifecycle regression.",
        data_shape="time-indexed synthetic observations",
        evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="A distinct synthetic lifecycle audit axis.",
        continuity_rationale="The regression follows one dimension through its terminal state.",
        user_value_rationale="No user value is asserted by this synthetic test.",
        maintenance_cost_rationale="Temporary SQLite fixture only.",
        confidence=0.5,
        update_method="synthetic evidence-backed lifecycle transitions",
        expected_value="verify Archived terminal behavior after restart",
    )


def _transition(service, dimension_id, revision, observation, target, reason, changed_at):
    return service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=dimension_id, revision=revision),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
        ),
        changed_at=changed_at,
    )


def test_archived_dimension_remains_terminal_and_historical_after_restart(tmp_path):
    db_path = tmp_path / "archived-terminal-restart.sqlite"
    store, observation = _seed(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_proposal(observation), proposed_at=NOW)

    trial = _transition(
        service, proposed.dimension_id, 1, observation, DimensionLifecycle.TRIAL,
        "Synthetic: enter trial.", NOW + timedelta(days=1),
    )
    active = _transition(
        service, proposed.dimension_id, trial.new_revision, observation, DimensionLifecycle.ACTIVE,
        "Synthetic: activate dimension.", NOW + timedelta(days=2),
    )
    archived = _transition(
        service, proposed.dimension_id, active.new_revision, observation, DimensionLifecycle.ARCHIVED,
        "Synthetic: archive after long-term review.", NOW + timedelta(days=3),
    )
    assert (trial.new_revision, active.new_revision, archived.new_revision) == (2, 3, 4)
    assert archived.new_lifecycle == DimensionLifecycle.ARCHIVED.value

    # Simulate a new process by reconstructing every stateful service object.
    del service, index, store
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)

    historical_states = ("candidate", "trial", "active", "archived")
    for revision, lifecycle in enumerate(historical_states, start=1):
        historical = store.get_payload(proposed.dimension_id, revision=revision)
        assert historical["revision"] == revision
        assert historical["lifecycle"] == lifecycle

    current_terminal = [
        item for item in service.current_dimensions(include_terminal=True)
        if item.object_id == proposed.dimension_id
    ]
    assert len(current_terminal) == 1
    assert current_terminal[0].revision == 4
    assert current_terminal[0].lifecycle is DimensionLifecycle.ARCHIVED

    # Terminal history is opt-in for registry reads; ordinary/default reads stay active-only.
    assert not [
        item for item in service.current_dimensions()
        if item.object_id == proposed.dimension_id
    ]
    nonterminal = [
        item for item in service.current_dimensions(include_terminal=False)
        if item.object_id == proposed.dimension_id
    ]
    assert nonterminal == []

    found = service.find_by_key(DIMENSION_KEY)
    assert found is not None
    assert found.object_id == proposed.dimension_id
    assert found.revision == 4
    assert found.lifecycle is DimensionLifecycle.ARCHIVED

    archived_payload = store.get_payload(proposed.dimension_id)
    assert service.source_admission.is_admitted(
        proposed.dimension_id,
        ObjectType.DIMENSION_DEFINITION.value,
        archived_payload,
    ) is False
    assert service._is_archived_terminal_registry_readable(
        proposed.dimension_id,
        archived_payload,
    )
    prior_payload = store.get_payload(proposed.dimension_id, revision=3)
    assert not service._is_archived_terminal_registry_readable(
        proposed.dimension_id,
        prior_payload,
    )
    wrong_type_payload = {**archived_payload, "object_type": ObjectType.OBSERVATION.value}
    assert not service._is_archived_terminal_registry_readable(
        proposed.dimension_id,
        wrong_type_payload,
    )

    other_owner = DimensionRegistryService(
        store=store,
        index=index,
        subject_id="user_2",
    )
    assert not [
        item for item in other_owner.current_dimensions(include_terminal=True)
        if item.object_id == proposed.dimension_id
    ]
    assert not other_owner._is_archived_terminal_registry_readable(
        proposed.dimension_id,
        archived_payload,
    )

    # A foreign account cannot attempt a terminal transition, even when it
    # supplies the current revision and otherwise-valid synthetic evidence.
    cross_owner_world_revision = store.current_world_revision()
    cross_owner_evidence_sets = store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    cross_owner_dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    with pytest.raises(
        ValueError,
        match="dimension transition target crosses the runtime subject scope",
    ):
        _transition(
            other_owner, proposed.dimension_id, 4, observation,
            DimensionLifecycle.ACTIVE,
            "Synthetic: foreign owner must not transition another account's dimension.",
            NOW + timedelta(days=4),
        )
    assert store.current_world_revision() == cross_owner_world_revision
    assert store.list_payloads(object_type=ObjectType.EVIDENCE_SET) == cross_owner_evidence_sets
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY) == cross_owner_dependencies
    assert store.get_payload(proposed.dimension_id) == archived_payload

    recalled = index.recall_candidates(
        "Synthetic Archived Terminal Guard",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    assert proposed.dimension_id not in {hit.object_id for hit in recalled.hits}

    world_revision_before = store.current_world_revision()
    evidence_sets_before = store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    dependencies_before = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    archived_payload_before = store.get_payload(proposed.dimension_id)

    with pytest.raises(
        ValueError,
        match="illegal dimension lifecycle transition: archived -> active",
    ):
        _transition(
            service, proposed.dimension_id, 4, observation, DimensionLifecycle.ACTIVE,
            "Synthetic: attempt forbidden reactivation from Archived.", NOW + timedelta(days=4),
        )

    assert store.current_world_revision() == world_revision_before
    assert store.get_payload(proposed.dimension_id) == archived_payload_before
    assert store.list_payloads(object_type=ObjectType.EVIDENCE_SET) == evidence_sets_before
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY) == dependencies_before
    assert store.get_payload(proposed.dimension_id)["revision"] == 4
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == DimensionLifecycle.ARCHIVED.value
