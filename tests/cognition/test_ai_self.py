from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
import pytest

from aios_core.cognition.ai_self import (
    AISelfMindTracker,
    PromiseStatus,
    SymbioticPosture,
)
from aios_core.cleaning import GarbageReviewService
from aios_core.curves.dimension_curve import DimensionCurveTracker
from aios_core.contracts.enums import ClaimType, DimensionLifecycle, KnowledgeState, ObjectType, SourceClass
from aios_core.contracts.models import Claim, EvidenceSet, Observation, ObjectRef
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries.dimension_summary import DimensionSummaryService

NOW = datetime(2026, 10, 19, 10, 0, tzinfo=timezone.utc)


def test_promise_event_identity_is_idempotent_but_distinct_events_are_separate(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    event_at = datetime.now(timezone.utc)

    first = tracker.record_promise(
        description="对同一事件重复调用时保持幂等。",
        committed_at=event_at,
    )
    replay = tracker.record_promise(
        description="对同一事件重复调用时保持幂等。",
        committed_at=event_at,
    )
    second_event = tracker.record_promise(
        description="对同一事件重复调用时保持幂等。",
        committed_at=event_at + timedelta(seconds=1),
    )

    assert first.promise_id == replay.promise_id
    assert first.revision == replay.revision == 1
    assert second_event.promise_id != first.promise_id
    assert store.get_payload(first.promise_id)["revision"] == 1
    assert store.get_payload(second_event.promise_id)["revision"] == 1


def test_record_promise_and_active_liabilities(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    receipt = tracker.record_promise(
        description="明天早上7点提醒您空腹服药",
        due_time=NOW + timedelta(hours=21),
        committed_at=NOW,
    )

    assert receipt.revision == 1
    assert receipt.status == PromiseStatus.PROMISED
    assert "空腹服药" in receipt.description

    active = tracker.get_active_promises()
    assert len(active) == 1
    assert active[0].status == PromiseStatus.PROMISED
    assert active[0].red_line_offset_receipt == "DEBIT_LIABILITY"


def test_fulfill_promise_with_red_line_offset(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    p = tracker.record_promise(
        description="下午3点整理好项目周报",
        due_time=NOW + timedelta(hours=5),
        committed_at=NOW,
    )

    # Fulfill with red-line credit offset
    fulfilled = tracker.fulfill_promise(
        promise_id=p.promise_id,
        fulfilment_note="已于 14:50 提前交付周报",
        fulfilled_at=NOW + timedelta(hours=4, minutes=50),
    )

    assert fulfilled.revision == 2
    assert fulfilled.status == PromiseStatus.FULFILLED

    # Active liabilities cleared
    active = tracker.get_active_promises()
    assert len(active) == 0

    all_p = tracker.get_all_promises()
    assert len(all_p) == 1
    assert all_p[0].status == PromiseStatus.FULFILLED
    assert all_p[0].red_line_offset_receipt == "CREDIT_RED_LINE_OFFSET"


def test_fulfilment_persists_pinned_evidence_in_claim_source_refs(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    known_at = datetime.now(timezone.utc)
    source = Observation(
        object_id="obs:fulfilled-evidence-source",
        subject_id="user_1",
        occurred=TemporalExtent.point(known_at),
        learned_at=known_at,
        recorded_at=known_at,
        created_by="test:fulfilment_evidence",
        source_kind="conversation",
        modality="text",
        value="交付物已提交并得到确认。",
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_fulfilment_evidence_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed pinned fulfillment evidence",
            idempotency_key="test:fulfilment-evidence-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset:fulfilled-evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(known_at),
        learned_at=known_at,
        recorded_at=known_at,
        created_by="test:fulfilment_evidence",
        purpose="Ground the fulfilled promise in user-visible delivery evidence.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=known_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.fulfilment_evidence.v1",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_fulfilment_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist fulfillment evidence",
            idempotency_key="test:fulfilment-evidence",
            source_class=SourceClass.USER,
        ),
    )
    context_evidence = EvidenceSet(
        object_id="evset:promise-creation-context",
        subject_id="user_1",
        occurred=TemporalExtent.point(known_at),
        learned_at=known_at,
        recorded_at=known_at,
        created_by="test:promise_creation_context",
        purpose="Ground the original AI promise in the user's explicit request.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=known_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.promise_creation_context.v1",
    )
    store.commit(
        [context_evidence],
        OperationRequest(
            operation_name="test.seed_promise_creation_context",
            expected_world_revision=store.current_world_revision(),
            reason="persist original AI promise context",
            idempotency_key="test:promise-creation-context",
            source_class=SourceClass.USER,
        ),
    )
    promise = tracker.record_promise(
        description="提交指定交付物并由用户确认。",
        committed_at=known_at,
        context_evidence_refs=[
            ObjectRef(object_id=context_evidence.object_id, revision=1)
        ],
    )
    result = tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_evidence_ref=ObjectRef(
            object_id=evidence.object_id,
            revision=1,
        ),
        fulfilment_note="已提交且有证据。",
        fulfilled_at=known_at + timedelta(minutes=1),
    )

    assert result.revision == 2
    persisted = store.get_payload(promise.promise_id, revision=2)
    refs = {
        (item["object_id"], item["revision"])
        for item in persisted["source_refs"]
    }
    assert refs == {
        (promise.promise_id, 1),
        (context_evidence.object_id, 1),
        (evidence.object_id, 1),
    }
    persisted_evidence_ref = persisted["metadata"]["fulfilment_evidence_ref"]
    assert persisted_evidence_ref["object_id"] == evidence.object_id
    assert persisted_evidence_ref["revision"] == 1


def test_cancel_preserves_original_promise_context_source_refs(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    now = datetime.now(timezone.utc)
    source = Observation(
        object_id="obs:cancel-context-source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:cancel_context",
        source_kind="conversation",
        modality="text",
        value="用户要求创建后续可取消的安排。",
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_cancel_context_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed original cancellation context",
            idempotency_key="test:cancel-context-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset:cancel-context",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:cancel_context",
        purpose="Ground the initial promise in user context.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.cancel_context.v1",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_cancel_context_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist original cancellation context",
            idempotency_key="test:cancel-context-evidence",
            source_class=SourceClass.USER,
        ),
    )
    promise = tracker.record_promise(
        description="创建一项之后可取消的安排。",
        committed_at=now,
        context_evidence_refs=[ObjectRef(object_id=evidence.object_id, revision=1)],
    )
    tracker.cancel_promise(
        promise_id=promise.promise_id,
        cancellation_reason="安排变化，取消。",
        cancelled_at=now + timedelta(minutes=2),
    )

    revision_two = store.get_payload(promise.promise_id, revision=2)
    refs = {
        (item["object_id"], item["revision"])
        for item in revision_two["source_refs"]
    }
    assert refs == {
        (promise.promise_id, 1),
        (evidence.object_id, 1),
    }


def test_fulfilment_rejects_invalid_evidence_before_claim_revision(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    now = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description="只有有效证据才能兑现这条承诺。",
        committed_at=now,
    )

    foreign_source = Observation(
        object_id="obs:foreign-fulfilment-source",
        subject_id="user_2",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:foreign_fulfilment_evidence",
        source_kind="conversation",
        modality="text",
        value="其他主体的交付证据。",
    )
    store.commit(
        [foreign_source],
        OperationRequest(
            operation_name="test.seed_foreign_fulfilment_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed foreign fulfillment source",
            idempotency_key="test:foreign-fulfilment-source",
            source_class=SourceClass.USER,
        ),
    )
    foreign_evidence = EvidenceSet(
        object_id="evset:foreign-fulfilment",
        subject_id="user_2",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:foreign_fulfilment_evidence",
        purpose="foreign subject evidence must never support AI promise fulfillment",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=foreign_source.object_id, revision=1)],
        selection_method="test.foreign_fulfilment.v1",
    )
    store.commit(
        [foreign_evidence],
        OperationRequest(
            operation_name="test.seed_foreign_fulfilment_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist foreign fulfillment evidence",
            idempotency_key="test:foreign-fulfilment-evidence",
            source_class=SourceClass.USER,
        ),
    )

    with pytest.raises(ValueError, match="context evidence rejected by source admission policy"):
        tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_evidence_ref=ObjectRef(
                object_id=foreign_evidence.object_id,
                revision=1,
            ),
        )
    with pytest.raises(ValueError, match="pinned revisions"):
        tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_evidence_ref=ObjectRef(
                object_id=foreign_evidence.object_id,
            ),
        )
    assert store.get_payload(promise.promise_id)["revision"] == 1
    assert tracker.get_active_promises()[0].status == PromiseStatus.PROMISED


def test_cancel_promise_offset(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    p = tracker.record_promise(
        description="今晚预约羽毛球馆",
        committed_at=NOW,
    )

    cancelled = tracker.cancel_promise(
        promise_id=p.promise_id,
        cancellation_reason="用户临时出差，取消预订要求",
        cancelled_at=NOW + timedelta(hours=2),
    )

    assert cancelled.revision == 2
    assert cancelled.status == PromiseStatus.CANCELLED

    active = tracker.get_active_promises()
    assert len(active) == 0


def test_record_promise_persists_pinned_context_evidence_and_detects_identity_conflict(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.refs import SourceRef
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    now = datetime.now(timezone.utc)
    source = Observation(
        object_id="obs:promise-context-positive",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:promise_context",
        source_kind="conversation",
        modality="text",
        value="用户明确提出需要跟进的事项。",
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_promise_context_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed pinned promise context evidence source",
            idempotency_key="test:promise-context-source",
            source_class=SourceClass.USER,
        ),
    )
    source_world_revision = store.current_world_revision()
    evidence = EvidenceSet(
        object_id="evset:promise-context-positive",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:promise_context",
        purpose="Ground the AI promise in the user's request.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=source_world_revision,
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.pinned_context.v1",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_promise_context_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist pinned promise context evidence",
            idempotency_key="test:promise-context-evidence",
            source_class=SourceClass.USER,
        ),
    )
    evidence_ref = ObjectRef(object_id=evidence.object_id, revision=1)
    promise = tracker.record_promise(
        description="根据用户的明确请求进行跟进。",
        committed_at=now,
        context_evidence_refs=[evidence_ref],
    )
    persisted = store.get_payload(promise.promise_id)
    assert persisted["source_refs"] == [
        SourceRef(object_id=evidence.object_id, revision=1).model_dump(mode="json")
    ]

    alternate_evidence = EvidenceSet(
        object_id="evset:promise-context-alternate",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:promise_context",
        purpose="A different source selection for the same asserted promise event.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.pinned_context.v1",
    )
    store.commit(
        [alternate_evidence],
        OperationRequest(
            operation_name="test.seed_alternate_promise_context",
            expected_world_revision=store.current_world_revision(),
            reason="seed alternate context for identity conflict",
            idempotency_key="test:alternate-promise-context",
            source_class=SourceClass.USER,
        ),
    )
    with pytest.raises(ValueError, match="promise identity conflict"):
        tracker.record_promise(
            description="根据用户的明确请求进行跟进。",
            committed_at=now,
            context_evidence_refs=[
                ObjectRef(object_id=alternate_evidence.object_id, revision=1)
            ],
        )


