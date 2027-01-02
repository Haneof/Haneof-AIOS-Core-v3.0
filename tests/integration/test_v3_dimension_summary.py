from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning import GarbageReviewService
from aios_core.cognition.ai_self import AISelfMindTracker
from aios_core.curves.dimension_curve import DimensionCurveTracker
from aios_core.cleaning.admission import (
    AI_SELF_MAINTENANCE_DIMENSION,
    AI_SELF_SUBJECT_ID,
    GarbageSourceAdmission,
)
from aios_core.contracts.enums import ClaimType, DimensionLifecycle, KnowledgeState, MaintenanceClass, ObjectType, SourceClass
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.ingest import AUDIT_DIMENSION, RealityRecord, SourceAdapterSpec
from aios_core.contracts.models import Claim, Dependency, EventAnchor, EvidenceSet, Observation, Summary
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, TimePrecision
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex, derive_dimension
from aios_core.revision.service import (
    ClaimRevisionRequest,
    CognitionRevisionService,
    STATUS_REVIEW_REQUIRED,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale
from aios_core.summaries.dimension_summary import (
    DimensionSummaryService,
    DimensionSummarySource,
)
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime


DAY = datetime(2026, 9, 20, 0, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)
WINDOW_END = DAY + timedelta(days=1) - timedelta(microseconds=1)


def _seed(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    ingest = ConversationIngestor(store)
    ingest.commit_turn(
        session_id="s1",
        turn_index=1,
        user_text="智能索引和推荐机制要分开。",
        assistant_text="索引作为公共能力。",
        occurred_at=DAY + timedelta(hours=9),
    )
    ingest.commit_turn(
        session_id="s1",
        turn_index=2,
        user_text="ALL_DIMENSIONS只负责跨维观察。",
        assistant_text="因果结论交给AI形成Claim。",
        occurred_at=DAY + timedelta(hours=10),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, ingest


def _commit_observation(
    store: SQLiteWorldStore,
    *,
    object_id: str,
    value: str,
    occurred_at: datetime,
    metadata: dict | None = None,
) -> Observation:
    observation = Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="dimension-summary-integration-test",
        source_kind="test_external",
        modality="text",
        value=value,
        metadata={"dimension": INTERACTION_DIMENSION, **(metadata or {})},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.dimension_summary.seed_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed dimension summary integration scenario",
            idempotency_key=f"dimension-summary-test:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return observation


def _seed_world(tmp_path):
    """Seed a synthetic user Claim chain for summary invalidation coverage."""
    db = tmp_path / "revision-world.db"
    store = SQLiteWorldStore(db)
    first = _commit_observation(
        store,
        object_id="obs_revision_seed_original_preference",
        value="用户之前每天喝茶。",
        occurred_at=NOW - timedelta(days=10),
    )
    correction = _commit_observation(
        store,
        object_id="obs_revision_seed_corrected_preference",
        value="用户当前已经改为每天喝咖啡。",
        occurred_at=NOW,
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    writeback = CognitionWritebackService(store=store, index=index, subject_id="user_1")
    original = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户当前偏好每天喝茶。",
            evidence_refs=(ObjectRef(object_id=first.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(days=9),
    )
    dependent = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户的饮品习惯目前以茶为主。",
            evidence_refs=(
                ObjectRef(object_id=original.claim_id, revision=1),
                ObjectRef(object_id=first.object_id, revision=1),
            ),
            confidence=0.72,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(days=8),
    )
    return store, index, first, correction, original, dependent


def _summary_window(service: DimensionSummaryService):
    return service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )


def test_single_dimension_summary_is_durable_and_searchable(tmp_path):
    store, index, _ = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)

    prepared = _summary_window(service)
    assert len(prepared.sources) == 4
    assert all(source.metadata["dimension"] == INTERACTION_DIMENSION for source in prepared.sources)

    result = service.commit(
        prepared,
        content="今天围绕智能索引、推荐机制和ALL_DIMENSIONS边界进行了设计讨论。",
        generated_at=DAY + timedelta(hours=23),
    )
    assert result.revision == 1

    payload = store.get_payload(result.object_id)
    assert payload["content"].startswith("今天围绕智能索引")
    assert payload["metadata"]["dimension"] == INTERACTION_DIMENSION
    assert len(payload["source_refs"]) == 4

    page = index.recall_candidates("ALL_DIMENSIONS")
    assert result.object_id in {hit.object_id for hit in page.hits}


def test_new_world_data_creates_forward_summary_revision(tmp_path):
    store, index, ingest = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)

    first_input = _summary_window(service)
    first = service.commit(
        first_input,
        content="上午完成了索引与推荐的边界讨论。",
        generated_at=DAY + timedelta(hours=12),
    )

    ingest.commit_turn(
        session_id="s1",
        turn_index=3,
        user_text="晚上继续讨论模型上下文中控。",
        assistant_text="先跑通最小闭环。",
        occurred_at=DAY + timedelta(hours=18),
    )
    index.catch_up()

    second_input = _summary_window(service)
    second = service.commit(
        second_input,
        content="当天先讨论索引与推荐，晚上继续推进模型上下文中控和最小闭环。",
        generated_at=DAY + timedelta(hours=23),
    )

    assert first.object_id == second.object_id
    assert first.revision == 1
    assert second.revision == 2
    assert store.get_payload(first.object_id, revision=1)["content"].startswith("上午")
    assert store.get_payload(second.object_id, revision=2)["content"].startswith("当天")


def test_source_admission_rejects_summary_without_pinned_source_closure(tmp_path):
    store = SQLiteWorldStore(tmp_path / "empty-summary-provenance.sqlite")
    summary = Summary(
        object_id="sum_unproven_empty_source_closure",
        subject_id="user_1",
        learned_at=DAY,
        recorded_at=DAY,
        created_by="test.unproven-summary",
        summary_time=TemporalExtent(
            start=DAY,
            end=WINDOW_END,
            precision=TimePrecision.DAY,
        ),
        granularity="day",
        content="synthetic fabricated summary without pinned source evidence",
        source_world_revision=0,
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))

    assert summary.source_refs == []
    assert admission.is_admitted(
        summary.object_id,
        ObjectType.SUMMARY.value,
        summary.model_dump(mode="json"),
    ) is False


def test_source_admission_excludes_confirmed_garbage_and_commit_rechecks_forged_sources(tmp_path):
    store, index, _ = _seed(tmp_path)
    noise = _commit_observation(
        store,
        object_id="obs_dimension_summary_confirmed_garbage",
        value="广告噪声：无长期价值；synthetic garbage sentinel",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()

    # Before cleaning confirms the source is garbage, durable summaries may
    # legitimately consume it. After retraction, every existing summary that
    # transitively depends on this exact source revision must leave recall.
    before_cleaning = DimensionSummaryService(store=store, index=index)
    historical_day = before_cleaning.commit(
        _summary_window(before_cleaning),
        content="Historical day summary includes the synthetic garbage sentinel.",
        generated_at=DAY + timedelta(hours=23),
    )
    historical_day_payload = store.get_payload(historical_day.object_id)
    assert historical_day_payload["metadata"]["dimension"] == INTERACTION_DIMENSION
    assert historical_day_payload["summary_status"] == "current"
    stored_day_summaries = list(
        store.iter_latest_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id="user_1",
        )
    )
    assert any(
        item["object_id"] == historical_day.object_id
        for item in stored_day_summaries
    )
    assert derive_dimension(historical_day_payload, ObjectType.SUMMARY.value) == INTERACTION_DIMENSION

    assert all(
        SourceRef.model_validate(ref).revision is not None
        for ref in historical_day_payload["source_refs"]
    )
    declared_refs = {
        (ref["object_id"], ref["revision"])
        for ref in historical_day_payload["source_refs"]
    }
    dependency_rows = list(
        store.iter_latest_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
    )
    summary_edges = [
        row for row in dependency_rows
        if row.get("dependency_type") == "summary_uses_source"
        and row.get("dependent_ref") == {
            "object_id": historical_day.object_id,
            "revision": historical_day.revision,
        }
    ]
    durable_refs = {
        (row["dependency_ref"]["object_id"], row["dependency_ref"]["revision"])
        for row in summary_edges
    }
    assert durable_refs == declared_refs
    assert len(summary_edges) == len(declared_refs)
    assert all(
        store.get_payload(source_id, revision=source_revision)["subject_id"] == "user_1"
        for source_id, source_revision in declared_refs
    )
    admission_probe = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    queried_edges = admission_probe._dependencies(
        subject_id="user_1",
        dependency_type="summary_uses_source",
        dependent_ref=ObjectRef(
            object_id=historical_day.object_id,
            revision=historical_day.revision,
        ),
    )
    queried_refs = {
        (edge.dependency_ref.object_id, edge.dependency_ref.revision)
        for edge in queried_edges
    }
    assert queried_refs == declared_refs
    assert admission_probe.is_admitted(
        historical_day.object_id,
        ObjectType.SUMMARY.value,
        historical_day_payload,
    )
    historical_week_input = before_cleaning.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=DAY - timedelta(days=6),
        window_end=WINDOW_END,
        include_summary_sources=True,
    )
    assert any(
        item.object_id == historical_day.object_id
        for item in historical_week_input.sources
    )
    historical_week = before_cleaning.commit(
        historical_week_input,
        content="Historical week summary refers to the day summary and garbage sentinel.",
        generated_at=DAY + timedelta(days=1),
    )
    day_summary_payload = store.get_payload(historical_day.object_id)
    week_summary_payload = store.get_payload(historical_week.object_id)
    assert any(
        ref["object_id"] == noise.object_id
        for ref in day_summary_payload["source_refs"]
    )
    assert any(
        ref["object_id"] == historical_day.object_id
        for ref in week_summary_payload["source_refs"]
    )

    def chat_recall(
        *,
        capability: str,
        session_id: str,
        occurred_at: datetime,
    ) -> list[dict]:
        observed: list[list[dict]] = []

        def model(snapshot):
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name=capability,
                            arguments={"query": "garbage sentinel", "limit": 20},
                        ),
                    )
                )
            result = snapshot.capability_history[-1]
            assert result.ok is True
            observed.append(list(result.data))
            return ModelDirective(response="synthetic memory search completed")

        runtime = FusedTurnRuntime(
            store=store,
            index=index,
            model_handler=model,
            subject_id="user_1",
        )
        outcome = runtime.run_turn(
            session_id=session_id,
            turn_index=1,
            user_input="Search the synthetic garbage sentinel in memory.",
            current_topic="garbage sentinel",
            occurred_at=occurred_at,
        )
        assert outcome.runtime.response == "synthetic memory search completed"
        assert len(observed) == 1
        return observed[0]

    # Both actual model-facing search capabilities must expose the pre-review
    # historical summaries and their source before the independent review.
    for capability in ("search_world", "expand_recall"):
        before_review_hits = chat_recall(
            capability=capability,
            session_id=f"garbage-summary-{capability}-before-review",
            occurred_at=DAY + timedelta(days=1, minutes=1),
        )
        before_review_ids = {item["object_id"] for item in before_review_hits}
        assert historical_day.object_id in before_review_ids
        assert historical_week.object_id in before_review_ids
        assert noise.object_id in before_review_ids

    # Prove the default first-turn route really recommends the old summaries
    # before the garbage review. The after-review assertion below is meaningful
    # only if this same unmodified topic path admitted them before retraction.
    auto_before_observed = {}

    def auto_before_model(snapshot):
        card_ids = {card["object_id"] for card in snapshot.cockpit["memory_cards"]}
        topic_state = snapshot.cockpit["task_context"]["topic_state"]
        auto_before_observed["card_ids"] = card_ids
        auto_before_observed["topic_state"] = topic_state
        assert topic_state["history_may_help"] is True
        assert historical_day.object_id in card_ids
        assert historical_week.object_id in card_ids
        assert noise.object_id in card_ids
        return ModelDirective(response="synthetic automatic recall admitted prior to review")

    auto_before_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=auto_before_model,
        subject_id="user_1",
    )
    auto_before_result = auto_before_runtime.run_turn(
        session_id="garbage-summary-auto-recommendation-before-review",
        turn_index=1,
        user_input="Before, revisit the synthetic garbage sentinel memory.",
        occurred_at=DAY + timedelta(days=1, minutes=15),
    )
    assert auto_before_result.runtime.response == (
        "synthetic automatic recall admitted prior to review"
    )
    assert "card_ids" in auto_before_observed
    assert auto_before_observed["topic_state"]["history_may_help"] is True

    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户收到了一条无价值广告。",
            evidence_refs=(ObjectRef(object_id=noise.object_id, revision=1),),
            confidence=1.0,
            dimension=INTERACTION_DIMENSION,
        ),
        learned_at=DAY + timedelta(hours=11, minutes=1),
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=noise.object_id, revision=1),),
        candidate_reason="synthetic isolated expired advertisement",
        submitted_at=DAY + timedelta(days=1, hours=1, minutes=2),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms non-durable noise",
        reviewed_at=DAY + timedelta(days=1, hours=2),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim.claim_id,
        revision=2,
    )
    # The retraction EvidenceSet must pin the second-pass confirmation receipt;
    # that receipt, in turn, pins the exact original Observation reviewed.
    retraction_payload = store.get_payload(
        claim.claim_id, revision=2
    )
    retraction_evidence_ref = ObjectRef.model_validate(
        retraction_payload["metadata"]["revision_evidence_set_ref"]
    )
    retraction_evidence = EvidenceSet.model_validate(
        store.get_payload(
            retraction_evidence_ref.object_id,
            revision=retraction_evidence_ref.revision,
        )
    )
    assert len(retraction_evidence.counter_refs) == 1
    confirmation_ref = retraction_evidence.counter_refs[0]
    assert retraction_evidence.member_refs == [confirmation_ref]
    confirmation = EvidenceSet.model_validate(
        store.get_payload(
            confirmation_ref.object_id,
            revision=confirmation_ref.revision,
        )
    )
    confirming_candidate_ref = ObjectRef(
        object_id=confirmed.object_id,
        revision=confirmed.revision - 1,
    )
    assert confirmation.context_refs[0] == confirming_candidate_ref
    assert store.get_payload(
        confirming_candidate_ref.object_id,
        revision=confirming_candidate_ref.revision,
    )["review_state"] == "confirming"
    assert confirmation.selection_method == "validated_second_pass_confirmation_v1"
    assert confirmation.member_refs == [ObjectRef(object_id=noise.object_id, revision=1)]
    assert confirmation.context_refs == [
        confirming_candidate_ref,
        ObjectRef(object_id=claim.claim_id, revision=1),
    ]

    # Historical knowledge cuts before the independent second pass must not
    # observe the future retraction; the later cut must exclude the exact leaf.
    before_confirmation = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert before_confirmation.is_admitted(
        noise.object_id,
        ObjectType.OBSERVATION.value,
        store.get_payload(noise.object_id, revision=1),
        knowledge_cutoff=DAY + timedelta(days=1, hours=1, minutes=30),
    )
    after_confirmation = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert not after_confirmation.is_admitted(
        noise.object_id,
        ObjectType.OBSERVATION.value,
        store.get_payload(noise.object_id, revision=1),
        knowledge_cutoff=DAY + timedelta(days=1, hours=3),
    )

    # Adversarially alter the pinned confirmation payload in the admission read
    # path. Extra members and a changed context/marker must fail closed.
    original_read = before_confirmation._read_payload_for_admission

    def reject_extra_member(object_id, *, revision=None, knowledge_cutoff=None):
        payload = original_read(
            object_id, revision=revision, knowledge_cutoff=knowledge_cutoff
        )
        if object_id == confirmation_ref.object_id and payload is not None:
            payload = dict(payload)
            payload["member_refs"] = list(payload.get("member_refs") or []) + [
                ObjectRef(object_id="obs_foreign_extra_member", revision=1).model_dump(mode="json")
            ]
        return payload

    before_confirmation._read_payload_for_admission = reject_extra_member
    with pytest.raises(ValueError, match="second-pass confirmation"):
        before_confirmation._rebuild(
            store.current_world_revision(),
            None,
        )

    def reject_changed_context(object_id, *, revision=None, knowledge_cutoff=None):
        payload = original_read(
            object_id, revision=revision, knowledge_cutoff=knowledge_cutoff
        )
        if object_id == confirmation_ref.object_id and payload is not None:
            payload = dict(payload)
            payload["context_refs"] = []
        return payload

    before_confirmation._read_payload_for_admission = reject_changed_context
    with pytest.raises(ValueError, match="second-pass confirmation"):
        before_confirmation._rebuild(store.current_world_revision(), None)

    # Missing durable second-pass dependency must not be inferred from payload.
    original_dependencies = before_confirmation._dependencies

    def missing_confirmation_dependency(**kwargs):
        result = original_dependencies(**kwargs)
        if (
            kwargs.get("dependency_type") == "evidence_set_contains_source"
            and kwargs.get("dependent_ref") == confirmation_ref
        ):
            return []
        return result

    before_confirmation._read_payload_for_admission = original_read
    before_confirmation._dependencies = missing_confirmation_dependency
    with pytest.raises(ValueError, match="second-pass source dependencies"):
        before_confirmation._rebuild(store.current_world_revision(), None)

    index.catch_up()

    # The automatic first-turn recommendation path must revalidate already-built
    # summaries against the newly confirmed source exclusion before prompt entry.
    auto_observed = {}

    def auto_model(snapshot):
        card_ids = {card["object_id"] for card in snapshot.cockpit["memory_cards"]}
        auto_observed["card_ids"] = card_ids
        auto_observed["topic_state"] = snapshot.cockpit["task_context"]["topic_state"]
        assert auto_observed["topic_state"]["history_may_help"] is True
        assert historical_day.object_id not in card_ids
        assert historical_week.object_id not in card_ids
        assert noise.object_id not in card_ids
        return ModelDirective(response="synthetic automatic recall rejected stale summaries")

    auto_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=auto_model,
        subject_id="user_1",
    )
    auto_result = auto_runtime.run_turn(
        session_id="garbage-summary-auto-recommendation-after-review",
        turn_index=1,
        user_input="Before, revisit the synthetic garbage sentinel memory.",
        occurred_at=DAY + timedelta(days=1, hours=3, minutes=1),
    )
    assert auto_result.runtime.response == "synthetic automatic recall rejected stale summaries"
    assert "card_ids" in auto_observed
    assert auto_observed["topic_state"]["history_may_help"] is True

    # The chat retrieval boundary must enforce the newly confirmed exclusion,
    # not merely the summary-builder's source filter. Historical World objects
    # remain intact and CURRENT in storage; only model-facing retrieval omits them.
    for capability in ("search_world", "expand_recall"):
        after_review_hits = chat_recall(
            capability=capability,
            session_id=f"garbage-summary-{capability}-after-review",
            occurred_at=DAY + timedelta(days=1, hours=3),
        )
        after_review_ids = {item["object_id"] for item in after_review_hits}
        assert historical_day.object_id not in after_review_ids
        assert historical_week.object_id not in after_review_ids
        assert noise.object_id not in after_review_ids
    assert store.get_payload(historical_day.object_id)["summary_status"] == "current"
    assert store.get_payload(historical_week.object_id)["summary_status"] == "current"
    assert store.get_payload(noise.object_id, revision=1)["value"].endswith(
        "synthetic garbage sentinel"
    )

    durable_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    )
    assert not durable_admission(
        historical_day.object_id,
        ObjectType.SUMMARY.value,
        day_summary_payload,
    )
    # The weekly Summary is excluded through its lower-level Summary dependency.
    assert not durable_admission(
        historical_week.object_id,
        ObjectType.SUMMARY.value,
        week_summary_payload,
    )

    # No caller-supplied callback or user-forgeable metadata flag: the service's
    # default policy must follow the durable retraction/evidence dependency chain.
    service = DimensionSummaryService(store=store, index=index)
    prepared = _summary_window(service)
    assert prepared.admission_filtered is True
    assert noise.object_id not in {item.object_id for item in prepared.sources}

    raw = store.get_payload(noise.object_id, revision=1)
    forged_noise = DimensionSummarySource(
        object_id=noise.object_id,
        revision=1,
        object_type=ObjectType.OBSERVATION.value,
        occurred_at=DAY + timedelta(hours=11),
        text=raw["value"],
        metadata=raw["metadata"],
    )
    forged = prepared.model_copy(
        update={"sources": (*prepared.sources, forged_noise)}
    )
    with pytest.raises(ValueError, match="summary source rejected by source admission policy"):
        service.commit(
            forged,
            content="这份总结不得纳入已经确认排除的噪声来源。",
            generated_at=DAY + timedelta(days=1),
        )

    summaries = store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1")
    assert {item["object_id"] for item in summaries} == {
        historical_day.object_id,
        historical_week.object_id,
    }
    # Cleaning is cognitive-layer only: the canonical Observation remains intact.
    assert store.get_payload(noise.object_id, revision=1)["value"] == "广告噪声：无长期价值；synthetic garbage sentinel"


def test_ordinary_claim_retraction_keeps_counter_evidence_admissible(tmp_path):
    store, index, _ = _seed(tmp_path)
    correction = _commit_observation(
        store,
        object_id="obs_ordinary_correction_is_not_garbage",
        value="纠正事实：当前偏好已经改变。",
        occurred_at=DAY + timedelta(hours=11),
    )
    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户当前偏好一项已经过时的选择。",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            confidence=0.9,
            dimension=INTERACTION_DIMENSION,
        ),
        learned_at=DAY + timedelta(hours=11, minutes=1),
    )
    from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService

    CognitionRevisionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=claim.claim_id, revision=1),
            mode="retract",
            reason="ordinary correction, not garbage review",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(hours=12),
    )

    raw = store.get_payload(correction.object_id, revision=1)
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    assert admission.is_admitted(
        correction.object_id,
        ObjectType.OBSERVATION.value,
        raw,
    )


def test_claim_revision_invalidates_nested_dimension_summaries_transitively(tmp_path):
    store, index, _, correction, a, _ = _seed_world(tmp_path)
    summaries = DimensionSummaryService(store=store, index=index)
    start = NOW - timedelta(days=10)
    end = NOW - timedelta(days=7)

    day_input = summaries.prepare(
        dimension="dim:ai_user_understanding",
        granularity="day",
        window_start=start,
        window_end=end,
    )
    day = summaries.commit(
        day_input,
        content="synthetic day summary grounded in the original Claim",
        generated_at=NOW - timedelta(days=7),
    )
    week_input = summaries.prepare(
        dimension="dim:ai_user_understanding",
        granularity="week",
        window_start=start,
        window_end=end,
        include_summary_sources=True,
    )
    assert any(item.object_id == day.object_id for item in week_input.sources)
    week = summaries.commit(
        week_input,
        content="synthetic week summary grounded in the day summary",
        generated_at=NOW - timedelta(days=6),
    )

    CognitionRevisionService(store=store, index=index).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="revise",
            reason="synthetic correction invalidates all dependent summary levels",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            replacement_content="用户当前偏好每天喝咖啡。",
            confidence=0.9,
        ),
        changed_at=NOW,
    )

    day_latest = store.get_payload(day.object_id)
    week_latest = store.get_payload(week.object_id)
    assert day_latest["revision"] == 2
    assert day_latest["summary_status"] == "stale"
    assert week_latest["revision"] == 2
    assert week_latest["summary_status"] == "stale"
    assert week_latest["status"] == STATUS_REVIEW_REQUIRED
    assert (day.object_id, 1) in {
        tuple(item) for item in week_latest["metadata"]["stale_due_to_refs"]
        if isinstance(item, (list, tuple))
    } or {
        "object_id": day.object_id,
        "revision": 1,
    } in week_latest["metadata"]["stale_due_to_refs"]


