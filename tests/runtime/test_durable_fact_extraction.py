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
    assert len(result.extracted_durable_facts) == 1
    extracted = result.extracted_durable_facts[0]
    assert extracted["domain"] == "user_understanding"
    assert extracted["dimension"] == "dim:ai_user_understanding"
    assert extracted["subject_id"] == "user_1"
    assert extracted["duplicate"] is False
    # The extractor creates a durable, evidence-backed dimension Claim.
    claim_id = extracted["claim"]["claim_id"]
    persisted = runtime.store.get_payload(claim_id)
    assert persisted["content"] == "用户叫老王，做 23cm 柔性屏手环"
    assert persisted["subject_id"] == "user_1"
    assert persisted["metadata"]["dimension"] == "dim:ai_user_understanding"
    assert persisted["support_evidence_set_refs"]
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


def test_t2_runtime_semantic_keep_then_revise_uses_current_claim_and_turn_evidence(tmp_path: Path) -> None:
    calls = {"count": 0, "candidates": []}

    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        calls["count"] += 1
        calls["candidates"].append(tuple(current_claims))
        if calls["count"] == 1:
            return [{
                "action": "add", "domain": "user_understanding",
                "statement": "用户长期维护 AIOS 核心记忆系统。",
                "confidence": 0.9, "tags": ["core_context"],
            }]
        target = current_claims[0]
        if calls["count"] == 2:
            return [{
                "action": "keep", "domain": "user_understanding",
                "target_ref": {"object_id": target["object_id"], "revision": target["revision"]},
                "reason": "本轮只是同一事实的语义改述。",
            }]
        return [{
            "action": "revise", "domain": "user_understanding",
            "target_ref": {"object_id": target["object_id"], "revision": target["revision"]},
            "reason": "用户明确补充了事实范围。",
            "replacement_statement": "用户主要维护 AIOS 多维记忆系统，并负责主线验收。",
            "confidence": 0.97,
        }]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    start = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="semantic-maintenance", turn_index=1,
        user_input="我长期维护 AIOS 核心记忆系统。",
        occurred_at=start,
    )
    claim_id = first.extracted_durable_facts[0]["claim"]["claim_id"]
    assert runtime.store.get_payload(claim_id)["revision"] == 1

    kept = runtime.run_turn(
        session_id="semantic-maintenance", turn_index=2,
        user_input="我一直负责 AIOS 核心记忆系统的长期维护。",
        occurred_at=start.replace(minute=1),
    )
    assert kept.durable_fact_extraction_error is None
    assert kept.extracted_durable_facts[0]["action"] == "keep"
    assert runtime.store.get_payload(claim_id)["revision"] == 1

    revised = runtime.run_turn(
        session_id="semantic-maintenance", turn_index=3,
        user_input="补充更正：我主要维护 AIOS 多维记忆系统，并负责主线验收。",
        occurred_at=start.replace(minute=2),
    )
    assert revised.durable_fact_extraction_error is None
    assert revised.extracted_durable_facts[0]["action"] == "revise"
    latest = runtime.store.get_payload(claim_id)
    assert latest["revision"] == 2
    assert latest["content"] == "用户主要维护 AIOS 多维记忆系统，并负责主线验收。"
    assert runtime.store.get_payload(claim_id, revision=1)["content"] == (
        "用户长期维护 AIOS 核心记忆系统。"
    )
    assert calls["candidates"][1][0]["object_id"] == claim_id
    assert calls["candidates"][2][0]["revision"] == 1
    enriched = calls["candidates"][1][0]
    assert "valid_time" in enriched
    assert "unknown_items" in enriched
    assert enriched["support_evidence"]
    assert enriched["support_evidence"][0]["object_id"] == (
        first.conversation_commit.user_observation_id
    )
    assert "AIOS 核心记忆系统" in enriched["support_evidence"][0]["excerpt"]

    support_ref = latest["metadata"]["revision_evidence_set_ref"]
    support = runtime.store.get_payload(support_ref["object_id"], revision=support_ref["revision"])
    assert {
        (item["object_id"], item["revision"]) for item in support["member_refs"]
    } == {(revised.conversation_commit.user_observation_id, 1)}


def test_t2_runtime_rejects_stale_or_cross_domain_claim_target(tmp_path: Path) -> None:
    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        if not current_claims:
            return [{
                "action": "add", "domain": "user_understanding",
                "statement": "用户长期维护 AIOS。",
            }]
        target = current_claims[0]
        return [{
            "action": "revise", "domain": "self",
            "target_ref": {"object_id": target["object_id"], "revision": target["revision"]},
            "reason": "试图跨域修改",
            "replacement_statement": "助手承担维护责任。",
        }]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    start = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    runtime.run_turn(
        session_id="semantic-guard", turn_index=1,
        user_input="我长期维护 AIOS。",
        occurred_at=start,
    )
    result = runtime.run_turn(
        session_id="semantic-guard", turn_index=2,
        user_input="这次只是在继续同一个项目。",
        occurred_at=start.replace(minute=1),
    )
    assert result.extracted_durable_facts == ()
    assert "not a supplied current claim in this domain" in result.durable_fact_extraction_error