def test_record_promise_rejects_unpinned_stale_foreign_and_future_context(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    now = datetime.now(timezone.utc)

    def seed_evidence(
        suffix: str,
        *,
        subject_id: str = "user_1",
        source_subject_id: str = "user_1",
        stale: bool = False,
        learned_offset: timedelta = timedelta(seconds=1),
    ) -> EvidenceSet:
        evidence_learned_at = now + learned_offset
        source_available_at = min(now, evidence_learned_at)
        source = Observation(
            object_id=f"obs:promise-context:{suffix}",
            subject_id=source_subject_id,
            occurred=TemporalExtent.point(source_available_at),
            learned_at=source_available_at,
            recorded_at=source_available_at,
            created_by="test:promise_context_negative",
            source_kind="conversation",
            modality="text",
            value=f"source {suffix}",
        )
        store.commit(
            [source],
            OperationRequest(
                operation_name="test.seed_context_source",
                expected_world_revision=store.current_world_revision(),
                reason="seed context negative source",
                idempotency_key=f"test:context-source:{suffix}",
                source_class=SourceClass.USER,
            ),
        )
        source_world_revision = store.current_world_revision()
        evidence = EvidenceSet(
            object_id=f"evset:promise-context:{suffix}",
            subject_id=subject_id,
            occurred=TemporalExtent.point(source_available_at),
            learned_at=evidence_learned_at,
            recorded_at=evidence_learned_at,
            created_by="test:promise_context_negative",
            purpose="negative context evidence fixture",
            knowledge_window=KnowledgeWindow(
                # The source Observation must already be available at the
                # exact snapshot cutoff. Keep future EvidenceSets learned in
                # the future while pinning their source at the current cutoff.
                knowledge_cutoff=source_available_at,
                world_revision=source_world_revision,
            ),
            member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
            selection_method="test.pinned_context.v1",
            stale=stale,
        )
        assert source.learned_at <= evidence.knowledge_window.knowledge_cutoff
        assert evidence.knowledge_window.knowledge_cutoff <= evidence.learned_at
        store.commit(
            [evidence],
            OperationRequest(
                operation_name="test.seed_context_evidence",
                expected_world_revision=store.current_world_revision(),
                reason="seed context evidence negative fixture",
                idempotency_key=f"test:context-evidence:{suffix}",
                source_class=SourceClass.USER,
            ),
        )
        return evidence

    unpinned = seed_evidence("unpinned")
    with pytest.raises(ValueError, match="pinned revisions"):
        tracker.record_promise(
            description="Reject unpinned context.",
            context_evidence_refs=[ObjectRef(object_id=unpinned.object_id)],
        )

    stale = seed_evidence("stale", stale=True, learned_offset=timedelta(seconds=-1))
    with pytest.raises(ValueError, match="context evidence rejected by source admission policy"):
        tracker.record_promise(
            description="Reject stale context.",
            context_evidence_refs=[ObjectRef(object_id=stale.object_id, revision=1)],
        )

    foreign = seed_evidence(
        "foreign",
        subject_id="user_2",
        source_subject_id="user_2",
        learned_offset=timedelta(seconds=-1),
    )
    with pytest.raises(ValueError, match="crosses AI-self/user subject boundary"):
        tracker.record_promise(
            description="Reject foreign subject context.",
            context_evidence_refs=[ObjectRef(object_id=foreign.object_id, revision=1)],
        )

    future = seed_evidence(
        "future",
        learned_offset=timedelta(days=1),
    )
    with pytest.raises(ValueError, match="not yet known"):
        tracker.record_promise(
            description="Reject future context.",
            context_evidence_refs=[ObjectRef(object_id=future.object_id, revision=1)],
        )


def test_promise_transitions_reject_foreign_and_non_promise_claims(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    foreign = Claim(
        object_id="clm_foreign_ai_rapport_promise",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:foreign_promise",
        claimant_id="user_1",
        claim_type=ClaimType.PROMISE,
        content="不是 AI 主体的承诺。",
        asserted_at=NOW,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=1.0,
        metadata={
            "dimension": "dim:ai_promises_ledger",
            "promise_status": PromiseStatus.PROMISED.value,
        },
    )
    non_promise = Claim(
        object_id="clm_ai_self_not_a_promise",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:non_promise",
        claimant_id="ai_agent_self",
        claim_type=ClaimType.FACT,
        content="这是一条事实，不是承诺。",
        asserted_at=NOW,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=1.0,
        metadata={"dimension": "dim:ai_promises_ledger"},
    )
    store.commit(
        [foreign, non_promise],
        OperationRequest(
            operation_name="test.seed_unowned_ai_promise_entries",
            expected_world_revision=store.current_world_revision(),
            reason="seed foreign and non-promise negative fixtures",
            idempotency_key="test:seed-unowned-ai-promises",
            source_class=SourceClass.PLATFORM,
        ),
    )

    for promise_id in (foreign.object_id, non_promise.object_id):
        with pytest.raises(ValueError):
            tracker.fulfill_promise(promise_id=promise_id)
        with pytest.raises(ValueError):
            tracker.cancel_promise(
                promise_id=promise_id,
                cancellation_reason="negative ownership test",
            )

    assert store.get_payload(foreign.object_id)["revision"] == 1
    assert store.get_payload(non_promise.object_id)["revision"] == 1


def test_fulfil_and_cancel_transitions_cannot_be_repeated(tmp_path):
    from aios_core.contracts.models import EvidenceSet, Observation
    from aios_core.contracts.time import KnowledgeWindow

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    fulfilled_at = NOW + timedelta(hours=1)
    evidence_time = NOW + timedelta(minutes=30)
    source = Observation(
        object_id="obs:promise-fulfilment-replay",
        subject_id="user_1",
        occurred=TemporalExtent.point(evidence_time),
        learned_at=evidence_time,
        recorded_at=evidence_time,
        created_by="test:promise_fulfilment_replay",
        source_kind="conversation",
        modality="text",
        value="[SYNTHETIC] fulfillment evidence for idempotent replay",
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_promise_fulfilment_replay_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pinned fulfillment evidence",
            idempotency_key="test:promise-fulfilment-replay-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset:promise-fulfilment-replay",
        subject_id="user_1",
        occurred=TemporalExtent.point(evidence_time),
        learned_at=evidence_time,
        recorded_at=evidence_time,
        created_by="test:promise_fulfilment_replay",
        purpose="[SYNTHETIC] pin fulfillment evidence for replay test",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=evidence_time,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.promise_fulfilment_replay.v1",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_promise_fulfilment_replay_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned fulfillment evidence",
            idempotency_key="test:promise-fulfilment-replay-evidence",
            source_class=SourceClass.USER,
        ),
    )
    evidence_ref = ObjectRef(object_id=evidence.object_id, revision=1)

    fulfilled = tracker.record_promise(
        description="重复兑现请求必须幂等。",
        committed_at=NOW,
    )
    first_receipt = tracker.fulfill_promise(
        promise_id=fulfilled.promise_id,
        fulfilment_note="[SYNTHETIC] completed exactly as committed",
        fulfilled_at=fulfilled_at,
        fulfilment_evidence_ref=evidence_ref,
    )
    first_revision = store.get_payload(fulfilled.promise_id)["revision"]
    replay_receipt = tracker.fulfill_promise(
        promise_id=fulfilled.promise_id,
        fulfilment_note="[SYNTHETIC] completed exactly as committed",
        fulfilled_at=fulfilled_at,
        fulfilment_evidence_ref=evidence_ref,
    )
    assert replay_receipt == first_receipt
    assert replay_receipt.revision == first_revision == 2
    assert store.get_payload(fulfilled.promise_id)["revision"] == first_revision

    with pytest.raises(ValueError, match="Cannot fulfill promise in status fulfilled"):
        tracker.fulfill_promise(
            promise_id=fulfilled.promise_id,
            fulfilment_note="[SYNTHETIC] completed exactly as committed",
            fulfilled_at=fulfilled_at + timedelta(seconds=1),
            fulfilment_evidence_ref=evidence_ref,
        )
    with pytest.raises(ValueError, match="Cannot fulfill promise in status fulfilled"):
        tracker.fulfill_promise(
            promise_id=fulfilled.promise_id,
            fulfilment_note="[SYNTHETIC] completed exactly as committed",
            fulfilled_at=fulfilled_at,
            fulfilment_evidence_ref=ObjectRef(
                object_id="evset:synthetic-different-evidence",
                revision=1,
            ),
        )

    cancelled = tracker.record_promise(
        description="重复取消必须拒绝。",
        committed_at=NOW + timedelta(hours=2),
    )
    tracker.cancel_promise(
        promise_id=cancelled.promise_id,
        cancellation_reason="用户取消。",
        cancelled_at=NOW + timedelta(hours=3),
    )
    with pytest.raises(ValueError, match="Cannot cancel promise in status cancelled"):
        tracker.cancel_promise(
            promise_id=cancelled.promise_id,
            cancellation_reason="重复取消。",
        )

    assert store.get_payload(fulfilled.promise_id)["revision"] == 2
    assert store.get_payload(cancelled.promise_id)["revision"] == 2


def test_rapport_and_posture_evaluation(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    # Initial state: no promises
    initial_rapport = tracker.evaluate_rapport()
    assert initial_rapport.rapport_score == 0.5
    assert initial_rapport.current_posture == SymbioticPosture.OLD_FRIEND

    # Fulfill 3 promises sequentially
    for i in range(1, 4):
        rec = tracker.record_promise(
            description=f"承诺事项 {i}",
            committed_at=NOW + timedelta(hours=i),
        )
        tracker.fulfill_promise(
            promise_id=rec.promise_id,
            fulfilled_at=NOW + timedelta(hours=i, minutes=30),
        )

    high_rapport = tracker.evaluate_rapport()
    # 0.5 + 3 * 0.1 = 0.8 >= 0.75 -> COMRADE
    assert high_rapport.rapport_score >= 0.75
    assert high_rapport.current_posture == SymbioticPosture.COMRADE
    assert "平等战友" in high_rapport.summary

    # Export mind summary for ModelContextBundle
    summary = tracker.get_mind_summary()
    assert summary["posture"] == SymbioticPosture.COMRADE.value
    assert summary["rapport_score"] >= 0.75
    assert len(summary["ethical_invariants"]) == 4
    assert "铁律二" in summary["ethical_invariants"][1]


def test_rapport_dimension_persists_evidence_backed_points_after_promise_transitions(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    # Startup creates the axis but does not invent a relationship event.
    assert tracker.dimension_curves.query_points("dim:ai_rapport_depth") == []

    promise = tracker.record_promise(
        description="为 AI-self rapport 维度补充可追溯观测。",
        committed_at=NOW,
    )
    points_after_promise = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points_after_promise) == 1
    first = points_after_promise[0]
    assert first.value == pytest.approx(0.45)
    assert first.metadata["dimension"] == "dim:ai_rapport_depth"
    assert first.metadata["active_promises"] == 1
    assert first.source_evidence_set_ref is not None

    first_evidence = store.get_payload(
        first.source_evidence_set_ref.object_id,
        revision=first.source_evidence_set_ref.revision,
    )
    assert first_evidence["subject_id"] == "ai_agent_self"
    assert first_evidence["selection_method"] == "ai_self.promise_ledger.snapshot.v1"
    assert {
        (item["object_id"], item["revision"])
        for item in first_evidence["member_refs"]
    } == {(promise.promise_id, 1)}
    assert first_evidence["counter_refs"][0]["object_id"] == promise.promise_id

    # Same ledger state and cutoff are idempotent; no extra evidence or point.
    assert tracker.record_rapport_snapshot(known_at=NOW) is None
    assert len(tracker.dimension_curves.query_points("dim:ai_rapport_depth")) == 1

    tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="已完成。",
        fulfilled_at=NOW + timedelta(hours=1),
    )
    points_after_fulfilment = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points_after_fulfilment) == 2
    second = points_after_fulfilment[-1]
    assert second.value == pytest.approx(0.6)
    assert second.metadata["fulfilled_promises"] == 1
    assert second.metadata["active_promises"] == 0
    second_evidence = store.get_payload(
        second.source_evidence_set_ref.object_id,
        revision=second.source_evidence_set_ref.revision,
    )
    assert {
        (item["object_id"], item["revision"])
        for item in second_evidence["member_refs"]
    } == {(promise.promise_id, 2)}
    assert second_evidence["support_refs"][0]["revision"] == 2

    # Rapport is an explicit dimension, so the ordinary dimension scheduler
    # can discover it from the stored curve-point metadata.
    assert any(
        payload.get("metadata", {}).get("dimension") == "dim:ai_rapport_depth"
        for payload in store.list_payloads(
            object_type=ObjectType.DIMENSION_CURVE_POINT,
            subject_id="ai_agent_self",
        )
    )


