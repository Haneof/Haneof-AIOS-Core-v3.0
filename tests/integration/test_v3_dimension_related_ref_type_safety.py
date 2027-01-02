"""M3 regression: MERGED/SPLIT dimension references must be DimensionDefinitions."""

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


def _fixture(tmp_path, transition: DimensionLifecycle):
    db = tmp_path / f"dimension-related-ref-{transition.value}.sqlite"
    store = SQLiteWorldStore(db)
    observation = Observation(
        object_id=f"obs_dimension_related_ref_{transition.value}",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="synthetic_dimension_related_ref_test",
        source_kind="conversation",
        modality="text",
        value="[SYNTHETIC] evidence for dimension lifecycle type-safety regression",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.dimension_related_ref.seed",
            expected_world_revision=0,
            reason="seed synthetic dimension lifecycle evidence",
            idempotency_key=f"dimension-related-ref:{transition.value}",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index, subject_id="user_1")
    proposal = DimensionProposalRequest(
        dimension_key=f"dim:synthetic_related_ref_{transition.value}",
        name="Synthetic related-reference target",
        description="A synthetic dimension used to verify exact related-reference types.",
        data_shape="evidence_grounded_time_series",
        evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="This synthetic lifecycle path needs its own axis.",
        continuity_rationale="The axis is maintained across multiple synthetic observations.",
        user_value_rationale="The test verifies durable lifecycle bookkeeping only.",
        maintenance_cost_rationale="The fixture stores only one synthetic observation.",
        confidence=0.8,
        update_method="synthetic evidence-backed revision",
        expected_value="exercise the related DimensionDefinition reference boundary",
    )
    proposed = service.propose(proposal, proposed_at=NOW + timedelta(minutes=1))
    dimension_ref = ObjectRef(object_id=proposed.dimension_id, revision=1)
    evidence_ref = ObjectRef(object_id=observation.object_id, revision=1)

    trial = service.transition(
        DimensionTransitionRequest(
            dimension_ref=dimension_ref,
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic candidate enters trial.",
            evidence_refs=(evidence_ref,),
        ),
        changed_at=NOW + timedelta(minutes=2),
    )
    active = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(
                object_id=proposed.dimension_id,
                revision=trial.new_revision,
            ),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic trial is activated.",
            evidence_refs=(evidence_ref,),
        ),
        changed_at=NOW + timedelta(minutes=3),
    )
    return store, service, proposed.dimension_id, active.new_revision, evidence_ref


@pytest.mark.parametrize(
    "target_lifecycle",
    [DimensionLifecycle.MERGED, DimensionLifecycle.SPLIT],
)
def test_terminal_dimension_transition_rejects_observation_as_related_dimension_without_writes(
    tmp_path, target_lifecycle
):
    store, service, dimension_id, active_revision, observation_ref = _fixture(
        tmp_path, target_lifecycle
    )
    before_world_revision = store.current_world_revision()
    before_dimension = store.get_payload(dimension_id)
    before_world_objects = {
        (item["object_type"], item["object_id"]): item
        for item in store.list_payloads()
    }
    tracked_artifact_types = (
        ObjectType.EVIDENCE_SET,
        ObjectType.DIMENSION_DEFINITION,
        ObjectType.DIMENSION_DERIVATION,
        ObjectType.DEPENDENCY,
    )
    before_artifact_counts = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in tracked_artifact_types
    }

    # ObjectRef is intentionally generic; the service must resolve and validate
    # the concrete object type before creating an EvidenceSet or new revision.
    request = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=dimension_id, revision=active_revision),
        new_lifecycle=target_lifecycle,
        reason="Reject an Observation smuggled into a related DimensionDefinition slot.",
        evidence_refs=(observation_ref,),
        related_dimension_refs=(observation_ref,),
    )

    with pytest.raises(
        ValueError,
        match="related_dimension_refs must point to dimensions",
    ):
        service.transition(request, changed_at=NOW + timedelta(minutes=4))

    assert store.current_world_revision() == before_world_revision
    after_world_objects = {
        (item["object_type"], item["object_id"]): item
        for item in store.list_payloads()
    }
    assert after_world_objects == before_world_objects
    assert {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in tracked_artifact_types
    } == before_artifact_counts

    after_dimension = store.get_payload(dimension_id)
    assert after_dimension["revision"] == before_dimension["revision"] == active_revision
    assert after_dimension["lifecycle"] == DimensionLifecycle.ACTIVE.value
    assert len(
        store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION,
            subject_id="user_1",
        )
    ) == 1
