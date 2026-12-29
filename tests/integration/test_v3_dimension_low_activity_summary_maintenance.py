"""M4/M5 regression: low-activity dimensions remain summary-maintained."""

from datetime import timedelta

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
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

from test_v3_dimension_summary import DAY


def _observation(object_id, dimension, occurred_at, value):
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="synthetic_test_only:m4_m5_low_activity_summary",
        source_kind="test_external",
        modality="text",
        value=value,
        metadata={"dimension": dimension},
    )


def test_low_activity_dimension_keeps_summary_maintenance_and_active_recovery(tmp_path):
    dimension = "dim:synthetic_low_activity_summary_maintenance"
    store = SQLiteWorldStore(tmp_path / "low-activity-summary-maintenance.sqlite")
    first_source = _observation(
        "obs_low_activity_summary_day_one", dimension,
        DAY + timedelta(hours=9), "synthetic first closed-window fact",
    )
    store.commit(
        [first_source],
        OperationRequest(
            operation_name="test.m4_m5_low_activity.seed_first",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic first-window fact",
            idempotency_key="test:m4m5:low-activity:first",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    definition = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="Synthetic low-activity summary maintenance",
            description="Synthetic integration axis for lifecycle-to-summary maintenance.",
            data_shape="time-indexed text observations",
            evidence_refs=(ObjectRef(object_id=first_source.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="Dedicated synthetic lifecycle regression axis.",
            continuity_rationale="Two adjacent closed windows prove continued maintenance.",
            user_value_rationale="No user value is asserted by this test.",
            maintenance_cost_rationale="Temporary SQLite fixture only.",
            confidence=0.8,
            update_method="synthetic test fixture",
            expected_value="verify LOW_ACTIVITY remains summary-maintained",
        ),
        proposed_at=DAY + timedelta(hours=10),
    )
    trial = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic AI decision: begin trial.",
            evidence_refs=(ObjectRef(object_id=first_source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(hours=11),
    )
    active = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic AI decision: activate.",
            evidence_refs=(ObjectRef(object_id=first_source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(hours=12),
    )
    low = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=3),
            new_lifecycle=DimensionLifecycle.LOW_ACTIVITY,
            reason="Synthetic AI decision: temporarily lower activity.",
            evidence_refs=(ObjectRef(object_id=first_source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(hours=13),
    )
    assert (trial.new_lifecycle, active.new_lifecycle, low.new_lifecycle) == (
        "trial", "active", "low_activity"
    )

    generated = []
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        subject_id="user_1",
        summary_handler=lambda prepared: generated.append(prepared) or (
            f"synthetic summary for {prepared.dimension} "
            f"{prepared.window_start.isoformat()}"
        ),
    )
    assert dimension in scheduler.active_dimensions()
    first_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(dimension,),
        max_jobs=4,
    )
    assert first_run.failed == ()
    assert len(first_run.commits) == 1
    first_summary = store.get_payload(
        first_run.commits[0].object_id, revision=first_run.commits[0].revision
    )
    assert first_summary["summary_status"] == "current"
    assert first_summary["subject_id"] == "user_1"
    assert first_summary["metadata"]["dimension"] == dimension
    assert first_summary["source_refs"] == [
        {"object_id": first_source.object_id, "revision": 1}
    ]
    assert first_summary["summary_time"]["start"] == DAY.isoformat()
    assert first_summary["summary_time"]["end"] == (
        DAY + timedelta(days=1) - timedelta(microseconds=1)
    ).isoformat()

    second_source_time = DAY + timedelta(days=2, hours=9)
    second_source = _observation(
        "obs_low_activity_summary_day_two", dimension,
        second_source_time, "synthetic second closed-window fact",
    )
    store.commit(
        [second_source],
        OperationRequest(
            operation_name="test.m4_m5_low_activity.seed_second",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic next-window fact while dimension is low activity",
            idempotency_key="test:m4m5:low-activity:second",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    recovered = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=4),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic AI decision: resume active maintenance.",
            evidence_refs=(ObjectRef(object_id=second_source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(days=2, hours=10),
    )
    assert recovered.new_lifecycle == "active"
    assert dimension in scheduler.active_dimensions()

    second_run = scheduler.run_due(
        now=DAY + timedelta(days=3),
        scales=(SummaryScale.DAY,),
        dimensions=(dimension,),
        max_jobs=4,
    )
    assert second_run.failed == ()
    assert len(second_run.commits) == 1
    second_summary = store.get_payload(
        second_run.commits[0].object_id, revision=second_run.commits[0].revision
    )
    assert second_summary["summary_status"] == "current"
    assert second_summary["subject_id"] == "user_1"
    assert second_summary["metadata"]["dimension"] == dimension
    assert second_summary["source_refs"] == [
        {"object_id": second_source.object_id, "revision": 1}
    ]
    assert second_summary["summary_time"]["start"] == (
        DAY + timedelta(days=2)
    ).isoformat()
    assert second_summary["summary_time"]["end"] == (
        DAY + timedelta(days=3) - timedelta(microseconds=1)
    ).isoformat()
    assert first_summary["revision"] == first_run.commits[0].revision
    assert first_summary["source_refs"] == [
        {"object_id": first_source.object_id, "revision": 1}
    ]
    assert first_summary["object_id"] != second_summary["object_id"]
    assert len(generated) == 2
    assert store.get_payload(definition.dimension_id)["lifecycle"] == "active"