def test_synthetic_claim_revision_invalidates_nested_summary_chat_recall(tmp_path):
    """A revised source Claim must stop reaching chat through child and parent Summaries."""
    store, _index, _ingest = _seed(tmp_path)
    dimension = "dim:synthetic_claim_revision_chat_gate"
    source_at = NOW - timedelta(days=10)
    claim_at = source_at + timedelta(hours=1)
    correction_at = NOW
    original_observation = _commit_observation(
        store,
        object_id="obs_synthetic_claim_revision_chat_original",
        value="synthetic_test_only claim revision chat marker: prior preference",
        occurred_at=source_at,
        metadata={"dimension": dimension, "synthetic_test_only": True},
    )
    correction_observation = _commit_observation(
        store,
        object_id="obs_synthetic_claim_revision_chat_correction",
        value="synthetic_test_only claim revision chat marker: corrected preference",
        occurred_at=correction_at,
        metadata={"dimension": dimension, "synthetic_test_only": True},
    )
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    original_claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only claim revision chat marker: prior preference Claim",
            evidence_refs=(ObjectRef(object_id=original_observation.object_id, revision=1),),
            confidence=0.85,
            dimension=dimension,
        ),
        learned_at=claim_at,
    )

    summaries = DimensionSummaryService(store=store, index=index)
    day_start = source_at
    day_end = source_at + timedelta(days=1) - timedelta(microseconds=1)
    week_end = source_at + timedelta(days=7) - timedelta(microseconds=1)
    day_input = summaries.prepare(
        dimension=dimension,
        granularity="day",
        window_start=day_start,
        window_end=day_end,
    )
    assert any(
        item.object_id == original_claim.claim_id and item.revision == 1
        for item in day_input.sources
    )
    day = summaries.commit(
        day_input,
        content="synthetic_test_only claim revision chat marker in day Summary",
        generated_at=source_at + timedelta(days=1),
    )
    week_input = summaries.prepare(
        dimension=dimension,
        granularity="week",
        window_start=day_start,
        window_end=week_end,
        include_summary_sources=True,
    )
    assert any(
        item.object_id == day.object_id and item.revision == day.revision
        for item in week_input.sources
    )
    week = summaries.commit(
        week_input,
        content="synthetic_test_only claim revision chat marker in week Summary",
        generated_at=source_at + timedelta(days=7),
    )

    def chat_search(*, session_id: str, occurred_at: datetime) -> set[str]:
        observed: list[list[dict]] = []

        def model(snapshot):
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="search_world",
                            arguments={
                                "query": "synthetic claim revision chat marker",
                                "limit": 50,
                            },
                        ),
                    )
                )
            result = snapshot.capability_history[-1]
            assert result.ok is True
            observed.append(list(result.data))
            return ModelDirective(response="synthetic_test_only chat recall boundary checked")

        runtime = FusedTurnRuntime(
            store=store,
            index=index,
            model_handler=model,
            subject_id="user_1",
        )
        outcome = runtime.run_turn(
            session_id=session_id,
            turn_index=1,
            user_input="synthetic_test_only search claim revision chat marker",
            current_topic="synthetic claim revision chat marker",
            occurred_at=occurred_at,
        )
        assert outcome.runtime.response == "synthetic_test_only chat recall boundary checked"
        assert len(observed) == 1
        return {item["object_id"] for item in observed[0]}

    before_revision = chat_search(
        session_id="synthetic-claim-revision-chat-before",
        occurred_at=NOW - timedelta(minutes=1),
    )
    assert day.object_id in before_revision
    assert week.object_id in before_revision

    CognitionRevisionService(store=store, index=index).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=original_claim.claim_id, revision=1),
            mode="revise",
            reason="synthetic_test_only source Claim revision changes admitted snapshot",
            evidence_refs=(
                ObjectRef(object_id=correction_observation.object_id, revision=1),
            ),
            replacement_content="synthetic_test_only claim revision chat marker: corrected preference Claim",
            confidence=0.9,
        ),
        changed_at=correction_at,
    )
    index.catch_up()

    latest_day = store.get_payload(day.object_id)
    latest_week = store.get_payload(week.object_id)
    assert latest_day["summary_status"] == "stale"
    assert latest_week["summary_status"] == "stale"
    after_revision = chat_search(
        session_id="synthetic-claim-revision-chat-after",
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert day.object_id not in after_revision
    assert week.object_id not in after_revision


    # Recover the same windows only from the revised Claim and its pinned new evidence.
    recovered_day_input = summaries.prepare(
        dimension=dimension,
        granularity="day",
        window_start=day_start,
        window_end=day_end,
    )
    assert any(
        item.object_id == original_claim.claim_id and item.revision == 2
        for item in recovered_day_input.sources
    )
    recovered_day = summaries.commit(
        recovered_day_input,
        content="synthetic_test_only claim revision chat marker recovered day Summary from revised Claim",
        generated_at=NOW + timedelta(minutes=2),
    )
    assert recovered_day.revision == day.revision + 2
    assert store.get_payload(recovered_day.object_id)["summary_status"] == "current"

    recovered_week_input = summaries.prepare(
        dimension=dimension,
        granularity="week",
        window_start=day_start,
        window_end=week_end,
        include_summary_sources=True,
    )
    assert any(
        item.object_id == recovered_day.object_id
        and item.revision == recovered_day.revision
        for item in recovered_week_input.sources
    )
    recovered_week = summaries.commit(
        recovered_week_input,
        content="synthetic_test_only claim revision chat marker recovered week Summary from fresh day Summary",
        generated_at=NOW + timedelta(minutes=3),
    )
    assert recovered_week.revision == week.revision + 2
    assert store.get_payload(recovered_week.object_id)["summary_status"] == "current"

    recovered_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only recovered summary freshness checked"
        ),
        subject_id="user_1",
    )
    recovered_day_payload = store.get_payload(recovered_day.object_id)
    recovered_week_payload = store.get_payload(recovered_week.object_id)
    assert recovered_runtime._summary_source_snapshot_is_fresh(
        recovered_day_payload,
        as_of=NOW + timedelta(minutes=4),
    ) is True
    assert recovered_runtime._recommendation_source_is_admitted(
        recovered_day.object_id,
        ObjectType.SUMMARY.value,
        recovered_day_payload,
        knowledge_cutoff=NOW + timedelta(minutes=4),
    ) is True
    assert recovered_runtime._summary_source_snapshot_is_fresh(
        recovered_week_payload,
        as_of=NOW + timedelta(minutes=4),
    ) is True
    assert recovered_runtime._recommendation_source_is_admitted(
        recovered_week.object_id,
        ObjectType.SUMMARY.value,
        recovered_week_payload,
        knowledge_cutoff=NOW + timedelta(minutes=4),
    ) is True
    after_recovery = chat_search(
        session_id="synthetic-claim-revision-chat-after-recovery",
        occurred_at=NOW + timedelta(minutes=4),
    )
    assert recovered_day.object_id in after_recovery
    assert recovered_week.object_id in after_recovery


def test_ai_self_rapport_curve_is_evidence_checked_and_summarizable(tmp_path):
    store = SQLiteWorldStore(tmp_path / "ai-self-world.db")
    tracker = AISelfMindTracker(store=store)
    committed_at = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description="用可追溯的 AI-self rapport 曲线验证摘要闭环。",
        committed_at=committed_at,
    )
    points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 1
    authentic = points[0]

    # A forged point may claim the right dimension and plausible metadata, but
    # without a pinned EvidenceSet it must be excluded from summary inputs.
    curves = DimensionCurveTracker(store=store, subject_id="ai_agent_self")
    dimension_payload = store.get_payload("dim:ai_rapport_depth")
    forged = curves.record_point(
        dimension_ref=ObjectRef(
            object_id="dim:ai_rapport_depth",
            revision=int(dimension_payload["revision"]),
        ),
        point_time=committed_at + timedelta(minutes=1),
        value=0.99,
        granularity="hour",
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "rapport_tier": "深厚共生 (Comrade)",
            "active_promises": 0,
            "fulfilled_promises": 99,
            "fulfilment_rate": 1.0,
        },
    )

    # A stronger forgery includes a plausible EvidenceSet and matching score,
    # but points to a promise revision that was learned after the ESet cutoff.
    original_evidence = store.get_payload(
        authentic.source_evidence_set_ref.object_id,
        revision=authentic.source_evidence_set_ref.revision,
    )
    original_cutoff = datetime.fromisoformat(
        original_evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
    )
    original_world_revision = original_evidence["knowledge_window"]["world_revision"]
    tracker.record_rapport_snapshot = lambda **_kwargs: None
    later_promise = tracker.record_promise(
        description="在旧 cutoff 之后创建并兑现的承诺。",
        committed_at=committed_at + timedelta(minutes=2),
    )
    later_fulfilment = tracker.fulfill_promise(
        promise_id=later_promise.promise_id,
        fulfilment_note="后续兑现。",
        fulfilled_at=committed_at + timedelta(minutes=3),
    )
    later_claim = store.get_payload(
        later_promise.promise_id,
        revision=later_fulfilment.revision,
    )
    forged_event_time = committed_at + timedelta(minutes=3)
    forged_learned_at = datetime.now(timezone.utc) + timedelta(seconds=1)
    forged_evidence = EvidenceSet(
        object_id="evset:forged-late-promise-cutoff",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(forged_event_time),
        learned_at=forged_learned_at,
        recorded_at=forged_learned_at,
        created_by="test:forged_rapport_cutoff",
        purpose="plausible-looking evidence with a post-cutoff claim revision",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=original_cutoff,
            world_revision=original_world_revision,
        ),
        member_refs=[
            ObjectRef(
                object_id=later_promise.promise_id,
                revision=later_fulfilment.revision,
            )
        ],
        support_refs=[
            ObjectRef(
                object_id=later_promise.promise_id,
                revision=later_fulfilment.revision,
            )
        ],
        context_refs=original_evidence["context_refs"],
        selection_method="ai_self.promise_ledger.snapshot.v1",
    )
    # WorldStore rejects the forged closure at the durable write boundary:
    # revision 2 was learned after this EvidenceSet's historical cutoff. A
    # later Promise revision cannot be smuggled into an earlier snapshot.
    with pytest.raises(StoreError, match="reference does not exist"):
        store.commit(
            [forged_evidence],
            OperationRequest(
                operation_name="test.seed_forged_late_rapport_evidence",
                expected_world_revision=store.current_world_revision(),
                reason="reject Promise revision outside EvidenceSet historical cutoff",
                idempotency_key="test:forged-late-rapport-evidence",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
    with pytest.raises(StoreError):
        store.get_payload(forged_evidence.object_id, revision=1)

    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="ai_agent_self",
    )
    recall = index.recall_candidates(
        "rapport_tier 亲和陪伴",
        subject="ai_agent_self",
        dimension="dim:ai_rapport_depth",
        object_types=[ObjectType.DIMENSION_CURVE_POINT.value],
        limit=20,
    )
    recalled_ids = {hit.object_id for hit in recall.hits}
    assert authentic.object_id in recalled_ids

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda _prepared: "AI-self rapport summary fixture",
        subject_id="user_1",
        source_subject_ids=("ai_agent_self",),
    )
    assert "dim:ai_rapport_depth" in scheduler.active_dimensions()

    prepared = service.prepare(
        dimension="dim:ai_rapport_depth",
        granularity="day",
        window_start=committed_at - timedelta(minutes=1),
        window_end=committed_at + timedelta(minutes=3),
    )
    source_refs = {(item.object_id, item.revision) for item in prepared.sources}
    assert source_refs == {(authentic.object_id, authentic.revision)}
    assert (forged.point_id, forged.revision) not in source_refs
    assert len(prepared.sources) == 1
    assert "rapport_tier" in prepared.sources[0].text

    committed = service.commit(
        prepared,
        content="AI 自身承诺负债与履约状态形成一条带证据的 rapport 轨迹。",
        generated_at=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    summary = store.get_payload(committed.object_id, revision=committed.revision)
    assert summary["subject_id"] == "ai_agent_self"
    assert summary["metadata"]["dimension"] == "dim:ai_rapport_depth"
    assert {
        (item["object_id"], item["revision"])
        for item in summary["source_refs"]
    } == {(authentic.object_id, authentic.revision)}
    assert store.get_payload(promise.promise_id)["revision"] == 1


def test_scheduler_keeps_same_dimension_summaries_scoped_to_each_world_owner(tmp_path):
    store = SQLiteWorldStore(tmp_path / "multi-owner-summary.db")
    dimension = "dim:shared_owner_isolation"
    source_ids = {
        "user_1": "obs:user-owned-shared-dimension",
        "ai_agent_self": "obs:ai-owned-shared-dimension",
    }
    for owner, object_id in source_ids.items():
        source = Observation(
            object_id=object_id,
            subject_id=owner,
            occurred=TemporalExtent.point(DAY + timedelta(hours=9)),
            learned_at=DAY + timedelta(hours=9),
            recorded_at=DAY + timedelta(hours=9),
            created_by="multi-owner-summary-test",
            source_kind="test_external",
            modality="text",
            value=f"private source material for {owner}",
            metadata={"dimension": dimension},
        )
        store.commit(
            [source],
            OperationRequest(
                operation_name="test.seed_multi_owner_dimension_source",
                expected_world_revision=store.current_world_revision(),
                reason="seed same dimension independently in two Worlds",
                idempotency_key=f"multi-owner-summary:{owner}",
                source_class=(
                    SourceClass.USER if owner == "user_1" else SourceClass.AI_COGNITION
                ),
            ),
        )

    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: f"summary owned by {prepared.subject_id}",
        subject_id="user_1",
        source_subject_ids=("ai_agent_self",),
        enable_daily_digest=False,
    )
    assert "dim:shared_owner_isolation" in scheduler.active_dimensions()
    result = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(dimension,),
    )

    assert len(result.commits) == 2
    summaries_by_owner = {
        owner: store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id=owner,
        )
        for owner in source_ids
    }
    for owner, object_id in source_ids.items():
        assert len(summaries_by_owner[owner]) == 1
        summary = summaries_by_owner[owner][0]
        assert summary["subject_id"] == owner
        assert summary["content"] == f"summary owned by {owner}"
        refs = {
            item["object_id"]
            for item in summary["source_refs"]
        }
        assert refs == {object_id}
        assert summary["metadata"]["dimension"] == dimension

    assert set(scheduler._cognitive_derivation_schedulers) == {
        "user_1",
        "ai_agent_self",
    }



def test_fused_runtime_continues_summary_maintenance_for_user_and_ai_self_after_restart(
    tmp_path,
):
    db = tmp_path / "runtime-dual-owner-summary.sqlite"
    store = SQLiteWorldStore(db)
    dimension = "dim:runtime_dual_owner_continuity"

    user_source = Observation(
        object_id="obs_runtime_user_round_one",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=9)),
        learned_at=DAY + timedelta(hours=9),
        recorded_at=DAY + timedelta(hours=9),
        created_by="runtime-dual-owner-summary-test",
        source_kind="test_external",
        modality="text",
        value="user world round one summary source",
        metadata={"dimension": dimension},
    )
    store.commit(
        [user_source],
        OperationRequest(
            operation_name="test.seed_runtime_user_summary",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic user dimension source",
            idempotency_key="runtime-dual-owner-user-round-one",
            source_class=SourceClass.USER,
        ),
    )
    ai_source = Observation(
        object_id="obs_runtime_ai_round_one",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(DAY + timedelta(hours=10)),
        learned_at=DAY + timedelta(hours=10),
        recorded_at=DAY + timedelta(hours=10),
        created_by="runtime-dual-owner-summary-test",
        source_kind="test_external",
        modality="text",
        value="AI self world round one summary source",
        metadata={"dimension": dimension},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed_runtime_ai_self_summary",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic AI-self dimension source",
            idempotency_key="runtime-dual-owner-ai-round-one",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic dual-owner runtime summary"
        ),
        dimension_summary_handler=lambda prepared: (
            f"runtime summary for {prepared.subject_id}: "
            + " ".join(source.text for source in prepared.sources)
        ),
    )
    first = runtime.run_due_dimension_summaries(
        now=DAY + timedelta(days=2),
        scales=("day",),
        dimensions=(dimension,),
        max_jobs=2,
    )
    first_owners = {
        store.get_payload(ref.object_id, revision=ref.revision)["subject_id"]
        for ref in first.commits
    }
    assert first.failed == ()
    assert first_owners == {"user_1", "ai_agent_self"}
    for commit in first.commits:
        summary = store.get_payload(commit.object_id, revision=commit.revision)
        source_owners = {
            store.get_payload(ref["object_id"], revision=ref["revision"])["subject_id"]
            for ref in summary["source_refs"]
        }
        assert source_owners == {summary["subject_id"]}

    # Simulate a clean process restart, add a new due window for both owners,
    # and prove that the runtime wires both owner schedulers again.
    reopened_store = SQLiteWorldStore(db)
    _commit_observation(
        reopened_store,
        object_id="obs_runtime_user_round_two",
        value="user world round two summary source",
        occurred_at=DAY + timedelta(days=2, hours=9),
        metadata={"dimension": dimension},
    )
    reopened_ai_source = Observation(
        object_id="obs_runtime_ai_round_two",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(DAY + timedelta(days=2, hours=10)),
        learned_at=DAY + timedelta(days=2, hours=10),
        recorded_at=DAY + timedelta(days=2, hours=10),
        created_by="runtime-dual-owner-summary-test",
        source_kind="test_external",
        modality="text",
        value="AI self world round two summary source",
        metadata={"dimension": dimension},
    )
    reopened_store.commit(
        [reopened_ai_source],
        OperationRequest(
            operation_name="test.seed_runtime_ai_self_summary_round_two",
            expected_world_revision=reopened_store.current_world_revision(),
            reason="seed next AI-self maintenance window",
            idempotency_key="runtime-dual-owner-ai-round-two",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    restarted_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic post-restart dual-owner summary"
        ),
        dimension_summary_handler=lambda prepared: (
            f"post-restart summary for {prepared.subject_id}: "
            + " ".join(source.text for source in prepared.sources)
        ),
    )
    second = restarted_runtime.run_due_dimension_summaries(
        now=DAY + timedelta(days=5),
        scales=("day",),
        dimensions=(dimension,),
        max_jobs=2,
    )
    second_owners = {
        reopened_store.get_payload(ref.object_id, revision=ref.revision)["subject_id"]
        for ref in second.commits
    }
    assert second.failed == ()
    assert second_owners == {"user_1", "ai_agent_self"}
    for commit in second.commits:
        summary = reopened_store.get_payload(commit.object_id, revision=commit.revision)
        source_owners = {
            reopened_store.get_payload(ref["object_id"], revision=ref["revision"])["subject_id"]
            for ref in summary["source_refs"]
        }
        assert source_owners == {summary["subject_id"]}
    for owner in ("user_1", "ai_agent_self"):
        summaries = reopened_store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id=owner,
        )
        assert any(
            item.get("metadata", {}).get("dimension") == dimension
            and "round two" in item.get("content", "")
            for item in summaries
        )

def test_source_window_change_rejects_old_prepared_summary_without_publishing(tmp_path):
    store, index, _ = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    prepared = _summary_window(service)

    _commit_observation(
        store,
        object_id="obs_dimension_summary_late_arrival",
        value="总结生成期间抵达的同窗口新事实。",
        occurred_at=DAY + timedelta(hours=19),
    )
    index.catch_up()

    with pytest.raises(
        ValueError,
        match="summary source window changed or is incomplete",
    ):
        service.commit(
            prepared,
            content="不能基于过期来源窗口发布的总结。",
            generated_at=DAY + timedelta(days=1),
        )

    assert store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1") == []


