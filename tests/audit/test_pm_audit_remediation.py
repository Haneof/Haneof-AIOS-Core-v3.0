"""Comprehensive adversarial audit verification suite (Remediating DEF-001, DEF-002, DEF-003).

Directly validates fixes for external PM audit findings:
1. DEF-003: ActiveRollingWindow durable slide-out persistence & restart recovery
2. DEF-002: Closed-loop Bayesian communication adaptation on every turn
3. DEF-001: ToolProposalPipeline authorization enforcement & safety metadata
"""

from datetime import datetime, timedelta, timezone
import pytest

from aios_core.contracts.enums import ObjectType, SourceClass, UserReaction
from aios_core.contracts.models import ObjectRef
from aios_core.context.active_window import ActiveRollingWindow
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.tools.proposal_pipeline import ToolProposalPipeline, ToolProposalStatus


NOW = datetime(2026, 10, 19, 12, 0, tzinfo=timezone.utc)


def test_overflow_turns_persist_across_restarts(tmp_path):
    """DEF-003: Overflow turns that slide out must be durably stored in SQLite and recovered on restart."""
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)

    # Initialize window with max 3 active turns
    session_id = "restart_test_session"
    window = ActiveRollingWindow(
        max_active_turns=3,
        max_token_budget=1500,
        session_id=session_id,
        store=store,
    )

    # Record 5 turns: turns 1 and 2 will slide out
    for i in range(1, 6):
        user_ref = ObjectRef(object_id=f"obs_user_{i}", revision=1)
        asst_ref = ObjectRef(object_id=f"obs_asst_{i}", revision=1)
        window.record_turn(
            turn_index=i,
            user_text=f"用户输入第 {i} 轮内容",
            user_observation_ref=user_ref,
            assistant_text=f"助手回复第 {i} 轮内容",
            assistant_observation_ref=asst_ref,
            occurred_at=NOW + timedelta(minutes=i),
        )

    assert len(window.active_turns) == 3
    assert len(window.pending_extract_turns) == 2
    assert [t.turn_index for t in window.pending_extract_turns] == [1, 2]

    # --- SIMULATE WEARABLE CRASH & RESTART ---
    restarted_window = ActiveRollingWindow(
        max_active_turns=3,
        max_token_budget=1500,
        session_id=session_id,
        store=store,
    )

    # Slid-out turns must be completely recovered from SQLite table active_window_overflow_staging
    assert len(restarted_window.pending_extract_turns) == 2
    recovered = restarted_window.pending_extract_turns
    assert recovered[0].turn_index == 1
    assert recovered[0].user_text == "用户输入第 1 轮内容"
    assert recovered[0].assistant_text == "助手回复第 1 轮内容"
    assert recovered[0].user_observation_ref.object_id == "obs_user_1"

    assert recovered[1].turn_index == 2
    assert recovered[1].user_text == "用户输入第 2 轮内容"
    assert recovered[1].assistant_text == "助手回复第 2 轮内容"

    # Acknowledge extraction and verify durable update
    acked = restarted_window.ack_extracted([1, 2])
    assert acked == 2
    assert len(restarted_window.pending_extract_turns) == 0

    # Verify that in a fresh reload after ack, nothing remains pending
    fresh_window = ActiveRollingWindow(
        max_active_turns=3,
        max_token_budget=1500,
        session_id=session_id,
        store=store,
    )
    assert len(fresh_window.pending_extract_turns) == 0


