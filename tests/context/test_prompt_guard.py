"""Deterministic last-mile validation for memory cards before prompt assembly."""

import sqlite3
from datetime import datetime, timedelta, timezone

from aios_core.context.controller import ContextController
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import PromptCardCheck, WorldSearchIndex
from aios_core.recommendation.proactive import MemoryCard, RecommendationBundle
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)


def _observation(object_id: str, revision: int, text: str, learned_at: datetime) -> Observation:
    return Observation(
        object_id=object_id,
        revision=revision,
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test.prompt_guard",
        source_kind="conversation",
        modality="text",
        value=text,
        metadata={"dimension": "dim:user_ai_interaction"},
    )


def _commit(store: SQLiteWorldStore, obj: Observation, key: str) -> None:
    store.commit(
        [obj],
        OperationRequest(
            operation_name="test.prompt_guard.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed prompt guard test evidence",
            idempotency_key=key,
            source_class=SourceClass.USER,
        ),
    )


def _card(object_id: str, revision: int, excerpt: str, object_type: str = "observation") -> MemoryCard:
    return MemoryCard(
        object_id=object_id,
        revision=revision,
        object_type=object_type,
        dimension="dim:user_ai_interaction",
        excerpt=excerpt,
        retrieval_score=100,
    )


def _bundle(cards: list[MemoryCard]) -> RecommendationBundle:
    return RecommendationBundle(
        current_topic="用户偏好",
        topic_gate_open=True,
        world_revision=1,
        index_watermark=1,
        cards=tuple(cards),
        reason="topic_matched_history",
    )


def test_prompt_guard_admits_only_exact_active_subject_revision(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    _commit(
        store,
        _observation("obs_prompt_guard_current", 1, "用户偏好先看结论。", NOW),
        "prompt-guard-current",
    )
    index.rebuild()

    accepted = index.check_prompt_card(
        "obs_prompt_guard_current",
        1,
        "observation",
        expected_subject_id="user_1",
    )
    wrong_type = index.check_prompt_card(
        "obs_prompt_guard_current",
        1,
        "claim",
        expected_subject_id="user_1",
    )
    wrong_subject = index.check_prompt_card(
        "obs_prompt_guard_current",
        1,
        "observation",
        expected_subject_id="another-user",
    )

    assert accepted == PromptCardCheck(ok=True, reason="ok")
    assert wrong_type == PromptCardCheck(ok=False, reason="type_mismatch")
    assert wrong_subject == PromptCardCheck(ok=False, reason="subject_mismatch")


def test_prompt_guard_rejects_superseded_revision_but_preserves_historical_view(tmp_path):
    store = SQLiteWorldStore(tmp_path / "history.db")
    index = WorldSearchIndex(store.db_path, store=store)
    _commit(
        store,
        _observation("obs_prompt_guard_revision", 1, "旧偏好", NOW),
        "prompt-guard-rev1",
    )
    _commit(
        store,
        _observation(
            "obs_prompt_guard_revision",
            2,
            "新偏好",
            NOW + timedelta(hours=1),
        ),
        "prompt-guard-rev2",
    )
    index.rebuild()

    current = index.check_prompt_card(
        "obs_prompt_guard_revision",
        1,
        "observation",
        expected_subject_id="user_1",
    )
    historical = index.check_prompt_card(
        "obs_prompt_guard_revision",
        1,
        "observation",
        expected_subject_id="user_1",
        as_of=NOW + timedelta(minutes=30),
    )

    assert current == PromptCardCheck(ok=False, reason="superseded_revision")
    assert historical == PromptCardCheck(ok=True, reason="ok")


def test_prompt_guard_rejects_invalidated_facts_and_honors_historical_cutoff(tmp_path):
    store = SQLiteWorldStore(tmp_path / "invalidated.db")
    index = WorldSearchIndex(store.db_path, store=store)
    _commit(
        store,
        _observation("obs_prompt_guard_invalidated", 1, "错误偏好", NOW),
        "prompt-guard-invalidated",
    )
    index.rebuild()
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "INSERT INTO search_annotations "
            "(annotation_id, target_object_id, target_object_type, reinterpretation_claim, "
            "is_invalidating, created_at, created_by, dimension) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "ann_prompt_guard_invalidated",
                "obs_prompt_guard_invalidated",
                "observation",
                "该事实已被用户纠正",
                1,
                (NOW + timedelta(minutes=5)).isoformat(),
                "test.prompt_guard",
                "dim:user_ai_interaction",
            ),
        )

    invalidated = index.check_prompt_card(
        "obs_prompt_guard_invalidated",
        1,
        "observation",
        expected_subject_id="user_1",
    )
    historical = index.check_prompt_card(
        "obs_prompt_guard_invalidated",
        1,
        "observation",
        expected_subject_id="user_1",
        as_of=NOW,
    )
    # The annotation projection is canonical revision 1; arbitrary positive
    # revisions must not bypass the exact-reference guard.
    canonical_annotation_revision = index.check_prompt_card(
        "ann_prompt_guard_invalidated",
        1,
        "reinterpretation",
        expected_subject_id="user_1",
    )
    wrong_annotation_revision = index.check_prompt_card(
        "ann_prompt_guard_invalidated",
        2,
        "reinterpretation",
        expected_subject_id="user_1",
    )

    assert invalidated == PromptCardCheck(ok=False, reason="invalidated")
    assert historical == PromptCardCheck(ok=True, reason="ok")
    assert canonical_annotation_revision == PromptCardCheck(ok=True, reason="ok")
    assert wrong_annotation_revision == PromptCardCheck(
        ok=False, reason="superseded_revision"
    )


def test_context_controller_fails_closed_per_card_without_losing_other_context(tmp_path):
    good = _card("obs_good", 1, "保留的记忆")
    bad = _card("obs_bad", 1, "不应泄漏的失效记忆")

    def guard(card):
        if card.object_id == "obs_bad":
            raise RuntimeError("injected guard failure")
        return PromptCardCheck(ok=True, reason="ok")

    context = ContextController().assemble(
        user_input="继续刚才的话题",
        current_topic="工作计划",
        recommendation=_bundle([good, bad]),
        recent_turns=({"turn_index": 1, "user": {"text": "保留上一轮"}},),
        task_context={"keep": "this"},
        card_guard=guard,
    )

    assert [card.object_id for card in context.memory_cards] == ["obs_good"]
    assert context.user_input == "继续刚才的话题"
    assert context.recent_turns[0]["user"]["text"] == "保留上一轮"
    assert context.task_context["keep"] == "this"
    assert context.guard_rejections == (
        {
            "object_id": "obs_bad",
            "revision": 1,
            "reason": "guard_error:RuntimeError",
        },
    )
    assert "不应泄漏的失效记忆" not in str(context.as_cockpit())
