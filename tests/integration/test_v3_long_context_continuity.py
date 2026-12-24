from datetime import datetime, timedelta, timezone

import pytest

from aios_core.context.continuity import ConversationContinuityService
from aios_core.contracts.enums import ObjectType, SourceClass, SummaryStatus
from aios_core.contracts.models import Dependency, Summary
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import TemporalExtent
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 20, 16, 0, tzinfo=timezone.utc)


def _world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _seed_turns(store, *, session_id: str, count: int, prefix: str = "s"):
    ingest = ConversationIngestor(store)
    for turn in range(1, count + 1):
        ingest.commit_turn(
            session_id=session_id,
            turn_index=turn,
            user_text=f"{prefix}-user-{turn}",
            assistant_text=f"{prefix}-assistant-{turn}",
            occurred_at=NOW + timedelta(minutes=turn),
        )


def test_world_rebuilds_recent_turns_and_schedules_contiguous_round_summary(tmp_path):
    store, index = _world(tmp_path)
    _seed_turns(store, session_id="long", count=3, prefix="long")
    _seed_turns(store, session_id="other", count=1, prefix="other")
    service = ConversationContinuityService(store=store, index=index)

    snapshot = service.snapshot(
        session_id="long",
        before_turn=4,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )

    assert [turn["turn_index"] for turn in snapshot.recent_turns] == [3]
    assert snapshot.round_summaries == ()
    assert snapshot.pending_summary is not None
    assert snapshot.pending_summary.turn_start == 1
    assert snapshot.pending_summary.turn_end == 2
    assert [m.role for m in snapshot.pending_summary.sources] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert all(m.session_id == "long" for m in snapshot.pending_summary.sources)


