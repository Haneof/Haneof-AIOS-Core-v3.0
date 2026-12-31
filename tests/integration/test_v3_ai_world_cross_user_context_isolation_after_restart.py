"""M7: AI Self calibration is local to one account and fails closed on legacy sharing."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc)


def _account_world(tmp_path, owner: str):
    db = tmp_path / f"{owner}-private-world.sqlite"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id=f"obs_m7_local_self_{owner}",
        subject_id=owner,
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="synthetic_test_only:m7_account_local_self",
        source_kind="conversation",
        modality="text",
        value=f"[SYNTHETIC] private evidence for {owner}",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.m7.account_local_self.seed",
            expected_world_revision=0,
            reason="seed one synthetic account in its own local World",
            idempotency_key=f"m7-account-local-self:{owner}",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = AIWorldCognitionService(store=store, index=index, user_id=owner)
    return db, store, index, service, evidence


def _write_self(service, evidence, owner: str):
    return service.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement=f"[SYNTHETIC] private AI Self calibration for {owner}",
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            confidence=0.9,
            scope_key=f"synthetic.local_self.{owner}",
            tags=("core_context",),
        ),
        learned_at=NOW,
    )


def test_ai_self_calibration_is_account_local_after_independent_world_restarts(tmp_path):
    db_a, store_a, index_a, service_a, evidence_a = _account_world(tmp_path, "user_A")
    db_b, store_b, index_b, service_b, evidence_b = _account_world(tmp_path, "user_B")
    assert db_a != db_b

    claim_a = _write_self(service_a, evidence_a, "user_A")
    claim_b = _write_self(service_b, evidence_b, "user_B")
    payload_a = store_a.get_payload(claim_a.claim.claim_id, revision=1)
    payload_b = store_b.get_payload(claim_b.claim.claim_id, revision=1)
    assert payload_a["subject_id"] == payload_b["subject_id"] == "ai_agent_self"
    assert payload_a["metadata"]["ai_self_owner_id"] == "user_A"
    assert payload_b["metadata"]["ai_self_owner_id"] == "user_B"

    # A foreign account pointed at the same local file cannot read the Self Claim.
    foreign_reader = AIWorldCognitionService(
        store=store_a,
        index=index_a,
        user_id="user_B",
    )
    assert foreign_reader.current(domains=(AIWorldDomain.SELF,)) == ()
    assert [item.object_id for item in service_a.current(domains=(AIWorldDomain.SELF,))] == [
        claim_a.claim.claim_id
    ]
    assert [item.object_id for item in service_b.current(domains=(AIWorldDomain.SELF,))] == [
        claim_b.claim.claim_id
    ]

    # Simulate a historical shared Claim from before the owner tag existed.
    legacy_writer = CognitionWritebackService(
        store=store_a,
        index=index_a,
        subject_id="ai_agent_self",
        evidence_subject_ids=("user_A", "ai_agent_self"),
        evidence_policy=service_a.evidence_policy,
    )
    legacy = legacy_writer.commit_claim(
        ClaimWriteRequest(
            content="[SYNTHETIC] historical untagged shared AI Self claim",
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
            confidence=0.7,
            dimension="dim:ai_self",
            metadata={
                "ai_world": True,
                "ai_domain": AIWorldDomain.SELF.value,
                "scope_key": "synthetic.legacy.shared.self",
            },
        ),
        learned_at=NOW - timedelta(hours=1),
    )
    current_a = service_a.current(domains=(AIWorldDomain.SELF,))
    assert {item.object_id for item in current_a} == {claim_a.claim.claim_id}
    assert legacy.claim_id not in {item.object_id for item in current_a}
    assert store_a.get_payload(legacy.claim_id, revision=1)["metadata"].get(
        "ai_self_owner_id"
    ) is None

    with pytest.raises(ValueError, match="owner"):
        service_a.revise(
            target_ref=ObjectRef(object_id=legacy.claim_id, revision=1),
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
            replacement_statement="[SYNTHETIC] should not revise legacy shared claim",
            reason="legacy unowned AI Self is audit-only",
            changed_at=NOW + timedelta(seconds=1),
        )
    with pytest.raises(ValueError, match="owner"):
        service_a.retract(
            target_ref=ObjectRef(object_id=legacy.claim_id, revision=1),
            evidence_refs=(ObjectRef(object_id=evidence_a.object_id, revision=1),),
            reason="legacy unowned AI Self is audit-only",
            changed_at=NOW + timedelta(seconds=2),
        )

    # Each account owns an independent World; their revision counters are
    # intentionally not required to match.
    world_revision_a_before_restart = store_a.current_world_revision()
    world_revision_b_before_restart = store_b.current_world_revision()

    del foreign_reader, service_a, service_b, index_a, index_b, store_a, store_b
    reopened_a = SQLiteWorldStore(db_a)
    reopened_b = SQLiteWorldStore(db_b)
    reopened_index_a = WorldSearchIndex(db_a, store=reopened_a)
    reopened_index_b = WorldSearchIndex(db_b, store=reopened_b)
    reopened_index_a.rebuild()
    reopened_index_b.rebuild()
    reader_a = AIWorldCognitionService(
        store=reopened_a,
        index=reopened_index_a,
        user_id="user_A",
    )
    reader_b = AIWorldCognitionService(
        store=reopened_b,
        index=reopened_index_b,
        user_id="user_B",
    )
    assert [item.object_id for item in reader_a.current(domains=(AIWorldDomain.SELF,))] == [
        claim_a.claim.claim_id
    ]
    assert [item.object_id for item in reader_b.current(domains=(AIWorldDomain.SELF,))] == [
        claim_b.claim.claim_id
    ]
    assert reopened_a.current_world_revision() == world_revision_a_before_restart
    assert reopened_b.current_world_revision() == world_revision_b_before_restart
