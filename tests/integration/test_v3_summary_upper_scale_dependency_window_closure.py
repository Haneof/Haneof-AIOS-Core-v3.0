"""M5 acceptance: exact windows and dependency closure across the upper Summary ladder."""

from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import DimensionSummaryService


UTC = timezone.utc
OWNER = "synthetic_m5_dependency_closure_owner"
DIMENSION = "dim:synthetic_m5_dependency_closure"
ANCHOR_ID = "obs_synthetic_m5_dependency_closure_anchor"
ANCHOR_TIME = datetime(2024, 6, 15, 9, 30, tzinfo=UTC)

WINDOWS = (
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
)

SCALE_RANK = {
    "day": 0,
    "week": 1,
    "month": 2,
    "quarter": 3,
    "half_year": 4,
    "year": 5,
    "multi_year": 6,
    "multi_year_3y": 6,
    "multi_year_5y": 7,
    "decade": 8,
}


def _seed(db_path):
    store = SQLiteWorldStore(db_path)
    anchor = Observation(
        object_id=ANCHOR_ID,
        subject_id=OWNER,
        occurred=TemporalExtent.point(ANCHOR_TIME),
        learned_at=ANCHOR_TIME,
        recorded_at=ANCHOR_TIME,
        created_by="synthetic_test_only:m5_dependency_closure",
        source_kind="test_external",
        modality="text",
        value="Synthetic original World anchor for Summary dependency closure.",
        metadata={"dimension": DIMENSION},
    )
    store.commit(
        [anchor],
        OperationRequest(
            operation_name="test.m5.summary_dependency_closure.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed one synthetic original World anchor",
            idempotency_key="test:m5:summary-dependency-closure:seed",
            source_class=SourceClass.USER,
        ),
    )
    return store.current_world_revision()


def _fresh(db_path):
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    before_rebuild = store.current_world_revision()
    index.rebuild()
    after_rebuild = store.current_world_revision()
    assert after_rebuild == before_rebuild, "derived-index rebuild must not write to World"
    service = DimensionSummaryService(store=store, index=index, subject_id=OWNER)
    return store, index, service, after_rebuild


def _ref_tuple(raw_ref):
    return str(raw_ref["object_id"]), int(raw_ref["revision"])


def _summary_window(payload):
    extent = payload["summary_time"]
    return (
        datetime.fromisoformat(extent["start"].replace("Z", "+00:00")),
        datetime.fromisoformat(extent["end"].replace("Z", "+00:00")),
    )


def _assert_summary_dependency_closure(store, summary_ref):
    summary_id, summary_revision = summary_ref
    summary = store.get_payload(summary_id, revision=summary_revision)
    expected_refs = [_ref_tuple(ref) for ref in summary.get("source_refs", [])]
    assert len(expected_refs) == len(set(expected_refs)), "Summary source_refs must be unique"

    dependencies = store.list_payloads(
        object_type=ObjectType.DEPENDENCY,
        subject_id=OWNER,
    )
    matching = [
        item
        for item in dependencies
        if item.get("dependency_type") == "summary_uses_source"
        and _ref_tuple(item.get("dependent_ref", {})) == summary_ref
    ]
    actual_refs = [_ref_tuple(item["dependency_ref"]) for item in matching]

    assert len(matching) == len(expected_refs), (
        "every pinned source_ref must have exactly one dependency edge"
    )
    assert len(actual_refs) == len(set(actual_refs)), "duplicate summary dependency edge"
    assert set(actual_refs) == set(expected_refs), (
        "summary dependency edges must exactly equal the pinned source_refs"
    )

    for edge in matching:
        assert edge["subject_id"] == OWNER
        assert _ref_tuple(edge["dependent_ref"]) == summary_ref
        source_ref = _ref_tuple(edge["dependency_ref"])
        assert source_ref in set(expected_refs)
        source = store.get_payload(source_ref[0], revision=source_ref[1])
        assert source["subject_id"] == OWNER
    return summary


