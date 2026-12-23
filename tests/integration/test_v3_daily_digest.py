"""Daily digest (dim:daily_digest), source admission and per-dimension caps."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning import GarbageRetractionService
from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.ai_world import (
    AI_SELF_SUBJECT_ID,
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.contracts.enums import ObjectType, SourceClass, WakeSource
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.ingest import RealityIngestService, RealityRecord, SourceAdapterSpec
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import (
    DIGEST_DIMENSION,
    MultiScaleSummaryScheduler,
    SummaryScale,
)
from aios_core.summaries.daily_digest import DailyDigestService
from aios_core.summaries.dimension_summary import (
    DimensionSummaryService,
    DimensionSummarySource,
)
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService

UTC = timezone.utc
DAY = datetime(2026, 9, 20, 0, 0, tzinfo=UTC)
CLOSED = DAY + timedelta(days=1, minutes=1)  # digest window fully closed


def _seed(tmp_path, turns=((1, 9), (2, 10))):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    ingest = ConversationIngestor(store)
    for i, hour in turns:
        ingest.commit_turn(
            session_id="s1",
            turn_index=i,
            user_text=f"fact {i} about indexing",
            assistant_text=f"answer {i}",
            occurred_at=DAY + timedelta(hours=hour),
        )
    index.rebuild()
    return store, index, ingest


def _summarize(prepared):
    return f"{prepared.granularity}:{prepared.dimension}:{len(prepared.sources)}"


def test_digest_is_a_first_class_basic_dimension(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize,
    )

    result = scheduler.run_due(
        now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32,
    )
    dims = {job.dimension for job in result.attempted_jobs}
    assert INTERACTION_DIMENSION in dims
    assert DIGEST_DIMENSION in dims

    digest = [
        payload for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY, subject_id="user_1",
        )
        if (payload.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
    assert len(digest) == 1
    payload = digest[0]
    assert payload["summary_kind"] if False else payload["metadata"]["summary_kind"] == "cross_dimension_daily_digest"
    assert payload["granularity"] == "day"

    # digest sources must be the same-day single-dimension DAY summaries
    day_summaries = [
        p for p in store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1")
        if (p.get("metadata") or {}).get("dimension") == INTERACTION_DIMENSION
        and p.get("granularity") == "day"
    ]
    digest_refs = {(r["object_id"], r["revision"]) for r in payload["source_refs"]}
    day_refs = {(p["object_id"], p["revision"]) for p in day_summaries}
    assert digest_refs == day_refs


def test_digest_is_idempotent_and_never_recurses(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=_summarize,
    )
    first = scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)
    first_digest = [c for c in first.commits if _is_digest(store, c.object_id)]
    assert first_digest

    second = scheduler.run_due(
        now=CLOSED + timedelta(minutes=1), scales=(SummaryScale.DAY,), max_jobs=32,
    )
    assert second.commits == ()
    assert any(j.dimension == DIGEST_DIMENSION for j in second.skipped_unchanged)

    # no digest-of-digest: digest count stays at 1
    digests = [
        p for p in store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1")
        if (p.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
    assert len(digests) == 1

    # digest deps never point at another digest
    for dep in store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1"):
        if dep.get("dependency_type") != "digest_uses_day_summary":
            continue
        src = store.get_payload(dep["dependency_ref"]["object_id"])
        assert (src.get("metadata") or {}).get("dimension") != DIGEST_DIMENSION


def _is_digest(store, object_id):
    return (store.get_payload(object_id).get("metadata") or {}).get("dimension") == DIGEST_DIMENSION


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


def test_handler_failure_is_fail_soft_and_retried_next_tick(tmp_path):
    store, index, _ = _seed(tmp_path)
    attempts = {"n": 0}

    def flaky(prepared):
        attempts["n"] += 1
        if prepared.dimension == DIGEST_DIMENSION:
            raise RuntimeError("gateway 504")  # model outage on the digest only
        return _summarize(prepared)

    scheduler = MultiScaleSummaryScheduler(
        store=store, index=index, summary_handler=flaky,
    )
    result = scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)
    # the 9 single-dimension style windows still commit; the digest is recorded
    assert result.commits, "handler failure must not abort the whole sweep"
    assert len(result.failed) == 1
    assert result.failed[0].job.dimension == DIGEST_DIMENSION
    assert "504" in result.failed[0].error

    def ok(prepared):
        return _summarize(prepared)

    scheduler.summary_handler = ok
    second = scheduler.run_due(
        now=CLOSED + timedelta(minutes=1), scales=(SummaryScale.DAY,), max_jobs=32,
    )
    assert second.failed == ()
    assert [c for c in second.commits if _is_digest(store, c.object_id)]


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


def test_daily_digest_excludes_summary_with_confirmed_garbage_source_lineage(tmp_path):
    store, index, _ = _seed(tmp_path)
    noise_id = "obs_daily_digest_confirmed_noise"
    noise_at = DAY + timedelta(hours=11)
    noise = Observation(
        object_id=noise_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(noise_at),
        learned_at=noise_at,
        recorded_at=noise_at,
        created_by="daily-digest-garbage-lineage-test",
        source_kind="conversation",
        modality="text",
        value="后来被确认为垃圾的短期促销通知。",
        metadata={"dimension": INTERACTION_DIMENSION, "role": "user"},
    )
    store.commit(
        [noise],
        OperationRequest(
            operation_name="test.seed.daily_digest_noise",
            expected_world_revision=store.current_world_revision(),
            reason="seed source which is later retracted as garbage",
            idempotency_key="daily-digest-garbage-source",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    # Build a legitimate DAY summary while the source is still admitted.
    single = DimensionSummaryService(store=store, index=index)
    prepared = single.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert noise_id in {source.object_id for source in prepared.sources}
    day_commit = single.commit(
        prepared,
        content="日总结曾包含一条短期促销通知。",
        generated_at=DAY + timedelta(days=1),
    )
    day_payload = store.get_payload(day_commit.object_id)
    assert any(ref["object_id"] == noise_id for ref in day_payload["source_refs"])

    # The same-day cross-dimension digest may consume this clean summary while
    # its exact source lineage is still admitted.
    digest_service = DailyDigestService(store=store, index=index)
    digest_window_end = DAY + timedelta(days=1) - timedelta(microseconds=1)
    before_cleaning = digest_service.prepare(
        window_start=DAY,
        window_end=digest_window_end,
    )
    assert any(item.object_id == day_commit.object_id for item in before_cleaning.sources)
    digest_commit = digest_service.commit(
        before_cleaning,
        content="跨维汇总：当天有一条短期促销通知。",
        generated_at=DAY + timedelta(days=1, minutes=2),
    )
    digest_payload = store.get_payload(digest_commit.object_id)
    admission_probe = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert admission_probe.is_admitted(
        digest_commit.object_id,
        ObjectType.SUMMARY.value,
        digest_payload,
    )

    # Durably confirm the exact source revision as garbage.
    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户收到了一条短期促销通知。",
            evidence_refs=(ObjectRef(object_id=noise_id, revision=1),),
            confidence=1.0,
            dimension=INTERACTION_DIMENSION,
        ),
        learned_at=noise_at + timedelta(minutes=1),
    )
    GarbageRetractionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).retract(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_ref=ObjectRef(object_id=noise_id, revision=1),
        reason="独立复核确认这是无持久价值的临时促销通知。",
        # Retraction happens after the day summary and cross-dimension
        # digest have both been durably published.
        changed_at=DAY + timedelta(days=1, minutes=10),
    )
    index.catch_up()

    # The already-published daily digest must now be excluded through its
    # digest_uses_day_summary -> summary_uses_source dependency chain.
    digest_payload = store.get_payload(digest_commit.object_id)
    assert not admission_probe.is_admitted(
        digest_commit.object_id,
        ObjectType.SUMMARY.value,
        digest_payload,
    )

    # Cross-dimension digest must recursively apply the same durable source
    # admission to its DAY summary input, rather than re-introducing the noise.
    digest_service = DailyDigestService(store=store, index=index)
    digest_input = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert digest_input.sources == ()

    forged_source = DimensionSummarySource(
        object_id=day_commit.object_id,
        revision=day_commit.revision,
        object_type=ObjectType.SUMMARY.value,
        occurred_at=DAY,
        text=day_payload["content"],
        metadata=day_payload["metadata"],
    )
    forged = digest_input.model_copy(update={"sources": (forged_source,)})
    with pytest.raises(ValueError, match="digest source rejected by source admission policy"):
        digest_service.commit(
            forged,
            content="不得经跨维摘要重新引入已排除的噪声。",
            generated_at=DAY + timedelta(days=1, minutes=1),
        )

    # Canonical source evidence remains intact; only its admission status changes.
    assert store.get_payload(noise_id, revision=1)["value"] == "后来被确认为垃圾的短期促销通知。"


def test_daily_digest_honors_external_source_admission_in_prepare_and_commit(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=_summarize,
    )
    scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)

    # The callback admits Summary containers but rejects every raw
    # Observation. Daily Digest must apply it recursively through the summary
    # source_refs, not only to the directly aggregated summary object.
    rejected = DailyDigestService(
        store=store,
        index=index,
        source_admission=lambda _oid, kind, _payload: kind == ObjectType.SUMMARY.value,
    )
    prepared = rejected.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert prepared.sources == ()

    # A caller cannot bypass the external policy by forging a prepared source.
    day_summary = next(
        payload for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
        if (payload.get("metadata") or {}).get("dimension") == INTERACTION_DIMENSION
        and payload.get("granularity") == "day"
    )
    forged_source = DimensionSummarySource(
        object_id=day_summary["object_id"],
        revision=int(day_summary["revision"]),
        object_type=ObjectType.SUMMARY.value,
        occurred_at=DAY,
        text=str(day_summary.get("content") or ""),
        metadata=dict(day_summary.get("metadata") or {}),
    )
    forged = prepared.model_copy(update={"sources": (forged_source,)})
    with pytest.raises(ValueError, match="digest source rejected by source admission policy"):
        rejected.commit(
            forged,
            content="不得绕过外部来源准入策略。",
            generated_at=CLOSED + timedelta(minutes=1),
        )


def test_daily_digest_rejects_forged_source_dimension_and_time(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=_summarize,
    )
    scheduler.run_due(now=CLOSED, scales=(SummaryScale.DAY,), max_jobs=32)

    digest_service = DailyDigestService(store=store, index=index)
    prepared = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert prepared.sources
    source = prepared.sources[0]

    forged_metadata_source = source.model_copy(update={
        "metadata": {**source.metadata, "dimension": "dim:forged_dimension"},
    })
    forged_metadata = prepared.model_copy(update={
        "sources": (forged_metadata_source, *prepared.sources[1:]),
    })
    with pytest.raises(ValueError, match="digest source does not match its pinned revision"):
        digest_service.commit(
            forged_metadata,
            content="不得把真实来源伪装为其他维度。",
            generated_at=CLOSED + timedelta(minutes=1),
        )

    forged_time_source = source.model_copy(update={
        "occurred_at": source.occurred_at + timedelta(hours=1),
    })
    forged_time = prepared.model_copy(update={
        "sources": (forged_time_source, *prepared.sources[1:]),
    })
    with pytest.raises(ValueError, match="digest source time does not match its pinned revision"):
        digest_service.commit(
            forged_time,
            content="不得伪造来源时间。",
            generated_at=CLOSED + timedelta(minutes=1),
        )



def test_daily_digest_rejects_source_window_changed_after_prepare(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=_summarize,
    )
    scheduler.run_due(
        now=CLOSED,
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=32,
    )

    digest_service = DailyDigestService(store=store, index=index)
    prepared = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    prepared_refs = {(item.object_id, item.revision) for item in prepared.sources}
    assert prepared_refs

    # A late-arriving fact creates another valid same-window DAY summary after
    # the digest input was prepared.
    late_at = DAY + timedelta(hours=15)
    late = Observation(
        object_id="obs_daily_digest_late_dimension",
        subject_id="user_1",
        occurred=TemporalExtent.point(late_at),
        learned_at=late_at,
        recorded_at=late_at,
        created_by="daily-digest-late-arrival-test",
        source_kind="conversation",
        modality="text",
        value="迟到的新维度事实。",
        metadata={"dimension": "dim:late_arrival", "role": "user"},
    )
    store.commit(
        [late],
        OperationRequest(
            operation_name="test.seed.daily_digest_late_arrival",
            expected_world_revision=store.current_world_revision(),
            reason="seed a late same-window fact before digest publication",
            idempotency_key="daily-digest-late-arrival",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    dimension_service = DimensionSummaryService(store=store, index=index)
    late_input = dimension_service.prepare(
        dimension="dim:late_arrival",
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    dimension_service.commit(
        late_input,
        content="迟到维度的日总结。",
        generated_at=DAY + timedelta(days=1, minutes=3),
    )

    with pytest.raises(ValueError, match="daily digest source window changed or is incomplete"):
        digest_service.commit(
            prepared,
            content="不能漏掉新到达维度的跨维日总结。",
            generated_at=DAY + timedelta(days=1, minutes=5),
        )

    assert not any(
        (payload.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
        for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
    )


def test_daily_digest_includes_ai_self_dimension_summaries_without_changing_owner(tmp_path):
    store, index, _ = _seed(tmp_path)

    # Publish the User's own same-day DAY summary first.
    user_summary_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
    )
    user_prepared = user_summary_service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    user_summary = user_summary_service.commit(
        user_prepared,
        content="用户当天围绕智能索引讨论了后续方案。",
        generated_at=CLOSED,
    )
    assert store.get_payload(user_summary.object_id)["subject_id"] == "user_1"

    # Publish an independent DAY summary owned by the AI Self subject.
    ai_source_at = DAY + timedelta(hours=13)
    ai_source = Observation(
        object_id="obs_daily_digest_ai_self",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(ai_source_at),
        learned_at=ai_source_at,
        recorded_at=ai_source_at,
        created_by="daily-digest-ai-self-test",
        source_kind="ai_self_cognition",
        modality="text",
        value="AI 在当天识别并修正了自己的记忆维护策略。",
        metadata={"dimension": "dim:ai_self_test", "role": "assistant"},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed.daily_digest_ai_self",
            expected_world_revision=store.current_world_revision(),
            reason="seed an AI Self dimension source for cross-subject digest",
            idempotency_key="daily-digest-ai-self-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()

    ai_summary_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    ai_prepared = ai_summary_service.prepare(
        dimension="dim:ai_self_test",
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert [item.object_id for item in ai_prepared.sources] == [ai_source.object_id]
    ai_summary = ai_summary_service.commit(
        ai_prepared,
        content="AI Self 当天形成了一项记忆维护改进。",
        generated_at=CLOSED,
    )
    ai_payload = store.get_payload(ai_summary.object_id)
    assert ai_payload["subject_id"] == AI_SELF_SUBJECT_ID

    digest_service = DailyDigestService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
    )
    prepared = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    source_subjects = {
        store.get_payload(source.object_id, revision=source.revision)["subject_id"]
        for source in prepared.sources
    }
    assert "user_1" in source_subjects
    assert AI_SELF_SUBJECT_ID in source_subjects
    assert any(item.object_id == ai_summary.object_id for item in prepared.sources)

    committed = digest_service.commit(
        prepared,
        content="跨维摘要同时覆盖用户事实与 AI Self 维护进展。",
        generated_at=CLOSED + timedelta(minutes=1),
    )
    digest_payload = store.get_payload(committed.object_id)
    assert digest_payload["subject_id"] == "user_1"
    assert any(
        ref["object_id"] == ai_summary.object_id
        and ref["revision"] == ai_summary.revision
        for ref in digest_payload["source_refs"]
    )



def test_scheduler_builds_ai_self_dimension_summary_and_includes_it_in_digest(tmp_path):
    store, index, _ = _seed(tmp_path)

    def summarize_current_sources(prepared):
        return (
            " ".join(source.text for source in prepared.sources)
            + f" {prepared.granularity}:{prepared.dimension}:{len(prepared.sources)} sources"
        )
    ai_source_at = DAY + timedelta(hours=14)
    ai_source = Observation(
        object_id="obs_scheduler_ai_self_dimension",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(ai_source_at),
        learned_at=ai_source_at,
        recorded_at=ai_source_at,
        created_by="daily-summary-platform-observation",
        source_kind="platform_observed_ai_self_maintenance",
        modality="text",
        value="AI 主动识别了召回遗漏，并改进了记忆索引策略。",
        metadata={"dimension": "dim:ai_self_maintenance", "role": "assistant"},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed.scheduler_ai_self_dimension",
            expected_world_revision=store.current_world_revision(),
            reason="seed AI Self dimension for the production multi-subject summary scheduler",
            idempotency_key="scheduler-ai-self-dimension-source",
            source_class=SourceClass.PLATFORM,
        ),
    )
    source_record = store.object_revision_record(ai_source.object_id, revision=1)
    assert source_record["source_class"] == SourceClass.PLATFORM.value
    index.catch_up()

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        summary_handler=summarize_current_sources,
    )
    result = scheduler.run_due(
        now=CLOSED,
        scales=(SummaryScale.DAY,),
        max_jobs=64,
    )

    ai_dimension_summaries = [
        payload
        for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if (payload.get("metadata") or {}).get("dimension")
        == "dim:ai_self_maintenance"
        and payload.get("granularity") == "day"
    ]
    assert len(ai_dimension_summaries) == 1
    ai_summary = ai_dimension_summaries[0]
    assert ai_summary["subject_id"] == AI_SELF_SUBJECT_ID
    assert any(
        ref["object_id"] == ai_source.object_id and ref["revision"] == 1
        for ref in ai_summary["source_refs"]
    )
    assert any(
        commit.object_id == ai_summary["object_id"]
        for commit in result.commits
    )

    daily_digests = [
        payload
        for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
        if (payload.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
    assert len(daily_digests) == 1
    digest = daily_digests[0]
    assert any(
        ref["object_id"] == ai_summary["object_id"]
        and ref["revision"] == ai_summary["revision"]
        for ref in digest["source_refs"]
    )

    ai_wakes = [
        payload
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        and any(
            ref.get("object_id") == ai_summary["object_id"]
            and int(ref.get("revision") or 0) == ai_summary["revision"]
            for ref in payload.get("evidence_refs", [])
        )
    ]
    assert len(ai_wakes) == 1
    assert ai_wakes[0]["dedupe_key"] == (
        f"c14:cognitive-derivation:{ai_summary['object_id']}:{ai_summary['revision']}"
    )

    first_lineage = ai_wakes[0]["metadata"]["derived_lineage"]
    assert first_lineage["classification"] == "REALITY"
    assert first_lineage["grounding_leaf_refs"] == [
        ObjectRef(object_id=ai_source.object_id, revision=1).model_dump(mode="json")
    ]

    # A process restart must recover the AI-self owner's C14 opportunity without
    # attaching it to the user's Wake bus or publishing another summary/digest.
    wake_state_before_restart = {
        (payload["subject_id"], payload["object_id"]): (
            payload["revision"],
            payload["hit_count"],
            tuple((payload.get("metadata") or {}).get("signal_ids") or ()),
        )
        for owner in ("user_1", AI_SELF_SUBJECT_ID)
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=owner,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    }
    assert (AI_SELF_SUBJECT_ID, ai_wakes[0]["object_id"]) in wake_state_before_restart
    assert not any(
        ref.get("object_id") == ai_summary["object_id"]
        and int(ref.get("revision") or 0) == ai_summary["revision"]
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id="user_1",
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        for ref in payload.get("evidence_refs", [])
    )
    reopened = SQLiteWorldStore(tmp_path / "world.db")
    reopened_index = WorldSearchIndex(tmp_path / "world.db", store=reopened)
    reopened_index.rebuild()
    reopened_scheduler = MultiScaleSummaryScheduler(
        store=reopened,
        index=reopened_index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        summary_handler=summarize_current_sources,
    )
    recovered = reopened_scheduler.run_due(
        now=CLOSED + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        max_jobs=64,
    )
    assert recovered.commits == ()
    reopened_ai_summary = reopened.get_payload(ai_summary["object_id"])
    assert reopened_ai_summary["subject_id"] == AI_SELF_SUBJECT_ID
    assert reopened_ai_summary["revision"] == ai_summary["revision"]
    wake_state_after_restart = {
        (payload["subject_id"], payload["object_id"]): (
            payload["revision"],
            payload["hit_count"],
            tuple((payload.get("metadata") or {}).get("signal_ids") or ()),
        )
        for owner in ("user_1", AI_SELF_SUBJECT_ID)
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=owner,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    }
    assert wake_state_after_restart == wake_state_before_restart
    reopened_ai_wakes = [
        payload
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        and any(
            ref.get("object_id") == ai_summary["object_id"]
            and int(ref.get("revision") or 0) == ai_summary["revision"]
            for ref in payload.get("evidence_refs", [])
        )
    ]
    assert len(reopened_ai_wakes) == 1
    first_ai_wake_ref = reopened_ai_wakes[0]["object_id"]

    # A second platform-grounded AI-self fact is learned after the daily
    # summary/digest are already CURRENT, but belongs to the same old day.
    late_ai_at = CLOSED + timedelta(minutes=10)
    late_ai_source = Observation(
        object_id="obs_scheduler_ai_self_dimension_backfilled",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(DAY + timedelta(hours=12)),
        learned_at=late_ai_at,
        recorded_at=late_ai_at,
        created_by="daily-summary-platform-backfill",
        source_kind="platform_observed_ai_self_maintenance",
        modality="text",
        value="平台随后确认 AI 又修复了一项跨会话记忆恢复遗漏。",
        metadata={"dimension": "dim:ai_self_maintenance", "role": "assistant", "backfill": True},
    )
    reopened.commit(
        [late_ai_source],
        OperationRequest(
            operation_name="test.backfill.scheduler_ai_self_dimension",
            expected_world_revision=reopened.current_world_revision(),
            reason="append a late platform-grounded AI Self fact to the already summarized day",
            idempotency_key="scheduler-ai-self-dimension-backfill",
            source_class=SourceClass.PLATFORM,
        ),
    )
    reopened_index.catch_up()

    second_pass = reopened_scheduler.run_due(
        now=late_ai_at + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        max_jobs=64,
    )
    assert any(commit.object_id == ai_summary["object_id"] for commit in second_pass.commits)
    current_ai_summary = reopened.get_payload(ai_summary["object_id"])
    original_ai_summary = reopened.get_payload(ai_summary["object_id"], revision=1)
    stale_ai_summary = reopened.get_payload(ai_summary["object_id"], revision=2)
    assert original_ai_summary["summary_status"] == "current"
    assert {
        (ref["object_id"], ref["revision"])
        for ref in original_ai_summary["source_refs"]
    } == {(ai_source.object_id, 1)}
    assert stale_ai_summary["summary_status"] == "stale"
    assert current_ai_summary["subject_id"] == AI_SELF_SUBJECT_ID
    assert current_ai_summary["revision"] == 3
    assert current_ai_summary["summary_status"] == "current"
    assert {
        (ref["object_id"], ref["revision"])
        for ref in current_ai_summary["source_refs"]
    } == {
        (ai_source.object_id, 1),
        (late_ai_source.object_id, 1),
    }

    current_digest = reopened.get_payload(digest["object_id"])
    stale_digest = reopened.get_payload(digest["object_id"], revision=2)
    assert reopened.get_payload(digest["object_id"], revision=1)["summary_status"] == "current"
    assert stale_digest["summary_status"] == "stale"
    assert current_digest["revision"] == 3
    assert current_digest["summary_status"] == "current"
    assert (ai_summary["object_id"], 3) in {
        (ref["object_id"], ref["revision"])
        for ref in current_digest["source_refs"]
    }
    assert (ai_summary["object_id"], 1) not in {
        (ref["object_id"], ref["revision"])
        for ref in current_digest["source_refs"]
    }

    current_ai_wakes = [
        payload
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        and any(
            ref.get("object_id") == ai_summary["object_id"]
            and int(ref.get("revision") or 0) == 3
            for ref in payload.get("evidence_refs", [])
        )
    ]
    assert len(current_ai_wakes) == 1
    assert current_ai_wakes[0]["object_id"] != first_ai_wake_ref
    assert current_ai_wakes[0]["dedupe_key"] == (
        f"c14:cognitive-derivation:{ai_summary['object_id']}:3"
    )
    second_lineage = current_ai_wakes[0]["metadata"]["derived_lineage"]
    assert second_lineage["classification"] == "REALITY"
    assert {
        (ref["object_id"], ref["revision"])
        for ref in second_lineage["grounding_leaf_refs"]
    } == {
        (ai_source.object_id, 1),
        (late_ai_source.object_id, 1),
    }
    assert not any(
        ref.get("object_id") == ai_summary["object_id"]
        and int(ref.get("revision") or 0) == 2
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        for ref in payload.get("evidence_refs", [])
    )
    assert not any(
        ref.get("object_id") == ai_summary["object_id"]
        and int(ref.get("revision") or 0) == 2
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id="user_1",
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
        for ref in payload.get("evidence_refs", [])
    )

    # Another process restart/reconcile is a no-op for both AI-self summary
    # revisions: no new digest revision, C14 Wake, merge hit or signal identity.
    wake_states_before_second_restart = {
        (payload["subject_id"], payload["object_id"]): (
            payload["revision"],
            payload["hit_count"],
            tuple((payload.get("metadata") or {}).get("signal_ids") or ()),
        )
        for owner in ("user_1", AI_SELF_SUBJECT_ID)
        for payload in reopened.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=owner,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    }
    final_store = SQLiteWorldStore(tmp_path / "world.db")
    final_index = WorldSearchIndex(tmp_path / "world.db", store=final_store)
    final_index.rebuild()
    final_scheduler = MultiScaleSummaryScheduler(
        store=final_store,
        index=final_index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        summary_handler=summarize_current_sources,
    )
    final_pass = final_scheduler.run_due(
        now=late_ai_at + timedelta(minutes=15),
        scales=(SummaryScale.DAY,),
        max_jobs=64,
    )
    assert final_pass.commits == ()
    assert final_store.get_payload(ai_summary["object_id"])["revision"] == 3
    assert final_store.get_payload(digest["object_id"])["revision"] == 3
    wake_states_after_second_restart = {
        (payload["subject_id"], payload["object_id"]): (
            payload["revision"],
            payload["hit_count"],
            tuple((payload.get("metadata") or {}).get("signal_ids") or ()),
        )
        for owner in ("user_1", AI_SELF_SUBJECT_ID)
        for payload in final_store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id=owner,
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    }
    assert wake_states_after_second_restart == wake_states_before_second_restart

    # A genuinely new user chat process must retrieve the rebuilt AI-self
    # dimension through the CURRENT cross-dimension digest, not stale history.
    chat_observations = []
    inspected_summary_content = {}

    def next_user_chat(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "AI 主动识别了召回遗漏 跨会话记忆恢复",
                            "limit": 50,
                        },
                    ),
                )
            )
        if len(history) == 1:
            search = history[-1]
            assert search.name == "search_world"
            assert search.ok is True
            retrieved = {
                (item["object_id"], item["revision"])
                for item in search.data
            }
            assert (ai_summary["object_id"], 3) in retrieved
            assert (digest["object_id"], 3) in retrieved
            assert (ai_summary["object_id"], 1) not in retrieved
            assert (ai_summary["object_id"], 2) not in retrieved
            assert (digest["object_id"], 1) not in retrieved
            assert (digest["object_id"], 2) not in retrieved
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": ai_summary["object_id"],
                            "revision": 3,
                        },
                    ),
                )
            )
        if len(history) == 2:
            summary_read = history[-1]
            assert summary_read.name == "inspect_world_object"
            assert summary_read.ok is True
            summary_payload = summary_read.data
            assert summary_payload["object_id"] == ai_summary["object_id"]
            assert summary_payload["revision"] == 3
            assert summary_payload["subject_id"] == AI_SELF_SUBJECT_ID
            assert summary_payload["summary_status"] == "current"
            assert "AI 主动识别了召回遗漏" in summary_payload["content"]
            assert "平台随后确认 AI 又修复了一项跨会话记忆恢复遗漏" in summary_payload["content"]
            assert {
                (ref["object_id"], ref["revision"])
                for ref in summary_payload["source_refs"]
            } == {
                (ai_source.object_id, 1),
                (late_ai_source.object_id, 1),
            }
            inspected_summary_content["content"] = summary_payload["content"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": digest["object_id"],
                            "revision": 3,
                        },
                    ),
                )
            )
        assert len(history) == 3
        digest_read = history[-1]
        assert digest_read.name == "inspect_world_object"
        assert digest_read.ok is True
        digest_payload = digest_read.data
        assert digest_payload["object_id"] == digest["object_id"]
        assert digest_payload["revision"] == 3
        assert digest_payload["subject_id"] == "user_1"
        assert digest_payload["summary_status"] == "current"
        assert "AI 主动识别了召回遗漏" in digest_payload["content"]
        assert "平台随后确认 AI 又修复了一项跨会话记忆恢复遗漏" in digest_payload["content"]
        assert (ai_summary["object_id"], 3) in {
            (ref["object_id"], ref["revision"])
            for ref in digest_payload["source_refs"]
        }
        chat_observations.append(
            {
                "summary_content": inspected_summary_content["content"],
                "digest_content": digest_payload["content"],
            }
        )
        return ModelDirective(response="新聊天已核对当前 AI Self Summary 与用户侧 Digest 的实际内容和来源。")

    next_chat_runtime = FusedTurnRuntime(
        store=final_store,
        index=final_index,
        model_handler=next_user_chat,
        subject_id="user_1",
    )
    next_chat = next_chat_runtime.run_turn(
        session_id="after-ai-self-summary-rebuild",
        turn_index=1,
        user_input="最近 AI 自身的记忆维护有哪些已验证进展？",
        current_topic="AI Self memory maintenance",
        occurred_at=late_ai_at + timedelta(minutes=20),
    )
    assert next_chat.runtime is not None
    assert next_chat.runtime.response == "新聊天已核对当前 AI Self Summary 与用户侧 Digest 的实际内容和来源。"
    assert len(chat_observations) == 1
    assert "平台随后确认 AI 又修复了一项跨会话记忆恢复遗漏" in chat_observations[0]["summary_content"]
    assert "平台随后确认 AI 又修复了一项跨会话记忆恢复遗漏" in chat_observations[0]["digest_content"]


def test_scheduler_marks_daily_digest_stale_when_all_source_lineage_is_retracted(tmp_path):
    store, index, _ = _seed(tmp_path, turns=())
    noise_at = DAY + timedelta(hours=12)
    noise = Observation(
        object_id="obs_daily_digest_all_sources_retracted",
        subject_id="user_1",
        occurred=TemporalExtent.point(noise_at),
        learned_at=noise_at,
        recorded_at=noise_at,
        created_by="daily-digest-stale-test",
        source_kind="conversation",
        modality="text",
        value="唯一需要总结、后来被确认垃圾的来源。",
        metadata={"dimension": "dim:daily_digest_stale_test", "role": "user"},
    )
    store.commit(
        [noise],
        OperationRequest(
            operation_name="test.seed.daily_digest_stale_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed only source for stale digest lifecycle test",
            idempotency_key="daily-digest-stale-source",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    dimension_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
    )
    day_input = dimension_service.prepare(
        dimension="dim:daily_digest_stale_test",
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    day_summary = dimension_service.commit(
        day_input,
        content="旧日摘要：唯一来源仍待复核。",
        generated_at=CLOSED,
    )
    digest_service = DailyDigestService(store=store, index=index)
    digest_input = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert any(item.object_id == day_summary.object_id for item in digest_input.sources)
    digest = digest_service.commit(
        digest_input,
        content="旧跨维摘要：当天存在一项待复核来源。",
        generated_at=CLOSED + timedelta(minutes=1),
    )
    old_digest = store.get_payload(digest.object_id)
    assert old_digest["summary_status"] == "current"

    # Prove all three objects are searchable before the garbage decision.
    raw_before = index.recall_candidates(
        "唯一需要总结",
        subject="user_1",
        dimension="dim:daily_digest_stale_test",
        object_types=("observation",),
        limit=20,
    )
    summary_before = index.recall_candidates(
        "待复核",
        subject="user_1",
        dimension="dim:daily_digest_stale_test",
        object_types=("summary",),
        limit=20,
    )
    digest_before = index.recall_candidates(
        "待复核",
        subject="user_1",
        dimension=DIGEST_DIMENSION,
        object_types=("summary",),
        limit=20,
    )
    assert noise.object_id in {hit.object_id for hit in raw_before.hits}
    assert day_summary.object_id in {hit.object_id for hit in summary_before.hits}
    assert digest.object_id in {hit.object_id for hit in digest_before.hits}

    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="唯一来源记录了一项无持久价值的短期内容。",
            evidence_refs=(ObjectRef(object_id=noise.object_id, revision=1),),
            confidence=1.0,
            dimension="dim:daily_digest_stale_test",
        ),
        learned_at=noise_at + timedelta(minutes=1),
    )
    GarbageRetractionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).retract(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_ref=ObjectRef(object_id=noise.object_id, revision=1),
        reason="独立复核确认唯一来源属于垃圾信息。",
        changed_at=CLOSED + timedelta(minutes=2),
    )
    index.catch_up()

    # Before the summary scheduler catches up, durable admission must already
    # hide both the raw source and every derived Summary/Digest from chat reads.
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    raw_source = store.get_payload(noise.object_id, revision=1)
    single_summary = store.get_payload(day_summary.object_id)
    current_digest = store.get_payload(digest.object_id)
    assert not admission.is_admitted(noise.object_id, ObjectType.OBSERVATION.value, raw_source)
    assert not admission.is_admitted(day_summary.object_id, ObjectType.SUMMARY.value, single_summary)
    assert not admission.is_admitted(digest.object_id, ObjectType.SUMMARY.value, current_digest)
    projection = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).project(
        dimensions=[
            "dim:daily_digest_stale_test",
            DIGEST_DIMENSION,
        ],
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        object_types=("observation", "summary"),
    )
    assert all(slice_.items == () for slice_ in projection.slices)

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "唯一需要总结", "limit": 20},
                    ),
                )
            )
        if len(history) == 1:
            raw_search = history[-1]
            assert raw_search.ok is True
            assert noise.object_id not in {
                item["object_id"] for item in raw_search.data
            }
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "待复核", "limit": 20},
                    ),
                )
            )
        derived_search = history[-1]
        assert derived_search.ok is True
        assert day_summary.object_id not in {
            item["object_id"] for item in derived_search.data
        }
        assert digest.object_id not in {
            item["object_id"] for item in derived_search.data
        }
        return ModelDirective(response="撤回后的当前搜索视图未返回垃圾来源或其派生摘要。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    chat = runtime.run_turn(
        session_id="daily-digest-garbage-invalidation-search",
        turn_index=1,
        user_input="查找刚才那条短期信息。",
        current_topic=None,
        occurred_at=CLOSED + timedelta(minutes=3),
    )
    assert chat.runtime.response == "撤回后的当前搜索视图未返回垃圾来源或其派生摘要。"

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        summary_handler=_summarize,
    )
    result = scheduler.run_due(
        now=CLOSED + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        max_jobs=32,
    )

    latest_summary = store.get_payload(day_summary.object_id)
    latest_digest = store.get_payload(digest.object_id)
    assert int(latest_summary["revision"]) == day_summary.revision + 1
    assert latest_summary["summary_status"] == "stale"
    assert int(latest_digest["revision"]) == digest.revision + 1
    assert latest_digest["summary_status"] == "stale"
    assert latest_digest["metadata"]["stale_due_to_incomplete_source_window"] is True
    assert latest_digest["metadata"]["stale_reason"] == (
        "daily digest source window has no current admissible summaries"
    )
    assert store.get_payload(noise.object_id, revision=1)["value"] == (
        "唯一需要总结、后来被确认垃圾的来源。"
    )
    assert any(job.dimension == DIGEST_DIMENSION for job in result.attempted_jobs)


def test_daily_digest_commit_rejects_empty_source_window(tmp_path):
    store, index, _ = _seed(tmp_path, turns=())
    digest_service = DailyDigestService(store=store, index=index)
    prepared = digest_service.prepare(
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert prepared.sources == ()
    with pytest.raises(
        ValueError,
        match="cannot publish a daily digest without admissible dimension summaries",
    ):
        digest_service.commit(
            prepared,
            content="空来源不得产生长期跨维记忆。",
            generated_at=CLOSED,
        )
    assert not any(
        (payload.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
        for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
    )



def test_late_arriving_observation_rebuilds_day_summary_and_daily_digest(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        summary_handler=lambda prepared: (
            " ".join(source.text for source in prepared.sources)
            + f" {prepared.granularity}:{prepared.dimension}:{len(prepared.sources)} sources"
        ),
    )

    initial_run = scheduler.run_due(
        now=CLOSED,
        scales=(SummaryScale.DAY,),
        max_jobs=32,
    )
    assert any(_is_digest(store, commit.object_id) for commit in initial_run.commits)

    day_summaries = [
        payload for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
        if (payload.get("metadata") or {}).get("dimension") == INTERACTION_DIMENSION
        and payload.get("granularity") == "day"
    ]
    assert len(day_summaries) == 1
    original_day = day_summaries[0]

    digests = [
        payload for payload in store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
        if (payload.get("metadata") or {}).get("dimension") == DIGEST_DIMENSION
    ]
    assert len(digests) == 1
    original_digest = digests[0]
    assert original_digest["summary_status"] == "current"
    original_digest_refs = {
        (ref["object_id"], ref["revision"])
        for ref in original_digest["source_refs"]
    }
    assert (original_day["object_id"], original_day["revision"]) in original_digest_refs

    # This fact belongs to the already summarized day, but is learned after
    # both the day summary and its cross-dimension digest were published.
    learned_late_at = CLOSED + timedelta(minutes=2)
    late_ingest = RealityIngestService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    late_source = SourceAdapterSpec(
        adapter_id="external.backfill.v1",
        source_kind="external_backfill",
        dimension=INTERACTION_DIMENSION,
        source_class=SourceClass.USER,
        default_modality="text",
    )
    late_receipt = late_ingest.ingest_record(
        late_source,
        RealityRecord(
            external_record_id="daily-digest-backfill-001",
            occurred_at=DAY + timedelta(hours=6),
            received_at=learned_late_at,
            value="补录的历史事实：当天早些时候关于 indexing 还有另一项重要进展。",
            modality="text",
            source_locator="external://backfill/daily-digest-001",
            provenance={"provider": "test-backfill-feed", "backfill": True},
        ),
    )
    late_observation = store.get_payload(late_receipt.observation_id)
    assert datetime.fromisoformat(late_observation["occurred"]["start"]) == (
        DAY + timedelta(hours=6)
    )
    assert datetime.fromisoformat(late_observation["learned_at"]) == learned_late_at
    assert late_receipt.reused_existing is False
    assert late_observation["metadata"]["adapter_id"] == "external.backfill.v1"
    assert late_observation["metadata"]["provenance"]["backfill"] is True

    projection_service = AllDimensionsProjectionService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    before_knowledge_projection = projection_service.project(
        dimensions=[INTERACTION_DIMENSION],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("observation",),
        as_of=learned_late_at - timedelta(microseconds=1),
    )
    before_knowledge_ids = {
        item.object_id
        for slice_ in before_knowledge_projection.slices
        for item in slice_.items
    }
    assert late_receipt.observation_id not in before_knowledge_ids
    assert before_knowledge_projection.world_revision < late_receipt.world_revision

    late_projection = projection_service.project(
        dimensions=[INTERACTION_DIMENSION],
        window_start=DAY,
        window_end=DAY + timedelta(days=1),
        object_types=("observation",),
        as_of=learned_late_at,
    )
    projected_ids = {
        item.object_id
        for slice_ in late_projection.slices
        for item in slice_.items
    }
    assert late_receipt.observation_id in projected_ids
    assert late_projection.world_revision == late_receipt.world_revision

    cognition = AIWorldCognitionService(store=store, index=index)
    self_claim = cognition.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement="我在处理历史记忆时会先核对来源时点。",
            evidence_refs=(ObjectRef(object_id=late_receipt.observation_id, revision=1),),
            confidence=0.82,
            scope_key="memory.backfill.verification",
            tags=("core_context",),
        ),
        learned_at=learned_late_at + timedelta(minutes=1),
    )
    user_claim = cognition.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户要求历史补录不得污染过去的知识截面。",
            evidence_refs=(ObjectRef(object_id=late_receipt.observation_id, revision=1),),
            confidence=0.86,
            scope_key="memory.backfill.preference",
            tags=("core_context",),
        ),
        learned_at=learned_late_at + timedelta(minutes=1),
    )

    # Simulate a process restart after ingestion: reconstruct the search index
    # and scheduler solely from durable WorldStore + SQLite index state.
    restarted_store = SQLiteWorldStore(tmp_path / "world.db")
    restarted_index = WorldSearchIndex(tmp_path / "world.db", store=restarted_store)
    restarted_index.rebuild()
    restarted_scheduler = MultiScaleSummaryScheduler(
        store=restarted_store,
        index=restarted_index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        summary_handler=lambda prepared: (
            " ".join(source.text for source in prepared.sources)
            + f" {prepared.granularity}:{prepared.dimension}:{len(prepared.sources)} sources"
        ),
    )
    rebuilt_run = restarted_scheduler.run_due(
        now=learned_late_at + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        max_jobs=32,
    )
    # Continue the lifecycle against the freshly reopened durable instances.
    store = restarted_store
    index = restarted_index

    current_day = store.get_payload(original_day["object_id"])
    current_digest = store.get_payload(original_digest["object_id"])
    stale_day = store.get_payload(original_day["object_id"], revision=2)
    stale_digest = store.get_payload(original_digest["object_id"], revision=2)

    assert stale_day["summary_status"] == "stale"
    assert current_day["revision"] == 3
    assert current_day["summary_status"] == "current"
    current_day_refs = {
        (ref["object_id"], ref["revision"])
        for ref in current_day["source_refs"]
    }
    assert (late_receipt.observation_id, 1) in current_day_refs
    assert (original_day["object_id"], 3) in {
        (ref["object_id"], ref["revision"])
        for ref in current_digest["source_refs"]
    }

    assert stale_digest["summary_status"] == "stale"
    assert current_digest["revision"] == 3
    assert current_digest["summary_status"] == "current"
    current_digest_refs = {
        (ref["object_id"], ref["revision"])
        for ref in current_digest["source_refs"]
    }
    assert (original_day["object_id"], 3) in current_digest_refs
    assert (original_day["object_id"], 1) not in current_digest_refs
    assert current_digest["source_world_revision"] >= late_receipt.world_revision
    assert any(
        _is_digest(store, commit.object_id) and commit.revision == 3
        for commit in rebuilt_run.commits
    )

    # Forward history remains queryable: the old digest still points to the old
    # day-summary revision, while the CURRENT digest points only to its rebuilt
    # source revision.
    assert {
        (ref["object_id"], ref["revision"])
        for ref in stale_digest["source_refs"]
    } == original_digest_refs

    derivation_wakes = [
        payload
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id="user_1",
        )
        if payload.get("wake_source") == WakeSource.COGNITIVE_DERIVATION.value
    ]
    rebuilt_summary_wakes = [
        wake
        for wake in derivation_wakes
        if (original_day["object_id"], 3) in {
            (ref["object_id"], ref["revision"])
            for ref in wake.get("evidence_refs", [])
        }
    ]
    assert len(rebuilt_summary_wakes) == 1
    assert rebuilt_summary_wakes[0]["dedupe_key"] == (
        f"c14:cognitive-derivation:{original_day['object_id']}:3"
    )


    # Execute the C14 opportunity created by the real rebuilt Summary revision.
    # The same Wake maintains both AI Self and User Understanding dimensions.
    self_revision_text = "我会先校验历史事实的发生时点与获知时点。"
    user_revision_text = "用户重视历史知识截面的准确性与来源可追溯性。"
    snapshots = []

    def lifecycle_model(snapshot):
        snapshots.append(snapshot)
        if snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value:
            assert snapshot.cockpit["task_context"]["cognitive_derivation"]["summary_ref"] == {
                "object_id": original_day["object_id"],
                "revision": 3,
            }
            history = snapshot.capability_history
            if len(history) == 0:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="revise_claim",
                            arguments={
                                "target_ref": {
                                    "object_id": self_claim.claim.claim_id,
                                    "revision": 1,
                                },
                                "reason": "晚到事实揭示需要持续校准 AI Self 的历史知识边界。",
                                "evidence_refs": [
                                    {
                                        "object_id": late_receipt.observation_id,
                                        "revision": 1,
                                    }
                                ],
                                "replacement_content": self_revision_text,
                                "confidence": 0.94,
                            },
                        ),
                    )
                )
            if len(history) == 1:
                assert history[-1].ok is True
                assert history[-1].data["new_revision"] == 2
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="revise_claim",
                            arguments={
                                "target_ref": {
                                    "object_id": user_claim.claim.claim_id,
                                    "revision": 1,
                                },
                                "reason": "晚到事实强化了用户对历史事实可追溯性的要求。",
                                "evidence_refs": [
                                    {
                                        "object_id": late_receipt.observation_id,
                                        "revision": 1,
                                    }
                                ],
                                "replacement_content": user_revision_text,
                                "confidence": 0.95,
                            },
                        ),
                    )
                )
            assert len(history) == 2
            assert history[-1].ok is True
            assert history[-1].data["new_revision"] == 2
            return ModelDirective(silence=True)

        # The first ordinary turn after maintenance must read both current
        # cognition dimensions before it searches the rebuilt memory views.
        self_items = snapshot.cockpit["ai_identity"][AIWorldDomain.SELF.value]
        user_items = snapshot.cockpit["ai_identity"][AIWorldDomain.USER_UNDERSTANDING.value]
        current_self = next(item for item in self_items if item["object_id"] == self_claim.claim.claim_id)
        current_user = next(item for item in user_items if item["object_id"] == user_claim.claim.claim_id)
        assert self_claim.claim.claim_id not in {
            item["object_id"] for item in user_items
        }
        assert user_claim.claim.claim_id not in {
            item["object_id"] for item in self_items
        }
        assert (current_self["revision"], current_self["subject_id"], current_self["dimension"], current_self["statement"]) == (
            2, AI_SELF_SUBJECT_ID, "dim:ai_self", self_revision_text
        )
        assert (current_user["revision"], current_user["subject_id"], current_user["dimension"], current_user["statement"]) == (
            2, "user_1", "dim:ai_user_understanding", user_revision_text
        )
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "indexing",
                            "limit": 50,
                        },
                    ),
                )
            )
        search = snapshot.capability_history[-1]
        assert search.ok is True
        retrieved = {
            (item["object_id"], item["revision"])
            for item in search.data
        }
        assert (late_receipt.observation_id, 1) in retrieved
        assert (original_day["object_id"], 3) in retrieved
        assert (original_digest["object_id"], 3) in retrieved
        assert (original_day["object_id"], 1) not in retrieved
        assert (original_day["object_id"], 2) not in retrieved
        assert (original_digest["object_id"], 1) not in retrieved
        assert (original_digest["object_id"], 2) not in retrieved
        return ModelDirective(response="当前回合已读取补录事实、新总结及更新后的 AI Self/User 认知。")

    chat_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lifecycle_model,
    )
    c14_wake = rebuilt_summary_wakes[0]
    wake_result = chat_runtime.run_wake(
        wake_ref=ObjectRef(
            object_id=c14_wake["object_id"],
            revision=c14_wake["revision"],
        ),
        now=learned_late_at + timedelta(minutes=7),
    )
    assert wake_result.runtime is not None and wake_result.runtime.silenced is True
    self_latest = store.get_payload(self_claim.claim.claim_id)
    user_latest = store.get_payload(user_claim.claim.claim_id)
    assert (self_latest["revision"], self_latest["subject_id"], self_latest["metadata"]["dimension"], self_latest["content"]) == (
        2, AI_SELF_SUBJECT_ID, "dim:ai_self", self_revision_text
    )
    assert (user_latest["revision"], user_latest["subject_id"], user_latest["metadata"]["dimension"], user_latest["content"]) == (
        2, "user_1", "dim:ai_user_understanding", user_revision_text
    )

    # Reopen the durable World again after both cognition revisions have
    # committed. The next chat must not depend on the C14 process' in-memory
    # Store, index, or cached cockpit state.
    chat_store = SQLiteWorldStore(tmp_path / "world.db")
    chat_index = WorldSearchIndex(tmp_path / "world.db", store=chat_store)
    chat_index.rebuild()
    persisted_self = chat_store.get_payload(self_claim.claim.claim_id)
    persisted_user = chat_store.get_payload(user_claim.claim.claim_id)
    assert (persisted_self["revision"], persisted_self["subject_id"], persisted_self["content"]) == (
        2, AI_SELF_SUBJECT_ID, self_revision_text
    )
    assert (persisted_user["revision"], persisted_user["subject_id"], persisted_user["content"]) == (
        2, "user_1", user_revision_text
    )
    for persisted_claim in (persisted_self, persisted_user):
        support_refs = persisted_claim["support_evidence_set_refs"]
        assert len(support_refs) == 1
        revision_evidence = chat_store.get_payload(
            support_refs[0]["object_id"],
            revision=support_refs[0]["revision"],
        )
        assert {
            (ref["object_id"], ref["revision"])
            for ref in revision_evidence["member_refs"]
        } == {(late_receipt.observation_id, 1)}
        assert persisted_claim["metadata"]["revision_evidence_set_ref"] == support_refs[0]
    store = chat_store
    index = chat_index
    chat_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lifecycle_model,
    )

    # A new chat session reads the updated cognition and rebuilt summaries.
    chat_result = chat_runtime.run_turn(
        session_id="daily-digest-late-arrival-followup",
        turn_index=1,
        user_input="刚补录的那项历史进展，以及更新后的日总结是什么？",
        current_topic="历史进展与日总结",
        occurred_at=learned_late_at + timedelta(minutes=10),
    )
    assert len(chat_result.runtime.capability_history) == 1
    assert chat_result.runtime.response == "当前回合已读取补录事实、新总结及更新后的 AI Self/User 认知。"
    assert len(snapshots) == 5

    # A second fresh scheduler/index process must recognize the completed
    # historical window as unchanged, without publishing duplicate revisions
    # or scheduling another C14 wake for the same Summary revision.
    wake_ids_before_retry = {
        payload["object_id"]
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id="user_1",
        )
    }
    retry_store = SQLiteWorldStore(tmp_path / "world.db")
    retry_index = WorldSearchIndex(tmp_path / "world.db", store=retry_store)
    retry_index.rebuild()
    retry_scheduler = MultiScaleSummaryScheduler(
        store=retry_store,
        index=retry_index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        summary_handler=lambda prepared: (
            " ".join(source.text for source in prepared.sources)
            + f" {prepared.granularity}:{prepared.dimension}:{len(prepared.sources)} sources"
        ),
    )
    retry_run = retry_scheduler.run_due(
        now=learned_late_at + timedelta(minutes=15),
        scales=(SummaryScale.DAY,),
        max_jobs=32,
    )
    assert retry_run.commits == ()
    assert original_day["revision"] == 1
    assert store.get_payload(original_day["object_id"])["revision"] == 3
    assert store.get_payload(original_digest["object_id"])["revision"] == 3
    wake_ids_after_retry = {
        payload["object_id"]
        for payload in store.list_payloads(
            object_type=ObjectType.WAKE,
            subject_id="user_1",
        )
    }
    assert wake_ids_after_retry == wake_ids_before_retry

    # The chat runtime must honor the knowledge cutoff even after the late
    # Observation and its rebuilt Summary/Digest are already durable in World.
    # A historical turn before learned_at must not see any of those future-known
    # objects merely because their occurred_at belongs to this old day.
    historical_chat_calls = []

    def historical_chat_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "indexing",
                            "limit": 50,
                        },
                    ),
                )
            )
        search = snapshot.capability_history[-1]
        assert search.name == "search_world"
        assert search.ok is True
        found = {
            (item["object_id"], item["revision"])
            for item in search.data
        }
        assert (late_receipt.observation_id, 1) not in found
        # Positive control: the same query must still retrieve at least one
        # source already known before the backfill, proving the negative
        # assertions are cutoff filtering rather than a vacuous empty search.
        original_source_ids = {
            ref["object_id"] for ref in original_day["source_refs"]
        }
        assert original_source_ids & {object_id for object_id, _revision in found}
        # The previously published revisions were already known at this cutoff;
        # the STALE transition and rebuilt CURRENT revisions were learned later.
        assert (original_day["object_id"], 1) in found
        assert (original_digest["object_id"], 1) in found
        assert (original_day["object_id"], 2) not in found
        assert (original_digest["object_id"], 2) not in found
        assert (original_day["object_id"], 3) not in found
        assert (original_digest["object_id"], 3) not in found
        historical_chat_calls.append(found)
        return ModelDirective(response="该历史时点尚不知道这条晚到事实。")

    historical_runtime = FusedTurnRuntime(
        store=retry_store,
        index=retry_index,
        model_handler=historical_chat_model,
    )
    historical_chat = historical_runtime.run_turn(
        session_id="daily-digest-before-late-knowledge-cutoff",
        turn_index=1,
        user_input="回看当时已知的进展，不要使用之后才补录的信息。",
        current_topic="历史知识截面",
        occurred_at=learned_late_at - timedelta(microseconds=1),
    )
    assert historical_chat.runtime.response == "该历史时点尚不知道这条晚到事实。"
    assert len(historical_chat.runtime.capability_history) == 1
    assert len(historical_chat_calls) == 1

