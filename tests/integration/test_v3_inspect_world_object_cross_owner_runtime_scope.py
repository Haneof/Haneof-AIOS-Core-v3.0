"""M6: direct inspect_world_object capability cannot read another owner's private World."""

from datetime import datetime, timedelta, timezone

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
NOW = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
FOREIGN_SENTINEL = "FOREIGN_OWNER_PRIVATE_SENTINEL_M6_7b36d9"


def _commit_observation(store, *, object_id: str, owner: str, value: str) -> None:
    occurred_at = NOW - timedelta(days=1)
    observation = Observation(
        object_id=object_id,
        subject_id=owner,
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="synthetic_test_only:m6_inspect_cross_owner",
        source_kind="conversation",
        modality="text",
        value=value,
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.m6.inspect_cross_owner.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-scoped World inspection targets",
            idempotency_key=f"test:m6:inspect-cross-owner:{object_id}",
            source_class=SourceClass.USER,
        ),
    )


def test_inspect_world_object_rejects_foreign_owner_through_actual_runtime_capability(
    tmp_path,
):
    db = tmp_path / "inspect-world-object-cross-owner.sqlite"
    store = SQLiteWorldStore(db)
    own_id = "obs_m6_inspect_owner_a"
    foreign_id = "obs_m6_inspect_owner_b"
    _commit_observation(
        store,
        object_id=own_id,
        owner="user_A",
        value="SYNTHETIC_OWNER_A_PRIVATE: user A's own memory is readable.",
    )
    _commit_observation(
        store,
        object_id=foreign_id,
        owner="user_B",
        value=FOREIGN_SENTINEL,
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    before = {
        object_id: store.get_payload(object_id, revision=1)
        for object_id in (own_id, foreign_id)
    }
    world_revision_before = store.current_world_revision()
    captured = []

    def model(snapshot):
        captured.append(snapshot)
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": own_id, "revision": 1},
                    ),
                )
            )
        if len(history) == 1:
            assert history[0].ok is True
            assert history[0].data["object_id"] == own_id
            assert history[0].data["revision"] == 1
            assert history[0].data["subject_id"] == "user_A"
            assert "SYNTHETIC_OWNER_A_PRIVATE" in history[0].data["value"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": foreign_id, "revision": 1},
                    ),
                )
            )
        assert len(history) == 2
        assert history[1].name == "inspect_world_object"
        assert history[1].ok is False
        assert history[1].data is None
        return ModelDirective(response="foreign World inspection was denied")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_A",
    )
    result = runtime.run_turn(
        session_id="synthetic-m6-inspect-cross-owner",
        turn_index=1,
        user_input="Inspect my own note, then verify a separate owner's note stays private.",
        current_topic=None,
        occurred_at=NOW,
    )

    assert len(captured) == 3
    assert result.runtime.termination_reason == "responded"
    assert result.runtime.response == "foreign World inspection was denied"
    assert [item.name for item in result.runtime.capability_history] == [
        "inspect_world_object",
        "inspect_world_object",
    ]
    own_result, foreign_result = result.runtime.capability_history
    assert own_result.ok is True
    assert runtime.foreign_owner_inspection_attempt_count == 1
    assert runtime.foreign_owner_inspection_audit == (
        {"capability": "inspect_world_object", "outcome": "denied_foreign_owner"},
    )
    assert own_result.data["object_id"] == own_id
    assert own_result.data["revision"] == 1
    assert own_result.data["subject_id"] == "user_A"
    assert foreign_result.ok is False
    assert foreign_result.data is None

    # The foreign payload is neither returned to the model nor embedded in its
    # cockpit/history. The denial must not echo the private text itself.
    for snapshot in captured:
        assert FOREIGN_SENTINEL not in str(snapshot.cockpit)
        assert FOREIGN_SENTINEL not in str(snapshot.capability_history)
    assert FOREIGN_SENTINEL not in str(result.runtime.capability_history)
    assert FOREIGN_SENTINEL not in str(foreign_result.error_message or "")

    # Direct READ capability calls do not revise either target object.
    assert store.get_payload(own_id, revision=1) == before[own_id]
    assert store.get_payload(foreign_id, revision=1) == before[foreign_id]
    assert store.current_world_revision() >= world_revision_before
