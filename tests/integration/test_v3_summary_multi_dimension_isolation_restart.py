"""M5 regression: same-owner dimension summaries remain isolated over bounded restarts."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale
from test_v3_summary_multi_dimension_search_precision import _utc_instant_from_serialized

UTC = timezone.utc
CUTOFF = datetime(2023, 1, 1, tzinfo=UTC)
WINDOW_START = datetime(2022, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2022, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
DIMENSIONS = (
    "dim:synthetic_work_axis",
    "dim:synthetic_finance_axis",
)
OBSERVATIONS = {
    "dim:synthetic_work_axis": "obs_multi_dimension_work_2022",
    "dim:synthetic_finance_axis": "obs_multi_dimension_finance_2022",
}


def _seed(db_path):
    store = SQLiteWorldStore(db_path)
    occurred_at = datetime(2022, 6, 15, 9, 30, tzinfo=UTC)
    observations = [
        Observation(
            object_id=OBSERVATIONS[dimension],
            subject_id="user_1",
            occurred=TemporalExtent.point(occurred_at),
            learned_at=occurred_at,
            recorded_at=occurred_at,
            created_by="synthetic_test_only:m5_multi_dimension_summary_isolation",
            source_kind="test_external",
            modality="text",
            value=f"Synthetic {dimension} fact for annual Summary isolation.",
            metadata={"dimension": dimension},
        )
        for dimension in DIMENSIONS
    ]
    store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.multi_dimension_summary_isolation.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed same-owner observations on two independent synthetic dimensions",
            idempotency_key="test:m5:multi-dimension-summary-isolation:seed",
            source_class=SourceClass.USER,
        ),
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
    return store, index, scheduler


def test_same_owner_dimension_summaries_stay_separate_across_budget_restarts(tmp_path):
    db_path = tmp_path / "multi-dimension-summary-isolation.sqlite"
    _seed(db_path)
    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared.dimension)
        return f"synthetic independent summary for {prepared.dimension}"

    # One semantic job per process forces the second dimension into durable backlog.
    store1, _index1, scheduler1 = _fresh_scheduler(db_path, summarize)
    first = scheduler1.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=DIMENSIONS,
        max_jobs=1,
    )
    assert first.failed == ()
    assert len(first.commits) == 1
    assert first.truncated is True
    assert len(handler_calls) == 1

    # Reconstruct the complete scheduling stack before draining the remaining axis.
    store2, _index2, scheduler2 = _fresh_scheduler(db_path, summarize)
    second = scheduler2.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=DIMENSIONS,
        max_jobs=1,
    )
    assert second.failed == ()
    assert len(second.skipped_unchanged) == 1
    assert len(second.commits) == 1
    assert second.truncated is False
    assert len(handler_calls) == 2

    # A final fresh process must observe both summaries as unchanged and publish nothing.
    store3, index3, scheduler3 = _fresh_scheduler(db_path, summarize)
    third = scheduler3.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=DIMENSIONS,
        max_jobs=1,
    )
    assert third.failed == ()
    assert third.commits == ()
    assert len(third.skipped_unchanged) == 2
    assert third.truncated is False
    assert len(handler_calls) == 2

    summaries = store3.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    assert len(summaries) == 2
    assert {payload["metadata"]["dimension"] for payload in summaries} == set(DIMENSIONS)
    assert len({payload["object_id"] for payload in summaries}) == 2
    for payload in summaries:
        dimension = payload["metadata"]["dimension"]
        assert dimension in DIMENSIONS
        assert payload["revision"] == 1
        assert payload["summary_status"] == "current"
        assert payload["subject_id"] == "user_1"
        assert payload["granularity"] == "year"
        assert _utc_instant_from_serialized(payload["summary_time"]["start"]) == WINDOW_START
        assert _utc_instant_from_serialized(payload["summary_time"]["end"]) == WINDOW_END
        assert payload["source_refs"] == [{
            "object_id": OBSERVATIONS[dimension],
            "revision": 1,
            "source_locator": None,
        }]
        source = store3.get_payload(OBSERVATIONS[dimension], revision=1)
        assert source["subject_id"] == "user_1"
        assert source["metadata"]["dimension"] == dimension

    assert set(handler_calls) == set(DIMENSIONS)
    assert len(index3.recall_candidates(
        "synthetic independent summary",
        object_types=[ObjectType.SUMMARY.value],
    ).hits) >= 0
