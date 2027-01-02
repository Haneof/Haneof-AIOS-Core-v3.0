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
OLD_VALUE = "智能索引和智能推荐一定要分开。"
NEW_VALUE = "用户已更正：索引与推荐必须明确分层。"


def test_fused_turn_rechecks_world_after_recall_and_rejects_superseded_card(
    tmp_path, monkeypatch
):
    db = tmp_path / "prompt-guard-memory-flow.sqlite"
    store = SQLiteWorldStore(db)
    seeded = ConversationIngestor(store).commit_turn(
        session_id="prompt-guard-seed",
        turn_index=1,
        user_text=OLD_VALUE,
        assistant_text="索引是公共能力，推荐机制调用索引。",
        occurred_at=NOW - timedelta(days=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    original_check = index.check_prompt_card
    raced = {"done": False}
    guard_results = []

    def revise_after_recall(object_id, revision, object_type, **kwargs):
        # Inject a legitimate World revision after recall has selected rev1 but
        # immediately before the actual prompt-time verifier reads the store.
        if object_id == seeded.user_observation_id and not raced["done"]:
            previous = Observation.model_validate(store.get_payload(object_id))
            replacement = previous.model_copy(
                update={
                    "revision": 2,
                    "value": NEW_VALUE,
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
        check = original_check(
            object_id,
            revision,
            object_type,
            **kwargs,
        )
        if object_id == seeded.user_observation_id:
            guard_results.append(
                {
                    "revision": revision,
                    "ok": check.ok,
                    "reason": check.reason,
                }
            )
        return check

    monkeypatch.setattr(index, "check_prompt_card", revise_after_recall)

    def model(snapshot):
        cockpit = snapshot.cockpit
        cards = [
            card
            for card in cockpit["memory_cards"]
            if card["object_id"] == seeded.user_observation_id
        ]
        # The first, unstable bundle rejects revision 1. The stable retry may
        # deliver the same object identity only at its current revision 2.
        assert len(cards) == 1
        assert cards[0]["revision"] == 2
        assert NEW_VALUE in cards[0]["excerpt"]
        # No stale revision-1 text may survive anywhere in the final model context.
        assert OLD_VALUE not in repr(cockpit)
        return ModelDirective(response="已拒绝过期记忆卡，并使用当前 revision 2。")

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
    stale_checks = [
        item for item in guard_results
        if item["revision"] == 1
    ]
    assert stale_checks
    assert any(
        item["ok"] is False and item["reason"] == "superseded_revision"
        for item in stale_checks
    )
    # The stable retry revalidates and accepts revision 2 for the same object_id.
    assert any(
        item["revision"] == 2 and item["ok"] is True and item["reason"] == "ok"
        for item in guard_results
    )
    assert result.runtime.response == "已拒绝过期记忆卡，并使用当前 revision 2。"
    assert store.get_payload(seeded.user_observation_id)["revision"] == 2
    assert store.get_payload(seeded.user_observation_id)["value"] == NEW_VALUE
