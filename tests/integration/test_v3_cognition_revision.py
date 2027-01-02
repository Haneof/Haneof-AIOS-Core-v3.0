from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import ErrorCode, MaintenanceClass, SourceClass
from aios_core.contracts.models import Dependency, EvidenceCoverage, EvidenceSet, Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent
from aios_core.policy.evidence import CognitionEvidencePolicy
from aios_core.query.search import WorldSearchIndex
from aios_core.revision.service import (
    ClaimRevisionRequest,
    CognitionRevisionService,
    STATUS_RETRACTED,
    STATUS_REVIEW_REQUIRED,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError
from aios_core.summaries.dimension_summary import DimensionSummaryService
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def _observation(oid: str, text: str, when: datetime) -> Observation:
    return Observation(
        object_id=oid,
        subject_id="user_1",
        occurred=TemporalExtent.point(when),
        learned_at=when,
        recorded_at=when,
        created_by="revision-test",
        source_kind="conversation",
        modality="text",
        value=text,
        metadata={"dimension": "dim:user_ai_interaction"},
    )


def _seed_world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    first = _observation("obs_pref_1", "我每天都喝茶。", NOW - timedelta(days=10))
    correction = _observation(
        "obs_pref_correction",
        "之前那段时间是喝茶，现在已经改成每天喝咖啡了。",
        NOW,
    )
    store.commit(
        [first, correction],
        OperationRequest(
            operation_name="test.seed",
            expected_world_revision=0,
            reason="seed old and correcting facts",
            idempotency_key="revision-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    writeback = CognitionWritebackService(store=store, index=index)

    a = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户当前偏好每天喝茶。",
            evidence_refs=(ObjectRef(object_id=first.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(days=9),
    )
    # C15-RCC-EVIDENCE-POLICY-001: a dependent Claim may still build on an earlier
    # Claim, but the earlier Claim can no longer be the *only* support. The real
    # Observation is pinned alongside it so the lineage still closes on a reality
    # leaf. The Claim -> Claim dependency edge under test here is unchanged, so the
    # revision/propagation semantics these tests cover are preserved exactly.
    b = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户的饮品习惯目前以茶为主。",
            evidence_refs=(
                ObjectRef(object_id=a.claim_id, revision=1),
                ObjectRef(object_id=first.object_id, revision=1),
            ),
            confidence=0.72,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(days=8),
    )
    return store, index, first, correction, a, b


def test_revise_claim_preserves_history_and_marks_dependents_review_required(tmp_path):
    store, index, first, correction, a, b = _seed_world(tmp_path)
    service = CognitionRevisionService(store=store, index=index)

    receipt = service.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="revise",
            reason="用户提供了更新后的当前饮品习惯",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            replacement_content="用户当前偏好每天喝咖啡。",
            confidence=0.9,
        ),
        changed_at=NOW,
    )

    old_claim = store.get_payload(a.claim_id, revision=1)
    current_claim = store.get_payload(a.claim_id)
    dependent_claim = store.get_payload(b.claim_id)

    assert old_claim["content"] == "用户当前偏好每天喝茶。"
    assert old_claim["revision"] == 1
    assert current_claim["revision"] == 2
    assert current_claim["content"] == "用户当前偏好每天喝咖啡。"
    assert current_claim["status"] == "active"

    assert dependent_claim["revision"] == 2
    assert dependent_claim["status"] == STATUS_REVIEW_REQUIRED
    assert {
        "object_id": a.claim_id,
        "revision": 1,
    } in dependent_claim["metadata"]["stale_due_to_refs"]
    assert (b.claim_id, 1) in receipt.stale_refs

    # Raw reality never gets rewritten by cognition correction.
    assert store.get_payload(first.object_id)["value"] == "我每天都喝茶。"
    assert store.get_payload(correction.object_id)["value"].endswith("每天喝咖啡了。")

    current_tea = index.recall_candidates(
        "喝茶",
        object_types=["claim"],
    )
    assert a.claim_id not in {hit.object_id for hit in current_tea.hits}
    assert b.claim_id not in {hit.object_id for hit in current_tea.hits}

    current_coffee = index.recall_candidates(
        "喝咖啡",
        object_types=["claim"],
    )
    assert a.claim_id in {hit.object_id for hit in current_coffee.hits}

    historical = store.get_payload(a.claim_id, revision=1)
    assert historical["content"] == "用户当前偏好每天喝茶。"


def test_retract_claim_creates_forward_tombstone_semantics_without_deleting_history(tmp_path):
    store, index, _, correction, a, b = _seed_world(tmp_path)
    service = CognitionRevisionService(store=store, index=index)

    receipt = service.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="retract",
            reason="旧理解不再可作为当前结论",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
        ),
        changed_at=NOW,
    )

    assert store.get_payload(a.claim_id, revision=1)["status"] == "active"
    latest = store.get_payload(a.claim_id)
    assert latest["revision"] == 2
    assert latest["status"] == STATUS_RETRACTED
    assert latest["knowledge_state"] == "conflict"
    assert store.get_payload(b.claim_id)["status"] == STATUS_REVIEW_REQUIRED
    assert receipt.mode == "retract"