def test_round_summary_pins_raw_dialogue_and_drills_down_without_deleting_truth(tmp_path):
    store, index = _world(tmp_path)
    _seed_turns(store, session_id="long", count=3, prefix="raw")
    service = ConversationContinuityService(store=store, index=index)

    request = service.prepare_next_round_summary(
        session_id="long",
        before_turn=4,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    assert request is not None

    receipt = service.commit_round_summary(
        request,
        content="前两轮围绕 raw-user-1 和 raw-user-2 展开。",
        generated_at=NOW + timedelta(hours=1),
    )

    summary = store.get_payload(receipt.object_id)
    assert summary["object_type"] == ObjectType.SUMMARY.value
    assert summary["metadata"]["summary_kind"] == "conversation_round"
    assert summary["metadata"]["session_id"] == "long"
    assert summary["metadata"]["turn_start"] == 1
    assert summary["metadata"]["turn_end"] == 2
    assert len(summary["source_refs"]) == 4

    raw = service.drill_down_summary(receipt.object_id)
    assert [(item["turn_index"], item["role"], item["text"]) for item in raw] == [
        (1, "user", "raw-user-1"),
        (1, "assistant", "raw-assistant-1"),
        (2, "user", "raw-user-2"),
        (2, "assistant", "raw-assistant-2"),
    ]

    # Summary is an index only. All raw dialogue facts, including assistant
    # messages excluded from proactive personalization, remain durable.
    observations = store.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(observations) == 6
    assert sum(
        1
        for payload in observations
        if (payload.get("metadata") or {}).get("role") == "assistant"
    ) == 3


def test_summary_retry_is_idempotent_but_changed_summary_fails_closed(tmp_path):
    store, index = _world(tmp_path)
    _seed_turns(store, session_id="long", count=3)
    service = ConversationContinuityService(store=store, index=index)
    request = service.prepare_next_round_summary(
        session_id="long",
        before_turn=4,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    assert request is not None

    first = service.commit_round_summary(
        request,
        content="稳定摘要",
        generated_at=NOW + timedelta(hours=1),
    )
    replay = service.commit_round_summary(
        request,
        content="稳定摘要",
        generated_at=NOW + timedelta(hours=1),
    )
    assert replay.object_id == first.object_id
    assert replay.reused_existing is True

    with pytest.raises(ValueError, match="different content"):
        service.commit_round_summary(
            request,
            content="偷偷改写摘要",
            generated_at=NOW + timedelta(hours=2),
        )


def test_same_session_id_is_isolated_between_subjects(tmp_path):
    store, index = _world(tmp_path)
    user_one = ConversationIngestor(store, subject_id="user_1")
    user_two = ConversationIngestor(store, subject_id="user_2")

    first = user_one.commit_turn(
        session_id="shared",
        turn_index=1,
        user_text="user one",
        assistant_text="one reply",
        occurred_at=NOW,
    )
    second = user_two.commit_turn(
        session_id="shared",
        turn_index=1,
        user_text="user two",
        assistant_text="two reply",
        occurred_at=NOW,
    )

    assert first.user_observation_id != second.user_observation_id
    one = ConversationContinuityService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    two = ConversationContinuityService(
        store=store,
        index=index,
        subject_id="user_2",
    )
    assert one.recent_turns(
        session_id="shared",
        before_turn=2,
        limit=5,
    )[0]["user"]["text"] == "user one"
    assert two.recent_turns(
        session_id="shared",
        before_turn=2,
        limit=5,
    )[0]["user"]["text"] == "user two"


def test_runtime_generates_round_summary_then_restart_restores_it_from_world(tmp_path):
    store, index = _world(tmp_path)
    model_cockpits = []

    def model(snapshot):
        model_cockpits.append(snapshot.cockpit)
        return ModelDirective(response="ok")

    summary_requests = []

    def summarize(request):
        summary_requests.append(request)
        texts = [item.text for item in request.sources if item.role == "user"]
        return " | ".join(texts)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    for turn in range(1, 4):
        result = runtime.run_turn(
            session_id="restartable",
            turn_index=turn,
            user_input=f"question-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    assert len(result.continuity_summary_commits) == 1
    assert result.continuity_summary_error is None
    assert len(summary_requests) == 1
    assert summary_requests[0].turn_start == 1
    assert summary_requests[0].turn_end == 2

    # New runtime instance: no in-memory rolling state is carried over.
    restarted_cockpits = []

    def restarted_model(snapshot):
        restarted_cockpits.append(snapshot.cockpit)
        return ModelDirective(response="after restart")

    restarted = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=restarted_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    restarted.run_turn(
        session_id="restartable",
        turn_index=4,
        user_input="what did we discuss?",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=4),
    )

    cockpit = restarted_cockpits[-1]
    assert [turn["turn_index"] for turn in cockpit["recent_turns"]] == [3]
    assert len(cockpit["conversation_summaries"]) == 1
    summary = cockpit["conversation_summaries"][0]
    assert summary["turn_start"] == 1
    assert summary["turn_end"] == 2
    assert summary["raw_drill_down_available"] is True


def test_runtime_model_can_drill_from_summary_to_exact_raw_dialogue(tmp_path):
    store, index = _world(tmp_path)

    def simple_model(snapshot):
        return ModelDirective(response="seed")

    def summarize(request):
        return "older discussion summary"

    seed_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=simple_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    for turn in range(1, 4):
        seed_runtime.run_turn(
            session_id="drill",
            turn_index=turn,
            user_input=f"detail-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    def drill_model(snapshot):
        history = snapshot.capability_history
        summaries = snapshot.cockpit["conversation_summaries"]
        assert len(summaries) == 1
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="drill_down_conversation",
                        arguments={
                            "summary_id": summaries[0]["object_ref"]["object_id"],
                            "revision": summaries[0]["object_ref"]["revision"],
                        },
                    ),
                )
            )
        data = history[-1].data
        assert [(x["turn_index"], x["role"], x["text"]) for x in data] == [
            (1, "user", "detail-1"),
            (1, "assistant", "seed"),
            (2, "user", "detail-2"),
            (2, "assistant", "seed"),
        ]
        return ModelDirective(response="I checked the exact raw dialogue.")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=drill_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    result = runtime.run_turn(
        session_id="drill",
        turn_index=4,
        user_input="quote the exact older detail",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=4),
    )

    assert [item.name for item in result.runtime.capability_history] == [
        "drill_down_conversation"
    ]
    assert result.runtime.response == "I checked the exact raw dialogue."


def test_runtime_rejects_external_recent_turn_injection(tmp_path):
    store, index = _world(tmp_path)

    def model(snapshot):
        return ModelDirective(response="unused")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    with pytest.raises(ValueError, match="derives recent_turns from WorldStore"):
        runtime.run_turn(
            session_id="s1",
            turn_index=1,
            user_input="hello",
            current_topic=None,
            occurred_at=NOW,
            recent_turns=({"role": "user", "text": "forged history"},),
        )


