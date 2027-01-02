"""M5 regression: bounded scheduler work is fair across World owners."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DIMENSION = "dim:synthetic_multi_owner_budget_fairness"
CUTOFF = datetime(2023,  1, 1, tzinfo=UTC)


def _seed_owner(store, owner):
    observations = []
    for year in range(2020, 2023):
        occurred_at = datetime(year, 6, 15, 9, 30, tzinfo=UTC)
        observations.append(
            Observation(
                object_id=f"obs_multi_owner_{owner}_{year}",
                subject_id=owner,
                occurred=TemporalExtent.point(occurred_at),
                learned_at=occurred_at,
                recorded_at=occurred_at,
                created_by="synthetic_test_only:m5_multi_owner_budget",
                source_kind="test_external",
                modality="text",
                value=f"Synthetic {owner} fact for {year}.",
                metadata={"dimension": DIMENSION},
            )
        )
    store.commit(
        observations,
        OperationRequest(
            operation_name="test.m5.multi_owner_budget.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed independent synthetic annual facts for two owners",
            idempotency_key=f"test:m5:multi-owner-budget:{owner}",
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
        source_subject_ids=("user_2",),
        enable_daily_digest=False,
    )
    return store, scheduler


def test_summary_scheduler_budget_round_robins_owners_across_restarts(tmp_path):
    db_path = tmp_path / "multi-owner-budget.sqlite"
    seed_store = SQLiteWorldStore(db_path)
    _seed_owner(seed_store, "user_1")
    _seed_owner(seed_store, "user_2")

    handler_calls = []

    def summarize(prepared):
        handler_calls.append((prepared.subject_id, prepared.window_start.year))
        return f"synthetic {prepared.subject_id} summary for {prepared.window_start.year}"

    expected = {
        (owner, year)
        for owner in ("user_1", "user_2")
        for year in (2020, 2021, 2022)
    }
    runs = []
    for _ in range(4):
        store, scheduler = _fresh_scheduler(db_path, summarize)
        result = scheduler.run_due(
            now=CUTOFF,
            scales=(SummaryScale.YEAR,),
            dimensions=(DIMENSION,),
            max_jobs=2,
        )
        assert result.failed == ()
        runs.append(result)

    assert [len(result.commits) for result in runs] == [2, 2, 2, 0]
    assert [len(result.skipped_unchanged) for result in runs] == [0, 2, 4, 6]
    assert [result.truncated for result in runs] == [True, True, False, False]
    assert len(handler_calls) == 6
    assert set(handler_calls) == expected
    published_owners_by_run = []
    for result in runs:
        published_owners = {
            store.get_payload(commit.object_id, revision=commit.revision)["subject_id"]
            for commit in result.commits
        }
        published_owners_by_run.append(published_owners)
    assert published_owners_by_run == [
        {"user_1", "user_2"},
        {"user_1", "user_2"},
        {"user_1", "user_2"},
        set(),
    ]

    summaries = [
        payload
        for owner in ("user_1", "user_2")
        for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id=owner,
        )
    ]
    assert len(summaries) == 6
    observed = set()
    for payload in summaries:
        owner = payload["subject_id"]
        assert owner in {"user_1", "user_2"}
        assert payload["revision"] == 1
        assert payload["summary_status"] == "current"
        assert payload["metadata"]["dimension"] == DIMENSION
        start = datetime.fromisoformat(payload["summary_time"]["start"])
        end = datetime.fromisoformat(payload["summary_time"]["end"])
        year = start.year
        assert (owner, year) in expected
        assert start == datetime(year, 1, 1, tzinfo=UTC)
        assert end == datetime(year, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
        assert payload["source_refs"] == [{
            "object_id": f"obs_multi_owner_{owner}_{year}",
            "revision": 1,
            "source_locator": None,
        }]
        observed.add((owner, year))
    assert observed == expected
