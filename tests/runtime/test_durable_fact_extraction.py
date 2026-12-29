"""T2' 记忆抽取轮回归测试。

锁定 durable claim=0 的修复：主对话轮结束后，用独立的确定性抽取 pass
（``durable_fact_extractor``）落地 durable facts，不再依赖主模型「顺便」调用
``commit_ai_world_claim``。

覆盖：
1. extractor 被调用并收到本轮的 user_input + assistant_text。
2. 抽取到的 fact 被程序化落地（第二轮 continuity anchor 可见）。
3. extractor 返回空时不落地。
4. extractor 抛异常不阻断主对话轮，且错误被记录。
5. 未注入 extractor 时向后兼容。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective, RuntimeSnapshot
from aios_core.runtime.grok_provider import (
    GrokProviderConfig,
    GrokStreamingProvider,
    TurnCompletion,
)
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


class _PromptCapture:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.provider = GrokStreamingProvider(
            GrokProviderConfig(api_key="test-key", base_url="http://127.0.0.1:1/v1")
        )
        self.provider.stream_chat = self._stream_chat  # type: ignore[method-assign]
        self.provider.stream_chat_with_tools = self._stream_chat_with_tools  # type: ignore[method-assign]

    def _stream_chat(self, messages, *, model=None, **kwargs):
        self.prompts.append(messages[0]["content"])
        return "ok", None, None

    def _stream_chat_with_tools(self, messages, *, model=None, tools=None, **kwargs):
        # Same stub as _stream_chat: capture the prompt, carry no usage/provenance
        # so the turn's metering replay is not exercised by this prompt test.
        self.prompts.append(messages[0]["content"])
        return TurnCompletion(text="ok", usage=None, provenance=None, tool_calls=())  # type: ignore[arg-type]

    @property
    def last(self) -> str:
        assert self.prompts, "no prompt captured"
        return self.prompts[-1]


def _reply_handler(_snapshot: RuntimeSnapshot) -> ModelDirective:
    return ModelDirective(response="好的，我记住了。")


def _make_runtime(tmp_path: Path, *, extractor=None) -> FusedTurnRuntime:
    store = SQLiteWorldStore(str(tmp_path / "world.sqlite"))
    index = WorldSearchIndex(str(tmp_path / "index.sqlite"), store=store)
    index.rebuild()
    return FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=_reply_handler,
        subject_id="user_1",
        recent_turn_limit=3,
        durable_fact_extractor=extractor,
    )


def test_extractor_receives_turn_and_persists_fact(tmp_path: Path) -> None:
    seen: dict = {}

    def extractor(user_input: str, assistant_text: str):
        seen["user_input"] = user_input
        seen["assistant_text"] = assistant_text
        return [
            {
                "domain": "user_understanding",
                "statement": "用户叫老王，做 23cm 柔性屏手环",
                "confidence": 0.95,
                "tags": ["core_context"],
            }
        ]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    result = runtime.run_turn(
        session_id="s1",
        turn_index=1,
        user_input="我叫老王，做 23cm 柔性屏手环。",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )

    assert seen["user_input"] == "我叫老王，做 23cm 柔性屏手环。"
    assert seen["assistant_text"] == "好的，我记住了。"
    assert result.extracted_durable_facts == (
        {
            "domain": "user_understanding",
            "statement": "用户叫老王，做 23cm 柔性屏手环",
            "confidence": 0.95,
            "tags": ["core_context"],
        },
    )
    assert result.durable_fact_extraction_error is None


def test_extracted_fact_appears_in_next_turn_anchor(tmp_path: Path) -> None:
    """第二轮 continuity anchor 必须能看到抽取轮落地的 fact。"""
    capture = _PromptCapture()

    def extractor(user_input: str, assistant_text: str):
        return [
            {
                "domain": "user_understanding",
                "statement": "用户叫老王",
                "confidence": 0.9,
                "tags": ["core_context"],
            }
        ]

    store = SQLiteWorldStore(str(tmp_path / "world.sqlite"))
    index = WorldSearchIndex(str(tmp_path / "index.sqlite"), store=store)
    index.rebuild()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=capture.provider.as_model_handler(),
        subject_id="user_1",
        recent_turn_limit=3,
        durable_fact_extractor=extractor,
    )

    base = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    runtime.run_turn(
        session_id="s_anchor",
        turn_index=1,
        user_input="我叫老王。",
        occurred_at=base,
    )
    runtime.run_turn(
        session_id="s_anchor",
        turn_index=2,
        user_input="今天天气怎么样？",
        occurred_at=base,
    )

    prompt = capture.last
    assert "CONTINUITY ANCHOR" in prompt
    assert "老王" in prompt


def test_empty_extraction_persists_nothing(tmp_path: Path) -> None:
    def extractor(user_input: str, assistant_text: str):
        return []

    runtime = _make_runtime(tmp_path, extractor=extractor)
    result = runtime.run_turn(
        session_id="s1",
        turn_index=1,
        user_input="今天天气怎么样？",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )
    assert result.extracted_durable_facts == ()
    assert result.durable_fact_extraction_error is None


def test_extractor_error_does_not_break_turn(tmp_path: Path) -> None:
    def extractor(user_input: str, assistant_text: str):
        raise RuntimeError("upstream extraction failed")

    runtime = _make_runtime(tmp_path, extractor=extractor)
    result = runtime.run_turn(
        session_id="s1",
        turn_index=1,
        user_input="我叫老王。",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )
    # 主对话轮照常返回，错误被记录而不是向上抛。
    assert result.runtime.response == "好的，我记住了。"
    assert result.extracted_durable_facts == ()
    assert result.durable_fact_extraction_error == "RuntimeError: upstream extraction failed"


def test_no_extractor_is_backward_compatible(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path, extractor=None)
    result = runtime.run_turn(
        session_id="s1",
        turn_index=1,
        user_input="我叫老王。",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )
    assert result.extracted_durable_facts == ()
    assert result.durable_fact_extraction_error is None


def test_extractor_receives_current_claims_and_revises_exact_location(tmp_path: Path) -> None:
    seen: dict = {}

    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        if "备用钥匙" in user_input and "玄关" in user_input:
            return [
                {
                    "action": "add",
                    "domain": "user_understanding",
                    "statement": "备用钥匙目前放在玄关最上层抽屉里。",
                    "confidence": 0.9,
                    "tags": ["core_context"],
                }
            ]
        if "挪位置" in user_input:
            seen["current_claims"] = list(current_claims)
            target = current_claims[0]
            return [
                {
                    "action": "revise",
                    "domain": "user_understanding",
                    "target_ref": {
                        "object_id": target["object_id"],
                        "revision": target["revision"],
                    },
                    "replacement_statement": "备用钥匙目前放在书房桌上的蓝色铁盒里。",
                    "confidence": 0.98,
                    "reason": "用户明确说明已经挪动备用钥匙并给出新位置。",
                }
            ]
        return []

    runtime = _make_runtime(tmp_path, extractor=extractor)
    first_time = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="s_location",
        turn_index=1,
        user_input="备用钥匙我放在玄关最上层抽屉里。",
        occurred_at=first_time,
    )
    assert first.extracted_durable_facts[0]["action"] == "add"

    from aios_core.contracts.enums import ObjectType
    from aios_core.recommendation.proactive import MemoryCard, RecommendationBundle
    from aios_core.runtime import turn_runtime as turn_runtime_module

    original_id = runtime.ai_world.current(limit=20)[0].object_id

    def fake_recommend(self, **kwargs):
        return RecommendationBundle(
            current_topic="备用钥匙位置",
            topic_gate_open=True,
            world_revision=runtime.store.current_world_revision(),
            index_watermark=runtime.index.watermark(),
            cards=(
                MemoryCard(
                    object_id=original_id,
                    revision=1,
                    object_type=ObjectType.CLAIM.value,
                    dimension="dim:ai_user_understanding",
                    excerpt="备用钥匙目前放在玄关最上层抽屉里。",
                    retrieval_score=5,
                ),
            ),
            reason="test_current_location_claim",
        )

    monkeypatch.setattr(
        turn_runtime_module.ProactiveMemoryRecommender,
        "recommend",
        fake_recommend,
    )
    second = runtime.run_turn(
        session_id="s_location",
        turn_index=2,
        user_input="备用钥匙我已经挪位置了，现在放在书房桌上的蓝色铁盒里。",
        occurred_at=first_time.replace(day=27),
    )

    assert seen["current_claims"]
    original = seen["current_claims"][0]
    assert original["statement"] == "备用钥匙目前放在玄关最上层抽屉里。"
    assert second.extracted_durable_facts[0]["action"] == "revise"

    from aios_core.ai_world import AIWorldDomain

    current = runtime.ai_world.current(
        domains=(AIWorldDomain.USER_UNDERSTANDING,),
        limit=20,
    )
    revised = next(item for item in current if item.object_id == original["object_id"])
    assert revised.revision == original["revision"] + 1
    assert revised.statement == "备用钥匙目前放在书房桌上的蓝色铁盒里。"
    historical = runtime.store.get_payload(
        original["object_id"],
        revision=original["revision"],
    )
    assert historical["content"] == "备用钥匙目前放在玄关最上层抽屉里。"


def test_extractor_cannot_revise_an_unsupplied_claim(tmp_path: Path) -> None:
    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        return [
            {
                "action": "revise",
                "domain": "user_understanding",
                "target_ref": {"object_id": "invented-claim-id", "revision": 1},
                "replacement_statement": "未经证实的新位置。",
                "confidence": 0.9,
                "reason": "测试模型不得伪造目标引用。",
            }
        ]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    result = runtime.run_turn(
        session_id="s_stale_target",
        turn_index=1,
        user_input="备用钥匙我已经换了位置。",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )

    assert result.runtime.response == "好的，我记住了。"
    assert result.extracted_durable_facts == ()
    assert result.durable_fact_extraction_error == (
        "ValueError: T2' target is not a supplied current user Claim"
    )
    assert runtime.ai_world.current(limit=20) == ()


def test_extractor_receives_topic_relevant_prior_user_observations(tmp_path: Path, monkeypatch) -> None:
    from aios_core.contracts.enums import ObjectType
    from aios_core.ingest.conversation import INTERACTION_DIMENSION
    from aios_core.recommendation.proactive import MemoryCard, RecommendationBundle
    from aios_core.runtime import turn_runtime as turn_runtime_module

    seen: dict = {}

    def extractor(
        user_input: str,
        assistant_text: str,
        *,
        current_claims=(),
        recent_evidence=(),
    ):
        seen["recent_evidence"] = list(recent_evidence)
        return []

    runtime = _make_runtime(tmp_path, extractor=extractor)
    first_time = datetime(2026, 10, 26, 7, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="s_habit_a",
        turn_index=1,
        user_input="我工作日早上通常会喝一杯无糖豆浆。",
        occurred_at=first_time,
    )
    user_observation_id = first.conversation_commit.user_observation_id

    def fake_recommend(self, **kwargs):
        return RecommendationBundle(
            current_topic="工作日早上的饮品习惯",
            topic_gate_open=True,
            world_revision=runtime.store.current_world_revision(),
            index_watermark=runtime.index.watermark(),
            cards=(
                MemoryCard(
                    object_id=user_observation_id,
                    revision=1,
                    object_type=ObjectType.OBSERVATION.value,
                    dimension=INTERACTION_DIMENSION,
                    excerpt="我工作日早上通常会喝一杯无糖豆浆。",
                    retrieval_score=5,
                ),
            ),
            reason="test_topic_relevant_observation",
        )

    monkeypatch.setattr(
        turn_runtime_module.ProactiveMemoryRecommender,
        "recommend",
        fake_recommend,
    )
    runtime.run_turn(
        session_id="s_habit_b",
        turn_index=1,
        user_input="今天早上还是喝了无糖豆浆。",
        occurred_at=first_time.replace(day=27),
    )

    assert seen["recent_evidence"] == [
        {
            "object_id": user_observation_id,
            "revision": 1,
            "occurred_at": first_time.isoformat(),
            "value": "我工作日早上通常会喝一杯无糖豆浆。",
        }
    ]
