"""M6: direct inspection respects per-user ownership inside the shared AI-self World."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


UTC = timezone.utc
NOW = datetime(2026, 12, 30, 9, 30, tzinfo=UTC)
RAPPORT_DIMENSION = "dim:ai_rapport_depth"
PRIVATE_A_SENTINEL = "AI_SELF_RAPPORT_PRIVATE_A_SENTINEL"
PRIVATE_B_SENTINEL = "AI_SELF_RAPPORT_PRIVATE_B_SENTINEL"


def _seed_owner_scoped_rapport_observation(
    store: SQLiteWorldStore,
    *,
    object_id: str,
    owner: str,
    value: str,
) -> None:
    observed_at = NOW - timedelta(days=2)
    source = Observation(
        object_id=object_id,
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(observed_at),
        learned_at=observed_at,
        recorded_at=observed_at,
        created_by="synthetic_test_only:m6_ai_self_owner_scoped_rapport_read",
        source_kind="conversation",
        modality="text",
        value=value,
        metadata={
            "dimension": RAPPORT_DIMENSION,
            "ai_self_owner_id": owner,
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.m6.ai_self_rapport_owner_scoped_read.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic per-user AI Rapport evidence in the shared AI-self subject",
            idempotency_key=f"test:m6:ai-self-rapport:{object_id}",
            source_class=SourceClass.AI_COGNITION,
        ),
    )


def _run_owner_inspections(
    *,
    store: SQLiteWorldStore,
    index: WorldSearchIndex,
    owner: str,
    own_object_id: str,
    foreign_object_id: str,
    own_sentinel: str,
    foreign_sentinel: str,
    session_id: str,
):
    captured = []

    def model(snapshot):
        captured.append(snapshot)
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": own_object_id, "revision": 1},
                    ),
                )
            )
        if len(history) == 1:
            assert history[0].ok is True
            assert history[0].data["object_id"] == own_object_id
            assert history[0].data["revision"] == 1
            assert history[0].data["subject_id"] == "ai_agent_self"
            assert history[0].data["metadata"]["ai_self_owner_id"] == owner
            assert own_sentinel in history[0].data["value"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": foreign_object_id, "revision": 1},
                    ),
                )
            )
        assert len(history) == 2
        assert history[0].ok is True
        assert history[1].name == "inspect_world_object"
        assert history[1].ok is False
        assert history[1].data is None
        return ModelDirective(response=f"owner-scoped AI Rapport inspection held for {owner}")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id=owner,
    )
    result = runtime.run_turn(
        session_id=session_id,
        turn_index=1,
        user_input="Inspect my AI Rapport evidence and verify another user's remains private.",
        current_topic=None,
        occurred_at=NOW,
    )

    assert len(captured) == 3
    assert result.runtime.termination_reason == "responded"
    assert result.runtime.response == f"owner-scoped AI Rapport inspection held for {owner}"
    own_result, foreign_result = result.runtime.capability_history
    assert own_result.ok is True
    assert own_result.data["object_id"] == own_object_id
    assert own_result.data["revision"] == 1
    assert own_result.data["metadata"]["ai_self_owner_id"] == owner
    assert foreign_result.ok is False
    assert foreign_result.data is None
    assert foreign_sentinel not in str(result.runtime.capability_history)
    assert foreign_sentinel not in str(foreign_result.error_message or "")
    for snapshot in captured:
        assert foreign_sentinel not in str(snapshot.cockpit)
        assert foreign_sentinel not in str(snapshot.capability_history)
    return result, captured


def test_inspect_world_object_enforces_ai_self_rapport_owner_tag_symmetrically(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "ai-self-rapport-owner-scoped-direct-read.sqlite"
    store = SQLiteWorldStore(db)
    object_a = "obs_m6_ai_self_rapport_owner_a"
    object_b = "obs_m6_ai_self_rapport_owner_b"
    _seed_owner_scoped_rapport_observation(
        store,
        object_id=object_a,
        owner="user_A",
        value=f"{PRIVATE_A_SENTINEL}: synthetic Rapport evidence for A",
    )
    _seed_owner_scoped_rapport_observation(
        store,
        object_id=object_b,
        owner="user_B",
        value=f"{PRIVATE_B_SENTINEL}: synthetic Rapport evidence for B",
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    initial_payloads = {
        object_id: store.get_payload(object_id, revision=1)
        for object_id in (object_a, object_b)
    }
    original_inspect = FusedTurnRuntime._inspect_world_object
    guarded_reads = []

    def assert_direct_inspection_is_read_only(self, object_id, revision=None):
        before = self.store.current_world_revision()
        try:
            return original_inspect(self, object_id, revision=revision)
        finally:
            after = self.store.current_world_revision()
            assert after == before
            guarded_reads.append((object_id, revision, before, after))

    monkeypatch.setattr(
        FusedTurnRuntime,
        "_inspect_world_object",
        assert_direct_inspection_is_read_only,
    )

    _run_owner_inspections(
        store=store,
        index=index,
        owner="user_A",
        own_object_id=object_a,
        foreign_object_id=object_b,
        own_sentinel=PRIVATE_A_SENTINEL,
        foreign_sentinel=PRIVATE_B_SENTINEL,
        session_id="synthetic-m6-ai-self-rapport-owner-a",
    )
    _run_owner_inspections(
        store=store,
        index=index,
        owner="user_B",
        own_object_id=object_b,
        foreign_object_id=object_a,
        own_sentinel=PRIVATE_B_SENTINEL,
        foreign_sentinel=PRIVATE_A_SENTINEL,
        session_id="synthetic-m6-ai-self-rapport-owner-b",
    )

    assert [item[0] for item in guarded_reads] == [
        object_a,
        object_b,
        object_b,
        object_a,
    ]
    assert all(before == after for _object_id, _revision, before, after in guarded_reads)
    for object_id, expected in initial_payloads.items():
        assert store.get_payload(object_id, revision=1) == expected
        assert store.get_payload(object_id)["revision"] == 1