def test_rapport_history_respects_knowledge_cutoff(tmp_path):
    from datetime import datetime, timezone

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    committed_at = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description="验证 rapport 历史按知识时间读取。",
        committed_at=committed_at,
    )
    points = tracker.dimension_curves.query_points("dim:ai_rapport_depth")
    assert len(points) == 1
    evidence_ref = points[0].source_evidence_set_ref
    evidence = store.get_payload(
        evidence_ref.object_id,
        revision=evidence_ref.revision,
    )
    promise_payload = store.get_payload(promise.promise_id, revision=1)
    promise_learned_at = datetime.fromisoformat(
        promise_payload["learned_at"].replace("Z", "+00:00")
    )
    snapshot_learned_at = datetime.fromisoformat(
        evidence["learned_at"].replace("Z", "+00:00")
    )
    assert snapshot_learned_at >= promise_learned_at

    # Before the Promise Claim itself was learned, neither the liability nor
    # its derived rapport curve may be visible.
    before_promise = tracker.get_mind_summary(
        as_of=promise_learned_at - timedelta(microseconds=1)
    )
    assert before_promise["outstanding_promises"] == []
    assert before_promise["rapport_history"] == []

    # The Promise is durable before its derived EvidenceSet/curve snapshot.
    # Between those two knowledge times, expose the liability but not a
    # rapport point whose evidence has not yet entered the World.
    between_promise_and_snapshot = tracker.get_mind_summary(
        as_of=snapshot_learned_at - timedelta(microseconds=1)
    )
    assert [
        item["promise_id"]
        for item in between_promise_and_snapshot["outstanding_promises"]
    ] == [promise.promise_id]
    assert between_promise_and_snapshot["rapport_history"] == []

    after_snapshot = tracker.get_mind_summary(
        as_of=snapshot_learned_at + timedelta(microseconds=1)
    )
    assert [item["promise_id"] for item in after_snapshot["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert len(after_snapshot["rapport_history"]) == 1
    assert after_snapshot["rapport_history"][0]["score"] == pytest.approx(0.45)
    assert after_snapshot["rapport_history"][0]["observed_at"] == committed_at.isoformat()


def test_tracker_reconciles_interrupted_rapport_snapshot_after_restart(tmp_path):
    from datetime import datetime, timezone

    store = SQLiteWorldStore(tmp_path / "world.db")
    first_tracker = AISelfMindTracker(store=store)
    # Simulate a crash after the durable Claim commit but before evidence/curve work.
    first_tracker.record_rapport_snapshot = lambda **_kwargs: None
    committed_at = datetime.now(timezone.utc)
    promise = first_tracker.record_promise(
        description="进程中断后由启动恢复补齐 rapport 快照。",
        committed_at=committed_at,
    )
    assert store.list_payloads(
        object_type=ObjectType.DIMENSION_CURVE_POINT,
        subject_id="ai_agent_self",
    ) == []

    restarted = AISelfMindTracker(store=store)
    points = restarted.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 1
    point = points[0]
    assert point.point_time == committed_at
    assert point.metadata["dimension"] == "dim:ai_rapport_depth"
    assert point.source_evidence_set_ref is not None
    evidence = store.get_payload(
        point.source_evidence_set_ref.object_id,
        revision=point.source_evidence_set_ref.revision,
    )
    assert {
        (item["object_id"], item["revision"])
        for item in evidence["member_refs"]
    } == {(promise.promise_id, 1)}
    assert point.learned_at == datetime.fromisoformat(
        evidence["learned_at"].replace("Z", "+00:00")
    )

    # Another restart is read/verify only and must not create another point.
    AISelfMindTracker(store=store)
    assert len(restarted.dimension_curves.query_points("dim:ai_rapport_depth")) == 1


def test_tracker_replays_intermediate_promise_revisions_after_multiple_interrupted_snapshots(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    first_tracker = AISelfMindTracker(store=store)
    # Simulate process interruption after both durable state changes but before
    # either corresponding rapport EvidenceSet/curve point is written.
    first_tracker.record_rapport_snapshot = lambda **_kwargs: None
    event_base = datetime.now(timezone.utc)
    promise = first_tracker.record_promise(
        description="离线期间经历创建与兑现两个状态。",
        committed_at=event_base,
    )
    first_claim = store.get_payload(promise.promise_id, revision=1)
    first_known = datetime.fromisoformat(
        first_claim["learned_at"].replace("Z", "+00:00")
    )
    fulfilled = first_tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="离线期间已经完成。",
        fulfilled_at=event_base + timedelta(minutes=5),
    )
    second_claim = store.get_payload(promise.promise_id, revision=fulfilled.revision)
    second_known = datetime.fromisoformat(
        second_claim["learned_at"].replace("Z", "+00:00")
    )
    assert store.list_payloads(
        object_type=ObjectType.DIMENSION_CURVE_POINT,
        subject_id="ai_agent_self",
    ) == []

    restarted = AISelfMindTracker(store=store)
    points = restarted.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 2
    assert [point.value for point in points] == pytest.approx([0.45, 0.6])
    assert points[0].point_time == event_base
    assert points[1].point_time == event_base + timedelta(minutes=5)
    for point in points:
        assert point.source_evidence_set_ref is not None
        evidence = store.get_payload(
            point.source_evidence_set_ref.object_id,
            revision=point.source_evidence_set_ref.revision,
        )
        assert point.learned_at == datetime.fromisoformat(
            evidence["learned_at"].replace("Z", "+00:00")
        )
        assert datetime.fromisoformat(
            evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
        ) == (first_known if point is points[0] else second_known)
    assert points[0].learned_at >= first_known
    assert points[1].learned_at >= second_known

    # Reconciliation on a second startup is idempotent.
    AISelfMindTracker(store=store)
    assert len(restarted.dimension_curves.query_points("dim:ai_rapport_depth")) == 2


def test_historical_mind_summary_is_read_only_for_rapport_curve(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    promise = tracker.record_promise(
        description="历史读取不写新 rapport 曲线。",
        committed_at=NOW + timedelta(hours=2),
    )
    before_count = len(
        tracker.dimension_curves.query_points("dim:ai_rapport_depth")
    )
    before_revision = store.current_world_revision()

    summary = tracker.get_mind_summary(as_of=NOW + timedelta(hours=1))

    assert summary["outstanding_promises"] == []
    assert len(tracker.dimension_curves.query_points("dim:ai_rapport_depth")) == before_count
    assert store.current_world_revision() == before_revision
    assert store.get_payload(promise.promise_id)["revision"] == 1


def test_tracker_construction_bootstraps_ai_self_dimensions_without_a_promise(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")

    tracker = AISelfMindTracker(store=store)
    summary = tracker.get_mind_summary()

    assert summary["ai_self_subject"] == "ai_agent_self"
    for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth"):
        payload = store.get_payload(key)
        assert payload["subject_id"] == "ai_agent_self"
        assert payload["metadata"]["dimension_key"] == key


def test_tracker_construction_repairs_a_partially_bootstrapped_ai_world(tmp_path):
    from aios_core.contracts.enums import MaintenanceClass, SourceClass
    from aios_core.contracts.models import DimensionDefinition
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent

    store = SQLiteWorldStore(tmp_path / "world.db")
    now = NOW
    only_promises = DimensionDefinition(
        object_id="dim:ai_promises_ledger",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:partial_ai_self_bootstrap",
        name="AI承诺负债与兑现账本",
        description="partial bootstrap fixture",
        data_shape="text",
        lifecycle=DimensionLifecycle.ACTIVE,
        metadata={"dimension_key": "dim:ai_promises_ledger"},
    )
    store.commit(
        [only_promises],
        OperationRequest(
            operation_name="test.seed_partial_ai_self_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed one of two mandatory AI-self dimensions",
            idempotency_key="test:partial-ai-self-world",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.PERIODIC_REVIEW,
        ),
    )
    existing_promises = store.get_payload("dim:ai_promises_ledger")

    # Construction must discover the missing rapport axis instead of assuming
    # that the presence of the promises ledger means bootstrap is complete.
    tracker = AISelfMindTracker(store=store)
    assert store.get_payload("dim:ai_promises_ledger") == existing_promises
    assert store.get_payload("dim:ai_promises_ledger")["revision"] == 1
    rapport = store.get_payload("dim:ai_rapport_depth")
    assert rapport["subject_id"] == "ai_agent_self"
    assert rapport["metadata"]["dimension_key"] == "dim:ai_rapport_depth"
    assert tracker.get_mind_summary()["ai_self_subject"] == "ai_agent_self"


def test_seed_dimensions_carry_dimension_key_and_repair_existing_worlds(tmp_path):
    """FIX-DIMENSION-SEED-NOT-VISIBLE.

    `_world_map_context` indexes DIMENSION_DEFINITION objects by
    `metadata["dimension_key"]` and drops any definition without one, so a seed
    dimension stored with empty metadata is invisible to the resident model: the
    WORLD MAP shows only observation-derived channel dimensions. Fresh worlds must
    carry the key at creation, and worlds bootstrapped before the fix must be
    repaired in place instead of staying broken forever.
    """
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.enums import SourceClass, MaintenanceClass

    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)
    tracker._ensure_ai_dimensions()

    for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth"):
        payload = store.get_payload(key)
        assert payload["metadata"]["dimension_key"] == key

    # Simulate a world bootstrapped by the old code: strip the key back out.
    legacy = {
        key: store.get_payload(key) for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth")
    }
    from aios_core.contracts.models import DimensionDefinition

    for key, payload in legacy.items():
        store.commit(
            [
                DimensionDefinition.model_validate(
                    {**payload, "metadata": {}, "revision": int(payload["revision"]) + 1}
                )
            ],
            OperationRequest(
                operation_name="test.strip_dimension_key",
                arguments={"dimension_key": key},
                expected_world_revision=store.current_world_revision(),
                reason="regression: simulate legacy empty metadata",
                idempotency_key=f"strip:{key}",
                source_class=SourceClass.MAINTENANCE,
                maintenance_class=MaintenanceClass.INDEX_META,
            ),
        )
        assert not store.get_payload(key)["metadata"].get("dimension_key")

    tracker._ensure_ai_dimensions()
    for key in legacy:
        assert store.get_payload(key)["metadata"]["dimension_key"] == key


def test_mind_summary_respects_historical_knowledge_cutoff(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    tracker = AISelfMindTracker(store=store)

    promise = tracker.record_promise(
        description="为后续工程班次补做记忆链路验证。",
        committed_at=NOW + timedelta(hours=2),
    )
    first_revision = store.get_payload(promise.promise_id, revision=1)
    promise_known_at = datetime.fromisoformat(
        first_revision["learned_at"].replace("Z", "+00:00")
    )
    event_at = datetime.fromisoformat(
        first_revision["asserted_at"].replace("Z", "+00:00")
    )

    before_promise = tracker.get_mind_summary(
        as_of=promise_known_at - timedelta(microseconds=1)
    )
    assert before_promise["outstanding_promises"] == []
    assert before_promise["rapport_score"] == 0.5

    during_promise = tracker.get_mind_summary(
        as_of=promise_known_at + timedelta(microseconds=1)
    )
    assert [item["promise_id"] for item in during_promise["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert during_promise["rapport_score"] == 0.45
    assert event_at == NOW + timedelta(hours=2)

    fulfilled = tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="验证已经完成。",
        fulfilled_at=NOW + timedelta(hours=4),
    )
    fulfilled_revision = store.get_payload(
        promise.promise_id,
        revision=fulfilled.revision,
    )
    fulfilment_known_at = datetime.fromisoformat(
        fulfilled_revision["learned_at"].replace("Z", "+00:00")
    )

    before_fulfilment = tracker.get_mind_summary(
        as_of=fulfilment_known_at - timedelta(microseconds=1)
    )
    assert [item["promise_id"] for item in before_fulfilment["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert before_fulfilment["rapport_score"] == 0.45

    after_fulfilment = tracker.get_mind_summary(
        as_of=fulfilment_known_at + timedelta(microseconds=1)
    )
    assert after_fulfilment["outstanding_promises"] == []
    assert after_fulfilment["rapport_score"] == 0.6


def test_cancelled_ai_self_promise_history_survives_restart_at_owner_scoped_cutoffs(
    tmp_path,
):
    """Synthetic cancellation is current only after its learned_at for the target owner."""
    db = tmp_path / "synthetic-ai-self-cancel-cutoff.sqlite"
    store = SQLiteWorldStore(db)
    event_at = NOW + timedelta(minutes=5)
    tracker_a = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    tracker_b = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_2",
    )

    promise_a = tracker_a.record_promise(
        description="synthetic test-only user_1 Promise survives historical cutoff",
        committed_at=event_at,
    )
    promise_b = tracker_b.record_promise(
        description="synthetic test-only user_2 Promise remains active",
        committed_at=event_at,
    )
    original_a = store.get_payload(promise_a.promise_id, revision=1)
    original_a_known_at = datetime.fromisoformat(
        original_a["learned_at"].replace("Z", "+00:00")
    )

    cancelled_a = tracker_a.cancel_promise(
        promise_id=promise_a.promise_id,
        cancellation_reason="synthetic test-only cancellation after original Promise",
        cancelled_at=event_at + timedelta(minutes=10),
    )
    cancelled_payload = store.get_payload(
        promise_a.promise_id,
        revision=cancelled_a.revision,
    )
    cancelled_known_at = datetime.fromisoformat(
        cancelled_payload["learned_at"].replace("Z", "+00:00")
    )
    assert cancelled_a.revision == 2
    assert cancelled_known_at > original_a_known_at
    assert cancelled_payload["metadata"]["promise_status"] == PromiseStatus.CANCELLED.value
    assert store.get_payload(promise_b.promise_id)["revision"] == 1

    # Recreate the trackers over the same durable World. Startup reconciliation
    # must replay both owner-specific Promise revisions without collapsing time.
    reopened_store = SQLiteWorldStore(db)
    restarted_a = AISelfMindTracker(
        store=reopened_store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    restarted_b = AISelfMindTracker(
        store=reopened_store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_2",
    )

    before_cancel = restarted_a.get_mind_summary(
        as_of=cancelled_known_at - timedelta(microseconds=1)
    )
    latest_a_points = restarted_a.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=False,
    )
    assert len(latest_a_points) == 2
    curve_snapshot_known_at = max(point.learned_at for point in latest_a_points)
    after_cancel_cutoff = max(
        cancelled_known_at,
        curve_snapshot_known_at,
    ) + timedelta(microseconds=1)
    after_cancel = restarted_a.get_mind_summary(as_of=after_cancel_cutoff)
    owner_b_after_cancel = restarted_b.get_mind_summary(as_of=after_cancel_cutoff)

    assert [
        item["promise_id"] for item in before_cancel["outstanding_promises"]
    ] == [promise_a.promise_id]
    assert before_cancel["rapport_score"] == pytest.approx(0.45)
    assert len(before_cancel["rapport_history"]) == 1
    assert before_cancel["rapport_history"][0]["active_promises"] == 1

    assert after_cancel["outstanding_promises"] == []
    assert after_cancel["rapport_score"] == pytest.approx(0.5)
    assert len(after_cancel["rapport_history"]) == 2
    assert [item["active_promises"] for item in after_cancel["rapport_history"]] == [1, 0]
    assert [item["score"] for item in after_cancel["rapport_history"]] == pytest.approx(
        [0.45, 0.5]
    )

    assert [
        item["promise_id"]
        for item in owner_b_after_cancel["outstanding_promises"]
    ] == [promise_b.promise_id]
    assert owner_b_after_cancel["rapport_score"] == pytest.approx(0.45)
    assert len(owner_b_after_cancel["rapport_history"]) == 1
    assert owner_b_after_cancel["rapport_history"][0]["active_promises"] == 1

    # The pinned curve history is independently cutoff-aware after restart.
    assert len(
        restarted_a.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            knowledge_cutoff=cancelled_known_at - timedelta(microseconds=1),
        )
    ) == 1
    assert len(
        restarted_a.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            knowledge_cutoff=after_cancel_cutoff,
        )
    ) == 2
    assert len(
        restarted_b.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            knowledge_cutoff=after_cancel_cutoff,
        )
    ) == 1


def test_promise_ledger_uses_current_garbage_admission_for_reads_and_writes(tmp_path):
    db = tmp_path / "ai-self-promise-admission.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    now = datetime.now(timezone.utc)
    source = Observation(
        object_id="obs_ai_self_promise_garbage_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:ai_self_promise_admission",
        source_kind="conversation",
        modality="text",
        value="Synthetic one-off advertisement used to test promise evidence admission.",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_ai_self_promise_garbage_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic promise context source",
            idempotency_key="test:seed_ai_self_promise_garbage_source",
            source_class=SourceClass.USER,
        ),
    )
    context = EvidenceSet(
        object_id="evs_ai_self_promise_garbage_context",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:ai_self_promise_admission",
        purpose="Synthetic context for AI-self promise source admission.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.ai_self_promise_admission.v1",
    )
    store.commit(
        [context],
        OperationRequest(
            operation_name="test.seed_ai_self_promise_context",
            expected_world_revision=store.current_world_revision(),
            reason="seed exact synthetic promise context evidence",
            idempotency_key="test:seed_ai_self_promise_context",
            source_class=SourceClass.USER,
        ),
    )

    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="Synthetic promise whose supporting source will be independently rejected.",
        context_evidence_refs=(ObjectRef(object_id=context.object_id, revision=1),),
        committed_at=now,
    )
    assert promise.status is PromiseStatus.PROMISED
    assert any(item.promise_id == promise.promise_id for item in tracker.get_all_promises())

    # record_promise stamps learned_at from the wall clock. Capture the
    # historical cut after that first write, then timestamp the review lifecycle
    # at execution time so the later write is unambiguously after the audit.
    historical_mind = tracker.get_mind_summary()
    assert historical_mind["rapport_history"], (
        "the AI-self rapport point must exist before the independent garbage audit"
    )
    historical_cutoff = datetime.now(timezone.utc)

    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only: This advertisement is not durable memory.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
            metadata={"synthetic_test_only": True},
        ),
        learned_at=datetime.now(timezone.utc),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        candidate_reason="synthetic one-off advertisement has no durable value",
        submitted_at=datetime.now(timezone.utc),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms the source is garbage",
        reviewed_at=datetime.now(timezone.utc),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"

    # Promise remains stored, but its direct source_refs -> EvidenceSet ->
    # Observation closure is excluded at the current knowledge cut.
    assert tracker.get_all_promises() == []
    assert len(tracker.get_all_promises(as_of=historical_cutoff)) == 1

    # Rapport curve history is also model-facing AI-self memory. The exact point
    # remains physically stored and historically visible, but its EvidenceSet ->
    # Promise -> User Observation closure is excluded at the current knowledge cut.
    current_mind = tracker.get_mind_summary()
    assert current_mind["rapport_history"] == []
    historical_mind_after_review = tracker.get_mind_summary(
        as_of=historical_cutoff
    )

    def assert_historical_rapport_snapshot_closure(mind):
        history = mind["rapport_history"]
        assert history
        for point in history:
            assert datetime.fromisoformat(point["observed_at"]) == now
            assert point["score"] == pytest.approx(0.45)
            evidence_ref = point["evidence_set_ref"]
            assert evidence_ref is not None
            evidence = store.get_payload(
                evidence_ref["object_id"],
                revision=evidence_ref["revision"],
                knowledge_cutoff=historical_cutoff,
            )
            evidence_cutoff = datetime.fromisoformat(
                evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
            )
            assert evidence_cutoff <= historical_cutoff
            assert evidence["metadata"]["ai_self_owner_id"] == "user_1"
            assert evidence["member_refs"] == [
                {"object_id": promise.promise_id, "revision": 1}
            ]
            assert evidence["knowledge_window"]["world_revision"] == (
                store.world_revision_at_knowledge_cutoff(evidence_cutoff)
            )

    assert_historical_rapport_snapshot_closure(historical_mind)
    assert_historical_rapport_snapshot_closure(historical_mind_after_review)
    original_snapshot_refs = {
        (item["evidence_set_ref"]["object_id"], item["evidence_set_ref"]["revision"])
        for item in historical_mind["rapport_history"]
    }
    replayed_snapshot_refs = {
        (item["evidence_set_ref"]["object_id"], item["evidence_set_ref"]["revision"])
        for item in historical_mind_after_review["rapport_history"]
    }
    assert original_snapshot_refs.issubset(replayed_snapshot_refs)

    # Restart replays historical Promise revisions. Their sources must be
    # admitted at each historical snapshot cutoff, not the current garbage cut.
    restarted_tracker = AISelfMindTracker(
        store=SQLiteWorldStore(db),
        user_subject_id="user_1",
    )
    assert restarted_tracker.get_all_promises() == []
    assert len(restarted_tracker.get_all_promises(as_of=historical_cutoff)) == 1
    assert restarted_tracker.get_mind_summary()["rapport_history"] == []
    restarted_historical_mind = restarted_tracker.get_mind_summary(
        as_of=historical_cutoff
    )
    assert_historical_rapport_snapshot_closure(restarted_historical_mind)
    restarted_snapshot_refs = {
        (item["evidence_set_ref"]["object_id"], item["evidence_set_ref"]["revision"])
        for item in restarted_historical_mind["rapport_history"]
    }
    assert original_snapshot_refs.issubset(restarted_snapshot_refs)
    with pytest.raises(ValueError, match="source admission policy"):
        tracker.record_promise(
            description="A second promise must not reuse the rejected source.",
            context_evidence_refs=(ObjectRef(object_id=context.object_id, revision=1),),
            committed_at=datetime.now(timezone.utc),
        )
    with pytest.raises(ValueError, match="source admission policy"):
        tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note="This transition must not rely on rejected source memory.",
            fulfilled_at=datetime.now(timezone.utc),
        )




def test_promise_self_lineage_does_not_revive_excluded_history_or_external_sources(tmp_path):
    now = datetime.now(timezone.utc)
    store = SQLiteWorldStore(tmp_path / "synthetic-promise-self-lineage-exclusion.sqlite")
    source = Observation(
        object_id="obs_synthetic_promise_lineage_external_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:promise_lineage_external_source",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only external source for Promise lineage",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_promise_lineage_external_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic external source for Promise lineage",
            idempotency_key="test:promise-lineage-external-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_synthetic_promise_lineage_external_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:promise_lineage_external_source",
        purpose="Synthetic external provenance for Promise lineage",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="synthetic_test_only.promise_lineage.v1",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_promise_lineage_external_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pinned external evidence",
            idempotency_key="test:promise-lineage-external-evidence",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="synthetic_test_only Promise lineage exclusion control",
        context_evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        committed_at=now,
    )
    cancelled = tracker.cancel_promise(
        promise_id=promise.promise_id,
        cancellation_reason="synthetic_test_only lineage exclusion guard",
        cancelled_at=now + timedelta(seconds=1),
    )
    assert cancelled.revision == 2

    current_payload = store.get_payload(promise.promise_id)
    admission = tracker.source_admission
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is True

    # An exclusion of the exact self-history revision cannot be revived.
    admission._excluded = frozenset(
        {*admission._excluded, (promise.promise_id, promise.revision)}
    )
    admission._claim_exclusion_cache.clear()
    assert admission._claim_is_excluded(
        object_id=promise.promise_id,
        revision=cancelled.revision,
        payload=current_payload,
        visiting=set(),
        knowledge_cutoff=None,
    ) is True

    # An exclusion of the external leaf must also flow through the pinned
    # EvidenceSet; the same-object history exception never launders external data.
    admission._excluded = frozenset(
        {(source.object_id, source.revision)}
    )
    admission._claim_exclusion_cache.clear()
    admission._evidence_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False




def test_fulfilled_promise_self_lineage_does_not_revive_excluded_history_or_sources(tmp_path):
    now = datetime.now(timezone.utc)
    store = SQLiteWorldStore(tmp_path / "synthetic-fulfilled-promise-lineage.sqlite")
    source = Observation(
        object_id="obs_synthetic_fulfilled_promise_external_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:fulfilled_promise_lineage",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only external source for fulfilled Promise lineage",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_fulfilled_promise_lineage_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic external source for fulfilled Promise lineage",
            idempotency_key="test:fulfilled-promise-lineage-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_synthetic_fulfilled_promise_lineage",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:fulfilled_promise_lineage",
        purpose="Synthetic external provenance for fulfilled Promise lineage",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="synthetic_test_only.fulfilled_promise_lineage.v1",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_fulfilled_promise_lineage_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned external evidence",
            idempotency_key="test:fulfilled-promise-lineage-evidence",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="synthetic_test_only fulfilled Promise lineage admission control",
        context_evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        committed_at=now,
    )
    fulfilled = tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="synthetic_test_only fulfilled with pinned evidence",
        fulfilled_at=now + timedelta(seconds=2),
    )
    assert fulfilled.revision == 2

    current_payload = store.get_payload(promise.promise_id)
    admission = tracker.source_admission
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is True

    # The fulfilled revision must pin the exact prior Promise revision.
    assert {
        (ref["object_id"], ref["revision"]) for ref in current_payload["source_refs"]
    } >= {
        (promise.promise_id, 1),
        (evidence.object_id, 1),
    }

    # The same-object history exception cannot revive a garbage-excluded prior
    # Promise revision.
    admission._excluded = frozenset(
        {*admission._excluded, (promise.promise_id, promise.revision)}
    )
    admission._claim_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False

    # Nor may self-lineage launder an excluded external Observation through
    # the pinned EvidenceSet.
    admission._excluded = frozenset({(source.object_id, source.revision)})
    admission._claim_exclusion_cache.clear()
    admission._evidence_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False

