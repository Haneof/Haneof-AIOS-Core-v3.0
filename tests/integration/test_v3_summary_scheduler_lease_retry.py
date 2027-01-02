"""M5 regression: scheduler retries a failed publication lease from a fresh snapshot."""
from datetime import timedelta

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

from test_v3_dimension_summary import (
    DAY,
    INTERACTION_DIMENSION,
    _seed,
)


def test_scheduler_retries_publication_lease_failure_from_fresh_world_snapshot(tmp_path):
    store, index, _ = _seed(tmp_path)
    state = {"handler_called": False, "guard_write_done": False}
    handler_inputs = []

    def snapshot_guard():
        if state["handler_called"] and not state["guard_write_done"]:
            state["guard_write_done"] = True
            changed_at = DAY + timedelta(days=2, minutes=1)
            outside_window = Observation(
                object_id="obs_m5_scheduler_lease_retry_outside_dimension",
                subject_id="user_1",
                occurred=TemporalExtent.point(DAY - timedelta(days=1)),
                learned_at=changed_at,
                recorded_at=changed_at,
                created_by="synthetic-m5-scheduler-lease-retry",
                source_kind="test_external",
                modality="text",
                value="synthetic unrelated owner-local write during publication lease",
                metadata={"dimension": "dim:synthetic_m5_lease_race"},
            )
            store.commit(
                [outside_window],
                OperationRequest(
                    operation_name="test.m5_scheduler_lease_retry.race",
                    expected_world_revision=store.current_world_revision(),
                    reason="inject one unrelated synthetic World write during publication",
                    idempotency_key="m5-scheduler-lease-retry-race",
                    source_class=SourceClass.USER,
                ),
            )
        return store.current_world_revision()

    def summarize(prepared):
        state["handler_called"] = True
        handler_inputs.append(prepared.source_world_revision)
        return f"synthetic scheduler retry summary from revision {prepared.source_world_revision}"

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=summarize,
        source_snapshot_guard=snapshot_guard,
        enable_daily_digest=False,
    )
    now = DAY + timedelta(days=2)
    first = scheduler.run_due(
        now=now,
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=1,
    )

    assert state["guard_write_done"] is True
    assert len(first.failed) == 1
    assert first.commits == ()
    assert store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1") == []
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1") == []
    first_world_revision = store.current_world_revision()

    state["handler_called"] = False
    second = scheduler.run_due(
        now=now + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=1,
    )

    assert second.failed == ()
    assert len(second.commits) == 1
    assert len(handler_inputs) == 2
    assert handler_inputs[1] == first_world_revision
    committed = second.commits[0]
    payload = store.get_payload(committed.object_id, revision=committed.revision)
    assert payload["summary_status"] == "current"
    assert payload["source_world_revision"] == first_world_revision
    assert payload["source_refs"]
    assert store.get_payload("obs_m5_scheduler_lease_retry_outside_dimension")["value"] == (
        "synthetic unrelated owner-local write during publication lease"
    )
