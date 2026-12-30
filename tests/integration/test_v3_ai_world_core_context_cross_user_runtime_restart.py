"""M7 end-to-end regression for model-facing AI-world core context isolation after restart."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import (
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 30, 7, 30, tzinfo=timezone.utc)


def _seed_evidence(store, *, owner: str, object_id: str, statement: str) -> Observation:
    at = NOW - timedelta(days=2 if owner == "user_A" else 1)
    observation = Observation(
        object_id=object_id,
        subject_id=owner,
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_test_only:m7_runtime_core_context_restart",
        source_kind="conversation",
        modality="text",
        value=statement,
        metadata={
            "dimension": "dim:user_ai_interaction",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.m7.runtime_core_context.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-scoped evidence for runtime context isolation",
            idempotency_key=f"test:m7:runtime-core-context:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return observation


def _write_core_claim(
    service: AIWorldCognitionService,
    *,
    domain: AIWorldDomain,
    evidence: Observation,
    statement: str,
    scope_key: str,
):
    return service.commit(
        AIWorldClaimRequest(
            domain=domain,
            statement=statement,
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            confidence=0.9,
            scope_key=scope_key,
            tags=("core_context",),
        ),
        learned_at=NOW - timedelta(hours=1),
    )


def _domain_ids(identity: dict, domain: AIWorldDomain) -> set[str]:
    return {
        item["object_id"]
        for item in identity[domain.value]
    }


def test_restarted_fused_runtime_delivers_only_owner_core_context_to_each_model(
    tmp_path,
):
    db = tmp_path / "m7-runtime-core-context-cross-user-restart.sqlite"
    store = SQLiteWorldStore(db)
    evidence_a = _seed_evidence(
        store,
        owner="user_A",
        object_id="obs_m7_runtime_core_user_a",
        statement="[SYNTHETIC] private evidence owned by user A",
    )
    evidence_b = _seed_evidence(
        store,
        owner="user_B",
        object_id="obs_m7_runtime_core_user_b",
        statement="[SYNTHETIC] private evidence owned by user B",
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    writer_a = AIWorldCognitionService(store=store, index=index, user_id="user_A")
    writer_b = AIWorldCognitionService(store=store, index=index, user_id="user_B")

    user_a_understanding = _write_core_claim(
        writer_a,
        domain=AIWorldDomain.USER_UNDERSTANDING,
        evidence=evidence_a,
        statement="[SYNTHETIC] USER_A_PRIVATE_CORE: long-term working preference",
        scope_key="synthetic.user_a.core.preference",
    )
    user_a_relationship = _write_core_claim(
        writer_a,
        domain=AIWorldDomain.RELATIONSHIP,
        evidence=evidence_a,
        statement="[SYNTHETIC] USER_A_PRIVATE_CORE: relationship continuity",
        scope_key="synthetic.user_a.core.relationship",
    )
    user_b_understanding = _write_core_claim(
        writer_b,
        domain=AIWorldDomain.USER_UNDERSTANDING,
        evidence=evidence_b,
        statement="[SYNTHETIC] USER_B_PRIVATE_CORE: long-term working preference",
        scope_key="synthetic.user_b.core.preference",
    )
    user_b_relationship = _write_core_claim(
        writer_b,
        domain=AIWorldDomain.RELATIONSHIP,
        evidence=evidence_b,
        statement="[SYNTHETIC] USER_B_PRIVATE_CORE: relationship continuity",
        scope_key="synthetic.user_b.core.relationship",
    )
    shared_self = _write_core_claim(
        writer_a,
        domain=AIWorldDomain.SELF,
        evidence=evidence_a,
        statement="[SYNTHETIC] SHARED_AI_SELF_CORE: resident identity and capability boundary",
        scope_key="synthetic.shared.self.identity",
    )

    private_a_ids = {
        user_a_understanding.claim.claim_id,
        user_a_relationship.claim.claim_id,
    }
    private_b_ids = {
        user_b_understanding.claim.claim_id,
        user_b_relationship.claim.claim_id,
    }
    shared_self_id = shared_self.claim.claim_id
    assert user_a_understanding.subject_id == "user_A"
    assert user_a_relationship.subject_id == "user_A"
    assert user_b_understanding.subject_id == "user_B"
    assert user_b_relationship.subject_id == "user_B"
    assert shared_self.subject_id == "ai_agent_self"

    # Close the writer objects and cross a durable process boundary.
    del writer_a, writer_b, index, store
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()

    captured: dict[str, dict] = {}
    model_calls: dict[str, int] = {"user_A": 0, "user_B": 0}

    def model_for(owner: str):
        def model(snapshot):
            model_calls[owner] += 1
            assert snapshot.cockpit["task_context"]["topic_state"]["reason"] == (
                "explicit_no_topic_override"
            )
            identity = snapshot.cockpit["ai_identity"]
            assert set(identity) >= {
                AIWorldDomain.USER_UNDERSTANDING.value,
                AIWorldDomain.RELATIONSHIP.value,
                AIWorldDomain.SELF.value,
            }
            captured[owner] = identity
            return ModelDirective(response=f"synthetic runtime context accepted for {owner}")
        return model

    runtime_a = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=model_for("user_A"),
        subject_id="user_A",
    )
    runtime_b = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=model_for("user_B"),
        subject_id="user_B",
    )

    result_a = runtime_a.run_turn(
        session_id="synthetic-m7-user-a-new-session",
        turn_index=1,
        user_input="Start a new synthetic session.",
        current_topic=None,
        occurred_at=NOW,
    )
    result_b = runtime_b.run_turn(
        session_id="synthetic-m7-user-b-new-session",
        turn_index=1,
        user_input="Start a new synthetic session.",
        current_topic=None,
        occurred_at=NOW + timedelta(seconds=1),
    )

    assert model_calls == {"user_A": 1, "user_B": 1}
    assert result_a.runtime.termination_reason == "responded"
    assert result_b.runtime.termination_reason == "responded"
    assert result_a.runtime.response == "synthetic runtime context accepted for user_A"
    assert result_b.runtime.response == "synthetic runtime context accepted for user_B"

    identity_a = captured["user_A"]
    identity_b = captured["user_B"]
    assert _domain_ids(identity_a, AIWorldDomain.USER_UNDERSTANDING) == {
        user_a_understanding.claim.claim_id
    }
    assert _domain_ids(identity_a, AIWorldDomain.RELATIONSHIP) == {
        user_a_relationship.claim.claim_id
    }
    assert _domain_ids(identity_a, AIWorldDomain.SELF) == {shared_self_id}

    assert _domain_ids(identity_b, AIWorldDomain.USER_UNDERSTANDING) == {
        user_b_understanding.claim.claim_id
    }
    assert _domain_ids(identity_b, AIWorldDomain.RELATIONSHIP) == {
        user_b_relationship.claim.claim_id
    }
    assert _domain_ids(identity_b, AIWorldDomain.SELF) == {shared_self_id}

    serialized_a = str(identity_a)
    serialized_b = str(identity_b)
    assert "USER_A_PRIVATE_CORE" in serialized_a
    assert "USER_B_PRIVATE_CORE" not in serialized_a
    assert "USER_B_PRIVATE_CORE" in serialized_b
    assert "USER_A_PRIVATE_CORE" not in serialized_b
    assert "SHARED_AI_SELF_CORE" in serialized_a
    assert "SHARED_AI_SELF_CORE" in serialized_b
