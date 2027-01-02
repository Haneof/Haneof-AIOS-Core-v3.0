"""M7 regression: typed User Understanding reads must not hide counter-evidence storage failures."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import ErrorCode, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)


def test_current_user_understanding_propagates_counter_evidence_storage_failure(tmp_path, monkeypatch):
    db = tmp_path / "counter-evidence-read-integrity.sqlite"
    store = SQLiteWorldStore(db)
    supporting = Observation(
        object_id="obs_counter_read_integrity_support_001",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="synthetic_m7_counter_read_integrity",
        source_kind="conversation",
        modality="text",
        value="[SYNTHETIC] user asks for clear, evidence-backed explanations",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    counter = Observation(
        object_id="obs_counter_read_integrity_counter_001",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW + timedelta(minutes=1)),
        learned_at=NOW + timedelta(minutes=1),
        recorded_at=NOW + timedelta(minutes=1),
        created_by="synthetic_m7_counter_read_integrity",
        source_kind="conversation",
        modality="text",
        value="[SYNTHETIC] user sometimes explicitly asks for concise answers",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [supporting, counter],
        OperationRequest(
            operation_name="test.m7_counter_read_integrity.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic support and counter observations",
            idempotency_key="m7-counter-read-integrity-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = AIWorldCognitionService(store=store, index=index)
    committed = service.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="[SYNTHETIC] User's response-length preference depends on the task.",
            evidence_refs=(ObjectRef(object_id=supporting.object_id, revision=1),),
            counter_evidence_refs=(ObjectRef(object_id=counter.object_id, revision=1),),
            confidence=0.71,
            scope_key="synthetic.response_length_preference",
        ),
        learned_at=NOW + timedelta(minutes=2),
    )
    claim_id = committed.claim.claim_id
    claim_payload = store.get_payload(claim_id, revision=1)
    counter_set_ref = claim_payload["counter_evidence_set_refs"][0]
    counter_set_id = counter_set_ref["object_id"]
    counter_set_revision = counter_set_ref["revision"]
    world_revision_before_reads = store.current_world_revision()

    # Normal read proves that the durable pinned closure contains the exact
    # negative-evidence Observation before failure injection.
    normal = service.current(
        domains=[AIWorldDomain.USER_UNDERSTANDING],
        scope_key="synthetic.response_length_preference",
    )
    assert len(normal) == 1
    assert normal[0].counter_evidence_summary["counter_refs"] == [
        {"object_id": counter.object_id, "revision": 1}
    ]

    original_get_payload = store.get_payload

    def fail_only_counter_set(object_id, *args, **kwargs):
        revision = kwargs.get("revision")
        if object_id == counter_set_id and (
            revision is None or revision == counter_set_revision
        ):
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic counter EvidenceSet read failure",
                context={"synthetic_test_only": True},
            )
        return original_get_payload(object_id, *args, **kwargs)

    monkeypatch.setattr(store, "get_payload", fail_only_counter_set)
    with pytest.raises(StoreError) as raised:
        service.current(
            domains=[AIWorldDomain.USER_UNDERSTANDING],
            scope_key="synthetic.response_length_preference",
        )
    assert raised.value.code is ErrorCode.STORAGE_FAILURE
    assert store.current_world_revision() == world_revision_before_reads