def test_communication_experience_updates_automatically_in_turns(tmp_path):
    """DEF-002: only a later explicit user reaction updates the prior output's style."""
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    responses = iter(
        [
            "今天杭州天气以晴到多云为主，当前气温约22度，午后温度可能继续上升；"
            "如果长时间在户外，建议留意紫外线和补水，晚间出行可带一件薄外套。",
            "我理解你的反馈。接下来我会先给出结论，再按重要程度说明原因、关键条件"
            "和可能的例外，并把不确定的信息单独标出来，避免把猜测当成事实。",
            "好的，我会先给结论，再用简短要点说明依据和需要注意的例外。",
        ]
    )

    def model(snapshot):
        return ModelDirective(response=next(responses))

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    session_id = "comm_test_session"

    # Turn 1: a request is not feedback on the assistant answer generated after it.
    res1 = runtime.run_turn(
        session_id=session_id, turn_index=1,
        user_input="今天天气怎么样？", occurred_at=NOW,
    )
    assert res1.runtime.termination_reason == "responded"
    assert runtime.experience_tracker.get_style_stats("daily_chat") == []
    assert runtime.experience_tracker._load_experiences(scenario="daily_chat") == []

    # Turn 2: explicit resistance evaluates only the immediately prior assistant output.
    res2 = runtime.run_turn(
        session_id=session_id, turn_index=2,
        user_input="回答太长了，请简洁一点。",
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert res2.runtime.termination_reason == "responded"
    stats_2 = runtime.experience_tracker.get_style_stats("daily_chat")
    detailed_2 = next(s for s in stats_2 if s.style == "detailed")
    assert detailed_2.resisted_count == 1
    assert detailed_2.accepted_count == 0

    _, _, assistant_turn_1_id = runtime.ingestor._turn_identity(session_id, 1)
    experience_2 = runtime.experience_tracker._load_experiences(scenario="daily_chat")[0]
    assert experience_2.action_ref.object_id == assistant_turn_1_id
    assert experience_2.action_ref.revision == 1

    # Turn 3: explicit positive feedback evaluates turn 2, not this new answer.
    res3 = runtime.run_turn(
        session_id=session_id, turn_index=3,
        user_input="这个回答很清楚，也很有帮助。",
        occurred_at=NOW + timedelta(minutes=2),
    )
    assert res3.runtime.termination_reason == "responded"
    stats_3 = runtime.experience_tracker.get_style_stats("daily_chat")
    detailed_3 = next(s for s in stats_3 if s.style == "detailed")
    assert detailed_3.resisted_count == 1
    assert detailed_3.accepted_count == 1
    assert detailed_3.total_samples == 2

    _, _, assistant_turn_2_id = runtime.ingestor._turn_identity(session_id, 2)
    experiences = runtime.experience_tracker._load_experiences(scenario="daily_chat")
    by_reaction = {item.user_reaction: item for item in experiences}
    assert by_reaction[UserReaction.RESISTED].action_ref.object_id == assistant_turn_1_id
    assert by_reaction[UserReaction.ACCEPTED].action_ref.object_id == assistant_turn_2_id

    effective = runtime.experience_tracker.get_effective_style("daily_chat")
    assert effective.sample_count == 2

def test_tool_proposal_authorization_and_safety_boundary(tmp_path):
    """DEF-001: ToolProposal execution must require explicit authorization and embed safety metadata."""
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    pipeline = ToolProposalPipeline(store=store, subject_id="user_1")

    # 1. Draft proposal
    draft = pipeline.draft_proposal(
        capability_gap="需要对心率波形进行自回归预测",
        use_cases=["提前5分钟预警心律失常"],
        current_limitations=["只有瞬时心率检测"],
        proposed_interface={"input": "heart_rate_array", "output": "arrhythmia_risk_score"},
        expected_benefit="提升P0急救预警窗口",
        validation_plan="用历史1000条早搏数据做F1评估",
        created_at=NOW,
    )
    prop_ref = ObjectRef(object_id=draft.proposal_id, revision=draft.revision)

    # 2. Cannot execute unapproved proposal
    with pytest.raises(ValueError, match="Cannot execute proposal in status draft; must be approved"):
        pipeline.execute_proposal(proposal_ref=prop_ref, executor="runtime_kernel")

    # 3. Submit proposal
    submitted = pipeline.submit_proposal(
        proposal_ref=prop_ref,
        submitted_by="ai_cognition",
        submitted_at=NOW + timedelta(minutes=2),
    )
    submitted_ref = ObjectRef(object_id=submitted.proposal_id, revision=submitted.revision)

    # 4. Review and approve proposal
    approved = pipeline.review_proposal(
        proposal_ref=submitted_ref,
        decision=ToolProposalStatus.APPROVED,
        reviewer="chief_architect",
        review_comments="架构合宪，准许在沙箱中接入",
        risk_level="MEDIUM",
        reviewed_at=NOW + timedelta(minutes=5),
    )
    approved_ref = ObjectRef(object_id=approved.proposal_id, revision=approved.revision)

    # 4. Unauthorized executor must be strictly rejected
    with pytest.raises(PermissionError, match="Unauthorized executor 'malicious_agent'"):
        pipeline.execute_proposal(
            proposal_ref=approved_ref,
            executor="malicious_agent",
        )

    # 5. Authorized executor succeeds and metadata explicitly clarifies safety boundary
    executed = pipeline.execute_proposal(
        proposal_ref=approved_ref,
        executor="runtime_kernel",
        execution_context={"mounted_capability": "predict_arrhythmia_risk"},
        executed_at=NOW + timedelta(minutes=10),
    )
    assert executed.status == ToolProposalStatus.EXECUTED

    # Inspect stored payload
    payload = store.get_payload(executed.proposal_id, revision=executed.revision)
    meta = payload["metadata"]
    assert meta["executor"] == "runtime_kernel"
    assert meta["execution_safety"] == "METADATA_RECORD_ONLY_NO_ARBITRARY_CODE_EXECUTION"
    assert meta["is_code_sandboxed"] is False
    assert meta["requires_formal_operator_release"] is True