def test_superseded_observation_stales_old_summary_then_scheduler_rebuilds_current(tmp_path):
    store, index, _ = _seed(tmp_path)

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )
    first_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert len(first_run.commits) == 1
    first = first_run.commits[0]
    original = store.get_payload(first.object_id, revision=first.revision)
    original_source_refs = tuple(
        (item["object_id"], item["revision"])
        for item in original["source_refs"]
    )
    assert len(original_source_refs) == 4
    superseded_id, superseded_revision = original_source_refs[0]
    assert superseded_revision == 1

    source_payload = store.get_payload(superseded_id, revision=1)
    superseded_at = DAY + timedelta(days=2, minutes=1)
    superseded = Observation.model_validate(
        {
            **source_payload,
            "revision": 2,
            "status": "superseded",
            "learned_at": superseded_at,
            "recorded_at": superseded_at,
        }
    )
    store.commit(
        [superseded],
        OperationRequest(
            operation_name="test.dimension_summary.supersede_source",
            expected_world_revision=store.current_world_revision(),
            reason="source fact was superseded by a newer observation",
            idempotency_key="dimension-summary-test:supersede-source",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    second_run = scheduler.run_due(
        now=DAY + timedelta(days=2, minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    rebuilt = next(item for item in second_run.commits if item.object_id == first.object_id)

    stale_payload = store.get_payload(first.object_id, revision=2)
    assert stale_payload["summary_status"] == "stale"
    assert stale_payload["source_refs"] == original["source_refs"]

    stale_edges = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item.get("dependency_type") == "stale_summary_preserves_source"
        and item["dependent_ref"] == {"object_id": first.object_id, "revision": 2}
    ]
    preserved_refs = {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in stale_edges
    }
    assert preserved_refs == set(original_source_refs)

    assert rebuilt.revision == 3
    current_payload = store.get_payload(first.object_id)
    assert current_payload["revision"] == 3
    assert current_payload["summary_status"] == "current"
    assert current_payload["status"] == "active"

    expected_current_refs = set(original_source_refs) - {(superseded_id, 1)}
    actual_current_refs = {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    }
    assert actual_current_refs == expected_current_refs

    current_edges = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item.get("dependency_type") == "summary_uses_source"
        and item["dependent_ref"] == {"object_id": first.object_id, "revision": 3}
    ]
    current_dependency_refs = {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in current_edges
    }
    assert current_dependency_refs == expected_current_refs


    # Once all remaining sources are superseded, the scheduler must publish a
    # forward STALE revision even though it has no replacement source set yet.
    remaining_refs = [
        (object_id, revision)
        for object_id, revision in original_source_refs
        if object_id != superseded_id
    ]
    retired_at = DAY + timedelta(days=2, minutes=7)
    retire_more = []
    for object_id, revision in remaining_refs:
        payload = store.get_payload(object_id, revision=revision)
        retire_more.append(
            Observation.model_validate(
                {
                    **payload,
                    "revision": revision + 1,
                    "status": "superseded",
                    "learned_at": retired_at,
                    "recorded_at": retired_at,
                }
            )
        )
    store.commit(
        retire_more,
        OperationRequest(
            operation_name="test.dimension_summary.supersede_all_sources",
            expected_world_revision=store.current_world_revision(),
            reason="make the current source window empty",
            idempotency_key="dimension-summary-test:supersede-all-sources",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    empty_run = scheduler.run_due(
        now=DAY + timedelta(days=2, minutes=10),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert empty_run.commits == ()
    empty_stale = store.get_payload(first.object_id, revision=4)
    assert empty_stale["summary_status"] == "stale"
    assert empty_stale["source_refs"] == current_payload["source_refs"]

    # A later source reopens the same dimension/window; the scheduler then creates
    # the next CURRENT revision, preserving all stale history.
    replacement_at = DAY + timedelta(hours=21)
    _commit_observation(
        store,
        object_id="obs_dimension_summary_replacement",
        value="新的有效观察重新开启这个维度窗口。",
        occurred_at=replacement_at,
    )
    index.catch_up()
    rebuilt_run = scheduler.run_due(
        now=DAY + timedelta(days=2, minutes=15),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert len(rebuilt_run.commits) == 1
    assert rebuilt_run.commits[0].object_id == first.object_id
    assert rebuilt_run.commits[0].revision == 5
    latest = store.get_payload(first.object_id)
    assert latest["summary_status"] == "current"
    assert [ref["object_id"] for ref in latest["source_refs"]] == [
        "obs_dimension_summary_replacement"
    ]


def test_dimension_summary_commit_rejects_empty_source_window(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    service = DimensionSummaryService(store=store, index=index)
    prepared = service.prepare(
        dimension="dim:empty_window",
        granularity="day",
        window_start=NOW,
        window_end=NOW + timedelta(days=1) - timedelta(microseconds=1),
    )
    assert prepared.sources == ()
    with pytest.raises(
        ValueError,
        match="cannot publish a dimension summary without admitted sources",
    ):
        service.commit(
            prepared,
            content="空来源不能构成有效的时间总结。",
            generated_at=NOW + timedelta(days=1),
        )
    assert not store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1")



def test_summary_unchanged_skip_rechecks_world_revision_after_comparison_race(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )

    initial_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert len(initial_run.commits) == 1
    initial = initial_run.commits[0]
    initial_payload = store.get_payload(initial.object_id, revision=initial.revision)
    assert initial_payload["summary_status"] == "current"
    initial_refs = {
        (item["object_id"], item["revision"])
        for item in initial_payload["source_refs"]
    }

    late_learned_at = DAY + timedelta(days=2, minutes=1)
    late_observation = Observation(
        object_id="obs_summary_world_revision_changed_during_compare",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=8)),
        learned_at=late_learned_at,
        recorded_at=late_learned_at,
        created_by="dimension-summary-world-revision-race-test",
        source_kind="test_external",
        modality="text",
        value="合成补录事实：Summary 比较期间发生了新的 World 写入。",
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    receipt = {}
    original_matching = scheduler._matching_current_summary
    comparison_calls = {"count": 0}

    def inject_world_write_during_comparison(prepared):
        current = original_matching(prepared)
        comparison_calls["count"] += 1
        if comparison_calls["count"] == 1:
            receipt["commit"] = store.commit(
                [late_observation],
                OperationRequest(
                    operation_name="test.dimension_summary.world_revision_race",
                    expected_world_revision=store.current_world_revision(),
                    reason="inject an admissible late Observation during CURRENT Summary comparison",
                    idempotency_key="dimension-summary-world-revision-race",
                    source_class=SourceClass.USER,
                ),
            )
            index.catch_up()
        return current

    # The write lands after _unchanged() has read the CURRENT Summary but before
    # _unchanged_with_snapshot_guard() accepts the skip. The outer pre-check has
    # already happened, so only its post-comparison World revision fence can catch it.
    scheduler._matching_current_summary = inject_world_write_during_comparison

    rebuilt_run = scheduler.run_due(
        now=late_learned_at + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )

    assert comparison_calls["count"] >= 2
    assert "commit" in receipt
    assert rebuilt_run.failed == ()
    assert rebuilt_run.truncated is False
    assert rebuilt_run.skipped_unchanged == ()
    assert len(rebuilt_run.commits) == 1

    rebuilt = rebuilt_run.commits[0]
    assert rebuilt.object_id == initial.object_id
    assert rebuilt.revision == 3
    stale = store.get_payload(initial.object_id, revision=2)
    current = store.get_payload(initial.object_id)
    assert stale["summary_status"] == "stale"
    assert current["summary_status"] == "current"
    current_refs = {
        (item["object_id"], item["revision"])
        for item in current["source_refs"]
    }
    assert current_refs == initial_refs | {(late_observation.object_id, 1)}
    assert current["source_world_revision"] >= receipt["commit"].world_revision
    assert "5 sources" in current["content"]



def test_late_arriving_observation_reopens_historical_summary_window(tmp_path):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )

    initial_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert len(initial_run.commits) == 1
    initial = initial_run.commits[0]
    original = store.get_payload(initial.object_id, revision=initial.revision)
    original_refs = {
        (item["object_id"], item["revision"])
        for item in original["source_refs"]
    }
    assert len(original_refs) == 4

    # This event happened inside the already summarized day, but arrives only
    # after the CURRENT summary was published. Its earlier event-time must
    # reopen the old window rather than being summarized on the arrival day.
    learned_late_at = DAY + timedelta(days=2, minutes=1)
    late_observation = Observation(
        object_id="obs_dimension_summary_backfilled_late",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=8)),
        learned_at=learned_late_at,
        recorded_at=learned_late_at,
        created_by="dimension-summary-late-arrival-test",
        source_kind="test_external",
        modality="text",
        value="补录的历史事实：该日早些时候还发生了一项工作进展。",
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    late_receipt = store.commit(
        [late_observation],
        OperationRequest(
            operation_name="test.dimension_summary.backfilled_late_observation",
            expected_world_revision=store.current_world_revision(),
            reason="append an old event after its day summary is already current",
            idempotency_key="dimension-summary-backfilled-late-observation",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    rebuilt_run = scheduler.run_due(
        now=learned_late_at + timedelta(minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )

    assert len(rebuilt_run.commits) == 1
    rebuilt = rebuilt_run.commits[0]
    assert rebuilt.object_id == initial.object_id
    assert rebuilt.revision == 3

    stale = store.get_payload(initial.object_id, revision=2)
    current = store.get_payload(initial.object_id)
    assert stale["summary_status"] == "stale"
    assert {
        (item["object_id"], item["revision"])
        for item in stale["source_refs"]
    } == original_refs

    current_refs = {
        (item["object_id"], item["revision"])
        for item in current["source_refs"]
    }
    assert current["revision"] == 3
    assert current["summary_status"] == "current"
    assert current_refs == original_refs | {(late_observation.object_id, 1)}
    assert current["source_world_revision"] >= late_receipt.world_revision
    assert "5 sources" in current["content"]

    stale_edges = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item.get("dependency_type") == "stale_summary_preserves_source"
        and item["dependent_ref"] == {"object_id": initial.object_id, "revision": 2}
    ]
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in stale_edges
    } == original_refs

def test_late_day_backfill_rebuilds_week_summary_after_store_restart_and_is_idempotent(
    tmp_path,
):
    store, index, _ = _seed(tmp_path)
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )
    initial_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert initial_run.failed == ()
    assert initial_run.truncated is False

    initial_by_scale = {
        payload["granularity"]: committed
        for committed in initial_run.commits
        for payload in (
            store.get_payload(committed.object_id, revision=committed.revision),
        )
    }
    assert set(initial_by_scale) == {"day", "week"}
    initial_day = initial_by_scale["day"]
    initial_week = initial_by_scale["week"]
    assert initial_day.revision == 1
    assert initial_week.revision == 1

    learned_late_at = DAY + timedelta(days=2, minutes=1)
    late_observation = Observation(
        object_id="obs_dimension_summary_day_to_week_backfill",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=8)),
        learned_at=learned_late_at,
        recorded_at=learned_late_at,
        created_by="dimension-summary-day-week-backfill-test",
        source_kind="test_external",
        modality="text",
        value="补录的历史事实：该日早些时候还有一项工作进展。",
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    store.commit(
        [late_observation],
        OperationRequest(
            operation_name="test.dimension_summary.day_week_backfilled_observation",
            expected_world_revision=store.current_world_revision(),
            reason="backfill an observation into a day and week already summarized",
            idempotency_key="dimension-summary-day-week-backfilled-observation",
            source_class=SourceClass.USER,
        ),
    )

    # Simulate a process boundary after the late fact is durable but before
    # either historical scale is rebuilt.
    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    restarted_scheduler = MultiScaleSummaryScheduler(
        store=reopened,
        index=reopened_index,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )
    rebuilt_run = restarted_scheduler.run_due(
        now=learned_late_at + timedelta(minutes=5),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert rebuilt_run.failed == ()
    assert rebuilt_run.truncated is False

    rebuilt_by_scale = {
        payload["granularity"]: committed
        for committed in rebuilt_run.commits
        for payload in (
            reopened.get_payload(committed.object_id, revision=committed.revision),
        )
    }
    assert set(rebuilt_by_scale) == {"day", "week"}
    rebuilt_day = rebuilt_by_scale["day"]
    rebuilt_week = rebuilt_by_scale["week"]
    assert rebuilt_day.object_id == initial_day.object_id
    assert rebuilt_week.object_id == initial_week.object_id
    assert rebuilt_day.revision == 3
    assert rebuilt_week.revision == 3

    stale_day = reopened.get_payload(initial_day.object_id, revision=2)
    current_day = reopened.get_payload(rebuilt_day.object_id, revision=rebuilt_day.revision)
    assert stale_day["summary_status"] == "stale"
    assert current_day["summary_status"] == "current"
    assert current_day["revision"] == rebuilt_day.revision
    day_refs = {
        (item["object_id"], item["revision"])
        for item in current_day["source_refs"]
    }
    assert (late_observation.object_id, 1) in day_refs

    stale_week = reopened.get_payload(initial_week.object_id, revision=2)
    current_week = reopened.get_payload(rebuilt_week.object_id, revision=rebuilt_week.revision)
    assert stale_week["summary_status"] == "stale"
    assert current_week["summary_status"] == "current"
    week_stale_refs = {
        (item["object_id"], item["revision"])
        for item in stale_week["source_refs"]
    }
    assert (initial_day.object_id, initial_day.revision) in week_stale_refs
    week_refs = {
        (item["object_id"], item["revision"])
        for item in current_week["source_refs"]
    }
    assert (rebuilt_day.object_id, rebuilt_day.revision) in week_refs
    assert not any(
        object_id == rebuilt_day.object_id and revision != rebuilt_day.revision
        for object_id, revision in week_refs
    )

    def derivation_wakes(world):
        return [
            payload
            for payload in world.list_payloads(
                object_type=ObjectType.WAKE,
                subject_id="user_1",
            )
            if payload.get("wake_source") == "cognitive_derivation"
        ]

    def wakes_for_summary(world, summary_id, revision):
        expected_ref = {"object_id": summary_id, "revision": revision}
        return [
            wake
            for wake in derivation_wakes(world)
            if (wake.get("metadata") or {}).get("summary_ref") == expected_ref
        ]

    for committed in (rebuilt_day, rebuilt_week):
        matching_wakes = wakes_for_summary(
            reopened,
            committed.object_id,
            committed.revision,
        )
        assert len(matching_wakes) == 1
        wake = matching_wakes[0]
        summary_ref = {
            "object_id": committed.object_id,
            "revision": committed.revision,
        }
        assert wake["evidence_refs"] == [summary_ref]
        lineage = wake["metadata"]["derived_lineage"]
        assert lineage["classification"] in {"REALITY", "MIXED"}
        assert lineage["unresolved_refs"] == []
        assert {
            (item["object_id"], item["revision"])
            for item in lineage["grounding_leaf_refs"]
        } >= {(late_observation.object_id, 1)}

    wake_count_after_rebuild = len(derivation_wakes(reopened))

    # A second process must recover the same latest revisions and C14 dedupe
    # identities without writing another Summary or Wake.
    reopened_again = SQLiteWorldStore(db)
    reopened_index_again = WorldSearchIndex(db, store=reopened_again)
    reopened_index_again.rebuild()
    retry_scheduler = MultiScaleSummaryScheduler(
        store=reopened_again,
        index=reopened_index_again,
        summary_handler=lambda prepared: (
            f"{prepared.granularity}:{prepared.dimension}:"
            f"{len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )
    retry_run = retry_scheduler.run_due(
        now=learned_late_at + timedelta(minutes=6),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert retry_run.commits == ()
    assert retry_run.failed == ()
    assert len(derivation_wakes(reopened_again)) == wake_count_after_rebuild
    assert len(
        wakes_for_summary(
            reopened_again,
            rebuilt_day.object_id,
            rebuilt_day.revision,
        )
    ) == 1
    assert len(
        wakes_for_summary(
            reopened_again,
            rebuilt_week.object_id,
            rebuilt_week.revision,
        )
    ) == 1
    assert reopened_again.get_payload(rebuilt_day.object_id)["revision"] == 3
    assert reopened_again.get_payload(rebuilt_week.object_id)["revision"] == 3

    # After the second process restart, retrieval must resolve the exact current WEEK@3.
    week_search = reopened_index_again.search_mind(
        subject="user_1",
        dimension=INTERACTION_DIMENSION,
        object_types=("summary",),
        time_range=(DAY - timedelta(days=7), DAY + timedelta(days=7)),
        limit=20,
    )
    assert any(
        hit.object_id == rebuilt_week.object_id and hit.revision == 3
        for hit in week_search.hits
    )


def test_single_dimension_summary_owner_is_enforced_during_write_and_chat_recall(tmp_path):
    store, index, _ = _seed(tmp_path)
    dimension = "dim:owner_isolation_recall"
    user_source = _commit_observation(
        store,
        object_id="obs_owner_isolation_user",
        value="user owner isolation source",
        occurred_at=DAY + timedelta(hours=9),
        metadata={"dimension": dimension},
    )
    ai_source = Observation(
        object_id="obs_owner_isolation_ai_self",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(DAY + timedelta(hours=10)),
        learned_at=DAY + timedelta(hours=10),
        recorded_at=DAY + timedelta(hours=10),
        created_by="owner-isolation-regression",
        source_kind="test_external",
        modality="text",
        value="AI Self owner isolation source",
        metadata={"dimension": dimension},
    )
    store.commit(
        [ai_source],
        OperationRequest(
            operation_name="test.seed_owner_isolation_ai_self_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed an independently owned AI-Self source",
            idempotency_key="test:owner-isolation-ai-self-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    # Even an explicitly broad source scan cannot fold AI Self material into a
    # single-dimension User summary.
    service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("ai_agent_self",),
        admission_subject_ids=("user_1", "ai_agent_self"),
    )
    prepared = service.prepare(
        dimension=dimension,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    assert prepared.admission_filtered is True
    assert {item.object_id for item in prepared.sources} == {user_source.object_id}
    assert all(
        store.get_payload(item.object_id, revision=item.revision)["subject_id"] == "user_1"
        for item in prepared.sources
    )

    # Seed a historically mixed-owner Summary with a complete dependency graph.
    # This models a legacy artifact produced before the owner boundary was fixed.
    source_world_revision = store.current_world_revision()
    summary_id = "sum_legacy_cross_owner_recall_fixture"
    summary_time = TemporalExtent(
        start=DAY,
        end=WINDOW_END,
        precision=TimePrecision.DAY,
    )
    generated_at = DAY + timedelta(days=1)
    mixed_summary = Summary(
        object_id=summary_id,
        subject_id="user_1",
        occurred=summary_time,
        learned_at=generated_at,
        recorded_at=generated_at,
        source_refs=[
            SourceRef(object_id=user_source.object_id, revision=1),
            SourceRef(object_id=ai_source.object_id, revision=1),
        ],
        created_by="legacy_cross_owner_summary_fixture",
        summary_time=summary_time,
        granularity="day",
        content="legacy cross-owner recall sentinel must never enter the User chat",
        source_world_revision=source_world_revision,
        coverage={"dimension": dimension, "source_count": 2, "truncated": False},
        metadata={
            "dimension": dimension,
            "summary_kind": "single_dimension_temporal",
        },
    )
    dependencies = [
        Dependency(
            object_id=f"dep_{summary_id}_user",
            subject_id="user_1",
            learned_at=generated_at,
            recorded_at=generated_at,
            created_by="legacy_cross_owner_summary_fixture",
            dependent_ref=ObjectRef(object_id=summary_id, revision=1),
            dependency_ref=ObjectRef(object_id=user_source.object_id, revision=1),
            dependency_type="summary_uses_source",
        ),
        Dependency(
            object_id=f"dep_{summary_id}_ai_self",
            subject_id="user_1",
            learned_at=generated_at,
            recorded_at=generated_at,
            created_by="legacy_cross_owner_summary_fixture",
            dependent_ref=ObjectRef(object_id=summary_id, revision=1),
            dependency_ref=ObjectRef(object_id=ai_source.object_id, revision=1),
            dependency_type="summary_uses_source",
        ),
    ]
    store.commit(
        [mixed_summary, *dependencies],
        OperationRequest(
            operation_name="test.seed_legacy_cross_owner_summary",
            expected_world_revision=source_world_revision,
            reason="seed a legacy mixed-owner Summary for admission regression",
            idempotency_key="test:legacy-cross-owner-summary",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )
    index.catch_up()

    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1", "ai_agent_self"),
    )
    summary_payload = store.get_payload(summary_id, revision=1)
    assert not admission.is_admitted(
        summary_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    )

    # The chat search path intentionally searches the User and AI-Self Worlds
    # separately; the shared provenance gate must remove the legacy mixed Summary.
    indexed = index.hybrid_recall(
        "legacy cross-owner recall sentinel",
        subject="user_1",
        as_of=generated_at + timedelta(days=1),
        limit=20,
    )
    assert summary_id in {hit.object_id for hit in indexed.hits}

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "legacy cross-owner recall sentinel",
                            "limit": 20,
                        },
                    ),
                )
            )
        assert len(history) == 1
        assert history[0].ok is True
        assert summary_id not in {
            item["object_id"] for item in history[0].data
        }
        return ModelDirective(response="混合 owner 的历史总结已被聊天召回准入门禁拒绝。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    recalled = runtime.run_turn(
        session_id="owner-isolation-chat-recall",
        turn_index=1,
        user_input="请读取 legacy cross-owner recall sentinel",
        current_topic=None,
        occurred_at=generated_at + timedelta(days=2),
    )
    assert recalled.runtime.termination_reason == "responded"
    assert recalled.runtime.response.startswith("混合 owner 的历史总结")


def _commit_read_admission_observation(
    store: SQLiteWorldStore,
    *,
    object_id: str,
    subject_id: str,
    dimension: str,
    value: str,
) -> ObjectRef:
    occurred_at = DAY + timedelta(hours=8)
    observation = Observation(
        object_id=object_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="test.summary-read-admission-fixture",
        source_kind="test_external",
        modality="text",
        value=value,
        metadata={"dimension": dimension, "test_fixture": True},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.summary_read_admission_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic source for direct read-admission regression",
            idempotency_key=f"test:summary-read-admission-observation:{object_id}",
            source_class=(
                SourceClass.AI_COGNITION
                if subject_id == "ai_agent_self"
                else SourceClass.USER
            ),
        ),
    )
    return ObjectRef(object_id=object_id, revision=1)


def _commit_read_admission_summary(
    store: SQLiteWorldStore,
    *,
    object_id: str,
    subject_id: str,
    dimension: str,
    granularity: str,
    source_refs: tuple[ObjectRef, ...],
    generated_at: datetime,
    dependency_type: str = "summary_uses_source",
    summary_kind: str = "single_dimension_temporal",
    summary_status: str = "current",
    revision: int = 1,
) -> ObjectRef:
    window_end = (
        WINDOW_END
        if granularity == "day"
        else DAY + timedelta(days=7) - timedelta(microseconds=1)
    )
    extent = TemporalExtent(
        start=DAY,
        end=window_end,
        precision=TimePrecision.DAY,
    )
    world_revision = store.current_world_revision()
    metadata = {"dimension": dimension}
    if summary_kind:
        metadata["summary_kind"] = summary_kind
    summary = Summary(
        object_id=object_id,
        subject_id=subject_id,
        revision=revision,
        occurred=extent,
        learned_at=generated_at,
        recorded_at=generated_at,
        source_refs=[
            SourceRef(object_id=ref.object_id, revision=ref.revision)
            for ref in source_refs
        ],
        created_by="test.summary-read-admission-fixture",
        summary_time=extent,
        granularity=granularity,
        content=f"synthetic read-admission fixture {object_id}",
        source_world_revision=world_revision,
        coverage={
            "dimension": dimension,
            "source_count": len(source_refs),
            "truncated": False,
        },
        summary_status=summary_status,
        metadata=metadata,
    )
    dependencies = [
        Dependency(
            object_id=f"dep_{object_id}_{revision}_{index}",
            subject_id=subject_id,
            learned_at=generated_at,
            recorded_at=generated_at,
            created_by="test.summary-read-admission-fixture",
            dependent_ref=ObjectRef(object_id=object_id, revision=revision),
            dependency_ref=ref,
            dependency_type=dependency_type,
        )
        for index, ref in enumerate(source_refs)
    ]
    store.commit(
        [summary, *dependencies],
        OperationRequest(
            operation_id=f"op_test_summary_read_admission_{object_id}_{revision}",
            operation_name="test.seed.fully_linked_summary_read_admission_fixture",
            expected_world_revision=world_revision,
            reason="seed a fully linked synthetic Summary while bypassing writer admission",
            idempotency_key=f"test:fully-linked-summary-read-admission:{object_id}:{revision}",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )
    return ObjectRef(object_id=object_id, revision=revision)


def test_read_admission_rejects_fully_linked_cross_dimension_equal_scale_and_noncurrent_children(tmp_path):
    store = SQLiteWorldStore(tmp_path / "forged-summary-read-admission.sqlite")
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1", "ai_agent_self"),
    )
    generated_at = DAY + timedelta(days=1)

    # 1) A complete dependency graph does not authorize a cross-dimension source.
    foreign_axis_source = _commit_read_admission_observation(
        store,
        object_id="obs_forged_cross_dimension_source",
        subject_id="user_1",
        dimension="dim:forged_source_axis",
        value="synthetic source on a different dimension axis",
    )
    cross_dimension = _commit_read_admission_summary(
        store,
        object_id="sum_forged_cross_dimension_target",
        subject_id="user_1",
        dimension="dim:forged_target_axis",
        granularity="week",
        source_refs=(foreign_axis_source,),
        generated_at=generated_at,
    )

    # 2) A complete graph still fails when a week Summary cites another week
    # Summary: the read path independently enforces strict bottom-up scale order.
    same_scale_axis = "dim:forged_same_scale_axis"
    same_scale_source = _commit_read_admission_observation(
        store,
        object_id="obs_forged_same_scale_source",
        subject_id="user_1",
        dimension=same_scale_axis,
        value="synthetic source for same-scale nested summary",
    )
    same_scale_child = _commit_read_admission_summary(
        store,
        object_id="sum_forged_same_scale_child",
        subject_id="user_1",
        dimension=same_scale_axis,
        granularity="week",
        source_refs=(same_scale_source,),
        generated_at=generated_at,
    )
    same_scale_parent = _commit_read_admission_summary(
        store,
        object_id="sum_forged_same_scale_parent",
        subject_id="user_1",
        dimension=same_scale_axis,
        granularity="week",
        source_refs=(same_scale_child,),
        generated_at=generated_at + timedelta(minutes=1),
    )

    # 3) A parent pins revision 1 of a child that now has a stale revision 2.
    stale_axis = "dim:forged_noncurrent_child_axis"
    stale_source = _commit_read_admission_observation(
        store,
        object_id="obs_forged_noncurrent_child_source",
        subject_id="user_1",
        dimension=stale_axis,
        value="synthetic source for superseded child summary",
    )
    child_v1 = _commit_read_admission_summary(
        store,
        object_id="sum_forged_noncurrent_child",
        subject_id="user_1",
        dimension=stale_axis,
        granularity="day",
        source_refs=(stale_source,),
        generated_at=generated_at,
        revision=1,
    )
    stale_parent = _commit_read_admission_summary(
        store,
        object_id="sum_forged_noncurrent_parent",
        subject_id="user_1",
        dimension=stale_axis,
        granularity="week",
        source_refs=(child_v1,),
        generated_at=generated_at + timedelta(minutes=1),
    )
    child_v2 = _commit_read_admission_summary(
        store,
        object_id="sum_forged_noncurrent_child",
        subject_id="user_1",
        dimension=stale_axis,
        granularity="day",
        source_refs=(stale_source,),
        generated_at=generated_at + timedelta(minutes=2),
        summary_status="stale",
        revision=2,
    )

    targets = (cross_dimension, same_scale_parent, stale_parent)
    for target in targets:
        edges = admission._dependencies(
            subject_id="user_1",
            dependency_type="summary_uses_source",
            dependent_ref=target,
        )
        assert edges, "the forged Summary must have a real Dependency edge, not a missing-edge failure"
        declared = store.get_payload(target.object_id, revision=target.revision)["source_refs"]
        assert len(edges) == len(declared)

    assert child_v2.revision == 2
    assert not admission.is_admitted(
        cross_dimension.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(cross_dimension.object_id, revision=cross_dimension.revision),
    )
    assert not admission.is_admitted(
        same_scale_parent.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(same_scale_parent.object_id, revision=same_scale_parent.revision),
    )
    assert not admission.is_admitted(
        stale_parent.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(stale_parent.object_id, revision=stale_parent.revision),
    )
    assert not admission.is_admitted(
        child_v2.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(child_v2.object_id, revision=child_v2.revision),
    )


def test_read_admission_keeps_ai_self_maintenance_daily_digest_exceptions_and_owner_isolation(tmp_path):
    from aios_core.cleaning.admission import AI_SELF_MAINTENANCE_DIMENSION

    store = SQLiteWorldStore(tmp_path / "summary-read-admission-exceptions.sqlite")
    generated_at = DAY + timedelta(days=1)
    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1", "ai_agent_self"),
        summary_subject_ids=("user_1", "ai_agent_self"),
    )

    # AI Self Maintenance is deliberately User-readable only through AI-Self-owned
    # dim:ai_self source records; ordinary cross-owner summaries remain forbidden.
    ai_self_maintenance_source = _commit_read_admission_observation(
        store,
        object_id="obs_ai_self_maintenance_exception",
        subject_id="ai_agent_self",
        dimension="dim:ai_self",
        value="synthetic AI Self maintenance source",
    )
    maintenance_summary = _commit_read_admission_summary(
        store,
        object_id="sum_ai_self_maintenance_exception",
        subject_id="user_1",
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="day",
        source_refs=(ai_self_maintenance_source,),
        generated_at=generated_at,
    )

    # Build two independently valid day summaries in distinct Worlds/dimensions;
    # the Daily Digest exception may aggregate those pinned day summaries only.
    user_digest_source = _commit_read_admission_observation(
        store,
        object_id="obs_daily_digest_user_dimension",
        subject_id="user_1",
        dimension="dim:work",
        value="synthetic User work dimension source",
    )
    ai_digest_source = _commit_read_admission_observation(
        store,
        object_id="obs_daily_digest_ai_self_dimension",
        subject_id="ai_agent_self",
        dimension="dim:ai_self",
        value="synthetic AI Self dimension source for digest",
    )
    user_day_summary = _commit_read_admission_summary(
        store,
        object_id="sum_daily_digest_user_day",
        subject_id="user_1",
        dimension="dim:work",
        granularity="day",
        source_refs=(user_digest_source,),
        generated_at=generated_at,
    )
    ai_day_summary = _commit_read_admission_summary(
        store,
        object_id="sum_daily_digest_ai_self_day",
        subject_id="ai_agent_self",
        dimension="dim:ai_self",
        granularity="day",
        source_refs=(ai_digest_source,),
        generated_at=generated_at,
    )
    daily_digest = _commit_read_admission_summary(
        store,
        object_id="sum_daily_digest_exception",
        subject_id="user_1",
        dimension="dim:daily_digest",
        granularity="day",
        source_refs=(user_day_summary, ai_day_summary),
        generated_at=generated_at + timedelta(minutes=1),
        dependency_type="digest_uses_day_summary",
        summary_kind="cross_dimension_daily_digest",
    )

    # A normal single-dimension User Summary cannot launder a same-dimension
    # Observation owned by AI Self, even though both owners are in the audit scope.
    user_owner_source = _commit_read_admission_observation(
        store,
        object_id="obs_owner_isolation_user_source",
        subject_id="user_1",
        dimension="dim:owner_isolation_axis",
        value="synthetic User-owned owner isolation source",
    )
    ai_owner_source = _commit_read_admission_observation(
        store,
        object_id="obs_owner_isolation_ai_source",
        subject_id="ai_agent_self",
        dimension="dim:owner_isolation_axis",
        value="synthetic AI Self-owned owner isolation source",
    )
    mixed_owner_summary = _commit_read_admission_summary(
        store,
        object_id="sum_forged_owner_mixed_summary",
        subject_id="user_1",
        dimension="dim:owner_isolation_axis",
        granularity="day",
        source_refs=(user_owner_source, ai_owner_source),
        generated_at=generated_at + timedelta(minutes=2),
    )

    # A User-owned source cannot masquerade as an AI-self maintenance source,
    # even when its declared dimension string matches the AI-self source dimension.
    non_ai_self_source = _commit_read_admission_observation(
        store,
        object_id="obs_non_ai_self_maintenance_source",
        subject_id="user_1",
        dimension="dim:ai_self",
        value="synthetic_test_only non-AI-self source must not enter AI-self maintenance",
    )
    non_ai_self_summary = _commit_read_admission_summary(
        store,
        object_id="sum_non_ai_self_maintenance_source",
        subject_id="user_1",
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="day",
        source_refs=(non_ai_self_source,),
        generated_at=generated_at + timedelta(minutes=1),
    )

    # The AI-self subject is shared: an explicit owner tag for user_2 must not
    # be laundered into the user_1-readable maintenance Summary.
    cross_owner_time = DAY + timedelta(hours=8)
    cross_owner_ai_source = Observation(
        object_id="obs_cross_owner_ai_self_maintenance_source",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(cross_owner_time),
        learned_at=cross_owner_time,
        recorded_at=cross_owner_time,
        created_by="test.summary-read-admission-fixture",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only AI-self source owned by user_2",
        metadata={
            "dimension": "dim:ai_self",
            "ai_self_owner_id": "user_2",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [cross_owner_ai_source],
        OperationRequest(
            operation_name="test.seed.cross_owner_ai_self_maintenance_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed explicitly user_2-owned synthetic AI-self source",
            idempotency_key="test:cross-owner-ai-self-maintenance-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    cross_owner_summary = _commit_read_admission_summary(
        store,
        object_id="sum_cross_owner_ai_self_maintenance_source",
        subject_id="user_1",
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="day",
        source_refs=(ObjectRef(object_id=cross_owner_ai_source.object_id, revision=1),),
        generated_at=generated_at + timedelta(minutes=2),
    )

    assert admission.is_admitted(
        maintenance_summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(maintenance_summary.object_id, revision=maintenance_summary.revision),
    )
    assert admission.is_admitted(
        daily_digest.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(daily_digest.object_id, revision=daily_digest.revision),
    )
    assert not admission.is_admitted(
        mixed_owner_summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(mixed_owner_summary.object_id, revision=mixed_owner_summary.revision),
    )
    assert not admission.is_admitted(
        non_ai_self_summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(non_ai_self_summary.object_id, revision=non_ai_self_summary.revision),
    )
    assert not admission.is_admitted(
        cross_owner_summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(cross_owner_summary.object_id, revision=cross_owner_summary.revision),
    )



def test_summary_scheduler_respects_dynamic_dimension_lifecycle_on_default_and_explicit_paths(
    tmp_path,
):
    from aios_core.contracts.enums import DimensionLifecycle
    from aios_core.dimensions import (
        DimensionProposalRequest,
        DimensionRegistryService,
        DimensionTransitionRequest,
    )

    dimension = "dim:synthetic_summary_lifecycle"
    store = SQLiteWorldStore(tmp_path / "summary-dimension-lifecycle.sqlite")
    source = Observation(
        object_id="obs_summary_dimension_lifecycle_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=9)),
        learned_at=DAY + timedelta(hours=9),
        recorded_at=DAY + timedelta(hours=9),
        created_by="test.summary-dimension-lifecycle",
        source_kind="test_external",
        modality="text",
        value="Synthetic observation for a dynamic summary lifecycle axis.",
        metadata={"dimension": dimension},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.summary_dimension_lifecycle_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic source in a registered dynamic candidate axis",
            idempotency_key="test:summary-dimension-lifecycle-source",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    definition = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="Synthetic summary lifecycle axis",
            description="An integration-test-only dynamic observation axis.",
            data_shape="evidence_grounded_time_series",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="The source dimension records facts; this registered axis is separately evaluated.",
            continuity_rationale="Later observations can extend this axis after trial begins.",
            user_value_rationale="It checks that summaries follow explicit dimension lifecycle.",
            maintenance_cost_rationale="Only accepted operational lifecycle states receive maintenance.",
            confidence=0.8,
        ),
        proposed_at=DAY + timedelta(hours=10),
    )
    assert definition.lifecycle == DimensionLifecycle.CANDIDATE.value

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: f"synthetic summary for {prepared.dimension}",
        subject_id="user_1",
    )
    assert dimension not in scheduler.active_dimensions()
    candidate_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(dimension,),
    )
    assert candidate_run.attempted_jobs == ()
    assert candidate_run.commits == ()

    service = DimensionSummaryService(store=store, index=index, subject_id="user_1")
    with pytest.raises(ValueError, match="Summary maintenance requires"):
        service.prepare(
            dimension=dimension,
            granularity="day",
            window_start=DAY,
            window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        )

    trial = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic lifecycle fixture enters operational trial.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(hours=11),
    )
    assert trial.new_lifecycle == DimensionLifecycle.TRIAL.value
    assert dimension in scheduler.active_dimensions()
    prepared_while_trial = service.prepare(
        dimension=dimension,
        granularity="day",
        window_start=DAY,
        window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
    )
    trial_run = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(dimension,),
    )
    assert trial_run.failed == ()
    assert len(trial_run.commits) == 1
    stored_summary = store.get_payload(
        trial_run.commits[0].object_id,
        revision=trial_run.commits[0].revision,
    )
    assert stored_summary["metadata"]["dimension"] == dimension
    assert stored_summary["summary_status"] == "current"

    dormant = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=definition.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.DORMANT,
            reason="Synthetic lifecycle fixture pauses summary maintenance.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=DAY + timedelta(days=2, minutes=1),
    )
    assert dormant.new_lifecycle == DimensionLifecycle.DORMANT.value
    with pytest.raises(ValueError, match="Summary maintenance requires"):
        service.commit(
            prepared_while_trial,
            content="A stale prepared summary must not cross the Dormant lifecycle boundary.",
            generated_at=DAY + timedelta(days=2, minutes=2),
        )
    assert dimension not in scheduler.active_dimensions()
    dormant_run = scheduler.run_due(
        now=DAY + timedelta(days=3),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(dimension,),
    )
    assert dormant_run.attempted_jobs == ()
    assert dormant_run.commits == ()
    with pytest.raises(ValueError, match="Summary maintenance requires"):
        service.prepare(
            dimension=dimension,
            granularity="day",
            window_start=DAY,
            window_end=DAY + timedelta(days=1) - timedelta(microseconds=1),
        )

