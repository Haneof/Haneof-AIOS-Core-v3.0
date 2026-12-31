"""M5: upper-scale Summary ladder remains pinned to original World anchors after restarts."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import DimensionSummaryService


UTC = timezone.utc
OWNER = "synthetic_m5_upper_scale_owner"
DIMENSION = "dim:synthetic_m5_upper_scale_ladder"
OBSERVATION_ID = "obs_synthetic_m5_upper_scale_anchor"
MOMENT = datetime(2024, 6, 15, 9, 30, tzinfo=UTC)


def _fresh(db_path):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    return store, index, DimensionSummaryService(
        store=store, index=index, subject_id=OWNER
    )


def _seed(db_path):
    store = SQLiteWorldStore(db_path)
    observation = Observation(
        object_id=OBSERVATION_ID,
        subject_id=OWNER,
        occurred=TemporalExtent.point(MOMENT),
        learned_at=MOMENT,
        recorded_at=MOMENT,
        created_by="synthetic_test_only:m5_upper_scale_ladder",
        source_kind="test_external",
        modality="text",
        value="Synthetic original World anchor for upper-scale Summary ladder.",
        metadata={"dimension": DIMENSION},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.m5.upper_scale_ladder.seed",
            expected_world_revision=store.current_world_revision(),
            reason="synthetic original anchor",
            idempotency_key="test:m5:upper-scale-ladder:seed",
            source_class=SourceClass.USER,
        ),
    )


def _summarize(db_path, granularity, start, end, generated_at):
    store, _index, service = _fresh(db_path)
    prepared = service.prepare(
        dimension=DIMENSION,
        granularity=granularity,
        window_start=start,
        window_end=end,
        include_summary_sources=True,
    )
    receipt = service.commit(
        prepared,
        content=f"synthetic_test_only {granularity} summary",
        generated_at=generated_at,
    )
    return receipt


def _assert_anchor_closure(store, object_id, expected_anchor):
    visited = set()
    pending = [(object_id, store.get_payload(object_id)["revision"])]
    while pending:
        ref = pending.pop()
        if ref in visited:
            continue
        visited.add(ref)
        payload = store.get_payload(ref[0], revision=ref[1])
        for source in payload.get("source_refs", []):
            source_ref = (source["object_id"], int(source["revision"]))
            source_payload = store.get_payload(*source_ref)
            if source_payload.get("object_type") == ObjectType.SUMMARY.value:
                assert source_payload["summary_status"] == "current"
                assert source_payload["metadata"]["dimension"] == DIMENSION
                pending.append(source_ref)
            else:
                assert source_ref == expected_anchor
    assert expected_anchor in visited


def test_upper_scale_ladder_keeps_original_anchor_traceable_after_each_restart(tmp_path):
    db_path = tmp_path / "upper-scale-ladder.sqlite"
    _seed(db_path)

    windows = [
        (
            "month",
            datetime(2024, 6, 1, tzinfo=UTC),
            datetime(2024, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            "quarter",
            datetime(2024, 4, 1, tzinfo=UTC),
            datetime(2024, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            "half_year",
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2024, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            "year",
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            "multi_year_5y",
            datetime(2020, 1, 1, tzinfo=UTC),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
    ]

    previous = (OBSERVATION_ID, 1)
    receipts = []
    for index, (granularity, start, end) in enumerate(windows):
        receipt = _summarize(
            db_path,
            granularity,
            start,
            end,
            end.replace(year=end.year + 1) if granularity == "year" else end,
        )
        store, _search, _service = _fresh(db_path)
        payload = store.get_payload(receipt.object_id, revision=receipt.revision)
        assert payload["summary_status"] == "current"
        assert payload["subject_id"] == OWNER
        assert payload["metadata"]["dimension"] == DIMENSION
        refs = {
            (item["object_id"], int(item["revision"]))
            for item in payload["source_refs"]
        }
        assert previous in refs
        previous = (receipt.object_id, receipt.revision)
        receipts.append(previous)

    store, _index, _service = _fresh(db_path)
    final_ref = receipts[-1]
    final_payload = store.get_payload(final_ref[0], revision=final_ref[1])
    assert final_payload["granularity"] == "multi_year_5y"
    assert final_payload["summary_time"]["start"] == windows[-1][1].isoformat()
    assert final_payload["summary_time"]["end"] == windows[-1][2].isoformat()
    _assert_anchor_closure(store, final_ref[0], (OBSERVATION_ID, 1))

    # Reopening once more must preserve every exact revision in the chain.
    reopened, _index, _service = _fresh(db_path)
    for object_id, revision in receipts:
        payload = reopened.get_payload(object_id, revision=revision)
        assert payload["revision"] == revision
        assert payload["summary_status"] == "current"