def test_t2_runtime_retracts_with_current_turn_evidence_and_preserves_history(tmp_path: Path) -> None:
    from aios_core.revision.service import STATUS_RETRACTED

    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        if not current_claims:
            return [{
                "action": "add",
                "domain": "user_understanding",
                "statement": "用户目前在某组织担任项目负责人。",
                "confidence": 0.9,
                "tags": ["core_context"],
            }]
        target = current_claims[0]
        return [{
            "action": "retract",
            "domain": "user_understanding",
            "target_ref": {
                "object_id": target["object_id"],
                "revision": target["revision"],
            },
            "reason": "用户明确说明此前的任职信息已经撤销，不能继续作为当前事实。",
        }]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    start = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="semantic-retract",
        turn_index=1,
        user_input="我目前在某组织担任项目负责人。",
        occurred_at=start,
    )
    claim_id = first.extracted_durable_facts[0]["claim"]["claim_id"]
    assert runtime.store.get_payload(claim_id)["revision"] == 1

    retracted = runtime.run_turn(
        session_id="semantic-retract",
        turn_index=2,
        user_input="更正：此前任职信息已经撤销，我目前不再担任该组织项目负责人。",
        occurred_at=start.replace(minute=1),
    )
    assert retracted.durable_fact_extraction_error is None
    assert retracted.extracted_durable_facts[0]["action"] == "retract"
    latest = runtime.store.get_payload(claim_id)
    assert latest["revision"] == 2
    assert latest["status"] == STATUS_RETRACTED
    assert runtime.store.get_payload(claim_id, revision=1)["status"] == "active"

    evidence_ref = latest["metadata"]["revision_evidence_set_ref"]
    evidence = runtime.store.get_payload(
        evidence_ref["object_id"], revision=evidence_ref["revision"]
    )
    assert evidence["metadata"]["revision_mode"] == "retract"
    assert evidence["counter_refs"] == [{
        "object_id": retracted.conversation_commit.user_observation_id,
        "revision": 1,
    }]


def test_t2_runtime_rechecks_latest_revision_after_model_selects_target(tmp_path: Path) -> None:
    runtime_holder = {}

    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        runtime = runtime_holder["runtime"]
        if not current_claims:
            return [{
                "action": "add",
                "domain": "user_understanding",
                "statement": "用户持续负责 AIOS 记忆主线。",
                "confidence": 0.9,
                "tags": ["core_context"],
            }]
        candidate = current_claims[0]
        # Simulate a concurrent valid correction after candidate selection but
        # before T2' applies the model-proposed revision against the old ref.
        runtime._revise_claim(
            target_ref={
                "object_id": candidate["object_id"],
                "revision": candidate["revision"],
            },
            reason="并发路径已先行修订该 Claim。",
            evidence_refs=[{
                "object_id": runtime_holder["current_user_observation"],
                "revision": 1,
            }],
            replacement_content="用户当前负责 AIOS 多维记忆主线。",
            confidence=0.96,
        )
        return [{
            "action": "revise",
            "domain": candidate["domain"],
            "target_ref": {
                "object_id": candidate["object_id"],
                "revision": candidate["revision"],
            },
            "reason": "模型尝试基于旧候选进行再次修订。",
            "replacement_statement": "用户已完成 AIOS 记忆主线验收。",
            "confidence": 0.97,
        }]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    runtime_holder["runtime"] = runtime
    start = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="semantic-race",
        turn_index=1,
        user_input="我持续负责 AIOS 记忆主线。",
        occurred_at=start,
    )
    claim_id = first.extracted_durable_facts[0]["claim"]["claim_id"]
    runtime_holder["current_user_observation"] = None

    # The callback learns the real current observation from the second turn's
    # durable ingestor record before it performs the simulated concurrent write.
    original_extractor = runtime.durable_fact_extractor

    def racing_extractor(user_input, assistant_text, *, current_claims=()):
        runtime_holder["current_user_observation"] = next(
            item["object_id"]
            for item in runtime.store.list_payloads(subject_id="user_1")
            if item.get("object_type") == "observation"
            and item.get("value") == user_input
        )
        return original_extractor(
            user_input, assistant_text, current_claims=current_claims
        )

    runtime.durable_fact_extractor = racing_extractor
    result = runtime.run_turn(
        session_id="semantic-race",
        turn_index=2,
        user_input="这轮对旧 Claim 做一次更新。",
        occurred_at=start.replace(minute=1),
    )
    latest = runtime.store.get_payload(claim_id)
    assert latest["revision"] == 2
    assert latest["content"] == "用户当前负责 AIOS 多维记忆主线。"
    assert result.extracted_durable_facts == ()
    assert "target revision/owner/domain changed before write" in (
        result.durable_fact_extraction_error or ""
    )