def test_new_session_does_not_auto_load_other_session_round_summaries(tmp_path):
    store, index = _world(tmp_path)
    _seed_turns(store, session_id="old", count=3, prefix="old")
    service = ConversationContinuityService(store=store, index=index)
    request = service.prepare_next_round_summary(
        session_id="old",
        before_turn=4,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    assert request is not None
    service.commit_round_summary(
        request,
        content="old session summary",
        generated_at=NOW + timedelta(hours=1),
    )

    new_snapshot = service.snapshot(
        session_id="new",
        before_turn=1,
        recent_turn_limit=4,
        summary_chunk_turns=2,
    )
    assert new_snapshot.recent_turns == ()
    assert new_snapshot.round_summaries == ()
    assert new_snapshot.pending_summary is None



def test_summary_model_failure_does_not_delete_raw_or_lose_pending_work(tmp_path):
    store, index = _world(tmp_path)

    def model(snapshot):
        return ModelDirective(response="user-visible reply")

    def broken_summary(request):
        raise RuntimeError("summary provider unavailable")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        round_summary_handler=broken_summary,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    for turn in range(1, 4):
        result = runtime.run_turn(
            session_id="summary-failure",
            turn_index=turn,
            user_input=f"failure-question-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    assert result.runtime.response == "user-visible reply"
    assert result.continuity_summary_commits == ()
    assert "summary provider unavailable" in result.continuity_summary_error
    assert len(store.list_payloads(object_type=ObjectType.OBSERVATION)) == 6
    assert store.list_payloads(object_type=ObjectType.SUMMARY) == []

    # The missing summary is derived again from raw world facts after restart.
    seen = []

    def restarted_model(snapshot):
        seen.append(snapshot.cockpit)
        return ModelDirective(response="continued")

    restarted = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=restarted_model,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    restarted.run_turn(
        session_id="summary-failure",
        turn_index=4,
        user_input="continue",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=4),
    )
    pending = seen[-1]["task_context"]["conversation_continuity"][
        "pending_round_summary"
    ]
    assert pending == {
        "turn_start": 1,
        "turn_end": 2,
        "source_count": 4,
    }


def test_token_truncation_keeps_on_demand_summary_to_raw_recovery_path(tmp_path):
    store, index = _world(tmp_path)

    def seed_model(snapshot):
        return ModelDirective(response="seed-reply")

    def summarize(request):
        return "VERY-LONG-SUMMARY-" + ("history " * 2000)

    seed = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=seed_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
    )
    for turn in range(1, 4):
        seed.run_turn(
            session_id="budget",
            turn_index=turn,
            user_input=f"budget-detail-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    def recovery_model(snapshot):
        history = snapshot.capability_history
        cockpit = snapshot.cockpit
        assert cockpit["truncated"] is True
        assert cockpit["conversation_summaries"] == ()
        continuity = cockpit["task_context"]["conversation_continuity"]
        assert continuity["round_summary_count"] == 1
        assert continuity["summary_index_capability"] == "list_conversation_summaries"
        assert continuity["raw_drill_down_capability"] == "drill_down_conversation"

        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_conversation_summaries",
                        arguments={},
                    ),
                )
            )
        if len(history) == 1:
            summaries = history[-1].data
            assert len(summaries) == 1
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="drill_down_conversation",
                        arguments={
                            "summary_id": summaries[0]["object_ref"]["object_id"],
                            "revision": summaries[0]["object_ref"]["revision"],
                        },
                    ),
                )
            )

        raw = history[-1].data
        assert raw[0]["text"] == "budget-detail-1"
        assert raw[2]["text"] == "budget-detail-2"
        return ModelDirective(response="recovered from raw after truncation")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=recovery_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
        max_tool_rounds=4,
    )
    result = runtime.run_turn(
        session_id="budget",
        turn_index=4,
        user_input="recover old exact detail",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=4),
        token_budget=128,
    )

    assert [item.name for item in result.runtime.capability_history] == [
        "list_conversation_summaries",
        "drill_down_conversation",
    ]
    assert result.runtime.response == "recovered from raw after truncation"



def test_long_session_rolls_forward_in_order_without_replacing_raw_dialogue(tmp_path):
    store, index = _world(tmp_path)

    def model(snapshot):
        return ModelDirective(response=f"reply:{snapshot.user_input}")

    def summarize(request):
        return (
            f"session window {request.turn_start}-{request.turn_end}; "
            f"sources={len(request.sources)}"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        round_summary_handler=summarize,
        recent_turn_limit=2,
        summary_chunk_turns=4,
        max_round_summaries_per_turn=1,
    )
    for turn in range(1, 19):
        runtime.run_turn(
            session_id="long-running",
            turn_index=turn,
            user_input=f"long-question-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    rebuilt = ConversationContinuityService(
        store=store,
        index=index,
    ).snapshot(
        session_id="long-running",
        before_turn=19,
        recent_turn_limit=2,
        summary_chunk_turns=4,
    )

    assert [
        (item["turn_start"], item["turn_end"])
        for item in rebuilt.round_summaries
    ] == [(1, 4), (5, 8), (9, 12), (13, 16)]
    assert [item["turn_index"] for item in rebuilt.recent_turns] == [17, 18]
    assert rebuilt.pending_summary is None

    raw = store.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(raw) == 36
    summaries = store.list_payloads(object_type=ObjectType.SUMMARY)
    assert len(summaries) == 4
    assert sum(len(item["source_refs"]) for item in summaries) == 32