def test_already_advanced_dependent_is_not_overwritten_by_old_dependency_propagation(tmp_path):
    store, index, _, correction, a, b = _seed_world(tmp_path)
    # Simulate the dependent already having been reviewed before upstream correction.
    current_b = store.get_payload(b.claim_id)
    from aios_core.contracts.models import Claim

    reviewed_b = Claim.model_validate(
        {
            **current_b,
            "revision": 2,
            "content": "用户饮品习惯正在变化，暂不下定论。",
            "confidence": 0.4,
            "learned_at": NOW - timedelta(days=1),
            "recorded_at": NOW - timedelta(days=1),
            "asserted_at": NOW - timedelta(days=1),
        }
    )
    store.commit(
        [reviewed_b],
        OperationRequest(
            operation_name="test.advance_dependent",
            expected_world_revision=store.current_world_revision(),
            reason="dependent already reviewed",
            idempotency_key="advance-dependent",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.catch_up()

    service = CognitionRevisionService(store=store, index=index)
    receipt = service.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="revise",
            reason="新证据更新旧理解",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            replacement_content="用户当前偏好每天喝咖啡。",
        ),
        changed_at=NOW,
    )

    assert store.get_payload(b.claim_id)["revision"] == 2
    assert store.get_payload(b.claim_id)["content"] == "用户饮品习惯正在变化，暂不下定论。"
    assert (b.claim_id, 1) in receipt.skipped_already_advanced_refs


def test_stale_dependent_can_be_re_evaluated_into_new_active_revision(tmp_path):
    store, index, _, correction, a, b = _seed_world(tmp_path)
    service = CognitionRevisionService(store=store, index=index)

    first = service.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="revise",
            reason="用户更新了当前饮品习惯",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            replacement_content="用户当前偏好每天喝咖啡。",
            confidence=0.9,
        ),
        changed_at=NOW,
    )
    assert store.get_payload(b.claim_id)["status"] == STATUS_REVIEW_REQUIRED

    second = service.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=b.claim_id, revision=2),
            mode="revise",
            reason="上游用户偏好已更新，重新评估饮品习惯结论",
            # Re-evaluating a stale dependent still cites the revised upstream Claim,
            # pinned alongside the real correcting Observation so the revision
            # lineage closes on a reality leaf (C15-RCC-EVIDENCE-POLICY-001).
            evidence_refs=(
                ObjectRef(object_id=a.claim_id, revision=2),
                ObjectRef(object_id=correction.object_id, revision=1),
            ),
            replacement_content="用户的当前饮品习惯以咖啡为主。",
            confidence=0.84,
        ),
        changed_at=NOW + timedelta(seconds=1),
    )

    latest_b = store.get_payload(b.claim_id)
    assert latest_b["revision"] == 3
    assert latest_b["status"] == "active"
    assert latest_b["content"] == "用户的当前饮品习惯以咖啡为主。"
    assert second.previous_revision == 2
    assert second.new_revision == 3

    current_tea = index.recall_candidates("以茶", object_types=["claim"])
    assert b.claim_id not in {hit.object_id for hit in current_tea.hits}

    current_coffee = index.recall_candidates("以咖啡为主", object_types=["claim"])
    assert b.claim_id in {hit.object_id for hit in current_coffee.hits}


