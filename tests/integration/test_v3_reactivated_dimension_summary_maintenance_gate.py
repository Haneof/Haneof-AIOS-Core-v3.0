"""M4/M5 regression: reactivated dimensions stay paused until Active."""

from datetime import datetime, timedelta, timezone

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
DIMENSION = "dim:synthetic_reactivated_summary_gate"
CUTOFF = datetime(2023, 1, 1, tzinfo=UTC)
TRANSITION_AT = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _observation(object_id, *, occurred_at, learned_at, value):
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only:m5_reactivated_summary_gate",
        source_kind="test_external",
        modality="text",
        value=value,
        metadata={"dimension": DIMENSION},
    )


def _commit(store, observation, key):
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.m5.reactivated_summary_gate.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for lifecycle/scheduler gate",
            idempotency_key=key,
            source_class=SourceClass.USER,
        ),
    )


def _transition(registry, store, dimension_id, target, minute, reason):
    current = store.get_payload(dimension_id)
    return registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(
                object_id=dimension_id,
                revision=current["revision"],
            ),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id="obs_reactivated_gate_initial", revision=1),),
        ),
        changed_at=TRANSITION_AT + timedelta(minutes=minute),
    )


def test_reactivated_dimension_stays_unscheduled_until_active_then_rebuilds_historical_summary(tmp_path):
    db = tmp_path / "reactivated-summary-gate.sqlite"
    store = SQLiteWorldStore(db)
    initial = _observation(
        "obs_reactivated_gate_initial",
        occurred_at=datetime(2022, 6, 15, 9, tzinfo=UTC),
        learned_at=datetime(2022, 6, 15, 9, tzinfo=UTC),
        value="Synthetic original annual-window fact.",
    )
    _commit(store, initial, "test:m5:reactivated-gate:initial")
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    proposal = registry.propose(
        DimensionProposalRequest(
            dimension_key=DIMENSION,
            name="Synthetic reactivated summary gate",
            description="Synthetic axis for M4/M5 scheduler lifecycle regression.",
            data_shape="time-indexed synthetic observations",
            evidence_refs=(ObjectRef(object_id=initial.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="Independent synthetic lifecycle axis.",
            continuity_rationale="A single annual window spans pause and resume.",
            user_value_rationale="No user value is asserted by this fixture.",
            maintenance_cost_rationale="Temporary SQLite only.",
            confidence=0.5,
            update_method="synthetic lifecycle transitions",
            expected_value="verify scheduler pause and resume",
        ),
        proposed_at=initial.learned_at + timedelta(hours=1),
    )
    definition_id = proposal.dimension_id
    _transition(registry, store, definition_id, DimensionLifecycle.TRIAL, 1, "synthetic: trial")
    handler_calls = []

    def summarize(prepared):
        handler_calls.append(tuple((item.object_id, item.revision) for item in prepared.sources))
        return f"synthetic {prepared.granularity} summary with {len(prepared.sources)} sources"

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=summarize,
        subject_id="user_1",
    )
    first = scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert first.failed == ()
    assert len(first.commits) == 1
    assert len(handler_calls) == 1
    original_summary = store.get_payload(first.commits[0].object_id)
    assert original_summary["summary_status"] == "current"
    assert original_summary["source_refs"] == [
        {"object_id": initial.object_id, "revision": 1}
    ]

    _transition(registry, store, definition_id, DimensionLifecycle.DORMANT, 2, "synthetic: dormant")
    late = _observation(
        "obs_reactivated_gate_late",
        occurred_at=datetime(2022, 10, 1, 10, tzinfo=UTC),
        learned_at=TRANSITION_AT + timedelta(minutes=3),
        value="Synthetic late-learned fact in the closed 2022 window.",
    )
    _commit(store, late, "test:m5:reactivated-gate:late")

    _transition(registry, store, definition_id, DimensionLifecycle.REACTIVATED, 4, "synthetic: reactivated")
    index.rebuild()
    paused_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=summarize,
        subject_id="user_1",
    )
    reactivated = paused_scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert reactivated.attempted_jobs == ()
    assert reactivated.commits == ()
    assert handler_calls == [((initial.object_id, 1),)]
    assert store.get_payload(first.commits[0].object_id)["revision"] == 1

    _transition(registry, store, definition_id, DimensionLifecycle.ACTIVE, 5, "synthetic: active")
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    resumed_calls = []

    def resumed_handler(prepared):
        resumed_calls.append(tuple((item.object_id, item.revision) for item in prepared.sources))
        return f"rebuilt synthetic {prepared.granularity} summary"

    resumed = MultiScaleSummaryScheduler(
        store=reopened_store,
        index=reopened_index,
        summary_handler=resumed_handler,
        subject_id="user_1",
    ).run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert resumed.failed == ()
    assert len(resumed.commits) == 1
    assert resumed.commits[0].object_id == first.commits[0].object_id
    assert resumed.commits[0].revision == 3
    assert resumed_calls == [((initial.object_id, 1), (late.object_id, 1))]

    stale = reopened_store.get_payload(first.commits[0].object_id, revision=2)
    current = reopened_store.get_payload(first.commits[0].object_id, revision=3)
    assert stale["summary_status"] == "stale"
    assert current["summary_status"] == "current"
    assert {
        (item["object_id"], item["revision"]) for item in current["source_refs"]
    } == {(initial.object_id, 1), (late.object_id, 1)}

    retry_store = SQLiteWorldStore(db)
    retry_index = WorldSearchIndex(db, store=retry_store)
    retry_index.rebuild()
    retry = MultiScaleSummaryScheduler(
        store=retry_store,
        index=retry_index,
        summary_handler=lambda prepared: (_ for _ in ()).throw(
            AssertionError("unchanged current summary must not call the handler")
        ),
        subject_id="user_1",
    ).run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert retry.failed == ()
    assert retry.commits == ()
    assert len(retry.skipped_unchanged) == 1
    assert retry_store.get_payload(first.commits[0].object_id)["revision"] == 3