def test_token_pressure_can_summarize_before_fixed_turn_chunk(tmp_path):
    store, index = _world(tmp_path)
    requests = []

    def model(snapshot):
        return ModelDirective(response="ok")

    def summarize(request):
        requests.append(request)
        return f"pressure summary {request.turn_start}-{request.turn_end}"

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=12,
        max_round_summaries_per_turn=1,
    )

    long_text = "很长的历史细节-" + ("上下文压力 " * 180)
    runtime.run_turn(
        session_id="token-pressure",
        turn_index=1,
        user_input=long_text + "第一轮",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=1),
        token_budget=256,
    )
    runtime.run_turn(
        session_id="token-pressure",
        turn_index=2,
        user_input=long_text + "第二轮",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=2),
        token_budget=256,
    )
    result = runtime.run_turn(
        session_id="token-pressure",
        turn_index=3,
        user_input="第三轮继续",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=3),
        token_budget=256,
    )

    assert len(result.continuity_summary_commits) == 1
    assert len(requests) == 1
    assert requests[0].turn_start == 1
    assert requests[0].turn_end == 2
    assert len(requests[0].sources) == 4


def test_model_can_search_same_session_summary_before_raw_drilldown(tmp_path):
    store, index = _world(tmp_path)

    def seed_model(snapshot):
        return ModelDirective(response="seed")

    def summarize(request):
        if request.turn_start == 1:
            return "第一阶段讨论了独特词：蓝色火箭，以及早期项目方向。"
        return f"later summary {request.turn_start}-{request.turn_end}"

    seed = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=seed_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
        max_round_summaries_per_turn=1,
    )
    for turn in range(1, 6):
        seed.run_turn(
            session_id="summary-search",
            turn_index=turn,
            user_input=f"seed-{turn}",
            current_topic=None,
            occurred_at=NOW + timedelta(minutes=turn),
        )

    def search_model(snapshot):
        history = snapshot.capability_history
        continuity = snapshot.cockpit["task_context"]["conversation_continuity"]
        assert continuity["summary_search_capability"] == "search_conversation_summaries"
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_conversation_summaries",
                        arguments={"query": "蓝色火箭", "limit": 5},
                    ),
                )
            )
        if len(history) == 1:
            hits = history[-1].data
            assert len(hits) >= 1
            hit = hits[0]
            assert hit["turn_start"] == 1
            assert hit["turn_end"] == 2
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="drill_down_conversation",
                        arguments={
                            "summary_id": hit["object_ref"]["object_id"],
                            "revision": hit["object_ref"]["revision"],
                        },
                    ),
                )
            )
        raw = history[-1].data
        assert raw[0]["text"] == "seed-1"
        assert raw[2]["text"] == "seed-2"
        return ModelDirective(response="found exact old dialogue")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=search_model,
        round_summary_handler=summarize,
        recent_turn_limit=1,
        summary_chunk_turns=2,
        max_tool_rounds=4,
    )
    result = runtime.run_turn(
        session_id="summary-search",
        turn_index=6,
        user_input="我们前面提过蓝色火箭吗？",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=6),
    )

    assert [item.name for item in result.runtime.capability_history] == [
        "search_conversation_summaries",
        "drill_down_conversation",
    ]
    assert result.runtime.response == "found exact old dialogue"


def test_same_session_bare_reference_keeps_recent_continuity_without_cross_session_fallback(tmp_path):
    store, index = _world(tmp_path)
    seen = []

    def model(snapshot):
        seen.append(snapshot.cockpit)
        if snapshot.user_input == "这个。":
            topic = snapshot.cockpit["task_context"]["topic_state"]
            assert topic["continued_from_recent_turn"] is True
            assert topic["antecedent_recall_needed"] is False
            assert topic["history_may_help"] is True
            assert snapshot.cockpit["recent_turns"][-1]["user"]["text"] == "我们先讨论预算上限。"
        return ModelDirective(response="ok")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    runtime.run_turn(
        session_id="same",
        turn_index=1,
        user_input="我们先讨论预算上限。",
        occurred_at=NOW,
    )
    runtime.run_turn(
        session_id="same",
        turn_index=2,
        user_input="这个。",
        occurred_at=NOW + timedelta(minutes=1),
    )

    assert len(seen) == 2