def test_claim_revision_stales_dependent_summary_then_summary_can_rebuild(tmp_path):
    store, index, _, correction, a, _ = _seed_world(tmp_path)

    summaries = DimensionSummaryService(store=store, index=index)
    window_start = NOW - timedelta(days=10)
    window_end = NOW - timedelta(days=7)

    prepared = summaries.prepare(
        dimension="dim:ai_user_understanding",
        granularity="week",
        window_start=window_start,
        window_end=window_end,
    )
    assert any(item.object_id == a.claim_id for item in prepared.sources)

    first_summary = summaries.commit(
        prepared,
        content="这一阶段AI理解为：用户当前饮品偏好以茶为主。",
        generated_at=NOW - timedelta(days=7),
    )
    assert store.get_payload(first_summary.object_id)["summary_status"] == "current"

    revision = CognitionRevisionService(store=store, index=index)
    revision.apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=a.claim_id, revision=1),
            mode="revise",
            reason="用户明确更新当前饮品习惯",
            evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
            replacement_content="用户当前偏好每天喝咖啡。",
            confidence=0.9,
        ),
        changed_at=NOW,
    )

    stale_summary = store.get_payload(first_summary.object_id)
    assert stale_summary["revision"] == 2
    assert stale_summary["summary_status"] == "stale"
    assert stale_summary["status"] == STATUS_REVIEW_REQUIRED

    current_old_summary = index.recall_candidates(
        "饮品偏好以茶",
        object_types=["summary"],
    )
    assert first_summary.object_id not in {hit.object_id for hit in current_old_summary.hits}

    rebuilt_input = summaries.prepare(
        dimension="dim:ai_user_understanding",
        granularity="week",
        window_start=window_start,
        window_end=window_end,
    )
    rebuilt = summaries.commit(
        rebuilt_input,
        content="这一阶段AI更新理解为：用户当前饮品偏好已经改为咖啡。",
        generated_at=NOW + timedelta(seconds=2),
    )
    latest = store.get_payload(first_summary.object_id)
    assert rebuilt.revision == 3
    assert latest["summary_status"] == "current"
    assert latest["status"] == "active"
    assert "咖啡" in latest["content"]


def test_historical_writeback_uses_decision_cutoff_after_later_garbage_confirmation(tmp_path):
    from aios_core.cleaning import GarbageReviewService

    db = tmp_path / "writeback-asof.sqlite"
    store = SQLiteWorldStore(db)
    source = _observation("obs_writeback_asof", "transient historical evidence", NOW - timedelta(days=1))
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.writeback_asof",
            expected_world_revision=0,
            reason="synthetic historical source",
            idempotency_key="writeback-asof-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    writer = CognitionWritebackService(store=store, index=index)
    audit_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="review-only transient source claim",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.9,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(hours=2),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=audit_claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        candidate_reason="synthetic transient source",
        submitted_at=NOW - timedelta(hours=1),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic later independent confirmation",
        reviewed_at=NOW,
        reviewer_id="synthetic-reviewer",
    )
    assert result.review_state.value == "confirmed"
    historical = writer.commit_claim(
        ClaimWriteRequest(
            content="historical cognition learned before garbage confirmation",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(minutes=30),
    )
    historical_payload = store.get_payload(historical.claim_id)
    assert historical_payload["status"] == "active"
    assert GarbageSourceAdmission(store=store, subject_ids=("user_1",)).is_admitted(
        historical.claim_id, "claim", historical_payload
    ) is False


def test_historical_revision_uses_decision_cutoff_after_later_garbage_confirmation(tmp_path):
    from aios_core.cleaning import GarbageReviewService

    db = tmp_path / "revision-asof.sqlite"
    store = SQLiteWorldStore(db)
    source = _observation("obs_revision_asof", "transient historical evidence", NOW - timedelta(days=1))
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.revision_asof",
            expected_world_revision=0,
            reason="synthetic historical source",
            idempotency_key="revision-asof-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    writer = CognitionWritebackService(store=store, index=index)
    audit_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="review-only transient source claim",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.9,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(hours=2),
    )
    target = writer.commit_claim(
        ClaimWriteRequest(
            content="claim to historically revise",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(minutes=90),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=audit_claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        candidate_reason="synthetic transient source",
        submitted_at=NOW - timedelta(hours=1),
    )
    result = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic later independent confirmation",
        reviewed_at=NOW,
        reviewer_id="synthetic-reviewer",
    )
    assert result.review_state.value == "confirmed"
    revised = CognitionRevisionService(store=store, index=index).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=target.claim_id, revision=1),
            mode="revise",
            reason="historical correction before later garbage review",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            replacement_content="historically revised cognition",
        ),
        changed_at=NOW - timedelta(minutes=30),
    )
    latest = store.get_payload(target.claim_id)
    assert revised.new_revision == 2
    assert latest["status"] == "active"
    assert latest["content"] == "historically revised cognition"
    assert GarbageSourceAdmission(store=store, subject_ids=("user_1",)).is_admitted(
        target.claim_id, "claim", latest
    ) is False


