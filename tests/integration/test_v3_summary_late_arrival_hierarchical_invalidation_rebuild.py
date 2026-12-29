"""M5 regression: late historical facts invalidate and rebuild parent Summary ladders."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

UTC = timezone.utc
DIMENSION = "dim:synthetic_late_arrival_hierarchy"
CUTOFF = datetime(2025, 1, 1, tzinfo=UTC)


def _observation(object_id: str, year: int, *, learned_year: int | None = None) -> Observation:
    occurred_at = datetime(year, 6, 15, 9, 30, tzinfo=UTC)
    learned_at = datetime(learned_year or year, 7, 1, 9, 30, tzinfo=UTC)
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only:m5_late_arrival_hierarchy",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic historical fact {object_id}.",
        metadata={"dimension": DIMENSION},
    )


def _scheduler(db_path, calls):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()

    def summarize(prepared):
        calls.append((prepared.granularity, prepared.window_start.year,
                      tuple((item.object_id, item.revision) for item in prepared.sources)))
        return (
            f"synthetic {prepared.granularity} summary "
            f"{prepared.window_start.year} sources={len(prepared.sources)}"
        )

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=summarize,
        subject_id="user_1",
        enable_daily_digest=False,
    )
    return store, scheduler


def _run(db_path, calls):
    store, scheduler = _scheduler(db_path, calls)
    result = scheduler.run_due(
        now=CUTOFF,
        scales=(SummaryScale.YEAR, SummaryScale.MULTI_YEAR_3Y),
        dimensions=(DIMENSION,),
        max_jobs=20,
    )
    return store, result


def test_late_historical_observation_rebuilds_annual_then_multiyear_parent(tmp_path):
    db_path = tmp_path / "late-arrival-summary-hierarchy.sqlite"
    seed = SQLiteWorldStore(db_path)
    seed.commit(
        [_observation(f"obs_hierarchy_{year}", year) for year in (2022, 2023, 2024)],
        OperationRequest(
            operation_name="test.m5.late_arrival_hierarchy.seed",
            expected_world_revision=seed.current_world_revision(),
            reason="seed three synthetic annual facts",
            idempotency_key="test:m5:late-arrival-hierarchy:seed",
            source_class=SourceClass.USER,
        ),
    )

    initial_calls = []
    initial_store, initial = _run(db_path, initial_calls)
    assert initial.failed == ()
    assert len(initial.commits) == 4
    initial_years = {
        year: next(
            item for item in initial_store.list_payloads(
                object_type=ObjectType.SUMMARY, subject_id="user_1"
            )
            if item.get("granularity") == "year"
            and datetime.fromisoformat(item["summary_time"]["start"]).year == year
        )
        for year in (2022, 2023, 2024)
    }
    initial_parent = next(
        item for item in initial_store.list_payloads(
            object_type=ObjectType.SUMMARY, subject_id="user_1"
        )
        if item.get("granularity") == "multi_year_3y"
    )
    parent_id = initial_parent["object_id"]

    # The fact is learned after the original catch-up, but belongs to the
    # already summarized 2023 occurrence-time window.
    late = _observation("obs_hierarchy_late_2023", 2023, learned_year=2026)
    late = late.model_copy(update={
        "learned_at": datetime(2026, 2, 1, tzinfo=UTC),
        "recorded_at": datetime(2026, 2, 1, tzinfo=UTC),
    })
    reopened = SQLiteWorldStore(db_path)
    reopened.commit(
        [late],
        OperationRequest(
            operation_name="test.m5.late_arrival_hierarchy.late_fact",
            expected_world_revision=reopened.current_world_revision(),
            reason="insert a synthetic late-learned fact in the historical 2023 window",
            idempotency_key="test:m5:late-arrival-hierarchy:late-fact",
            source_class=SourceClass.USER,
        ),
    )

    rebuild_calls = []
    rebuilt_store, rebuilt = _run(db_path, rebuild_calls)
    assert rebuilt.failed == ()
    assert rebuilt.truncated is False

    latest_summaries = rebuilt_store.list_payloads(
        object_type=ObjectType.SUMMARY, subject_id="user_1"
    )
    annual = {
        year: next(
            item for item in latest_summaries
            if item.get("granularity") == "year"
            and datetime.fromisoformat(item["summary_time"]["start"]).year == year
        )
        for year in (2022, 2023, 2024)
    }
    assert annual[2022]["revision"] == initial_years[2022]["revision"]
    assert annual[2024]["revision"] == initial_years[2024]["revision"]
    assert annual[2023]["revision"] > initial_years[2023]["revision"]
    assert annual[2023]["summary_status"] == "current"
    assert set((item["object_id"], item["revision"]) for item in
               [Observation.model_validate(rebuilt_store.get_payload("obs_hierarchy_2023")),
                Observation.model_validate(rebuilt_store.get_payload("obs_hierarchy_late_2023"))]) <= {
        (ref["object_id"], ref["revision"]) for ref in annual[2023]["source_refs"]
    }

    parent = rebuilt_store.get_payload(parent_id)
    assert parent["revision"] > initial_parent["revision"]
    assert parent["summary_status"] == "current"
    annual_refs = {(item["object_id"], item["revision"]) for item in annual.values()}
    parent_refs = {(item["object_id"], item["revision"]) for item in parent["source_refs"]}
    assert annual_refs <= parent_refs
    assert (initial_years[2023]["object_id"], initial_years[2023]["revision"]) not in parent_refs

    rebuilt_annual_call = next(
        i for i, call in enumerate(rebuild_calls)
        if call[0] == "year" and call[1] == 2023
        and any(ref[0] == "obs_hierarchy_late_2023" for ref in call[2])
    )
    rebuilt_parent_call = next(
        i for i, call in enumerate(rebuild_calls)
        if call[0] == "multi_year_3y" and call[1] == 2022
    )
    assert rebuilt_annual_call < rebuilt_parent_call

    dependencies = [
        item for item in rebuilt_store.list_payloads(
            object_type=ObjectType.DEPENDENCY, subject_id="user_1"
        )
        if item.get("dependency_type") == "summary_uses_source"
        and item.get("dependent_ref") == {
            "object_id": parent_id, "revision": parent["revision"]
        }
    ]
    dependency_refs = {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in dependencies
    }
    assert dependency_refs == parent_refs

    retry_calls = []
    retry_store, retry = _run(db_path, retry_calls)
    assert retry.failed == ()
    assert retry.commits == ()
    assert retry.truncated is False
    assert retry_calls == []
    assert {
        (item["object_id"], item["revision"])
        for item in retry_store.list_payloads(
            object_type=ObjectType.SUMMARY, subject_id="user_1"
        )
    } == {
        (item["object_id"], item["revision"])
        for item in latest_summaries
    }