def test_imported_same_owner_cross_session_summary_is_rejected_on_chat_reads(tmp_path):
    store, index = _world(tmp_path)
    source_session = "source-session"
    target_session = "target-session"
    _seed_turns(store, session_id=source_session, count=2, prefix="private-source")
    raw_sources = [
        item
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
        if (item.get("metadata") or {}).get("session_id") == source_session
    ]
    raw_sources.sort(
        key=lambda item: (
            int((item.get("metadata") or {}).get("turn_index", 0)),
            0 if (item.get("metadata") or {}).get("role") == "user" else 1,
        )
    )
    assert len(raw_sources) == 4

    # Simulate a low-level import/forgery: metadata claims target_session while
    # every pinned raw Observation belongs to source_session (same owner).
    generated_at = NOW + timedelta(hours=1)
    summary_id = "sum_forged_same_owner_cross_session"
    summary_ref = ObjectRef(object_id=summary_id, revision=1)
    source_refs = [
        SourceRef(object_id=str(item["object_id"]), revision=int(item["revision"]))
        for item in raw_sources
    ]
    summary = Summary(
        object_id=summary_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(generated_at),
        learned_at=generated_at,
        recorded_at=generated_at,
        source_refs=source_refs,
        created_by="test.imported_conversation_summary",
        summary_time=TemporalExtent.point(generated_at),
        granularity="conversation_round",
        content="FORGED-CROSS-SESSION-SUMMARY-SECRET",
        source_world_revision=store.current_world_revision(),
        coverage={
            "session_id": target_session,
            "turn_start": 1,
            "turn_end": 2,
            "turn_count": 2,
            "source_count": 4,
            "complete": True,
        },
        summary_status=SummaryStatus.CURRENT,
        metadata={
            "dimension": "dim:user_ai_interaction",
            "summary_kind": "conversation_round",
            "session_id": target_session,
            "turn_start": 1,
            "turn_end": 2,
            "raw_drill_down_available": True,
            "synthetic_test_only": True,
        },
    )
    dependencies = [
        Dependency(
            object_id=f"dep_forged_cross_session_{position}",
            subject_id="user_1",
            learned_at=generated_at,
            recorded_at=generated_at,
            created_by="test.imported_conversation_summary",
            dependent_ref=summary_ref,
            dependency_ref=ObjectRef(
                object_id=str(item["object_id"]),
                revision=int(item["revision"]),
            ),
            dependency_type="conversation_round_summary_uses_raw_dialogue",
        )
        for position, item in enumerate(raw_sources)
    ]
    store.commit(
        [summary, *dependencies],
        OperationRequest(
            operation_name="test.import_forged_cross_session_summary",
            expected_world_revision=store.current_world_revision(),
            reason="adversarial fixture for same-owner cross-session Summary provenance",
            idempotency_key="test:forged-same-owner-cross-session-summary",
            source_class=SourceClass.PLATFORM,
        ),
    )
    index.catch_up()

    # Synthetic imported-archive fixtures must remain excluded after a real
    # process boundary, not only while the importing index is still warm.
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    continuity = ConversationContinuityService(store=store, index=index)
    assert continuity.round_summaries(session_id=target_session) == ()
    assert continuity.search_round_summaries(
        session_id=target_session,
        query="FORGED-CROSS-SESSION-SUMMARY-SECRET",
        as_of=generated_at + timedelta(hours=1),
    ) == ()
    with pytest.raises(ValueError, match="rejected by source admission"):
        continuity.drill_down_summary(summary_id)

    # Verify the actual active-chat assembly path also does not expose the
    # imported Summary to the resident model.
    observed_summaries = []

    def model(snapshot):
        visible = tuple(snapshot.cockpit["conversation_summaries"])
        observed_summaries.append(visible)
        assert all(
            item["object_ref"]["object_id"] != summary_id
            for item in visible
        )
        return ModelDirective(response="isolated")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    result = runtime.run_turn(
        session_id=target_session,
        # Turn 3 makes the forged 1-2 summary eligible by time window;
        # only its invalid source closure should keep it out of the model view.
        turn_index=3,
        user_input="continue the target session",
        current_topic=None,
        occurred_at=generated_at + timedelta(hours=1),
    )
    assert result.runtime.response == "isolated"
    assert observed_summaries and observed_summaries[-1] == ()
