"""M5 regression: rejected source candidates do not consume the Summary cap."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DIMENSION = "dim:synthetic_rejected_source_cap"
YEAR = 2024
CUTOFF = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
REJECTED_ID = "obs_rejected_source_cap_candidate"
ADMITTED_IDS = (
    "obs_admitted_source_cap_a",
    "obs_admitted_source_cap_b",
)


def _observation(object_id: str, *, hour: int, learned_at: datetime) -> Observation:
    occurred_at = datetime(YEAR, 5, 10, hour, 0, tzinfo=UTC)
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only:m5_rejected_source_cap",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic source-cap accounting fixture: {object_id}.",
        metadata={"dimension": DIMENSION},
    )


def _commit(store: SQLiteWorldStore, observations: list[Observation], key: str) -> None:
    store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.rejected_source_cap.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic admitted/rejected Summary source candidates",
            idempotency_key=key,
            source_class=SourceClass.USER,
        ),
    )


def _fresh_scheduler(db_path, handler, predicate):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=handler,
        subject_id="user_1",
        dimension_source_caps={DIMENSION: 2},
        source_admission=predicate,
        enable_daily_digest=False,
    )
    return store, scheduler


def _run(scheduler):
    return scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=4,
    )


def test_rejected_index_candidate_does_not_consume_summary_source_cap_after_restart(
    tmp_path,
):
    db_path = tmp_path / "rejected-source-cap-accounting.sqlite"
    seed_store = SQLiteWorldStore(db_path)
    learned_at = datetime(2024, 5, 10, 15, 0, tzinfo=UTC)
    admitted = [
        _observation(
            object_id,
            hour=hour,
            learned_at=learned_at,
        )
        for object_id, hour in zip(ADMITTED_IDS, (9, 10), strict=True)
    ]
    _commit(
        seed_store,
        admitted,
        "test:m5:rejected-source-cap:admitted",
    )

    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared)
        return (
            f"synthetic {prepared.granularity} summary with "
            f"{len(prepared.sources)} admitted sources"
        )

    rejected_seen = []

    def source_admission(object_id, object_type, payload):
        if object_id == REJECTED_ID:
            rejected_seen.append((object_type, payload.get("subject_id")))
            return False
        return True

    # First scheduler process: exactly two admitted facts fill the cap and
    # produce the initial complete Summary.
    store1, scheduler1 = _fresh_scheduler(
        db_path,
        summarize,
        source_admission,
    )
    first = _run(scheduler1)
    assert first.failed == ()
    assert first.truncated is False
    assert len(first.commits) == 1
    assert len(handler_calls) == 1

    summary_id = first.commits[0].object_id
    first_summary = store1.get_payload(summary_id)
    assert first_summary["revision"] == 1
    assert first_summary["summary_status"] == "current"
    assert first_summary["coverage"]["source_count"] == 2
    assert {
        (item["object_id"], item["revision"])
        for item in first_summary["source_refs"]
    } == {(object_id, 1) for object_id in ADMITTED_IDS}

    # Add one more indexed candidate in the same closed annual window. The
    # admission policy rejects it, so the effective source set remains at cap.
    rejected = _observation(
        REJECTED_ID,
        hour=11,
        learned_at=datetime(2024, 5, 10, 16, 0, tzinfo=UTC),
    )
    _commit(
        store1,
        [rejected],
        "test:m5:rejected-source-cap:rejected",
    )

    # Second scheduler process: raw indexed candidates=3, admitted candidates=2.
    # The existing Summary must remain CURRENT and be skipped unchanged.
    calls_before_retry = len(handler_calls)
    store2, scheduler2 = _fresh_scheduler(
        db_path,
        summarize,
        source_admission,
    )
    second = _run(scheduler2)

    assert rejected_seen
    assert all(subject_id == "user_1" for _kind, subject_id in rejected_seen)
    assert second.failed == ()
    assert second.truncated is False
    assert second.commits == ()
    assert len(second.skipped_unchanged) == 1
    assert len(handler_calls) == calls_before_retry

    current = store2.get_payload(summary_id)
    assert current["revision"] == 1
    assert current["summary_status"] == "current"
    assert current["coverage"]["truncated"] is False
    assert current["coverage"]["source_count"] == 2
    refs = {
        (item["object_id"], item["revision"])
        for item in current["source_refs"]
    }
    assert refs == {(object_id, 1) for object_id in ADMITTED_IDS}
    assert (REJECTED_ID, 1) not in refs

    summaries = store2.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    matching = [item for item in summaries if item.get("object_id") == summary_id]
    assert len(matching) == 1
    assert matching[0]["revision"] == 1