def test_source_admission_storage_failure_does_not_poison_same_revision_cache(
    tmp_path,
    monkeypatch,
):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index, _ = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    prepared = _summary_window(service)
    committed = service.commit(
        prepared,
        content="Synthetic summary with a complete durable provenance closure.",
        generated_at=DAY + timedelta(hours=23),
    )
    summary_payload = store.get_payload(committed.object_id)
    source_ref = summary_payload["source_refs"][0]
    source_id = source_ref["object_id"]
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    world_revision = store.current_world_revision()
    original_get_payload = store.get_payload

    def fail_one_source(object_id, **kwargs):
        if object_id == source_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic transient SQLite read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_one_source)
    with pytest.raises(StoreError) as caught:
        admission.is_admitted(
            committed.object_id,
            ObjectType.SUMMARY.value,
            summary_payload,
        )
    assert caught.value.code is ErrorCode.STORAGE_FAILURE
    assert store.current_world_revision() == world_revision
    assert (committed.object_id, committed.revision) not in (
        admission._summary_exclusion_cache
    )

    # Restore reads without advancing the World revision. The same admission
    # instance must re-evaluate the closure instead of replaying a cached reject.
    monkeypatch.setattr(store, "get_payload", original_get_payload)
    assert admission.is_admitted(
        committed.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    )
    assert admission._world_revision == world_revision
    assert admission._summary_exclusion_cache[
        (committed.object_id, committed.revision)
    ] is False

def test_source_admission_missing_pinned_source_still_fails_closed(tmp_path, monkeypatch):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index, _ = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    committed = service.commit(
        _summary_window(service),
        content="Synthetic summary whose exact pinned source is reported missing.",
        generated_at=DAY + timedelta(hours=23),
    )
    summary_payload = store.get_payload(committed.object_id)
    source_id = summary_payload["source_refs"][0]["object_id"]
    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    original_get_payload = store.get_payload

    def missing_one_source(object_id, **kwargs):
        if object_id == source_id:
            raise StoreError(
                ErrorCode.NOT_FOUND,
                "synthetic pinned source is missing",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", missing_one_source)
    assert admission.is_admitted(
        committed.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    ) is False
    assert admission._summary_exclusion_cache[
        (committed.object_id, committed.revision)
    ] is True

def test_source_admission_storage_failures_propagate_through_evidence_and_claim_closures(
    tmp_path,
    monkeypatch,
):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store, index, _ = _seed(tmp_path)
    source = _commit_observation(
        store,
        object_id="obs_admission_nested_storage_failure",
        value="Synthetic source for nested EvidenceSet and Claim admission.",
        occurred_at=DAY + timedelta(hours=11),
    )
    receipt = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic Claim grounded in a pinned EvidenceSet.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.91,
            dimension=INTERACTION_DIMENSION,
        ),
        learned_at=DAY + timedelta(hours=11, minutes=1),
    )
    claim_payload = store.get_payload(receipt.claim_id)
    evidence_ref = claim_payload["support_evidence_set_refs"][0]
    evidence_payload = store.get_payload(
        evidence_ref["object_id"],
        revision=evidence_ref["revision"],
    )
    original_get_payload = store.get_payload
    world_revision = store.current_world_revision()

    # Exercise the EvidenceSet branch: a temporary source read failure must
    # propagate and must not be cached as a permanently excluded EvidenceSet.
    evidence_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    )

    def fail_observation(object_id, **kwargs):
        if object_id == source.object_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic nested EvidenceSet source read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_observation)
    with pytest.raises(StoreError) as evidence_error:
        evidence_admission.is_admitted(
            evidence_ref["object_id"],
            ObjectType.EVIDENCE_SET.value,
            evidence_payload,
        )
    assert evidence_error.value.code is ErrorCode.STORAGE_FAILURE
    assert (
        evidence_ref["object_id"],
        evidence_ref["revision"],
    ) not in evidence_admission._evidence_exclusion_cache
    assert store.current_world_revision() == world_revision

    monkeypatch.setattr(store, "get_payload", original_get_payload)
    assert evidence_admission.is_admitted(
        evidence_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        evidence_payload,
    )
    assert evidence_admission._evidence_exclusion_cache[
        (evidence_ref["object_id"], evidence_ref["revision"])
    ] is False

    # Exercise the Claim branch independently: failing while following its
    # support_evidence_set_refs must not poison the Claim exclusion cache.
    claim_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    )

    def fail_evidence_set(object_id, **kwargs):
        if object_id == evidence_ref["object_id"]:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic Claim support EvidenceSet read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_evidence_set)
    with pytest.raises(StoreError) as claim_error:
        claim_admission.is_admitted(
            receipt.claim_id,
            ObjectType.CLAIM.value,
            claim_payload,
        )
    assert claim_error.value.code is ErrorCode.STORAGE_FAILURE
    assert (receipt.claim_id, claim_payload["revision"]) not in (
        claim_admission._claim_exclusion_cache
    )
    assert store.current_world_revision() == world_revision

    monkeypatch.setattr(store, "get_payload", original_get_payload)
    assert claim_admission.is_admitted(
        receipt.claim_id,
        ObjectType.CLAIM.value,
        claim_payload,
    )
    assert claim_admission._claim_exclusion_cache[
        (receipt.claim_id, claim_payload["revision"])
    ] is False

def test_reality_ingest_to_dimension_review_summary_and_post_restart_chat_recall(tmp_path):
    """Synthetic vertical closure from adapter boundary to a later chat read."""
    db = tmp_path / "reality-dimension-summary-chat.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    dimension = "dim:synthetic_reality_summary_e2e"
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic ingestion runtime"),
        dimension_summary_handler=lambda prepared: (
            f"synthetic durable summary for {prepared.dimension}: "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
    )
    adapter = SourceAdapterSpec(
        adapter_id="synthetic.reality.summary.e2e.v1",
        source_kind="project_note",
        dimension=dimension,
        source_class=SourceClass.USER,
        default_modality="text",
        schema_version="synthetic-v1",
    )

    anchor = runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="dimension-anchor-001",
            occurred_at=DAY + timedelta(hours=8),
            received_at=DAY + timedelta(hours=8),
            value="synthetic dimension registration anchor 8d4c",
        ),
    )
    anchor_ref = ObjectRef(object_id=anchor.observation_id, revision=1)

    registry = DimensionRegistryService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    proposal = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="Synthetic Reality summary E2E dimension",
            description="A test-only registered axis fed by the Reality adapter.",
            data_shape="evidence_grounded_temporal_observations",
            evidence_refs=(anchor_ref,),
            why_existing_dimensions_are_insufficient=(
                "The test needs a distinct registered axis to exercise lifecycle-gated summaries."
            ),
            continuity_rationale=(
                "Subsequent Reality records extend this exact synthetic observation track."
            ),
            user_value_rationale=(
                "The integration test verifies that valid source memory reaches later chat."
            ),
            maintenance_cost_rationale=(
                "Only a single closed daily summary is generated for this test window."
            ),
            confidence=0.9,
        ),
        proposed_at=DAY + timedelta(hours=8, minutes=1),
    )
    assert proposal.lifecycle == DimensionLifecycle.CANDIDATE.value

    transition = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic integration fixture enables summary maintenance.",
            evidence_refs=(anchor_ref,),
        ),
        changed_at=DAY + timedelta(hours=8, minutes=2),
    )
    assert transition.new_lifecycle == DimensionLifecycle.TRIAL.value

    valid = runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="valid-memory-001",
            occurred_at=DAY + timedelta(hours=9),
            received_at=DAY + timedelta(hours=9),
            value="synthetic_reality_good_anchor_7fa valid durable project fact",
        ),
    )
    valid_ref = ObjectRef(object_id=valid.observation_id, revision=1)
    noise = runtime.reality_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="transient-noise-001",
            occurred_at=DAY + timedelta(hours=10),
            received_at=DAY + timedelta(hours=10),
            value="synthetic_reality_noise_beacon_82f transient expired promotion",
        ),
    )
    noise_ref = ObjectRef(object_id=noise.observation_id, revision=1)

    # Invalid adapter payloads create an auditable failure Observation but do
    # not become facts in the registered dimension or summary source closure.
    invalid = runtime.reality_ingest.ingest_mapping(
        adapter,
        {
            "external_record_id": "invalid-binary-001",
            "external_revision": "1",
            "occurred_at": DAY + timedelta(hours=11),
            "received_at": DAY + timedelta(hours=11),
            "value": b"synthetic-invalid-binary-payload",
        },
        failure_time=DAY + timedelta(hours=11),
    )
    assert invalid.audit_observation_id
    invalid_audit = store.get_payload(invalid.audit_observation_id, revision=1)
    assert invalid_audit["metadata"]["dimension"] == AUDIT_DIMENSION
    assert invalid_audit["metadata"]["source_dimension"] == dimension
    assert invalid_audit["modality"] == "adapter_failure"

    # The noise is a valid fact at ingestion time. An evidence-backed Claim and
    # an independent garbage review later exclude only that exact source ref.
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic transient promotion was not durable memory.",
            evidence_refs=(noise_ref,),
            confidence=0.94,
            dimension=dimension,
        ),
        learned_at=DAY + timedelta(hours=10, minutes=1),
    )
    garbage = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate_ref = garbage.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(noise_ref,),
        candidate_reason="Synthetic one-off expired promotion has no durable value.",
        submitted_at=DAY + timedelta(hours=12),
    )
    decision = garbage.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="Independent synthetic review confirms transient non-durable noise.",
        reviewed_at=DAY + timedelta(hours=13),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert decision.review_state.value == "confirmed"
    assert store.get_payload(noise.observation_id, revision=1)["value"].startswith(
        "synthetic_reality_noise_beacon_82f"
    )
    assert store.get_payload(invalid.audit_observation_id, revision=1)["metadata"][
        "dimension"
    ] == AUDIT_DIMENSION

    # Real runtime scheduler reads the registered dimension, rechecks source
    # admission, and persists a Summary with only admitted pinned source refs.
    scheduled = runtime.run_due_dimension_summaries(
        # The scheduler selects the previous closed DAY window.
        now=DAY + timedelta(days=1),
        scales=(SummaryScale.DAY,),
        dimensions=(dimension,),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert scheduled.commits
    summaries = [
        store.get_payload(item.object_id, revision=item.revision)
        for item in scheduled.commits
    ]
    user_summary = next(
        item for item in summaries
        if item["subject_id"] == "user_1"
        and item["metadata"].get("dimension") == dimension
    )
    summary_refs = {
        (item["object_id"], item["revision"])
        for item in user_summary["source_refs"]
    }
    assert (anchor_ref.object_id, anchor_ref.revision) in summary_refs
    assert (valid_ref.object_id, valid_ref.revision) in summary_refs
    assert (noise_ref.object_id, noise_ref.revision) not in summary_refs
    assert not any(
        item["object_id"] == invalid.audit_observation_id
        for item in user_summary["source_refs"]
    )
    assert "synthetic_reality_good_anchor_7fa" in user_summary["content"]
    assert "synthetic_reality_noise_beacon_82f" not in user_summary["content"]

    # Re-open the durable World and index, then prove that an ordinary later
    # chat tool invocation can retrieve the current Summary while excluding the
    # reviewed source and the mechanical invalid-input audit.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    reopened_registry = DimensionRegistryService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_1",
    )
    reopened_definition = reopened_registry.find_by_key(dimension)
    assert reopened_definition is not None
    assert reopened_definition.lifecycle == DimensionLifecycle.TRIAL
    observed_searches: list[list[dict]] = []

    def chat_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "synthetic_reality_good_anchor_7fa",
                            "limit": 20,
                        },
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        observed_searches.append(list(result.data))
        return ModelDirective(response="synthetic post-restart memory recall completed")

    chat_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=chat_model,
        dimension_summary_handler=lambda _prepared: "unused synthetic chat scheduler",
        subject_id="user_1",
    )
    chat = chat_runtime.run_turn(
        session_id="synthetic-reality-summary-post-restart-chat",
        turn_index=1,
        user_input="Please retrieve synthetic_reality_good_anchor_7fa from durable memory.",
        current_topic=dimension,
        occurred_at=DAY + timedelta(days=3),
    )
    assert chat.runtime.response == "synthetic post-restart memory recall completed"
    assert len(observed_searches) == 1
    retrieved_ids = {item["object_id"] for item in observed_searches[0]}
    assert user_summary["object_id"] in retrieved_ids
    assert noise.observation_id not in retrieved_ids
    assert invalid.audit_observation_id not in retrieved_ids
    assert reopened_store.get_payload(user_summary["object_id"], revision=1)[
        "summary_status"
    ] == "current"


