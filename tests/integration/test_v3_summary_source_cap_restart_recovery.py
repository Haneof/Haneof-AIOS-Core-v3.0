"""M5 regression: an incomplete source-capped Summary recovers after restart."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DIMENSION = "dim:synthetic_summary_source_cap_recovery"
CUTOFF = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
SUMMARY_WINDOW_YEAR = 2024


def _observation(object_id: str, *, hour: int, learned_at: datetime) -> Observation:
    occurred_at = datetime(
        SUMMARY_WINDOW_YEAR, 6, 15, hour, 0, tzinfo=UTC
    )
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only:m5_summary_source_cap_recovery",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic source-cap recovery evidence: {object_id}.",
        metadata={"dimension": DIMENSION},
    )


def _commit(store: SQLiteWorldStore, observations: list[Observation], key: str) -> None:
    store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.summary_source_cap_recovery.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic Summary source-cap recovery evidence",
            idempotency_key=key,
            source_class=SourceClass.USER,
        ),
    )


def _fresh_scheduler(db_path, handler, *, source_cap: int):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=handler,
        subject_id="user_1",
        dimension_source_caps={DIMENSION: source_cap},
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


def test_summary_source_cap_marks_current_stale_then_recovers_all_sources_after_restart(
    tmp_path,
):
    db_path = tmp_path / "summary-source-cap-recovery.sqlite"
    seed_store = SQLiteWorldStore(db_path)
    initial_learned_at = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
    initial_sources = [
        _observation(
            "obs_source_cap_initial_a",
            hour=9,
            learned_at=initial_learned_at,
        ),
        _observation(
            "obs_source_cap_initial_b",
            hour=10,
            learned_at=initial_learned_at,
        ),
    ]
    _commit(
        seed_store,
        initial_sources,
        "test:m5:summary-source-cap:initial",
    )

    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared)
        return (
            f"synthetic complete {prepared.granularity} summary "
            f"for {prepared.window_start.year}: {len(prepared.sources)} sources"
        )

    # First process: publish the complete two-source window.
    store1, scheduler1 = _fresh_scheduler(
        db_path,
        summarize,
        source_cap=4,
    )
    first = _run(scheduler1)
    assert first.failed == ()
    assert first.truncated is False
    assert len(first.commits) == 1
    assert len(handler_calls) == 1

    original_commit = first.commits[0]
    original_payload = store1.get_payload(original_commit.object_id)
    original_refs = {
        (item["object_id"], item["revision"])
        for item in original_payload["source_refs"]
    }
    assert original_payload["summary_status"] == "current"
    assert original_payload["revision"] == 1
    assert original_refs == {
        ("obs_source_cap_initial_a", 1),
        ("obs_source_cap_initial_b", 1),
    }

    # A late-learned fact belongs to the same closed historical year.
    late_source = _observation(
        "obs_source_cap_late_learned",
        hour=11,
        learned_at=datetime(2025, 12, 15, 8, 0, tzinfo=UTC),
    )
    _commit(
        store1,
        [late_source],
        "test:m5:summary-source-cap:late-source",
    )

    # Second process: a cap of two cannot represent all three sources. The
    # existing CURRENT Summary must be marked STALE without calling the model.
    handler_calls_before_capped_run = len(handler_calls)
    store2, scheduler2 = _fresh_scheduler(
        db_path,
        summarize,
        source_cap=2,
    )
    capped = _run(scheduler2)
    assert capped.failed == ()
    assert capped.commits == ()
    assert capped.truncated is True
    assert len(handler_calls) == handler_calls_before_capped_run

    stale_payload = store2.get_payload(original_commit.object_id)
    assert stale_payload["revision"] == 2
    assert stale_payload["summary_status"] == "stale"
    assert stale_payload["coverage"]["truncated"] is True
    assert stale_payload["metadata"]["stale_due_to_incomplete_source_window"] is True
    assert store2.get_payload(original_commit.object_id, revision=1)[
        "summary_status"
    ] == "current"

    # Third process: increasing the cap allows the full pinned source set to be
    # selected and rebuilds the same Summary object instead of losing the late fact.
    store3, scheduler3 = _fresh_scheduler(
        db_path,
        summarize,
        source_cap=4,
    )
    recovered = _run(scheduler3)
    assert recovered.failed == ()
    assert recovered.truncated is False
    assert len(recovered.commits) == 1
    assert recovered.commits[0].object_id == original_commit.object_id
    assert recovered.commits[0].revision == 3
    assert len(handler_calls) == handler_calls_before_capped_run + 1

    current_payload = store3.get_payload(original_commit.object_id)
    expected_refs = {
        ("obs_source_cap_initial_a", 1),
        ("obs_source_cap_initial_b", 1),
        ("obs_source_cap_late_learned", 1),
    }
    actual_refs = {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    }
    assert current_payload["summary_status"] == "current"
    assert current_payload["revision"] == 3
    assert current_payload["coverage"]["truncated"] is False
    assert current_payload["coverage"]["source_count"] == 3
    assert actual_refs == expected_refs
    assert len(current_payload["source_refs"]) == 3

    # Fourth process: the recovered source snapshot is stable and idempotently
    # skipped; no duplicate Summary revision or extra model invocation is allowed.
    handler_calls_after_recovery = len(handler_calls)
    store4, scheduler4 = _fresh_scheduler(
        db_path,
        summarize,
        source_cap=4,
    )
    retried = _run(scheduler4)
    assert retried.failed == ()
    assert retried.truncated is False
    assert retried.commits == ()
    assert len(retried.skipped_unchanged) == 1
    assert len(handler_calls) == handler_calls_after_recovery
    assert store4.get_payload(original_commit.object_id)["revision"] == 3

    summaries = store4.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    matching = [
        item for item in summaries
        if item.get("object_id") == original_commit.object_id
    ]
    assert len(matching) == 1
    assert matching[0]["revision"] == 3
    assert matching[0]["source_refs"] == [
        {"object_id": object_id, "revision": 1, "source_locator": None}
        for object_id in (
            "obs_source_cap_initial_a",
            "obs_source_cap_initial_b",
            "obs_source_cap_late_learned",
        )
    ]