def test_pinned_promise_context_admission_uses_its_historical_knowledge_cutoff(tmp_path):
    db = tmp_path / "ai-self-context-asof.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    learned_at = datetime.now(timezone.utc)
    source = Observation(
        object_id="obs_ai_self_context_asof_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:ai_self_context_asof",
        source_kind="conversation",
        modality="text",
        value="Synthetic user context that was valid at the earlier promise decision.",
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_ai_self_context_asof_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed historical AI-self promise context source",
            idempotency_key="test:ai-self-context-asof-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_ai_self_context_asof",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:ai_self_context_asof",
        purpose="Pinned context for historical AI-self promise admission.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=learned_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.ai_self_context_asof.v1",
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_ai_self_context_asof_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist pinned AI-self context evidence",
            idempotency_key="test:ai-self-context-asof-evidence",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="Historical promise grounded in the then-admissible user context.",
        context_evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        committed_at=learned_at,
    )
    assert promise.status is PromiseStatus.PROMISED
    audit_at = learned_at + timedelta(minutes=1)
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic transient source claim.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=audit_at,
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        candidate_reason="synthetic transient source",
        submitted_at=audit_at + timedelta(seconds=1),
    )
    review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic independent review confirms transient source",
        reviewed_at=audit_at + timedelta(seconds=2),
        reviewer_id="synthetic-asof-reviewer",
    )
    assert tracker.get_all_promises() == []
    assert len(tracker.get_all_promises(as_of=audit_at - timedelta(seconds=1))) == 1
    with pytest.raises(ValueError, match="not yet known"):
        tracker._validate_pinned_context_evidence(
            ObjectRef(object_id=evidence.object_id, revision=1),
            known_at=learned_at - timedelta(microseconds=1),
        )
    with pytest.raises(ValueError, match="source admission policy"):
        tracker._validate_pinned_context_evidence(
            ObjectRef(object_id=evidence.object_id, revision=1),
            known_at=audit_at + timedelta(seconds=3),
        )


@pytest.mark.parametrize(
    "failure_point",
    [
        "evidence_read",
        "source_read",
        "evidence_admission",
        "source_admission",
    ],
)
def test_pinned_promise_context_propagates_non_not_found_storage_failures(
    tmp_path,
    monkeypatch,
    failure_point,
):
    """Storage outages in any pinned-context read/admission step must not be hidden."""
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    db = tmp_path / "ai-self-context-storage-failure.sqlite"
    store = SQLiteWorldStore(db)
    now = NOW + timedelta(hours=1)
    source = Observation(
        object_id="obs_synthetic_test_only_ai_self_storage_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic test-only context storage failure fixture",
        source_kind="conversation",
        modality="text",
        value="synthetic test-only source for storage failure propagation",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.synthetic_ai_self_storage_source",
            expected_world_revision=store.current_world_revision(),
            reason="synthetic test-only source for storage failure propagation",
            idempotency_key="test:synthetic-ai-self-storage-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_synthetic_test_only_ai_self_storage_context",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic test-only context storage failure fixture",
        purpose="synthetic test-only pinned AI-self context",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="synthetic_test_only",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.synthetic_ai_self_storage_context",
            expected_world_revision=store.current_world_revision(),
            reason="synthetic test-only EvidenceSet for storage failure propagation",
            idempotency_key="test:synthetic-ai-self-storage-context",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    original_get_payload = store.get_payload
    original_is_admitted = tracker.source_admission.is_admitted
    calls = {"admission": 0}

    def failing_get_payload(object_id, *args, **kwargs):
        if (
            failure_point == "evidence_read"
            and object_id == evidence.object_id
        ) or (
            failure_point == "source_read"
            and object_id == source.object_id
        ):
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic test-only storage backend failure",
            )
        return original_get_payload(object_id, *args, **kwargs)

    def failing_admission(object_id, object_type, payload, **kwargs):
        calls["admission"] += 1
        should_fail = (
            failure_point == "evidence_admission" and calls["admission"] == 1
        ) or (
            failure_point == "source_admission" and calls["admission"] == 2
        )
        if should_fail:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic test-only source admission storage failure",
            )
        return original_is_admitted(
            object_id,
            object_type,
            payload,
            **kwargs,
        )

    monkeypatch.setattr(store, "get_payload", failing_get_payload)
    monkeypatch.setattr(tracker.source_admission, "is_admitted", failing_admission)

    with pytest.raises(StoreError) as raised:
        tracker._validate_pinned_context_evidence(
            ObjectRef(object_id=evidence.object_id, revision=1),
            known_at=now,
        )
    assert raised.value.code is ErrorCode.STORAGE_FAILURE


def test_ai_self_promises_and_rapport_are_user_scoped_in_shared_world_after_restart(tmp_path):
    store = SQLiteWorldStore(tmp_path / "shared-ai-self-world.sqlite")
    event_at = datetime.now(timezone.utc)
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")

    promise_a = tracker_a.record_promise(
        description="Tenant-isolated same-event promise.",
        committed_at=event_at,
    )
    promise_b = tracker_b.record_promise(
        description="Tenant-isolated same-event promise.",
        committed_at=event_at,
    )
    assert promise_a.promise_id != promise_b.promise_id
    assert store.get_payload(promise_a.promise_id)["metadata"]["target_user_id"] == "user_1"
    assert store.get_payload(promise_b.promise_id)["metadata"]["target_user_id"] == "user_2"

    tracker_a.fulfill_promise(
        promise_id=promise_a.promise_id,
        fulfilment_note="Only user_1 received this fulfilment.",
        fulfilled_at=event_at + timedelta(minutes=1),
    )
    with pytest.raises(ValueError, match="not an AI-self promise-ledger entry"):
        tracker_b.fulfill_promise(
            promise_id=promise_a.promise_id,
            fulfilment_note="Cross-user transition must fail.",
            fulfilled_at=event_at + timedelta(minutes=2),
        )

    assert [(item.promise_id, item.status) for item in tracker_a.get_all_promises()] == [
        (promise_a.promise_id, PromiseStatus.FULFILLED)
    ]
    assert [(item.promise_id, item.status) for item in tracker_b.get_all_promises()] == [
        (promise_b.promise_id, PromiseStatus.PROMISED)
    ]
    assert tracker_a.evaluate_rapport().rapport_score == pytest.approx(0.6)
    assert tracker_b.evaluate_rapport().rapport_score == pytest.approx(0.45)

    restarted_a = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_1")
    restarted_b = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_2")
    assert {item.promise_id for item in restarted_a.get_all_promises()} == {promise_a.promise_id}
    assert {item.promise_id for item in restarted_b.get_all_promises()} == {promise_b.promise_id}
    assert restarted_a.evaluate_rapport().rapport_score == pytest.approx(0.6)
    assert restarted_b.evaluate_rapport().rapport_score == pytest.approx(0.45)
    assert [
        item["score"] for item in restarted_a.get_mind_summary()["rapport_history"]
    ] == pytest.approx([0.45, 0.6])
    assert [
        item["score"] for item in restarted_b.get_mind_summary()["rapport_history"]
    ] == pytest.approx([0.45])

    points_a = restarted_a.dimension_curves.query_points("dim:ai_rapport_depth")
    points_b = restarted_b.dimension_curves.query_points("dim:ai_rapport_depth")
    assert points_a and points_b
    assert all(item.metadata.get("ai_self_owner_id") == "user_1" for item in points_a)
    assert all(item.metadata.get("ai_self_owner_id") == "user_2" for item in points_b)

    # Persist one terminal transition per owner, then reconstruct both trackers.
    # Exact replay remains available to the owner and is never a cross-owner capability.
    fulfilled_description = "synthetic_test_only fulfilled Promise is owner-private after restart"
    cancelled_description = "synthetic_test_only cancelled Promise is owner-private after restart"
    fulfilled_note = "synthetic_test_only user_1 fulfilment note"
    cancellation_reason = "synthetic_test_only user_2 cancellation reason"
    fulfilled_at = event_at + timedelta(minutes=3)
    cancelled_at = event_at + timedelta(minutes=4)
    fulfilled_owner_a = restarted_a.record_promise(
        description=fulfilled_description,
        committed_at=fulfilled_at - timedelta(minutes=1),
    )
    cancelled_owner_b = restarted_b.record_promise(
        description=cancelled_description,
        committed_at=cancelled_at - timedelta(minutes=1),
    )
    fulfilled_receipt = restarted_a.fulfill_promise(
        promise_id=fulfilled_owner_a.promise_id,
        fulfilment_note=fulfilled_note,
        fulfilled_at=fulfilled_at,
    )
    cancelled_receipt = restarted_b.cancel_promise(
        promise_id=cancelled_owner_b.promise_id,
        cancellation_reason=cancellation_reason,
        cancelled_at=cancelled_at,
    )
    assert fulfilled_receipt.revision == 2
    assert cancelled_receipt.revision == 2

    final_a = AISelfMindTracker(
        store=SQLiteWorldStore(store.db_path),
        user_subject_id="user_1",
    )
    final_b = AISelfMindTracker(
        store=SQLiteWorldStore(store.db_path),
        user_subject_id="user_2",
    )
    world_revision_before_replays = final_a.store.current_world_revision()

    owner_a_replay = final_a.fulfill_promise(
        promise_id=fulfilled_owner_a.promise_id,
        fulfilment_note=fulfilled_note,
        fulfilled_at=fulfilled_at,
    )
    owner_b_replay = final_b.cancel_promise(
        promise_id=cancelled_owner_b.promise_id,
        cancellation_reason=cancellation_reason,
        cancelled_at=cancelled_at,
    )
    assert owner_a_replay.revision == fulfilled_receipt.revision
    assert owner_a_replay.status is PromiseStatus.FULFILLED
    assert owner_b_replay.revision == cancelled_receipt.revision
    assert owner_b_replay.status is PromiseStatus.CANCELLED

    # A reconstructed foreign tracker cannot use an exact replay or start
    # either lifecycle transition against the other owner's Promise.
    with pytest.raises(ValueError):
        final_b.fulfill_promise(
            promise_id=fulfilled_owner_a.promise_id,
            fulfilment_note=fulfilled_note,
            fulfilled_at=fulfilled_at,
        )
    with pytest.raises(ValueError):
        final_b.cancel_promise(
            promise_id=fulfilled_owner_a.promise_id,
            cancellation_reason="synthetic_test_only foreign cancellation",
            cancelled_at=cancelled_at,
        )
    with pytest.raises(ValueError):
        final_a.cancel_promise(
            promise_id=cancelled_owner_b.promise_id,
            cancellation_reason=cancellation_reason,
            cancelled_at=cancelled_at,
        )
    with pytest.raises(ValueError):
        final_a.fulfill_promise(
            promise_id=cancelled_owner_b.promise_id,
            fulfilment_note="synthetic_test_only foreign fulfilment",
            fulfilled_at=fulfilled_at,
        )

    assert final_a.store.current_world_revision() == world_revision_before_replays
    assert final_a.store.get_payload(fulfilled_owner_a.promise_id)["revision"] == 2
    assert final_b.store.get_payload(cancelled_owner_b.promise_id)["revision"] == 2
    assert final_a.store.get_payload(fulfilled_owner_a.promise_id)["metadata"]["promise_status"] == PromiseStatus.FULFILLED.value
    assert final_b.store.get_payload(cancelled_owner_b.promise_id)["metadata"]["promise_status"] == PromiseStatus.CANCELLED.value