def _assert_anchor_closure(store, summary_ref):
    visited = set()
    pending = [summary_ref]
    while pending:
        current_ref = pending.pop()
        if current_ref in visited:
            continue
        visited.add(current_ref)
        payload = store.get_payload(current_ref[0], revision=current_ref[1])
        assert payload["object_type"] == ObjectType.SUMMARY.value
        for raw_ref in payload.get("source_refs", []):
            source_ref = _ref_tuple(raw_ref)
            source = store.get_payload(source_ref[0], revision=source_ref[1])
            if source["object_type"] == ObjectType.SUMMARY.value:
                pending.append(source_ref)
            else:
                assert source_ref == (ANCHOR_ID, 1), (
                    "every terminal source edge must reach the exact original Observation anchor"
                )
                visited.add(source_ref)
    assert (ANCHOR_ID, 1) in visited


def _assert_existing_chain(store, published_refs):
    for index, summary_ref in enumerate(published_refs):
        payload = _assert_summary_dependency_closure(store, summary_ref)
        granularity, expected_start, expected_end = WINDOWS[index]
        assert payload["granularity"] == granularity
        assert payload["summary_status"] == "current"
        assert payload.get("status", "active") == "active"
        assert payload["subject_id"] == OWNER
        assert payload["metadata"]["dimension"] == DIMENSION
        assert payload["coverage"]["truncated"] is False
        assert payload["coverage"]["admission_filtered"] is False
        actual_start, actual_end = _summary_window(payload)
        assert actual_start == expected_start
        assert actual_end == expected_end

        for raw_ref in payload.get("source_refs", []):
            source_ref = _ref_tuple(raw_ref)
            source = store.get_payload(source_ref[0], revision=source_ref[1])
            if source["object_type"] == ObjectType.SUMMARY.value:
                child_rank = SCALE_RANK[source["granularity"]]
                parent_rank = SCALE_RANK[payload["granularity"]]
                assert child_rank < parent_rank, "Summary hierarchy must move strictly upward"
                child_start, child_end = _summary_window(source)
                assert actual_start <= child_start <= child_end <= actual_end, (
                    "the full child Summary extent must be contained by its parent window"
                )


def test_upper_scale_ladder_has_exact_windows_and_dependency_closure_after_every_restart(tmp_path):
    db_path = tmp_path / "upper-scale-dependency-closure.sqlite"
    _seed(db_path)

    published_refs = []
    world_revision_after_seed = None

    for index, (granularity, window_start, window_end) in enumerate(WINDOWS):
        # Reopen the complete persistence/index/service stack before every level.
        store, _index, service, reopened_revision = _fresh(db_path)
        if world_revision_after_seed is None:
            world_revision_after_seed = reopened_revision
        else:
            _assert_existing_chain(store, published_refs)

        prepared = service.prepare(
            dimension=DIMENSION,
            granularity=granularity,
            window_start=window_start,
            window_end=window_end,
            include_summary_sources=True,
        )
        assert prepared.truncated is False
        assert prepared.admission_filtered is False
        prepared_refs = {_ref_tuple(item.model_dump()) for item in prepared.sources}

        if index == 0:
            assert prepared_refs == {(ANCHOR_ID, 1)}
        else:
            prior_ref = published_refs[-1]
            assert prior_ref in prepared_refs, (
                f"{granularity} must retain the immediately preceding Summary as a pinned source"
            )

        generated_at = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=index)
        receipt = service.commit(
            prepared,
            content=f"synthetic_test_only {granularity} Summary dependency closure",
            generated_at=generated_at,
        )
        summary_ref = (receipt.object_id, receipt.revision)
        assert summary_ref not in published_refs
        published_refs.append(summary_ref)

        # Validate all levels using a newly reopened Store and rebuilt Index.
        store, _index, _service, revision_after_rebuild = _fresh(db_path)
        _assert_existing_chain(store, published_refs)
        assert revision_after_rebuild == store.current_world_revision()

    # Final restart: every intermediate Summary and its dependency closure survive unchanged.
    final_store, _final_index, _final_service, final_world_revision = _fresh(db_path)
    _assert_existing_chain(final_store, published_refs)
    assert final_world_revision == final_store.current_world_revision()
    assert len(final_store.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id=OWNER,
    )) == len(WINDOWS)

    final_ref = published_refs[-1]
    _assert_anchor_closure(final_store, final_ref)
    final = final_store.get_payload(final_ref[0], revision=final_ref[1])
    assert final["granularity"] == "multi_year_5y"
    assert _summary_window(final) == (WINDOWS[-1][1], WINDOWS[-1][2])
