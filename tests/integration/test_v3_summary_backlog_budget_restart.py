"""M5 regression: bounded Summary backlog drains across fresh scheduler processes."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DIMENSION = "dim:synthetic_summary_budget_backlog"
CUTOFF = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def _observation(year: int) -> Observation:
    occurred_at = datetime(year, 6, 15, 9, 30, tzinfo=UTC)
    return Observation(
        object_id=f"obs_summary_budget_backlog_{year}",
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="synthetic_test_only:m5_summary_budget_backlog",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic backlog fact for calendar year {year}.",
        metadata={"dimension": DIMENSION},
    )


def _fresh_scheduler(db_path, handler):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=handler,
        subject_id="user_1",
        enable_daily_digest=False,
    )
    return store, scheduler


def test_summary_backlog_budget_resumes_after_restart_without_duplicate_revisions(tmp_path):
    db_path = tmp_path / "summary-budget-backlog.sqlite"
    seed_store = SQLiteWorldStore(db_path)
    observations = [_observation(year) for year in range(2020, 2026)]
    seed_store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.summary_budget_backlog.seed",
            expected_world_revision=seed_store.current_world_revision(),
            reason="seed six synthetic closed annual windows",
            idempotency_key="test:m5:summary-budget-backlog:seed",
            source_class=SourceClass.USER,
        ),
    )

    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared)
        return (
            f"synthetic {prepared.granularity} summary "
            f"{prepared.window_start.year} with {len(prepared.sources)} sources"
        )

    expected_years = set(range(2020, 2026))
    expected_refs = {
        (f"obs_summary_budget_backlog_{year}", 1) for year in expected_years
    }

    store1, scheduler1 = _fresh_scheduler(db_path, summarize)
    first = scheduler1.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=2,
    )
    assert first.failed == ()
    assert len(first.commits) == 2
    assert first.truncated is True
    assert len(handler_calls) == 2

    store2, scheduler2 = _fresh_scheduler(db_path, summarize)
    second = scheduler2.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=2,
    )
    assert second.failed == ()
    assert len(second.skipped_unchanged) == 2
    assert len(second.commits) == 2
    assert second.truncated is True
    assert len(handler_calls) == 4

    store3, scheduler3 = _fresh_scheduler(db_path, summarize)
    third = scheduler3.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=2,
    )
    assert third.failed == ()
    assert len(third.skipped_unchanged) == 4
    assert len(third.commits) == 2
    assert third.truncated is False
    assert len(handler_calls) == 6

    store4, scheduler4 = _fresh_scheduler(db_path, summarize)
    fourth = scheduler4.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=(DIMENSION,),
        max_jobs=2,
    )
    assert fourth.failed == ()
    assert fourth.commits == ()
    assert len(fourth.skipped_unchanged) == 6
    assert fourth.truncated is False
    assert len(handler_calls) == 6

    summaries = store4.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    assert len(summaries) == 6
    assert {payload["granularity"] for payload in summaries} == {"year"}
    observed_refs = set()
    for payload in summaries:
        assert payload["revision"] == 1
        assert payload["summary_status"] == "current"
        assert payload["subject_id"] == "user_1"
        assert payload["metadata"]["dimension"] == DIMENSION
        start = datetime.fromisoformat(payload["summary_time"]["start"])
        end = datetime.fromisoformat(payload["summary_time"]["end"])
        year = start.year
        assert year in expected_years
        assert start == datetime(year, 1, 1, tzinfo=UTC)
        assert end == datetime(year, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
        assert payload["source_refs"] == [{
            "object_id": f"obs_summary_budget_backlog_{year}",
            "revision": 1,
            "source_locator": None,
        }]
        observed_refs.update(
            (item["object_id"], item["revision"])
            for item in payload["source_refs"]
        )
    assert observed_refs == expected_refs
    assert len({
        (payload["object_id"], payload["revision"])
        for payload in summaries
    }) == 6