def test_legacy_unowned_ai_self_promise_is_visible_only_to_user_1(tmp_path):
    store = SQLiteWorldStore(tmp_path / "legacy-ai-self-promise.sqlite")
    now = datetime.now(timezone.utc)
    legacy = Claim(
        object_id="clm_legacy_unowned_ai_self_promise",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:legacy_ai_self_promise",
        claimant_id="ai_agent_self",
        claim_type=ClaimType.PROMISE,
        content="Legacy owner is the default user only.",
        asserted_at=now,
        knowledge_state=KnowledgeState.REPORTED,
        confidence=1.0,
        metadata={
            "dimension": "dim:ai_promises_ledger",
            "promise_status": PromiseStatus.PROMISED.value,
        },
    )
    store.commit(
        [legacy],
        OperationRequest(
            operation_name="test.seed_legacy_unowned_ai_self_promise",
            expected_world_revision=store.current_world_revision(),
            reason="seed a pre-owner-tag promise",
            idempotency_key="legacy-ai-self-promise-owner-scope",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    assert [item.promise_id for item in tracker_a.get_all_promises()] == [legacy.object_id]
    assert tracker_b.get_all_promises() == []


def test_ai_self_rapport_curve_identity_is_scoped_when_users_reuse_event_key(tmp_path):
    """Synthetic two-user regression: a shared event key must not collide in AI Self."""
    store = SQLiteWorldStore(tmp_path / "shared-rapport-curve-identity.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    event_start = datetime.now(timezone.utc) + timedelta(seconds=1)
    shared_event = event_start + timedelta(hours=1)
    first_a = tracker_a.record_promise(description="Synthetic seed promise A.", committed_at=event_start)
    tracker_b.record_promise(description="Synthetic seed promise B.", committed_at=event_start)
    tracker_a.fulfill_promise(
        promise_id=first_a.promise_id,
        fulfilment_note="Synthetic user_1-only fulfilment.",
        fulfilled_at=event_start + timedelta(minutes=30),
    )
    tracker_a.record_promise(description="Synthetic same-event follow-up.", committed_at=shared_event)
    tracker_b.record_promise(description="Synthetic same-event follow-up.", committed_at=shared_event)

    def point_for_event(tracker):
        matches = [
            point for point in tracker.dimension_curves.query_points("dim:ai_rapport_depth")
            if point.point_time == shared_event
        ]
        assert len(matches) == 1
        return matches[0]

    point_a, point_b = point_for_event(tracker_a), point_for_event(tracker_b)
    assert point_a.source_evidence_set_ref.object_id != point_b.source_evidence_set_ref.object_id
    previous_a = max((p for p in tracker_a.dimension_curves.query_points("dim:ai_rapport_depth") if p.point_time < shared_event), key=lambda p: p.point_time)
    previous_b = max((p for p in tracker_b.dimension_curves.query_points("dim:ai_rapport_depth") if p.point_time < shared_event), key=lambda p: p.point_time)

    receipts = []
    for tracker, point in ((tracker_a, point_a), (tracker_b, point_b)):
        receipts.append(tracker.dimension_curves.record_point(
            dimension_ref=point.dimension_ref,
            point_time=shared_event,
            value=point.value,
            confidence=point.confidence,
            granularity=point.granularity,
            source_evidence_set_ref=point.source_evidence_set_ref,
            created_by="synthetic_test_only:shared_rapport_event_identity",
            recorded_at=point.learned_at,
            learned_at=point.learned_at,
            identity_key="synthetic-shared-event-key",
            knowledge_cutoff=point.learned_at,
            metadata=dict(point.metadata),
        ))
    receipt_a, receipt_b = receipts
    assert receipt_a.point_id != receipt_b.point_id
    velocity_a = (point_a.value - previous_a.value) / ((shared_event - previous_a.point_time).total_seconds() / 3600.0)
    velocity_b = (point_b.value - previous_b.value) / ((shared_event - previous_b.point_time).total_seconds() / 3600.0)
    assert receipt_a.velocity == pytest.approx(velocity_a)
    assert receipt_b.velocity == pytest.approx(velocity_b)
    assert receipt_a.velocity != pytest.approx(receipt_b.velocity)
    assert store.get_payload(receipt_a.point_id)["metadata"]["ai_self_owner_id"] == "user_1"
    assert store.get_payload(receipt_b.point_id)["metadata"]["ai_self_owner_id"] == "user_2"
    ids_a = {p.object_id for p in tracker_a.dimension_curves.query_points("dim:ai_rapport_depth")}
    ids_b = {p.object_id for p in tracker_b.dimension_curves.query_points("dim:ai_rapport_depth")}
    assert receipt_a.point_id in ids_a and receipt_b.point_id not in ids_a
    assert receipt_b.point_id in ids_b and receipt_a.point_id not in ids_b

    # Owner-aware IDs remain readable after close/reopen and startup reconciliation.
    reopened_a = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_1")
    reopened_b = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_2")
    reopened_ids_a = {
        point.object_id for point in reopened_a.dimension_curves.query_points("dim:ai_rapport_depth")
    }
    reopened_ids_b = {
        point.object_id for point in reopened_b.dimension_curves.query_points("dim:ai_rapport_depth")
    }
    assert receipt_a.point_id in reopened_ids_a and receipt_b.point_id not in reopened_ids_a
    assert receipt_b.point_id in reopened_ids_b and receipt_a.point_id not in reopened_ids_b
    historical_a = {
        point.object_id for point in reopened_a.dimension_curves.query_points(
            "dim:ai_rapport_depth", knowledge_cutoff=point_a.learned_at
        )
    }
    historical_b = {
        point.object_id for point in reopened_b.dimension_curves.query_points(
            "dim:ai_rapport_depth", knowledge_cutoff=point_b.learned_at
        )
    }
    assert receipt_a.point_id in historical_a and receipt_b.point_id not in historical_a
    assert receipt_b.point_id in historical_b and receipt_a.point_id not in historical_b

def test_ai_self_rapport_legacy_point_id_is_reused_only_for_matching_owner(tmp_path):
    """Synthetic migration regression: an old shared ID can only be reused by its owner."""
    from aios_core.contracts.models import DimensionCurvePoint
    from aios_core.curves.dimension_curve import _stable_id

    store = SQLiteWorldStore(tmp_path / "legacy-rapport-point-owner.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    event_at = datetime.now(timezone.utc) + timedelta(seconds=2)
    tracker_a.record_promise(description="Synthetic legacy owner A.", committed_at=event_at)
    tracker_b.record_promise(description="Synthetic legacy owner B.", committed_at=event_at)

    def event_point(tracker):
        matches = [
            point for point in tracker.dimension_curves.query_points("dim:ai_rapport_depth")
            if point.point_time == event_at
        ]
        assert len(matches) == 1
        return matches[0]

    point_a, point_b = event_point(tracker_a), event_point(tracker_b)
    legacy_key = "synthetic-legacy-shared-key"
    legacy_id = _stable_id(
        "dcp", "dim:ai_rapport_depth", event_at.isoformat(), "hour", legacy_key
    )
    legacy_payload = point_a.model_dump(mode="python")
    legacy_payload["object_id"] = legacy_id
    legacy_point = DimensionCurvePoint.model_validate(legacy_payload)
    store.commit(
        [legacy_point],
        OperationRequest(
            operation_name="test.seed.legacy_ai_rapport_curve_point",
            expected_world_revision=store.current_world_revision(),
            reason="seed a pre-owner-scoped synthetic Rapport point ID",
            idempotency_key="test:legacy-ai-rapport-point-id",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    # Owner A's scoped ID misses; the old ID can be reused because its
    # persisted owner and pinned evidence match this tracker.
    reused = tracker_a.dimension_curves.record_point(
        dimension_ref=point_a.dimension_ref,
        point_time=event_at,
        value=point_a.value,
        confidence=point_a.confidence,
        granularity="hour",
        source_evidence_set_ref=point_a.source_evidence_set_ref,
        created_by="synthetic_test_only:legacy_rapport_id_compatibility",
        recorded_at=point_a.learned_at,
        learned_at=point_a.learned_at,
        identity_key=legacy_key,
        knowledge_cutoff=point_a.learned_at,
        metadata=dict(point_a.metadata),
    )
    assert reused.point_id == legacy_id
    assert store.get_payload(legacy_id)["metadata"]["ai_self_owner_id"] == "user_1"

    # Owner B presents the exact same legacy identity. It must not adopt A's
    # row; it must persist a distinct owner-scoped point instead.
    isolated = tracker_b.dimension_curves.record_point(
        dimension_ref=point_b.dimension_ref,
        point_time=event_at,
        value=point_b.value,
        confidence=point_b.confidence,
        granularity="hour",
        source_evidence_set_ref=point_b.source_evidence_set_ref,
        created_by="synthetic_test_only:legacy_rapport_id_compatibility",
        recorded_at=point_b.learned_at,
        learned_at=point_b.learned_at,
        identity_key=legacy_key,
        knowledge_cutoff=point_b.learned_at,
        metadata=dict(point_b.metadata),
    )
    assert isolated.point_id != legacy_id
    assert store.get_payload(isolated.point_id)["metadata"]["ai_self_owner_id"] == "user_2"
    ids_a = {p.object_id for p in tracker_a.dimension_curves.query_points("dim:ai_rapport_depth")}
    ids_b = {p.object_id for p in tracker_b.dimension_curves.query_points("dim:ai_rapport_depth")}
    assert legacy_id in ids_a and legacy_id not in ids_b
    assert isolated.point_id in ids_b and isolated.point_id not in ids_a

    restarted_a = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_1")
    restarted_b = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_2")
    restarted_ids_a = {p.object_id for p in restarted_a.dimension_curves.query_points("dim:ai_rapport_depth")}
    restarted_ids_b = {p.object_id for p in restarted_b.dimension_curves.query_points("dim:ai_rapport_depth")}
    assert legacy_id in restarted_ids_a and isolated.point_id not in restarted_ids_a
    assert isolated.point_id in restarted_ids_b and legacy_id not in restarted_ids_b


def test_ai_self_rapport_restart_replays_intermediate_revisions_per_owner(tmp_path):
    """Synthetic shared-world replay: one owner's fulfilment must not taint the other's history."""
    store = SQLiteWorldStore(tmp_path / "two-owner-rapport-interrupted-replay.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    # Simulate both processes stopping after Claim writes but before curve snapshots.
    tracker_a.record_rapport_snapshot = lambda **_kwargs: None
    tracker_b.record_rapport_snapshot = lambda **_kwargs: None

    event_base = datetime.now(timezone.utc)
    promise_a = tracker_a.record_promise(
        description="Synthetic same-event Promise for owner-isolated replay.",
        committed_at=event_base,
    )
    promise_b = tracker_b.record_promise(
        description="Synthetic same-event Promise for owner-isolated replay.",
        committed_at=event_base,
    )
    claim_a_v1 = store.get_payload(promise_a.promise_id, revision=1)
    claim_b_v1 = store.get_payload(promise_b.promise_id, revision=1)
    fulfilled_a = tracker_a.fulfill_promise(
        promise_id=promise_a.promise_id,
        fulfilment_note="Synthetic user_1-only fulfilment before restart.",
        fulfilled_at=event_base + timedelta(minutes=5),
    )
    claim_a_v2 = store.get_payload(promise_a.promise_id, revision=fulfilled_a.revision)
    assert store.list_payloads(
        object_type=ObjectType.DIMENSION_CURVE_POINT,
        subject_id="ai_agent_self",
    ) == []

    restarted_a = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_1")
    points_a = restarted_a.dimension_curves.query_points("dim:ai_rapport_depth", ascending=True)
    assert [point.value for point in points_a] == pytest.approx([0.45, 0.6])
    assert all(point.metadata["ai_self_owner_id"] == "user_1" for point in points_a)

    restarted_b = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_2")
    points_b = restarted_b.dimension_curves.query_points("dim:ai_rapport_depth", ascending=True)
    assert [point.value for point in points_b] == pytest.approx([0.45])
    assert all(point.metadata["ai_self_owner_id"] == "user_2" for point in points_b)

    def assert_revision_sources(points, expected_promise_id, expected_owner, expected_revisions, expected_claims):
        assert len(points) == len(expected_revisions)
        for point, expected_revision, claim in zip(points, expected_revisions, expected_claims):
            assert point.source_evidence_set_ref is not None
            evidence = store.get_payload(
                point.source_evidence_set_ref.object_id,
                revision=point.source_evidence_set_ref.revision,
            )
            assert {
                (item["object_id"], item["revision"])
                for item in evidence["member_refs"]
            } == {(expected_promise_id, expected_revision)}
            source_claim = store.get_payload(expected_promise_id, revision=expected_revision)
            assert source_claim["metadata"]["target_user_id"] == expected_owner
            expected_known_at = datetime.fromisoformat(
                claim["learned_at"].replace("Z", "+00:00")
            )
            assert datetime.fromisoformat(
                evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
            ) == expected_known_at

    assert_revision_sources(
        points_a,
        promise_a.promise_id,
        "user_1",
        (1, 2),
        (claim_a_v1, claim_a_v2),
    )
    assert_revision_sources(
        points_b,
        promise_b.promise_id,
        "user_2",
        (1,),
        (claim_b_v1,),
    )
    assert {point.object_id for point in points_a}.isdisjoint(
        {point.object_id for point in points_b}
    )

    # A second restart is idempotent and preserves each owner's distinct history.
    again_a = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_1")
    again_b = AISelfMindTracker(store=SQLiteWorldStore(store.db_path), user_subject_id="user_2")
    assert [point.object_id for point in again_a.dimension_curves.query_points("dim:ai_rapport_depth", ascending=True)] == [
        point.object_id for point in points_a
    ]
    assert [point.object_id for point in again_b.dimension_curves.query_points("dim:ai_rapport_depth", ascending=True)] == [
        point.object_id for point in points_b
    ]


def test_ai_self_rapport_curve_rejects_foreign_owner_summary_source_on_write_and_read(tmp_path):
    """A Rapport point cannot smuggle another user's Summary through an optional source edge."""
    from aios_core.contracts.enums import ObjectType
    from aios_core.contracts.models import DimensionCurvePoint
    from aios_core.curves.provenance import (
        ai_self_memory_is_owned_by_user,
        dimension_curve_point_is_admissible,
    )

    store = SQLiteWorldStore(tmp_path / "rapport-foreign-summary-source.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    event_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    tracker_a.record_promise(
        description="Synthetic owner A Rapport source.",
        committed_at=event_at,
    )
    tracker_b.record_promise(
        description="Synthetic owner B Rapport source.",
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

    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    summary_service_b = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="ai_agent_self",
        source_subject_ids=("ai_agent_self",),
        ai_self_owner_id="user_2",
    )
    prepared_b = summary_service_b.prepare(
        dimension="dim:ai_rapport_depth",
        granularity="day",
        window_start=event_at.replace(hour=0, minute=0, second=0, microsecond=0),
        window_end=event_at.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
    assert {
        (source.object_id, source.revision) for source in prepared_b.sources
    } == {(point_b.object_id, point_b.revision)}
    summary_generated_at = datetime.now(timezone.utc) + timedelta(seconds=1)
    summary_commit = summary_service_b.commit(
        prepared_b,
        content="synthetic_test_only: user_2 private Rapport summary source",
        generated_at=summary_generated_at,
    )
    summary_payload = store.get_payload(
        summary_commit.object_id,
        revision=summary_commit.revision,
    )
    assert summary_payload["metadata"]["ai_self_owner_id"] == "user_2"

    # Generic garbage admission accepts a valid shared-subject Summary; the
    # owner-aware provenance gate, not subject_id alone, must reject it for A.
    assert tracker_a.dimension_curves._is_admitted(
        summary_commit.object_id,
        ObjectType.SUMMARY.value,
        summary_payload,
    ) is True
    rejected_write_at = summary_generated_at + timedelta(seconds=1)
    with pytest.raises(ValueError, match="belongs to another user owner or dimension"):
        tracker_a.dimension_curves.record_point(
            dimension_ref=point_a.dimension_ref,
            point_time=point_a.point_time,
            value=point_a.value,
            confidence=point_a.confidence,
            granularity=point_a.granularity,
            source_summary_ref=ObjectRef(
                object_id=summary_commit.object_id,
                revision=summary_commit.revision,
            ),
            source_evidence_set_ref=point_a.source_evidence_set_ref,
            created_by="synthetic_test_only:foreign_summary_curve_source",
            recorded_at=rejected_write_at,
            learned_at=rejected_write_at,
            identity_key="synthetic-foreign-summary-source-link",
            knowledge_cutoff=None,
            metadata=dict(point_a.metadata),
        )

    forged_learned_at = rejected_write_at + timedelta(seconds=1)
    forged_point = DimensionCurvePoint.model_validate(
        {
            **point_a.model_dump(mode="python"),
            "object_id": "dcp_synthetic_user_1_point_with_user_2_summary",
            "learned_at": forged_learned_at,
            "recorded_at": forged_learned_at,
            "source_summary_ref": ObjectRef(
                object_id=summary_commit.object_id,
                revision=summary_commit.revision,
            ),
        }
    )
    store.commit(
        [forged_point],
        OperationRequest(
            operation_name="test.seed_forged_foreign_owner_rapport_summary_link",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pre-fix cross-owner Summary provenance link",
            idempotency_key="test:foreign-owner-rapport-summary-link",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    forged_payload = store.get_payload(forged_point.object_id, revision=1)
    assert not ai_self_memory_is_owned_by_user(
        store,
        forged_point.object_id,
        ObjectType.DIMENSION_CURVE_POINT.value,
        forged_payload,
        owner_user_id="user_1",
    )
    assert not dimension_curve_point_is_admissible(
        store,
        forged_payload,
        expected_dimension="dim:ai_rapport_depth",
        expected_owner_id="user_1",
    )
    visible_a = {
        point.object_id
        for point in tracker_a.dimension_curves.query_points("dim:ai_rapport_depth")
    }
    assert forged_point.object_id not in visible_a
    assert point_a.object_id in visible_a



def test_promise_context_evidence_rejects_nested_foreign_ai_self_owner(tmp_path):
    """The public Promise API must reject foreign owner evidence through EventAnchor closure."""
    from aios_core.contracts.models import EventAnchor
    from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

    store = SQLiteWorldStore(tmp_path / "promise-context-owner-isolation.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    event_at = datetime.now(timezone.utc) + timedelta(seconds=5)
    promise_b = tracker_b.record_promise(
        description="Synthetic private Promise owned by user_2.",
        committed_at=event_at,
    )
    promise_a = tracker_a.record_promise(
        description="Synthetic private Promise owned by user_1.",
        committed_at=event_at,
    )
    learned_at = datetime.now(timezone.utc)

    def seed_evidence(object_id, owner, member_refs, learned):
        evidence = EvidenceSet(
            object_id=object_id,
            subject_id="ai_agent_self",
            occurred=TemporalExtent.point(event_at),
            learned_at=learned,
            recorded_at=learned,
            created_by="synthetic_test_only:promise_context_owner_isolation",
            purpose="Synthetic owner-isolated Promise context evidence.",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=learned,
                world_revision=store.current_world_revision(),
            ),
            member_refs=list(member_refs),
            selection_method="synthetic_test_only.ai_self_context.v1",
            metadata={"ai_self_owner_id": owner, "synthetic_test_only": True},
        )
        store.commit(
            [evidence],
            OperationRequest(
                operation_name="test.seed_owner_scoped_ai_self_context",
                expected_world_revision=store.current_world_revision(),
                reason="seed synthetic nested AI-self Promise context",
                idempotency_key=f"test:owner-context:{object_id}",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
        return evidence

    def seed_event_anchor(object_id, evidence_ref, learned):
        event = EventAnchor(
            object_id=object_id,
            subject_id="ai_agent_self",
            occurred=TemporalExtent.point(event_at),
            learned_at=learned,
            recorded_at=learned,
            created_by="synthetic_test_only:promise_context_owner_isolation",
            title="Synthetic EventAnchor provenance container",
            interpretation="Synthetic EventAnchor points to an owner-scoped EvidenceSet.",
            evidence_set_refs=[evidence_ref],
            confidence=0.9,
            metadata={
                "dimension": "dim:synthetic_ai_self_context_event",
                "synthetic_test_only": True,
            },
        )
        store.commit(
            [event],
            OperationRequest(
                operation_name="test.seed_owner_scoped_ai_self_event_anchor",
                expected_world_revision=store.current_world_revision(),
                reason="seed EventAnchor between nested owner-scoped EvidenceSets",
                idempotency_key=f"test:owner-context-event:{object_id}",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
        return event

    # EventAnchor itself is neutral; its pinned descendants determine ownership.
    inner_b = seed_evidence(
        "evset_synthetic_user2_promise_context_inner",
        "user_2",
        [ObjectRef(object_id=promise_b.promise_id, revision=1)],
        learned_at,
    )
    event_b = seed_event_anchor(
        "evt_synthetic_user2_promise_context",
        ObjectRef(object_id=inner_b.object_id, revision=1),
        learned_at + timedelta(microseconds=1),
    )
    outer_b = seed_evidence(
        "evset_synthetic_user2_promise_context_outer",
        "user_2",
        [ObjectRef(object_id=event_b.object_id, revision=1)],
        learned_at + timedelta(microseconds=2),
    )
    foreign_ref = ObjectRef(object_id=outer_b.object_id, revision=1)
    event_b_payload = store.get_payload(event_b.object_id)
    assert ai_self_memory_is_owned_by_user(
        store, event_b.object_id, ObjectType.EVENT.value, event_b_payload,
        owner_user_id="user_2",
    )
    assert not ai_self_memory_is_owned_by_user(
        store, event_b.object_id, ObjectType.EVENT.value, event_b_payload,
        owner_user_id="user_1",
    )
    assert tracker_a.source_admission.is_admitted(
        outer_b.object_id, ObjectType.EVIDENCE_SET.value, store.get_payload(outer_b.object_id)
    )
    with pytest.raises(ValueError, match="another AI-self user's private memory"):
        tracker_a.record_promise(
            description="Synthetic user_1 must not import user_2 context.",
            committed_at=event_at + timedelta(seconds=1),
            context_evidence_refs=[foreign_ref],
        )

    accepted_b = tracker_b.record_promise(
        description="Synthetic user_2 may use their own nested context.",
        committed_at=event_at + timedelta(seconds=2),
        context_evidence_refs=[foreign_ref],
    )
    refs_b = {
        (item["object_id"], item["revision"])
        for item in store.get_payload(accepted_b.promise_id)["source_refs"]
    }
    assert (outer_b.object_id, 1) in refs_b

    promise_a_for_fulfillment = tracker_a.record_promise(
        description="Synthetic user_1 fulfillment context rejection target.",
        committed_at=event_at + timedelta(seconds=3),
    )
    with pytest.raises(ValueError, match="another AI-self user's private memory"):
        tracker_a.fulfill_promise(
            promise_id=promise_a_for_fulfillment.promise_id,
            fulfilment_evidence_ref=foreign_ref,
            fulfilled_at=event_at + timedelta(seconds=4),
        )
    assert store.get_payload(promise_a_for_fulfillment.promise_id)["revision"] == 1

    inner_a = seed_evidence(
        "evset_synthetic_user1_promise_context_inner",
        "user_1",
        [ObjectRef(object_id=promise_a.promise_id, revision=1)],
        learned_at + timedelta(microseconds=1),
    )
    event_a = seed_event_anchor(
        "evt_synthetic_user1_promise_context",
        ObjectRef(object_id=inner_a.object_id, revision=1),
        learned_at + timedelta(microseconds=2),
    )
    outer_a = seed_evidence(
        "evset_synthetic_user1_promise_context_outer",
        "user_1",
        [ObjectRef(object_id=event_a.object_id, revision=1)],
        learned_at + timedelta(microseconds=3),
    )
    accepted_a = tracker_a.record_promise(
        description="Synthetic user_1 may use their own nested context.",
        committed_at=event_at + timedelta(seconds=5),
        context_evidence_refs=[ObjectRef(object_id=outer_a.object_id, revision=1)],
    )
    refs_a = {
        (item["object_id"], item["revision"])
        for item in store.get_payload(accepted_a.promise_id)["source_refs"]
    }
    assert (outer_a.object_id, 1) in refs_a




    # A participant-only EventAnchor must enforce the same private Promise owner
    # gate as its evidence-set lineage. Participants are not support evidence.
    def seed_participant_event_anchor(object_id, participant_ref, learned):
        event = EventAnchor(
            object_id=object_id,
            subject_id="ai_agent_self",
            occurred=TemporalExtent.point(event_at),
            learned_at=learned,
            recorded_at=learned,
            created_by="synthetic_test_only:participant_owner_closure",
            title="Synthetic participant-only EventAnchor",
            interpretation="The participant edge carries private Promise ownership.",
            participant_refs=[participant_ref],
            confidence=0.9,
            metadata={
                "dimension": "dim:synthetic_ai_self_participant_event",
                "synthetic_test_only": True,
            },
        )
        store.commit(
            [event],
            OperationRequest(
                operation_name="test.seed_participant_only_ai_self_event",
                expected_world_revision=store.current_world_revision(),
                reason="seed synthetic participant-only owner closure",
                idempotency_key=f"test:participant-owner-event:{object_id}",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
        return event

    participant_event_b = seed_participant_event_anchor(
        "evt_synthetic_user2_participant_only",
        ObjectRef(object_id=promise_b.promise_id, revision=1),
        learned_at + timedelta(microseconds=4),
    )
    participant_event_b_payload = store.get_payload(participant_event_b.object_id)
    assert ai_self_memory_is_owned_by_user(
        store,
        participant_event_b.object_id,
        ObjectType.EVENT.value,
        participant_event_b_payload,
        owner_user_id="user_2",
    )
    assert not ai_self_memory_is_owned_by_user(
        store,
        participant_event_b.object_id,
        ObjectType.EVENT.value,
        participant_event_b_payload,
        owner_user_id="user_1",
    )
    participant_context_b = seed_evidence(
        "evset_synthetic_user1_foreign_participant_context",
        "user_1",
        [ObjectRef(object_id=participant_event_b.object_id, revision=1)],
        learned_at + timedelta(microseconds=5),
    )
    with pytest.raises(ValueError, match="another AI-self user's private memory"):
        tracker_a.record_promise(
            description="synthetic_test_only foreign participant context must be rejected",
            committed_at=event_at + timedelta(seconds=6),
            context_evidence_refs=[
                ObjectRef(object_id=participant_context_b.object_id, revision=1)
            ],
        )

    participant_event_a = seed_participant_event_anchor(
        "evt_synthetic_user1_participant_only",
        ObjectRef(object_id=promise_a.promise_id, revision=1),
        learned_at + timedelta(microseconds=6),
    )
    participant_context_a = seed_evidence(
        "evset_synthetic_user1_owned_participant_context",
        "user_1",
        [ObjectRef(object_id=participant_event_a.object_id, revision=1)],
        learned_at + timedelta(microseconds=7),
    )
    accepted_participant_a = tracker_a.record_promise(
        description="synthetic_test_only same-owner participant context is accepted",
        committed_at=event_at + timedelta(seconds=7),
        context_evidence_refs=[
            ObjectRef(object_id=participant_context_a.object_id, revision=1)
        ],
    )
    assert accepted_participant_a.status is PromiseStatus.PROMISED

def test_persisted_ai_self_promise_with_foreign_source_closure_is_filtered_after_restart(
    tmp_path,
):
    """Pre-fix durable Promise Claims must not launder foreign owner evidence into Rapport."""
    from aios_core.contracts.refs import SourceRef

    store = SQLiteWorldStore(tmp_path / "persisted-promise-source-owner-closure.sqlite")
    tracker_a = AISelfMindTracker(store=store, user_subject_id="user_1")
    tracker_b = AISelfMindTracker(store=store, user_subject_id="user_2")
    event_at = datetime.now(timezone.utc) - timedelta(seconds=5)

    owned_promise = tracker_a.record_promise(
        description="Synthetic user_1 control Promise for Rapport.",
        committed_at=event_at,
    )
    foreign_promise = tracker_b.record_promise(
        description="Synthetic private Promise owned by user_2.",
        committed_at=event_at,
    )

    context_learned_at = datetime.now(timezone.utc)
    context = EvidenceSet(
        object_id="evset_synthetic_legacy_owner1_context_with_owner2_claim",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(event_at),
        learned_at=context_learned_at,
        recorded_at=context_learned_at,
        created_by="synthetic_test_only:legacy_promise_source_closure",
        purpose="Synthetic legacy context graph with a foreign AI-self Promise leaf.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=context_learned_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[
            ObjectRef(object_id=foreign_promise.promise_id, revision=1)
        ],
        selection_method="synthetic_test_only.legacy_context.v1",
        metadata={
            "ai_self_owner_id": "user_1",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [context],
        OperationRequest(
            operation_name="test.seed_legacy_owner_mislabeled_context",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic legacy EvidenceSet whose nested Promise belongs to user_2",
            idempotency_key="test:legacy-owner1-context-owner2-claim",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    # Reproduce a durable Promise written before the pinned-context owner gate:
    # it has the correct top-level target_user_id but an inadmissible owner closure.
    corrupt_id = "clm_synthetic_legacy_owner1_promise_with_owner2_source"
    claim_learned_at = datetime.now(timezone.utc)
    corrupt_claim = Claim(
        object_id=corrupt_id,
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(event_at + timedelta(seconds=1)),
        learned_at=claim_learned_at,
        recorded_at=claim_learned_at,
        created_by="synthetic_test_only:pre_owner_gate_promise",
        source_refs=[
            SourceRef(object_id=context.object_id, revision=1)
        ],
        claimant_id="ai_agent_self",
        claim_type=ClaimType.PROMISE,
        content="Synthetic pre-fix Promise whose pinned source closure belongs to another user.",
        asserted_at=event_at + timedelta(seconds=1),
        knowledge_state=KnowledgeState.REPORTED,
        confidence=1.0,
        metadata={
            "promise_status": "promised",
            "accounting_type": "DEBIT_LIABILITY",
            "target_user_id": "user_1",
            "dimension": "dim:ai_promises_ledger",
        },
    )
    store.commit(
        [corrupt_claim],
        OperationRequest(
            operation_name="test.seed_legacy_promise_with_foreign_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pre-fix Promise with foreign nested provenance",
            idempotency_key="test:legacy-promise-with-foreign-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    persisted = store.get_payload(corrupt_id)
    assert tracker_a.source_admission.is_admitted(
        corrupt_id,
        ObjectType.CLAIM.value,
        persisted,
    )
    assert {
        item.promise_id for item in tracker_a.get_all_promises()
    } == {owned_promise.promise_id}
    assert tracker_a.evaluate_rapport().active_promises_count == 1

    # A transition must not carry the legacy polluted source_refs into revision 2.
    with pytest.raises(ValueError, match="another AI-self user's private memory"):
        tracker_a.fulfill_promise(
            promise_id=corrupt_id,
            fulfilment_note="Synthetic transition must fail closed.",
            fulfilled_at=event_at + timedelta(seconds=2),
        )
    assert store.get_payload(corrupt_id)["revision"] == 1

    restarted_a = AISelfMindTracker(
        store=SQLiteWorldStore(store.db_path),
        user_subject_id="user_1",
    )
    assert {
        item.promise_id for item in restarted_a.get_all_promises()
    } == {owned_promise.promise_id}
    assert restarted_a.evaluate_rapport().active_promises_count == 1

    for point in restarted_a.dimension_curves.query_points("dim:ai_rapport_depth"):
        evidence_ref = point.source_evidence_set_ref
        assert evidence_ref is not None and evidence_ref.revision is not None
        evidence_payload = restarted_a.store.get_payload(
            evidence_ref.object_id,
            revision=evidence_ref.revision,
        )
        member_ids = {
            str(item.get("object_id") or "")
            for item in evidence_payload.get("member_refs", [])
            if isinstance(item, dict)
        }
        assert corrupt_id not in member_ids
        assert foreign_promise.promise_id not in member_ids



def test_same_tracker_retry_repairs_interrupted_promise_rapport_projection(tmp_path, monkeypatch):
    store = SQLiteWorldStore(tmp_path / "same-tracker-promise-retry.sqlite")
    tracker = AISelfMindTracker(store=store)
    original_record_point = tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption after durable Promise and EvidenceSet")
        return original_record_point(**kwargs)

    monkeypatch.setattr(tracker.dimension_curves, "record_point", fail_curve_write_once)
    committed_at = datetime.now(timezone.utc)
    description = "Synthetic Promise repaired by same-process idempotent retry."
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        tracker.record_promise(description=description, committed_at=committed_at)

    persisted = store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id="ai_agent_self",
    )
    assert len([item for item in persisted if item.get("content") == description]) == 1
    assert tracker.dimension_curves.query_points("dim:ai_rapport_depth") == []

    replay = tracker.record_promise(description=description, committed_at=committed_at)
    assert replay.revision == 1
    points = tracker.dimension_curves.query_points("dim:ai_rapport_depth")
    assert len(points) == 1
    point = points[0]
    assert point.point_time == committed_at
    assert point.source_evidence_set_ref is not None
    evidence = store.get_payload(
        point.source_evidence_set_ref.object_id,
        revision=point.source_evidence_set_ref.revision,
    )
    assert {(ref["object_id"], ref["revision"]) for ref in evidence["member_refs"]} == {
        (replay.promise_id, 1)
    }


def test_same_tracker_fulfilment_retry_repairs_interrupted_rapport_revision(tmp_path, monkeypatch):
    store = SQLiteWorldStore(tmp_path / "same-tracker-fulfil-retry.sqlite")
    tracker = AISelfMindTracker(store=store)
    event_at = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description="Synthetic Promise whose fulfilment projection is interrupted.",
        committed_at=event_at,
    )
    original_record_point = tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption after durable fulfilment revision")
        return original_record_point(**kwargs)

    monkeypatch.setattr(tracker.dimension_curves, "record_point", fail_curve_write_once)
    fulfilled_at = event_at + timedelta(minutes=5)
    note = "Synthetic fulfilment completed before projection retry."
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note=note,
            fulfilled_at=fulfilled_at,
        )

    persisted = store.get_payload(promise.promise_id)
    assert persisted["revision"] == 2
    assert persisted["metadata"]["promise_status"] == PromiseStatus.FULFILLED.value
    assert len(tracker.dimension_curves.query_points("dim:ai_rapport_depth")) == 1

    replay = tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note=note,
        fulfilled_at=fulfilled_at,
    )
    assert replay.revision == 2
    assert replay.status is PromiseStatus.FULFILLED
    points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 2
    assert points[0].point_time == event_at
    assert points[1].point_time == fulfilled_at
    assert points[1].source_evidence_set_ref is not None
    evidence = store.get_payload(
        points[1].source_evidence_set_ref.object_id,
        revision=points[1].source_evidence_set_ref.revision,
    )
    assert {(ref["object_id"], ref["revision"]) for ref in evidence["member_refs"]} == {
        (promise.promise_id, 2)
    }


def test_current_mind_summary_read_repairs_pending_rapport_without_retroactive_history(tmp_path, monkeypatch):
    store = SQLiteWorldStore(tmp_path / "mind-summary-read-repair.sqlite")
    tracker = AISelfMindTracker(store=store)
    original_record_point = tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption before Rapport curve persistence")
        return original_record_point(**kwargs)

    monkeypatch.setattr(tracker.dimension_curves, "record_point", fail_curve_write_once)
    historical_cutoff = datetime.now(timezone.utc)
    committed_at = historical_cutoff + timedelta(seconds=1)
    description = "Synthetic Promise recovered on the current mind-summary read."
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        tracker.record_promise(description=description, committed_at=committed_at)

    persisted_claims = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="ai_agent_self",
        )
        if item.get("content") == description
    ]
    assert len(persisted_claims) == 1
    assert tracker._rapport_snapshot_reconciliation_pending is True

    # An explicitly historical read must neither expose the future Promise nor
    # write a Rapport point that was not knowable at that cutoff.
    historical = tracker.get_mind_summary(as_of=historical_cutoff)
    assert historical["outstanding_promises"] == []
    assert historical["rapport_history"] == []
    assert tracker._rapport_snapshot_reconciliation_pending is True
    assert tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=historical_cutoff,
    ) == []

    # The ordinary current-state read is a recovery checkpoint: it completes
    # the durable Promise -> EvidenceSet -> curve projection without restarting.
    current = tracker.get_mind_summary()
    assert len(current["outstanding_promises"]) == 1
    assert current["outstanding_promises"][0]["desc"] == description
    assert len(current["rapport_history"]) == 1
    assert tracker._rapport_snapshot_reconciliation_pending is False
    assert len(tracker.dimension_curves.query_points("dim:ai_rapport_depth")) == 1


def test_same_tracker_cancellation_retry_repairs_interrupted_rapport_revision(tmp_path, monkeypatch):
    store = SQLiteWorldStore(tmp_path / "same-tracker-cancel-retry.sqlite")
    tracker = AISelfMindTracker(store=store)
    event_at = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description="Synthetic Promise whose cancellation projection is interrupted.",
        committed_at=event_at,
    )
    original_record_point = tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption after durable cancellation revision")
        return original_record_point(**kwargs)

    monkeypatch.setattr(tracker.dimension_curves, "record_point", fail_curve_write_once)
    cancelled_at = event_at + timedelta(minutes=7)
    reason = "Synthetic cancellation requested before completion."
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        tracker.cancel_promise(
            promise_id=promise.promise_id,
            cancellation_reason=reason,
            cancelled_at=cancelled_at,
        )

    persisted = store.get_payload(promise.promise_id)
    assert persisted["revision"] == 2
    assert persisted["metadata"]["promise_status"] == PromiseStatus.CANCELLED.value
    assert len(tracker.dimension_curves.query_points("dim:ai_rapport_depth")) == 1

    replay = tracker.cancel_promise(
        promise_id=promise.promise_id,
        cancellation_reason=reason,
        cancelled_at=cancelled_at,
    )
    assert replay.revision == 2
    assert replay.status is PromiseStatus.CANCELLED
    points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 2
    assert points[0].point_time == event_at
    assert points[1].point_time == cancelled_at
    assert points[1].source_evidence_set_ref is not None
    evidence = store.get_payload(
        points[1].source_evidence_set_ref.object_id,
        revision=points[1].source_evidence_set_ref.revision,
    )
    assert {(ref["object_id"], ref["revision"]) for ref in evidence["member_refs"]} == {
        (promise.promise_id, 2)
    }


def test_rapport_curve_write_separates_container_visibility_from_promise_cutoff(tmp_path):
    store = SQLiteWorldStore(tmp_path / "rapport-container-vs-source-cutoff.sqlite")
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    event_at = datetime.now(timezone.utc) - timedelta(hours=2)

    first = tracker.record_promise(
        description="Synthetic first promise for historical cutoff and live container visibility.",
        committed_at=event_at,
    )
    first_claim = store.get_payload(first.promise_id, revision=first.revision)
    first_known_at = datetime.fromisoformat(first_claim["learned_at"].replace("Z", "+00:00"))
    first_point = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )[0]
    first_evidence = store.get_payload(
        first_point.source_evidence_set_ref.object_id,
        revision=first_point.source_evidence_set_ref.revision,
    )
    first_evidence_cutoff = datetime.fromisoformat(
        first_evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
    )
    first_evidence_learned_at = datetime.fromisoformat(
        first_evidence["learned_at"].replace("Z", "+00:00")
    )

    assert first_evidence_cutoff == first_known_at
    assert first_evidence_learned_at == first_point.learned_at
    assert first_evidence_learned_at > first_evidence_cutoff

    # The synthetic Promise snapshot is older than its durable EvidenceSet
    # container. Provenance must read the container at its learned_at while
    # validating immutable Promise revisions at the EvidenceSet's own cutoff.
    from aios_core.curves.provenance import dimension_curve_point_is_admissible

    first_point_payload = store.get_payload(
        first_point.object_id,
        revision=first_point.revision,
    )
    assert dimension_curve_point_is_admissible(
        store,
        first_point_payload,
        expected_dimension="dim:ai_rapport_depth",
        knowledge_cutoff=first_evidence_cutoff,
        container_visibility_cutoff=first_evidence_learned_at,
        expected_owner_id="user_1",
    )
    assert not dimension_curve_point_is_admissible(
        store,
        first_point_payload,
        expected_dimension="dim:ai_rapport_depth",
        knowledge_cutoff=first_evidence_cutoff,
        container_visibility_cutoff=first_evidence_learned_at,
        expected_owner_id="synthetic_foreign_owner",
    )

    assert tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=first_evidence_learned_at,
    )[0].object_id == first_point.object_id
    assert tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=first_evidence_cutoff,
    ) == []

    # A restarted reader must reconstruct the same admitted point, while a
    # reader bound to a different owner must not see it.
    reopened_store = SQLiteWorldStore(
        tmp_path / "rapport-container-vs-source-cutoff.sqlite"
    )
    reopened_curves = DimensionCurveTracker(
        store=reopened_store,
        subject_id="ai_agent_self",
        admission_subject_ids=("ai_agent_self", "user_1"),
        ai_self_owner_id="user_1",
    )
    assert [
        point.object_id
        for point in reopened_curves.query_points("dim:ai_rapport_depth")
    ] == [first_point.object_id]
    foreign_owner_curves = DimensionCurveTracker(
        store=reopened_store,
        subject_id="ai_agent_self",
        admission_subject_ids=("ai_agent_self", "user_1"),
        ai_self_owner_id="synthetic_foreign_owner",
    )
    assert foreign_owner_curves.query_points("dim:ai_rapport_depth") == []

    second = tracker.record_promise(
        description="Synthetic second promise proves replayed curve history is visible to derivatives.",
        committed_at=event_at + timedelta(hours=1),
    )
    second_points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(second_points) == 2
    assert second_points[1].source_evidence_set_ref is not None
    assert second_points[1].velocity is not None
    second_evidence = store.get_payload(
        second_points[1].source_evidence_set_ref.object_id,
        revision=second_points[1].source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in second_evidence["member_refs"]
    } == {
        (first.promise_id, first.revision),
        (second.promise_id, second.revision),
    }
    assert second.revision == 1


def test_peer_tracker_live_read_reconciles_interrupted_same_owner_rapport_projection(tmp_path, monkeypatch):
    db = tmp_path / "peer-tracker-live-rapport-recovery.sqlite"
    store = SQLiteWorldStore(db)
    tracker_writer = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    # A second long-lived runtime/tracker starts before the Promise is written.
    tracker_reader = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    foreign_owner_reader = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_2",
    )
    event_at = datetime.now(timezone.utc)
    promise_text = "synthetic_test_only peer tracker Promise with interrupted Rapport projection"
    original_record_point = tracker_writer.dimension_curves.record_point
    failures = 0

    def fail_writer_curve_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic peer writer interrupted before CurvePoint")
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        tracker_writer.dimension_curves,
        "record_point",
        fail_writer_curve_once,
    )
    with pytest.raises(RuntimeError, match="synthetic peer writer interrupted"):
        tracker_writer.record_promise(
            description=promise_text,
            committed_at=event_at,
        )
    persisted = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="ai_agent_self",
        )
        if item.get("content") == promise_text
        and item.get("metadata", {}).get("target_user_id") == "user_1"
    ]
    assert len(persisted) == 1
    promise_id = persisted[0]["object_id"]
    assert tracker_writer._rapport_snapshot_reconciliation_pending is True
    assert tracker_reader._rapport_snapshot_reconciliation_pending is False
    assert tracker_reader.dimension_curves.query_points("dim:ai_rapport_depth") == []

    # Historical reads stay side-effect-free even when another tracker has
    # advanced this owner's ledger after the reader instance was initialized.
    promise_learned_at = datetime.fromisoformat(
        persisted[0]["learned_at"].replace("Z", "+00:00")
    )
    historical = tracker_reader.get_mind_summary(
        as_of=promise_learned_at - timedelta(microseconds=1)
    )
    assert historical["outstanding_promises"] == []
    assert historical["rapport_history"] == []
    assert tracker_reader.dimension_curves.query_points("dim:ai_rapport_depth") == []

    # The live read compares the owner-local ledger fingerprint, detects the
    # peer's unseen revision despite its own pending flag being false, and repairs.
    current = tracker_reader.get_mind_summary()
    assert [
        item["promise_id"] for item in current["outstanding_promises"]
    ] == [promise_id]
    assert len(current["rapport_history"]) == 1
    assert tracker_reader._rapport_snapshot_reconciliation_pending is False
    reader_points = tracker_reader.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(reader_points) == 1
    evidence = store.get_payload(
        reader_points[0].source_evidence_set_ref.object_id,
        revision=reader_points[0].source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence["member_refs"]
    } == {(promise_id, 1)}

    # The other user's fingerprint is unchanged and cannot trigger a cross-owner
    # replay or make user_1's Promise visible in user_2's Rapport curve.
    foreign_before = foreign_owner_reader.get_mind_summary()
    assert foreign_before["outstanding_promises"] == []
    assert foreign_before["rapport_history"] == []
    assert foreign_owner_reader.dimension_curves.query_points(
        "dim:ai_rapport_depth"
    ) == []
    assert foreign_owner_reader._rapport_snapshot_reconciliation_pending is False


def test_concurrent_peer_tracker_recovery_is_idempotent_and_summary_sources_are_exact(tmp_path, monkeypatch):
    db = tmp_path / "concurrent-peer-tracker-rapport-recovery.sqlite"
    store = SQLiteWorldStore(db)
    writer = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    reader_a = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    reader_b = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    foreign_reader = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_2",
    )
    event_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    promise_text = "synthetic_test_only concurrent Promise recovery shared by two trackers"

    def interrupt_before_snapshot(**_kwargs):
        raise RuntimeError("synthetic interruption after Promise commit before EvidenceSet")

    monkeypatch.setattr(writer, "record_rapport_snapshot", interrupt_before_snapshot)
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        writer.record_promise(description=promise_text, committed_at=event_at)

    claim_rows = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="ai_agent_self",
        )
        if item.get("content") == promise_text
        and item.get("metadata", {}).get("target_user_id") == "user_1"
    ]
    assert len(claim_rows) == 1
    promise_id = claim_rows[0]["object_id"]
    assert store.list_payloads(
        object_type=ObjectType.EVIDENCE_SET,
        subject_id="ai_agent_self",
    ) == []
    assert writer._rapport_snapshot_reconciliation_pending is True
    assert reader_a._rapport_snapshot_reconciliation_pending is False
    assert reader_b._rapport_snapshot_reconciliation_pending is False

    # Force both readers past their pre-read and into the same two commit races:
    # one deterministic EvidenceSet and one deterministic CurvePoint.
    evidence_barrier = Barrier(2)
    point_barrier = Barrier(2)
    original_commit = store.commit

    def concurrent_commit(objects, operation):
        if operation.operation_name == "ai_self.record_rapport_evidence":
            evidence_barrier.wait(timeout=10)
        elif operation.operation_name == "curves.record_point":
            point_barrier.wait(timeout=10)
        return original_commit(objects, operation)

    monkeypatch.setattr(store, "commit", concurrent_commit)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(reader.get_mind_summary)
            for reader in (reader_a, reader_b)
        ]
        results = [future.result(timeout=20) for future in futures]

    for result in results:
        assert [
            item["promise_id"] for item in result["outstanding_promises"]
        ] == [promise_id]
        assert len(result["rapport_history"]) == 1
    assert reader_a._rapport_snapshot_reconciliation_pending is False
    assert reader_b._rapport_snapshot_reconciliation_pending is False

    evidence_rows = store.list_payloads(
        object_type=ObjectType.EVIDENCE_SET,
        subject_id="ai_agent_self",
    )
    points = reader_a.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(evidence_rows) == 1
    assert len(points) == 1
    point = points[0]
    assert point.source_evidence_set_ref is not None
    evidence = store.get_payload(
        point.source_evidence_set_ref.object_id,
        revision=point.source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence["member_refs"]
    } == {(promise_id, 1)}
    assert evidence["metadata"]["ai_self_owner_id"] == "user_1"

    # Concurrent recovery must not change another user's ledger or curve.
    foreign = foreign_reader.get_mind_summary()
    assert foreign["outstanding_promises"] == []
    assert foreign["rapport_history"] == []
    assert foreign_reader.dimension_curves.query_points(
        "dim:ai_rapport_depth"
    ) == []

    # Summary preparation and commit must use exactly the admitted recovered
    # CurvePoint set—no duplicate race loser, foreign source, or stale revision.
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="ai_agent_self",
        source_subject_ids=("ai_agent_self",),
        ai_self_owner_id="user_1",
    )
    prepared = service.prepare(
        dimension="dim:ai_rapport_depth",
        granularity="day",
        window_start=event_at - timedelta(minutes=1),
        window_end=event_at + timedelta(minutes=1),
    )
    prepared_refs = {(source.object_id, source.revision) for source in prepared.sources}
    assert prepared_refs == {(point.object_id, point.revision)}
    committed = service.commit(
        prepared,
        content="synthetic_test_only Summary of the concurrent recovered Rapport snapshot.",
        generated_at=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    summary = store.get_payload(committed.object_id, revision=committed.revision)
    summary_refs = {
        (ref["object_id"], ref["revision"])
        for ref in summary["source_refs"]
    }
    assert summary_refs == prepared_refs
    assert summary["metadata"]["ai_self_owner_id"] == "user_1"



def test_synthetic_promise_advance_between_evidence_and_curve_commits_skips_stale_point(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-ledger-advance-between-rapport-commits.sqlite"
    store = SQLiteWorldStore(db)
    writer = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    first_event_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    second_event_at = first_event_at + timedelta(minutes=1)
    first_text = (
        "synthetic_test_only first Promise must not remain the latest Rapport snapshot"
    )
    second_text = (
        "synthetic_test_only second Promise arrives between EvidenceSet and CurvePoint"
    )

    # Let the peer write only the second Promise. The writer's live read barrier
    # will later replay both exact knowledge cuts and rebuild their historical curve.
    monkeypatch.setattr(peer, "record_rapport_snapshot", lambda **_kwargs: None)
    original_record_point = writer.dimension_curves.record_point
    advanced = False

    def advance_peer_before_curve_commit(**kwargs):
        nonlocal advanced
        if not advanced:
            advanced = True
            # The peer was started before the first Promise; establish that its
            # pre-write cache now matches the first durable revision so this hook
            # creates only the intended in-between ledger advance.
            peer._rapport_snapshot_reconciled_fingerprint = (
                peer._rapport_promise_revision_fingerprint()
            )
            peer.record_promise(
                description=second_text,
                committed_at=second_event_at,
            )
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        writer.dimension_curves,
        "record_point",
        advance_peer_before_curve_commit,
    )
    first_receipt = writer.record_promise(
        description=first_text,
        committed_at=first_event_at,
    )

    assert advanced is True
    assert first_receipt.status == PromiseStatus.PROMISED
    # The first EvidenceSet is durable, but the captured World revision is stale
    # by the time the CurvePoint CAS runs, so no obsolete point is published.
    assert writer._rapport_snapshot_reconciliation_pending is True
    assert writer.dimension_curves.query_points("dim:ai_rapport_depth") == []

    current = writer.get_mind_summary()
    assert {item["desc"] for item in current["outstanding_promises"]} == {
        first_text,
        second_text,
    }
    assert len(current["rapport_history"]) == 2
    assert current["rapport_history"][-1]["active_promises"] == 2

    points = writer.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 2
    latest = points[-1]
    assert latest.metadata["active_promises"] == 2
    assert latest.source_evidence_set_ref is not None
    latest_evidence = store.get_payload(
        latest.source_evidence_set_ref.object_id,
        revision=latest.source_evidence_set_ref.revision,
    )
    promise_ids = {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="ai_agent_self",
        )
        if item.get("metadata", {}).get("dimension") == "dim:ai_promises_ledger"
        and item.get("metadata", {}).get("target_user_id") == "user_1"
    }
    assert {
        ref["object_id"] for ref in latest_evidence["member_refs"]
    } == promise_ids

    # The Summary must select and pin the replayed curve set, not the aborted
    # in-between snapshot or a partial Promise ledger revision.
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="ai_agent_self",
        source_subject_ids=("ai_agent_self",),
        ai_self_owner_id="user_1",
    )
    prepared = service.prepare(
        dimension="dim:ai_rapport_depth",
        granularity="day",
        window_start=first_event_at - timedelta(minutes=1),
        window_end=second_event_at + timedelta(minutes=1),
    )
    expected_refs = {(point.object_id, point.revision) for point in points}
    prepared_refs = {(item.object_id, item.revision) for item in prepared.sources}
    assert prepared_refs == expected_refs
    committed = service.commit(
        prepared,
        content=(
            "synthetic_test_only Summary pins both ordered Promise knowledge cuts "
            "and the latest complete Rapport state."
        ),
        generated_at=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    summary = store.get_payload(committed.object_id, revision=committed.revision)
    assert {
        (item["object_id"], item["revision"])
        for item in summary["source_refs"]
    } == expected_refs



def test_rapport_historical_cutoff_survives_later_confirmed_garbage_after_curve_restart(
    tmp_path,
):
    """Synthetic two-clock regression: keep the old snapshot, hide it from current reads."""
    db = tmp_path / "synthetic-rapport-two-clock-garbage.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    learned_at = datetime.now(timezone.utc)

    source = Observation(
        object_id="obs_synthetic_rapport_two_clock_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:synthetic_rapport_two_clock_garbage",
        source_kind="conversation",
        modality="text",
        value="Synthetic one-off promotion used only for a garbage-admission regression.",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.synthetic_rapport_two_clock_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic source for an AI-Self historical Rapport regression",
            idempotency_key="test:synthetic-rapport-two-clock-source",
            source_class=SourceClass.USER,
        ),
    )
    context = EvidenceSet(
        object_id="evs_synthetic_rapport_two_clock_context",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:synthetic_rapport_two_clock_garbage",
        purpose="Synthetic pinned context for the AI-Self Promise under test.",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=learned_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.synthetic_rapport_two_clock.v1",
    )
    store.commit(
        [context],
        OperationRequest(
            operation_name="test.seed.synthetic_rapport_two_clock_context",
            expected_world_revision=store.current_world_revision(),
            reason="pin synthetic source context before the Promise decision",
            idempotency_key="test:synthetic-rapport-two-clock-context",
            source_class=SourceClass.USER,
        ),
    )

    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id="ai_agent_self",
        user_subject_id="user_1",
    )
    promise = tracker.record_promise(
        description="Synthetic test-only Promise for historical Rapport admission.",
        context_evidence_refs=(ObjectRef(object_id=context.object_id, revision=1),),
        committed_at=learned_at,
    )
    before_garbage = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(before_garbage) == 1
    promise_payload = store.get_payload(promise.promise_id, revision=promise.revision)
    promise_known_at = datetime.fromisoformat(
        promise_payload["learned_at"].replace("Z", "+00:00")
    )
    historical_cutoff = max(before_garbage[0].learned_at, promise_known_at) + timedelta(
        seconds=1
    )
    historical_snapshot = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=historical_cutoff,
        ascending=True,
    )
    assert len(historical_snapshot) == 1
    assert historical_snapshot[0].object_id == before_garbage[0].object_id

    garbage_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic disposable promotion is not durable user memory.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=historical_cutoff + timedelta(seconds=1),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        candidate_reason="synthetic one-off promotion has no durable relevance",
        submitted_at=historical_cutoff + timedelta(seconds=2),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="synthetic independent second pass confirms the exact source as garbage",
        reviewed_at=historical_cutoff + timedelta(seconds=3),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"

    # The same immutable Rapport point remains reproducible at its historic cut,
    # while the current model-facing curve must drop its now-garbage source closure.
    assert tracker.dimension_curves.query_points("dim:ai_rapport_depth") == []
    historical_after_review = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=historical_cutoff,
        ascending=True,
    )
    assert [point.object_id for point in historical_after_review] == [
        point.object_id for point in historical_snapshot
    ]

    # Re-open the durable World without invoking unrelated Promise reconciliation;
    # this isolates persisted curve admission and its two knowledge-time boundaries.
    reopened_store = SQLiteWorldStore(db)
    reopened_curves = DimensionCurveTracker(
        store=reopened_store,
        subject_id="ai_agent_self",
        admission_subject_ids=("ai_agent_self", "user_1"),
        ai_self_owner_id="user_1",
    )
    assert reopened_curves.query_points("dim:ai_rapport_depth") == []
    historical_after_restart = reopened_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=historical_cutoff,
        ascending=True,
    )
    assert [point.object_id for point in historical_after_restart] == [
        point.object_id for point in historical_snapshot
    ]


