"""M5 regression: a fresh scheduler rebuilds all closed long-horizon windows after downtime."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DIMENSION = "dim:synthetic_long_horizon_downtime"
CUTOFF = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
EXPECTED_3Y_START = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)
EXPECTED_3Y_END = datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)


def _utc_instant(serialized: str) -> datetime:
    """Parse equivalent UTC spellings as the same exact instant."""
    parsed = datetime.fromisoformat(serialized.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == UTC.utcoffset(parsed)
    return parsed.astimezone(UTC)


def _historical_observation(year: int) -> Observation:
    occurred_at = datetime(year, 6, 15, 9, 30, tzinfo=UTC)
    return Observation(
        object_id=f"obs_synthetic_long_horizon_{year}",
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="synthetic_test_only:m5_long_horizon_downtime",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic historical memory fact for calendar year {year}.",
        metadata={"dimension": DIMENSION},
    )


def _run_catchup(db_path, *, handler):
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
    result = scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR, SummaryScale.MULTI_YEAR_3Y),
        dimensions=(DIMENSION,),
        max_jobs=10,
    )
    return store, index, result


def test_fresh_scheduler_catches_up_three_year_summary_ladder_after_downtime(tmp_path):
    db_path = tmp_path / "long-horizon-downtime.sqlite"
    original_store = SQLiteWorldStore(db_path)
    observations = [_historical_observation(year) for year in (2022, 2023, 2024)]
    original_store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.long_horizon_downtime.seed",
            expected_world_revision=original_store.current_world_revision(),
            reason="seed synthetic facts across three completed calendar years",
            idempotency_key="test:m5:long-horizon-downtime:seed",
            source_class=SourceClass.USER,
        ),
    )

    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared)
        return (
            f"synthetic {prepared.granularity} summary for "
            f"{prepared.window_start.isoformat()} with {len(prepared.sources)} sources"
        )

    # A new SQLite connection and rebuilt index represent the first process
    # starting after the three historical years have already elapsed.
    store, _index, first = _run_catchup(db_path, handler=summarize)
    assert first.failed == ()
    assert first.truncated is False
    assert len(first.commits) == 4
    assert len(handler_calls) == 4

    latest_summaries = store.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    assert len(latest_summaries) == 4
    by_granularity = {}
    for payload in latest_summaries:
        by_granularity.setdefault(payload["granularity"], []).append(payload)
    assert set(by_granularity) == {"year", "multi_year_3y"}
    assert len(by_granularity["year"]) == 3
    assert len(by_granularity["multi_year_3y"]) == 1

    annual_by_year = {}
    for payload in by_granularity["year"]:
        assert payload["summary_status"] == "current"
        assert payload["subject_id"] == "user_1"
        assert payload["metadata"]["dimension"] == DIMENSION
        start = datetime.fromisoformat(payload["summary_time"]["start"])
        year = start.year
        annual_by_year[year] = payload
        observation_ref = {
            "object_id": f"obs_synthetic_long_horizon_{year}",
            "revision": 1,
            "source_locator": None,
        }
        assert payload["source_refs"] == [observation_ref]
        assert _utc_instant(payload["summary_time"]["start"]) == datetime(
            year, 1, 1, tzinfo=UTC
        )
        assert _utc_instant(payload["summary_time"]["end"]) == datetime(
            year, 12, 31, 23, 59, 59, 999999, tzinfo=UTC
        )
    assert set(annual_by_year) == {2022, 2023, 2024}

    three_year = by_granularity["multi_year_3y"][0]
    assert three_year["summary_status"] == "current"
    assert three_year["subject_id"] == "user_1"
    assert three_year["metadata"]["dimension"] == DIMENSION
    assert _utc_instant(three_year["summary_time"]["start"]) == EXPECTED_3Y_START
    assert _utc_instant(three_year["summary_time"]["end"]) == EXPECTED_3Y_END

    three_year_source_refs = {
        (item["object_id"], item["revision"])
        for item in three_year["source_refs"]
    }
    annual_refs = {
        (payload["object_id"], payload["revision"])
        for payload in annual_by_year.values()
    }
    assert annual_refs <= three_year_source_refs

    # Every annual node used by the parent is current and remains pinned to
    # precisely its year-specific leaf fact; no cross-year substitution.
    for year, payload in annual_by_year.items():
        current = store.get_payload(payload["object_id"])
        assert current["revision"] == payload["revision"]
        assert current["summary_status"] == "current"
        assert current["source_refs"] == [{
            "object_id": f"obs_synthetic_long_horizon_{year}",
            "revision": 1,
            "source_locator": None,
        }]

    # Restart once more with no new facts: the exact four summaries must be
    # recognized as unchanged, with no new object revision or handler call.
    calls_before_retry = len(handler_calls)
    retry_store, _retry_index, retry = _run_catchup(db_path, handler=summarize)
    assert retry.failed == ()
    assert retry.truncated is False
    assert retry.commits == ()
    assert len(retry.skipped_unchanged) == 4
    assert len(handler_calls) == calls_before_retry
    retry_summaries = retry_store.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    assert {
        (payload["object_id"], payload["revision"])
        for payload in retry_summaries
    } == {
        (payload["object_id"], payload["revision"])
        for payload in latest_summaries
    }
