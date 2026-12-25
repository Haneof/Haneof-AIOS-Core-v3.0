"""Retirement contract for historical cross-dimension daily digests."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import MaintenanceClass, ObjectType, SourceClass, SummaryStatus
from aios_core.contracts.models import Observation, Summary
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import SourceRef
from aios_core.contracts.time import TemporalExtent, TimePrecision
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import DIGEST_DIMENSION, MultiScaleSummaryScheduler, SummaryScale
from aios_core.summaries.daily_digest import DailyDigestService
from aios_core.summaries.dimension_summary import DimensionSummaryService

UTC = timezone.utc
DAY = datetime(2026, 9, 20, 0, 0, tzinfo=UTC)
DAY_END = DAY + timedelta(days=1) - timedelta(microseconds=1)
CLOSED = DAY + timedelta(days=1, minutes=1)


def _seed(tmp_path, turns=((1, 9), (2, 10))):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    ingest = ConversationIngestor(store)
    for turn, hour in turns:
        ingest.commit_turn(
            session_id="s1",
            turn_index=turn,
            user_text=f"fact {turn} about indexing",
            assistant_text=f"answer {turn}",
            occurred_at=DAY + timedelta(hours=hour),
        )
    index.rebuild()
    return store, index, ingest


def _summarize(prepared):
    return f"{prepared.granularity}:{prepared.dimension}:{len(prepared.sources)}"


def _write_legacy_digest(store, index, *, subject_id, prepared=None):
    service = DailyDigestService(
        store=store, index=index, subject_id=subject_id, source_subject_ids=(subject_id,),
    )
    object_id = service._summary_id(DAY, DAY_END)
    source_refs = [
        SourceRef(object_id=item.object_id, revision=item.revision)
        for item in (() if prepared is None else prepared.sources)
    ]
    recorded_at = CLOSED
    extent = TemporalExtent(start=DAY, end=DAY_END, precision=TimePrecision.DAY)
    legacy = Summary(
        object_id=object_id,
        subject_id=subject_id,
        revision=1,
        occurred=extent,
        learned_at=recorded_at,
        recorded_at=recorded_at,
        source_refs=source_refs,
        created_by="legacy-daily-digest-fixture",
        summary_time=extent,
        granularity="day",
        content="历史跨维日总结（仅用于退役测试）。",
        source_world_revision=int(store.current_world_revision()),
        coverage={"dimension": DIGEST_DIMENSION, "source_count": len(source_refs), "truncated": False},
        summary_status=SummaryStatus.CURRENT,
        metadata={"dimension": DIGEST_DIMENSION, "summary_kind": "cross_dimension_daily_digest"},
    )
    store.commit(
        [legacy],
        OperationRequest(
            operation_id=f"op_legacy_digest_{subject_id}",
            operation_name="test.seed.legacy_daily_digest",
            arguments={"dimension": DIGEST_DIMENSION},
            expected_world_revision=store.current_world_revision(),
            reason="seed one pre-retirement digest revision",
            idempotency_key=f"legacy-daily-digest:{subject_id}",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )
    index.catch_up()
    return object_id


def _digest_hits(index, *, as_of=None):
    page = index.search_mind(
        subject="user_1",
        dimension=DIGEST_DIMENSION,
        object_types=("summary",),
        time_range=(DAY, DAY_END),
        as_of=as_of,
        limit=20,
    )
    return {(hit.object_id, hit.revision) for hit in page.hits}


def test_source_admission_drops_flagged_noise(tmp_path):
    store, index, _ = _seed(tmp_path, turns=((1, 9), (2, 10), (3, 11)))
    prepared_all = None

    def admission(object_id, object_type, payload):
        metadata = payload.get("metadata") or {}
        provenance = metadata.get("provenance") or {}
        return provenance.get("cleaning_decision") != "DROP"

    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize,
        source_admission=admission,
    )
    service = scheduler.service

    # flag turn 2's sources as DROP noise by writing a labelled twin: easier —
    # re-prepare after marking via provenance is not possible post-hoc, so we
    # assert on prepare() honouring admission for a service-level flag instead.
    prepared_all = service.prepare(
        dimension=INTERACTION_DIMENSION, granularity="day",
        window_start=DAY, window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert len(prepared_all.sources) == 6  # 3 turns -> 2 observations each
    assert prepared_all.admission_filtered is False

    # now inject a DROP-labelled observation directly (simulating cleaning
    # labels persisted in provenance) and confirm admission excludes it
    # consistently in prepare() and commit()'s internal re-check.
    import pydantic

    from aios_core.contracts.enums import MaintenanceClass, SourceClass
    from aios_core.contracts.models import Observation
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent

    src_payload = store.get_payload(prepared_all.sources[-1].object_id)
    noisy_id = "obs_noisy_" + src_payload["object_id"][-8:]
    noisy = Observation(
        object_id=noisy_id,
        subject_id="user_1",
        occurred=TemporalExtent(
            start=DAY + timedelta(hours=12),
            end=DAY + timedelta(hours=12, minutes=1),
        ),
        learned_at=DAY + timedelta(hours=12),
        recorded_at=DAY + timedelta(hours=12),
        created_by="test:noisy_seed",
        source_kind=src_payload.get("source_kind") or "user_device",
        modality=src_payload.get("modality") or "text",
        value="在吗",
        metadata={
            "dimension": INTERACTION_DIMENSION,
            "provenance": {"cleaning_decision": "DROP"},
        },
    )
    store.commit([noisy], OperationRequest(
        operation_id="op_noisy_test", operation_name="test.seed_noisy",
        arguments={}, expected_world_revision=store.current_world_revision(),
        reason="seed noise", idempotency_key="seed-noisy",
        source_class=SourceClass.MAINTENANCE, maintenance_class=MaintenanceClass.PRUNE,
    ))
    index.catch_up()

    prepared = service.prepare(
        dimension=INTERACTION_DIMENSION, granularity="day",
        window_start=DAY, window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert noisy_id not in {s.object_id for s in prepared.sources}
    assert prepared.admission_filtered is True

    committed = service.commit(
        prepared, content="只有干净事实的一天。", generated_at=CLOSED,
    )
    payload = store.get_payload(committed.object_id)
    assert payload["coverage"]["admission_filtered"] is True

def test_dimension_source_cap_override(tmp_path):
    store, index, _ = _seed(tmp_path, turns=tuple((i, 8 + i) for i in range(1, 8)))
    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize,
        max_source_objects=5,
        dimension_source_caps={INTERACTION_DIMENSION: 20},
    )
    result = scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)
    # 7 turns produce >5 sources; without the override the DAY job would be
    # truncated and fail closed. With the cap override it must commit.
    day_commits = [
        c for c in result.commits
        if (store.get_payload(c.object_id).get("metadata") or {}).get("dimension")
        == INTERACTION_DIMENSION
    ]
    assert day_commits
    payload = store.get_payload(day_commits[0].object_id)
    assert payload["coverage"]["truncated"] is False
    assert payload["coverage"]["max_source_objects"] == 20


def test_scheduler_retires_all_owners_digest_idempotently_and_preserves_history(tmp_path):
    store, index, _ = _seed(tmp_path)
    initial_scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize, source_subject_ids=("user_1",),
    )
    initial = initial_scheduler.run_due(
        now=CLOSED, scales=(SummaryScale.DAY,), dimensions=(INTERACTION_DIMENSION,), max_jobs=20,
    )
    assert initial.failed == ()
    legacy_service = DailyDigestService(
        store=store, index=index, subject_id="user_1", source_subject_ids=("user_1",),
    )
    legacy_input = legacy_service.prepare(window_start=DAY, window_end=DAY_END)
    assert legacy_input.sources
    user_digest_id = _write_legacy_digest(store, index, subject_id="user_1", prepared=legacy_input)
    other_owner_digest_id = _write_legacy_digest(store, index, subject_id="user_2")
    assert (user_digest_id, 1) in _digest_hits(index)

    retire_at = CLOSED + timedelta(hours=1)
    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize, source_subject_ids=("user_1",),
    )
    result = scheduler.run_due(now=retire_at, scales=(SummaryScale.DAY,), max_jobs=32)
    assert result.failed == ()
    retired_refs = {(item.object_id, item.revision) for item in result.commits}
    assert (user_digest_id, 2) in retired_refs
    assert (other_owner_digest_id, 2) in retired_refs

    current_digest = store.get_payload(user_digest_id)
    pinned_history = store.get_payload(user_digest_id, revision=1)
    assert current_digest["revision"] == 2
    assert current_digest["summary_status"] == "stale"
    assert current_digest["metadata"]["stale_due_to_incomplete_source_window"] is True
    assert "ALL_DIMENSIONS" in current_digest["metadata"]["stale_reason"]
    assert current_digest["source_refs"] == pinned_history["source_refs"]
    assert pinned_history["summary_status"] == "current"
    assert (user_digest_id, 2) not in _digest_hits(index)
    assert (user_digest_id, 1) in _digest_hits(index, as_of=retire_at - timedelta(microseconds=1))

    stale_edges = [
        item for item in store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1")
        if item.get("dependency_type") == "stale_summary_preserves_source"
        and item.get("dependent_ref") == {"object_id": user_digest_id, "revision": 2}
    ]
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in stale_edges
    } == {(item.object_id, item.revision) for item in legacy_input.sources}

    second = scheduler.run_due(
        now=retire_at + timedelta(minutes=1), scales=(SummaryScale.DAY,), max_jobs=32,
    )
    assert second.failed == ()
    assert store.get_payload(user_digest_id)["revision"] == 2
    assert store.get_payload(other_owner_digest_id)["revision"] == 2
    all_digests = [
        item for item in store.list_payloads(object_type=ObjectType.SUMMARY)
        if (item.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
    assert all(item["summary_status"] == "stale" for item in all_digests)


def test_new_digest_writes_are_rejected_at_service_and_scheduler_boundaries(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(store=store, index=index, summary_handler=_summarize)
    scheduler.run_due(
        now=CLOSED, scales=(SummaryScale.DAY,), dimensions=(INTERACTION_DIMENSION,), max_jobs=20,
    )
    service = DailyDigestService(store=store, index=index)
    prepared = service.prepare(window_start=DAY, window_end=DAY_END)
    assert prepared.sources
    with pytest.raises(ValueError, match="publication is retired"):
        service.commit(prepared, content="不得再创建跨维 Summary。", generated_at=CLOSED)
    with pytest.raises(ValueError, match="daily digest is retired"):
        MultiScaleSummaryScheduler(
            store=store, index=index, summary_handler=_summarize, enable_daily_digest=True,
        )
    scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)
    assert not [
        item for item in store.list_payloads(object_type=ObjectType.SUMMARY)
        if (item.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]


def test_all_dimensions_projection_is_read_only_and_keeps_dimension_slices_separate(tmp_path):
    store, index, _ = _seed(tmp_path)
    other_dimension = "dim:projected_aux"
    extra = Observation(
        object_id="obs_all_dimensions_aux",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=14)),
        learned_at=DAY + timedelta(hours=14),
        recorded_at=DAY + timedelta(hours=14),
        created_by="all-dimensions-projection-test",
        source_kind="test_external",
        modality="text",
        value="另一维度的独立事实。",
        metadata={"dimension": other_dimension},
    )
    store.commit(
        [extra],
        OperationRequest(
            operation_name="test.seed.all_dimensions_aux",
            expected_world_revision=store.current_world_revision(),
            reason="seed one independent dimension for read-only projection",
            idempotency_key="all-dimensions-aux",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    scheduler = MultiScaleSummaryScheduler(store=store, index=index, summary_handler=_summarize)
    scheduler.run_due(
        now=CLOSED, scales=(SummaryScale.DAY,), dimensions=(INTERACTION_DIMENSION,), max_jobs=20,
    )
    before = store.current_world_revision()
    projection = AllDimensionsProjectionService(store=store, index=index, subject_id="user_1").project(
        dimensions=(INTERACTION_DIMENSION, other_dimension),
        window_start=DAY,
        window_end=DAY_END,
        object_types=("observation", "summary"),
    )
    assert store.current_world_revision() == before
    assert {slice_.dimension for slice_ in projection.slices} == {INTERACTION_DIMENSION, other_dimension}
    for slice_ in projection.slices:
        assert slice_.items
        assert all(item.dimension == slice_.dimension for item in slice_.items)
    assert not [
        item for item in store.list_payloads(object_type=ObjectType.SUMMARY)
        if (item.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