def test_rapport_evidence_identity_pins_cutoff_and_world_revision_without_mixing_history(
    tmp_path,
):
    """Synthetic snapshots with distinct knowledge pins must never share an EvidenceSet ID."""

    def tracker_without_automatic_rapport(filename, promise_description):
        db = tmp_path / filename
        store = SQLiteWorldStore(db)
        tracker = AISelfMindTracker(
            store=store,
            ai_subject_id="ai_agent_self",
            user_subject_id="user_1",
        )
        event_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        original_record_rapport_snapshot = tracker.record_rapport_snapshot
        # Keep the durable Promise but explicitly separate the two snapshots below.
        tracker.record_rapport_snapshot = lambda **_kwargs: None
        promise = tracker.record_promise(
            description=promise_description,
            committed_at=event_at,
        )
        tracker.record_rapport_snapshot = original_record_rapport_snapshot
        promise_payload = store.get_payload(promise.promise_id, revision=promise.revision)
        promise_known_at = datetime.fromisoformat(
            promise_payload["learned_at"].replace("Z", "+00:00")
        )
        return store, tracker, promise, event_at, promise_known_at

    # Different cutoffs, but the same Promise evidence and the same pinned
    # World revision: the cutoff alone must make the EvidenceSet identities differ.
    cutoff_store, cutoff_tracker, cutoff_promise, cutoff_event_at, promise_known_at = (
        tracker_without_automatic_rapport(
            "synthetic-rapport-cutoff-identity.sqlite",
            "synthetic_test_only Promise for cutoff identity separation",
        )
    )
    later_cutoff = promise_known_at + timedelta(seconds=60)
    earlier_cutoff = promise_known_at + timedelta(seconds=30)
    assert (
        cutoff_store.world_revision_at_knowledge_cutoff(later_cutoff)
        == cutoff_store.world_revision_at_knowledge_cutoff(earlier_cutoff)
    )
    cutoff_tracker.record_rapport_snapshot(
        known_at=cutoff_event_at,
        knowledge_cutoff=later_cutoff,
    )
    later_point = cutoff_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=later_cutoff,
        ascending=True,
    )[0]
    cutoff_tracker.record_rapport_snapshot(
        known_at=cutoff_event_at,
        knowledge_cutoff=earlier_cutoff,
    )
    earlier_points = cutoff_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=earlier_cutoff,
        ascending=True,
    )
    later_points = cutoff_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=later_cutoff,
        ascending=True,
    )
    assert len(earlier_points) == 1
    assert len(later_points) == 2
    earlier_point = earlier_points[0]
    assert later_point.source_evidence_set_ref is not None
    assert earlier_point.source_evidence_set_ref is not None
    assert (
        later_point.source_evidence_set_ref.object_id
        != earlier_point.source_evidence_set_ref.object_id
    )
    later_evidence = cutoff_store.get_payload(
        later_point.source_evidence_set_ref.object_id,
        revision=later_point.source_evidence_set_ref.revision,
    )
    earlier_evidence = cutoff_store.get_payload(
        earlier_point.source_evidence_set_ref.object_id,
        revision=earlier_point.source_evidence_set_ref.revision,
    )
    assert later_evidence["knowledge_window"]["knowledge_cutoff"] != (
        earlier_evidence["knowledge_window"]["knowledge_cutoff"]
    )
    assert later_evidence["knowledge_window"]["world_revision"] == (
        earlier_evidence["knowledge_window"]["world_revision"]
    )
    assert later_evidence["member_refs"] == earlier_evidence["member_refs"] == [
        {"object_id": cutoff_promise.promise_id, "revision": cutoff_promise.revision}
    ]

    # Same cutoff, same Promise evidence, but a newly backfilled synthetic source
    # changes the World revision knowable at that cutoff. The second EvidenceSet
    # must get a new identity and retain its own immutable revision pin.
    revision_store, revision_tracker, revision_promise, revision_event_at, revision_promise_known_at = (
        tracker_without_automatic_rapport(
            "synthetic-rapport-world-revision-identity.sqlite",
            "synthetic_test_only Promise for World revision identity separation",
        )
    )
    pinned_cutoff = revision_promise_known_at + timedelta(seconds=60)
    first_world_revision = revision_store.world_revision_at_knowledge_cutoff(
        pinned_cutoff
    )
    revision_tracker.record_rapport_snapshot(
        known_at=revision_event_at,
        knowledge_cutoff=pinned_cutoff,
    )
    first_point = revision_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=pinned_cutoff,
        ascending=True,
    )[0]
    backfill_at = pinned_cutoff - timedelta(seconds=1)
    backfilled_source = Observation(
        object_id="obs_synthetic_rapport_world_revision_backfill",
        subject_id="user_1",
        occurred=TemporalExtent.point(backfill_at),
        learned_at=backfill_at,
        recorded_at=backfill_at,
        created_by="test:synthetic_rapport_world_revision_identity",
        source_kind="conversation",
        modality="text",
        value="synthetic_test_only late-arriving source for World revision pin coverage",
        metadata={
            "dimension": "dim:work",
            "synthetic_test_only": True,
        },
    )
    revision_store.commit(
        [backfilled_source],
        OperationRequest(
            operation_name="test.seed.synthetic_rapport_world_revision_backfill",
            expected_world_revision=revision_store.current_world_revision(),
            reason="seed synthetic late-arriving source without changing Promise evidence",
            idempotency_key="test:synthetic-rapport-world-revision-backfill",
            source_class=SourceClass.USER,
        ),
    )
    second_world_revision = revision_store.world_revision_at_knowledge_cutoff(
        pinned_cutoff
    )
    assert second_world_revision > first_world_revision
    revision_tracker.record_rapport_snapshot(
        known_at=revision_event_at,
        knowledge_cutoff=pinned_cutoff,
    )
    revision_points = revision_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        knowledge_cutoff=pinned_cutoff,
        ascending=True,
    )
    assert len(revision_points) == 2
    first_point = next(
        point
        for point in revision_points
        if point.source_evidence_set_ref.object_id
        == first_point.source_evidence_set_ref.object_id
    )
    second_point = next(
        point
        for point in revision_points
        if point.source_evidence_set_ref.object_id
        != first_point.source_evidence_set_ref.object_id
    )
    first_revision_evidence = revision_store.get_payload(
        first_point.source_evidence_set_ref.object_id,
        revision=first_point.source_evidence_set_ref.revision,
    )
    second_revision_evidence = revision_store.get_payload(
        second_point.source_evidence_set_ref.object_id,
        revision=second_point.source_evidence_set_ref.revision,
    )
    assert (
        first_revision_evidence["knowledge_window"]["knowledge_cutoff"]
        == second_revision_evidence["knowledge_window"]["knowledge_cutoff"]
    )
    assert (
        first_revision_evidence["knowledge_window"]["world_revision"]
        == first_world_revision
    )
    assert (
        second_revision_evidence["knowledge_window"]["world_revision"]
        == second_world_revision
    )
    assert first_revision_evidence["member_refs"] == (
        second_revision_evidence["member_refs"]
    ) == [
        {"object_id": revision_promise.promise_id, "revision": revision_promise.revision}
    ]


