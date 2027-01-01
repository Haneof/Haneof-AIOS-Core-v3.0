"""End-to-end proof that prompt-time World validation rejects a stale recall card."""

from datetime import timedelta

from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = __import__("datetime").datetime(2026, 12, 20, 12, 0, tzinfo=__import__("datetime").timezone.utc)


def test_fused_turn_rechecks_world_after_recall_and_rejects_superseded_card(
    tmp_path, monkeypatch
):
    db = tmp_path / "prompt-guard-memory-flow.sqlite"
    store = SQLiteWorldStore(db)
    seeded = ConversationIngestor(store).commit_turn(
        session_id="prompt-guard-seed",
        turn_index=1,
        user_text="智能索引和智能推荐一定要分开。",
        assistant_text="索引是公共能力，推荐机制调用索引。",
        occurred_at=NOW - timedelta(days=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    original_check = index.check_prompt_card
    raced = {"done": False}

    def revise_after_recall(object_id, revision, object_type, **kwargs):
        # Inject a legitimate World revision after recall has selected rev1 but
        # immediately before the actual prompt-time verifier reads the store.
        if object_id == seeded.user_observation_id and not raced["done"]:
            previous = Observation.model_validate(store.get_payload(object_id))
            replacement = previous.model_copy(
                update={
                    "revision": 2,
                    "value": "用户已更正：索引与推荐必须明确分层。",
                    "learned_at": NOW - timedelta(hours=1),
                    "recorded_at": NOW,
                }
            )
            store.commit(
                [replacement],
                OperationRequest(
                    operation_name="test.prompt_guard.concurrent_revision",
                    expected_world_revision=store.current_world_revision(),
                    reason="simulate a source correction between recall and prompting",
                    idempotency_key="prompt-guard-race-revision-2",
                    source_class=SourceClass.USER,
                ),
            )
            raced["done"] = True
        return original_check(
            object_id,
            revision,
            object_type,
            **kwargs,
        )

    monkeypatch.setattr(index, "check_prompt_card", revise_after_recall)

    def model(snapshot):
        cards = snapshot.cockpit["memory_cards"]
        assert seeded.user_observation_id not in {card["object_id"] for card in cards}
        rejected = [
            item
            for item in snapshot.cockpit["guard_rejections"]
            if item["object_id"] == seeded.user_observation_id
        ]
        assert rejected
        assert rejected[0]["revision"] == 1
        assert rejected[0]["reason"] == "superseded_revision"
        return ModelDirective(response="已拒绝过期记忆卡，继续使用当前 World 状态。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    result = runtime.run_turn(
        session_id="prompt-guard-current",
        turn_index=1,
        user_input="继续这个方案",
        current_topic="智能索引",
        occurred_at=NOW,
    )

    assert raced["done"] is True
    assert result.runtime.response == "已拒绝过期记忆卡，继续使用当前 World 状态。"
    assert store.get_payload(seeded.user_observation_id)["revision"] == 2
    assert store.get_payload(seeded.user_observation_id)["value"] == (
        "用户已更正：索引与推荐必须明确分层。"
    )