def test_imported_summary_recursively_rejects_confirmed_garbage_claim_child_after_rebuild(tmp_path):
    db = tmp_path / "summary-nested-claim-provenance.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    noise = _commit_read_admission_observation(
        store,
        object_id="obs_nested_summary_garbage_source",
        subject_id="user_1",
        dimension="dim:nested_summary_claim_closure",
        value="synthetic one-off noise later confirmed as garbage",
    )
    writer = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    garbage_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="A review-only Claim submitted to the garbage audit.",
            evidence_refs=(noise,),
            confidence=0.95,
            dimension="dim:nested_summary_claim_closure",
        ),
        learned_at=DAY + timedelta(hours=9),
    )

    # The still-active Claim is deliberately backed by a nested EvidenceSet
    # closure: Claim -> outer EvidenceSet -> inner EvidenceSet -> Observation.
    # A direct Claim->EvidenceSet admission check is insufficient here.
    inner_at = DAY + timedelta(hours=9, minutes=1)
    inner_evidence = EvidenceSet(
        object_id="evs_nested_summary_inner",
        subject_id="user_1",
        occurred=TemporalExtent.point(inner_at),
        learned_at=inner_at,
        recorded_at=inner_at,
        created_by="test.summary-read-admission-fixture",
        purpose="Synthetic inner evidence set that pins the noise Observation.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=inner_at,
            world_revision=int(store.current_world_revision()),
        ),
        member_refs=[noise],
        selection_method="synthetic_nested_claim_closure.v1",
    )
    inner_ref = ObjectRef(object_id=inner_evidence.object_id, revision=1)
    outer_at = DAY + timedelta(hours=9, minutes=2)
    outer_evidence = EvidenceSet(
        object_id="evs_nested_summary_outer",
        subject_id="user_1",
        occurred=TemporalExtent.point(outer_at),
        learned_at=outer_at,
        recorded_at=outer_at,
        created_by="test.summary-read-admission-fixture",
        purpose="Synthetic outer evidence set that pins the inner EvidenceSet.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=outer_at,
            world_revision=int(store.current_world_revision()),
        ),
        member_refs=[inner_ref],
        selection_method="synthetic_nested_claim_closure.v1",
    )
    outer_ref = ObjectRef(object_id=outer_evidence.object_id, revision=1)
    store.commit(
        [inner_evidence, outer_evidence],
        OperationRequest(
            operation_name="test.seed.nested_claim_evidence_sets",
            expected_world_revision=store.current_world_revision(),
            reason="seed explicitly synthetic nested evidence provenance",
            idempotency_key="test:summary-nested-claim-evidence-sets",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    claim_at = DAY + timedelta(hours=9, minutes=3)
    active_claim = Claim(
        object_id="clm_active_nested_summary_garbage_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(claim_at),
        learned_at=claim_at,
        recorded_at=claim_at,
        created_by="test.summary-read-admission-fixture",
        claimant_id="synthetic_test_claimant",
        claim_type=ClaimType.FACT,
        content="A still-active synthetic Claim whose nested support is later rejected.",
        asserted_at=claim_at,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=0.93,
        support_evidence_set_refs=[outer_ref],
        metadata={"dimension": "dim:nested_summary_claim_closure", "synthetic_test_only": True},
    )
    store.commit(
        [active_claim],
        OperationRequest(
            operation_name="test.seed.active_claim_with_nested_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed active synthetic Claim with nested pinned EvidenceSet support",
            idempotency_key="test:active-claim-nested-evidence-support",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    active_claim_ref = ObjectRef(object_id=active_claim.object_id, revision=1)
    forged = _commit_read_admission_summary(
        store,
        object_id="sum_imported_nested_claim_garbage",
        subject_id="user_1",
        dimension="dim:nested_summary_claim_closure",
        granularity="day",
        source_refs=(active_claim_ref,),
        generated_at=DAY + timedelta(hours=10),
    )

    # Confirm the shared leaf as garbage through a different Claim's real
    # two-pass audit/retraction path. The nested EvidenceSets and direct Summary
    # child remain current, isolating recursive Claim->EvidenceSet closure.
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(noise,),
        candidate_reason="synthetic transient source used only for this adversarial test",
        submitted_at=DAY + timedelta(hours=11),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent synthetic second pass confirms non-durable noise",
        reviewed_at=DAY + timedelta(hours=12),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert result.review_state.value == "confirmed"
    assert store.get_payload(active_claim.object_id)["status"] == "active"
    assert store.get_payload(active_claim.object_id)["revision"] == 1
    assert store.get_payload(garbage_claim.claim_id)["status"] == "retracted"
    assert store.get_payload(noise.object_id, revision=1)["value"].startswith(
        "synthetic one-off noise"
    )

    # The forged Summary has a complete direct dependency edge and a current
    # revision, but its nested Claim->EvidenceSet->EvidenceSet->Observation
    # closure is tainted.
    index.rebuild()
    summary_payload = store.get_payload(forged.object_id, revision=forged.revision)
    admission = GarbageSourceAdmission(
        store=SQLiteWorldStore(db),
        subject_ids=("user_1",),
    )
    assert admission.is_admitted(
        forged.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    ) is False

    # Rebuild the disposable search projection, restart the runtime over the
    # durable SQLite World, and verify the same forged Summary cannot cross
    # the model-facing chat retrieval boundary.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    observed: list[list[dict]] = []

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "synthetic read-admission fixture",
                            "limit": 20,
                        },
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        observed.append(list(result.data))
        return ModelDirective(response="synthetic nested provenance checked")

    runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=model,
        subject_id="user_1",
    )
    outcome = runtime.run_turn(
        session_id="summary-nested-claim-provenance-restart",
        turn_index=1,
        user_input="Search synthetic read-admission fixture memory.",
        current_topic="synthetic read-admission fixture",
        occurred_at=DAY + timedelta(days=2),
    )
    assert outcome.runtime.response == "synthetic nested provenance checked"
    assert len(observed) == 1
    assert forged.object_id not in {item["object_id"] for item in observed[0]}



def test_summary_claim_evidence_closure_traverses_event_anchor_to_confirmed_garbage(tmp_path):
    db = tmp_path / "summary-event-anchor-nested-evidence.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    noise = _commit_read_admission_observation(
        store,
        object_id="obs_event_anchor_nested_garbage",
        subject_id="user_1",
        dimension="dim:event_anchor_nested_closure",
        value="synthetic transient noise reachable only through EventAnchor evidence refs",
    )

    writer = CognitionWritebackService(store=store, index=index, subject_id="user_1")
    garbage_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="Synthetic review-only Claim for the EventAnchor closure test.",
            evidence_refs=(noise,),
            confidence=0.95,
            dimension="dim:event_anchor_nested_closure",
        ),
        learned_at=DAY + timedelta(hours=8, minutes=1),
    )

    inner_at = DAY + timedelta(hours=8, minutes=2)
    inner_evidence = EvidenceSet(
        object_id="evs_event_anchor_inner_garbage",
        subject_id="user_1",
        occurred=TemporalExtent.point(inner_at),
        learned_at=inner_at,
        recorded_at=inner_at,
        created_by="test.summary-read-admission-fixture",
        purpose="Synthetic EventAnchor evidence leaf set.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=inner_at,
            world_revision=int(store.current_world_revision()),
        ),
        member_refs=[noise],
        selection_method="synthetic_event_anchor_nested_closure.v1",
    )
    inner_ref = ObjectRef(object_id=inner_evidence.object_id, revision=1)
    store.commit(
        [inner_evidence],
        OperationRequest(
            operation_name="test.seed.event_anchor_inner_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic inner EvidenceSet for EventAnchor provenance",
            idempotency_key="test:event-anchor-inner-evidence",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    event_at = DAY + timedelta(hours=8, minutes=3)
    event = EventAnchor(
        object_id="evt_summary_nested_garbage",
        subject_id="user_1",
        occurred=TemporalExtent.point(event_at),
        learned_at=event_at,
        recorded_at=event_at,
        created_by="test.summary-read-admission-fixture",
        title="Synthetic EventAnchor with nested evidence",
        interpretation="This synthetic event pins an EvidenceSet whose leaf is later confirmed garbage.",
        evidence_set_refs=[inner_ref],
        confidence=0.91,
        metadata={"dimension": "dim:event_anchor_nested_closure", "synthetic_test_only": True},
    )
    event_ref = ObjectRef(object_id=event.object_id, revision=1)
    outer_at = DAY + timedelta(hours=8, minutes=4)
    outer_evidence = EvidenceSet(
        object_id="evs_event_anchor_outer",
        subject_id="user_1",
        occurred=TemporalExtent.point(outer_at),
        learned_at=outer_at,
        recorded_at=outer_at,
        created_by="test.summary-read-admission-fixture",
        purpose="Synthetic outer EvidenceSet that cites the EventAnchor.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=outer_at,
            world_revision=int(store.current_world_revision()),
        ),
        member_refs=[event_ref],
        selection_method="synthetic_event_anchor_nested_closure.v1",
    )
    outer_ref = ObjectRef(object_id=outer_evidence.object_id, revision=1)
    store.commit(
        [event, outer_evidence],
        OperationRequest(
            operation_name="test.seed.event_anchor_outer_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic EventAnchor -> EvidenceSet provenance",
            idempotency_key="test:event-anchor-outer-evidence",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    claim_at = DAY + timedelta(hours=8, minutes=5)
    active_claim = Claim(
        object_id="clm_event_anchor_nested_garbage",
        subject_id="user_1",
        occurred=TemporalExtent.point(claim_at),
        learned_at=claim_at,
        recorded_at=claim_at,
        created_by="test.summary-read-admission-fixture",
        claimant_id="synthetic_test_claimant",
        claim_type=ClaimType.FACT,
        content="An active synthetic Claim grounded by the EventAnchor's nested evidence.",
        asserted_at=claim_at,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=0.93,
        support_evidence_set_refs=[outer_ref],
        metadata={"dimension": "dim:event_anchor_nested_closure", "synthetic_test_only": True},
    )
    store.commit(
        [active_claim],
        OperationRequest(
            operation_name="test.seed.event_anchor_active_claim",
            expected_world_revision=store.current_world_revision(),
            reason="seed active synthetic Claim with EventAnchor provenance",
            idempotency_key="test:event-anchor-active-claim",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    forged = _commit_read_admission_summary(
        store,
        object_id="sum_event_anchor_nested_garbage",
        subject_id="user_1",
        dimension="dim:event_anchor_nested_closure",
        granularity="day",
        source_refs=(ObjectRef(object_id=active_claim.object_id, revision=1),),
        generated_at=DAY + timedelta(hours=10),
    )

    # Direct Summary -> EventAnchor provenance must receive the same recursive
    # garbage decision as the indirect Summary -> Claim -> EvidenceSet path.
    direct_event_summary = _commit_read_admission_summary(
        store,
        object_id="sum_direct_event_anchor_nested_garbage",
        subject_id="user_1",
        dimension="dim:event_anchor_nested_closure",
        granularity="day",
        source_refs=(event_ref,),
        generated_at=DAY + timedelta(hours=10, minutes=1),
    )

    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(noise,),
        candidate_reason="synthetic transient source used only for this adversarial test",
        submitted_at=DAY + timedelta(hours=11),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent synthetic second pass confirms non-durable noise",
        reviewed_at=DAY + timedelta(hours=12),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert result.review_state.value == "confirmed"
    assert store.get_payload(active_claim.object_id)["status"] == "active"
    assert store.get_payload(active_claim.object_id)["revision"] == 1

    index.rebuild()
    reopened = SQLiteWorldStore(db)
    admission = GarbageSourceAdmission(store=reopened, subject_ids=("user_1",))
    assert admission.is_admitted(
        outer_evidence.object_id,
        ObjectType.EVIDENCE_SET.value,
        reopened.get_payload(outer_evidence.object_id),
    ) is False
    assert admission.is_admitted(
        event.object_id,
        ObjectType.EVENT.value,
        reopened.get_payload(event.object_id),
    ) is False
    assert admission.is_admitted(
        active_claim.object_id,
        ObjectType.CLAIM.value,
        reopened.get_payload(active_claim.object_id),
    ) is False
    summary_payload = reopened.get_payload(forged.object_id, revision=forged.revision)
    assert admission.is_admitted(
        forged.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    ) is False
    direct_summary_payload = reopened.get_payload(
        direct_event_summary.object_id,
        revision=direct_event_summary.revision,
    )
    assert admission.is_admitted(
        direct_event_summary.object_id,
        ObjectType.SUMMARY.value,
        direct_summary_payload,
    ) is False

    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    observed: list[list[dict]] = []

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "synthetic EventAnchor nested closure", "limit": 20},
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        observed.append(list(result.data))
        return ModelDirective(response="synthetic EventAnchor provenance checked")

    runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=model,
        subject_id="user_1",
    )
    outcome = runtime.run_turn(
        session_id="summary-event-anchor-nested-provenance-restart",
        turn_index=1,
        user_input="Search synthetic EventAnchor nested closure memory.",
        current_topic="synthetic EventAnchor nested closure",
        occurred_at=DAY + timedelta(days=2),
    )
    assert outcome.runtime.response == "synthetic EventAnchor provenance checked"
    assert len(observed) == 1
    recalled_ids = {item["object_id"] for item in observed[0]}
    assert forged.object_id not in recalled_ids
    assert direct_event_summary.object_id not in recalled_ids

def test_ai_self_rapport_dimension_summaries_are_scoped_to_target_user(tmp_path):
    db = tmp_path / "ai-self-rapport-summary-owner.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    event_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    tracker_a = AISelfMindTracker(store=store, ai_subject_id="ai_agent_self", user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, ai_subject_id="ai_agent_self", user_subject_id="user_2")
    promise_a = tracker_a.record_promise(description="synthetic test-only Summary owner A promise.", committed_at=event_at)
    promise_b = tracker_b.record_promise(description="synthetic test-only Summary owner B promise.", committed_at=event_at)
    owner_b_observation = Observation(
        object_id="obs_synthetic_owner_b_rapport_dimension",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(event_at + timedelta(seconds=1)),
        learned_at=event_at + timedelta(seconds=1),
        recorded_at=event_at + timedelta(seconds=1),
        created_by="synthetic_test_only_owner_isolation",
        source_kind="ai_self_cognition",
        modality="text",
        value="synthetic test-only user_2 Rapport observation must stay owner-scoped",
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "ai_self_owner_id": "user_2",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [owner_b_observation],
        OperationRequest(
            operation_name="test.seed.owner_b_rapport_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic user_2-only observation in shared AI-self subject",
            idempotency_key="test:owner-b-rapport-observation",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()
    window = {
        "dimension": "dim:ai_rapport_depth",
        "granularity": "day",
        "window_start": event_at.replace(hour=0, minute=0, second=0, microsecond=0),
        "window_end": event_at.replace(hour=23, minute=59, second=59, microsecond=999999),
    }
    service_a = DimensionSummaryService(
        store=store, index=index, subject_id="ai_agent_self",
        source_subject_ids=("ai_agent_self",), ai_self_owner_id="user_1",
    )
    service_b = DimensionSummaryService(
        store=store, index=index, subject_id="ai_agent_self",
        source_subject_ids=("ai_agent_self",), ai_self_owner_id="user_2",
    )
    prepared_a = service_a.prepare(**window)
    prepared_b = service_b.prepare(**window)
    point_a = tracker_a.dimension_curves.query_points("dim:ai_rapport_depth")[-1]
    point_b = tracker_b.dimension_curves.query_points("dim:ai_rapport_depth")[-1]
    refs_a = {(item.object_id, item.revision) for item in prepared_a.sources}
    refs_b = {(item.object_id, item.revision) for item in prepared_b.sources}
    assert refs_a == {(point_a.object_id, point_a.revision)}
    assert refs_b == {
        (point_b.object_id, point_b.revision),
        (owner_b_observation.object_id, 1),
    }
    summary_a = service_a.commit(prepared_a, content="synthetic test-only shared rapport summary marker; user_1 promise currently active.", generated_at=datetime.now(timezone.utc))
    summary_b = service_b.commit(prepared_b, content="synthetic test-only shared rapport summary marker; user_2 promise remains active.", generated_at=datetime.now(timezone.utc))
    assert store.get_payload("dim:ai_rapport_depth")["lifecycle"] == DimensionLifecycle.ACTIVE
    assert store.get_payload("dim:ai_promises_ledger")["lifecycle"] == DimensionLifecycle.ACTIVE
    assert summary_a.object_id != summary_b.object_id
    payload_a = store.get_payload(summary_a.object_id)
    payload_b = store.get_payload(summary_b.object_id)
    assert payload_a["metadata"]["ai_self_owner_id"] == "user_1"
    assert payload_b["metadata"]["ai_self_owner_id"] == "user_2"
    from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

    admission_a = GarbageSourceAdmission(
        store=store,
        subject_ids=("ai_agent_self",),
        summary_subject_ids=("ai_agent_self",),
    )
    admission_b = GarbageSourceAdmission(
        store=store,
        subject_ids=("ai_agent_self",),
        summary_subject_ids=("ai_agent_self",),
    )
    # Generic source admission validates provenance quality, not reader identity.
    # Identically configured instances accept both valid owner-tagged summaries;
    # the owner-aware gate below performs tenant isolation.
    assert admission_a.is_admitted(summary_a.object_id, ObjectType.SUMMARY.value, payload_a)
    assert admission_a.is_admitted(summary_b.object_id, ObjectType.SUMMARY.value, payload_b)
    assert admission_b.is_admitted(summary_a.object_id, ObjectType.SUMMARY.value, payload_a)
    assert admission_b.is_admitted(summary_b.object_id, ObjectType.SUMMARY.value, payload_b)
    assert ai_self_memory_is_owned_by_user(
        store, summary_a.object_id, ObjectType.SUMMARY.value, payload_a,
        owner_user_id="user_1",
    )
    assert not ai_self_memory_is_owned_by_user(
        store, summary_a.object_id, ObjectType.SUMMARY.value, payload_a,
        owner_user_id="user_2",
    )
    assert ai_self_memory_is_owned_by_user(
        store, summary_b.object_id, ObjectType.SUMMARY.value, payload_b,
        owner_user_id="user_2",
    )
    assert not ai_self_memory_is_owned_by_user(
        store, summary_b.object_id, ObjectType.SUMMARY.value, payload_b,
        owner_user_id="user_1",
    )

    # source_refs is the canonical pinned source container; malformed,
    # unpinned, duplicate and empty variants must fail closed.
    malformed_refs = []
    unpinned = dict(payload_a)
    unpinned["source_refs"] = [dict(ref) for ref in payload_a["source_refs"]]
    unpinned["source_refs"][0]["revision"] = None
    malformed_refs.append(unpinned)
    duplicate = dict(payload_a)
    duplicate["source_refs"] = [
        *[dict(ref) for ref in payload_a["source_refs"]],
        dict(payload_a["source_refs"][0]),
    ]
    malformed_refs.append(duplicate)
    empty = dict(payload_a)
    empty["source_refs"] = []
    malformed_refs.append(empty)
    for malformed in malformed_refs:
        probe = GarbageSourceAdmission(
            store=store,
            subject_ids=("ai_agent_self",),
            summary_subject_ids=("ai_agent_self",),
        )
        assert not probe.is_admitted(
            summary_a.object_id,
            ObjectType.SUMMARY.value,
            malformed,
        )
    assert {(r["object_id"], r["revision"]) for r in payload_a["source_refs"]} == refs_a
    assert {(r["object_id"], r["revision"]) for r in payload_b["source_refs"]} == refs_b

    # Cancel only user_1's Promise. The old curve point remains a valid
    # historical snapshot, while a new owner-pinned point records the offset.
    cancelled = tracker_a.cancel_promise(
        promise_id=promise_a.promise_id,
        cancellation_reason="synthetic test-only owner A Promise cancellation",
        cancelled_at=event_at + timedelta(minutes=1),
    )
    assert cancelled.revision == 2
    assert cancelled.status.value == "cancelled"
    assert store.get_payload(promise_b.promise_id)["revision"] == 1
    index.catch_up()

    point_a_payload = store.get_payload(point_a.object_id, revision=point_a.revision)
    assert service_a._curve_point_is_admissible(
        point_a_payload,
        expected_dimension="dim:ai_rapport_depth",
    ), "historical Promise/Rapport provenance must remain valid after cancellation"
    assert service_a._source_is_admitted(
        point_a.object_id,
        ObjectType.DIMENSION_CURVE_POINT.value,
        point_a_payload,
    ), "historical CurvePoint must remain owner-admitted after cancellation"
    old_point_hits = index.search_mind(
        subject="ai_agent_self",
        dimension="dim:ai_rapport_depth",
        time_range=(window["window_start"], window["window_end"]),
        limit=100,
    ).hits
    assert any(hit.object_id == point_a.object_id for hit in old_point_hits), (
        "index must retain the historical CurvePoint after a later Promise revision"
    )

    refreshed_a = service_a.prepare(**window)
    refreshed_a_refs = {(item.object_id, item.revision) for item in refreshed_a.sources}
    assert (point_a.object_id, point_a.revision) in refreshed_a_refs
    assert len(refreshed_a_refs) == 2
    cancelled_points = [
        item for item in refreshed_a.sources
        if item.object_id != point_a.object_id
    ]
    assert len(cancelled_points) == 1
    cancelled_point_payload = store.get_payload(
        cancelled_points[0].object_id,
        revision=cancelled_points[0].revision,
    )
    assert cancelled_point_payload["metadata"]["ai_self_owner_id"] == "user_1"
    assert cancelled_point_payload["metadata"]["active_promises"] == 0

    summary_scheduler_a = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            "synthetic test-only shared rapport summary marker; "
            f"user_1 Promise cancellation reflected in {len(prepared.sources)} curve snapshots."
        ),
        subject_id="user_1",
        source_subject_ids=("ai_agent_self",),
        ai_self_owner_id="user_1",
    )
    scheduled_refresh_a = summary_scheduler_a.run_due(
        now=event_at + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=10,
    )
    assert scheduled_refresh_a.failed == ()
    refreshed_summary_a = next(
        item for item in scheduled_refresh_a.commits
        if item.object_id == summary_a.object_id
    )
    assert refreshed_summary_a.revision == 3
    # Scheduler appends an auditable STALE revision for the superseded source
    # set, then publishes a new CURRENT revision with both historical and
    # cancellation curve snapshots. Older immutable revisions remain readable
    # only through pinned historical access.
    stale_summary_a = store.get_payload(summary_a.object_id, revision=2)
    assert stale_summary_a["summary_status"] == "stale"
    assert stale_summary_a["source_refs"] == payload_a["source_refs"]
    latest_summary_a = store.get_payload(summary_a.object_id)
    assert latest_summary_a["revision"] == 3
    assert latest_summary_a["summary_status"] == "current"
    latest_a_refs = {
        (item["object_id"], item["revision"])
        for item in latest_summary_a["source_refs"]
    }
    assert latest_a_refs == refreshed_a_refs

    # Audit the dependency graph by exact Summary revision. The old CURRENT
    # revision's original edges remain immutable history; the STALE revision
    # gets one preservation edge per old source, and the rebuilt CURRENT
    # revision gets exactly one summary_uses_source edge per refreshed source.
    dependency_rows = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    def edges_for(summary_id, revision, edge_type):
        return [
            item for item in dependency_rows
            if item.get("dependency_type") == edge_type
            and item.get("dependent_ref") == {
                "object_id": summary_id,
                "revision": revision,
            }
        ]

    stale_edges = edges_for(
        summary_a.object_id,
        stale_summary_a["revision"],
        "stale_summary_preserves_source",
    )
    assert len(stale_edges) == len(payload_a["source_refs"])
    assert {
        (edge["dependency_ref"]["object_id"], edge["dependency_ref"]["revision"])
        for edge in stale_edges
    } == {
        (ref["object_id"], ref["revision"])
        for ref in payload_a["source_refs"]
    }
    assert len({
        (edge["dependency_ref"]["object_id"], edge["dependency_ref"]["revision"])
        for edge in stale_edges
    }) == len(stale_edges)
    assert not edges_for(
        summary_a.object_id,
        stale_summary_a["revision"],
        "summary_uses_source",
    )

    current_edges = edges_for(
        summary_a.object_id,
        latest_summary_a["revision"],
        "summary_uses_source",
    )
    assert len(current_edges) == len(latest_a_refs)
    assert {
        (edge["dependency_ref"]["object_id"], edge["dependency_ref"]["revision"])
        for edge in current_edges
    } == latest_a_refs
    assert len({
        (edge["dependency_ref"]["object_id"], edge["dependency_ref"]["revision"])
        for edge in current_edges
    }) == len(current_edges)
    assert not edges_for(
        summary_a.object_id,
        latest_summary_a["revision"],
        "stale_summary_preserves_source",
    )
    assert all(
        edge["subject_id"] == latest_summary_a["subject_id"]
        for edge in (*stale_edges, *current_edges)
    )
    assert not any(
        (edge["dependency_ref"]["object_id"], edge["dependency_ref"]["revision"])
        in refs_b
        for edge in (*stale_edges, *current_edges)
    )

    # User 2's Promise, point and Summary are not rewritten by user 1's offset.
    assert store.get_payload(promise_b.promise_id)["metadata"]["promise_status"] == "promised"
    assert store.get_payload(summary_b.object_id)["revision"] == 1
    assert {
        (item["object_id"], item["revision"])
        for item in store.get_payload(summary_b.object_id)["source_refs"]
    } == refs_b

    # Reopen the durable World and derived index before model-facing recall.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    recall_at = event_at + timedelta(days=2, minutes=1)

    def recall_for_owner(owner, own_summary_id, foreign_summary_id, expected_revision):
        observed = {"card_ids": set(), "search_ids": set()}

        def model(snapshot):
            observed["card_ids"].update(
                card["object_id"]
                for card in snapshot.cockpit["memory_cards"]
            )
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="search_world",
                            arguments={
                                "query": "synthetic test-only shared rapport summary marker",
                                "limit": 30,
                            },
                        ),
                    )
                )

            assert len(snapshot.capability_history) == 1
            search = snapshot.capability_history[0]
            assert search.ok is True
            observed["search_ids"] = {
                item["object_id"] for item in search.data
            }
            own_rows = [
                item for item in search.data
                if item["object_id"] == own_summary_id
            ]
            # The old STALE revision remains pinned history, but default recall
            # must contain exactly one hit for the latest CURRENT Summary.
            assert len(own_rows) == 1
            assert own_rows[0]["revision"] == expected_revision
            observed["search_revisions"] = {
                item["object_id"]: item["revision"] for item in search.data
            }
            assert observed["search_revisions"][own_summary_id] == expected_revision
            assert own_summary_id in observed["search_ids"]
            assert foreign_summary_id not in observed["search_ids"]
            return ModelDirective(
                response="synthetic test-only AI Self summary owner recall isolated"
            )

        runtime = FusedTurnRuntime(
            store=reopened_store,
            index=reopened_index,
            model_handler=model,
            subject_id=owner,
        )
        result = runtime.run_turn(
            session_id=f"synthetic-ai-self-summary-owner-recall-{owner}",
            turn_index=1,
            user_input=(
                "synthetic test-only request: retrieve the shared rapport summary marker"
            ),
            current_topic="synthetic test-only shared rapport summary marker",
            occurred_at=recall_at,
        )
        assert result.runtime.termination_reason == "responded"
        assert result.runtime.response == (
            "synthetic test-only AI Self summary owner recall isolated"
        )
        assert foreign_summary_id not in observed["card_ids"]
        return observed

    # Both summaries contain the same searchable marker; only the explicit
    # target-user provenance should decide which one reaches each model.
    owner_a_recall = recall_for_owner(
        "user_1", summary_a.object_id, summary_b.object_id, 3
    )
    owner_b_recall = recall_for_owner(
        "user_2", summary_b.object_id, summary_a.object_id, 1
    )
    assert summary_a.object_id in owner_a_recall["search_ids"]
    assert summary_b.object_id in owner_b_recall["search_ids"]
    assert summary_b.object_id not in owner_a_recall["search_ids"]
    assert summary_a.object_id not in owner_b_recall["search_ids"]