def test_fulfilled_promise_self_lineage_admission_survives_restart(tmp_path):
    now = datetime.now(timezone.utc)
    db = tmp_path / "synthetic-fulfilled-promise-lineage-restart.sqlite"
    store = SQLiteWorldStore(db)
    source = Observation(
        object_id="obs_synthetic_fulfilled_promise_restart_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:fulfilled_promise_restart",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only external source for fulfilled Promise restart",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_fulfilled_promise_restart_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic external source for fulfilled Promise restart",
            idempotency_key="test:fulfilled-promise-restart-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_synthetic_fulfilled_promise_restart",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:fulfilled_promise_restart",
        purpose="Synthetic external provenance for fulfilled Promise restart",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="synthetic_test_only.fulfilled_promise_restart.v1",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_fulfilled_promise_restart_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned external evidence",
            idempotency_key="test:fulfilled-promise-restart-evidence",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="synthetic_test_only fulfilled Promise lineage after restart",
        context_evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        committed_at=now,
    )
    fulfilled = tracker.fulfill_promise(
        promise_id=promise.promise_id,
        fulfilment_note="synthetic_test_only fulfilled with pinned evidence after restart",
        fulfilled_at=now + timedelta(seconds=2),
    )
    assert fulfilled.revision == 2

    # Reopen the durable World and rebuild AI-Self admission from persisted history.
    reopened_store = SQLiteWorldStore(db)
    restarted = AISelfMindTracker(store=reopened_store, user_subject_id="user_1")
    current_payload = reopened_store.get_payload(promise.promise_id)
    admission = restarted.source_admission
    assert current_payload["revision"] == 2
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is True
    assert {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    } >= {
        (promise.promise_id, 1),
        (evidence.object_id, 1),
    }

    # The restart path must not let fulfilled self-lineage revive excluded history.
    admission._excluded = frozenset(
        {*admission._excluded, (promise.promise_id, promise.revision)}
    )
    admission._claim_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False

    # Nor may the persisted EvidenceSet closure launder an excluded external source.
    admission._excluded = frozenset({(source.object_id, source.revision)})
    admission._claim_exclusion_cache.clear()
    admission._evidence_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False