def test_t2_rejects_conflicting_same_claim_actions_before_any_write(tmp_path: Path) -> None:
    def extractor(user_input: str, assistant_text: str, *, current_claims=()):
        if not current_claims:
            return [{
                "action": "add",
                "domain": "user_understanding",
                "statement": "用户长期负责 AIOS 记忆系统。",
                "confidence": 0.9,
                "tags": ["core_context"],
            }]
        target = current_claims[0]
        exact = {
            "object_id": target["object_id"],
            "revision": target["revision"],
        }
        return [
            {
                "action": "keep",
                "domain": "user_understanding",
                "target_ref": exact,
                "reason": "先确认原有理解仍成立。",
            },
            {
                "action": "revise",
                "domain": "user_understanding",
                "target_ref": exact,
                "reason": "又要求把同一 Claim 改成另一结论。",
                "replacement_statement": "用户已经完成 AIOS 记忆系统全部验收。",
            },
        ]

    runtime = _make_runtime(tmp_path, extractor=extractor)
    start = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    first = runtime.run_turn(
        session_id="semantic-duplicate-actions",
        turn_index=1,
        user_input="我长期负责 AIOS 记忆系统。",
        occurred_at=start,
    )
    claim_id = first.extracted_durable_facts[0]["claim"]["claim_id"]
    before = runtime.store.get_payload(claim_id)
    assert before["revision"] == 1

    result = runtime.run_turn(
        session_id="semantic-duplicate-actions",
        turn_index=2,
        user_input="继续维护同一系统。",
        occurred_at=start.replace(minute=1),
    )
    after = runtime.store.get_payload(claim_id)
    assert result.extracted_durable_facts == ()
    assert "multiple maintenance actions for one Claim revision" in (
        result.durable_fact_extraction_error or ""
    )
    assert after["revision"] == 1
    assert after["content"] == before["content"]


def test_t2_evidence_projection_rejects_evidence_set_owned_by_other_allowed_subject(tmp_path):
    runtime = _make_runtime(tmp_path, extractor=lambda *_args, **_kwargs: [])
    runtime.store = type(
        "CrossOwnerEvidenceStore",
        (),
        {
            "get_payload": lambda self, object_id, revision=None: {
                "object_type": "evidence_set",
                "object_id": object_id,
                "revision": revision,
                # Both user_1 and ai_agent_self are allowed evidence subjects,
                # but the set itself must belong to the target Claim's owner.
                "subject_id": "ai_agent_self",
                "metadata": {"dimension": "dim:ai_user_understanding"},
                "member_refs": [],
            },
        },
    )()
    claim = {
        "object_id": "claim_user_owner",
        "revision": 1,
        "subject_id": "user_1",
        "metadata": {
            "ai_world": True,
            "ai_domain": "user_understanding",
            "dimension": "dim:ai_user_understanding",
        },
        "support_evidence_set_refs": [{
            "object_id": "evidence_owned_by_ai_self",
            "revision": 1,
        }],
        "counter_evidence_set_refs": [],
    }

    with pytest.raises(ValueError, match="EvidenceSet owner does not match its Claim owner"):
        runtime._t2_claim_evidence_context(claim)


def test_main_chat_prompt_uses_same_revise_vs_retract_semantics_as_t2(tmp_path: Path) -> None:
    capture = _PromptCapture()
    runtime = _make_runtime(tmp_path, extractor=lambda *_args, **_kwargs: [])
    runtime.cognitive_runtime.model_handler = capture.provider.as_model_handler()
    runtime.run_turn(
        session_id="maintenance-semantics",
        turn_index=1,
        user_input="补充并更正一项长期事实。",
        occurred_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
    )

    prompt = capture.last
    assert "call revise_claim on the exact current" in prompt
    assert "Use retract_claim only when the fact is explicitly withdrawn" in prompt
    assert "Use commit_ai_world_claim for a genuinely new durable concept" in prompt
    assert "first call retract_claim on the old claim" not in prompt


