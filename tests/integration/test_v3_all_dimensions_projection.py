from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ai_world import AI_SELF_SUBJECT_ID
from aios_core.cognition.ai_self import AISelfMindTracker
from aios_core.cleaning import GarbageReviewService
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries.dimension_summary import DimensionSummaryService


DAY = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)


def _obs(oid, dimension, text, at):
    return Observation(
        object_id=oid,
        subject_id="user_1",
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="projection-test",
        source_kind="virtual_life",
        modality="text",
        value=text,
        metadata={"dimension": dimension},
    )


def _seed(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    objects = [
        _obs("obs_work_1", "dim:work", "项目连续加班到很晚", DAY + timedelta(hours=10)),
        _obs("obs_sleep_1", "dim:sleep", "凌晨两点后才入睡", DAY + timedelta(hours=23)),
    ]
    op = OperationRequest(
        operation_name="test.seed",
        expected_world_revision=0,
        reason="seed projection world",
        idempotency_key="projection-seed",
        source_class=SourceClass.USER,
    )
    store.commit(objects, op)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    summaries = DimensionSummaryService(store=store, index=index)
    for dim, text in [
        ("dim:work", "工作维度：当天项目加班明显。"),
        ("dim:sleep", "睡眠维度：当天入睡时间明显延后。"),
    ]:
        prepared = summaries.prepare(
            dimension=dim,
            granularity="day",
            window_start=DAY,
            window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        )
        summaries.commit(
            prepared,
            content=text,
            generated_at=DAY + timedelta(days=1),
        )
    return store, index


def test_projection_keeps_dimensions_parallel_and_preserves_types(tmp_path):
    store, index = _seed(tmp_path)
    service = AllDimensionsProjectionService(store=store, index=index)

    projection = service.project(
        dimensions=["dim:work", "dim:sleep"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
    )

    assert [slice_.dimension for slice_ in projection.slices] == ["dim:work", "dim:sleep"]
    assert all(slice_.items for slice_ in projection.slices)
    assert all(slice_.items[0].object_type == "summary" for slice_ in projection.slices)
    assert not hasattr(projection, "causal_conclusion")
    assert not hasattr(projection, "parent_dimension")


def test_projection_can_be_topic_filtered_without_inventing_causality(tmp_path):
    store, index = _seed(tmp_path)
    service = AllDimensionsProjectionService(store=store, index=index)

    projection = service.project(
        dimensions=["dim:work", "dim:sleep"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        query="加班",
    )

    work = next(s for s in projection.slices if s.dimension == "dim:work")
    sleep = next(s for s in projection.slices if s.dimension == "dim:sleep")
    assert work.items
    assert sleep.items == ()
    assert projection.query == "加班"


def test_projection_reads_authorized_worlds_and_preserves_subject_fairness(tmp_path):
    store, index = _seed(tmp_path)
    for number in range(3):
        user_source = _obs(
            f"obs_work_user_extra_{number}",
            "dim:work",
            f"用户工作记录 {number} 加班",
            DAY + timedelta(hours=11 + number),
        )
        store.commit(
            [user_source],
            OperationRequest(
                operation_name="test.seed_user_projection_owner_fairness",
                expected_world_revision=store.current_world_revision(),
                reason="seed additional user-owned candidates for projection fairness",
                idempotency_key=f"user-projection-fairness:{number}",
                source_class=SourceClass.USER,
            ),
        )
    ai_source_time = DAY + timedelta(hours=15)
    ai_source = Observation(
        object_id="obs_work_ai_self_owner",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(ai_source_time),
        learned_at=ai_source_time,
        recorded_at=ai_source_time,
        created_by="projection-ai-self-test",
        source_kind="ai_self_mind",
        modality="text",
        value="AI-self 工作维度记录自己的交付和复盘。",
        metadata={"dimension": "dim:work"},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed_ai_self_projection_owner",
            expected_world_revision=store.current_world_revision(),
            reason="seed AI-self source in the same explicit dimension",
            idempotency_key="ai-self-work-projection-owner",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()

    user_only = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).project(
        dimensions=["dim:work"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("observation",),
    )
    assert all(item.subject_id == "user_1" for item in user_only.slices[0].items)
    assert all(item.object_id != ai_source.object_id for item in user_only.slices[0].items)

    multi_world = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        max_items_per_dimension=2,
    ).project(
        dimensions=["dim:work"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("observation",),
    )
    items = multi_world.slices[0].items
    assert len(items) == 2
    owners = {item.subject_id for item in items}
    assert owners == {"user_1", AI_SELF_SUBJECT_ID}
    assert ai_source.object_id in {item.object_id for item in items}
    assert all(item.dimension == "dim:work" for item in items)


def test_projection_includes_only_evidence_backed_ai_self_rapport_curve(tmp_path):
    store, index = _seed(tmp_path)
    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    event_time = DAY + timedelta(hours=8)
    promise = tracker.record_promise(
        description="AI-self 承诺完成工作计划并维护长期信任。",
        committed_at=event_time,
    )
    authentic_points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(authentic_points) == 1
    authentic = authentic_points[0]
    assert authentic.source_evidence_set_ref is not None
    assert store.get_payload(promise.promise_id)["subject_id"] == AI_SELF_SUBJECT_ID

    dimension = store.get_payload("dim:ai_rapport_depth")
    forged = tracker.dimension_curves.record_point(
        dimension_ref=ObjectRef(
            object_id="dim:ai_rapport_depth",
            revision=int(dimension["revision"]),
        ),
        point_time=event_time + timedelta(minutes=1),
        value=0.99,
        granularity="hour",
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "rapport_tier": "深厚共生",
            "active_promises": 0,
            "fulfilled_promises": 99,
            "fulfilment_rate": 1.0,
        },
    )
    index.catch_up()

    service = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    projection = service.project(
        dimensions=["dim:ai_rapport_depth"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
    )
    items = projection.slices[0].items
    assert [(item.object_id, item.revision) for item in items] == [
        (authentic.object_id, authentic.revision)
    ]
    item = items[0]
    assert item.subject_id == AI_SELF_SUBJECT_ID
    assert item.dimension == "dim:ai_rapport_depth"
    assert "rapport_tier" in item.text
    assert forged.point_id not in {source.object_id for source in items}
    assert "source_evidence_set_ref" not in item.metadata


def test_projection_mandatorily_excludes_confirmed_garbage_and_its_summary(tmp_path):
    store, index = _seed(tmp_path)
    source_ref = ObjectRef(object_id="obs_work_1", revision=1)
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="项目加班是当天持续工作事实。",
            evidence_refs=(source_ref,),
            confidence=1.0,
            dimension="dim:work",
        ),
        learned_at=DAY + timedelta(days=1, minutes=1),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(source_ref,),
        candidate_reason="synthetic_test_only 一次性项目噪声候选，等待独立复核",
        submitted_at=DAY + timedelta(days=1, minutes=2),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="synthetic_test_only 独立第二阶段确认此来源为垃圾",
        reviewed_at=DAY + timedelta(days=1, minutes=3),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    index.catch_up()

    # No explicit callback is supplied: the projection service itself must
    # enforce durable source admission and recursively exclude the Summary.
    service = AllDimensionsProjectionService(store=store, index=index)
    projection = service.project(
        dimensions=["dim:work"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        object_types=("summary", "observation"),
    )

    work = projection.slices[0]
    assert work.dimension == "dim:work"
    assert work.items == ()
    # The canonical source is preserved for audit/history; projection excludes it.
    assert store.get_payload("obs_work_1", revision=1)["value"] == "项目连续加班到很晚"



def test_projection_can_admit_user_owned_summary_grounded_in_ai_self_subject(tmp_path):
    store, index = _seed(tmp_path)
    ai_source_time = DAY + timedelta(hours=12)
    ai_source = Observation(
        object_id="obs_ai_self_projection_source",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(ai_source_time),
        learned_at=ai_source_time,
        recorded_at=ai_source_time,
        created_by="projection-ai-self-test",
        source_kind="ai_self_cognition",
        modality="text",
        value="模型记录自己修复了混合语义召回的回归边界。",
        metadata={"dimension": "dim:ai_self_maintenance"},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed.ai_self_projection_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed AI Self evidence for an authorized cross-subject projection",
            idempotency_key="ai-self-projection-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()
    summary_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    prepared = summary_service.prepare(
        dimension="dim:ai_self_maintenance",
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    summary = summary_service.commit(
        prepared,
        content="AI Self 当天维护了语义召回。",
        generated_at=DAY + timedelta(days=1),
    )
    service = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    projection = service.project(
        dimensions=["dim:ai_self_maintenance"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
    )
    assert projection.slices[0].items
    item = next(
        item for item in projection.slices[0].items
        if item.object_id == summary.object_id
    )
    assert item.object_type == "summary"
    assert item.metadata["dimension"] == "dim:ai_self_maintenance"
    assert any(ref["object_id"] == ai_source.object_id for ref in summary_service.store.get_payload(summary.object_id)["source_refs"])



def test_projection_hides_late_observation_until_its_knowledge_time(tmp_path):
    """Historical projections must not leak late-arriving facts by event time."""
    db = tmp_path / "late_observation_projection.db"
    store = SQLiteWorldStore(db)

    occurred_at = DAY + timedelta(hours=8)
    known_at = DAY + timedelta(hours=11)
    baseline = Observation(
        object_id="obs_projection_known_before_cutoff",
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=known_at,
        recorded_at=known_at,
        created_by="late-observation-projection-test",
        source_kind="conversation",
        modality="text",
        value="查询时点之前已经获知的工作记录。",
        metadata={"dimension": "dim:work"},
    )
    baseline_receipt = store.commit(
        [baseline],
        OperationRequest(
            operation_name="test.projection.late_observation.baseline",
            expected_world_revision=0,
            reason="seed a source already known at the historical cutoff",
            idempotency_key="projection-late-observation-baseline",
            source_class=SourceClass.USER,
        ),
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    # The event belongs to the same historical window, but it only arrives in
    # the World after the first as-of cutoff. Event time must not imply
    # historical knowledge.
    learned_late_at = DAY + timedelta(days=2, hours=3)
    late_observation = Observation(
        object_id="obs_projection_arrived_late",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=6)),
        learned_at=learned_late_at,
        recorded_at=learned_late_at,
        created_by="late-observation-projection-test",
        source_kind="conversation",
        modality="text",
        value="后来才收到的历史工作记录。",
        metadata={"dimension": "dim:work"},
    )
    late_receipt = store.commit(
        [late_observation],
        OperationRequest(
            operation_name="test.projection.late_observation.arrival",
            expected_world_revision=baseline_receipt.world_revision,
            reason="append a late-arriving observation for an earlier event window",
            idempotency_key="projection-late-observation-arrival",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    service = AllDimensionsProjectionService(store=store, index=index)
    window = {
        "dimensions": ["dim:work"],
        "window_start": DAY,
        "window_end": DAY + timedelta(days=1),
        "object_types": ("observation",),
    }
    before_arrival = service.project(
        **window,
        as_of=learned_late_at - timedelta(microseconds=1),
    )
    before_ids = {item.object_id for item in before_arrival.slices[0].items}

    assert baseline.object_id in before_ids
    assert late_observation.object_id not in before_ids
    assert before_arrival.world_revision == baseline_receipt.world_revision

    after_arrival = service.project(**window, as_of=learned_late_at)
    after_ids = {item.object_id for item in after_arrival.slices[0].items}

    assert baseline.object_id in after_ids
    assert late_observation.object_id in after_ids
    late_item = next(
        item for item in after_arrival.slices[0].items
        if item.object_id == late_observation.object_id
    )
    assert late_item.occurred_at == DAY + timedelta(hours=6)
    assert after_arrival.world_revision == late_receipt.world_revision


def test_projection_keeps_shared_ai_self_rapport_curves_per_target_user(tmp_path):
    store, index = _seed(tmp_path)
    event_at = DAY + timedelta(hours=9)
    tracker_a = AISelfMindTracker(store=store, ai_subject_id=AI_SELF_SUBJECT_ID, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, ai_subject_id=AI_SELF_SUBJECT_ID, user_subject_id="user_2")
    promise_a = tracker_a.record_promise(description="Projection owner A.", committed_at=event_at)
    promise_b = tracker_b.record_promise(description="Projection owner B.", committed_at=event_at)
    point_a = tracker_a.dimension_curves.query_points("dim:ai_rapport_depth")[-1]
    point_b = tracker_b.dimension_curves.query_points("dim:ai_rapport_depth")[-1]
    assert point_a.object_id != point_b.object_id
    index.catch_up()

    service_a = AllDimensionsProjectionService(
        store=store, index=index, subject_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    service_b = AllDimensionsProjectionService(
        store=store, index=index, subject_id="user_2",
        allowed_subject_ids=("user_2", AI_SELF_SUBJECT_ID),
    )
    kwargs = {
        "dimensions": ["dim:ai_rapport_depth"],
        "window_start": DAY,
        "window_end": DAY + timedelta(days=1),
    }
    ids_a = {item.object_id for item in service_a.project(**kwargs).slices[0].items}
    ids_b = {item.object_id for item in service_b.project(**kwargs).slices[0].items}
    assert point_a.object_id in ids_a and point_b.object_id not in ids_a
    assert point_b.object_id in ids_b and point_a.object_id not in ids_b
    assert promise_a.promise_id != promise_b.promise_id

def test_projection_scopes_generic_ai_self_rapport_observations_to_target_user(tmp_path):
    store, index = _seed(tmp_path)
    learned_at = DAY + timedelta(hours=10)
    foreign = Observation(
        object_id="obs_synthetic_user_2_rapport_projection",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only_owner_isolation",
        source_kind="ai_self_cognition",
        modality="text",
        value="synthetic test-only user_2 Rapport projection marker",
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "ai_self_owner_id": "user_2",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [foreign],
        OperationRequest(
            operation_name="test.seed.foreign_rapport_projection_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed a user_2-only AI-self Rapport Observation",
            idempotency_key="test:foreign-rapport-projection-observation",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()

    common = {
        "dimensions": ["dim:ai_rapport_depth"],
        "window_start": DAY,
        "window_end": DAY + timedelta(days=1),
    }
    owner_a = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
        ai_self_owner_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    owner_b = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_2",
        ai_self_owner_id="user_2",
        allowed_subject_ids=("user_2", AI_SELF_SUBJECT_ID),
    )

    ids_a = {item.object_id for item in owner_a.project(**common).slices[0].items}
    ids_b = {item.object_id for item in owner_b.project(**common).slices[0].items}
    assert foreign.object_id not in ids_a
    assert foreign.object_id in ids_b


def test_projection_only_annotation_fallback_does_not_swallow_storage_failures(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index = _seed(tmp_path)
    annotation_id = "annotation_projection_transient_read"
    hit = SimpleNamespace(
        object_id=annotation_id,
        revision=1,
        object_type="reinterpretation",
        subject_id="user_1",
        dimension="dim:work",
        excerpt="Synthetic retrospective annotation text.",
        is_annotation=True,
    )
    page = SimpleNamespace(
        index_watermark=index.watermark(),
        world_revision=store.current_world_revision(),
        hits=(hit,),
    )
    monkeypatch.setattr(index, "search_mind", lambda **_kwargs: page)
    service = AllDimensionsProjectionService(store=store, index=index)
    original_get_payload = store.get_payload

    # Both annotation lookup stages may use the synthetic fallback only for the
    # exact expected case: projection-only annotation IDs have no World payload.
    calls = {"count": 0}

    def storage_failure_on_first_read(object_id, **kwargs):
        if object_id == annotation_id:
            calls["count"] += 1
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic projection annotation read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", storage_failure_on_first_read)
    with pytest.raises(StoreError) as first_error:
        service.project(
            dimensions=["dim:work"],
            window_start=DAY,
            window_end=DAY + timedelta(days=1),
            object_types=("reinterpretation",),
        )
    assert first_error.value.code is ErrorCode.STORAGE_FAILURE
    assert calls["count"] == 1

    calls["count"] = 0

    def missing_then_storage_failure(object_id, **kwargs):
        if object_id == annotation_id:
            calls["count"] += 1
            if calls["count"] == 1:
                raise StoreError(
                    ErrorCode.NOT_FOUND,
                    "synthetic projection-only annotation has no World payload",
                    context={"object_id": object_id},
                )
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic projection annotation second-read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", missing_then_storage_failure)
    with pytest.raises(StoreError) as second_error:
        service.project(
            dimensions=["dim:work"],
            window_start=DAY,
            window_end=DAY + timedelta(days=1),
            object_types=("reinterpretation",),
        )
    assert second_error.value.code is ErrorCode.STORAGE_FAILURE
    assert calls["count"] == 2

    # A projection-only annotation is not a durable World object; the exact
    # NOT_FOUND fallback is allowed, while storage failures above remain fatal.
    def annotation_is_projection_only(object_id, **kwargs):
        if object_id == annotation_id:
            raise StoreError(
                ErrorCode.NOT_FOUND,
                "synthetic projection-only annotation has no World payload",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", annotation_is_projection_only)
    projection = service.project(
        dimensions=["dim:work"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("reinterpretation",),
    )
    assert [item.object_id for item in projection.slices[0].items] == [annotation_id]

    # The intended NOT_FOUND fallback remains operational on both projection passes.
    def annotation_is_projection_only(object_id, **kwargs):
        if object_id == annotation_id:
            raise StoreError(
                ErrorCode.NOT_FOUND,
                "synthetic projection-only annotation has no World payload",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", annotation_is_projection_only)
    projection = service.project(
        dimensions=["dim:work"],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("reinterpretation",),
    )
    assert [item.object_id for item in projection.slices[0].items] == [annotation_id]


def test_projection_keeps_shared_ai_self_rapport_points_owner_scoped_after_restart(tmp_path):
    """Synthetic two-user projection E2E across store/index restart."""
    db = tmp_path / "ai-self-rapport-projection-restart.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    event_at = DAY + timedelta(hours=9)
    tracker_a = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    tracker_b = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_2",
    )
    promise_a = tracker_a.record_promise(
        description="synthetic_test_only: same-event Rapport projection owner A",
        committed_at=event_at,
    )
    promise_b = tracker_b.record_promise(
        description="synthetic_test_only: same-event Rapport projection owner B",
        committed_at=event_at,
    )
    point_a = next(
        point for point in tracker_a.dimension_curves.query_points(
            "dim:ai_rapport_depth", ascending=True
        )
        if point.point_time == event_at
    )
    point_b = next(
        point for point in tracker_b.dimension_curves.query_points(
            "dim:ai_rapport_depth", ascending=True
        )
        if point.point_time == event_at
    )
    assert promise_a.promise_id != promise_b.promise_id
    assert point_a.object_id != point_b.object_id
    assert point_a.metadata["ai_self_owner_id"] == "user_1"
    assert point_b.metadata["ai_self_owner_id"] == "user_2"

    evidence_a = store.get_payload(
        point_a.source_evidence_set_ref.object_id,
        revision=point_a.source_evidence_set_ref.revision,
    )
    evidence_b = store.get_payload(
        point_b.source_evidence_set_ref.object_id,
        revision=point_b.source_evidence_set_ref.revision,
    )
    assert evidence_a["metadata"]["ai_self_owner_id"] == "user_1"
    assert evidence_b["metadata"]["ai_self_owner_id"] == "user_2"
    assert {
        (ref["object_id"], ref["revision"]) for ref in evidence_a["member_refs"]
    } == {(promise_a.promise_id, 1)}
    assert {
        (ref["object_id"], ref["revision"]) for ref in evidence_b["member_refs"]
    } == {(promise_b.promise_id, 1)}

    # Reopen the durable World, replay each owner's ledger, and rebuild the
    # disposable search projection before constructing model-facing views.
    reopened_store = SQLiteWorldStore(db)
    restarted_a = AISelfMindTracker(
        store=reopened_store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    restarted_b = AISelfMindTracker(
        store=reopened_store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_2",
    )
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()

    restarted_point_a = next(
        point for point in restarted_a.dimension_curves.query_points(
            "dim:ai_rapport_depth", ascending=True
        )
        if point.point_time == event_at
    )
    restarted_point_b = next(
        point for point in restarted_b.dimension_curves.query_points(
            "dim:ai_rapport_depth", ascending=True
        )
        if point.point_time == event_at
    )
    assert restarted_point_a.object_id == point_a.object_id
    assert restarted_point_b.object_id == point_b.object_id

    common = {
        "dimensions": ["dim:ai_rapport_depth"],
        "window_start": DAY,
        "window_end": DAY + timedelta(days=1),
    }
    projection_a = AllDimensionsProjectionService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_1",
        allowed_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    ).project(**common)
    projection_b = AllDimensionsProjectionService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_2",
        allowed_subject_ids=("user_2", AI_SELF_SUBJECT_ID),
    ).project(**common)
    ids_a = {item.object_id for item in projection_a.slices[0].items}
    ids_b = {item.object_id for item in projection_b.slices[0].items}
    assert point_a.object_id in ids_a
    assert point_b.object_id not in ids_a
    assert point_b.object_id in ids_b
    assert point_a.object_id not in ids_b
    projected_a = next(
        item for item in projection_a.slices[0].items
        if item.object_id == point_a.object_id
    )
    projected_b = next(
        item for item in projection_b.slices[0].items
        if item.object_id == point_b.object_id
    )
    assert projected_a.metadata["ai_self_owner_id"] == "user_1"
    assert projected_b.metadata["ai_self_owner_id"] == "user_2"