def test_ai_self_promises_summary_admission_rejects_foreign_owner_curve_point(tmp_path):
    """Synthetic owner fence: non-Rapport AI-self curves receive the generic owner gate."""
    db = tmp_path / "synthetic-ai-self-promises-curve-owner.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    writer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_2",
    )
    dimension_payload = store.get_payload("dim:ai_promises_ledger")
    assert dimension_payload["lifecycle"] == DimensionLifecycle.ACTIVE
    at = datetime.now(timezone.utc)
    curves = writer.dimension_curves
    receipt = curves.record_point(
        dimension_ref=ObjectRef(
            object_id="dim:ai_promises_ledger",
            revision=int(dimension_payload["revision"]),
        ),
        point_time=at,
        value=0.75,
        granularity="hour",
        identity_key="synthetic-owner-two-promises-curve",
        metadata={
            "dimension": "dim:ai_promises_ledger",
            "ai_self_owner_id": "user_2",
            "synthetic_test_only": True,
        },
    )
    index.rebuild()
    owner_b = DimensionSummaryService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
        ai_self_owner_id="user_2",
    )
    prepared = owner_b.prepare(
        dimension="dim:ai_promises_ledger",
        granularity="day",
        window_start=at.replace(hour=0, minute=0, second=0, microsecond=0),
        window_end=at.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
    assert {(source.object_id, source.revision) for source in prepared.sources} == {
        (receipt.point_id, receipt.revision)
    }
    committed = owner_b.commit(
        prepared,
        content="synthetic_test_only user_2 Promise-dimension curve summary",
        generated_at=at + timedelta(seconds=1),
    )
    payload = store.get_payload(committed.object_id, revision=committed.revision)
    assert payload["metadata"]["ai_self_owner_id"] == "user_2"
    refs = payload["source_refs"]
    assert len(refs) == 1
    assert refs[0]["object_id"] == receipt.point_id

    admission_a = GarbageSourceAdmission(
        store=store,
        subject_ids=(AI_SELF_SUBJECT_ID,),
        summary_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    admission_b = GarbageSourceAdmission(
        store=store,
        subject_ids=(AI_SELF_SUBJECT_ID,),
        summary_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    assert admission_b.is_admitted(
        committed.object_id,
        ObjectType.SUMMARY.value,
        payload,
    )
    assert admission_a.is_admitted(
        committed.object_id,
        ObjectType.SUMMARY.value,
        payload,
    )
    from aios_core.curves.provenance import ai_self_memory_is_owned_by_user
    assert ai_self_memory_is_owned_by_user(
        store, committed.object_id, ObjectType.SUMMARY.value, payload,
        owner_user_id="user_2",
    )
    assert not ai_self_memory_is_owned_by_user(
        store, committed.object_id, ObjectType.SUMMARY.value, payload,
        owner_user_id="user_1",
    )


def test_ai_self_owner_provenance_propagates_storage_failures_and_fails_closed_on_missing_source(
    tmp_path, monkeypatch
):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.curves.provenance import (
        ai_self_memory_is_owned_by_user,
        dimension_curve_point_is_admissible,
    )
    from aios_core.storage.sqlite_store import StoreError

    store = SQLiteWorldStore(tmp_path / "ai-self-owner-provenance-read-error.sqlite")
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="Owner provenance transient-read regression.",
        committed_at=DAY + timedelta(days=3, hours=4),
    )
    point = tracker.dimension_curves.query_points("dim:ai_rapport_depth")[-1]
    assert point.source_evidence_set_ref is not None
    evidence_ref = point.source_evidence_set_ref
    evidence_payload = store.get_payload(
        evidence_ref.object_id,
        revision=evidence_ref.revision,
    )
    point_payload = store.get_payload(point.object_id, revision=point.revision)
    summary_id = "sum_ai_self_owner_provenance_storage_failure"
    summary_time = TemporalExtent.point(DAY + timedelta(days=3, hours=4))
    summary = Summary(
        object_id=summary_id,
        subject_id="ai_agent_self",
        revision=1,
        occurred=summary_time,
        learned_at=datetime.now(timezone.utc),
        recorded_at=datetime.now(timezone.utc),
        source_refs=[SourceRef(
            object_id=evidence_ref.object_id,
            revision=evidence_ref.revision,
        )],
        created_by="ai_self_owner_provenance_test",
        summary_time=summary_time,
        granularity="day",
        content="Synthetic AI-self rapport summary provenance.",
        source_world_revision=int(store.current_world_revision()),
        coverage={"dimension": "dim:ai_rapport_depth", "source_count": 1, "truncated": False},
        metadata={"dimension": "dim:ai_rapport_depth", "ai_self_owner_id": "user_1"},
    )
    store.commit(
        [summary],
        OperationRequest(
            operation_name="test.seed_ai_self_owner_provenance_summary",
            expected_world_revision=store.current_world_revision(),
            reason="exercise AI-self Summary provenance error propagation",
            idempotency_key="test:ai-self-owner-provenance-summary",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    summary_payload = store.get_payload(summary_id)
    original_get_payload = store.get_payload
    world_revision = store.current_world_revision()

    def fail_promise_read(object_id, **kwargs):
        if object_id == promise.promise_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic transient AI-self Promise read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    def fail_evidence_read(object_id, **kwargs):
        if object_id == evidence_ref.object_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic transient AI-self EvidenceSet read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_evidence_read)
    with pytest.raises(StoreError) as summary_error:
        ai_self_memory_is_owned_by_user(
            store,
            summary_id,
            ObjectType.SUMMARY.value,
            summary_payload,
            owner_user_id="user_1",
        )
    assert summary_error.value.code is ErrorCode.STORAGE_FAILURE

    monkeypatch.setattr(store, "get_payload", fail_promise_read)
    with pytest.raises(StoreError) as owner_error:
        ai_self_memory_is_owned_by_user(
            store,
            evidence_ref.object_id,
            ObjectType.EVIDENCE_SET.value,
            evidence_payload,
            owner_user_id="user_1",
        )
    assert owner_error.value.code is ErrorCode.STORAGE_FAILURE

    with pytest.raises(StoreError) as point_error:
        dimension_curve_point_is_admissible(
            store,
            point_payload,
            expected_dimension="dim:ai_rapport_depth",
            expected_owner_id="user_1",
        )
    assert point_error.value.code is ErrorCode.STORAGE_FAILURE
    assert store.current_world_revision() == world_revision

    # A confirmed missing pinned source still fails closed; it is not a transient
    # infrastructure failure and must not become model-visible memory.
    def missing_promise_read(object_id, **kwargs):
        if object_id == promise.promise_id:
            raise StoreError(
                ErrorCode.NOT_FOUND,
                "synthetic missing AI-self Promise source",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", missing_promise_read)
    assert not ai_self_memory_is_owned_by_user(
        store,
        evidence_ref.object_id,
        ObjectType.EVIDENCE_SET.value,
        evidence_payload,
        owner_user_id="user_1",
    )
    assert not dimension_curve_point_is_admissible(
        store,
        point_payload,
        expected_dimension="dim:ai_rapport_depth",
        expected_owner_id="user_1",
    )

    monkeypatch.setattr(store, "get_payload", original_get_payload)
    assert ai_self_memory_is_owned_by_user(
        store,
        evidence_ref.object_id,
        ObjectType.EVIDENCE_SET.value,
        evidence_payload,
        owner_user_id="user_1",
    )
    assert dimension_curve_point_is_admissible(
        store,
        point_payload,
        expected_dimension="dim:ai_rapport_depth",
        expected_owner_id="user_1",
    )

def test_imported_summary_rejects_garbage_through_generic_world_container_evidence_set_after_restart(tmp_path):
    """Synthetic Summary->World container->EvidenceSet closure stays quarantined after restart."""
    db = tmp_path / "summary-generic-container-evidence-closure.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    dimension = "dim:synthetic_generic_container_summary_closure"
    event_at = DAY + timedelta(hours=8)
    summary_marker = "synthetic test-only generic-container summary closure marker"

    # The leaf is an ordinary synthetic Observation. A separate review Claim
    # will confirm it as garbage after the imported Summary is fully linked.
    noise = Observation(
        object_id="obs_synthetic_generic_container_garbage_leaf",
        subject_id="user_1",
        occurred=TemporalExtent.point(event_at),
        learned_at=event_at,
        recorded_at=event_at,
        created_by="test.synthetic_summary_generic_container_closure",
        source_kind="test_external",
        modality="text",
        value="synthetic test-only transient leaf later confirmed as garbage",
        metadata={"dimension": dimension, "synthetic_test_only": True},
    )
    store.commit(
        [noise],
        OperationRequest(
            operation_name="test.seed.synthetic_generic_container_garbage_leaf",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic test-only provenance leaf",
            idempotency_key="test:synthetic-generic-container-garbage-leaf",
            source_class=SourceClass.USER,
        ),
    )
    noise_ref = ObjectRef(object_id=noise.object_id, revision=1)

    # This EvidenceSet is nested under a generic WorldObject's inherited
    # source_refs, not directly pinned by the Summary or by a Claim.
    evidence_at = event_at + timedelta(minutes=1)
    nested_evidence = EvidenceSet(
        object_id="evs_synthetic_generic_container_garbage_leaf",
        subject_id="user_1",
        occurred=TemporalExtent.point(evidence_at),
        learned_at=evidence_at,
        recorded_at=evidence_at,
        created_by="test.synthetic_summary_generic_container_closure",
        purpose="synthetic test-only nested evidence for generic World container",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=evidence_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[noise_ref],
        selection_method="test.synthetic_generic_container_summary_closure.v1",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [nested_evidence],
        OperationRequest(
            operation_name="test.seed.synthetic_generic_container_nested_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist a pinned synthetic test-only EvidenceSet",
            idempotency_key="test:synthetic-generic-container-nested-evidence",
            source_class=SourceClass.PLATFORM,
        ),
    )

    wrapper_at = event_at + timedelta(minutes=2)
    wrapper = Observation(
        object_id="obs_synthetic_generic_container_wrapper",
        subject_id="user_1",
        occurred=TemporalExtent.point(wrapper_at),
        learned_at=wrapper_at,
        recorded_at=wrapper_at,
        created_by="test.synthetic_summary_generic_container_closure",
        source_kind="test_external",
        modality="text",
        value="synthetic test-only generic World container wrapping EvidenceSet",
        source_refs=[
            SourceRef(
                object_id=nested_evidence.object_id,
                revision=nested_evidence.revision,
            )
        ],
        metadata={"dimension": dimension, "synthetic_test_only": True},
    )
    store.commit(
        [wrapper],
        OperationRequest(
            operation_name="test.seed.synthetic_generic_world_container",
            expected_world_revision=store.current_world_revision(),
            reason="persist a synthetic generic World container with pinned EvidenceSet",
            idempotency_key="test:synthetic-generic-world-container",
            source_class=SourceClass.USER,
        ),
    )
    wrapper_ref = ObjectRef(object_id=wrapper.object_id, revision=1)

    summary_at = event_at + timedelta(minutes=3)
    summary_extent = TemporalExtent(
        start=DAY,
        end=WINDOW_END,
        precision=TimePrecision.DAY,
    )
    summary_world_revision = store.current_world_revision()
    imported_summary = Summary(
        object_id="sum_synthetic_generic_container_nested_evidence",
        subject_id="user_1",
        occurred=summary_extent,
        learned_at=summary_at,
        recorded_at=summary_at,
        source_refs=[
            SourceRef(
                object_id=wrapper_ref.object_id,
                revision=wrapper_ref.revision,
            )
        ],
        created_by="test.synthetic_summary_generic_container_closure",
        summary_time=summary_extent,
        granularity="day",
        content=summary_marker,
        source_world_revision=summary_world_revision,
        coverage={
            "dimension": dimension,
            "source_count": 1,
            "truncated": False,
        },
        metadata={
            "dimension": dimension,
            "summary_kind": "single_dimension_temporal",
            "synthetic_test_only": True,
        },
    )
    direct_dependency = Dependency(
        object_id="dep_synthetic_generic_container_summary_source",
        subject_id="user_1",
        learned_at=summary_at,
        recorded_at=summary_at,
        created_by="test.synthetic_summary_generic_container_closure",
        dependent_ref=ObjectRef(
            object_id=imported_summary.object_id,
            revision=imported_summary.revision,
        ),
        dependency_ref=wrapper_ref,
        dependency_type="summary_uses_source",
    )
    store.commit(
        [imported_summary, direct_dependency],
        OperationRequest(
            operation_name="test.import.synthetic_summary_via_generic_container",
            expected_world_revision=summary_world_revision,
            reason="import a fully linked synthetic Summary for recursive read-admission",
            idempotency_key="test:synthetic-summary-generic-container-import",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )

    # Exercise the other typed generic-container dispatch: the wrapper points
    # to a still-current Claim whose own EvidenceSet is grounded in the same
    # synthetic leaf. It must remain readable until that leaf is later confirmed
    # as garbage, even though the Summary does not directly point to the Claim.
    dependent_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="synthetic test-only still-current Claim behind generic container",
            evidence_refs=(noise_ref,),
            confidence=0.9,
            dimension=dimension,
        ),
        learned_at=event_at + timedelta(minutes=2, seconds=10),
    )
    claim_wrapper_at = event_at + timedelta(minutes=2, seconds=30)
    claim_wrapper = Observation(
        object_id="obs_synthetic_generic_container_claim_wrapper",
        subject_id="user_1",
        occurred=TemporalExtent.point(claim_wrapper_at),
        learned_at=claim_wrapper_at,
        recorded_at=claim_wrapper_at,
        created_by="test.synthetic_summary_generic_container_closure",
        source_kind="test_external",
        modality="text",
        value="synthetic test-only generic World container wrapping a current Claim",
        source_refs=[
            SourceRef(
                object_id=dependent_claim.claim_id,
                revision=1,
            )
        ],
        metadata={"dimension": dimension, "synthetic_test_only": True},
    )
    store.commit(
        [claim_wrapper],
        OperationRequest(
            operation_name="test.seed.synthetic_generic_container_claim_wrapper",
            expected_world_revision=store.current_world_revision(),
            reason="persist a synthetic generic World container with a pinned Claim ref",
            idempotency_key="test:synthetic-generic-container-claim-wrapper",
            source_class=SourceClass.USER,
        ),
    )
    claim_summary_at = event_at + timedelta(minutes=3, seconds=30)
    claim_summary_world_revision = store.current_world_revision()
    claim_summary = Summary(
        object_id="sum_synthetic_generic_container_nested_claim",
        subject_id="user_1",
        occurred=summary_extent,
        learned_at=claim_summary_at,
        recorded_at=claim_summary_at,
        source_refs=[
            SourceRef(
                object_id=claim_wrapper.object_id,
                revision=claim_wrapper.revision,
            )
        ],
        created_by="test.synthetic_summary_generic_container_closure",
        summary_time=summary_extent,
        granularity="day",
        content=summary_marker + " synthetic generic Claim branch",
        source_world_revision=claim_summary_world_revision,
        coverage={
            "dimension": dimension,
            "source_count": 1,
            "truncated": False,
        },
        metadata={
            "dimension": dimension,
            "summary_kind": "single_dimension_temporal",
            "synthetic_test_only": True,
        },
    )
    claim_summary_dependency = Dependency(
        object_id="dep_synthetic_generic_container_claim_summary_source",
        subject_id="user_1",
        learned_at=claim_summary_at,
        recorded_at=claim_summary_at,
        created_by="test.synthetic_summary_generic_container_closure",
        dependent_ref=ObjectRef(
            object_id=claim_summary.object_id,
            revision=claim_summary.revision,
        ),
        dependency_ref=ObjectRef(
            object_id=claim_wrapper.object_id,
            revision=claim_wrapper.revision,
        ),
        dependency_type="summary_uses_source",
    )
    store.commit(
        [claim_summary, claim_summary_dependency],
        OperationRequest(
            operation_name="test.import.synthetic_summary_via_generic_claim_container",
            expected_world_revision=claim_summary_world_revision,
            reason="import a fully linked synthetic Summary through a generic Claim container",
            idempotency_key="test:synthetic-summary-generic-claim-container-import",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )

    # Before the later garbage decision, the provenance path is valid and the
    # derived index can find the Summary. This prevents a vacuous chat negative.
    admission_before = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    )
    before_payload = store.get_payload(imported_summary.object_id)
    assert admission_before.is_admitted(
        imported_summary.object_id,
        ObjectType.SUMMARY.value,
        before_payload,
    ) is True
    assert admission_before.is_admitted(
        claim_summary.object_id,
        ObjectType.SUMMARY.value,
        store.get_payload(claim_summary.object_id),
    ) is True
    index.rebuild()
    indexed_before = index.search_mind(
        keywords=(summary_marker,),
        subject="user_1",
        object_types=(ObjectType.SUMMARY.value,),
        limit=20,
    )
    assert imported_summary.object_id in {hit.object_id for hit in indexed_before.hits}

    # Positive control through the ordinary model-facing chat capability: before
    # the real garbage decision, the Summary must be readable by search_world.
    positive_chat = {"results": None}

    def positive_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": summary_marker, "limit": 20},
                    ),
                )
            )
        if len(snapshot.capability_history) == 1:
            search = snapshot.capability_history[-1]
            assert search.ok is True
            positive_chat["results"] = [dict(item) for item in search.data]
            positive_ids = {item["object_id"] for item in positive_chat["results"]}
            assert {
                imported_summary.object_id,
                claim_summary.object_id,
            }.issubset(positive_ids)
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": imported_summary.object_id,
                            "revision": imported_summary.revision,
                        },
                    ),
                )
            )
        if len(snapshot.capability_history) == 2:
            exact = snapshot.capability_history[-1]
            assert exact.ok is True
            assert exact.data["object_id"] == imported_summary.object_id
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": claim_summary.object_id,
                            "revision": claim_summary.revision,
                        },
                    ),
                )
            )
        exact = snapshot.capability_history[-1]
        assert exact.ok is True
        assert exact.data["object_id"] == claim_summary.object_id
        return ModelDirective(response="synthetic test-only summary readable before review")

    positive_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=positive_model,
        subject_id="user_1",
    )
    positive_outcome = positive_runtime.run_turn(
        session_id="synthetic-generic-container-summary-before-review",
        turn_index=1,
        user_input="synthetic test-only retrieve the generic-container summary",
        current_topic=summary_marker,
        occurred_at=event_at + timedelta(minutes=4),
    )
    assert positive_outcome.runtime.response == (
        "synthetic test-only summary readable before review"
    )
    assert positive_chat["results"] is not None
    assert {
        imported_summary.object_id,
        claim_summary.object_id,
    }.issubset({item["object_id"] for item in positive_chat["results"]})

    # Confirm the same leaf as garbage through the real two-pass review path.
    audit_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="synthetic test-only audit Claim for generic container leaf",
            evidence_refs=(noise_ref,),
            confidence=0.95,
            dimension=dimension,
        ),
        learned_at=event_at + timedelta(minutes=5),
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=audit_claim.claim_id, revision=1),
        record_refs=(noise_ref,),
        candidate_reason="synthetic test-only transient source has no durable value",
        submitted_at=event_at + timedelta(minutes=6),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic test-only independent second pass confirms the transient leaf",
        reviewed_at=event_at + timedelta(minutes=7),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert result.review_state.value == "confirmed"
    assert store.get_payload(noise.object_id, revision=1)["value"].startswith(
        "synthetic test-only transient leaf"
    )

    # The generic container must dispatch its nested EvidenceSet to the typed
    # admission validator; merely walking the container's own fields is not enough.
    index.rebuild()
    restarted_store = SQLiteWorldStore(db)
    restarted_admission = GarbageSourceAdmission(
        store=restarted_store,
        subject_ids=("user_1",),
    )
    restarted_payload = restarted_store.get_payload(imported_summary.object_id)
    assert restarted_admission.is_admitted(
        imported_summary.object_id,
        ObjectType.SUMMARY.value,
        restarted_payload,
    ) is False
    assert restarted_admission.is_admitted(
        claim_summary.object_id,
        ObjectType.SUMMARY.value,
        restarted_store.get_payload(claim_summary.object_id),
    ) is False

    # The derived keyword index still contains the active imported Summary,
    # but ordinary model-facing search_world must reject it after restart.
    restarted_index = WorldSearchIndex(db, store=restarted_store)
    restarted_index.rebuild()
    indexed_after = restarted_index.search_mind(
        keywords=(summary_marker,),
        subject="user_1",
        object_types=(ObjectType.SUMMARY.value,),
        limit=20,
    )
    indexed_after_ids = {hit.object_id for hit in indexed_after.hits}
    assert imported_summary.object_id in indexed_after_ids
    assert claim_summary.object_id in indexed_after_ids

    observed = {"results": None, "card_ids": set(), "card_text": []}

    def model(snapshot):
        for card in snapshot.cockpit["memory_cards"]:
            observed["card_ids"].add(card["object_id"])
            observed["card_text"].append(str(card.get("excerpt") or ""))
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": summary_marker, "limit": 20},
                    ),
                )
            )
        if len(snapshot.capability_history) == 1:
            search = snapshot.capability_history[-1]
            assert search.ok is True
            observed["results"] = [dict(item) for item in search.data]
            recalled_ids = {item["object_id"] for item in observed["results"]}
            assert imported_summary.object_id not in recalled_ids
            assert claim_summary.object_id not in recalled_ids
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": imported_summary.object_id,
                            "revision": imported_summary.revision,
                        },
                    ),
                )
            )
        if len(snapshot.capability_history) == 2:
            exact = snapshot.capability_history[-1]
            assert exact.ok is False
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={
                            "object_id": claim_summary.object_id,
                            "revision": claim_summary.revision,
                        },
                    ),
                )
            )
        exact = snapshot.capability_history[-1]
        assert exact.ok is False
        observed["exact_read_rejected"] = True
        return ModelDirective(response="synthetic test-only nested generic closure rejected")

    runtime = FusedTurnRuntime(
        store=restarted_store,
        index=restarted_index,
        model_handler=model,
        subject_id="user_1",
    )
    outcome = runtime.run_turn(
        session_id="synthetic-generic-container-summary-restart",
        turn_index=1,
        user_input="synthetic test-only search for generic container summary closure",
        current_topic=summary_marker,
        occurred_at=event_at + timedelta(hours=2),
    )
    assert outcome.runtime.response == "synthetic test-only nested generic closure rejected"
    assert observed["results"] is not None
    recalled_ids = {item["object_id"] for item in observed["results"]}
    assert imported_summary.object_id not in recalled_ids
    assert claim_summary.object_id not in recalled_ids
    assert observed.get("exact_read_rejected") is True
    assert imported_summary.object_id not in observed["card_ids"]
    assert claim_summary.object_id not in observed["card_ids"]
    assert summary_marker not in "\n".join(observed["card_text"])




def test_synthetic_summary_failure_retry_recovers_current_without_duplicate_stale_edges(
    tmp_path,
):
    store, index, _ingest = _seed(tmp_path)
    now = DAY + timedelta(days=2)
    first_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            "synthetic_test_only initial Summary before a late source arrives"
        ),
        subject_id="user_1",
    )
    initial = first_scheduler.run_due(
        now=now,
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert initial.failed == ()
    assert len(initial.commits) == 1
    original_ref = initial.commits[0]
    original = store.get_payload(
        original_ref.object_id,
        revision=original_ref.revision,
    )
    original_sources = {
        (ref["object_id"], ref["revision"])
        for ref in original["source_refs"]
    }

    late = _commit_observation(
        store,
        object_id="obs_synthetic_summary_retry_late_source",
        value="synthetic_test_only late source must appear after retry",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()

    calls = {"count": 0}

    def fail_once(_prepared):
        calls["count"] += 1
        raise RuntimeError(
            "synthetic_test_only transient Summary generator failure"
        )

    failing_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=fail_once,
        subject_id="user_1",
    )
    failed = failing_scheduler.run_due(
        now=now + timedelta(minutes=1),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert calls["count"] == 1
    assert failed.commits == ()
    assert len(failed.failed) == 1
    assert "synthetic_test_only transient Summary generator failure" in failed.failed[0].error

    stale = store.get_payload(original_ref.object_id)
    assert stale["revision"] == original_ref.revision + 1
    assert stale["summary_status"] == "stale"
    stale_edges = [
        item for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
        if item.get("dependency_type") == "stale_summary_preserves_source"
        and item.get("dependent_ref") == {
            "object_id": original_ref.object_id,
            "revision": stale["revision"],
        }
    ]
    assert len(stale_edges) == len(original_sources)
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in stale_edges
    } == original_sources

    retry_calls = {"count": 0}

    def recover(prepared):
        retry_calls["count"] += 1
        assert (late.object_id, late.revision) in {
            (source.object_id, source.revision)
            for source in prepared.sources
        }
        return "synthetic_test_only recovered Summary after transient failure"

    retry_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=recover,
        subject_id="user_1",
    )
    retried = retry_scheduler.run_due(
        now=now + timedelta(minutes=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert retry_calls["count"] == 1
    assert retried.failed == ()
    assert len(retried.commits) == 1
    recovered_ref = retried.commits[0]
    assert recovered_ref.object_id == original_ref.object_id
    assert recovered_ref.revision == stale["revision"] + 1

    recovered = store.get_payload(
        recovered_ref.object_id,
        revision=recovered_ref.revision,
    )
    assert recovered["summary_status"] == "current"
    recovered_sources = {
        (ref["object_id"], ref["revision"])
        for ref in recovered["source_refs"]
    }
    assert recovered_sources == original_sources | {(late.object_id, late.revision)}
    current_edges = [
        item for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
        if item.get("dependency_type") == "summary_uses_source"
        and item.get("dependent_ref") == {
            "object_id": recovered_ref.object_id,
            "revision": recovered_ref.revision,
        }
    ]
    assert len(current_edges) == len(recovered_sources)
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in current_edges
    } == recovered_sources
    assert len({
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in current_edges
    }) == len(current_edges)
    assert not any(
        item.get("dependency_type") == "stale_summary_preserves_source"
        and item.get("dependent_ref") == {
            "object_id": recovered_ref.object_id,
            "revision": recovered_ref.revision,
        }
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    )



def test_synthetic_multiscale_summary_rejects_child_window_spilling_parent_for_writer_and_reader(
    tmp_path,
):
    store, index, _ingest = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)

    parent_start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    parent_end = datetime(2026, 9, 30, 23, 59, 59, 999999, tzinfo=timezone.utc)
    child_start = datetime(2026, 9, 28, tzinfo=timezone.utc)
    child_end = datetime(2026, 10, 4, 23, 59, 59, 999999, tzinfo=timezone.utc)
    inside = _commit_observation(
        store,
        object_id="obs_synthetic_parent_month_inside",
        value="synthetic_test_only parent month source",
        occurred_at=datetime(2026, 9, 29, 9, tzinfo=timezone.utc),
    )
    outside = _commit_observation(
        store,
        object_id="obs_synthetic_child_week_outside_parent",
        value="synthetic_test_only child week spills into next month",
        occurred_at=datetime(2026, 10, 2, 9, tzinfo=timezone.utc),
    )
    index.catch_up()

    child_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=child_start,
        window_end=child_end,
        include_summary_sources=False,
    )
    child_source_ids = {
        source.object_id for source in child_prepared.sources
    }
    assert inside.object_id in child_source_ids
    assert outside.object_id in child_source_ids
    child_receipt = service.commit(
        child_prepared,
        content="synthetic_test_only weekly child Summary crosses month boundary",
        generated_at=child_end + timedelta(minutes=1),
    )
    child_payload = store.get_payload(
        child_receipt.object_id,
        revision=child_receipt.revision,
    )
    assert child_payload["summary_time"]["start"] == child_start.isoformat().replace("+00:00", "Z")
    assert child_payload["summary_time"]["end"] == child_end.isoformat().replace("+00:00", "Z")

    parent_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="month",
        window_start=parent_start,
        window_end=parent_end,
        include_summary_sources=True,
    )
    parent_source_refs = {
        (source.object_id, source.revision)
        for source in parent_prepared.sources
    }
    assert (inside.object_id, inside.revision) in parent_source_refs
    assert (child_receipt.object_id, child_receipt.revision) not in parent_source_refs

    # Simulate a previously published CURRENT parent produced before the containment
    # fence existed. Its refs include the indexed child Summary whose start is in
    # September but whose complete week extends into October.
    legacy_parent_payload = {
        "object_id": "sum_synthetic_legacy_parent_with_spilling_child",
        "subject_id": "user_1",
        "object_type": ObjectType.SUMMARY.value,
        "metadata": {"dimension": INTERACTION_DIMENSION},
        "granularity": "month",
        "summary_time": {
            "start": parent_start.isoformat(),
            "end": parent_end.isoformat(),
        },
        "coverage": {"max_source_objects": parent_prepared.max_source_objects},
        "summary_status": "current",
        "status": "active",
        "source_refs": [
            {
                "object_id": source.object_id,
                "revision": source.revision,
            }
            for source in parent_prepared.sources
        ] + [
            {
                "object_id": child_receipt.object_id,
                "revision": child_receipt.revision,
            }
        ],
    }
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic no-op"
        ),
        subject_id="user_1",
    )
    assert runtime._summary_source_snapshot_is_fresh(
        legacy_parent_payload,
        as_of=child_end + timedelta(minutes=2),
    ) is False


def test_synthetic_daily_digest_freshness_reconstructs_cross_owner_source_set_at_knowledge_cutoff(
    tmp_path,
):
    store = SQLiteWorldStore(tmp_path / "synthetic-daily-digest-freshness.sqlite")
    index = WorldSearchIndex(store.db_path, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only Daily Digest accepted"
        ),
        subject_id="user_1",
    )
    digest_generated_at = DAY + timedelta(days=1)
    historical_cutoff = digest_generated_at + timedelta(minutes=1)

    user_source = _commit_read_admission_observation(
        store,
        object_id="obs_synthetic_daily_digest_user_source",
        subject_id="user_1",
        dimension="dim:work",
        value="synthetic_test_only User-owned work source",
    )
    ai_self_source = _commit_read_admission_observation(
        store,
        object_id="obs_synthetic_daily_digest_ai_self_source",
        subject_id="ai_agent_self",
        dimension="dim:ai_self",
        value="synthetic_test_only AI-Self-owned source",
    )
    user_day = _commit_read_admission_summary(
        store,
        object_id="sum_synthetic_daily_digest_user_day",
        subject_id="user_1",
        dimension="dim:work",
        granularity="day",
        source_refs=(user_source,),
        generated_at=digest_generated_at,
    )
    ai_self_day = _commit_read_admission_summary(
        store,
        object_id="sum_synthetic_daily_digest_ai_self_day",
        subject_id="ai_agent_self",
        dimension="dim:ai_self",
        granularity="day",
        source_refs=(ai_self_source,),
        generated_at=digest_generated_at,
    )
    digest = _commit_read_admission_summary(
        store,
        object_id="sum_synthetic_daily_digest_parent",
        subject_id="user_1",
        dimension="dim:daily_digest",
        granularity="day",
        source_refs=(user_day, ai_self_day),
        generated_at=digest_generated_at + timedelta(seconds=30),
        dependency_type="digest_uses_day_summary",
        summary_kind="cross_dimension_daily_digest",
    )
    digest_payload = store.get_payload(digest.object_id, revision=digest.revision)

    # The gate must reconstruct the full authorized User + AI-Self day-summary
    # set, rather than searching only the digest's dim:daily_digest axis.
    assert runtime._summary_source_snapshot_is_fresh(
        digest_payload,
        as_of=historical_cutoff,
    ) is True

    # A third valid day Summary learned after this historical cutoff must not
    # retroactively invalidate it, but it must invalidate the digest for later
    # turns that can see the new dimension's daily Summary.
    late_source = _commit_read_admission_observation(
        store,
        object_id="obs_synthetic_daily_digest_late_source",
        subject_id="user_1",
        dimension="dim:health",
        value="synthetic_test_only late-added daily digest dimension source",
    )
    _commit_read_admission_summary(
        store,
        object_id="sum_synthetic_daily_digest_late_day",
        subject_id="user_1",
        dimension="dim:health",
        granularity="day",
        source_refs=(late_source,),
        generated_at=historical_cutoff + timedelta(minutes=10),
    )
    runtime._catch_up_memory_index()
    assert runtime._summary_source_snapshot_is_fresh(
        digest_payload,
        as_of=historical_cutoff,
    ) is True
    assert runtime._summary_source_snapshot_is_fresh(
        digest_payload,
        as_of=historical_cutoff + timedelta(minutes=20),
    ) is False