def test_t2_historical_turn_does_not_receive_future_claim_or_evidence(tmp_path: Path) -> None:
    from datetime import timedelta
    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.refs import ObjectRef
    from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
    from aios_core.ingest import RealityIngestService, RealityRecord, SourceAdapterSpec

    base = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    future = base + timedelta(hours=2)
    store = SQLiteWorldStore(str(tmp_path / "world.sqlite"))
    index = WorldSearchIndex(str(tmp_path / "index.sqlite"), store=store)
    index.rebuild()

    source = RealityIngestService(store=store, index=index).ingest_record(
        SourceAdapterSpec(
            adapter_id="future-source.v1",
            source_kind="note",
            dimension="dim:notes",
            source_class=SourceClass.USER,
            default_modality="text",
        ),
        RealityRecord(
            external_record_id="future-claim-source",
            occurred_at=future,
            received_at=future,
            value="未来才会知道的长期工作安排。",
        ),
    )
    future_claim = AIWorldCognitionService(store=store, index=index).commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户将在未来开始一项新工作安排。",
            evidence_refs=(ObjectRef(object_id=source.observation_id, revision=1),),
            confidence=0.95,
            tags=("core_context",),
        ),
        learned_at=future + timedelta(minutes=1),
    )
    seen = []

    def extractor(user_input, assistant_text, *, current_claims=()):
        seen.append(tuple(current_claims))
        return []

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=_reply_handler,
        subject_id="user_1",
        durable_fact_extractor=extractor,
    )
    result = runtime.run_turn(
        session_id="historical-t2-cutoff",
        turn_index=1,
        user_input="请回放较早时点的对话。",
        occurred_at=base + timedelta(minutes=30),
    )

    assert result.durable_fact_extraction_error is None
    assert len(seen) == 1
    assert future_claim.claim.claim_id not in {
        item["object_id"] for item in seen[0]
    }


def test_provider_life_memory_prompt_accepts_explicit_storage_and_recurring_routine() -> None:
    capture: dict[str, str] = {}
    provider = GrokStreamingProvider(
        GrokProviderConfig(api_key="test-key", base_url="http://127.0.0.1:1/v1")
    )

    def stream_chat(messages, *, model=None, **kwargs):
        capture["system"] = messages[0]["content"]
        capture["user"] = messages[1]["content"]
        return "<AIOS_SILENCE>", None, None

    provider.stream_chat = stream_chat  # type: ignore[method-assign]
    result = provider.extract_durable_facts(
        "备用钥匙平时放在玄关抽屉。每周二晚上收垃圾。",
        "好的。",
    )

    assert result == []
    assert "备用钥匙平时放在玄关抽屉" in capture["system"]
    assert "每周二晚上收垃圾" in capture["system"]
    assert "ordinary household details" in capture["system"]
    assert "Never infer a storage location" in capture["system"]


def test_provider_life_memory_prompt_rejects_one_off_arrangement_and_guesses() -> None:
    capture: dict[str, str] = {}
    provider = GrokStreamingProvider(
        GrokProviderConfig(api_key="test-key", base_url="http://127.0.0.1:1/v1")
    )

    def stream_chat(messages, *, model=None, **kwargs):
        capture["system"] = messages[0]["content"]
        capture["user"] = messages[1]["content"]
        return "<AIOS_SILENCE>", None, None

    provider.stream_chat = stream_chat  # type: ignore[method-assign]
    result = provider.extract_durable_facts(
        "今天先把钥匙放在门口。",
        "明白。",
    )

    assert result == []
    assert "one-off event or temporary arrangement" in capture["system"]
    assert "defer rather than guess" in capture["system"]
    assert "今天先把钥匙放在门口" in capture["user"]


def test_provider_life_memory_prompt_requires_revision_for_location_change() -> None:
    capture: dict[str, str] = {}
    provider = GrokStreamingProvider(
        GrokProviderConfig(api_key="test-key", base_url="http://127.0.0.1:1/v1")
    )

    def stream_chat(messages, *, model=None, **kwargs):
        capture["system"] = messages[0]["content"]
        capture["user"] = messages[1]["content"]
        return "<AIOS_SILENCE>", None, None

    provider.stream_chat = stream_chat  # type: ignore[method-assign]
    provider.extract_durable_facts(
        "钥匙现在改放书房柜子。",
        "收到。",
        current_claims=({
            "object_id": "claim-synthetic-key-location",
            "revision": 1,
            "domain": "user_understanding",
            "statement": "备用钥匙平时放在玄关抽屉。",
            "subject_id": "user_1",
            "dimension": "dim:ai_user_understanding",
        },),
    )

    assert "revise the exact active claim" in capture["system"]
    assert "old location/routine is no longer current" in capture["system"]
    assert "备用钥匙平时放在玄关抽屉" in capture["user"]
    assert "钥匙现在改放书房柜子" in capture["user"]