def test_revision_rejects_target_not_yet_known_at_decision_cutoff(tmp_path):
    db = tmp_path / "revision-target-not-yet-known.sqlite"
    store = SQLiteWorldStore(db)
    source = _observation(
        "obs_revision_target_cutoff",
        "evidence known before the target Claim",
        NOW - timedelta(days=1),
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.revision_target_cutoff",
            expected_world_revision=0,
            reason="synthetic target cutoff boundary",
            idempotency_key="revision-target-cutoff-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    target = CognitionWritebackService(store=store, index=index).commit_claim(
        ClaimWriteRequest(
            content="Claim created after the proposed revision decision",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(minutes=60),
    )

    with pytest.raises(StoreError):
        CognitionRevisionService(store=store, index=index).apply(
            ClaimRevisionRequest(
                target_ref=ObjectRef(object_id=target.claim_id, revision=1),
                mode="revise",
                reason="decision precedes target existence",
                evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
                replacement_content="must not be written",
            ),
            changed_at=NOW - timedelta(minutes=90),
        )

    assert store.get_payload(target.claim_id)["revision"] == 1


def _seed_future_dependency_evidence_graph(tmp_path, *, target_claim: bool):
    db = tmp_path / ("future-dependency-revision.sqlite" if target_claim else "future-dependency-writeback.sqlite")
    store = SQLiteWorldStore(db)
    decision_cutoff = NOW - timedelta(hours=1)
    assistant = _observation(
        "obs_future_dependency_ai",
        "assistant-side evidence with no reality grounding yet",
        NOW - timedelta(hours=3),
    )
    user_source = _observation(
        "obs_future_dependency_user",
        "user-side reality evidence",
        NOW - timedelta(hours=3),
    )
    store.commit(
        [assistant],
        OperationRequest(
            operation_name="test.seed.future_dependency_ai",
            expected_world_revision=0,
            reason="synthetic AI cognition source",
            idempotency_key="future-dependency-ai-seed",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    store.commit(
        [user_source],
        OperationRequest(
            operation_name="test.seed.future_dependency_user",
            expected_world_revision=store.current_world_revision(),
            reason="synthetic user reality source",
            idempotency_key="future-dependency-user-seed",
            source_class=SourceClass.USER,
        ),
    )
    assistant_ref = ObjectRef(object_id=assistant.object_id, revision=1)
    user_ref = ObjectRef(object_id=user_source.object_id, revision=1)
    evidence_set = EvidenceSet(
        object_id="evs_future_dependency_graph",
        subject_id="user_1",
        learned_at=NOW - timedelta(hours=2),
        recorded_at=NOW - timedelta(hours=2),
        created_by="test.future_dependency_evidence",
        purpose="synthetic pre-decision evidence container",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=NOW - timedelta(hours=2),
            world_revision=store.current_world_revision(),
        ),
        member_refs=[assistant_ref],
        support_refs=[assistant_ref],
        selection_method="synthetic_pinned_member",
        coverage=EvidenceCoverage(
            expected_count=1,
            observed_count=1,
            coverage_ratio=1.0,
        ),
    )
    store.commit(
        [evidence_set],
        OperationRequest(
            operation_name="test.seed.future_dependency_evidence_set",
            expected_world_revision=store.current_world_revision(),
            reason="pre-decision evidence container without grounding edge",
            idempotency_key="future-dependency-evidence-set-seed",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.INDEX_META,
        ),
    )
    evidence_ref = ObjectRef(object_id=evidence_set.object_id, revision=1)
    target = None
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    if target_claim:
        target = CognitionWritebackService(store=store, index=index).commit_claim(
            ClaimWriteRequest(
                content="pre-existing target Claim for historical revision",
                evidence_refs=(user_ref,),
                confidence=0.8,
                dimension="dim:ai_user_understanding",
            ),
            learned_at=NOW - timedelta(minutes=90),
        )
    dependency = Dependency(
        object_id="dep_future_grounding_edge",
        subject_id="user_1",
        learned_at=NOW - timedelta(minutes=30),
        recorded_at=NOW - timedelta(minutes=30),
        created_by="test.future_dependency_edge",
        dependent_ref=evidence_ref,
        dependency_ref=user_ref,
        dependency_type="evidence_set_contains_source",
    )
    store.commit(
        [dependency],
        OperationRequest(
            operation_name="test.add.future_dependency_grounding",
            expected_world_revision=store.current_world_revision(),
            reason="dependency becomes known after historical decision cutoff",
            idempotency_key="future-dependency-grounding-edge",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.INDEX_META,
        ),
    )
    return store, index, evidence_ref, target, decision_cutoff


def test_historical_writeback_does_not_borrow_future_dependency_grounding(tmp_path):
    store, index, evidence_ref, _target, decision_cutoff = _seed_future_dependency_evidence_graph(
        tmp_path,
        target_claim=False,
    )
    policy = CognitionEvidencePolicy(store=store)
    assert policy.validate((evidence_ref,)).grounding_leaf_refs
    with pytest.raises(ValueError, match="leaf-grounded evidence closure rejected"):
        CognitionWritebackService(store=store, index=index).commit_claim(
            ClaimWriteRequest(
                content="historical Claim must not borrow future dependency edges",
                evidence_refs=(evidence_ref,),
                confidence=0.8,
                dimension="dim:ai_user_understanding",
            ),
            learned_at=decision_cutoff,
        )


def test_historical_revision_does_not_borrow_future_dependency_grounding(tmp_path):
    store, index, evidence_ref, target, decision_cutoff = _seed_future_dependency_evidence_graph(
        tmp_path,
        target_claim=True,
    )
    assert target is not None
    policy = CognitionEvidencePolicy(store=store)
    assert policy.validate((evidence_ref,)).grounding_leaf_refs
    before = store.get_payload(target.claim_id)
    assert before["revision"] == 1
    with pytest.raises(ValueError, match="leaf-grounded evidence closure rejected"):
        CognitionRevisionService(store=store, index=index).apply(
            ClaimRevisionRequest(
                target_ref=ObjectRef(object_id=target.claim_id, revision=1),
                mode="revise",
                reason="historical revision must not borrow future dependency edges",
                evidence_refs=(evidence_ref,),
                replacement_content="must not be written",
            ),
            changed_at=decision_cutoff,
        )
    after = store.get_payload(target.claim_id)
    assert after["revision"] == 1
    assert after["content"] == before["content"]

@pytest.mark.parametrize(
    "operation_kind",
    ["writeback", "revision_counter", "revision_retract"],
)
@pytest.mark.parametrize(
    "counter_timing",
    ["known_then_garbage", "not_yet_known"],
)
def test_counter_evidence_is_negative_only_and_respects_decision_cutoff(
    tmp_path,
    operation_kind,
    counter_timing,
):
    """Synthetic counter sources may be garbage, but cannot come from the future."""
    from aios_core.cleaning import GarbageReviewService
    from aios_core.contracts.enums import ErrorCode

    db = tmp_path / f"counter-cutoff-{operation_kind}-{counter_timing}.sqlite"
    store = SQLiteWorldStore(db)
    decision_cutoff = NOW + timedelta(minutes=10)

    def synthetic_observation(object_id, value, learned_at):
        return Observation(
            object_id=object_id,
            subject_id="user_1",
            occurred=TemporalExtent.point(learned_at),
            learned_at=learned_at,
            recorded_at=learned_at,
            created_by="synthetic test-only counter cutoff fixture",
            source_kind="conversation",
            modality="text",
            value=value,
            metadata={
                "dimension": "dim:user_ai_interaction",
                "synthetic_test_only": True,
            },
        )

    clean_source = synthetic_observation(
        "obs_synthetic_test_only_counter_cutoff_positive",
        "synthetic test-only positive support known before the decision",
        NOW - timedelta(hours=3),
    )
    garbage_counter_source = synthetic_observation(
        "obs_synthetic_test_only_counter_cutoff_garbage",
        "synthetic test-only negative evidence later confirmed as garbage",
        NOW - timedelta(hours=4),
    )
    future_counter_source = synthetic_observation(
        "obs_synthetic_test_only_counter_cutoff_future",
        "synthetic test-only counter source learned after the decision",
        decision_cutoff + timedelta(minutes=5),
    )
    store.commit(
        [clean_source, garbage_counter_source, future_counter_source],
        OperationRequest(
            operation_name="test.seed.synthetic_counter_cutoff_sources",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic test-only positive, garbage-counter and future-counter sources",
            idempotency_key="test:synthetic-counter-cutoff-sources",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    writer = CognitionWritebackService(store=store, index=index)
    clean_ref = ObjectRef(object_id=clean_source.object_id, revision=1)
    garbage_counter_ref = ObjectRef(
        object_id=garbage_counter_source.object_id,
        revision=1,
    )
    future_counter_ref = ObjectRef(
        object_id=future_counter_source.object_id,
        revision=1,
    )

    # Establish a durable audit Claim while its source is still admissible.
    audit_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="synthetic test-only audit Claim for later garbage confirmation",
            evidence_refs=(garbage_counter_ref,),
            confidence=0.9,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW + timedelta(minutes=1),
    )

    target = None
    if operation_kind != "writeback":
        target = writer.commit_claim(
            ClaimWriteRequest(
                content="synthetic test-only pre-existing Claim for replacement/retraction",
                evidence_refs=(clean_ref,),
                confidence=0.8,
                dimension="dim:ai_user_understanding",
            ),
            learned_at=NOW + timedelta(minutes=2),
        )

    # The garbage decision is deliberately later than decision_cutoff. It must
    # not erase a historical negative source, nor authorize a future source.
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=audit_claim.claim_id, revision=1),
        record_refs=(garbage_counter_ref,),
        candidate_reason="synthetic test-only transient counter source",
        submitted_at=decision_cutoff + timedelta(minutes=1),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic test-only later independent confirmation of garbage",
        reviewed_at=decision_cutoff + timedelta(minutes=2),
        reviewer_id="synthetic-test-only-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    ).is_admitted(
        garbage_counter_source.object_id,
        "observation",
        store.get_payload(garbage_counter_source.object_id, revision=1),
    ) is False

    selected_counter_ref = (
        garbage_counter_ref
        if counter_timing == "known_then_garbage"
        else future_counter_ref
    )
    before_world_revision = store.current_world_revision()

    if operation_kind == "writeback":
        action = lambda: writer.commit_claim(
            ClaimWriteRequest(
                content="synthetic test-only Claim with a separately labeled negative source",
                evidence_refs=(clean_ref,),
                counter_evidence_refs=(selected_counter_ref,),
                confidence=0.85,
                dimension="dim:ai_user_understanding",
            ),
            learned_at=decision_cutoff,
        )
    elif operation_kind == "revision_counter":
        action = lambda: CognitionRevisionService(store=store, index=index).apply(
            ClaimRevisionRequest(
                target_ref=ObjectRef(object_id=target.claim_id, revision=1),
                mode="revise",
                reason="synthetic test-only replacement with separate negative evidence",
                evidence_refs=(clean_ref,),
                counter_evidence_refs=(selected_counter_ref,),
                replacement_content="synthetic test-only replacement supported by clean evidence",
            ),
            changed_at=decision_cutoff,
        )
    else:
        # In retract mode evidence_refs are deliberately the negative channel;
        # rejecting known garbage here would make garbage retraction self-blocking.
        action = lambda: CognitionRevisionService(store=store, index=index).apply(
            ClaimRevisionRequest(
                target_ref=ObjectRef(object_id=target.claim_id, revision=1),
                mode="retract",
                reason="synthetic test-only retraction grounded in negative evidence",
                evidence_refs=(selected_counter_ref,),
            ),
            changed_at=decision_cutoff,
        )

    if counter_timing == "not_yet_known":
        with pytest.raises(StoreError) as raised:
            action()
        assert raised.value.code is ErrorCode.NOT_FOUND
        assert store.current_world_revision() == before_world_revision
        if target is not None:
            assert store.get_payload(target.claim_id)["revision"] == 1
        return

    receipt = action()
    if operation_kind == "writeback":
        persisted_claim = store.get_payload(receipt.claim_id)
        counter_set_ref = persisted_claim["counter_evidence_set_refs"][0]
    elif operation_kind == "revision_counter":
        persisted_claim = store.get_payload(target.claim_id)
        assert persisted_claim["revision"] == 2
        counter_set_ref = persisted_claim["counter_evidence_set_refs"][-1]
    else:
        persisted_claim = store.get_payload(target.claim_id)
        assert persisted_claim["revision"] == 2
        counter_set_ref = persisted_claim["counter_evidence_set_refs"][-1]

    counter_set = store.get_payload(
        counter_set_ref["object_id"],
        revision=counter_set_ref["revision"],
    )
    assert counter_set["counter_refs"] == [
        {"object_id": garbage_counter_source.object_id, "revision": 1}
    ]
    assert counter_set["member_refs"] == [
        {"object_id": garbage_counter_source.object_id, "revision": 1}
    ]


def test_evidence_policy_propagates_non_not_found_storage_failure(tmp_path, monkeypatch):
    """A storage outage during lineage traversal must not become a semantic rejection."""
    store, index, _first, correction, _a, _b = _seed_world(tmp_path)
    writer = CognitionWritebackService(store=store, index=index)
    original_record = store.object_revision_record

    def fail_evidence_revision_record(object_id, **kwargs):
        if object_id == correction.object_id and kwargs.get("revision") == 1:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic evidence-lineage storage outage",
                context={"object_id": object_id, "revision": 1},
            )
        return original_record(object_id, **kwargs)

    monkeypatch.setattr(store, "object_revision_record", fail_evidence_revision_record)
    world_revision = store.current_world_revision()
    with pytest.raises(StoreError) as caught:
        writer.commit_claim(
            ClaimWriteRequest(
                content="synthetic test-only Claim must surface lineage storage outage",
                evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
                confidence=0.8,
                dimension="dim:ai_user_understanding",
            ),
            learned_at=NOW,
        )
    assert caught.value.code is ErrorCode.STORAGE_FAILURE
    assert store.current_world_revision() == world_revision


