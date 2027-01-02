"""M4/M5 regression: REJECTED remains terminal and unscheduled after restart."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import DimensionLifecycle, SourceClass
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
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

UTC = timezone.utc
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
DIMENSION = "dim:synthetic_rejected_terminal_restart"


def test_rejected_dimension_is_terminal_and_excluded_from_summary_after_restart(tmp_path):
    db = tmp_path / "rejected-terminal-restart.sqlite"
    store = SQLiteWorldStore(db)
    source = Observation(
        object_id="obs_rejected_terminal_restart_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(hours=1)),
        learned_at=NOW - timedelta(hours=1),
        recorded_at=NOW - timedelta(hours=1),
        created_by="synthetic_test_only:rejected_terminal_restart",
        source_kind="test_external",
        modality="text",
        value="Synthetic evidence used only to exercise a rejected dimension lifecycle.",
        metadata={"dimension": DIMENSION},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.m4.rejected_terminal_restart.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for rejected lifecycle restart test",
            idempotency_key="test:m4:rejected-terminal-restart:source",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    proposal = registry.propose(
        DimensionProposalRequest(
            dimension_key=DIMENSION,
            name="Synthetic rejected terminal axis",
            description="Synthetic dimension for terminal restart and scheduler exclusion.",
            data_shape="synthetic evidence time series",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="The fixture isolates a separate test axis.",
            continuity_rationale="The fixture has a deterministic synthetic timeline.",
            user_value_rationale="No real user value is asserted.",
            maintenance_cost_rationale="Temporary SQLite and one synthetic source only.",
            confidence=0.5,
            update_method="synthetic lifecycle transition",
            expected_value="verify terminal-state durability and scheduler isolation",
        ),
        proposed_at=NOW,
    )
    assert proposal.lifecycle == DimensionLifecycle.CANDIDATE.value
    rejected = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.REJECTED,
            reason="Synthetic evidence-backed terminal rejection.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=1),
    )
    assert rejected.new_revision == 2
    assert rejected.new_lifecycle == DimensionLifecycle.REJECTED.value

    before_illegal_transition = store.current_world_revision()
    with pytest.raises(ValueError, match="dimension transition target rejected by source admission policy"):
        registry.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=2),
                new_lifecycle=DimensionLifecycle.TRIAL,
                reason="A terminal rejection must not be reopened.",
                evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(minutes=2),
        )
    assert store.current_world_revision() == before_illegal_transition
    assert store.get_payload(proposal.dimension_id)["revision"] == 2
    assert store.get_payload(proposal.dimension_id)["lifecycle"] == "rejected"

    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    reopened_registry = DimensionRegistryService(store=reopened_store, index=reopened_index)
    visible = reopened_registry.current_dimensions(include_terminal=True)
    assert [(item.object_id, item.revision, item.lifecycle) for item in visible] == [
        (proposal.dimension_id, 2, DimensionLifecycle.REJECTED)
    ]
    assert reopened_registry.current_dimensions(include_terminal=False) == ()

    handler_calls = []

    def forbidden_summary_handler(prepared):
        handler_calls.append(prepared)
        raise AssertionError("REJECTED dimensions must never reach Summary generation")

    scheduler = MultiScaleSummaryScheduler(
        store=reopened_store,
        index=reopened_index,
        summary_handler=forbidden_summary_handler,
        subject_id="user_1",
    )
    assert DIMENSION not in scheduler.active_dimensions()
    result = scheduler.run_due(
        now=NOW + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(DIMENSION,),
    )
    assert result.failed == ()
    assert result.attempted_jobs == ()
    assert result.commits == ()
    assert handler_calls == []
    assert reopened_store.get_payload(proposal.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert reopened_store.get_payload(proposal.dimension_id, revision=2)["lifecycle"] == "rejected"
