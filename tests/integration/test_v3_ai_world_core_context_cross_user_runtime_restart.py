"""M7: restarted model runtimes consume only their own local AI Self calibration."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)


def _build_private_account(tmp_path, owner: str):
    db = tmp_path / f"runtime-{owner}-private-world.sqlite"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id=f"obs_m7_runtime_private_{owner}",
        subject_id=owner,
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="synthetic_test_only:m7_runtime_private_world",
        source_kind="conversation",
        modality="text",
        value=f"[SYNTHETIC] private runtime evidence for {owner}",
        metadata={"dimension": "dim:user_ai_interaction", "synthetic_test_only": True},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.m7.runtime_private_world.seed",
            expected_world_revision=0,
            reason="seed one synthetic account's local runtime World",
            idempotency_key=f"m7-runtime-private-world:{owner}",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    cognition = AIWorldCognitionService(store=store, index=index, user_id=owner)
    self_receipt = cognition.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement=f"[SYNTHETIC] {owner} private runtime Self calibration marker",
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            confidence=0.9,
            scope_key=f"synthetic.runtime.private_self.{owner}",
            tags=("core_context",),
        ),
        learned_at=NOW,
    )
    return db, self_receipt.claim.claim_id


def _identity_ids(identity: dict, domain: AIWorldDomain) -> set[str]:
    return {item["object_id"] for item in identity[domain.value]}


def test_restarted_fused_runtimes_deliver_only_account_local_ai_self(tmp_path):
    db_a, claim_a = _build_private_account(tmp_path, "user_A")
    db_b, claim_b = _build_private_account(tmp_path, "user_B")
    assert db_a != db_b

    del db_a, db_b
    # The new runtimes reopen independent durable Worlds after the writer process ends.
    path_a = tmp_path / "runtime-user_A-private-world.sqlite"
    path_b = tmp_path / "runtime-user_B-private-world.sqlite"
    store_a = SQLiteWorldStore(path_a)
    store_b = SQLiteWorldStore(path_b)
    index_a = WorldSearchIndex(path_a, store=store_a)
    index_b = WorldSearchIndex(path_b, store=store_b)
    index_a.rebuild()
    index_b.rebuild()

    captured: dict[str, dict] = {}
    calls = {"user_A": 0, "user_B": 0}

    def model_for(owner: str):
        def model(snapshot):
            calls[owner] += 1
            identity = snapshot.cockpit["ai_identity"]
            assert AIWorldDomain.SELF.value in identity
            captured[owner] = identity
            return ModelDirective(response=f"synthetic private response for {owner}")
        return model

    runtime_a = FusedTurnRuntime(
        store=store_a,
        index=index_a,
        model_handler=model_for("user_A"),
        subject_id="user_A",
    )
    runtime_b = FusedTurnRuntime(
        store=store_b,
        index=index_b,
        model_handler=model_for("user_B"),
        subject_id="user_B",
    )
    result_a = runtime_a.run_turn(
        session_id="synthetic-m7-local-user-a",
        turn_index=1,
        user_input="Start a private synthetic session.",
        current_topic=None,
        occurred_at=NOW,
    )
    result_b = runtime_b.run_turn(
        session_id="synthetic-m7-local-user-b",
        turn_index=1,
        user_input="Start a private synthetic session.",
        current_topic=None,
        occurred_at=NOW + timedelta(seconds=1),
    )

    assert calls == {"user_A": 1, "user_B": 1}
    assert result_a.runtime.termination_reason == "responded"
    assert result_b.runtime.termination_reason == "responded"
    assert result_a.runtime.response == "synthetic private response for user_A"
    assert result_b.runtime.response == "synthetic private response for user_B"
    assert _identity_ids(captured["user_A"], AIWorldDomain.SELF) == {claim_a}
    assert _identity_ids(captured["user_B"], AIWorldDomain.SELF) == {claim_b}
    assert "[SYNTHETIC] user_A private runtime Self calibration marker" in str(
        captured["user_A"]
    )
    assert "[SYNTHETIC] user_B private runtime Self calibration marker" not in str(
        captured["user_A"]
    )
    assert "[SYNTHETIC] user_B private runtime Self calibration marker" in str(
        captured["user_B"]
    )
    assert "[SYNTHETIC] user_A private runtime Self calibration marker" not in str(
        captured["user_B"]
    )