def test_synthetic_summary_writer_excludes_current_child_when_its_pinned_sources_drift(
    tmp_path,
):
    store, index, _ingest = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    day_start = DAY
    day_end = WINDOW_END
    week_start = DAY - timedelta(days=6)
    week_end = WINDOW_END

    day_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=day_start,
        window_end=day_end,
    )
    day_initial = service.commit(
        day_prepared,
        content="synthetic_test_only original day Summary",
        generated_at=DAY + timedelta(days=1),
    )
    week_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=week_start,
        window_end=week_end,
        include_summary_sources=True,
    )
    assert (day_initial.object_id, day_initial.revision) in {
        (source.object_id, source.revision)
        for source in week_prepared.sources
    }
    week_initial = service.commit(
        week_prepared,
        content="synthetic_test_only week Summary before child source drift",
        generated_at=DAY + timedelta(days=1, minutes=1),
    )

    late = _commit_observation(
        store,
        object_id="obs_synthetic_summary_child_late_source",
        value="synthetic_test_only late fact changes the child day source set",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()
    still_current_day = store.get_payload(day_initial.object_id)
    still_current_week = store.get_payload(week_initial.object_id)
    assert still_current_day["summary_status"] == "current"
    assert still_current_week["summary_status"] == "current"

    # The day Summary's own status has not yet changed, but its exact source set
    # is no longer complete. The writer must not aggregate it into a new week.
    week_after_drift = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=week_start,
        window_end=week_end,
        include_summary_sources=True,
    )
    assert late.object_id in {
        source.object_id for source in week_after_drift.sources
    }
    assert (day_initial.object_id, day_initial.revision) not in {
        (source.object_id, source.revision)
        for source in week_after_drift.sources
    }

    # Rebuild the child day Summary from the changed source set. Once it is fresh,
    # the writer may select the new child revision again.
    day_reprepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=day_start,
        window_end=day_end,
    )
    assert late.object_id in {
        source.object_id for source in day_reprepared.sources
    }
    day_rebuilt = service.commit(
        day_reprepared,
        content="synthetic_test_only rebuilt day Summary includes late source",
        generated_at=DAY + timedelta(days=1, minutes=2),
    )
    assert day_rebuilt.revision == day_initial.revision + 1

    week_after_rebuild = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=week_start,
        window_end=week_end,
        include_summary_sources=True,
    )
    assert (day_rebuilt.object_id, day_rebuilt.revision) in {
        (source.object_id, source.revision)
        for source in week_after_rebuild.sources
    }



def test_synthetic_recursive_summary_writer_accepts_only_authorized_ai_self_child_owner(
    tmp_path,
):
    db = tmp_path / "synthetic-ai-self-child-summary-owner.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    at = DAY + timedelta(hours=9)
    first = Observation(
        object_id="obs_synthetic_ai_self_child_owner_first",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic-test-ai-self-summary",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only AI-Self maintenance source",
        metadata={
            "dimension": AI_SELF_MAINTENANCE_DIMENSION,
            "ai_self_owner_id": "user_1",
        },
    )
    store.commit(
        [first],
        OperationRequest(
            operation_name="test.synthetic_ai_self_child_summary.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-scoped AI-Self Summary source",
            idempotency_key="synthetic-ai-self-child-owner:first",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    child_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
        admission_subject_ids=(AI_SELF_SUBJECT_ID,),
        ai_self_owner_id="user_1",
    )
    child_input = child_service.prepare(
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    child = child_service.commit(
        child_input,
        content="synthetic_test_only AI-Self child Summary for user_1",
        generated_at=DAY + timedelta(days=1),
    )
    child_payload = store.get_payload(child.object_id, revision=child.revision)

    parent_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        admission_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        ai_self_owner_id="user_1",
    )
    assert AI_SELF_SUBJECT_ID in parent_service._allowed_source_subjects(
        AI_SELF_MAINTENANCE_DIMENSION
    )
    assert parent_service._summary_source_snapshot_is_fresh(child_payload) is True

    foreign_at = DAY + timedelta(hours=10)
    foreign = Observation(
        object_id="obs_synthetic_ai_self_child_owner_foreign",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(foreign_at),
        learned_at=foreign_at,
        recorded_at=foreign_at,
        created_by="synthetic-test-ai-self-summary",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only foreign AI-Self owner source",
        metadata={
            "dimension": AI_SELF_MAINTENANCE_DIMENSION,
            "ai_self_owner_id": "user_2",
        },
    )
    store.commit(
        [foreign],
        OperationRequest(
            operation_name="test.synthetic_ai_self_child_summary.foreign_owner",
            expected_world_revision=store.current_world_revision(),
            reason="seed a different synthetic AI-Self owner",
            idempotency_key="synthetic-ai-self-child-owner:foreign",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    foreign_service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
        admission_subject_ids=(AI_SELF_SUBJECT_ID,),
        ai_self_owner_id="user_2",
    )
    foreign_input = foreign_service.prepare(
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    foreign_child = foreign_service.commit(
        foreign_input,
        content="synthetic_test_only AI-Self child Summary belongs to user_2",
        generated_at=DAY + timedelta(days=1, minutes=1),
    )
    foreign_payload = store.get_payload(
        foreign_child.object_id,
        revision=foreign_child.revision,
    )
    assert parent_service._summary_source_snapshot_is_fresh(foreign_payload) is False

    late_at = DAY + timedelta(hours=11)
    late = Observation(
        object_id="obs_synthetic_ai_self_child_owner_late",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(late_at),
        learned_at=late_at,
        recorded_at=late_at,
        created_by="synthetic-test-ai-self-summary",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only late AI-Self source invalidates the child Summary",
        metadata={
            "dimension": AI_SELF_MAINTENANCE_DIMENSION,
            "ai_self_owner_id": "user_1",
        },
    )
    store.commit(
        [late],
        OperationRequest(
            operation_name="test.synthetic_ai_self_child_summary.late_source",
            expected_world_revision=store.current_world_revision(),
            reason="advance authorized AI-Self child source set",
            idempotency_key="synthetic-ai-self-child-owner:late",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    assert parent_service._summary_source_snapshot_is_fresh(child_payload) is False
    parent_input = parent_service.prepare(
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        granularity="week",
        window_start=DAY - timedelta(days=6),
        window_end=WINDOW_END,
        include_summary_sources=True,
    )
    assert (child.object_id, child.revision) not in {
        (source.object_id, source.revision)
        for source in parent_input.sources
    }



def test_synthetic_scheduler_stales_nested_child_on_failure_then_rebuilds_parent_with_fresh_child(
    tmp_path,
):
    store, index, _ingest = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    day_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    initial_child = service.commit(
        day_prepared,
        content="synthetic_test_only initial day child Summary",
        generated_at=DAY + timedelta(days=1),
    )
    week_start = DAY - timedelta(days=6)
    week_prepared = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=week_start,
        window_end=WINDOW_END,
        include_summary_sources=True,
    )
    initial_week_sources = {
        (source.object_id, source.revision)
        for source in week_prepared.sources
    }
    assert (initial_child.object_id, initial_child.revision) in initial_week_sources
    initial_parent = service.commit(
        week_prepared,
        content="synthetic_test_only initial week parent Summary",
        generated_at=DAY + timedelta(days=1, minutes=1),
    )
    initial_child_payload = store.get_payload(
        initial_child.object_id,
        revision=initial_child.revision,
    )
    initial_parent_payload = store.get_payload(
        initial_parent.object_id,
        revision=initial_parent.revision,
    )
    assert initial_child_payload["summary_status"] == "current"
    assert initial_parent_payload["summary_status"] == "current"

    late = _commit_observation(
        store,
        object_id="obs_synthetic_nested_scheduler_late_source",
        value="synthetic_test_only late fact forces child and parent rebuild",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()

    calls = {"day": 0, "week": 0}

    def fail_child_once(prepared):
        if prepared.granularity == "day":
            calls["day"] += 1
            if calls["day"] == 1:
                raise RuntimeError(
                    "synthetic_test_only injected child Summary generation failure"
                )
        elif prepared.granularity == "week":
            calls["week"] += 1
        return f"synthetic_test_only rebuilt {prepared.granularity} Summary"

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=fail_child_once,
        subject_id="user_1",
    )
    now = DAY + timedelta(days=8)
    first_tick = scheduler.run_due(
        now=now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(INTERACTION_DIMENSION,),
    )
    assert calls["day"] == 1
    assert calls["week"] == 1
    assert len(first_tick.failed) == 1
    assert "synthetic_test_only injected child Summary generation failure" in (
        first_tick.failed[0].error
    )
    assert first_tick.failed[0].job.scale is SummaryScale.DAY

    stale_child_payload = store.get_payload(initial_child.object_id)
    assert stale_child_payload["revision"] == initial_child.revision + 1
    assert stale_child_payload["summary_status"] == "stale"
    child_stale_ref = {
        "object_id": initial_child.object_id,
        "revision": stale_child_payload["revision"],
    }
    dependency_payloads = store.list_payloads(object_type=ObjectType.DEPENDENCY)

    def dependent_edges(dependent_ref, dependency_type):
        return [
            payload
            for payload in dependency_payloads
            if payload.get("dependent_ref") == dependent_ref
            and payload.get("dependency_type") == dependency_type
        ]

    child_stale_edges = dependent_edges(
        child_stale_ref,
        "stale_summary_preserves_source",
    )
    child_original_refs = {
        (item["object_id"], item["revision"])
        for item in initial_child_payload["source_refs"]
    }
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in child_stale_edges
    } == child_original_refs
    assert len(child_stale_edges) == len(child_original_refs)
    assert len({item["object_id"] for item in child_stale_edges}) == len(
        child_stale_edges
    )

    # The parent may rebuild from admissible leaf facts while the child model
    # fails, but its CURRENT revision must never cite the old CURRENT/now-STALE child.
    first_parent_payload = store.get_payload(initial_parent.object_id)
    assert first_parent_payload["summary_status"] == "current"
    first_parent_ref = {
        "object_id": first_parent_payload["object_id"],
        "revision": first_parent_payload["revision"],
    }
    first_parent_sources = {
        (item["object_id"], item["revision"])
        for item in first_parent_payload["source_refs"]
    }
    assert (initial_child.object_id, initial_child.revision) not in first_parent_sources
    assert (late.object_id, late.revision) in first_parent_sources
    parent_stale_ref = {
        "object_id": initial_parent.object_id,
        "revision": initial_parent.revision + 1,
    }
    parent_stale_edges = dependent_edges(
        parent_stale_ref,
        "stale_summary_preserves_source",
    )
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in parent_stale_edges
    } == initial_week_sources
    assert len(parent_stale_edges) == len(initial_week_sources)
    assert len({item["object_id"] for item in parent_stale_edges}) == len(
        parent_stale_edges
    )

    first_parent_current_edges = dependent_edges(
        first_parent_ref,
        "summary_uses_source",
    )
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in first_parent_current_edges
    } == first_parent_sources
    assert all(
        item.get("subject_id") == "user_1"
        for item in (*child_stale_edges, *parent_stale_edges, *first_parent_current_edges)
    )
    for item in first_parent_current_edges:
        source_payload = store.get_payload(
            item["dependency_ref"]["object_id"],
            revision=item["dependency_ref"]["revision"],
        )
        assert source_payload["subject_id"] == "user_1"

    # The next tick retries the failed child. Its new revision changes the parent
    # source set even though the parent was initially classified unchanged while
    # the child was still STALE; execution-time revalidation must catch that.
    second_tick = scheduler.run_due(
        now=now + timedelta(minutes=5),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(INTERACTION_DIMENSION,),
    )
    assert second_tick.failed == ()
    assert calls["day"] == 2
    assert calls["week"] == 2

    rebuilt_child_payload = store.get_payload(initial_child.object_id)
    rebuilt_parent_payload = store.get_payload(initial_parent.object_id)
    assert rebuilt_child_payload["revision"] == initial_child.revision + 2
    assert rebuilt_child_payload["summary_status"] == "current"
    assert (late.object_id, late.revision) in {
        (item["object_id"], item["revision"])
        for item in rebuilt_child_payload["source_refs"]
    }
    assert rebuilt_parent_payload["revision"] == initial_parent.revision + 4
    assert rebuilt_parent_payload["summary_status"] == "current"
    rebuilt_parent_sources = {
        (item["object_id"], item["revision"])
        for item in rebuilt_parent_payload["source_refs"]
    }
    assert (
        initial_child.object_id,
        rebuilt_child_payload["revision"],
    ) in rebuilt_parent_sources
    assert (initial_child.object_id, initial_child.revision) not in rebuilt_parent_sources

    final_dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    final_parent_current_edges = [
        item for item in final_dependencies
        if item.get("dependent_ref") == {
            "object_id": initial_parent.object_id,
            "revision": rebuilt_parent_payload["revision"],
        }
        and item.get("dependency_type") == "summary_uses_source"
    ]
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in final_parent_current_edges
    } == rebuilt_parent_sources
    assert len(final_parent_current_edges) == len(rebuilt_parent_sources)
    assert len({item["object_id"] for item in final_parent_current_edges}) == len(
        final_parent_current_edges
    )
    assert all(item.get("subject_id") == "user_1" for item in final_parent_current_edges)
    for item in final_parent_current_edges:
        source_payload = store.get_payload(
            item["dependency_ref"]["object_id"],
            revision=item["dependency_ref"]["revision"],
        )
        assert source_payload["subject_id"] == "user_1"

    # Repeated scheduler reconciliation must not append duplicate preservation
    # edges to the already-stale child revision.
    final_child_stale_edges = [
        item for item in final_dependencies
        if item.get("dependent_ref") == child_stale_ref
        and item.get("dependency_type") == "stale_summary_preserves_source"
    ]
    assert len(final_child_stale_edges) == len(child_original_refs)
    assert len({item["object_id"] for item in final_child_stale_edges}) == len(
        final_child_stale_edges
    )



def test_synthetic_scheduler_day_week_month_revalidates_month_after_week_failure_and_retry(
    tmp_path,
):
    store, index, _ingest = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    week_start = DAY - timedelta(days=6)
    month_start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    month_end = datetime(2026, 10, 1, tzinfo=timezone.utc) - timedelta(microseconds=1)

    day_input = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    day_initial = service.commit(
        day_input,
        content="synthetic_test_only initial day layer",
        generated_at=DAY + timedelta(days=1),
    )
    week_input = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="week",
        window_start=week_start,
        window_end=WINDOW_END,
        include_summary_sources=True,
    )
    week_initial_sources = {
        (source.object_id, source.revision)
        for source in week_input.sources
    }
    assert (day_initial.object_id, day_initial.revision) in week_initial_sources
    week_initial = service.commit(
        week_input,
        content="synthetic_test_only initial week layer",
        generated_at=DAY + timedelta(days=1, minutes=1),
    )
    month_input = service.prepare(
        dimension=INTERACTION_DIMENSION,
        granularity="month",
        window_start=month_start,
        window_end=month_end,
        include_summary_sources=True,
    )
    month_initial_sources = {
        (source.object_id, source.revision)
        for source in month_input.sources
    }
    assert (week_initial.object_id, week_initial.revision) in month_initial_sources
    month_initial = service.commit(
        month_input,
        content="synthetic_test_only initial month layer",
        generated_at=DAY + timedelta(days=1, minutes=2),
    )

    late = _commit_observation(
        store,
        object_id="obs_synthetic_day_week_month_late",
        value="synthetic_test_only late source invalidates all three scales",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()
    calls = {"day": 0, "week": 0, "month": 0}

    def fail_week_once(prepared):
        calls[prepared.granularity] += 1
        if prepared.granularity == "week" and calls["week"] == 1:
            raise RuntimeError(
                "synthetic_test_only injected week Summary generator failure"
            )
        return f"synthetic_test_only rebuilt {prepared.granularity} layer"

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=fail_week_once,
        subject_id="user_1",
    )
    now = DAY + timedelta(days=12)
    first_tick = scheduler.run_due(
        now=now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK, SummaryScale.MONTH),
        max_jobs=8,
        dimensions=(INTERACTION_DIMENSION,),
    )
    assert calls == {"day": 1, "week": 1, "month": 1}
    assert len(first_tick.failed) == 1
    assert first_tick.failed[0].job.scale is SummaryScale.WEEK
    assert "synthetic_test_only injected week Summary generator failure" in (
        first_tick.failed[0].error
    )

    latest_day = store.get_payload(day_initial.object_id)
    latest_week = store.get_payload(week_initial.object_id)
    latest_month = store.get_payload(month_initial.object_id)
    assert latest_day["revision"] == day_initial.revision + 2
    assert latest_day["summary_status"] == "current"
    assert late.object_id in {
        (item["object_id"])
        for item in latest_day["source_refs"]
    }
    assert latest_week["revision"] == week_initial.revision + 1
    assert latest_week["summary_status"] == "stale"
    assert latest_month["revision"] == month_initial.revision + 2
    assert latest_month["summary_status"] == "current"

    # A failed week must not remain a source of the current month. The month
    # rebuild uses the fresh day layer and admissible leaves instead.
    first_month_sources = {
        (item["object_id"], item["revision"])
        for item in latest_month["source_refs"]
    }
    assert (week_initial.object_id, week_initial.revision) not in first_month_sources
    assert (week_initial.object_id, latest_week["revision"]) not in first_month_sources
    assert (
        day_initial.object_id,
        latest_day["revision"],
    ) in first_month_sources
    assert (late.object_id, late.revision) in first_month_sources

    read_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only three-scale month read gate"
        ),
        subject_id="user_1",
    )
    assert read_runtime._summary_source_snapshot_is_fresh(
        latest_month,
        as_of=now + timedelta(minutes=1),
    ) is True

    stale_week_ref = {
        "object_id": week_initial.object_id,
        "revision": latest_week["revision"],
    }
    stale_month_ref = {
        "object_id": month_initial.object_id,
        "revision": month_initial.revision + 1,
    }
    dependencies_after_first_tick = store.list_payloads(
        object_type=ObjectType.DEPENDENCY
    )

    def edges_for(dependent_ref, dependency_type, dependencies):
        return [
            item for item in dependencies
            if item.get("dependent_ref") == dependent_ref
            and item.get("dependency_type") == dependency_type
        ]

    week_stale_edges = edges_for(
        stale_week_ref,
        "stale_summary_preserves_source",
        dependencies_after_first_tick,
    )
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in week_stale_edges
    } == week_initial_sources
    assert len(week_stale_edges) == len(week_initial_sources)
    month_stale_edges = edges_for(
        stale_month_ref,
        "stale_summary_preserves_source",
        dependencies_after_first_tick,
    )
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in month_stale_edges
    } == month_initial_sources
    assert len(month_stale_edges) == len(month_initial_sources)

    second_tick = scheduler.run_due(
        now=now + timedelta(minutes=5),
        scales=(SummaryScale.DAY, SummaryScale.WEEK, SummaryScale.MONTH),
        max_jobs=8,
        dimensions=(INTERACTION_DIMENSION,),
    )
    assert second_tick.failed == ()
    assert calls == {"day": 1, "week": 2, "month": 2}

    rebuilt_day = store.get_payload(day_initial.object_id)
    rebuilt_week = store.get_payload(week_initial.object_id)
    rebuilt_month = store.get_payload(month_initial.object_id)
    assert rebuilt_day["revision"] == day_initial.revision + 2
    assert rebuilt_week["revision"] == week_initial.revision + 2
    assert rebuilt_week["summary_status"] == "current"
    assert rebuilt_month["revision"] == month_initial.revision + 4
    assert rebuilt_month["summary_status"] == "current"
    final_month_sources = {
        (item["object_id"], item["revision"])
        for item in rebuilt_month["source_refs"]
    }
    assert (week_initial.object_id, rebuilt_week["revision"]) in final_month_sources
    assert (week_initial.object_id, week_initial.revision) not in final_month_sources
    assert (
        week_initial.object_id,
        week_initial.revision + 1,
    ) not in final_month_sources

    final_dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    month_current_edges = edges_for(
        {
            "object_id": month_initial.object_id,
            "revision": rebuilt_month["revision"],
        },
        "summary_uses_source",
        final_dependencies,
    )
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in month_current_edges
    } == final_month_sources
    assert len(month_current_edges) == len(final_month_sources)
    assert len({item["object_id"] for item in month_current_edges}) == len(
        month_current_edges
    )
    month_stale_edges_after_retry = edges_for(
        stale_month_ref,
        "stale_summary_preserves_source",
        final_dependencies,
    )
    assert len(month_stale_edges_after_retry) == len(month_initial_sources)
    assert read_runtime._summary_source_snapshot_is_fresh(
        rebuilt_month,
        as_of=now + timedelta(minutes=6),
    ) is True