def test_exact_revision_replay_propagates_dependent_read_storage_failure(
    tmp_path, monkeypatch
):
    from aios_core.contracts.enums import ErrorCode

    store, index, _, correction, target, dependent = _seed_world(tmp_path)
    service = CognitionRevisionService(store=store, index=index)
    request = ClaimRevisionRequest(
        target_ref=ObjectRef(object_id=target.claim_id, revision=1),
        mode="revise",
        reason="synthetic replay read failure regression",
        evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
        replacement_content="synthetic revised Claim for replay failure regression",
        confidence=0.9,
    )
    first = service.apply(request, changed_at=NOW)
    assert (dependent.claim_id, 1) in first.stale_refs
    assert store.get_payload(dependent.claim_id)["revision"] == 2

    original_get_payload = store.get_payload

    def fail_stale_dependent_read(object_id, **kwargs):
        if object_id == dependent.claim_id and kwargs.get("revision") == 2:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic exact-replay dependent read failure",
                context={"object_id": object_id, "revision": 2},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_stale_dependent_read)
    with pytest.raises(StoreError) as caught:
        service.apply(request, changed_at=NOW)
    assert caught.value.code is ErrorCode.STORAGE_FAILURE

    # The failed replay must not mutate World state; after recovery it reconstructs
    # the same durable stale-dependent receipt from the committed exact operation.
    assert original_get_payload(dependent.claim_id)["revision"] == 2
    monkeypatch.setattr(store, "get_payload", original_get_payload)
    replayed = service.apply(request, changed_at=NOW)
    assert replayed.new_revision == first.new_revision
    assert replayed.world_revision == first.world_revision
    assert (dependent.claim_id, 1) in replayed.stale_refs