def test_cancelled_promise_self_lineage_admission_survives_restart(tmp_path):
    now = datetime.now(timezone.utc)
    db = tmp_path / "synthetic-cancelled-promise-lineage-restart.sqlite"
    store = SQLiteWorldStore(db)
    source = Observation(
        object_id="obs_synthetic_cancelled_promise_restart_source",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:cancelled_promise_restart",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only external source for cancelled Promise restart",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_cancelled_promise_restart_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic external source for cancelled Promise restart",
            idempotency_key="test:cancelled-promise-restart-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset_synthetic_cancelled_promise_restart",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="synthetic_test_only:cancelled_promise_restart",
        purpose="Synthetic external provenance for cancelled Promise restart",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=now,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="synthetic_test_only.cancelled_promise_restart.v1",
        metadata={"synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_cancelled_promise_restart_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned external evidence",
            idempotency_key="test:cancelled-promise-restart-evidence",
            source_class=SourceClass.USER,
        ),
    )
    tracker = AISelfMindTracker(store=store, user_subject_id="user_1")
    promise = tracker.record_promise(
        description="synthetic_test_only cancelled Promise lineage after restart",
        context_evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        committed_at=now,
    )
    cancelled = tracker.cancel_promise(
        promise_id=promise.promise_id,
        cancellation_reason="synthetic_test_only cancelled with pinned evidence after restart",
        cancelled_at=now + timedelta(seconds=2),
    )
    assert cancelled.revision == 2

    # Reopen the durable World and rebuild AI-Self admission from persisted history.
    reopened_store = SQLiteWorldStore(db)
    restarted = AISelfMindTracker(store=reopened_store, user_subject_id="user_1")
    current_payload = reopened_store.get_payload(promise.promise_id)
    admission = restarted.source_admission
    assert current_payload["revision"] == 2
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is True
    assert {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    } >= {
        (promise.promise_id, 1),
        (evidence.object_id, 1),
    }

    # The restart path must not let cancelled self-lineage revive excluded history.
    admission._excluded = frozenset(
        {*admission._excluded, (promise.promise_id, promise.revision)}
    )
    admission._claim_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False

    # Nor may the persisted EvidenceSet closure launder an excluded external source.
    admission._excluded = frozenset({(source.object_id, source.revision)})
    admission._claim_exclusion_cache.clear()
    admission._evidence_exclusion_cache.clear()
    assert admission.is_admitted(
        promise.promise_id,
        ObjectType.CLAIM.value,
        current_payload,
    ) is False

@pytest.mark.parametrize(
    ("transition", "terminal_status", "operation_name"),
    [
        ("fulfill", PromiseStatus.FULFILLED, "ai_self.fulfill_promise"),
        ("cancel", PromiseStatus.CANCELLED, "ai_self.cancel_promise"),
    ],
)
def test_promise_transition_cas_failure_recovers_and_retries_same_tracker(
    tmp_path,
    monkeypatch,
    transition,
    terminal_status,
    operation_name,
):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    store = SQLiteWorldStore(tmp_path / f"promise-transition-cas-{transition}.sqlite")
    tracker = AISelfMindTracker(store=store)
    event_at = datetime.now(timezone.utc)
    promise = tracker.record_promise(
        description=f"synthetic_test_only {transition} transition CAS recovery",
        committed_at=event_at,
    )
    original_commit = store.commit
    peer_id = f"obs_synthetic_promise_{transition}_cas_peer"
    peer_at = event_at + timedelta(minutes=1)
    injected = False

    peer = Observation(
        object_id=peer_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(peer_at),
        learned_at=peer_at,
        recorded_at=peer_at,
        created_by="synthetic_test_only_promise_transition_cas",
        source_kind="synthetic_test_only",
        modality="text",
        value=f"synthetic_test_only peer write before {transition} CAS",
    )

    def commit_with_peer_race(objects, operation):
        nonlocal injected
        if operation.operation_name == operation_name and not injected:
            injected = True
            original_commit(
                [peer],
                OperationRequest(
                    operation_name=f"test.ai_self.{transition}_peer_write",
                    expected_world_revision=store.current_world_revision(),
                    reason="synthetic peer write races Promise transition CAS",
                    idempotency_key=f"test:ai-self:{transition}:peer-cas",
                    source_class=SourceClass.USER,
                ),
            )
        return original_commit(objects, operation)

    monkeypatch.setattr(store, "commit", commit_with_peer_race)
    world_before = store.current_world_revision()
    with pytest.raises(StoreError) as rejected:
        if transition == "fulfill":
            tracker.fulfill_promise(
                promise_id=promise.promise_id,
                fulfilment_note="synthetic_test_only retry after CAS failure",
                fulfilled_at=event_at + timedelta(minutes=2),
            )
        else:
            tracker.cancel_promise(
                promise_id=promise.promise_id,
                cancellation_reason="synthetic_test_only retry after CAS failure",
                cancelled_at=event_at + timedelta(minutes=2),
            )

    assert injected is True
    assert rejected.value.code is ErrorCode.VERSION_CONFLICT
    assert store.current_world_revision() == world_before + 1
    assert store.get_payload(peer_id)["value"] == peer.value
    after_conflict = store.get_payload(promise.promise_id)
    assert after_conflict["revision"] == 1
    assert after_conflict["metadata"]["promise_status"] == PromiseStatus.PROMISED.value
    assert "fulfilled_at" not in after_conflict["metadata"]
    assert "cancelled_at" not in after_conflict["metadata"]
    assert tracker._rapport_snapshot_reconciliation_pending is True

    # A current-state read reconciles the still-PROMISED durable ledger. It must
    # not manufacture a terminal revision from the failed CAS attempt.
    monkeypatch.setattr(store, "commit", original_commit)
    summary = tracker.get_mind_summary()
    assert [item["promise_id"] for item in summary["outstanding_promises"]] == [
        promise.promise_id
    ]
    assert tracker._rapport_snapshot_reconciliation_pending is False
    assert store.get_payload(promise.promise_id)["revision"] == 1

    if transition == "fulfill":
        receipt = tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note="synthetic_test_only retry after CAS failure",
            fulfilled_at=event_at + timedelta(minutes=2),
        )
    else:
        receipt = tracker.cancel_promise(
            promise_id=promise.promise_id,
            cancellation_reason="synthetic_test_only retry after CAS failure",
            cancelled_at=event_at + timedelta(minutes=2),
        )

    persisted = store.get_payload(promise.promise_id)
    assert receipt.revision == 2
    assert receipt.status is terminal_status
    assert persisted["revision"] == 2
    assert persisted["metadata"]["promise_status"] == terminal_status.value
    assert store.get_payload(peer_id)["value"] == peer.value
    assert len(
        [
            item for item in store.list_payloads(
                object_type=ObjectType.OBSERVATION,
                subject_id="user_1",
            )
            if item.get("object_id") == peer_id
        ]
    ) == 1

