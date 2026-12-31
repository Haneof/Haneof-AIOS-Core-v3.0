"""M3 durable replay regression for dimension proposals across SQLite restart.

All fixtures are synthetic and hermetic: no providers, credentials, network, or paid services.
"""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import DimensionLifecycle, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import DimensionProposalRequest, DimensionRegistryService
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 20, 13, 20, tzinfo=timezone.utc)


def _seed_synthetic_world(db_path):
    store = SQLiteWorldStore(db_path)
    observation = Observation(
        object_id="obs_synthetic_dimension_proposal_restart_replay",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="synthetic_test_only:dimension_proposal_restart_replay",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only evidence for a durable dimension Candidate proposal",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.dimension_proposal_restart_replay",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for durable proposal replay",
            idempotency_key="test:dimension-proposal-restart-replay:evidence",
            source_class=SourceClass.USER,
        ),
    )
    return store, observation


def _proposal_request(observation):
    return DimensionProposalRequest(
        dimension_key="dim:synthetic_proposal_restart_replay",
        name="Synthetic restart replay dimension",
        description="A synthetic observation axis used to verify durable Candidate replay.",
        data_shape="time_series_of_evidence_grounded_cognition",
        evidence_refs=(ObjectRef(object_id=observation.object_id, revision=1),),
        why_existing_dimensions_are_insufficient=(
            "Synthetic test evidence needs a dedicated long-term observation axis."
        ),
        continuity_rationale=(
            "The synthetic observation axis is intended to be updated over time."
        ),
        user_value_rationale=(
            "This test-only dimension demonstrates evidence-backed proposal recovery."
        ),
        maintenance_cost_rationale=(
            "Only synthetic evidence and bounded summaries are retained."
        ),
        confidence=0.74,
        update_method="Synthetic evidence-backed updates",
        expected_value="Verify durable proposal replay after SQLite restart",
    )


def _proposal_object_payloads(store, receipt):
    selected = {}
    for object_type in (
        ObjectType.DIMENSION_DEFINITION,
        ObjectType.EVIDENCE_SET,
        ObjectType.DIMENSION_DERIVATION,
        ObjectType.DEPENDENCY,
    ):
        payloads = store.list_payloads(object_type=object_type)
        for payload in payloads:
            object_id = payload.get("object_id")
            dependent_id = (payload.get("dependent_ref") or {}).get("object_id")
            dependency_id = (payload.get("dependency_ref") or {}).get("object_id")
            if (
                object_id in {
                    receipt.dimension_id,
                    receipt.evidence_set_id,
                    receipt.derivation_id,
                }
                or dependent_id in {
                    receipt.dimension_id,
                    receipt.evidence_set_id,
                    receipt.derivation_id,
                }
                or dependency_id == receipt.evidence_set_id
            ):
                selected[(object_type.value, object_id)] = payload
    return selected


def test_dimension_proposal_exact_replay_recovers_after_sqlite_restart(tmp_path):
    db_path = tmp_path / "synthetic-dimension-proposal-restart-replay.sqlite"
    store, observation = _seed_synthetic_world(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    request = _proposal_request(observation)
    proposed_at = NOW
    first = service.propose(request, proposed_at=proposed_at)
    world_revision_after_first = store.current_world_revision()

    counts_after_first = {
        object_type: len(store.list_payloads(object_type=object_type))
        for object_type in (
            ObjectType.DIMENSION_DEFINITION,
            ObjectType.EVIDENCE_SET,
            ObjectType.DIMENSION_DERIVATION,
            ObjectType.DEPENDENCY,
        )
    }
    payloads_after_first = _proposal_object_payloads(store, first)
    assert len(payloads_after_first) == (
        1 + 1 + 1 + 3
    )  # definition + EvidenceSet + derivation + 3 dependency edges

    db_candidate = store.get_payload(first.dimension_id)
    assert db_candidate["revision"] == 1
    assert db_candidate["lifecycle"] == DimensionLifecycle.CANDIDATE.value
    assert db_candidate["metadata"]["proposal_evidence_set_ref"] == {
        "object_id": first.evidence_set_id,
        "revision": 1,
    }

    del service, index, store
    reopened_store = SQLiteWorldStore(db_path)
    reopened_index = WorldSearchIndex(db_path, store=reopened_store)
    reopened_index.rebuild()
    restarted_service = DimensionRegistryService(
        store=reopened_store,
        index=reopened_index,
    )

    replay = restarted_service.propose(request, proposed_at=proposed_at)

    assert replay == first
    assert reopened_store.current_world_revision() == world_revision_after_first
    assert {
        object_type: len(reopened_store.list_payloads(object_type=object_type))
        for object_type in counts_after_first
    } == counts_after_first
    assert _proposal_object_payloads(reopened_store, replay) == payloads_after_first

    current = reopened_store.get_payload(first.dimension_id)
    assert current["revision"] == 1
    assert current["lifecycle"] == DimensionLifecycle.CANDIDATE.value
    assert current["metadata"]["proposal_evidence_set_ref"] == {
        "object_id": first.evidence_set_id,
        "revision": 1,
    }

    indexed = reopened_index.recall_candidates(
        "Synthetic restart replay dimension",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    matching = [hit for hit in indexed.hits if hit.object_id == first.dimension_id]
    assert len(matching) == 1
    assert matching[0].revision == 1

    changed_request = request.model_copy(
        update={
            "user_value_rationale": (
                request.user_value_rationale + " changed after durable proposal"
            )
        }
    )
    with pytest.raises(ValueError, match="dimension_key already exists"):
        restarted_service.propose(changed_request, proposed_at=proposed_at)
    assert reopened_store.current_world_revision() == world_revision_after_first
    assert _proposal_object_payloads(reopened_store, replay) == payloads_after_first
