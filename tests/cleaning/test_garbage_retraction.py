"""端到端验证：固定二次审核证据授权 Claim retract，原始 Observation 永久保留。"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from aios_core.cleaning import GarbageRetractionService, current_claim_ref  # noqa: E402
from aios_core.contracts.enums import SourceClass  # noqa: E402
from aios_core.contracts.refs import ObjectRef  # noqa: E402
from aios_core.ingest.reality import RealityIngestService
from aios_core.ingest.reality import RealityRecord
from aios_core.ingest.reality import SourceAdapterSpec  # noqa: E402
from aios_core.query.search import WorldSearchIndex  # noqa: E402
from aios_core.storage.sqlite_store import SQLiteWorldStore  # noqa: E402
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService  # noqa: E402

SUBJECT = "user_1"
WHEN = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)
CHANGED = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def _fresh(tmp_path: Path) -> tuple[SQLiteWorldStore, WorldSearchIndex]:
    db = tmp_path / "cleaning-confirmation.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _ingest_record(
    store: SQLiteWorldStore,
    index: WorldSearchIndex,
    value: str,
    *,
    external_id: str = "rec_garbage_1",
    subject_id: str = SUBJECT,
) -> ObjectRef:
    svc = RealityIngestService(store=store, index=index, subject_id=subject_id)
    spec = SourceAdapterSpec(
        adapter_id="test.note.v1",
        source_kind="note",
        dimension="dim:note",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    rec = RealityRecord(
        external_record_id=external_id,
        occurred_at=WHEN,
        received_at=WHEN,
        value=value,
        source_locator=f"adapter://test.note.v1/{external_id}",
    )
    receipt = svc.ingest_record(spec, rec)
    return ObjectRef(object_id=receipt.observation_id, revision=1)


def _create_claim(
    store: SQLiteWorldStore,
    index: WorldSearchIndex,
    record_ref: ObjectRef,
):
    wb = CognitionWritebackService(store=store, index=index, subject_id=SUBJECT)
    payload = store.get_payload(record_ref.object_id, revision=record_ref.revision)
    return wb.commit_claim(
        ClaimWriteRequest(
            content=f"已从记录抽取认知：{str(payload['value'])[:30]}",
            evidence_refs=(record_ref,),
            confidence=1.0,
            dimension="dim:note",
        ),
        learned_at=WHEN,
    )


def _candidate(store: SQLiteWorldStore, record_ref: ObjectRef) -> dict[str, str]:
    payload = store.get_payload(record_ref.object_id, revision=record_ref.revision)
    metadata = payload.get("metadata") or {}
    return {
        "id": str(metadata["external_record_id"]),
        "source": str(metadata["dimension"]),
        "content": str(payload["value"])[:60],
        "first_reason": "独立首遍复核测试理由",
    }


def _confirmation(
    rs: GarbageRetractionService,
    store: SQLiteWorldStore,
    record_ref: ObjectRef,
    claim_ref: ObjectRef,
    *,
    reason: str = "第二遍独立复核确认：该记录为纯噪声",
) -> ObjectRef:
    candidate = _candidate(store, record_ref)
    decisions = [{"id": candidate["id"], "action": "confirm", "reason": reason}]
    return rs.record_confirmation(
        candidate_id=candidate["id"],
        candidates=[candidate],
        decisions=decisions,
        record_ref=record_ref,
        claim_ref=claim_ref,
        changed_at=CHANGED,
    )


def test_confirmed_garbage_is_retracted_and_observation_is_preserved(tmp_path):
    store, index = _fresh(tmp_path)
    record_ref = _ingest_record(store, index, "这是一条商城广告推送，无长期价值")
    claim = _create_claim(store, index, record_ref)
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    confirmation_ref = _confirmation(rs, store, record_ref, claim_ref)

    receipt = rs.retract(
        claim_ref=claim_ref,
        record_ref=record_ref,
        confirmation_ref=confirmation_ref,
        changed_at=CHANGED,
    )
    assert receipt.mode == "retract"
    assert receipt.new_revision == 2
    assert store.get_payload(claim.claim_id)["status"] == "retracted"
    assert store.get_payload(record_ref.object_id, revision=1) is not None
    assert store.get_payload(record_ref.object_id) is not None
    assert current_claim_ref(store, claim.claim_id).revision == 2


def test_retraction_without_persisted_second_pass_confirmation_is_rejected(tmp_path):
    store, index = _fresh(tmp_path)
    record_ref = _ingest_record(store, index, "未经二次审核，不得撤回")
    claim = _create_claim(store, index, record_ref)
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    before = store.current_world_revision()

    with pytest.raises(TypeError):
        rs.retract(
            claim_ref=claim_ref,
            record_ref=record_ref,
            reason="不能用自由文本授权",
            changed_at=CHANGED,
        )
    assert store.current_world_revision() == before
    assert store.get_payload(claim.claim_id)["status"] != "retracted"
    assert store.get_payload(record_ref.object_id) is not None


def test_confirmation_cannot_be_replayed_for_another_observation(tmp_path):
    store, index = _fresh(tmp_path)
    record_ref = _ingest_record(store, index, "第一条候选")
    other_ref = _ingest_record(
        store, index, "第二条不同候选", external_id="rec_other_candidate"
    )
    claim = _create_claim(store, index, record_ref)
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    confirmation_ref = _confirmation(rs, store, record_ref, claim_ref)

    with pytest.raises(ValueError, match="does not bind this exact Observation"):
        rs.retract(
            claim_ref=claim_ref,
            record_ref=other_ref,
            confirmation_ref=confirmation_ref,
            changed_at=CHANGED,
        )
    assert store.get_payload(claim.claim_id)["status"] != "retracted"
    assert store.get_payload(record_ref.object_id) is not None
    assert store.get_payload(other_ref.object_id) is not None


def test_confirmation_cannot_cross_subject_scope(tmp_path):
    store, index = _fresh(tmp_path)
    local_ref = _ingest_record(
        store, index, "同 subject 的 Claim 证据", external_id="rec_local_subject"
    )
    foreign_ref = _ingest_record(
        store,
        index,
        "另一 subject 的记录",
        external_id="rec_foreign_subject",
        subject_id="user_2",
    )
    claim = _create_claim(store, index, local_ref)
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    candidate = _candidate(store, foreign_ref)
    decisions = [{"id": candidate["id"], "action": "confirm", "reason": "确认"}]

    with pytest.raises(ValueError, match="record_ref crosses runtime subject scope"):
        rs.record_confirmation(
            candidate_id=candidate["id"],
            candidates=[candidate],
            decisions=decisions,
            record_ref=foreign_ref,
            claim_ref=claim_ref,
            changed_at=CHANGED,
        )
    assert store.get_payload(claim.claim_id)["status"] != "retracted"
    assert store.get_payload(local_ref.object_id) is not None
    assert store.get_payload(foreign_ref.object_id) is not None


def test_stale_claim_revision_cannot_use_old_confirmation(tmp_path):
    store, index = _fresh(tmp_path)
    record_ref = _ingest_record(store, index, "待撤回的广告")
    claim = _create_claim(store, index, record_ref)
    old_claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    confirmation_ref = _confirmation(rs, store, record_ref, old_claim_ref)

    receipt = rs.retract(
        claim_ref=old_claim_ref,
        record_ref=record_ref,
        confirmation_ref=confirmation_ref,
        changed_at=CHANGED,
    )
    assert receipt.new_revision == 2
    with pytest.raises(ValueError, match="no longer the current Claim revision"):
        rs.retract(
            claim_ref=old_claim_ref,
            record_ref=record_ref,
            confirmation_ref=confirmation_ref,
            changed_at=datetime(2026, 10, 30, 13, 0, tzinfo=timezone.utc),
        )
    assert store.get_payload(record_ref.object_id) is not None


def test_confirmation_requires_current_pinned_claim_and_record_refs(tmp_path):
    store, index = _fresh(tmp_path)
    record_ref = _ingest_record(store, index, "版本绑定")
    claim = _create_claim(store, index, record_ref)
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)
    rs = GarbageRetractionService(store=store, index=index, subject_id=SUBJECT)
    candidate = _candidate(store, record_ref)
    decisions = [{"id": candidate["id"], "action": "confirm", "reason": "确认"}]

    with pytest.raises(ValueError, match="record_ref must pin an exact revision"):
        rs.record_confirmation(
            candidate_id=candidate["id"],
            candidates=[candidate],
            decisions=decisions,
            record_ref=ObjectRef(object_id=record_ref.object_id, revision=None),
            claim_ref=claim_ref,
            changed_at=CHANGED,
        )
    with pytest.raises(ValueError, match="claim_ref must pin an exact revision"):
        rs.record_confirmation(
            candidate_id=candidate["id"],
            candidates=[candidate],
            decisions=decisions,
            record_ref=record_ref,
            claim_ref=ObjectRef(object_id=claim_ref.object_id, revision=None),
            changed_at=CHANGED,
        )
    assert store.get_payload(claim.claim_id)["status"] != "retracted"
