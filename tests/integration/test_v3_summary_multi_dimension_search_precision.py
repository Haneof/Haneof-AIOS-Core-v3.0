"""M5 regression: dimension-specific Summary search returns exact current object revisions."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

UTC = timezone.utc
CUTOFF = datetime(2023, 1, 1, tzinfo=UTC)
WINDOW_START = datetime(2022, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2022, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)

WORK_DIMENSION = "dim:synthetic_search_precision_work"
FINANCE_DIMENSION = "dim:synthetic_search_precision_finance"
DIMENSIONS = (WORK_DIMENSION, FINANCE_DIMENSION)
OBSERVATION_BY_DIMENSION = {
    WORK_DIMENSION: "obs_search_precision_work_2022",
    FINANCE_DIMENSION: "obs_search_precision_finance_2022",
}
CONTENT_BY_DIMENSION = {
    WORK_DIMENSION: "zircon welding maintenance schedule and turbine capacity planning",
    FINANCE_DIMENSION: "copper invoice ledger reconciliation and quarterly expense audit",
}
QUERY_BY_DIMENSION = {
    WORK_DIMENSION: "zircon welding turbine maintenance",
    FINANCE_DIMENSION: "copper invoice ledger reconciliation",
}


def _seed(db_path):
    store = SQLiteWorldStore(db_path)
    occurred_at = datetime(2022, 6, 15, 9, 30, tzinfo=UTC)
    observations = [
        Observation(
            object_id=OBSERVATION_BY_DIMENSION[dimension],
            subject_id="user_1",
            occurred=TemporalExtent.point(occurred_at),
            learned_at=occurred_at,
            recorded_at=occurred_at,
            created_by="synthetic_test_only:m5_summary_search_precision",
            source_kind="test_external",
            modality="text",
            value=f"Synthetic leaf observation for {dimension}.",
            metadata={"dimension": dimension},
        )
        for dimension in DIMENSIONS
    ]
    store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.summary_search_precision.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed two independent synthetic dimension leaves",
            idempotency_key="test:m5:summary-search-precision:seed",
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

def _utc_instant_from_serialized(value):
    """Compare durable Z/+00:00 spellings by their exact aware UTC instant."""
    assert isinstance(value, str)
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == UTC.utcoffset(parsed)
    return parsed.astimezone(UTC)


def test_multi_dimension_summary_search_returns_exact_revision_after_restart(tmp_path):
    db_path = tmp_path / "multi-dimension-summary-search-precision.sqlite"
    _seed(db_path)
    handler_calls = []

    def summarize(prepared):
        handler_calls.append(prepared.dimension)
        return CONTENT_BY_DIMENSION[prepared.dimension]

    store, _index, scheduler = _fresh_scheduler(db_path, summarize)
    published = scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=DIMENSIONS,
        max_jobs=2,
    )
    assert published.failed == ()
    assert len(published.commits) == 2
    assert published.truncated is False
    assert set(handler_calls) == set(DIMENSIONS)

    # Rebuild the projection from durable storage before validating retrieval.
    store, index, scheduler = _fresh_scheduler(db_path, summarize)
    summaries = store.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id="user_1",
    )
    assert len(summaries) == 2
    summary_by_dimension = {
        payload["metadata"]["dimension"]: payload for payload in summaries
    }
    assert set(summary_by_dimension) == set(DIMENSIONS)

    for dimension in DIMENSIONS:
        expected = summary_by_dimension[dimension]
        other_dimension = FINANCE_DIMENSION if dimension == WORK_DIMENSION else WORK_DIMENSION
        other = summary_by_dimension[other_dimension]

        assert expected["revision"] == 1
        assert expected["summary_status"] == "current"
        assert expected["subject_id"] == "user_1"
        assert expected["metadata"]["dimension"] == dimension
        assert _utc_instant_from_serialized(expected["summary_time"]["start"]) == WINDOW_START
        assert _utc_instant_from_serialized(expected["summary_time"]["end"]) == WINDOW_END
        assert expected["content"] == CONTENT_BY_DIMENSION[dimension]
        assert expected["source_refs"] == [{
            "object_id": OBSERVATION_BY_DIMENSION[dimension],
            "revision": 1,
            "source_locator": None,
        }]

        source = store.get_payload(OBSERVATION_BY_DIMENSION[dimension], revision=1)
        assert source["subject_id"] == "user_1"
        assert source["metadata"]["dimension"] == dimension

        page = index.recall_candidates(
            QUERY_BY_DIMENSION[dimension],
            object_types=[ObjectType.SUMMARY.value],
        )
        matching = [
            hit for hit in page.hits
            if hit.object_id == expected["object_id"]
        ]
        assert matching, f"no Summary hit for {dimension}: {QUERY_BY_DIMENSION[dimension]}"
        assert [hit.revision for hit in matching] == [expected["revision"]]
        assert all(hit.object_id != other["object_id"] for hit in page.hits)

        recalled_payload = store.get_payload(
            matching[0].object_id,
            revision=matching[0].revision,
        )
        assert recalled_payload["summary_status"] == "current"
        assert recalled_payload["metadata"]["dimension"] == dimension

    # A final scheduler retry must not alter either Summary revision or index identity.
    retry = scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR,),
        dimensions=DIMENSIONS,
        max_jobs=2,
    )
    assert retry.failed == ()
    assert retry.commits == ()
    assert len(retry.skipped_unchanged) == 2
    assert retry.truncated is False
    assert len(handler_calls) == 2

    for dimension in DIMENSIONS:
        page = index.recall_candidates(
            QUERY_BY_DIMENSION[dimension],
            object_types=[ObjectType.SUMMARY.value],
        )
        expected = summary_by_dimension[dimension]
        matching = [hit for hit in page.hits if hit.object_id == expected["object_id"]]
        assert matching
        assert [hit.revision for hit in matching] == [expected["revision"]]