def test_synthetic_scheduler_isolates_two_ai_self_owners_during_nested_stale_recovery(
    tmp_path,
):
    db = tmp_path / "synthetic-two-ai-self-owners.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    week_start = DAY - timedelta(days=6)
    owners = ("user_1", "user_2")

    for owner in owners:
        for suffix, hour in (("first", 8), ("second", 9)):
            at = DAY + timedelta(hours=hour)
            observation = Observation(
                object_id=f"obs_synthetic_two_ai_self_{owner}_{suffix}",
                subject_id=AI_SELF_SUBJECT_ID,
                occurred=TemporalExtent.point(at),
                learned_at=at,
                recorded_at=at,
                created_by="synthetic-test-two-ai-self-owners",
                source_kind="test_external",
                modality="text",
                value=f"synthetic_test_only {owner} AI-Self source {suffix}",
                metadata={
                    "dimension": AI_SELF_MAINTENANCE_DIMENSION,
                    "ai_self_owner_id": owner,
                },
            )
            store.commit(
                [observation],
                OperationRequest(
                    operation_name="test.synthetic_two_ai_self_owners.seed",
                    expected_world_revision=store.current_world_revision(),
                    reason="seed owner-isolated synthetic AI-Self sources",
                    idempotency_key=f"synthetic-two-ai-self:{owner}:{suffix}",
                    source_class=SourceClass.USER,
                ),
            )
    index.rebuild()

    def summary_service(owner):
        return DimensionSummaryService(
            store=store,
            index=index,
            subject_id=AI_SELF_SUBJECT_ID,
            source_subject_ids=(AI_SELF_SUBJECT_ID,),
            admission_subject_ids=(AI_SELF_SUBJECT_ID,),
            ai_self_owner_id=owner,
        )

    initial_refs = {}
    for owner in owners:
        service = summary_service(owner)
        day_input = service.prepare(
            dimension=AI_SELF_MAINTENANCE_DIMENSION,
            granularity="day",
            window_start=DAY,
            window_end=WINDOW_END,
        )
        assert day_input.sources
        day_ref = service.commit(
            day_input,
            content=f"synthetic_test_only {owner} initial day Summary",
            generated_at=DAY + timedelta(days=1),
        )
        stored_day_payload = store.get_payload(day_ref.object_id)
        assert service._source_is_admitted(
            day_ref.object_id,
            ObjectType.SUMMARY.value,
            stored_day_payload,
        ) is True
        assert service._summary_source_snapshot_is_fresh(stored_day_payload) is True
        search_page = index.search_mind(
            subject=AI_SELF_SUBJECT_ID,
            dimension=AI_SELF_MAINTENANCE_DIMENSION,
            time_range=(week_start, WINDOW_END),
            limit=100,
        )
        assert any(hit.object_id == day_ref.object_id for hit in search_page.hits)
        week_input = service.prepare(
            dimension=AI_SELF_MAINTENANCE_DIMENSION,
            granularity="week",
            window_start=week_start,
            window_end=WINDOW_END,
            include_summary_sources=True,
        )
        assert (day_ref.object_id, day_ref.revision) in {
            (source.object_id, source.revision)
            for source in week_input.sources
        }
        week_ref = service.commit(
            week_input,
            content=f"synthetic_test_only {owner} initial week Summary",
            generated_at=DAY + timedelta(days=1, minutes=1),
        )
        initial_refs[owner] = (day_ref, week_ref)

    late_at = DAY + timedelta(hours=11)
    late = Observation(
        object_id="obs_synthetic_two_ai_self_user_1_late",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(late_at),
        learned_at=late_at,
        recorded_at=late_at,
        created_by="synthetic-test-two-ai-self-owners",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only user_1 late AI-Self source",
        metadata={
            "dimension": AI_SELF_MAINTENANCE_DIMENSION,
            "ai_self_owner_id": "user_1",
        },
    )
    store.commit(
        [late],
        OperationRequest(
            operation_name="test.synthetic_two_ai_self_owners.late",
            expected_world_revision=store.current_world_revision(),
            reason="add a late source only to user_1 AI-Self",
            idempotency_key="synthetic-two-ai-self:user_1:late",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    class NoopDerivationScheduler:
        def reconcile(self):
            class Result:
                examined = 0
                scheduled = ()
            return Result()

        def ensure(self, _ref):
            return None

    def make_scheduler(owner, handler):
        return MultiScaleSummaryScheduler(
            store=store,
            index=index,
            summary_handler=handler,
            subject_id=AI_SELF_SUBJECT_ID,
            source_subject_ids=(AI_SELF_SUBJECT_ID,),
            ai_self_owner_id=owner,
            cognitive_derivation_scheduler=NoopDerivationScheduler(),
        )

    calls_user_1 = {"day": 0, "week": 0}

    def fail_user_1_day_once(prepared):
        calls_user_1[prepared.granularity] += 1
        if prepared.granularity == "day" and calls_user_1["day"] == 1:
            raise RuntimeError(
                "synthetic_test_only user_1 day Summary generation failure"
            )
        return f"synthetic_test_only user_1 rebuilt {prepared.granularity}"

    calls_user_2 = {"day": 0, "week": 0}

    def fail_user_2_week_once(prepared):
        calls_user_2[prepared.granularity] += 1
        if prepared.granularity == "week" and calls_user_2["week"] == 1:
            raise RuntimeError(
                "synthetic_test_only user_2 week Summary generation failure"
            )
        return f"synthetic_test_only user_2 rebuilt {prepared.granularity}"

    scheduler_user_1 = make_scheduler("user_1", fail_user_1_day_once)
    scheduler_user_2 = make_scheduler("user_2", fail_user_2_week_once)
    now = DAY + timedelta(days=8)

    # Owner 2 is reconciled first and must remain untouched by owner 1's later
    # stale/rebuild cycle, even though both share the same AI_SELF subject ID.
    stable_user_2 = scheduler_user_2.run_due(
        now=now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
    )
    day_2, week_2 = initial_refs["user_2"]
    assert store.get_payload(day_2.object_id)["revision"] == day_2.revision
    assert store.get_payload(week_2.object_id)["revision"] == week_2.revision
    assert stable_user_2.failed == ()

    changed_user_1 = scheduler_user_1.run_due(
        now=now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
    )
    day_1, week_1 = initial_refs["user_1"]
    assert calls_user_1 == {"day": 1, "week": 1}
    assert len(changed_user_1.failed) == 1
    assert changed_user_1.failed[0].job.scale is SummaryScale.DAY
    assert "synthetic_test_only user_1 day Summary generation failure" in (
        changed_user_1.failed[0].error
    )
    day_1_stale = store.get_payload(day_1.object_id)
    week_1_latest = store.get_payload(week_1.object_id)
    assert day_1_stale["revision"] == day_1.revision + 1
    assert day_1_stale["summary_status"] == "stale"
    assert week_1_latest["revision"] == week_1.revision + 2
    assert week_1_latest["summary_status"] == "current"
    assert (day_1.object_id, day_1.revision) not in {
        (item["object_id"], item["revision"])
        for item in week_1_latest["source_refs"]
    }
    assert store.get_payload(day_2.object_id)["revision"] == day_2.revision
    assert store.get_payload(week_2.object_id)["revision"] == week_2.revision

    # The next tick must retry user_1's failed child, then refresh the parent
    # whose earlier CURRENT revision was built without that child.
    retry_user_1 = scheduler_user_1.run_due(
        now=now + timedelta(minutes=5),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
    )
    assert retry_user_1.failed == ()
    assert calls_user_1 == {"day": 2, "week": 2}
    day_1_latest = store.get_payload(day_1.object_id)
    week_1_latest = store.get_payload(week_1.object_id)
    assert day_1_latest["revision"] == day_1.revision + 2
    assert day_1_latest["summary_status"] == "current"
    assert week_1_latest["revision"] == week_1.revision + 4
    assert week_1_latest["summary_status"] == "current"
    assert (day_1.object_id, day_1_latest["revision"]) in {
        (item["object_id"], item["revision"])
        for item in week_1_latest["source_refs"]
    }
    assert (day_1.object_id, day_1.revision) not in {
        (item["object_id"], item["revision"])
        for item in week_1_latest["source_refs"]
    }
    assert store.get_payload(day_2.object_id)["revision"] == day_2.revision
    assert store.get_payload(week_2.object_id)["revision"] == week_2.revision

    # Give owner 2 its own late source and independently run its scheduler.
    # Owner 1's already-recovered child/parent must remain pinned and unchanged.
    late_user_2_at = DAY + timedelta(hours=12)
    late_user_2 = Observation(
        object_id="obs_synthetic_two_ai_self_user_2_late",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(late_user_2_at),
        learned_at=late_user_2_at,
        recorded_at=late_user_2_at,
        created_by="synthetic-test-two-ai-self-owners",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only user_2 late AI-Self source",
        metadata={
            "dimension": AI_SELF_MAINTENANCE_DIMENSION,
            "ai_self_owner_id": "user_2",
        },
    )
    store.commit(
        [late_user_2],
        OperationRequest(
            operation_name="test.synthetic_two_ai_self_owners.user_2_late",
            expected_world_revision=store.current_world_revision(),
            reason="add an independent late source to user_2 AI-Self",
            idempotency_key="synthetic-two-ai-self:user_2:late",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    changed_user_2 = scheduler_user_2.run_due(
        now=now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
    )
    assert calls_user_2 == {"day": 1, "week": 1}
    assert len(changed_user_2.failed) == 1
    assert changed_user_2.failed[0].job.scale is SummaryScale.WEEK
    assert "synthetic_test_only user_2 week Summary generation failure" in (
        changed_user_2.failed[0].error
    )
    day_2_stale_rebuilt = store.get_payload(day_2.object_id)
    week_2_stale = store.get_payload(week_2.object_id)
    assert day_2_stale_rebuilt["revision"] == day_2.revision + 2
    assert day_2_stale_rebuilt["summary_status"] == "current"
    assert week_2_stale["revision"] == week_2.revision + 1
    assert week_2_stale["summary_status"] == "stale"
    # Owner 1 stays recovered while owner 2's parent is stale.
    assert store.get_payload(day_1.object_id)["revision"] == day_1_latest["revision"]
    assert store.get_payload(week_1.object_id)["revision"] == week_1_latest["revision"]

    retry_user_2 = scheduler_user_2.run_due(
        now=now + timedelta(minutes=10),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        max_jobs=8,
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
    )
    assert retry_user_2.failed == ()
    assert calls_user_2 == {"day": 1, "week": 2}
    day_2_latest = store.get_payload(day_2.object_id)
    week_2_latest = store.get_payload(week_2.object_id)
    assert day_2_latest["revision"] == day_2.revision + 2
    assert day_2_latest["summary_status"] == "current"
    assert week_2_latest["revision"] == week_2.revision + 2
    assert week_2_latest["summary_status"] == "current"
    assert (day_2.object_id, day_2_latest["revision"]) in {
        (item["object_id"], item["revision"])
        for item in week_2_latest["source_refs"]
    }
    # Owner 2's retry must not advance owner 1 again.
    assert store.get_payload(day_1.object_id)["revision"] == day_1_latest["revision"]
    assert store.get_payload(week_1.object_id)["revision"] == week_1_latest["revision"]

    current_dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    for owner, (day_ref, week_ref) in initial_refs.items():
        latest_day = store.get_payload(day_ref.object_id)
        latest_week = store.get_payload(week_ref.object_id)
        for summary_ref, payload in (
            (day_ref, latest_day),
            (week_ref, latest_week),
        ):
            assert payload["summary_status"] == "current"
            current_ref = {
                "object_id": payload["object_id"],
                "revision": payload["revision"],
            }
            current_edges = [
                item for item in current_dependencies
                if item.get("dependent_ref") == current_ref
                and item.get("dependency_type") == "summary_uses_source"
            ]
            expected_sources = {
                (item["object_id"], item["revision"])
                for item in payload["source_refs"]
            }
            assert {
                (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
                for item in current_edges
            } == expected_sources
            assert len(current_edges) == len(expected_sources)
            assert all(item.get("subject_id") == AI_SELF_SUBJECT_ID for item in current_edges)
            for item in current_edges:
                source = store.get_payload(
                    item["dependency_ref"]["object_id"],
                    revision=item["dependency_ref"]["revision"],
                )
                source_owner = str(
                    (source.get("metadata") or {}).get("ai_self_owner_id") or "user_1"
                )
                assert source_owner == owner

    # Both owners now have their own stale/recovery history. Every preserved
    # edge must stay inside the owner partition of its dependent Summary.
    stale_edges = [
        item for item in current_dependencies
        if item.get("dependency_type") == "stale_summary_preserves_source"
    ]
    assert stale_edges
    assert len({item["object_id"] for item in stale_edges}) == len(stale_edges)
    stale_edge_owners = set()
    for item in stale_edges:
        dependent = store.get_payload(
            item["dependent_ref"]["object_id"],
            revision=item["dependent_ref"]["revision"],
        )
        dependent_owner = (dependent.get("metadata") or {}).get("ai_self_owner_id")
        assert dependent_owner in owners
        stale_edge_owners.add(dependent_owner)
        source = store.get_payload(
            item["dependency_ref"]["object_id"],
            revision=item["dependency_ref"]["revision"],
        )
        source_owner = str(
            (source.get("metadata") or {}).get("ai_self_owner_id") or "user_1"
        )
        assert source_owner == dependent_owner
    assert stale_edge_owners == set(owners)

    read_runtime_user_1 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only owner_1 read after retry"
        ),
        subject_id="user_1",
    )
    read_runtime_user_2 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only owner_2 read after retry"
        ),
        subject_id="user_2",
    )
    read_cutoff = now + timedelta(minutes=15)
    assert read_runtime_user_1._summary_source_snapshot_is_fresh(
        week_1_latest,
        as_of=read_cutoff,
    ) is True
    assert read_runtime_user_2._summary_source_snapshot_is_fresh(
        week_2_latest,
        as_of=read_cutoff,
    ) is True
    assert read_runtime_user_1._summary_source_snapshot_is_fresh(
        week_2_latest,
        as_of=read_cutoff,
    ) is False
    assert read_runtime_user_2._summary_source_snapshot_is_fresh(
        week_1_latest,
        as_of=read_cutoff,
    ) is False

    read_runtime_user_1 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only user_1 owner-isolated read"
        ),
        subject_id="user_1",
    )
    read_runtime_user_2 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only user_2 owner-isolated read"
        ),
        subject_id="user_2",
    )
    latest_week_user_1 = store.get_payload(week_1.object_id)
    latest_week_user_2 = store.get_payload(week_2.object_id)
    read_cutoff = now + timedelta(minutes=10)
    assert read_runtime_user_1._summary_source_snapshot_is_fresh(
        latest_week_user_1,
        as_of=read_cutoff,
    ) is True
    assert read_runtime_user_2._summary_source_snapshot_is_fresh(
        latest_week_user_2,
        as_of=read_cutoff,
    ) is True
    assert read_runtime_user_1._summary_source_snapshot_is_fresh(
        latest_week_user_2,
        as_of=read_cutoff,
    ) is False
    assert read_runtime_user_2._summary_source_snapshot_is_fresh(
        latest_week_user_1,
        as_of=read_cutoff,
    ) is False


def test_scheduler_rechecks_world_revision_after_unchanged_comparison_race(tmp_path):
    store, index, _ = _seed(tmp_path)
    calls = {"count": 0}
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic refreshed summary with {len(prepared.sources)} sources"
        ),
        enable_daily_digest=False,
    )
    first = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert len(first.commits) == 1
    original_commit = first.commits[0]
    original_payload = store.get_payload(original_commit.object_id, revision=original_commit.revision)
    original_source_ids = {item["object_id"] for item in original_payload["source_refs"]}

    original_unchanged = scheduler._unchanged

    def compare_then_append(prepared):
        unchanged = original_unchanged(prepared)
        if calls["count"] == 0:
            calls["count"] += 1
            late = Observation(
                object_id="obs_summary_unchanged_world_race_late",
                subject_id="user_1",
                occurred=TemporalExtent.point(DAY + timedelta(hours=20)),
                learned_at=DAY + timedelta(days=2, minutes=1),
                recorded_at=DAY + timedelta(days=2, minutes=1),
                created_by="synthetic-summary-unchanged-world-race",
                source_kind="test_external",
                modality="text",
                value="synthetic late source committed during unchanged comparison",
                metadata={"dimension": INTERACTION_DIMENSION},
            )
            store.commit(
                [late],
                OperationRequest(
                    operation_name="test.summary_scheduler.unchanged_world_race",
                    expected_world_revision=store.current_world_revision(),
                    reason="inject an admissible same-window source during unchanged comparison",
                    idempotency_key="summary-scheduler-unchanged-world-race",
                    source_class=SourceClass.USER,
                ),
            )
            index.catch_up()
        return unchanged

    scheduler._unchanged = compare_then_append
    second = scheduler.run_due(
        now=DAY + timedelta(days=2, minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )

    assert calls["count"] == 1
    assert second.failed == ()
    assert len(second.commits) == 1
    assert second.skipped_unchanged == ()
    rebuilt = store.get_payload(second.commits[0].object_id, revision=second.commits[0].revision)
    assert second.commits[0].object_id == original_commit.object_id
    assert second.commits[0].revision == original_commit.revision + 2
    assert rebuilt["summary_status"] == "current"
    source_ids = {item["object_id"] for item in rebuilt["source_refs"]}
    assert "obs_summary_unchanged_world_race_late" in source_ids
    assert source_ids == original_source_ids | {"obs_summary_unchanged_world_race_late"}


def test_summary_publication_lease_rejects_owner_snapshot_reconciliation(tmp_path):
    store, index, _ = _seed(tmp_path)
    reconciled = {"count": 0}

    def reconcile_owner_snapshot():
        reconciled["count"] += 1
        # Synthetic owner-local state advances the World revision but lies
        # outside the Summary's selected day. The source set itself is stable.
        outside_window = Observation(
            object_id="obs_summary_guard_reconciliation_outside_window",
            subject_id="user_1",
            occurred=TemporalExtent.point(DAY - timedelta(days=1)),
            learned_at=DAY - timedelta(days=1),
            recorded_at=DAY - timedelta(days=1),
            created_by="synthetic-summary-publication-lease-test",
            source_kind="test_external",
            modality="text",
            value="synthetic owner snapshot reconciliation",
            metadata={"dimension": INTERACTION_DIMENSION},
        )
        store.commit(
            [outside_window],
            OperationRequest(
                operation_name="test.summary_snapshot_guard.reconcile",
                expected_world_revision=store.current_world_revision(),
                reason="advance synthetic owner-local snapshot before Summary publication",
                idempotency_key="summary-snapshot-guard-reconcile",
                source_class=SourceClass.USER,
            ),
        )

    service = DimensionSummaryService(
        store=store,
        index=index,
        source_snapshot_guard=reconcile_owner_snapshot,
    )
    prepared = _summary_window(service)
    original_refs = {(item.object_id, item.revision) for item in prepared.sources}

    with pytest.raises(StoreError):
        service.commit(
            prepared,
            content="synthetic Summary must not publish across owner snapshot reconciliation",
            generated_at=DAY + timedelta(days=1),
        )

    assert reconciled["count"] == 1
    assert {
        (item.object_id, item.revision)
        for item in service.prepare(
            dimension=INTERACTION_DIMENSION,
            granularity="day",
            window_start=DAY,
            window_end=WINDOW_END,
        ).sources
    } == original_refs
    assert store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1") == []
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1") == []


def test_summary_publication_lease_rejects_write_after_source_validation_before_commit(tmp_path):
    store, index, _ = _seed(tmp_path)
    service = DimensionSummaryService(store=store, index=index)
    prepared = _summary_window(service)
    original_refs = {(item.object_id, item.revision) for item in prepared.sources}
    original_validate = service._validate_sources
    concurrent_writes = {"count": 0}

    def validate_then_concurrent_write(prepared_input):
        original_validate(prepared_input)
        concurrent_writes["count"] += 1
        # Simulate another owner-local writer winning the race after the
        # Summary's source validation but before its atomic World commit.
        outside_window = Observation(
            object_id="obs_summary_lease_race_after_validation",
            subject_id="user_1",
            occurred=TemporalExtent.point(DAY - timedelta(days=1)),
            learned_at=DAY - timedelta(days=1),
            recorded_at=DAY - timedelta(days=1),
            created_by="synthetic-summary-publication-lease-race-test",
            source_kind="test_external",
            modality="text",
            value="synthetic concurrent owner-local write after source validation",
            metadata={"dimension": INTERACTION_DIMENSION},
        )
        store.commit(
            [outside_window],
            OperationRequest(
                operation_name="test.summary_publication_lease.concurrent_write",
                expected_world_revision=store.current_world_revision(),
                reason="advance synthetic World revision after Summary source validation",
                idempotency_key="summary-publication-lease-concurrent-write",
                source_class=SourceClass.USER,
            ),
        )

    service._validate_sources = validate_then_concurrent_write

    with pytest.raises(StoreError):
        service.commit(
            prepared,
            content="synthetic Summary must not publish across a concurrent World write",
            generated_at=DAY + timedelta(days=1),
        )

    assert concurrent_writes["count"] == 1
    assert {
        (item.object_id, item.revision)
        for item in DimensionSummaryService(store=store, index=index).prepare(
            dimension=INTERACTION_DIMENSION,
            granularity="day",
            window_start=DAY,
            window_end=WINDOW_END,
        ).sources
    } == original_refs
    assert store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1") == []
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1") == []

def test_summary_publication_lease_guard_failure_never_publishes_partial_summary(tmp_path):
    store, index, _ = _seed(tmp_path)
    reconciled = {"count": 0}

    def reconcile_then_fail():
        reconciled["count"] += 1
        outside_window = Observation(
            object_id="obs_summary_guard_failure_outside_window",
            subject_id="user_1",
            occurred=TemporalExtent.point(DAY - timedelta(days=1)),
            learned_at=DAY - timedelta(days=1),
            recorded_at=DAY - timedelta(days=1),
            created_by="synthetic-summary-publication-lease-failure-test",
            source_kind="test_external",
            modality="text",
            value="synthetic owner snapshot reconciliation before guard failure",
            metadata={"dimension": INTERACTION_DIMENSION},
        )
        store.commit(
            [outside_window],
            OperationRequest(
                operation_name="test.summary_snapshot_guard.reconcile_then_fail",
                expected_world_revision=store.current_world_revision(),
                reason="advance synthetic owner-local snapshot before raising from Summary guard",
                idempotency_key="summary-snapshot-guard-reconcile-then-fail",
                source_class=SourceClass.USER,
            ),
        )
        raise RuntimeError("synthetic owner snapshot reconciliation failed")

    service = DimensionSummaryService(
        store=store,
        index=index,
        source_snapshot_guard=reconcile_then_fail,
    )
    prepared = _summary_window(service)
    original_refs = {(item.object_id, item.revision) for item in prepared.sources}

    with pytest.raises(RuntimeError, match="synthetic owner snapshot reconciliation failed"):
        service.commit(
            prepared,
            content="synthetic Summary must not publish after guard failure",
            generated_at=DAY + timedelta(days=1),
        )

    assert reconciled["count"] == 1
    assert {
        (item.object_id, item.revision)
        for item in service.prepare(
            dimension=INTERACTION_DIMENSION,
            granularity="day",
            window_start=DAY,
            window_end=WINDOW_END,
        ).sources
    } == original_refs
    assert store.list_payloads(object_type=ObjectType.SUMMARY, subject_id="user_1") == []
    assert store.list_payloads(object_type=ObjectType.DEPENDENCY, subject_id="user_1") == []



def test_stale_summary_is_hidden_after_restart_until_recovery_rebuilds_current(tmp_path):
    store, index, _ingest = _seed(tmp_path)
    now = DAY + timedelta(days=2)
    initial_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            "synthetic_test_only initial CURRENT Summary"
        ),
        subject_id="user_1",
        enable_daily_digest=False,
    )
    initial = initial_scheduler.run_due(
        now=now,
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert initial.failed == ()
    assert len(initial.commits) == 1
    original = initial.commits[0]
    original_payload = store.get_payload(
        original.object_id,
        revision=original.revision,
    )
    assert original_payload["summary_status"] == "current"

    late = _commit_observation(
        store,
        object_id="obs_synthetic_stale_summary_restart_late_source",
        value="synthetic_test_only late source requires a Summary rebuild",
        occurred_at=DAY + timedelta(hours=11),
    )
    index.catch_up()

    def fail_generation(_prepared):
        raise RuntimeError(
            "synthetic_test_only fail Summary generation before restart"
        )

    failing_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=fail_generation,
        subject_id="user_1",
        enable_daily_digest=False,
    )
    failed = failing_scheduler.run_due(
        now=now + timedelta(minutes=1),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert len(failed.failed) == 1
    assert failed.commits == ()
    stale_payload = store.get_payload(original.object_id)
    assert stale_payload["revision"] == original.revision + 1
    assert stale_payload["summary_status"] == "stale"

    # Reopen the durable World and rebuild the search index before recovery.
    db = tmp_path / "world.db"
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    stale_search = reopened_index.search_mind(
        subject="user_1",
        dimension=INTERACTION_DIMENSION,
        object_types=("summary",),
        time_range=(DAY - timedelta(days=1), DAY + timedelta(days=3)),
        limit=20,
    )
    assert all(hit.object_id != original.object_id for hit in stale_search.hits)
    assert reopened.get_payload(original.object_id)["summary_status"] == "stale"

    recovery_scheduler = MultiScaleSummaryScheduler(
        store=reopened,
        index=reopened_index,
        summary_handler=lambda prepared: (
            "synthetic_test_only recovered CURRENT Summary"
        ),
        subject_id="user_1",
        enable_daily_digest=False,
    )
    recovered = recovery_scheduler.run_due(
        now=now + timedelta(minutes=2),
        scales=(SummaryScale.DAY,),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert recovered.failed == ()
    assert len(recovered.commits) == 1
    current = recovered.commits[0]
    assert current.object_id == original.object_id
    assert current.revision == original.revision + 2
    current_payload = reopened.get_payload(current.object_id)
    assert current_payload["summary_status"] == "current"
    assert (late.object_id, late.revision) in {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    }

    current_search = reopened_index.search_mind(
        subject="user_1",
        dimension=INTERACTION_DIMENSION,
        object_types=("summary",),
        time_range=(DAY - timedelta(days=1), DAY + timedelta(days=3)),
        limit=20,
    )
    matching = [
        hit for hit in current_search.hits
        if hit.object_id == current.object_id
    ]
    assert len(matching) == 1
    assert matching[0].revision == current.revision



def test_event_revision_stales_direct_summary_and_rebuilds_from_current_event_revision(tmp_path):
    from aios_core.contracts.enums import EventStatus
    from aios_core.events.service import (
        EventDimensionService,
        EventTransitionRequest,
        EventWriteRequest,
    )

    db = tmp_path / "event-revision-direct-summary-invalidation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    event_service = EventDimensionService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    summary_service = DimensionSummaryService(store=store, index=index)

    first_at = DAY + timedelta(hours=8)
    second_at = DAY + timedelta(hours=9)
    first_evidence = _commit_observation(
        store,
        object_id="obs_direct_event_summary_initial",
        value="synthetic initial evidence for a revisable EventAnchor",
        occurred_at=first_at,
        metadata={"dimension": "dim:events"},
    )
    revised_evidence = _commit_observation(
        store,
        object_id="obs_direct_event_summary_revision",
        value="synthetic revised evidence for the same EventAnchor",
        occurred_at=second_at,
        metadata={"dimension": "dim:events"},
    )
    event = event_service.form_event(
        EventWriteRequest(
            title="Synthetic revisable event for Summary lifecycle",
            interpretation="Synthetic initial interpretation.",
            event_time=TemporalExtent.point(first_at),
            evidence_refs=(ObjectRef(object_id=first_evidence.object_id, revision=1),),
            confidence=0.9,
        ),
        learned_at=first_at + timedelta(minutes=1),
    )
    event_ref_v1 = ObjectRef(object_id=event.event_id, revision=1)
    prepared_v1 = summary_service.prepare(
        dimension="dim:events",
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    assert (event.event_id, 1) in {
        (source.object_id, source.revision) for source in prepared_v1.sources
    }
    summary_v1 = summary_service.commit(
        prepared_v1,
        content="Synthetic daily summary pins EventAnchor revision one.",
        generated_at=DAY + timedelta(hours=10),
    )
    original = store.get_payload(summary_v1.object_id, revision=1)
    assert original["summary_status"] == "current"
    assert {
        (ref["object_id"], ref["revision"]) for ref in original["source_refs"]
    } >= {(event.event_id, 1)}

    transitioned = event_service.transition(
        EventTransitionRequest(
            event_ref=event_ref_v1,
            new_status=EventStatus.REVISED,
            reason="Synthetic event evidence and interpretation were revised.",
            evidence_refs=(ObjectRef(object_id=revised_evidence.object_id, revision=1),),
            replacement_interpretation="Synthetic revised interpretation grounded by new evidence.",
        ),
        changed_at=second_at + timedelta(minutes=1),
    )
    assert transitioned.new_revision == 2
    current_event = store.get_payload(event.event_id)
    assert current_event["revision"] == 2

    # A superseded revision remains pinned history, not a current Summary source.
    # The current REVISED Event is admissible only through its same-owner lineage.
    event_admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    historical_event = store.get_payload(event.event_id, revision=1)
    assert not event_admission.is_admitted(
        event.event_id,
        ObjectType.EVENT.value,
        historical_event,
    )
    assert event_admission.is_admitted(
        event.event_id,
        ObjectType.EVENT.value,
        current_event,
    )
    wrong_owner_event = dict(current_event)
    wrong_owner_event["subject_id"] = "user_2"
    assert not event_admission.is_admitted(
        event.event_id,
        ObjectType.EVENT.value,
        wrong_owner_event,
    )

    stale_summary = store.get_payload(summary_v1.object_id)
    assert stale_summary["revision"] == 2
    assert stale_summary["summary_status"] == "stale"
    assert stale_summary["status"] == "stale_review_required"
    stale_causes = stale_summary["metadata"]["stale_due_to_refs"]
    assert {
        (item["object_id"], item["revision"]) for item in stale_causes
    } >= {(event.event_id, 1)}

    prepared_v2 = summary_service.prepare(
        dimension="dim:events",
        granularity="day",
        window_start=DAY,
        window_end=WINDOW_END,
    )
    selected_v2 = {
        (source.object_id, source.revision) for source in prepared_v2.sources
    }
    assert (event.event_id, 2) in selected_v2
    assert (event.event_id, 1) not in selected_v2
    rebuilt = summary_service.commit(
        prepared_v2,
        content="Synthetic daily summary rebuilt from EventAnchor revision two.",
        generated_at=DAY + timedelta(hours=11),
    )
    assert rebuilt.object_id == summary_v1.object_id
    assert rebuilt.revision == 3
    latest = store.get_payload(summary_v1.object_id)
    assert latest["summary_status"] == "current"
    latest_refs = {
        (ref["object_id"], ref["revision"]) for ref in latest["source_refs"]
    }
    assert (event.event_id, 2) in latest_refs
    assert (event.event_id, 1) not in latest_refs
    assert store.get_payload(summary_v1.object_id, revision=1)["summary_status"] == "current"
    assert store.get_payload(summary_v1.object_id, revision=2)["summary_status"] == "stale"
