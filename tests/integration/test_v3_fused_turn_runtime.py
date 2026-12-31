from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from aios_core.ai_world import (
    AI_SELF_SUBJECT_ID,
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.cleaning import GarbageReviewService, GarbageSourceAdmission
from aios_core.cognition.ai_self import AISelfMindTracker
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import (
    EvidenceCoverage,
    EvidenceSet,
    KnowledgeWindow,
    Observation,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.context.continuity import ConversationContinuityService
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.query.search import MindSearchHit, PromptCardCheck, WorldSearchIndex, _id_token, tokens_for
from aios_core.recommendation.proactive import ProactiveMemoryRecommender
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelCallProvenance, ModelDirective, ModelUsage
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService


NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def test_vertical_slice_proactively_remembers_then_writes_new_turn(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    seed_result = seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="智能索引和智能推荐一定要分开。",
        assistant_text="索引是公共能力，推荐机制调用索引。",
        occurred_at=NOW - timedelta(days=5),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        cards = snapshot.cockpit["memory_cards"]
        assert cards
        refs = {card["object_id"] for card in cards}
        assert seed_result.user_observation_id in refs
        assert seed_result.assistant_observation_id not in refs
        assert any("索引" in card["excerpt"] for card in cards)
        return ModelDirective(response="接着之前的方案：索引继续作为公共能力。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    world_revision_before_turn = store.current_world_revision()
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="继续这个方案",
        current_topic="智能索引",
        occurred_at=NOW,
    )

    assert result.runtime.termination_reason == "responded"
    assert result.recommendation.cards
    # TurnExecution admission is a separate durable commit before the
    # conversation pair. Assert the stable ordering, not a global revision
    # number that changes when pre-turn maintenance records are added.
    assert result.conversation_commit.user_world_revision > world_revision_before_turn
    assert (
        result.conversation_commit.assistant_world_revision
        == result.conversation_commit.user_world_revision + 1
    )
    assert (
        result.conversation_commit.world_revision
        == result.conversation_commit.assistant_world_revision
    )

    page = index.recall_candidates("继续这个方案")
    assert any(hit.object_id == result.conversation_commit.user_observation_id for hit in page.hits)


def test_ingested_conversation_summary_is_readable_by_a_later_chat_turn(tmp_path):
    db = tmp_path / "world-summary-chat-e2e.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    ingestor = ConversationIngestor(store)
    learned_at = NOW - timedelta(days=5)
    ingested = ingestor.commit_turn(
        session_id="synthetic-summary-e2e",
        turn_index=1,
        user_text="synthetic durable recall marker: memory source and summary must stay connected",
        assistant_text="synthetic response confirming the memory source was recorded",
        occurred_at=learned_at,
    )
    index.rebuild()

    summary_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            "synthetic durable recall marker summary: "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
    )
    scheduled = summary_scheduler.run_due(
        now=NOW,
        scales=(SummaryScale.DAY,),
        dimensions=("dim:user_ai_interaction",),
        max_jobs=8,
    )
    assert len(scheduled.commits) == 1
    assert scheduled.failed == ()
    summary_ref = scheduled.commits[0]
    summary_payload = store.get_payload(summary_ref.object_id, revision=summary_ref.revision)
    assert summary_payload["summary_status"] == "current"
    assert {item["object_id"] for item in summary_payload["source_refs"]} >= {
        ingested.user_observation_id,
        ingested.assistant_observation_id,
    }

    index.catch_up()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic later-turn reply"),
    )
    runtime._active_turn_time = NOW
    recalled = runtime._search_world("synthetic durable recall marker", limit=20)
    assert summary_ref.object_id in {item["object_id"] for item in recalled}
    assert ingested.user_observation_id in {item["object_id"] for item in recalled}

    # Reopen the durable World database and rebuild the search index as a fresh
    # process would. Both the derived Summary and its original observation must
    # remain discoverable by a later chat turn without in-memory state.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    restarted_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic post-restart reply"
        ),
    )
    restarted_runtime._active_turn_time = NOW + timedelta(seconds=30)
    restarted_recalled = restarted_runtime._search_world(
        "synthetic durable recall marker",
        limit=20,
    )
    restarted_ids = {item["object_id"] for item in restarted_recalled}
    assert summary_ref.object_id in restarted_ids
    assert ingested.user_observation_id in restarted_ids
    restarted_expand = restarted_runtime._expand_recall(
        "synthetic durable recall marker",
        limit=20,
    )
    restarted_expand_ids = {item["object_id"] for item in restarted_expand}
    assert summary_ref.object_id in restarted_expand_ids
    assert ingested.user_observation_id in restarted_expand_ids

    # Confirm one source as garbage after the Summary is durable. The summary
    # must immediately disappear from both chat retrieval entrances, while
    # the historical knowledge cut before retraction remains reproducible.
    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="Synthetic claim derived from the recall marker.",
            evidence_refs=(ObjectRef(object_id=ingested.user_observation_id, revision=1),),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    garbage_review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = garbage_review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=ingested.user_observation_id, revision=1),),
        candidate_reason="synthetic non-durable recall marker noise",
        submitted_at=NOW + timedelta(minutes=1, seconds=30),
    )
    confirmed = garbage_review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms non-durable noise",
        reviewed_at=NOW + timedelta(minutes=2),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim.claim_id,
        revision=2,
    )
    index.catch_up()

    runtime._active_turn_time = NOW + timedelta(minutes=1)
    historical_search = runtime._search_world("synthetic durable recall marker", limit=20)
    assert summary_ref.object_id in {item["object_id"] for item in historical_search}

    runtime._active_turn_time = NOW + timedelta(minutes=3)
    current_search = runtime._search_world("synthetic durable recall marker", limit=20)
    current_expand = runtime._expand_recall("synthetic durable recall marker", limit=20)
    for hits in (current_search, current_expand):
        current_ids = {item["object_id"] for item in hits}
        assert summary_ref.object_id not in current_ids
        assert ingested.user_observation_id not in current_ids
    assert store.get_payload(summary_ref.object_id, revision=summary_ref.revision)["summary_status"] == "current"
    assert store.get_payload(ingested.user_observation_id, revision=1)["value"].startswith(
        "synthetic durable recall marker"
    )


def test_fused_runtime_proactively_recalls_durable_ai_self_rapport_curve_by_topic(tmp_path):
    db = tmp_path / "runtime-ai-self-recall.db"
    store = SQLiteWorldStore(db)
    learned_now = datetime.now(timezone.utc)
    occurred = learned_now - timedelta(days=1)
    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    promise = tracker.record_promise(
        description="AI-self commits to preserve long-term trust and follow through on delivery.",
        committed_at=occurred,
    )
    points = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points) == 1
    ai_memory = points[0]
    assert ai_memory.source_evidence_set_ref is not None
    assert store.get_payload(promise.promise_id)["subject_id"] == AI_SELF_SUBJECT_ID

    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        if len(snapshot.capability_history) == 0:
            cards = snapshot.cockpit["memory_cards"]
            ai_cards = [
                card for card in cards
                if card["object_id"] == ai_memory.object_id
            ]
            assert len(ai_cards) == 1
            assert ai_cards[0]["dimension"] == "dim:ai_rapport_depth"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "rapport_tier 亲和陪伴", "limit": 8},
                    ),
                )
            )
        if len(snapshot.capability_history) == 1:
            search_result = snapshot.capability_history[-1]
            assert search_result.ok is True
            assert any(
                item["object_id"] == ai_memory.object_id
                and item["dimension"] == "dim:ai_rapport_depth"
                for item in search_result.data
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="request_all_dimensions_projection",
                        arguments={
                            "dimensions": ["dim:ai_rapport_depth"],
                            "window_start": (occurred - timedelta(minutes=1)).isoformat(),
                            "window_end": (learned_now + timedelta(seconds=1)).isoformat(),
                            "query": "rapport_tier 亲和陪伴",
                        },
                    ),
                )
            )
        projection_result = snapshot.capability_history[-1]
        assert projection_result.ok is True
        slices = projection_result.data["slices"]
        projected = [
            item
            for slice_ in slices
            for item in slice_["items"]
            if item["object_id"] == ai_memory.object_id
        ]
        assert len(projected) == 1
        assert projected[0]["subject_id"] == AI_SELF_SUBJECT_ID
        assert projected[0]["dimension"] == "dim:ai_rapport_depth"
        return ModelDirective(response="预取、深搜和多维投影都找到了自己的承诺与信任轨迹。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    runtime._active_turn_time = learned_now + timedelta(seconds=1)
    gate_open, gate_reason = runtime._structured_topic_history_signal(
        "请回顾 rapport_tier 亲和陪伴轨迹。"
    )
    assert gate_open is True
    assert gate_reason == "indexed_current_world_anchor"
    result = runtime.run_turn(
        session_id="ai-self-recall-current-turn",
        turn_index=1,
        user_input="请回顾你自己的 rapport_tier 亲和陪伴轨迹。",
        current_topic="rapport_tier 亲和陪伴",
        occurred_at=learned_now + timedelta(seconds=1),
    )

    assert result.recommendation.cards
    assert any(card.object_id == ai_memory.object_id for card in result.recommendation.cards)
    assert len(result.runtime.capability_history) == 2
    assert result.runtime.response == "预取、深搜和多维投影都找到了自己的承诺与信任轨迹。"


def test_assistant_raw_dialogue_stays_available_to_explicit_search(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    prior = seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="今天先整理桌面。",
        assistant_text="我之前建议把蓝色文件夹放到左边抽屉。",
        occurred_at=NOW - timedelta(days=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        if not snapshot.capability_history:
            assert snapshot.cockpit["memory_cards"] == ()
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "蓝色文件夹", "limit": 5},
                    ),
                )
            )
        search_result = snapshot.capability_history[-1]
        assert search_result.ok is True
        assert any(
            item["object_id"] == prior.assistant_observation_id
            for item in search_result.data
        )
        return ModelDirective(response="我查到了之前 assistant 的原话。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="你之前提到的蓝色文件夹原话是什么？",
        current_topic="蓝色文件夹",
        occurred_at=NOW,
    )

    assert result.recommendation.cards == ()
    assert result.runtime.response == "我查到了之前 assistant 的原话。"



def test_model_can_ignore_empty_prefetch_and_deep_search(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="妈妈生日准备买保温杯，预算三百元。",
        assistant_text="记下了。",
        occurred_at=NOW - timedelta(days=30),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        if not snapshot.capability_history:
            assert snapshot.cockpit["memory_cards"] == ()
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "妈妈生日保温杯", "limit": 5},
                    ),
                )
            )
        search_result = snapshot.capability_history[-1]
        assert search_result.ok is True
        assert any("预算三百元" in item["excerpt"] for item in search_result.data)
        return ModelDirective(response="之前的记录里预算是三百元。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="妈妈生日那个保温杯预算是多少？",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.recommendation.cards == ()
    assert len(result.runtime.capability_history) == 1
    assert result.runtime.response == "之前的记录里预算是三百元。"


def test_model_can_request_all_dimensions_projection(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    objects = [
        Observation(
            object_id="obs_work_runtime",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW - timedelta(hours=4)),
            learned_at=NOW - timedelta(hours=4),
            recorded_at=NOW - timedelta(hours=4),
            created_by="runtime-test",
            source_kind="virtual_life",
            modality="text",
            value="项目今天持续加班。",
            metadata={"dimension": "dim:work"},
        ),
        Observation(
            object_id="obs_sleep_runtime",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW - timedelta(hours=2)),
            learned_at=NOW - timedelta(hours=2),
            recorded_at=NOW - timedelta(hours=2),
            created_by="runtime-test",
            source_kind="virtual_life",
            modality="text",
            value="昨晚入睡明显延后。",
            metadata={"dimension": "dim:sleep"},
        ),
    ]
    store.commit(
        objects,
        OperationRequest(
            operation_name="test.seed.multidim",
            expected_world_revision=0,
            reason="seed runtime projection",
            idempotency_key="seed-runtime-projection",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="request_all_dimensions_projection",
                        arguments={
                            "dimensions": ["dim:work", "dim:sleep"],
                            "window_start": (NOW - timedelta(days=1)).isoformat(),
                            "window_end": NOW.isoformat(),
                        },
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        assert [item["dimension"] for item in result.data["slices"]] == ["dim:work", "dim:sleep"]
        assert "causal_conclusion" not in result.data
        return ModelDirective(response="两个维度都出现了变化，但目前只能确认时间上同时出现，不能直接断言因果。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="我今天整体状态有什么变化？",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.response.startswith("两个维度都出现了变化")
    assert result.runtime.capability_history[0].name == "request_all_dimensions_projection"


def test_model_can_search_then_write_evidence_grounded_claim(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    seed_result = seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="我希望你以后先给我结论，再展开细节。",
        assistant_text="明白，这种反馈我会作为后续沟通依据。",
        occurred_at=NOW - timedelta(days=3),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "先给结论 展开细节", "limit": 5},
                    ),
                )
            )
        if len(snapshot.capability_history) == 1:
            search = snapshot.capability_history[-1]
            assert search.ok is True
            evidence = next(item for item in search.data if item["object_id"] == seed_result.user_observation_id)
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_claim",
                        arguments={
                            "content": "用户偏好先看到结论，再按需展开细节。",
                            "evidence_refs": [
                                {
                                    "object_id": evidence["object_id"],
                                    "revision": evidence["revision"],
                                }
                            ],
                            "confidence": 0.86,
                            "dimension": "dim:ai_user_understanding",
                        },
                    ),
                )
            )

        written = snapshot.capability_history[-1]
        assert written.ok is True
        assert written.data["claim_id"].startswith("clm_")
        return ModelDirective(response="我会按这个偏好来组织后续回答。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="继续。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.response == "我会按这个偏好来组织后续回答。"
    assert [item.name for item in result.runtime.capability_history] == ["search_world", "commit_claim"]

    claim_result = result.runtime.capability_history[-1].data
    claim = store.get_payload(claim_result["claim_id"])
    assert claim["object_type"] == "claim"
    assert claim["content"] == "用户偏好先看到结论，再按需展开细节。"
    assert claim["metadata"]["dimension"] == "dim:ai_user_understanding"


def test_model_can_revise_claim_and_propagate_current_view(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)

    old_obs = Observation(
        object_id="obs_old_preference_runtime",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=20)),
        learned_at=NOW - timedelta(days=20),
        recorded_at=NOW - timedelta(days=20),
        created_by="runtime-revision-test",
        source_kind="conversation",
        modality="text",
        value="我最近每天都喝茶。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    correction = Observation(
        object_id="obs_new_preference_runtime",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="runtime-revision-test",
        source_kind="conversation",
        modality="text",
        value="现在已经改成每天喝咖啡了。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [old_obs, correction],
        OperationRequest(
            operation_name="test.seed.revision.runtime",
            expected_world_revision=0,
            reason="seed revision runtime",
            idempotency_key="seed-revision-runtime",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    writeback = CognitionWritebackService(store=store, index=index)
    old_claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户当前偏好每天喝茶。",
            evidence_refs=(ObjectRef(object_id=old_obs.object_id, revision=1),),
            confidence=0.8,
            dimension="dim:ai_user_understanding",
        ),
        learned_at=NOW - timedelta(days=19),
    )

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {
                                "object_id": old_claim.claim_id,
                                "revision": 1,
                            },
                            "reason": "用户明确更新了当前饮品习惯",
                            "evidence_refs": [
                                {
                                    "object_id": correction.object_id,
                                    "revision": 1,
                                }
                            ],
                            "replacement_content": "用户当前偏好每天喝咖啡。",
                            "confidence": 0.92,
                        },
                    ),
                )
            )
        revised = snapshot.capability_history[-1]
        assert revised.ok is True
        assert revised.data["new_revision"] == 2
        return ModelDirective(response="我已按你现在的习惯更新理解。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="对，之前喝茶，现在改喝咖啡了。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.capability_history[0].name == "revise_claim"
    assert store.get_payload(old_claim.claim_id, revision=1)["content"] == "用户当前偏好每天喝茶。"
    assert store.get_payload(old_claim.claim_id)["content"] == "用户当前偏好每天喝咖啡。"

    current_old = index.recall_candidates("喝茶", object_types=["claim"])
    assert old_claim.claim_id not in {hit.object_id for hit in current_old.hits}

    current_new = index.recall_candidates("每天喝咖啡", object_types=["claim"])
    assert old_claim.claim_id in {hit.object_id for hit in current_new.hits}


def test_resident_model_can_build_and_read_user_understanding_in_unified_ai_world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    evidence_turn = seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="工程细节你自己判断，不要每一步都反过来问我。",
        assistant_text="收到。",
        occurred_at=NOW - timedelta(days=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "工程细节 自己判断", "limit": 5},
                    ),
                )
            )
        if len(history) == 1:
            search = history[-1]
            assert search.ok is True
            evidence = next(
                item for item in search.data
                if item["object_id"] == evidence_turn.user_observation_id
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": "user_understanding",
                            "statement": "用户希望工程细节由AI自行判断，不要把每个实现选择重新抛回给用户。",
                            "evidence_refs": [
                                {
                                    "object_id": evidence["object_id"],
                                    "revision": evidence["revision"],
                                }
                            ],
                            "confidence": 0.95,
                            "scope_key": "collaboration.engineering_autonomy",
                            "tags": ["direct_feedback"],
                        },
                    ),
                )
            )
        if len(history) == 2:
            written = history[-1]
            assert written.ok is True
            assert written.data["domain"] == "user_understanding"
            assert written.data["dimension"] == "dim:ai_user_understanding"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_ai_world",
                        arguments={
                            "domains": ["user_understanding"],
                            "scope_key": "collaboration.engineering_autonomy",
                        },
                    ),
                )
            )

        current = history[-1]
        assert current.ok is True
        assert len(current.data) == 1
        assert "工程细节由AI自行判断" in current.data[0]["statement"]
        return ModelDirective(response="我会直接推进工程实现，只有真正缺少产品目标时才向你确认。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="继续AIOS。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert [
        item.name for item in result.runtime.capability_history
    ] == ["search_world", "commit_ai_world_claim", "read_ai_world"]
    assert result.runtime.response.startswith("我会直接推进工程实现")

    claims = store.list_payloads()
    ai_claims = [
        item for item in claims
        if item.get("object_type") == "claim"
        and (item.get("metadata") or {}).get("ai_domain") == "user_understanding"
    ]
    assert len(ai_claims) == 1
    assert ai_claims[0]["metadata"]["scope_key"] == "collaboration.engineering_autonomy"



def test_runtime_can_create_revise_and_retract_ai_self_world_claim(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id="obs_ai_self_revision_runtime",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="ai-self-revision-runtime-test",
        source_kind="conversation",
        modality="text",
        value="你刚才判断得太快了，之后遇到这种情况先核对事实。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.ai_self_revision.runtime",
            expected_world_revision=0,
            reason="seed AI-self revision evidence",
            idempotency_key="seed-ai-self-revision-runtime",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": "self",
                            "statement": "我在这类判断中应更快给出结论。",
                            "evidence_refs": [
                                {
                                    "object_id": evidence.object_id,
                                    "revision": 1,
                                }
                            ],
                            "confidence": 0.55,
                            "scope_key": "decision_pacing",
                            "tags": ["core_context"],
                        },
                    ),
                )
            )
        if len(history) == 1:
            created = history[-1]
            assert created.ok is True
            assert created.data["subject_id"] == AI_SELF_SUBJECT_ID
            claim_id = created.data["claim"]["claim_id"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {
                                "object_id": claim_id,
                                "revision": 1,
                            },
                            "reason": "用户纠正表明此前自我判断方向相反",
                            "evidence_refs": [
                                {
                                    "object_id": evidence.object_id,
                                    "revision": 1,
                                }
                            ],
                            "replacement_content": "我在这类判断中容易过快下结论，应先核对事实。",
                            "confidence": 0.93,
                        },
                    ),
                )
            )
        if len(history) == 2:
            revised = history[-1]
            assert revised.ok is True
            assert revised.data["mode"] == "revise"
            assert revised.data["new_revision"] == 2
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="retract_claim",
                        arguments={
                            "target_ref": {
                                "object_id": revised.data["claim_id"],
                                "revision": 2,
                            },
                            "reason": "该自我概括证据不足，撤回等待更多真实案例",
                            "evidence_refs": [
                                {
                                    "object_id": evidence.object_id,
                                    "revision": 1,
                                }
                            ],
                        },
                    ),
                )
            )

        retracted = history[-1]
        assert retracted.ok is True
        assert retracted.data["mode"] == "retract"
        assert retracted.data["new_revision"] == 3
        return ModelDirective(response="这条自我判断已撤回，等待更多真实证据。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="ai-self-revision",
        turn_index=1,
        user_input="把刚才那条自我判断纠正掉。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert [item.name for item in result.runtime.capability_history] == [
        "commit_ai_world_claim",
        "revise_claim",
        "retract_claim",
    ]
    claim_id = result.runtime.capability_history[0].data["claim"]["claim_id"]
    assert store.get_payload(claim_id, revision=1)["subject_id"] == AI_SELF_SUBJECT_ID
    assert store.get_payload(claim_id, revision=2)["content"] == (
        "我在这类判断中容易过快下结论，应先核对事实。"
    )
    assert store.get_payload(claim_id, revision=3)["status"] == "retracted"

def test_conflicting_user_evidence_stales_and_recalibrates_ai_self_across_users(tmp_path):
    db = tmp_path / "ai_world_conflict_lifecycle.db"
    store = SQLiteWorldStore(db)
    old_observation = Observation(
        object_id="obs_ai_world_conflict_old_preference",
        subject_id="user_A",
        occurred=TemporalExtent.point(NOW - timedelta(days=2)),
        learned_at=NOW - timedelta(days=2),
        recorded_at=NOW - timedelta(days=2),
        created_by="ai-world-conflict-lifecycle-test",
        source_kind="conversation",
        modality="text",
        value="我之前明确偏好简短回答。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [old_observation],
        OperationRequest(
            operation_name="test.seed.ai_world_conflict_lifecycle.old",
            expected_world_revision=0,
            reason="seed User A's earlier communication preference",
            idempotency_key="ai-world-conflict-lifecycle-old",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service_a = AIWorldCognitionService(
        store=store,
        index=index,
        user_id="user_A",
    )
    user_claim = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户当前偏好简短回答。",
            evidence_refs=(ObjectRef(object_id=old_observation.object_id, revision=1),),
            confidence=0.94,
            scope_key="communication.detail_level",
        ),
        learned_at=NOW - timedelta(days=1),
    )
    calibration = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.CALIBRATION,
            statement="我曾把用户的沟通偏好固定为简短回答，需要根据新反馈持续校准。",
            evidence_refs=(
                ObjectRef(object_id=user_claim.claim.claim_id, revision=1),
                ObjectRef(object_id=old_observation.object_id, revision=1),
            ),
            confidence=0.84,
            scope_key="calibration.communication_detail_level",
        ),
        learned_at=NOW - timedelta(days=1) + timedelta(seconds=1),
    )
    calibration_id = calibration.claim.claim_id
    user_claim_id = user_claim.claim.claim_id

    correction_observation = Observation(
        object_id="obs_ai_world_conflict_new_correction",
        subject_id="user_A",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="ai-world-conflict-lifecycle-test",
        source_kind="conversation",
        modality="text",
        value="我现在明确要求回答更完整详细，不再偏好简短回答。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [correction_observation],
        OperationRequest(
            operation_name="test.seed.ai_world_conflict_lifecycle.correction",
            expected_world_revision=store.current_world_revision(),
            reason="seed User A's newer contradictory direct feedback",
            idempotency_key="ai-world-conflict-lifecycle-correction",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    user_revision = service_a.revise(
        target_ref=ObjectRef(object_id=user_claim_id, revision=1),
        evidence_refs=(ObjectRef(object_id=correction_observation.object_id, revision=1),),
        counter_evidence_refs=(ObjectRef(object_id=old_observation.object_id, revision=1),),
        replacement_statement="用户当前明确要求回答更完整详细，不再偏好简短回答。",
        reason="新的直接反馈与此前的简短回答偏好相反。",
        confidence=0.98,
        changed_at=NOW + timedelta(seconds=1),
    )
    assert user_revision.new_revision == 2
    assert store.get_payload(user_claim_id, revision=1)["content"] == "用户当前偏好简短回答。"
    current_user_claim = store.get_payload(user_claim_id)
    assert current_user_claim["revision"] == 2
    assert current_user_claim["status"] == "active"
    user_counter_ref = current_user_claim["counter_evidence_set_refs"][0]
    user_counter_set = store.get_payload(
        user_counter_ref["object_id"],
        revision=user_counter_ref["revision"],
    )
    assert {
        "object_id": old_observation.object_id,
        "revision": 1,
    } in user_counter_set["member_refs"]

    calibration_v1 = store.get_payload(calibration_id, revision=1)
    calibration_v2 = store.get_payload(calibration_id)
    assert calibration_v1["subject_id"] == AI_SELF_SUBJECT_ID
    assert calibration_v1["status"] == "active"
    assert calibration_v2["revision"] == 2
    assert calibration_v2["status"] == "stale_review_required"
    assert {
        "object_id": user_claim_id,
        "revision": 1,
    } in calibration_v2["metadata"]["stale_due_to_refs"]
    assert (calibration_id, 1) in user_revision.stale_refs

    def user_a_model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {
                                "object_id": calibration_id,
                                "revision": 2,
                            },
                            "reason": "上游用户理解已被新证据修正，重评 AI Self Calibration。",
                            "evidence_refs": [
                                {"object_id": user_claim_id, "revision": 2},
                                {"object_id": correction_observation.object_id, "revision": 1},
                            ],
                            "counter_evidence_refs": [
                                {"object_id": old_observation.object_id, "revision": 1}
                            ],
                            "replacement_content": (
                                "我必须把用户沟通偏好视为随新证据更新的状态；"
                                "用户目前明确要求回答更完整详细，不应继续沿用旧的简短偏好判断。"
                            ),
                            "confidence": 0.97,
                        },
                    ),
                )
            )

        revised = history[-1]
        assert revised.name == "revise_claim"
        assert revised.ok is True
        assert revised.data["claim_id"] == calibration_id
        assert revised.data["previous_revision"] == 2
        assert revised.data["new_revision"] == 3
        return ModelDirective(response="AI Self Calibration 已根据新旧证据重新校准。")

    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=user_a_model,
        subject_id="user_A",
    )
    reevaluation = runtime_a.run_turn(
        session_id="user-a-calibration-review",
        turn_index=1,
        user_input="请重新评估被标记为过时的自我校准记录。",
        current_topic=None,
        occurred_at=NOW + timedelta(seconds=2),
    )
    assert [item.name for item in reevaluation.runtime.capability_history] == ["revise_claim"]
    assert reevaluation.runtime.response == "AI Self Calibration 已根据新旧证据重新校准。"

    calibration_v3 = store.get_payload(calibration_id)
    assert calibration_v3["revision"] == 3
    assert calibration_v3["status"] == "active"
    assert calibration_v3["subject_id"] == AI_SELF_SUBJECT_ID
    assert "更完整详细" in calibration_v3["content"]
    calibration_support_ref = calibration_v3["support_evidence_set_refs"][0]
    calibration_support = store.get_payload(
        calibration_support_ref["object_id"],
        revision=calibration_support_ref["revision"],
    )
    assert calibration_support["metadata"]["ai_world"] is True
    assert calibration_support["metadata"]["ai_domain"] == "calibration"
    assert {
        "object_id": user_claim_id,
        "revision": 2,
    } in calibration_support["member_refs"]
    assert {
        "object_id": correction_observation.object_id,
        "revision": 1,
    } in calibration_support["member_refs"]
    calibration_counter_ref = calibration_v3["counter_evidence_set_refs"][0]
    calibration_counter = store.get_payload(
        calibration_counter_ref["object_id"],
        revision=calibration_counter_ref["revision"],
    )
    assert {
        "object_id": old_observation.object_id,
        "revision": 1,
    } in calibration_counter["member_refs"]

    def user_b_model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_ai_world",
                        arguments={
                            "domains": ["user_understanding", "calibration"],
                            "limit": 50,
                        },
                    ),
                )
            )

        read = history[-1]
        assert read.name == "read_ai_world"
        assert read.ok is True
        assert user_claim_id not in {item["object_id"] for item in read.data}
        shared_calibration = next(
            item for item in read.data if item["object_id"] == calibration_id
        )
        assert shared_calibration["revision"] == 3
        assert shared_calibration["subject_id"] == AI_SELF_SUBJECT_ID
        assert "更完整详细" in shared_calibration["statement"]
        return ModelDirective(response="User B 只读到了共享的 AI Self Calibration。")

    runtime_b = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=user_b_model,
        subject_id="user_B",
    )
    user_b_result = runtime_b.run_turn(
        session_id="user-b-calibration-isolation",
        turn_index=1,
        user_input="读取我的用户理解与 AI Self Calibration。",
        current_topic=None,
        occurred_at=NOW + timedelta(seconds=3),
    )
    assert [item.name for item in user_b_result.runtime.capability_history] == ["read_ai_world"]
    assert user_b_result.runtime.response == "User B 只读到了共享的 AI Self Calibration。"


def test_new_session_loads_only_explicit_core_ai_world_context(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    facts = [
        Observation(
            object_id="obs_core_context_role",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW - timedelta(days=4)),
            learned_at=NOW - timedelta(days=4),
            recorded_at=NOW - timedelta(days=4),
            created_by="core-context-test",
            source_kind="conversation",
            modality="text",
            value="这个项目你要持续执行，不只是给建议。",
            metadata={"dimension": "dim:user_ai_interaction"},
        ),
        Observation(
            object_id="obs_non_core_preference",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW - timedelta(days=3)),
            learned_at=NOW - timedelta(days=3),
            recorded_at=NOW - timedelta(days=3),
            created_by="core-context-test",
            source_kind="conversation",
            modality="text",
            value="我今天比较喜欢短一点的回复。",
            metadata={"dimension": "dim:user_ai_interaction"},
        ),
    ]
    store.commit(
        facts,
        OperationRequest(
            operation_name="test.seed.core_context",
            expected_world_revision=0,
            reason="seed core continuity context",
            idempotency_key="seed-core-context",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    ai_world = AIWorldCognitionService(store=store, index=index)

    ai_world.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.SELF,
            statement="我在这个长期项目中的角色包含持续执行、核验和断点续传。",
            evidence_refs=(ObjectRef(object_id=facts[0].object_id, revision=1),),
            confidence=0.95,
            scope_key="project_role",
            tags=("core_context",),
        ),
        learned_at=NOW - timedelta(days=2),
    )
    ai_world.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="用户今天偏好较短回复。",
            evidence_refs=(ObjectRef(object_id=facts[1].object_id, revision=1),),
            confidence=0.7,
            scope_key="communication.detail_level",
        ),
        learned_at=NOW - timedelta(days=1),
    )

    def model(snapshot):
        continuity = snapshot.cockpit["ai_identity"]
        assert "self" in continuity
        assert continuity["self"][0]["scope_key"] == "project_role"
        assert continuity["user_understanding"] == []
        return ModelDirective(response="继续当前项目主线。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="brand-new-session",
        turn_index=1,
        user_input="继续。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.response == "继续当前项目主线。"


def test_resident_model_can_check_existing_dimensions_then_propose_candidate(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id="obs_dimension_runtime",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="dimension-runtime-test",
        source_kind="virtual_life",
        modality="text",
        value="最近多次学习任务中，用户独立解决复杂问题的能力在变化。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.dimension.runtime",
            expected_world_revision=0,
            reason="seed dimension proposal evidence",
            idempotency_key="seed-dimension-runtime",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_dimensions",
                        arguments={"include_terminal": False},
                    ),
                )
            )
        if len(history) == 1:
            assert history[-1].ok is True
            assert history[-1].data == []
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "学习任务 独立解决 复杂问题", "limit": 5},
                    ),
                )
            )
        if len(history) == 2:
            search = history[-1]
            assert search.ok is True
            source = next(
                item for item in search.data
                if item["object_id"] == evidence.object_id
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="propose_dimension",
                        arguments={
                            "dimension_key": "dim:learning_ability",
                            "name": "学习能力",
                            "description": "长期观察用户独立解决学习任务的能力变化。",
                            "data_shape": "evidence_grounded_cognition_over_time",
                            "evidence_refs": [
                                {
                                    "object_id": source["object_id"],
                                    "revision": source["revision"],
                                }
                            ],
                            "why_existing_dimensions_are_insufficient": "现有事实维度记录单次学习事件，但没有持续能力观察轴。",
                            "continuity_rationale": "后续学习事件和结果可持续更新该观察轴。",
                            "user_value_rationale": "有助于调整教学难度和帮助方式。",
                            "maintenance_cost_rationale": "只记录有证据的变化和总结，不复制原始学习事实。",
                            "confidence": 0.72,
                        },
                    ),
                )
            )

        proposed = history[-1]
        assert proposed.ok is True
        assert proposed.data["lifecycle"] == "candidate"
        return ModelDirective(response="我已把它作为候选观察轴登记，先通过真实运行继续验证。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=4,
    )
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="你觉得长期学习能力值得单独观察吗？",
        current_topic=None,
        occurred_at=NOW,
    )

    assert [
        item.name for item in result.runtime.capability_history
    ] == ["list_dimensions", "search_world", "propose_dimension"]
    definitions = store.list_payloads()
    dynamic = [
        item for item in definitions
        if item.get("object_type") == "dimension_definition"
        and (item.get("metadata") or {}).get("dimension_key") == "dim:learning_ability"
    ]
    assert len(dynamic) == 1
    assert dynamic[0]["lifecycle"] == "candidate"

    # The capability result is the user-facing write receipt; prove that the
    # receipt resolves to a complete durable evidence/derivation graph rather
    # than merely acknowledging a successful tool call.
    proposal_receipt = result.runtime.capability_history[-1].data
    assert proposal_receipt["lifecycle"] == "candidate"
    assert proposal_receipt["dimension_id"] == dynamic[0]["object_id"]
    assert proposal_receipt["dimension_key"] == "dim:learning_ability"
    # The proposal is committed before the assistant output observation, so
    # its receipt revision must be durable and precede the completed turn revision.
    assert 0 < proposal_receipt["world_revision"] < result.conversation_commit.world_revision

    evidence_set = store.get_payload(proposal_receipt["evidence_set_id"])
    assert evidence_set["object_type"] == ObjectType.EVIDENCE_SET.value
    assert evidence_set["purpose"] == "support dimension proposal dim:learning_ability"
    assert evidence_set["member_refs"] == [
        {"object_id": evidence.object_id, "revision": 1}
    ]
    assert evidence_set["support_refs"] == [
        {"object_id": evidence.object_id, "revision": 1}
    ]

    derivation = store.get_payload(proposal_receipt["derivation_id"])
    assert derivation["object_type"] == ObjectType.DIMENSION_DERIVATION.value
    assert derivation["output_dimension_ref"] == {
        "object_id": proposal_receipt["dimension_id"],
        "revision": 1,
    }
    assert derivation["input_refs"] == [
        {"object_id": evidence.object_id, "revision": 1}
    ]
    assert derivation["evidence_set_refs"] == [
        {"object_id": proposal_receipt["evidence_set_id"], "revision": 1}
    ]
    assert dynamic[0]["metadata"]["proposal_evidence_set_ref"] == {
        "object_id": proposal_receipt["evidence_set_id"],
        "revision": 1,
    }

    dependencies = store.list_payloads(
        object_type=ObjectType.DEPENDENCY,
        subject_id="user_1",
    )
    proposal_dependencies = [
        item for item in dependencies
        if item.get("dependency_type") in {
            "dimension_definition_uses_evidence_set",
            "dimension_derivation_uses_evidence_set",
            "dimension_evidence_set_contains_source",
        }
    ]
    assert {
        item["dependency_type"] for item in proposal_dependencies
    } == {
        "dimension_definition_uses_evidence_set",
        "dimension_derivation_uses_evidence_set",
        "dimension_evidence_set_contains_source",
    }
    assert any(
        item["dependent_ref"]["object_id"] == proposal_receipt["dimension_id"]
        and item["dependency_ref"]["object_id"] == proposal_receipt["evidence_set_id"]
        for item in proposal_dependencies
    )
    assert any(
        item["dependent_ref"]["object_id"] == proposal_receipt["derivation_id"]
        and item["dependency_ref"]["object_id"] == proposal_receipt["evidence_set_id"]
        for item in proposal_dependencies
    )
    assert any(
        item["dependent_ref"]["object_id"] == proposal_receipt["evidence_set_id"]
        and item["dependency_ref"]["object_id"] == evidence.object_id
        and item["dependency_ref"]["revision"] == 1
        for item in proposal_dependencies
    )

    # Reopen the same World database and start a fresh runtime. The next chat
    # must be able to retrieve the exact candidate definition that was written
    # by the previous turn, including its evidence pointer and lifecycle.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()

    def follow_up_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_dimensions",
                        arguments={"include_terminal": False},
                    ),
                )
            )
        listed = snapshot.capability_history[-1]
        assert listed.ok is True
        restored = next(
            item for item in listed.data
            if item.get("object_id") == proposal_receipt["dimension_id"]
        )
        assert restored["lifecycle"] == "candidate"
        assert restored["metadata"]["proposal_evidence_set_ref"] == {
            "object_id": proposal_receipt["evidence_set_id"],
            "revision": 1,
        }
        return ModelDirective(response="重启后仍能读取到该候选维度及其证据引用。")

    reopened_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=follow_up_model,
        max_tool_rounds=2,
    )
    follow_up = reopened_runtime.run_turn(
        session_id="current",
        turn_index=2,
        user_input="上次登记的学习能力观察轴现在是什么状态？",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert follow_up.runtime.capability_history[-1].ok is True
    assert "候选维度" in follow_up.runtime.response


def test_resident_model_can_move_candidate_dimension_into_trial(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id="obs_dimension_transition_runtime",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=5)),
        learned_at=NOW - timedelta(days=5),
        recorded_at=NOW - timedelta(days=5),
        created_by="dimension-transition-runtime-test",
        source_kind="virtual_life",
        modality="text",
        value="连续学习记录显示值得继续观察能力变化。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.dimension.transition.runtime",
            expected_world_revision=0,
            reason="seed transition evidence",
            idempotency_key="seed-dimension-transition-runtime",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    candidate = registry.propose(
        DimensionProposalRequest(
            dimension_key="dim:learning_ability",
            name="学习能力",
            description="持续观察学习能力变化。",
            data_shape="evidence_grounded_cognition_over_time",
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="现有事实轴不足以连续表达能力变化。",
            continuity_rationale="后续学习结果可以持续更新。",
            user_value_rationale="可用于调整教学支持。",
            maintenance_cost_rationale="只保留能力变化Claim和Summary。",
            confidence=0.7,
        ),
        proposed_at=NOW - timedelta(days=4),
    )

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_dimensions",
                        arguments={"include_terminal": False},
                    ),
                )
            )
        if len(history) == 1:
            dimensions = history[-1].data
            current = next(
                item for item in dimensions
                if item["object_id"] == candidate.dimension_id
            )
            assert current["lifecycle"] == "candidate"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="transition_dimension",
                        arguments={
                            "dimension_ref": {
                                "object_id": candidate.dimension_id,
                                "revision": 1,
                            },
                            "new_lifecycle": "trial",
                            "reason": "AI决定让该观察轴进入真实运行试用，而不是直接判定为有效。",
                            "evidence_refs": [
                                {
                                    "object_id": evidence.object_id,
                                    "revision": 1,
                                }
                            ],
                        },
                    ),
                )
            )
        transitioned = history[-1]
        assert transitioned.ok is True
        assert transitioned.data["new_lifecycle"] == "trial"
        return ModelDirective(response="先进入试用，继续通过后续真实生活数据验证。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="这个新维度现在应该怎么办？",
        current_topic=None,
        occurred_at=NOW,
    )

    assert [
        item.name for item in result.runtime.capability_history
    ] == ["list_dimensions", "transition_dimension"]
    assert store.get_payload(candidate.dimension_id)["lifecycle"] == "trial"


def test_current_user_input_can_ground_same_turn_goal_task_and_action_proposal(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        catalog_names = {item["name"] for item in snapshot.cockpit["capability_catalog"]}
        assert "propose_action" in catalog_names
        assert "authorize_action" not in catalog_names
        assert "record_outcome" not in catalog_names

        current_ref = snapshot.cockpit["task_context"]["current_user_observation_ref"]
        history = snapshot.capability_history

        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="propose_goal",
                        arguments={
                            "source_type": "user_explicit",
                            "title": "发送项目周报",
                            "description": "按用户本轮要求把确认后的项目周报发送给团队。",
                            "evidence_refs": [current_ref],
                            "confidence": 0.99,
                            "success_criteria": ["团队收到确认后的项目周报"],
                        },
                    ),
                )
            )

        if len(history) == 1:
            goal = history[-1].data
            assert goal["status"] == "proposed"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="transition_goal",
                        arguments={
                            "goal_ref": {
                                "object_id": goal["goal_id"],
                                "revision": goal["revision"],
                            },
                            "new_status": "active",
                            "reason": "用户在当前会话明确提出该目标。",
                            "evidence_refs": [current_ref],
                        },
                    ),
                )
            )

        if len(history) == 2:
            goal = history[-1].data
            assert goal["status"] == "active"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="create_task",
                        arguments={
                            "title": "发送确认后的项目周报",
                            "task_type": "immediate",
                            "reason_refs": [current_ref],
                            "goal_ref": {
                                "object_id": goal["goal_id"],
                                "revision": goal["revision"],
                            },
                            "initial_state": "ready",
                            "priority": 80,
                        },
                    ),
                )
            )

        if len(history) == 3:
            task = history[-1].data
            assert task["state"] == "ready"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="transition_task",
                        arguments={
                            "task_ref": {
                                "object_id": task["task_id"],
                                "revision": task["revision"],
                            },
                            "new_state": "running",
                            "reason": "开始准备执行用户明确要求的发送任务。",
                            "evidence_refs": [current_ref],
                        },
                    ),
                )
            )

        if len(history) == 4:
            task = history[-1].data
            assert task["state"] == "running"
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="propose_action",
                        arguments={
                            "task_ref": {
                                "object_id": task["task_id"],
                                "revision": task["revision"],
                            },
                            "action_type": "send_team_message",
                            "payload": {
                                "channel": "team",
                                "document": "weekly-report",
                            },
                            "expected_outcome": "团队收到确认后的项目周报",
                            "evidence_refs": [current_ref],
                        },
                    ),
                )
            )

        action = history[-1].data
        assert action["revision"] == 1
        assert store.get_payload(action["action_id"])["action_status"] == "proposed"
        return ModelDirective(
            response="发送动作已经形成提案，等待独立授权层批准后才能真正执行。"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        max_tool_rounds=8,
    )
    result = runtime.run_turn(
        session_id="same-turn-p12",
        turn_index=1,
        user_input="把我确认后的项目周报发给团队。",
        current_topic="项目周报",
        occurred_at=NOW,
    )

    assert [
        item.name for item in result.runtime.capability_history
    ] == [
        "propose_goal",
        "transition_goal",
        "create_task",
        "transition_task",
        "propose_action",
    ]
    current_user_ref = result.context.task_context["current_user_observation_ref"]
    user_payload = store.get_payload(
        current_user_ref["object_id"],
        revision=current_user_ref["revision"],
    )
    assert user_payload["value"] == "把我确认后的项目周报发给团队。"

    actions = [
        item
        for item in store.list_payloads()
        if item.get("object_type") == "action"
    ]
    assert len(actions) == 1
    assert actions[0]["action_status"] == "proposed"
    assert actions[0]["metadata"]["authorization_required"] is True



def test_user_interaction_model_call_is_metered_outside_world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(
            response="收到。",
            usage=ModelUsage(
                input_tokens=13,
                output_tokens=2,
                total_tokens=15,
                provider="openai",
                model="test-model",
                request_id="resp_user_meter",
            ),
        ),
    )
    result = runtime.run_turn(
        session_id="meter-session",
        turn_index=1,
        user_input="测试计量。",
        current_topic=None,
        occurred_at=NOW,
    )

    rows = runtime.metering.list_model_calls(subject_id="user_1")
    assert len(rows) == 1
    assert rows[0].execution_class == "user_interaction"
    assert rows[0].session_id == "meter-session"
    assert rows[0].wake_id is None
    assert rows[0].total_tokens == 15
    assert rows[0].provider_request_id == "resp_user_meter"

    # The model call is metered between user-ingest and assistant writeback without
    # creating an extra world commit of its own.
    assert rows[0].world_revision == result.conversation_commit.user_world_revision
    assert result.conversation_commit.assistant_world_revision == (
        result.conversation_commit.user_world_revision + 1
    )


def test_user_interaction_unknown_usage_is_metered_with_provider_identity(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(
            response="收到。",
            provenance=ModelCallProvenance(
                provider="openai",
                model="test-model",
                request_id="resp_user_unknown_usage",
            ),
        ),
    )
    runtime.run_turn(
        session_id="meter-unknown-session",
        turn_index=1,
        user_input="测试未知 usage 计量。",
        current_topic=None,
        occurred_at=NOW,
    )

    rows = runtime.metering.list_model_calls(subject_id="user_1")
    assert len(rows) == 1
    assert rows[0].execution_class == "user_interaction"
    assert rows[0].provider == "openai"
    assert rows[0].model == "test-model"
    assert rows[0].provider_request_id == "resp_user_unknown_usage"
    assert rows[0].usage_complete is False
    assert rows[0].input_tokens is None
    assert rows[0].output_tokens is None
    assert rows[0].total_tokens is None



def test_self_contained_current_utterance_does_not_prefetch_cross_session_history(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    seed.commit_turn(
        session_id="old",
        turn_index=1,
        user_text="我以前比较过红色和绿色的包装。",
        assistant_text="那是旧话题。",
        occurred_at=NOW - timedelta(days=14),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        topic = snapshot.cockpit["task_context"]["topic_state"]
        assert topic["antecedent_recall_needed"] is False
        assert topic["history_may_help"] is False
        assert snapshot.cockpit["memory_cards"] == ()
        return ModelDirective(response="按当前明确表达处理。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="new",
        turn_index=1,
        user_input="我喜欢这个颜色：深蓝色。请把它作为当前偏好记录。",
        occurred_at=NOW,
    )

    assert result.recommendation.cards == ()
    assert result.recommendation.reason == "current_topic_does_not_need_history"



def test_read_ai_world_runtime_capability_does_not_cross_user_subject(tmp_path):
    db = tmp_path / "c15_runtime_subject_isolation.db"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id="obs_c15_runtime_user_a",
        subject_id="user_A",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="c15-runtime-subject-isolation",
        source_kind="conversation",
        modality="text",
        value="User A private preference evidence.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.c15.runtime.subject_isolation",
            expected_world_revision=0,
            reason="seed User A AI-world evidence",
            idempotency_key="c15-runtime-subject-isolation-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service_a = AIWorldCognitionService(
        store=store,
        index=index,
        user_id="user_A",
    )
    private_claim = service_a.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="User A private preference must not enter User B runtime.",
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
            confidence=0.95,
            scope_key="c15.private.preference",
        ),
        learned_at=NOW - timedelta(hours=12),
    )

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_ai_world",
                        arguments={"domains": ["user_understanding"], "limit": 50},
                    ),
                )
            )
        read_result = snapshot.capability_history[-1]
        assert read_result.ok is True
        assert private_claim.claim.claim_id not in {
            item["object_id"] for item in read_result.data
        }
        assert read_result.data == []
        return ModelDirective(response="User B runtime remained subject-isolated.")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_B",
    )
    result = runtime.run_turn(
        session_id="c15-user-b-session",
        turn_index=1,
        user_input="读取我的长期认知。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.response == "User B runtime remained subject-isolated."


def test_cg001_historical_runtime_cut_excludes_late_search_and_exact_inspect(tmp_path):
    """A T1 execution must not observe a fact first learned at T2 > T1."""
    db = tmp_path / "cg001_historical_runtime_cut.db"
    store = SQLiteWorldStore(db)
    t1 = NOW
    t2 = NOW + timedelta(hours=1)
    late = Observation(
        object_id="obs_cg001_late_historical_fact",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=2)),
        learned_at=t2,
        recorded_at=t2,
        created_by="test:cg001",
        source_kind="conversation",
        modality="text",
        value="cg001 late temporal marker alpha",
        metadata={"dimension": "dim:cg001"},
    )
    store.commit(
        [late],
        OperationRequest(
            operation_name="test.cg001.seed_late_historical_fact",
            expected_world_revision=0,
            reason="seed a fact learned after the historical execution cut",
            idempotency_key="test-cg001-late-historical-fact",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "cg001 late temporal marker alpha", "limit": 5},
                    ),
                )
            )
        if len(history) == 1:
            search = history[-1]
            assert search.ok is True
            assert late.object_id not in {
                item["object_id"] for item in search.data
            }
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": late.object_id, "revision": 1},
                    ),
                )
            )
        exact = history[-1]
        assert exact.ok is False
        return ModelDirective(response="historical cut held")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="cg001-historical",
        turn_index=1,
        user_input="check historical state",
        current_topic=None,
        occurred_at=t1,
    )

    assert result.runtime.response == "historical cut held"


def test_cg001_current_time_control_keeps_current_fact_visible(tmp_path):
    """The read cut must not hide facts known at an ordinary current-time turn."""
    db = tmp_path / "cg001_current_control.db"
    store = SQLiteWorldStore(db)
    now = NOW + timedelta(hours=2)
    current = Observation(
        object_id="obs_cg001_current_fact",
        subject_id="user_1",
        occurred=TemporalExtent.point(now),
        learned_at=now,
        recorded_at=now,
        created_by="test:cg001",
        source_kind="conversation",
        modality="text",
        value="cg001 current temporal marker beta",
        metadata={"dimension": "dim:cg001"},
    )
    store.commit(
        [current],
        OperationRequest(
            operation_name="test.cg001.seed_current_fact",
            expected_world_revision=0,
            reason="seed a fact known at the current execution cut",
            idempotency_key="test-cg001-current-fact",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "cg001 current temporal marker beta", "limit": 5},
                    ),
                )
            )
        if len(history) == 1:
            search = history[-1]
            assert search.ok is True
            assert current.object_id in {
                item["object_id"] for item in search.data
            }
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": current.object_id, "revision": 1},
                    ),
                )
            )
        exact = history[-1]
        assert exact.ok is True
        assert exact.data["object_id"] == current.object_id
        return ModelDirective(response="current cut held")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="cg001-current",
        turn_index=1,
        user_input="check current state",
        current_topic=None,
        occurred_at=now,
    )

    assert result.runtime.response == "current cut held"


def test_cg001_exact_read_fails_closed_for_missing_or_corrupt_learned_at(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "cg001_corrupt_learned_at.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: ModelDirective(silence=True),
    )
    runtime._active_turn_time = NOW

    payloads = {
        "missing": {
            "object_id": "missing",
            "revision": 1,
            "object_type": "observation",
            "subject_id": "user_1",
        },
        "corrupt": {
            "object_id": "corrupt",
            "revision": 1,
            "object_type": "observation",
            "subject_id": "user_1",
            "learned_at": "not-a-timestamp",
        },
    }

    monkeypatch.setattr(
        store,
        "get_payload",
        lambda object_id, revision=None, **kwargs: dict(payloads[str(object_id)]),
    )

    with pytest.raises(ValueError):
        runtime._inspect_world_object("missing", revision=1)
    with pytest.raises(ValueError):
        runtime._inspect_world_object("corrupt", revision=1)

    runtime._active_turn_time = None


def test_cg001_historical_ai_world_reads_preserve_latest_knowable_revision(tmp_path):
    """Historical cognition reads expose rev1 known at T1, not the T2 replacement."""
    db = tmp_path / "cg001_ai_world_revision_cut.db"
    store = SQLiteWorldStore(db)
    t1 = NOW
    t2 = NOW + timedelta(hours=1)

    initial_evidence = Observation(
        object_id="obs_cg001_aiworld_initial",
        subject_id="user_1",
        occurred=TemporalExtent.point(t1 - timedelta(hours=1)),
        learned_at=t1 - timedelta(hours=1),
        recorded_at=t1 - timedelta(hours=1),
        created_by="test:cg001",
        source_kind="conversation",
        modality="text",
        value="cg001 historical preference initially prefers tea",
        metadata={"dimension": "dim:user_ai_interaction", "role": "user"},
    )
    correction = Observation(
        object_id="obs_cg001_aiworld_correction",
        subject_id="user_1",
        occurred=TemporalExtent.point(t1 - timedelta(days=1)),
        learned_at=t2,
        recorded_at=t2,
        created_by="test:cg001",
        source_kind="conversation",
        modality="text",
        value="cg001 late correction now prefers coffee",
        metadata={"dimension": "dim:user_ai_interaction", "role": "user"},
    )
    store.commit(
        [initial_evidence, correction],
        OperationRequest(
            operation_name="test.cg001.seed.aiworld.revision_cut",
            expected_world_revision=0,
            reason="seed early evidence and a later-learned correction",
            idempotency_key="test-cg001-aiworld-revision-cut",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = AIWorldCognitionService(store=store, index=index)
    original = service.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="cg001 historical cognition rev1 prefers tea",
            evidence_refs=(ObjectRef(object_id=initial_evidence.object_id, revision=1),),
            confidence=0.9,
            scope_key="cg001.temporal.preference",
            tags=("core_context",),
        ),
        learned_at=t1 - timedelta(minutes=30),
    )
    claim_id = original.claim.claim_id
    service.revise(
        target_ref=ObjectRef(object_id=claim_id, revision=1),
        evidence_refs=(ObjectRef(object_id=correction.object_id, revision=1),),
        replacement_statement="cg001 late cognition rev2 prefers coffee",
        reason="later evidence changed the preference",
        changed_at=t2,
    )
    index.catch_up()

    def model(snapshot):
        history = snapshot.capability_history
        identity = str(snapshot.cockpit["ai_identity"])
        assert "historical cognition rev1 prefers tea" in identity
        assert "late cognition rev2 prefers coffee" not in identity

        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "historical cognition rev1 prefers tea",
                            "limit": 10,
                        },
                    ),
                )
            )
        if len(history) == 1:
            search = history[-1]
            assert search.ok is True
            historical_hit = next(
                item for item in search.data
                if item["object_id"] == claim_id
            )
            assert historical_hit["revision"] == 1
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="read_ai_world",
                        arguments={
                            "domains": ["user_understanding"],
                            "scope_key": "cg001.temporal.preference",
                            "limit": 10,
                        },
                    ),
                )
            )
        if len(history) == 2:
            read = history[-1]
            assert read.ok is True
            assert len(read.data) == 1
            assert read.data[0]["object_id"] == claim_id
            assert read.data[0]["revision"] == 1
            assert "prefers tea" in read.data[0]["statement"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_world_object",
                        arguments={"object_id": claim_id},
                    ),
                )
            )

        exact = history[-1]
        assert exact.ok is True
        assert exact.data["object_id"] == claim_id
        assert exact.data["revision"] == 1
        assert "prefers tea" in exact.data["content"]
        return ModelDirective(response="historical cognition stayed on rev1")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="cg001-aiworld-history",
        turn_index=1,
        user_input="read the historical cognition cut",
        current_topic=None,
        occurred_at=t1,
    )

    assert result.runtime.response == "historical cognition stayed on rev1"

def test_dimension_summary_source_admission_is_forwarded_into_scheduler(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)

    def source_admission(_object_id, _object_type, _payload):
        return False

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="ok"),
        dimension_summary_handler=lambda _prepared: "summary",
        source_admission=source_admission,
    )

    assert runtime.dimension_summary_scheduler is not None
    assert runtime.dimension_summary_scheduler.service.source_admission is source_admission

def test_confirmed_garbage_is_hidden_from_chat_recall_and_projection_but_historical_cut_remains(tmp_path):
    db = tmp_path / "memory-admission-runtime.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    noise_time = NOW + timedelta(minutes=10)
    noise = Observation(
        object_id="obs_chat_garbage_admission",
        subject_id="user_1",
        occurred=TemporalExtent.point(noise_time),
        learned_at=noise_time,
        recorded_at=noise_time,
        created_by="memory-admission-runtime-test",
        source_kind="test_external",
        modality="text",
        value="商城广告推送：限时促销，无长期价值",
        metadata={"dimension": "dim:note"},
    )
    store.commit(
        [noise],
        OperationRequest(
            operation_name="test.seed_chat_garbage",
            expected_world_revision=store.current_world_revision(),
            reason="seed a source which is later confirmed as garbage",
            idempotency_key="chat-garbage-admission-seed",
            source_class=SourceClass.USER,
        ),
    )
    index.rebuild()

    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim = writeback.commit_claim(
        ClaimWriteRequest(
            content="用户收到了一条商城广告推送。",
            evidence_refs=(ObjectRef(object_id=noise.object_id, revision=1),),
            confidence=1.0,
            dimension="dim:note",
        ),
        learned_at=NOW + timedelta(minutes=11),
    )
    garbage_review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = garbage_review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=noise.object_id, revision=1),),
        candidate_reason="synthetic advertisement noise for independent review",
        submitted_at=NOW + timedelta(minutes=16),
    )
    confirmed = garbage_review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms non-durable advertisement noise",
        reviewed_at=NOW + timedelta(minutes=20),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert confirmed.retraction_claim_ref == ObjectRef(
        object_id=claim.claim_id,
        revision=2,
    )
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="ok"),
    )

    # At a knowledge cut before the retract, the source remains visible.
    runtime._active_turn_time = NOW + timedelta(minutes=15)
    historical_hits = runtime._search_world("商城广告推送", limit=20)
    assert any(item["object_id"] == noise.object_id for item in historical_hits)

    # At the current cut, direct search, proactive topic recall and ALL_DIMENSIONS
    # all share the durable source-admission boundary.
    runtime._active_turn_time = NOW + timedelta(minutes=30)
    current_hits = runtime._search_world("商城广告推送", limit=20)
    assert noise.object_id not in {item["object_id"] for item in current_hits}

    recommendation = runtime.recommender.recommend(
        current_topic="商城广告推送",
        subject_id="user_1",
        as_of=runtime._active_turn_time,
    )
    assert noise.object_id not in {card.object_id for card in recommendation.cards}

    projection = runtime._request_all_dimensions_projection(
        dimensions=("dim:note",),
        window_start=NOW.isoformat(),
        window_end=(NOW + timedelta(days=1)).isoformat(),
        query="商城广告推送",
    )
    projected_ids = {
        item["object_id"]
        for slice_ in projection["slices"]
        for item in slice_["items"]
    }
    assert noise.object_id not in projected_ids

def test_t2_prime_automatically_persists_user_relationship_and_ai_self_with_correct_evidence(tmp_path):
    db = tmp_path / "world-t2-prime.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    user_input = "我长期维护 AIOS 多维记忆系统；我们约定工程推进前先核验证据。"
    assistant_text = "我承诺后续工程任务中先核实证据，再自主处理实现细节。"

    def extractor(user_text: str, assistant_reply: str):
        assert user_text == user_input
        assert assistant_reply == assistant_text
        return [
            {
                "domain": AIWorldDomain.USER_UNDERSTANDING.value,
                "statement": "用户长期维护 AIOS 多维记忆系统。",
                "confidence": 0.96,
                "tags": ["core_context"],
            },
            {
                "domain": AIWorldDomain.RELATIONSHIP.value,
                "statement": "双方约定工程推进前先核验证据。",
                "confidence": 0.94,
                "tags": ["core_context"],
            },
            {
                "domain": AIWorldDomain.SELF.value,
                "statement": "我会在后续工程任务中先核实证据，再自主处理实现细节。",
                "confidence": 0.95,
                "tags": ["core_context"],
            },
        ]

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response=assistant_text),
        durable_fact_extractor=extractor,
    )
    result = runtime.run_turn(
        session_id="t2-prime",
        turn_index=1,
        user_input=user_input,
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.durable_fact_extraction_error is None
    assert len(result.extracted_durable_facts) == 3

    user_claims = store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id="user_1",
    )
    self_claims = store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id=AI_SELF_SUBJECT_ID,
    )
    claims_by_domain = {
        item["metadata"]["ai_domain"]: item
        for item in [*user_claims, *self_claims]
        if item.get("metadata", {}).get("ai_world") is True
    }
    assert set(claims_by_domain) >= {
        AIWorldDomain.USER_UNDERSTANDING.value,
        AIWorldDomain.RELATIONSHIP.value,
        AIWorldDomain.SELF.value,
    }

    user_ref = result.conversation_commit.user_observation_id
    assistant_ref = result.conversation_commit.assistant_observation_id
    expected_sources = {
        AIWorldDomain.USER_UNDERSTANDING.value: {user_ref},
        AIWorldDomain.RELATIONSHIP.value: {user_ref, assistant_ref},
        AIWorldDomain.SELF.value: {user_ref, assistant_ref},
    }
    for domain, expected in expected_sources.items():
        claim = claims_by_domain[domain]
        evidence_ref = claim["support_evidence_set_refs"][0]
        evidence = store.get_payload(
            evidence_ref["object_id"],
            revision=evidence_ref["revision"],
        )
        actual = {ref["object_id"] for ref in evidence["member_refs"]}
        assert actual == expected
        if domain == AIWorldDomain.SELF.value:
            assert claim["subject_id"] == AI_SELF_SUBJECT_ID
        else:
            assert claim["subject_id"] == "user_1"


def test_t2_prime_core_context_is_loaded_by_a_later_new_session(tmp_path):
    """T2' durable cognition must be read into a later session's model context."""
    db = tmp_path / "world-t2-prime-cross-session.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    first_user = "我长期维护 AIOS 多维记忆；我们约定执行前先核验证据。"
    first_assistant = "我承诺先核验来源、接口和测试，再继续工程推进。"
    second_assistant = "收到，我会基于已持久化的合作约定继续处理。"
    facts = [
        {
            "domain": AIWorldDomain.USER_UNDERSTANDING.value,
            "statement": "用户长期维护 AIOS 多维记忆系统。",
            "confidence": 0.96,
            "tags": ["core_context"],
        },
        {
            "domain": AIWorldDomain.RELATIONSHIP.value,
            "statement": "双方约定工程执行前先核验证据。",
            "confidence": 0.94,
            "tags": ["core_context"],
        },
        {
            "domain": AIWorldDomain.SELF.value,
            "statement": "我会先核验来源、接口和测试，再推进工程任务。",
            "confidence": 0.95,
            "tags": ["core_context"],
        },
    ]
    extraction_calls = 0
    snapshots = []

    def extractor(user_text: str, assistant_reply: str):
        nonlocal extraction_calls
        extraction_calls += 1
        if extraction_calls == 1:
            assert user_text == first_user
            assert assistant_reply == first_assistant
            return facts
        return []

    def model(snapshot):
        snapshots.append(snapshot)
        if len(snapshots) == 1:
            return ModelDirective(response=first_assistant)

        identity = snapshot.cockpit["ai_identity"]
        expected_domains = {
            AIWorldDomain.USER_UNDERSTANDING.value,
            AIWorldDomain.RELATIONSHIP.value,
            AIWorldDomain.SELF.value,
        }
        assert expected_domains <= set(identity)
        for domain in expected_domains:
            assert identity[domain], f"missing core-context memory for {domain}"

        stored_user_claims = store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="user_1",
        )
        stored_self_claims = store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        claims_by_domain = {
            item["metadata"]["ai_domain"]: item
            for item in [*stored_user_claims, *stored_self_claims]
            if item.get("metadata", {}).get("ai_world") is True
        }
        for domain in expected_domains:
            loaded_ids = {item["object_id"] for item in identity[domain]}
            assert claims_by_domain[domain]["object_id"] in loaded_ids
            expected_subject = (
                AI_SELF_SUBJECT_ID
                if domain == AIWorldDomain.SELF.value
                else "user_1"
            )
            assert claims_by_domain[domain]["subject_id"] == expected_subject

        return ModelDirective(response=second_assistant)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        durable_fact_extractor=extractor,
    )
    first = runtime.run_turn(
        session_id="t2-prime-write-session",
        turn_index=1,
        user_input=first_user,
        current_topic=None,
        occurred_at=NOW,
    )
    assert first.durable_fact_extraction_error is None
    assert len(first.extracted_durable_facts) == 3

    first_user_ref = first.conversation_commit.user_observation_id
    first_assistant_ref = first.conversation_commit.assistant_observation_id
    user_claims = store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id="user_1",
    )
    self_claims = store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id=AI_SELF_SUBJECT_ID,
    )
    claims_by_domain = {
        item["metadata"]["ai_domain"]: item
        for item in [*user_claims, *self_claims]
        if item.get("metadata", {}).get("ai_world") is True
    }
    expected_evidence = {
        AIWorldDomain.USER_UNDERSTANDING.value: {first_user_ref},
        AIWorldDomain.RELATIONSHIP.value: {first_user_ref, first_assistant_ref},
        AIWorldDomain.SELF.value: {first_user_ref, first_assistant_ref},
    }
    for domain, expected_refs in expected_evidence.items():
        claim = claims_by_domain[domain]
        evidence_ref = claim["support_evidence_set_refs"][0]
        evidence = store.get_payload(
            evidence_ref["object_id"],
            revision=evidence_ref["revision"],
        )
        assert {ref["object_id"] for ref in evidence["member_refs"]} == expected_refs

    # A different session proves continuity comes from World, not the rolling chat buffer.
    second = runtime.run_turn(
        session_id="t2-prime-read-session",
        turn_index=1,
        user_input="继续推进刚才的工程主线。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=5),
    )
    assert second.runtime.response == second_assistant
    assert extraction_calls == 2
    assert len(snapshots) == 2


def test_ai_self_dimension_is_revised_and_loaded_in_a_later_session(tmp_path):
    db = tmp_path / "world-ai-self-maintenance.sqlite"
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    seed = ingestor.commit_turn(
        session_id="ai-self-maintenance-evidence",
        turn_index=1,
        user_text="你上次判断太快了，之后遇到类似情况先核对事实。",
        assistant_text="我会先给出结论，再核验。",
        occurred_at=NOW - timedelta(minutes=10),
    )
    index = WorldSearchIndex(db, store=store)
    index.catch_up()
    claim_id = None
    model_calls = 0
    revised_statement = "我在类似判断中容易过快下结论，应先核对事实。"

    def model(snapshot):
        nonlocal claim_id, model_calls
        model_calls += 1
        history = snapshot.capability_history
        if model_calls == 1:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": "self",
                            "statement": "我在类似判断中应更快给出结论。",
                            "evidence_refs": [
                                {"object_id": seed.user_observation_id, "revision": 1},
                                {"object_id": seed.assistant_observation_id, "revision": 1},
                            ],
                            "confidence": 0.62,
                            "scope_key": "judgment.pacing",
                            "tags": ["core_context"],
                        },
                    ),
                )
            )
        if model_calls == 2:
            created = history[-1]
            assert created.ok is True
            claim_id = created.data["claim"]["claim_id"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="revise_claim",
                        arguments={
                            "target_ref": {"object_id": claim_id, "revision": 1},
                            "reason": "用户提供了直接纠正，修订模型自身的判断习惯认知。",
                            "evidence_refs": [
                                {"object_id": seed.user_observation_id, "revision": 1},
                                {"object_id": seed.assistant_observation_id, "revision": 1},
                            ],
                            "replacement_content": revised_statement,
                            "confidence": 0.94,
                        },
                    ),
                )
            )
        if model_calls == 3:
            revised = history[-1]
            assert revised.ok is True
            assert revised.data["new_revision"] == 2
            return ModelDirective(response="我已修订自身维度中的判断习惯。")

        # The new session must receive the latest active AI-Self claim from World.
        self_items = snapshot.cockpit["ai_identity"][AIWorldDomain.SELF.value]
        current = next(item for item in self_items if item["object_id"] == claim_id)
        assert current["revision"] == 2
        assert current["subject_id"] == AI_SELF_SUBJECT_ID
        assert current["dimension"] == "dim:ai_self"
        assert current["statement"] == revised_statement
        return ModelDirective(response="我会按修订后的自我认知先核实证据。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    first = runtime.run_turn(
        session_id="ai-self-maintenance-write",
        turn_index=1,
        user_input="请根据刚才的纠正维护你的自我认知。",
        current_topic=None,
        occurred_at=NOW,
    )
    assert first.runtime.response == "我已修订自身维度中的判断习惯。"
    second = runtime.run_turn(
        session_id="ai-self-maintenance-read",
        turn_index=1,
        user_input="继续处理工程任务。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert second.runtime.response == "我会按修订后的自我认知先核实证据。"
    assert model_calls == 4
    assert store.get_payload(claim_id)["revision"] == 2
    assert store.get_payload(claim_id)["subject_id"] == AI_SELF_SUBJECT_ID


def test_model_initiated_ai_self_inspection_respects_turn_knowledge_cutoff(tmp_path):
    db = tmp_path / "ai-self-inspection-cutoff.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    future_promise = tracker.record_promise(
        description="未来才会作出的工程承诺，不应出现在当前历史回放。",
        committed_at=NOW + timedelta(days=1),
    )

    def model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="inspect_ai_self_mind",
                        arguments={},
                    ),
                )
            )
        inspection = snapshot.capability_history[-1]
        assert inspection.ok is True
        assert inspection.data["ai_self_subject"] == AI_SELF_SUBJECT_ID
        assert inspection.data["outstanding_promises"] == []
        assert inspection.data["rapport_score"] == 0.5
        return ModelDirective(response="历史时点没有看到未来才产生的承诺。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    result = runtime.run_turn(
        session_id="ai-self-historical-inspection",
        turn_index=1,
        user_input="检查当前时点的 AI Self 状态。",
        current_topic=None,
        occurred_at=NOW,
    )

    assert result.runtime.response == "历史时点没有看到未来才产生的承诺。"
    assert store.get_payload(future_promise.promise_id)["subject_id"] == AI_SELF_SUBJECT_ID


def test_prompt_card_guard_is_wired_before_the_model_and_subject_scoped(tmp_path, monkeypatch):
    db = tmp_path / "prompt_guard_wiring.db"
    store = SQLiteWorldStore(db)
    seed = ConversationIngestor(store)
    seed.commit_turn(
        session_id="history",
        turn_index=1,
        user_text="智能索引和智能推荐一定要分开。",
        assistant_text="索引是公共能力，推荐机制调用索引。",
        occurred_at=NOW - timedelta(days=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    checked = []

    def refuse_card(object_id, revision, object_type, **kwargs):
        checked.append((object_id, revision, object_type, kwargs))
        return PromptCardCheck(ok=False, reason="test_rejected")

    monkeypatch.setattr(index, "check_prompt_card", refuse_card)

    def model(snapshot):
        assert snapshot.cockpit["memory_cards"] == ()
        assert snapshot.cockpit["guard_rejections"]
        assert snapshot.cockpit["guard_rejections"][0]["reason"] == "test_rejected"
        return ModelDirective(response="已拒绝过期记忆卡，但本轮仍可正常回答。")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    result = runtime.run_turn(
        session_id="current",
        turn_index=1,
        user_input="继续这个方案",
        current_topic="智能索引",
        occurred_at=NOW,
    )

    assert result.runtime.response == "已拒绝过期记忆卡，但本轮仍可正常回答。"
    assert checked
    assert all(
        item[3]["allowed_subject_ids"] == ("user_1", AI_SELF_SUBJECT_ID)
        for item in checked
    )
    assert all("expected_subject_id" not in item[3] for item in checked)
    assert all(item[3]["as_of"] == NOW for item in checked)


def test_prompt_card_guard_allows_only_explicit_user_and_ai_self_owners(tmp_path):
    db = tmp_path / "prompt_guard_owner_allowlist.sqlite"
    store = SQLiteWorldStore(db)

    user_memory = Observation(
        object_id="obs:prompt-guard:user-one",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:prompt_guard_owner_allowlist",
        source_kind="test",
        modality="text",
        value="Synthetic user-owned prompt guard memory.",
        metadata={"dimension": "dim:prompt_guard"},
    )
    foreign_memory = Observation(
        object_id="obs:prompt-guard:user-two",
        subject_id="user_2",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:prompt_guard_owner_allowlist",
        source_kind="test",
        modality="text",
        value="Synthetic private third-party prompt guard memory.",
        metadata={"dimension": "dim:prompt_guard"},
    )
    store.commit(
        [user_memory],
        OperationRequest(
            operation_name="test.seed_prompt_guard_user_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed the current user's synthetic prompt card",
            idempotency_key="test:prompt-guard-user-world",
            source_class=SourceClass.USER,
        ),
    )
    store.commit(
        [foreign_memory],
        OperationRequest(
            operation_name="test.seed_prompt_guard_foreign_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed a separate unauthorized synthetic third-party World",
            idempotency_key="test:prompt-guard-foreign-world",
            source_class=SourceClass.USER,
        ),
    )
    ai_self_memory = Observation(
        object_id="obs:prompt-guard:ai-self",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:prompt_guard_owner_allowlist",
        source_kind="ai_self_mind",
        modality="text",
        value="Synthetic AI Self prompt guard memory.",
        metadata={"dimension": "dim:prompt_guard"},
    )
    store.commit(
        [ai_self_memory],
        OperationRequest(
            operation_name="test.seed_prompt_guard_ai_self_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed the explicitly authorized AI Self prompt card",
            idempotency_key="test:prompt-guard-ai-self-world",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    allowed = ("user_1", AI_SELF_SUBJECT_ID)

    def check(object_id, *, allowed_subject_ids=allowed, expected_subject_id=None):
        return index.check_prompt_card(
            object_id,
            1,
            ObjectType.OBSERVATION.value,
            allowed_subject_ids=allowed_subject_ids,
            expected_subject_id=expected_subject_id,
            as_of=NOW,
        )

    assert check(user_memory.object_id).ok is True
    assert check(ai_self_memory.object_id).ok is True
    rejected = check(foreign_memory.object_id)
    assert rejected.ok is False
    assert rejected.reason == "subject_mismatch"
    assert check(
        ai_self_memory.object_id,
        expected_subject_id="user_1",
    ).reason == "subject_mismatch"
    assert check(
        ai_self_memory.object_id,
        allowed_subject_ids=("user_1", " "),
    ).reason == "invalid_subject"
    assert check(
        ai_self_memory.object_id,
        allowed_subject_ids=(),
    ).reason == "invalid_subject"

    # Reinterpretation rows have no World payload of their own. The prompt guard
    # must authorize the pinned target owner, not blindly accept the annotation ID.
    with index._connect() as conn:
        conn.executemany(
            "INSERT INTO search_annotations("
            "annotation_id, target_object_id, target_object_type, "
            "reinterpretation_claim, is_invalidating, created_at, created_by, dimension"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "annotation:prompt-guard:ai-self",
                    ai_self_memory.object_id,
                    ObjectType.OBSERVATION.value,
                    "Synthetic annotation on authorized AI Self evidence.",
                    0,
                    NOW.isoformat(),
                    "test:prompt_guard_owner_allowlist",
                    "dim:prompt_guard",
                ),
                (
                    "annotation:prompt-guard:user-two",
                    foreign_memory.object_id,
                    ObjectType.OBSERVATION.value,
                    "Synthetic annotation targeting an unauthorized third-party World.",
                    0,
                    NOW.isoformat(),
                    "test:prompt_guard_owner_allowlist",
                    "dim:prompt_guard",
                ),
            ],
        )
    annotation_allowed = index.check_prompt_card(
        "annotation:prompt-guard:ai-self",
        1,
        "reinterpretation",
        allowed_subject_ids=allowed,
        as_of=NOW,
    )
    assert annotation_allowed.ok is True
    annotation_rejected = index.check_prompt_card(
        "annotation:prompt-guard:user-two",
        1,
        "reinterpretation",
        allowed_subject_ids=allowed,
        as_of=NOW,
    )
    assert annotation_rejected.ok is False
    assert annotation_rejected.reason == "subject_mismatch"


def test_memory_mainline_ingest_clean_write_summary_restart_chat_dual_owner(tmp_path):
    """Exercise the memory mainline as one synthetic, restart-safe World flow."""
    db = tmp_path / "memory-mainline-vertical-slice.sqlite"
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store)
    noise_at = NOW - timedelta(days=12)
    durable_at = NOW - timedelta(days=10)

    noise_turn = ingestor.commit_turn(
        session_id="memory-mainline-synthetic",
        turn_index=1,
        user_text=(
            "synthetic transient notice: a one-off expired promotion "
            "with no lasting relevance"
        ),
        assistant_text="I will retain the original source while reviewing the derived claim.",
        occurred_at=noise_at,
    )
    durable_turn = ingestor.commit_turn(
        session_id="memory-mainline-synthetic",
        turn_index=2,
        user_text=(
            "synthetic durable memory closure marker: the user is developing a "
            "multi-dimensional memory system and wants source evidence preserved."
        ),
        assistant_text=(
            "I should ground future memory maintenance in pinned evidence, "
            "keep User and AI Self separate, and verify recall after restart."
        ),
        occurred_at=durable_at,
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    # Clean the transient input before summary generation. The first pass only
    # records a candidate; the explicit second pass retracts the derived Claim,
    # never deletes the raw Observation.
    noise_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="Synthetic claim: the user received a transient expired promotion.",
            evidence_refs=(
                ObjectRef(object_id=noise_turn.user_observation_id, revision=1),
            ),
            confidence=0.99,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=noise_at + timedelta(minutes=1),
    )
    garbage_review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = garbage_review.submit_candidate(
        claim_ref=ObjectRef(object_id=noise_claim.claim_id, revision=1),
        record_refs=(
            ObjectRef(object_id=noise_turn.user_observation_id, revision=1),
        ),
        candidate_reason="synthetic independent review: one-off expired notification",
        submitted_at=noise_at + timedelta(minutes=2),
    )
    confirmed = garbage_review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms this is non-durable noise",
        reviewed_at=noise_at + timedelta(minutes=3),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert store.get_payload(noise_claim.claim_id)[ "status" ] == "retracted"
    assert store.get_payload(
        noise_turn.user_observation_id, revision=1
    )["value"].startswith("synthetic transient notice")

    # The resident model uses the actual capability surface to write both its
    # User Understanding and AI Self cognition, plus a candidate dimension.
    turn_at = NOW - timedelta(days=5)

    def proposal_model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_dimensions",
                        arguments={"include_terminal": False},
                    ),
                )
            )
        if len(history) == 1:
            assert history[-1].ok is True
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "synthetic durable memory closure marker pinned evidence",
                            "limit": 20,
                        },
                    ),
                )
            )
        if len(history) == 2:
            search = history[-1]
            assert search.ok is True
            source = next(
                item for item in search.data
                if item["object_id"] == durable_turn.user_observation_id
            )
            user_ref = {
                "object_id": source["object_id"],
                "revision": source["revision"],
            }
            assistant_ref = {
                "object_id": durable_turn.assistant_observation_id,
                "revision": 1,
            }
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": "user_understanding",
                            "statement": (
                                "The user maintains a multi-dimensional memory system "
                                "and requires durable, evidence-backed continuity."
                            ),
                            "evidence_refs": [user_ref],
                            "confidence": 0.96,
                            "scope_key": "memory.mainline",
                            "tags": ["core_context"],
                        },
                    ),
                    CapabilityCall(
                        name="commit_ai_world_claim",
                        arguments={
                            "domain": "self",
                            "statement": (
                                "I must preserve provenance, maintain both User and AI Self "
                                "memory, and verify later-turn recall after restart."
                            ),
                            "evidence_refs": [user_ref, assistant_ref],
                            "confidence": 0.95,
                            "scope_key": "memory.mainline",
                            "tags": ["core_context"],
                        },
                    ),
                    CapabilityCall(
                        name="propose_dimension",
                        arguments={
                            "dimension_key": "dim:learning_ability",
                            "name": "学习能力",
                            "description": "基于长期、可核验学习结果观察用户学习能力变化。",
                            "data_shape": "evidence_grounded_cognition_over_time",
                            "evidence_refs": [user_ref],
                            "why_existing_dimensions_are_insufficient": (
                                "单次交互事实轴不能表达跨时间的学习能力变化。"
                            ),
                            "continuity_rationale": (
                                "后续学习事件与结果可以持续补充该观察轴。"
                            ),
                            "user_value_rationale": (
                                "有助于调整长期学习支持和反馈方式。"
                            ),
                            "maintenance_cost_rationale": (
                                "只保存有依据的能力变化与总结，不复制原始来源。"
                            ),
                            "confidence": 0.78,
                        },
                    ),
                )
            )
        assert len(history) == 5
        assert all(item.ok for item in history)
        assert [item.name for item in history] == [
            "list_dimensions",
            "search_world",
            "commit_ai_world_claim",
            "commit_ai_world_claim",
            "propose_dimension",
        ]
        return ModelDirective(
            response=(
                "Synthetic User and AI Self memory was written with pinned evidence."
            )
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=proposal_model,
        max_tool_rounds=4,
    )
    written = runtime.run_turn(
        session_id="memory-mainline-write",
        turn_index=1,
        user_input="Please maintain the durable memory dimensions from this evidence.",
        current_topic=None,
        occurred_at=turn_at,
    )
    assert written.runtime.termination_reason == "responded"
    writes = written.runtime.capability_history
    user_claim_id = writes[2].data["claim"]["claim_id"]
    self_claim_id = writes[3].data["claim"]["claim_id"]
    dimension_receipt = writes[4].data
    assert store.get_payload(user_claim_id)["subject_id"] == "user_1"
    assert store.get_payload(self_claim_id)["subject_id"] == AI_SELF_SUBJECT_ID
    assert dimension_receipt["lifecycle"] == "candidate"
    assert store.get_payload(dimension_receipt["dimension_id"])["lifecycle"] == "candidate"

    # Summary maintenance discovers both owners independently. The garbage
    # source is excluded before publication; User and AI Self never cross-fold.
    index.catch_up()
    summary_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic summary for {prepared.subject_id} {prepared.dimension}: "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    dimensions = (
        "dim:user_ai_interaction",
        "dim:ai_user_understanding",
        "dim:ai_self",
    )
    scheduled = summary_scheduler.run_due(
        now=NOW,
        scales=(SummaryScale.DAY,),
        dimensions=dimensions,
        max_jobs=12,
    )
    assert scheduled.failed == ()
    summaries = store.list_payloads(object_type=ObjectType.SUMMARY)
    interaction_summaries = [
        item for item in summaries
        if item["subject_id"] == "user_1"
        and item.get("metadata", {}).get("dimension") == "dim:user_ai_interaction"
        and item.get("summary_status") == "current"
    ]
    durable_turn_ids = {
        durable_turn.user_observation_id,
        durable_turn.assistant_observation_id,
    }
    interaction_summary = next(
        item for item in interaction_summaries
        if durable_turn_ids <= {
            ref["object_id"] for ref in item["source_refs"]
        }
    )
    user_summary = next(
        item for item in summaries
        if item["subject_id"] == "user_1"
        and item.get("metadata", {}).get("dimension") == "dim:ai_user_understanding"
        and item.get("summary_status") == "current"
        and user_claim_id in {ref["object_id"] for ref in item["source_refs"]}
    )
    self_summary = next(
        item for item in summaries
        if item["subject_id"] == AI_SELF_SUBJECT_ID
        and item.get("metadata", {}).get("dimension") == "dim:ai_self"
        and item.get("summary_status") == "current"
        and self_claim_id in {ref["object_id"] for ref in item["source_refs"]}
    )
    assert all(
        noise_turn.user_observation_id not in {
            ref["object_id"] for ref in item["source_refs"]
        }
        for item in interaction_summaries
    )
    interaction_sources = {
        item["object_id"] for item in interaction_summary["source_refs"]
    }
    assert durable_turn.user_observation_id in interaction_sources
    assert durable_turn.assistant_observation_id in interaction_sources
    assert noise_turn.user_observation_id not in interaction_sources
    assert user_summary["subject_id"] == "user_1"
    assert self_summary["subject_id"] == AI_SELF_SUBJECT_ID
    assert user_claim_id in {
        item["object_id"] for item in user_summary["source_refs"]
    }
    assert self_claim_id in {
        item["object_id"] for item in self_summary["source_refs"]
    }

    # A clean restart and a new chat must read the candidate dimension, the
    # summaries, and both AI-world owners from the durable World, not process state.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()

    def recall_model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="list_dimensions",
                        arguments={"include_terminal": False},
                    ),
                )
            )
        if len(history) == 1:
            assert history[-1].ok is True
            candidate = next(
                item for item in history[-1].data
                if item["object_id"] == dimension_receipt["dimension_id"]
            )
            assert candidate["lifecycle"] == "candidate"
            assert candidate["metadata"]["proposal_evidence_set_ref"]["object_id"] == (
                dimension_receipt["evidence_set_id"]
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "synthetic durable memory closure marker",
                            "limit": 30,
                        },
                    ),
                )
            )
        if len(history) == 2:
            recalled = history[-1]
            assert recalled.ok is True
            recalled_ids = {item["object_id"] for item in recalled.data}
            assert interaction_summary["object_id"] in recalled_ids
            assert durable_turn.user_observation_id in recalled_ids
            assert noise_turn.user_observation_id not in recalled_ids

            identity = snapshot.cockpit["ai_identity"]
            user_identity = identity[AIWorldDomain.USER_UNDERSTANDING.value]
            self_identity = identity[AIWorldDomain.SELF.value]
            assert any(item["object_id"] == user_claim_id for item in user_identity)
            assert any(item["object_id"] == self_claim_id for item in self_identity)
            assert all(item["subject_id"] == "user_1" for item in user_identity)
            assert all(item["subject_id"] == AI_SELF_SUBJECT_ID for item in self_identity)
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={
                            "query": "synthetic transient notice expired promotion",
                            "limit": 20,
                        },
                    ),
                )
            )
        assert len(history) == 3
        noise_recall = history[-1]
        assert noise_recall.ok is True
        noise_ids = {item["object_id"] for item in noise_recall.data}
        assert noise_turn.user_observation_id not in noise_ids
        assert noise_claim.claim_id not in noise_ids
        return ModelDirective(
            response=(
                "After restart, durable memory is available and confirmed noise stays excluded."
            ),
        )

    restarted_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=recall_model,
        max_tool_rounds=4,
    )
    later_chat = restarted_runtime.run_turn(
        session_id="memory-mainline-read-after-restart",
        turn_index=1,
        user_input="After restart, retrieve the durable memory and tell me what persisted.",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert later_chat.runtime.termination_reason == "responded"
    assert later_chat.runtime.response.startswith("After restart")



def test_run_turn_rejects_blank_user_input_before_persisting_or_calling_model(tmp_path):
    db = tmp_path / "blank-runtime-input.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    model_calls = []

    def model(_snapshot):
        model_calls.append(True)
        return ModelDirective(response="must not be called")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
    )
    world_revision_before_turn = store.current_world_revision()
    with pytest.raises(ValueError, match="user_input must be non-blank text"):
        runtime.run_turn(
            session_id="blank-runtime-input",
            turn_index=1,
            user_input=" \t\n ",
            current_topic=None,
            occurred_at=NOW,
        )

    assert model_calls == []
    assert store.current_world_revision() == world_revision_before_turn
    assert store.list_payloads(object_type=ObjectType.OBSERVATION) == []



def test_restart_auto_chat_recommends_ai_self_summary_without_manual_search(tmp_path):
    """A fresh runtime must inject an authorized durable summary before model inference."""
    db = tmp_path / "restart-auto-ai-self-summary.sqlite"
    store = SQLiteWorldStore(db)
    memory_at = NOW - timedelta(days=5)
    ai_memory = Observation(
        object_id="obs:ai-self:restart-auto-summary-anchor",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(memory_at),
        learned_at=memory_at,
        recorded_at=memory_at,
        created_by="test:restart_auto_ai_self_summary",
        source_kind="ai_self_mind",
        modality="text",
        value=(
            "Synthetic AI Self evidence provenance calibration principle: "
            "preserve source anchors while revising reasoning after mistakes."
        ),
        metadata={"dimension": "dim:ai_self"},
    )
    store.commit(
        [ai_memory],
        OperationRequest(
            operation_name="test.seed_restart_auto_ai_self_summary",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic AI Self source for automatic post-restart recall",
            idempotency_key="restart-auto-ai-self-summary-source",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    foreign_memory = Observation(
        object_id="obs:user-two:restart-auto-summary-private",
        subject_id="user_2",
        occurred=TemporalExtent.point(memory_at),
        learned_at=memory_at,
        recorded_at=memory_at,
        created_by="test:restart_auto_ai_self_summary_foreign",
        source_kind="test_private",
        modality="text",
        value=(
            "Synthetic private evidence provenance calibration principle "
            "from an unlisted user World."
        ),
        metadata={"dimension": "dim:private"},
    )
    store.commit(
        [foreign_memory],
        OperationRequest(
            operation_name="test.seed_restart_auto_ai_self_summary_foreign",
            expected_world_revision=store.current_world_revision(),
            reason="seed an explicitly unauthorized World for isolation regression",
            idempotency_key="restart-auto-ai-self-summary-foreign",
            source_class=SourceClass.USER,
        ),
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            "Synthetic AI Self evidence provenance calibration summary: "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
        source_subject_ids=(AI_SELF_SUBJECT_ID,),
        enable_daily_digest=False,
    )
    scheduled = scheduler.run_due(
        now=NOW,
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_self",),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    ai_self_summaries = store.list_payloads(
        object_type=ObjectType.SUMMARY,
        subject_id=AI_SELF_SUBJECT_ID,
    )
    summary = next(
        item for item in ai_self_summaries
        if item.get("metadata", {}).get("dimension") == "dim:ai_self"
        and item.get("summary_status") == "current"
    )
    assert ai_memory.object_id in {
        ref["object_id"] for ref in summary["source_refs"]
    }

    # Reopen both durable World and derived index, exactly as a fresh runtime would.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    observed = {}

    def model(snapshot):
        cards = snapshot.cockpit["memory_cards"]
        card_ids = {card["object_id"] for card in cards}
        observed["card_ids"] = card_ids
        observed["topic_state"] = snapshot.cockpit["task_context"]["topic_state"]
        assert summary["object_id"] in card_ids
        assert foreign_memory.object_id not in card_ids
        assert observed["topic_state"]["history_may_help"] is True
        return ModelDirective(response="The durable AI Self summary was automatically recalled.")

    runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=model,
    )
    result = runtime.run_turn(
        session_id="restart-auto-ai-self-summary-chat",
        turn_index=1,
        user_input=(
            "Before, we discussed the AI Self evidence provenance calibration "
            "principle. Let's revisit it."
        ),
        occurred_at=NOW,
    )

    assert result.runtime.termination_reason == "responded"
    assert result.runtime.response == "The durable AI Self summary was automatically recalled."
    assert summary["object_id"] in observed["card_ids"]
    assert foreign_memory.object_id not in observed["card_ids"]

def test_search_world_returns_guarded_projection_annotation_without_world_payload(tmp_path):
    db = tmp_path / "runtime-annotation-recall.sqlite"
    store = SQLiteWorldStore(db)
    occurred = NOW - timedelta(minutes=5)
    target = Observation(
        object_id="obs_runtime_annotation_target",
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred),
        learned_at=occurred,
        recorded_at=occurred,
        created_by="test.runtime_annotation",
        source_kind="test_external",
        modality="text",
        value="synthetic annotation recall marker",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [target],
        OperationRequest(
            operation_name="test.seed_runtime_annotation_target",
            expected_world_revision=store.current_world_revision(),
            reason="seed a synthetic target for projection annotation retrieval",
            idempotency_key="test:runtime-annotation-target",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    annotation_id = "ann_runtime_annotation_projection"
    annotation_text = "Synthetic reinterpretation: preserve the evidence provenance marker."
    annotation_time = NOW - timedelta(minutes=1)
    annotation_us = int(annotation_time.timestamp() * 1_000_000)
    with index._connect() as conn:
        conn.execute(
            "INSERT INTO search_annotations "
            "(annotation_id, target_object_id, target_object_type, reinterpretation_claim, "
            "is_invalidating, created_at, created_by, dimension) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                annotation_id,
                target.object_id,
                "observation",
                annotation_text,
                0,
                annotation_time.isoformat(),
                "test.runtime_annotation",
                "dim:user_ai_interaction",
            ),
        )
        # Mirror the rebuildable annotation projection consumed by both
        # recall_candidates/hybrid_recall and search_mind.
        conn.execute(
            "INSERT INTO search_doc(object_id, revision, haystack, excerpt) "
            "VALUES (?, 1, ?, ?)",
            (annotation_id, annotation_text.lower(), annotation_text[:200]),
        )
        conn.execute(
            "INSERT INTO search_occurred(object_id, revision, subject_id, object_type, "
            "occurred_start_us, occurred_end_us, dimension) "
            "VALUES (?, 1, ?, 'reinterpretation', ?, ?, ?)",
            (
                annotation_id,
                "user_1",
                annotation_us,
                annotation_us,
                "dim:user_ai_interaction",
            ),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO search_postings(token, object_id, revision) "
            "VALUES (?, ?, 1)",
            [
                (token, annotation_id)
                for token in (
                    *tokens_for(annotation_text),
                    _id_token("ref", target.object_id),
                    _id_token("ent", target.object_id),
                )
            ],
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="ok"),
    )
    runtime._active_turn_time = NOW
    hits = runtime._search_world("synthetic annotation recall marker", limit=20)
    hit_ids = {item["object_id"] for item in hits}

    assert target.object_id in hit_ids
    assert annotation_id in hit_ids
    annotation_hit = next(item for item in hits if item["object_id"] == annotation_id)
    assert annotation_hit["object_type"] == "reinterpretation"

    expanded = runtime._expand_recall(
        "synthetic annotation recall marker",
        limit=20,
    )
    expanded_ids = {item["object_id"] for item in expanded}
    assert target.object_id in expanded_ids
    assert annotation_id in expanded_ids

    timeline = runtime._search_timeline(
        (NOW - timedelta(hours=1)).isoformat(),
        NOW.isoformat(),
        query="synthetic annotation recall marker",
        limit=20,
    )
    timeline_ids = {item["object_id"] for item in timeline}
    assert target.object_id in timeline_ids
    assert annotation_id in timeline_ids

    focused = runtime._focus_entity(
        target.object_id,
        query="synthetic annotation recall marker",
        limit=20,
    )
    focused_ids = {item["object_id"] for item in focused}
    assert target.object_id in focused_ids
    assert annotation_id in focused_ids

def test_runtime_annotation_admission_rejects_foreign_retracted_and_invalidated_targets(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "runtime-annotation-boundaries.sqlite"
    store = SQLiteWorldStore(db)

    def commit(payload, key, source_class=SourceClass.USER):
        store.commit(
            [payload],
            OperationRequest(
                operation_name=f"test.seed_{key}",
                expected_world_revision=store.current_world_revision(),
                reason="seed one synthetic annotation-admission boundary",
                idempotency_key=f"test:{key}",
                source_class=source_class,
            ),
        )

    def observation(object_id, subject_id, text):
        return Observation(
            object_id=object_id,
            subject_id=subject_id,
            occurred=TemporalExtent.point(NOW - timedelta(minutes=10)),
            learned_at=NOW - timedelta(minutes=10),
            recorded_at=NOW - timedelta(minutes=10),
            created_by="test.runtime_annotation_boundaries",
            source_kind="test_external",
            modality="text",
            value=text,
            metadata={"dimension": "dim:user_ai_interaction"},
        )

    active = observation(
        "obs_runtime_annotation_active",
        "user_1",
        "synthetic active annotation target",
    )
    foreign = observation(
        "obs_runtime_annotation_foreign",
        "user_2",
        "synthetic foreign annotation target",
    )
    retracted_v1 = observation(
        "obs_runtime_annotation_retracted",
        "user_1",
        "synthetic target later retracted",
    )
    invalidated = observation(
        "obs_runtime_annotation_invalidated",
        "user_1",
        "synthetic target invalidated by a correction",
    )
    garbage_target = observation(
        "obs_runtime_annotation_confirmed_garbage",
        "user_1",
        "synthetic_test_only confirmed garbage annotation target",
    )
    for payload, key in (
        (active, "runtime-annotation-active"),
        (foreign, "runtime-annotation-foreign"),
        (retracted_v1, "runtime-annotation-retracted-v1"),
        (invalidated, "runtime-annotation-invalidated"),
    ):
        commit(
            payload,
            key,
            SourceClass.USER,
        )
    retracted_v2 = retracted_v1.model_copy(
        update={
            "revision": 2,
            "status": "retracted",
            "learned_at": NOW - timedelta(minutes=2),
            "recorded_at": NOW - timedelta(minutes=2),
        }
    )
    commit(retracted_v2, "runtime-annotation-retracted-v2")
    commit(
        garbage_target,
        "runtime-annotation-confirmed-garbage",
        SourceClass.SENSOR,
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    garbage_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only claim used to confirm a garbage source",
            evidence_refs=(ObjectRef(object_id=garbage_target.object_id, revision=1),),
            confidence=0.91,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=NOW - timedelta(minutes=8),
    )
    garbage_review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    garbage_candidate = garbage_review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(ObjectRef(object_id=garbage_target.object_id, revision=1),),
        candidate_reason="synthetic_test_only confirmed garbage source",
        submitted_at=NOW - timedelta(minutes=5),
    )
    garbage_review.review_candidate(
        candidate_ref=garbage_candidate,
        decision="confirm",
        reason="synthetic_test_only independent confirmation",
        reviewed_at=NOW - timedelta(minutes=4),
        reviewer_id="synthetic-test-reviewer",
    )
    index.catch_up()
    annotations = [
        (
            "ann_runtime_annotation_active",
            active.object_id,
            0,
            "Synthetic active reinterpretation.",
        ),
        (
            "ann_runtime_annotation_foreign",
            foreign.object_id,
            0,
            "Must not cross into a third-party owner.",
        ),
        (
            "ann_runtime_annotation_retracted",
            retracted_v1.object_id,
            0,
            "Must not survive a retracted target.",
        ),
        (
            "ann_runtime_annotation_stale",
            invalidated.object_id,
            0,
            "Must not survive another invalidating annotation.",
        ),
        (
            "ann_runtime_annotation_correction",
            invalidated.object_id,
            1,
            "This correction marker must not enter ordinary search or prompt.",
        ),
        (
            "ann_runtime_annotation_garbage",
            garbage_target.object_id,
            0,
            "This annotation must not surface its confirmed-garbage target.",
        ),
    ]
    annotation_subjects = {
        active.object_id: "user_1",
        foreign.object_id: "user_2",
        retracted_v1.object_id: "user_1",
        invalidated.object_id: "user_1",
        garbage_target.object_id: "user_1",
    }
    annotation_time = NOW - timedelta(minutes=1)
    annotation_us = int(annotation_time.timestamp() * 1_000_000)
    with index._connect() as conn:
        conn.executemany(
            "INSERT INTO search_annotations "
            "(annotation_id, target_object_id, target_object_type, reinterpretation_claim, "
            "is_invalidating, created_at, created_by, dimension) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    annotation_id,
                    target_id,
                    "observation",
                    f"{claim} synthetic annotation boundary marker",
                    is_invalidating,
                    annotation_time.isoformat(),
                    "test.runtime_annotation_boundaries",
                    "dim:user_ai_interaction",
                )
                for annotation_id, target_id, is_invalidating, claim in annotations
            ],
        )
        for annotation_id, target_id, _is_invalidating, claim in annotations:
            annotation_text = f"{claim} synthetic annotation boundary marker"
            owner = annotation_subjects[target_id]
            conn.execute(
                "INSERT INTO search_doc(object_id, revision, haystack, excerpt) "
                "VALUES (?, 1, ?, ?)",
                (annotation_id, annotation_text.lower(), annotation_text[:200]),
            )
            conn.execute(
                "INSERT INTO search_occurred(object_id, revision, subject_id, object_type, "
                "occurred_start_us, occurred_end_us, dimension) "
                "VALUES (?, 1, ?, 'reinterpretation', ?, ?, ?)",
                (
                    annotation_id,
                    owner,
                    annotation_us,
                    annotation_us,
                    "dim:user_ai_interaction",
                ),
            )
            tokens = {
                *tokens_for(annotation_text),
                _id_token("sub", owner),
                _id_token("ref", target_id),
                _id_token("ent", target_id),
                _id_token("anno", annotation_id),
                _id_token("dim", "dim:user_ai_interaction"),
            }
            conn.executemany(
                "INSERT OR IGNORE INTO search_postings(token, object_id, revision) "
                "VALUES (?, ?, 1)",
                [(token, annotation_id) for token in sorted(tokens)],
            )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="ok"),
    )
    runtime._active_turn_time = NOW

    def hit(annotation_id, subject_id):
        return MindSearchHit(
            object_id=annotation_id,
            revision=1,
            object_type="reinterpretation",
            subject_id=subject_id,
            score=10,
            dimension="dim:user_ai_interaction",
            excerpt="synthetic annotation hit",
            is_annotation=True,
        )

    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_active", "user_1")
    ) is True
    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_foreign", "user_2")
    ) is False
    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_retracted", "user_1")
    ) is False
    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_stale", "user_1")
    ) is False
    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_correction", "user_1")
    ) is False
    assert runtime._search_hit_is_admitted(
        hit("ann_runtime_annotation_garbage", "user_1")
    ) is False

    # Prompt delivery repeats validation after candidate selection.
    def prompt_card(annotation_id):
        return SimpleNamespace(
            object_id=annotation_id,
            revision=1,
            object_type="reinterpretation",
        )

    assert runtime._recommendation_delivery_guard(
        prompt_card("ann_runtime_annotation_active"),
        as_of=NOW,
    ).ok is True
    for rejected_id in (
        "ann_runtime_annotation_foreign",
        "ann_runtime_annotation_retracted",
        "ann_runtime_annotation_stale",
        "ann_runtime_annotation_correction",
        "ann_runtime_annotation_garbage",
    ):
        assert runtime._recommendation_delivery_guard(
            prompt_card(rejected_id),
            as_of=NOW,
        ).ok is False

    expected = {
        active.object_id,
        "ann_runtime_annotation_active",
    }
    search_world_ids = {
        item["object_id"]
        for item in runtime._search_world("synthetic", limit=20)
    }
    expand_ids = {
        item["object_id"]
        for item in runtime._expand_recall("synthetic", limit=20)
    }
    timeline_ids = {
        item["object_id"]
        for item in runtime._search_timeline(
            (NOW - timedelta(hours=1)).isoformat(),
            NOW.isoformat(),
            query="synthetic",
            limit=20,
        )
    }
    focus_active_ids = {
        item["object_id"]
        for item in runtime._focus_entity(
            active.object_id,
            query="active reinterpretation",
            limit=20,
        )
    }
    focus_invalidated_ids = {
        item["object_id"]
        for item in runtime._focus_entity(
            invalidated.object_id,
            query="another invalidating annotation",
            limit=20,
        )
    }
    focus_correction_ids = {
        item["object_id"]
        for item in runtime._focus_entity(
            invalidated.object_id,
            query="correction marker",
            limit=20,
        )
    }
    focus_foreign_ids = {
        item["object_id"]
        for item in runtime._focus_entity(
            foreign.object_id,
            query="third-party owner",
            limit=20,
        )
    }
    focus_garbage_ids = {
        item["object_id"]
        for item in runtime._focus_entity(
            garbage_target.object_id,
            query="confirmed-garbage target",
            limit=20,
        )
    }
    assert search_world_ids == expected
    assert expand_ids == expected
    assert timeline_ids == expected
    assert focus_active_ids == {"ann_runtime_annotation_active"}
    assert focus_invalidated_ids == set()
    assert focus_correction_ids == set()
    assert focus_foreign_ids == set()
    assert focus_garbage_ids == set()



def test_runtime_final_guard_rejects_foreign_retracted_and_invalidated_world_hits(tmp_path):
    db = tmp_path / "runtime-world-final-guard.sqlite"
    store = SQLiteWorldStore(db)

    def commit(payload, key):
        store.commit(
            [payload],
            OperationRequest(
                operation_name=f"test.seed_{key}",
                expected_world_revision=store.current_world_revision(),
                reason="seed synthetic final prompt-guard case",
                idempotency_key=f"test:{key}",
                source_class=SourceClass.USER,
            ),
        )

    def observation(object_id, subject_id, value):
        return Observation(
            object_id=object_id,
            subject_id=subject_id,
            occurred=TemporalExtent.point(NOW - timedelta(minutes=10)),
            learned_at=NOW - timedelta(minutes=10),
            recorded_at=NOW - timedelta(minutes=10),
            created_by="test.runtime_world_final_guard",
            source_kind="test_external",
            modality="text",
            value=value,
            metadata={"dimension": "dim:user_ai_interaction"},
        )

    active = observation("obs_final_guard_active", "user_1", "synthetic active memory")
    foreign = observation("obs_final_guard_foreign", "user_2", "synthetic foreign memory")
    retracted_v1 = observation(
        "obs_final_guard_retracted", "user_1", "synthetic memory later retracted"
    )
    invalidated = observation(
        "obs_final_guard_invalidated", "user_1", "synthetic memory invalidated"
    )
    for payload, key in (
        (active, "active"),
        (foreign, "foreign"),
        (retracted_v1, "retracted-v1"),
        (invalidated, "invalidated"),
    ):
        commit(payload, key)
    commit(
        retracted_v1.model_copy(
            update={
                "revision": 2,
                "status": "retracted",
                "learned_at": NOW - timedelta(minutes=1),
                "recorded_at": NOW - timedelta(minutes=1),
            }
        ),
        "retracted-v2",
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    with index._connect() as conn:
        conn.execute(
            "INSERT INTO search_annotations "
            "(annotation_id, target_object_id, target_object_type, reinterpretation_claim, "
            "is_invalidating, created_at, created_by, dimension) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "ann_final_guard_invalidation",
                invalidated.object_id,
                "observation",
                "Synthetic correction invalidates the target.",
                1,
                (NOW - timedelta(minutes=1)).isoformat(),
                "test.runtime_world_final_guard",
                "dim:user_ai_interaction",
            ),
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="ok"),
    )
    runtime._active_turn_time = NOW

    def hit(payload, revision=1):
        return MindSearchHit(
            object_id=payload.object_id,
            revision=revision,
            object_type="observation",
            subject_id=payload.subject_id,
            score=1.0,
            dimension="dim:user_ai_interaction",
            excerpt="synthetic",
        )

    assert runtime._search_hit_is_admitted(hit(active)) is True
    assert runtime._search_hit_is_admitted(hit(foreign)) is False
    assert runtime._search_hit_is_admitted(hit(retracted_v1)) is False
    assert runtime._search_hit_is_admitted(hit(invalidated)) is False


def test_dynamic_dimension_candidate_trial_observation_auto_summary_restart_world_map_chat_recall(tmp_path):
    """Prove one registered dynamic axis survives the complete memory lifecycle."""
    dimension = "dim:learning_ability"
    marker = "dynamicaxismarker"
    db = tmp_path / "dynamic-dimension-vertical-e2e.sqlite"
    store = SQLiteWorldStore(db)

    # All records in this test are synthetic test fixtures, not user or provider data.
    proposal_evidence = Observation(
        object_id="obs_dynamic_dimension_proposal_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=5)),
        learned_at=NOW - timedelta(days=5),
        recorded_at=NOW - timedelta(days=5),
        created_by="test.dynamic-dimension-e2e",
        source_kind="test_external",
        modality="text",
        value="Synthetic proposal evidence for a durable learning observation axis.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [proposal_evidence],
        OperationRequest(
            operation_name="test.seed.dynamic_dimension_proposal_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pinned evidence for dynamic dimension registration",
            idempotency_key="test:dynamic-dimension-proposal-evidence",
            source_class=SourceClass.USER,
        ),
    )

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    proposed = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="学习能力",
            description="持续观察有证据支持的学习能力变化。",
            data_shape="evidence_grounded_cognition_over_time",
            evidence_refs=(ObjectRef(object_id=proposal_evidence.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="交互事实轴记录单次事件，不能作为能力变化的长期观察轴。",
            continuity_rationale="后续学习过程和结果可以持续补入同一观察轴。",
            user_value_rationale="可帮助调整长期学习支持。",
            maintenance_cost_rationale="仅保留可追溯变化和摘要，不复制原始来源。",
            confidence=0.74,
        ),
        proposed_at=NOW - timedelta(days=4),
    )
    assert proposed.lifecycle == "candidate"
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "candidate"

    transitioned = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle="trial",
            reason="synthetic end-to-end regression advances the evidence-backed candidate into real-data trial",
            evidence_refs=(ObjectRef(object_id=proposal_evidence.object_id, revision=1),),
        ),
        changed_at=NOW - timedelta(days=3),
    )
    assert transitioned.previous_lifecycle == "candidate"
    assert transitioned.new_lifecycle == "trial"
    assert transitioned.new_revision == 2
    assert store.get_payload(proposed.dimension_id)["lifecycle"] == "trial"

    # This is the first Observation whose metadata points to the newly registered axis.
    dynamic_observation = Observation(
        object_id="obs_dynamic_dimension_first_trial_data",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=2, hours=2)),
        learned_at=NOW - timedelta(days=2, hours=2),
        recorded_at=NOW - timedelta(days=2, hours=2),
        created_by="test.dynamic-dimension-e2e",
        source_kind="test_external",
        modality="text",
        value=f"Synthetic {marker}: repeated practice improved independent problem solving.",
        metadata={"dimension": dimension, "test_fixture": True},
    )
    store.commit(
        [dynamic_observation],
        OperationRequest(
            operation_name="test.seed.dynamic_dimension_first_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic post-trial Observation in the new dimension",
            idempotency_key="test:dynamic-dimension-first-observation",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic test-only summary for {prepared.dimension}: "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
    )
    # No dimensions argument: the default production discovery path must include
    # the registered non-terminal dynamic dimension without a hard-coded list.
    assert dimension in scheduler.active_dimensions()
    scheduled = scheduler.run_due(
        now=NOW,
        scales=(SummaryScale.DAY,),
        max_jobs=16,
    )
    assert scheduled.failed == ()
    assert scheduled.truncated is False
    dynamic_jobs = [job for job in scheduled.attempted_jobs if job.dimension == dimension]
    assert len(dynamic_jobs) == 1
    dynamic_summaries = [
        payload
        for item in scheduled.commits
        for payload in (store.get_payload(item.object_id, revision=item.revision),)
        if payload.get("metadata", {}).get("dimension") == dimension
    ]
    assert len(dynamic_summaries) == 1
    summary = dynamic_summaries[0]
    assert summary["summary_status"] == "current"
    assert summary["subject_id"] == "user_1"
    assert summary["source_refs"] == [{"object_id": dynamic_observation.object_id, "revision": 1}]

    # Reopen both durable store and projection; the later chat sees the registered
    # Trial dimension in World Map and can retrieve both its Observation and Summary.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    summary_id = summary["object_id"]

    def recall_model(snapshot):
        history = snapshot.capability_history
        if not history:
            return ModelDirective(
                capability_calls=(CapabilityCall(name="read_world_map", arguments={}),)
            )
        if len(history) == 1:
            world_map = history[-1]
            assert world_map.ok is True
            entry = next(item for item in world_map.data["dimensions"] if item["dimension"] == dimension)
            assert entry["registered"] is True
            assert entry["lifecycle"] == "trial"
            assert entry["definition_ref"]["object_id"] == proposed.dimension_id
            assert entry["current_object_count"] >= 1
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": marker, "limit": 30},
                    ),
                )
            )
        assert len(history) == 2
        recalled = history[-1]
        assert recalled.ok is True
        recalled_ids = {item["object_id"] for item in recalled.data}
        assert dynamic_observation.object_id in recalled_ids
        assert summary_id in recalled_ids
        assert all(
            item["dimension"] == dimension
            for item in recalled.data
            if item["object_id"] in {dynamic_observation.object_id, summary_id}
        )
        return ModelDirective(response="动态维度已从 Trial 数据持续到摘要、重启后的 World Map 与聊天读取。")

    runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=recall_model,
        max_tool_rounds=3,
    )
    later_chat = runtime.run_turn(
        session_id="dynamic-dimension-after-restart",
        turn_index=1,
        user_input="请读取 dynamicaxismarker 对应的新维度数据和摘要。",
        current_topic=None,
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert [item.name for item in later_chat.runtime.capability_history] == [
        "read_world_map",
        "search_world",
    ]
    assert later_chat.runtime.termination_reason == "responded"
    assert "动态维度" in later_chat.runtime.response



def test_chat_recall_filters_confirmed_garbage_before_top_k_and_after_restart(tmp_path, monkeypatch):
    """Rejected high-rank sources must not starve a valid fact in real chat recall."""
    # Force a tiny first candidate window so the test proves bounded expansion.
    monkeypatch.setattr(
        FusedTurnRuntime,
        "_admission_candidate_limit",
        staticmethod(lambda _take: 2),
    )

    from aios_core.ingest.reality import (
        RealityIngestService,
        RealityRecord,
        SourceAdapterSpec,
    )

    db = tmp_path / "admission-before-top-k.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    adapter = SourceAdapterSpec(
        adapter_id="orders.top-k.synthetic.v1",
        source_kind="order",
        dimension="dim:orders",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    user_ingest = RealityIngestService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    query = "Aurora desk lamp order 49018 delivery Friday"
    noise_refs = []
    base_at = NOW - timedelta(hours=2)

    # Register this same source dimension before writeback. Once archived, old
    # facts must remain explicitly searchable; lifecycle only stops new maintenance.
    from aios_core.contracts.enums import DimensionLifecycle

    anchor_at = base_at - timedelta(minutes=30)
    anchor = user_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="orders-dimension-registration-anchor",
            occurred_at=anchor_at,
            received_at=anchor_at,
            value="Synthetic evidence used only to register the orders observation axis.",
            source_locator="app://orders/dimension-registration-anchor",
            provenance={"provider": "synthetic-order-adapter"},
        ),
    )
    anchor_ref = ObjectRef(object_id=anchor.observation_id, revision=1)
    dimensions = DimensionRegistryService(store=store, index=index)
    proposed = dimensions.propose(
        DimensionProposalRequest(
            dimension_key="dim:orders",
            name="Synthetic orders observation axis",
            description="An integration-test-only observation axis for durable order memory.",
            data_shape="evidence_grounded_order_facts_over_time",
            evidence_refs=(anchor_ref,),
            why_existing_dimensions_are_insufficient="Generic interaction facts do not organize durable order state over time.",
            continuity_rationale="Later order evidence can extend this owner-scoped axis.",
            user_value_rationale="A later chat can retrieve durable order history explicitly.",
            maintenance_cost_rationale="Only evidence-grounded claims and temporal summaries are maintained.",
            confidence=0.8,
        ),
        proposed_at=base_at - timedelta(minutes=20),
    )
    trial = dimensions.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic order evidence supports a limited observation trial.",
            evidence_refs=(anchor_ref,),
        ),
        changed_at=base_at - timedelta(minutes=10),
    )
    assert trial.new_lifecycle == DimensionLifecycle.TRIAL.value

    # Several high-overlap but non-durable advertisements are ingested through
    # the public reality adapter, written as Claims, then independently confirmed.
    for position in range(4):
        at = base_at + timedelta(minutes=position)
        receipt = user_ingest.ingest_record(
            adapter,
            RealityRecord(
                external_record_id=f"expired-promo-{position}",
                occurred_at=at,
                received_at=at,
                value=(
                    f"{query}; expired promotion; transient notice {position}"
                ),
                source_locator=f"app://orders/expired-promo-{position}",
                provenance={"provider": "synthetic-order-adapter"},
            ),
        )
        source_ref = ObjectRef(
            object_id=receipt.observation_id,
            revision=1,
        )
        noise_refs.append(source_ref)
        claim = CognitionWritebackService(
            store=store,
            index=index,
            subject_id="user_1",
        ).commit_claim(
            ClaimWriteRequest(
                content=f"transient notice candidate {position}",
                evidence_refs=(source_ref,),
                confidence=0.94,
                dimension="dim:orders",
            ),
            learned_at=at + timedelta(seconds=5),
        )
        candidate_ref = review.submit_candidate(
            claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
            record_refs=(source_ref,),
            candidate_reason="synthetic expired promotion is not durable memory",
            submitted_at=at + timedelta(seconds=10),
        )
        confirmed = review.review_candidate(
            candidate_ref=candidate_ref,
            decision="confirm",
            reason="independent synthetic review confirms one-off expired promotion",
            reviewed_at=at + timedelta(seconds=20),
            reviewer_id="synthetic-independent-reviewer",
        )
        assert confirmed.review_state.value == "confirmed"
        assert store.get_payload(claim.claim_id)["status"] == "retracted"

    # One valid source and evidence-grounded dimensional Claim are deliberately
    # older/lower-ranked than the high-overlap noise inserted above.
    valid_at = base_at - timedelta(minutes=30)
    valid = user_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="durable-order-49018",
            occurred_at=valid_at,
            received_at=base_at + timedelta(minutes=10),
            value=f"{query}; confirmed shipment and tracking remains active",
            source_locator="app://orders/49018",
            provenance={"provider": "synthetic-order-adapter"},
        ),
    )
    valid_ref = ObjectRef(object_id=valid.observation_id, revision=1)
    valid_claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="有效订单 49018 的 Aurora desk lamp 预计周五送达。",
            evidence_refs=(valid_ref,),
            confidence=0.96,
            dimension="dim:orders",
        ),
        learned_at=base_at + timedelta(minutes=11),
    )
    valid_claim_payload = store.get_payload(valid_claim.claim_id)
    assert valid_claim_payload["subject_id"] == "user_1"
    assert valid_claim_payload["metadata"]["dimension"] == "dim:orders"

    # A same-key result owned by another user must never enter this runtime's
    # candidate set, even though its text is an exact lexical match.
    foreign_ingest = RealityIngestService(
        store=store,
        index=index,
        subject_id="user_2",
    )
    foreign = foreign_ingest.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="foreign-order-49018",
            occurred_at=valid_at,
            received_at=base_at + timedelta(minutes=12),
            value=f"{query}; foreign private order",
            source_locator="app://foreign/orders/49018",
        ),
    )
    index.catch_up()

    dormant = dimensions.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.DORMANT,
            reason="Synthetic lifecycle fixture pauses future order summary maintenance.",
            evidence_refs=(anchor_ref, valid_ref),
        ),
        changed_at=base_at + timedelta(minutes=20),
    )
    assert dormant.new_lifecycle == DimensionLifecycle.DORMANT.value
    archived = dimensions.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=3),
            new_lifecycle=DimensionLifecycle.ARCHIVED,
            reason="Synthetic lifecycle fixture retires further maintenance without deleting history.",
            evidence_refs=(anchor_ref, valid_ref),
        ),
        changed_at=base_at + timedelta(minutes=21),
    )
    assert archived.new_lifecycle == DimensionLifecycle.ARCHIVED.value

    expected_ids = {valid.observation_id, valid_claim.claim_id}
    excluded_ids = {item.object_id for item in noise_refs}
    excluded_ids.add(foreign.observation_id)

    def assert_real_chat_recall(runtime, *, session_id, at):
        observed = []

        def model(snapshot):
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="search_world",
                            arguments={"query": query, "limit": 1},
                        ),
                    )
                )
            result = snapshot.capability_history[-1]
            assert result.name == "search_world"
            assert result.ok is True
            returned = {item["object_id"] for item in result.data}
            observed.append(returned)
            assert len(result.data) == 1
            assert returned <= expected_ids
            assert returned.isdisjoint(excluded_ids)
            assert all(
                item["dimension"] == "dim:orders"
                for item in result.data
                if item["object_id"] in expected_ids
            )
            return ModelDirective(response="已归档维度中的有效订单历史仍可读取，噪声和外部 owner 均已排除。")

        runtime.cognitive_runtime.model_handler = model
        result = runtime.run_turn(
            session_id=session_id,
            turn_index=1,
            user_input="请查一下之前那笔订单的详情。",
            occurred_at=at,
        )
        assert result.runtime.response == "已归档维度中的有效订单历史仍可读取，噪声和外部 owner 均已排除。"
        assert observed
        return observed[0]

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    current_hits = assert_real_chat_recall(
        runtime,
        session_id="top-k-before-restart",
        at=NOW,
    )
    assert current_hits

    # The confirmed source Observations remain immutable and auditable, but are
    # excluded from current chat recall by their exact (object_id, revision).
    for source_ref in noise_refs:
        assert store.get_payload(
            source_ref.object_id,
            revision=source_ref.revision,
        )["object_id"] == source_ref.object_id

    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    restarted_runtime = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    restarted_hits = assert_real_chat_recall(
        restarted_runtime,
        session_id="top-k-after-restart",
        at=NOW + timedelta(minutes=1),
    )
    assert restarted_hits == current_hits
    assert reopened.get_payload(valid_claim.claim_id)["revision"] == 1



def test_claim_writeback_respects_registered_dimension_lifecycle_and_exact_replay(tmp_path):
    """Dynamic cognition cannot write to an unready/retired registered axis."""
    from aios_core.contracts.enums import DimensionLifecycle

    dimension = "dim:synthetic_learning_axis"
    db = tmp_path / "dimension-lifecycle-writeback.sqlite"
    store = SQLiteWorldStore(db)
    source = Observation(
        object_id="obs_dimension_lifecycle_writeback_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=3)),
        learned_at=NOW - timedelta(days=3),
        recorded_at=NOW - timedelta(days=3),
        created_by="test.dimension-lifecycle-writeback",
        source_kind="test_external",
        modality="text",
        value="Synthetic evidence for a continuously observed learning axis.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed.dimension_lifecycle_writeback_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed pinned synthetic reality evidence for dimension writeback",
            idempotency_key="test:dimension-lifecycle-writeback-evidence",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    registry = DimensionRegistryService(store=store, index=index)
    proposal = registry.propose(
        DimensionProposalRequest(
            dimension_key=dimension,
            name="Synthetic learning axis",
            description="An evidence-backed synthetic observation axis for lifecycle tests.",
            data_shape="time_series_of_evidence_grounded_claims",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="The interaction axis stores source facts, not longitudinal learning cognition.",
            continuity_rationale="New learning outcomes can extend this axis across time.",
            user_value_rationale="It supports continuity in learning assistance.",
            maintenance_cost_rationale="Only revised evidence-grounded cognition is stored.",
            confidence=0.8,
        ),
        proposed_at=NOW - timedelta(days=2),
    )
    assert proposal.lifecycle == DimensionLifecycle.CANDIDATE.value

    writeback = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    claim_request = ClaimWriteRequest(
        content="Synthetic learning ability is improving across repeated practice.",
        evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        confidence=0.82,
        dimension=dimension,
    )
    with pytest.raises(
        ValueError,
        match="requires a registered dimension in trial/active/low_activity lifecycle",
    ):
        writeback.commit_claim(
            claim_request,
            learned_at=NOW,
        )
    assert not any(
        item.get("object_type") == ObjectType.CLAIM.value
        and item.get("metadata", {}).get("dimension") == dimension
        for item in store.list_payloads(subject_id="user_1")
    )

    trial = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic fixture moves the candidate into evidence-backed trial.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=NOW - timedelta(days=1),
    )
    assert trial.new_lifecycle == DimensionLifecycle.TRIAL.value
    written = writeback.commit_claim(claim_request, learned_at=NOW)
    claim = store.get_payload(written.claim_id, revision=1)
    assert claim["metadata"]["dimension"] == dimension
    assert claim["subject_id"] == "user_1"

    active = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="Synthetic trial has the expected evidence continuity.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=1),
    )
    assert active.new_lifecycle == DimensionLifecycle.ACTIVE.value
    dormant = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=3),
            new_lifecycle=DimensionLifecycle.DORMANT,
            reason="Synthetic fixture pauses this observation axis.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=2),
    )
    assert dormant.new_lifecycle == DimensionLifecycle.DORMANT.value
    archived = registry.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal.dimension_id, revision=4),
            new_lifecycle=DimensionLifecycle.ARCHIVED,
            reason="Synthetic fixture archives the no-longer-maintained observation axis.",
            evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=3),
    )
    assert archived.new_lifecycle == DimensionLifecycle.ARCHIVED.value

    # A committed exact retry is still recoverable after a later lifecycle change.
    replay = writeback.commit_claim(claim_request, learned_at=NOW)
    assert replay.claim_id == written.claim_id
    assert replay.reused_existing is True

    new_request = claim_request.model_copy(
        update={"content": "A new claim must not be written into an archived axis."}
    )
    with pytest.raises(
        ValueError,
        match="requires a registered dimension in trial/active/low_activity lifecycle",
    ):
        writeback.commit_claim(
            new_request,
            learned_at=NOW + timedelta(minutes=4),
        )
    assert store.get_payload(written.claim_id, revision=1)["content"] == (
        claim_request.content
    )


def test_continuity_summary_and_drilldown_share_durable_garbage_admission(tmp_path):
    db = tmp_path / "continuity-garbage-admission.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    ingestor = ConversationIngestor(store, subject_id="user_1")
    base_at = NOW + timedelta(hours=1)
    first = ingestor.commit_turn(
        session_id="continuity-garbage-session",
        turn_index=1,
        user_text="Synthetic expired advertisement appears in this old conversation turn.",
        assistant_text="I will keep this synthetic advertisement only as raw dialogue.",
        occurred_at=base_at,
    )
    second = ingestor.commit_turn(
        session_id="continuity-garbage-session",
        turn_index=2,
        user_text="The actual durable topic is the project memory lifecycle.",
        assistant_text="We should preserve the evidence and reject transient noise.",
        occurred_at=base_at + timedelta(minutes=1),
    )
    index.rebuild()

    continuity = ConversationContinuityService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    request = continuity.prepare_next_round_summary(
        session_id="continuity-garbage-session",
        before_turn=3,
        recent_turn_limit=0,
        summary_chunk_turns=2,
    )
    assert request is not None
    summary_commit = continuity.commit_round_summary(
        request,
        content="Synthetic continuity summary containing old advertisement and project discussion.",
        generated_at=base_at + timedelta(minutes=2),
    )
    historical_cutoff = base_at + timedelta(minutes=2, seconds=30)

    source_ref = ObjectRef(object_id=first.user_observation_id, revision=1)
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="A transient advertisement appeared in the old conversation.",
            evidence_refs=(source_ref,),
            confidence=1.0,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=base_at + timedelta(minutes=3),
    )
    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(source_ref,),
        candidate_reason="synthetic one-off advertisement from an old chat turn",
        submitted_at=base_at + timedelta(minutes=4),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate_ref,
        decision="confirm",
        reason="independent synthetic second pass confirms a transient non-memory source",
        reviewed_at=base_at + timedelta(minutes=5),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    index.catch_up()

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unused"),
    )
    historical_reader = runtime._continuity_reader(historical_cutoff)
    historical_summaries = historical_reader.round_summaries(
        session_id="continuity-garbage-session",
        before_turn=3,
    )
    assert any(
        item["object_ref"]["object_id"] == summary_commit.object_id
        for item in historical_summaries
    )
    historical_messages = historical_reader.drill_down_summary(
        summary_commit.object_id,
        revision=summary_commit.revision,
    )
    assert any(
        item["object_ref"]["object_id"] == first.user_observation_id
        for item in historical_messages
    )

    current_reader = runtime._continuity_reader(base_at + timedelta(minutes=6))
    current_turns = current_reader.recent_turns(
        session_id="continuity-garbage-session",
        before_turn=3,
        limit=10,
    )
    assert len(current_turns) == 1
    assert current_turns[0]["turn_index"] == 2
    assert all(
        item["object_ref"]["object_id"] != first.user_observation_id
        for item in (
            current_turns[0]["user"],
            current_turns[0]["assistant"],
        )
    )
    assert current_reader.round_summaries(
        session_id="continuity-garbage-session",
        before_turn=3,
    ) == ()
    assert current_reader.search_round_summaries(
        session_id="continuity-garbage-session",
        query="advertisement",
        as_of=base_at + timedelta(minutes=6),
    ) == ()
    with pytest.raises(ValueError, match="source admission policy"):
        current_reader.drill_down_summary(
            summary_commit.object_id,
            revision=summary_commit.revision,
        )
    current_messages = current_reader.drill_down_range(
        session_id="continuity-garbage-session",
        turn_start=1,
        turn_end=2,
    )
    assert all(
        item["object_ref"]["object_id"] != first.user_observation_id
        for item in current_messages
    )
    assert any(
        item["object_ref"]["object_id"] == second.user_observation_id
        for item in current_messages
    )


def test_search_world_labels_cancelled_ai_self_promise_and_hides_old_revision(
    tmp_path,
):
    """Old Promise topics remain findable, but only as the current cancelled revision."""
    db = tmp_path / "synthetic-cancelled-ai-self-promise-search.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    event_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    marker = "synthetic test-only cancelled promise recall marker"

    writer_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic test-only Promise writer initialized"
        ),
        subject_id="user_1",
    )
    promise = writer_runtime.ai_self_tracker.record_promise(
        description=marker,
        committed_at=event_at,
    )
    original = store.get_payload(promise.promise_id, revision=1)
    assert original["metadata"]["promise_status"] == "promised"

    cancelled = writer_runtime.ai_self_tracker.cancel_promise(
        promise_id=promise.promise_id,
        cancellation_reason="synthetic test-only cancellation for chat recall status regression",
        cancelled_at=datetime.now(timezone.utc),
    )
    current = store.get_payload(promise.promise_id, revision=cancelled.revision)
    assert cancelled.revision == 2
    assert current["metadata"]["promise_status"] == "cancelled"

    # Reopen the World and rebuild the index: only the current revision may
    # enter default ordinary chat search, while its state must be explicit.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    observed = {"results": None, "cards": []}

    def model(snapshot):
        observed["cards"].extend(
            dict(card) for card in snapshot.cockpit["memory_cards"]
        )
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": marker, "limit": 30},
                    ),
                )
            )

        assert len(snapshot.capability_history) == 1
        search = snapshot.capability_history[0]
        assert search.ok is True
        observed["results"] = [dict(item) for item in search.data]
        matches = [
            item for item in observed["results"]
            if item["object_id"] == promise.promise_id
        ]
        assert len(matches) == 1
        recalled = matches[0]
        assert recalled["revision"] == 2
        assert recalled["promise_status"] == "cancelled"
        assert recalled["promise_state_changed_at"] == current["metadata"]["cancelled_at"]
        assert recalled["excerpt"] == marker
        assert not any(
            item["object_id"] == promise.promise_id and item["revision"] == 1
            for item in observed["results"]
        )
        return ModelDirective(
            response="synthetic test-only cancelled Promise status was explicit"
        )

    chat_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=model,
        subject_id="user_1",
    )
    result = chat_runtime.run_turn(
        session_id="synthetic-cancelled-promise-search-session",
        turn_index=1,
        user_input="synthetic test-only find the old Promise topic and report its present status",
        current_topic=marker,
        occurred_at=datetime.now(timezone.utc) + timedelta(minutes=2),
    )
    assert result.runtime.termination_reason == "responded"
    assert result.runtime.response == (
        "synthetic test-only cancelled Promise status was explicit"
    )
    assert observed["results"] is not None


def test_chat_recall_excludes_other_users_ai_self_promises_after_restart(tmp_path):
    """Keep synthetic AI Self Promise chat recall owner-scoped across a clean restart."""
    db = tmp_path / "synthetic-ai-self-promise-chat-owner-isolation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    common_topic = "synthetic test-only AI Self promise recall"
    user_1_sentinel = "synthetic_test_only_user_1_private_promise_recall_sentinel"
    user_2_sentinel = "synthetic_test_only_user_2_private_promise_recall_sentinel"
    event_at = datetime.now(timezone.utc) - timedelta(minutes=2)

    seed_user_1 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic test-only seed runtime"
        ),
        subject_id="user_1",
    )
    seed_user_2 = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic test-only seed runtime"
        ),
        subject_id="user_2",
    )
    promise_1 = seed_user_1.ai_self_tracker.record_promise(
        description=f"{common_topic}; private marker {user_1_sentinel}",
        committed_at=event_at,
    )
    promise_2 = seed_user_2.ai_self_tracker.record_promise(
        description=f"{common_topic}; private marker {user_2_sentinel}",
        committed_at=event_at,
    )

    payload_1 = store.get_payload(promise_1.promise_id)
    payload_2 = store.get_payload(promise_2.promise_id)
    assert payload_1["metadata"]["target_user_id"] == "user_1"
    assert payload_2["metadata"]["target_user_id"] == "user_2"

    # Reopen the durable World and rebuild the derived index before either chat.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    recall_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    def run_chat(*, subject_id, queries, session_id, occurred_at):
        observed = {
            "card_ids": set(),
            "card_text": [],
            "search_results": [],
        }

        def model(snapshot):
            for card in snapshot.cockpit["memory_cards"]:
                observed["card_ids"].add(card["object_id"])
                observed["card_text"].append(str(card.get("excerpt") or ""))

            history = snapshot.capability_history
            if len(history) < len(queries):
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="search_world",
                            arguments={"query": queries[len(history)], "limit": 30},
                        ),
                    )
                )

            assert len(history) == len(queries)
            for search in history:
                assert search.ok is True
                observed["search_results"].append(
                    [dict(item) for item in search.data]
                )
            return ModelDirective(
                response="synthetic test-only owner-isolated chat recall completed"
            )

        runtime = FusedTurnRuntime(
            store=reopened_store,
            index=reopened_index,
            model_handler=model,
            subject_id=subject_id,
        )
        result = runtime.run_turn(
            session_id=session_id,
            turn_index=1,
            user_input=(
                "synthetic test-only request: recall the AI Self promise "
                "discussed under this topic."
            ),
            current_topic=common_topic,
            occurred_at=occurred_at,
        )
        assert result.runtime.termination_reason == "responded"
        assert result.runtime.response == (
            "synthetic test-only owner-isolated chat recall completed"
        )
        assert len(observed["search_results"]) == len(queries)
        return observed

    user_1_chat = run_chat(
        subject_id="user_1",
        queries=(user_1_sentinel,),
        session_id="synthetic-owner-recall-user-1",
        occurred_at=recall_at,
    )
    user_2_chat = run_chat(
        subject_id="user_2",
        queries=(user_1_sentinel, user_2_sentinel),
        session_id="synthetic-owner-recall-user-2",
        occurred_at=recall_at + timedelta(seconds=1),
    )

    # Both users receive their own Promise as a proactive model-facing card only.
    assert promise_1.promise_id in user_1_chat["card_ids"]
    assert promise_1.promise_id not in user_2_chat["card_ids"]
    assert promise_2.promise_id in user_2_chat["card_ids"]
    assert promise_2.promise_id not in user_1_chat["card_ids"]
    assert user_1_sentinel not in "\n".join(user_2_chat["card_text"])

    # The real search_world capability has a positive control for each owner and
    # a negative cross-owner lookup after the database and index restart.
    user_1_search_ids = {
        item["object_id"] for item in user_1_chat["search_results"][0]
    }
    user_2_foreign_search_ids = {
        item["object_id"] for item in user_2_chat["search_results"][0]
    }
    user_2_own_search_ids = {
        item["object_id"] for item in user_2_chat["search_results"][1]
    }
    assert promise_1.promise_id in user_1_search_ids
    assert promise_1.promise_id not in user_2_foreign_search_ids
    assert promise_2.promise_id in user_2_own_search_ids


def test_fused_runtime_memory_source_admission_isolates_shared_ai_self_promises(tmp_path):
    db = tmp_path / "fused-ai-self-owner-recall.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    handler = lambda _snapshot: ModelDirective(response="synthetic owner-isolation runtime")
    runtime_a = FusedTurnRuntime(store=store, index=index, model_handler=handler, subject_id="user_1")
    runtime_b = FusedTurnRuntime(store=store, index=index, model_handler=handler, subject_id="user_2")
    event_at = datetime.now(timezone.utc)
    promise_a = runtime_a.ai_self_tracker.record_promise(
        description="Private promise visible only to user_1.", committed_at=event_at
    )
    promise_b = runtime_b.ai_self_tracker.record_promise(
        description="Private promise visible only to user_2.", committed_at=event_at
    )
    payload_a = store.get_payload(promise_a.promise_id)
    payload_b = store.get_payload(promise_b.promise_id)
    assert runtime_a._admit_memory_source_at(
        promise_a.promise_id, "claim", payload_a, knowledge_cutoff=None
    )
    assert not runtime_b._admit_memory_source_at(
        promise_a.promise_id, "claim", payload_a, knowledge_cutoff=None
    )
    assert runtime_b._admit_memory_source_at(
        promise_b.promise_id, "claim", payload_b, knowledge_cutoff=None
    )
    assert not runtime_a._admit_memory_source_at(
        promise_b.promise_id, "claim", payload_b, knowledge_cutoff=None
    )

def test_prompt_card_guard_propagates_transient_world_read_failures(tmp_path, monkeypatch):
    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    db = tmp_path / "prompt-card-storage-failure.sqlite"
    store = SQLiteWorldStore(db)
    observation = Observation(
        object_id="obs_prompt_card_storage_failure",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:prompt_card_storage_failure",
        source_kind="test_external",
        modality="text",
        value="Synthetic prompt-card source used for storage failure regression.",
        metadata={"dimension": "dim:prompt_card_storage_failure"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed_prompt_card_storage_failure",
            expected_world_revision=store.current_world_revision(),
            reason="seed one synthetic source for prompt guard failure handling",
            idempotency_key="test:prompt-card-storage-failure",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    with index._connect() as conn:
        conn.execute(
            "INSERT INTO search_annotations("
            "annotation_id, target_object_id, target_object_type, "
            "reinterpretation_claim, is_invalidating, created_at, created_by, dimension"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "annotation_prompt_card_storage_failure",
                observation.object_id,
                ObjectType.OBSERVATION.value,
                "synthetic projection-only annotation",
                0,
                NOW.isoformat(),
                "test:prompt_card_storage_failure",
                "dim:prompt_card_storage_failure",
            ),
        )

    original_get_payload = store.get_payload

    def storage_failure(object_id, **kwargs):
        if object_id == observation.object_id:
            raise StoreError(
                ErrorCode.STORAGE_FAILURE,
                "synthetic transient World read failure",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", storage_failure)
    for object_id, object_type in (
        (observation.object_id, ObjectType.OBSERVATION.value),
        ("annotation_prompt_card_storage_failure", "reinterpretation"),
    ):
        with pytest.raises(StoreError) as caught:
            index.check_prompt_card(
                object_id,
                1,
                object_type,
                allowed_subject_ids=("user_1",),
                as_of=NOW,
            )
        assert caught.value.code is ErrorCode.STORAGE_FAILURE

    def missing_source(object_id, **kwargs):
        if object_id == observation.object_id:
            raise StoreError(
                ErrorCode.NOT_FOUND,
                "synthetic missing pinned World object",
                context={"object_id": object_id},
            )
        return original_get_payload(object_id, **kwargs)

    monkeypatch.setattr(store, "get_payload", missing_source)
    direct_missing = index.check_prompt_card(
        observation.object_id,
        1,
        ObjectType.OBSERVATION.value,
        allowed_subject_ids=("user_1",),
        as_of=NOW,
    )
    annotation_missing = index.check_prompt_card(
        "annotation_prompt_card_storage_failure",
        1,
        "reinterpretation",
        allowed_subject_ids=("user_1",),
        as_of=NOW,
    )
    assert direct_missing.ok is False
    assert direct_missing.reason == "not_found"
    assert annotation_missing.ok is False
    assert annotation_missing.reason == "not_found"

    monkeypatch.setattr(store, "get_payload", original_get_payload)
    assert index.check_prompt_card(
        observation.object_id,
        1,
        ObjectType.OBSERVATION.value,
        allowed_subject_ids=("user_1",),
        as_of=NOW,
    ).ok is True

def test_prompt_card_search_index_read_failures_are_not_empty_memory_results(
    tmp_path, monkeypatch
):
    import sqlite3
    from contextlib import contextmanager

    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    db = tmp_path / "prompt-card-index-read-failure.sqlite"
    store = SQLiteWorldStore(db)
    observation = Observation(
        object_id="obs_prompt_card_index_read_failure",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test:prompt_card_index_read_failure",
        source_kind="test_external",
        modality="text",
        value="Synthetic prompt-card source whose projection must be checked.",
        metadata={"dimension": "dim:prompt_card_index_read_failure"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed_prompt_card_index_read_failure",
            expected_world_revision=store.current_world_revision(),
            reason="seed one synthetic source for search-index read failure propagation",
            idempotency_key="test:prompt-card-index-read-failure",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    annotation_id = "annotation_prompt_card_index_read_failure"
    with index._connect() as conn:
        conn.execute(
            "INSERT INTO search_annotations("
            "annotation_id, target_object_id, target_object_type, "
            "reinterpretation_claim, is_invalidating, created_at, created_by, dimension"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                annotation_id,
                observation.object_id,
                ObjectType.OBSERVATION.value,
                "synthetic projection-only annotation",
                0,
                NOW.isoformat(),
                "test:prompt_card_index_read_failure",
                "dim:prompt_card_index_read_failure",
            ),
        )

    original_connect = index._connect

    @contextmanager
    def broken_connect():
        raise sqlite3.OperationalError("synthetic search-index read failure")
        yield  # pragma: no cover - keeps this a context manager

    monkeypatch.setattr(index, "_connect", broken_connect)
    with pytest.raises(StoreError) as annotation_read:
        index.get_annotation_target_payload(annotation_id, as_of=NOW)
    assert annotation_read.value.code is ErrorCode.STORAGE_FAILURE

    with pytest.raises(StoreError) as prompt_guard:
        index.check_prompt_card(
            annotation_id,
            1,
            "reinterpretation",
            allowed_subject_ids=("user_1",),
            as_of=NOW,
        )
    assert prompt_guard.value.code is ErrorCode.STORAGE_FAILURE

    with pytest.raises(StoreError) as direct_guard:
        index.check_prompt_card(
            observation.object_id,
            1,
            ObjectType.OBSERVATION.value,
            allowed_subject_ids=("user_1",),
        )
    assert direct_guard.value.code is ErrorCode.STORAGE_FAILURE

    # Historical prompt checks skip the current tombstone query and still must
    # propagate a failed invalidation-annotation read.
    with pytest.raises(StoreError) as direct_invalidation:
        index.check_prompt_card(
            observation.object_id,
            1,
            ObjectType.OBSERVATION.value,
            allowed_subject_ids=("user_1",),
            as_of=NOW,
        )
    assert direct_invalidation.value.code is ErrorCode.STORAGE_FAILURE

    # Let the annotation lookup succeed, then fail its second SQL read (target
    # visibility/invalidation). That failure must not degrade to a rejected card.
    connect_calls = {"count": 0}

    @contextmanager
    def fail_second_connect():
        connect_calls["count"] += 1
        if connect_calls["count"] == 1:
            with original_connect() as conn:
                yield conn
            return
        raise sqlite3.OperationalError("synthetic annotation visibility read failure")
        yield  # pragma: no cover - keeps this a context manager

    monkeypatch.setattr(index, "_connect", fail_second_connect)
    with pytest.raises(StoreError) as annotation_visibility:
        index.check_prompt_card(
            annotation_id,
            1,
            "reinterpretation",
            allowed_subject_ids=("user_1",),
            as_of=NOW,
        )
    assert annotation_visibility.value.code is ErrorCode.STORAGE_FAILURE
    assert connect_calls["count"] == 2

    # Ordinary prompt cards first read the annotation table, then query the
    # tombstone table. Fail only the second connection to reach that exact branch.
    connect_calls["count"] = 0
    with pytest.raises(StoreError) as tombstone_read:
        index.check_prompt_card(
            observation.object_id,
            1,
            ObjectType.OBSERVATION.value,
            allowed_subject_ids=("user_1",),
        )
    assert tombstone_read.value.code is ErrorCode.STORAGE_FAILURE
    assert connect_calls["count"] == 2

    # Historical cards skip tombstones but still query invalidating annotations.
    connect_calls["count"] = 0
    with pytest.raises(StoreError) as invalidation_read:
        index.check_prompt_card(
            observation.object_id,
            1,
            ObjectType.OBSERVATION.value,
            allowed_subject_ids=("user_1",),
            as_of=NOW,
        )
    assert invalidation_read.value.code is ErrorCode.STORAGE_FAILURE
    assert connect_calls["count"] == 2

    monkeypatch.setattr(index, "_connect", original_connect)
    assert index.get_annotation_target_payload(annotation_id, as_of=NOW) is not None
    assert index.check_prompt_card(
        observation.object_id,
        1,
        ObjectType.OBSERVATION.value,
        allowed_subject_ids=("user_1",),
        as_of=NOW,
    ).ok is True

def test_search_index_schema_migration_ignores_only_duplicate_column(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager
    from types import SimpleNamespace

    index = WorldSearchIndex(tmp_path / "schema-migration.sqlite", store=None)

    class FakeConnection:
        def __init__(self, error):
            self.error = error

        def executescript(self, _script):
            return None

        def execute(self, _sql):
            if self.error is not None:
                raise self.error
            return None

    @contextmanager
    def connection_with(error):
        yield FakeConnection(error)

    monkeypatch.setattr(
        index,
        "_connect",
        lambda: connection_with(sqlite3.OperationalError("duplicate column name: dimension")),
    )
    # A repeated schema initialization is expected and remains idempotent.
    index._ensure_schema()

    locked = sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(index, "_connect", lambda: connection_with(locked))
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        index._ensure_schema()

@pytest.mark.parametrize("failure_kind", ["world_store", "vector_sqlite"])
def test_hybrid_recall_propagates_vector_projection_storage_failures(
    tmp_path, failure_kind
):
    import sqlite3

    from aios_core.contracts.enums import ErrorCode
    from aios_core.storage.sqlite_store import StoreError

    db = tmp_path / f"hybrid-storage-failure-{failure_kind}.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    class BrokenVectorIndex:
        def watermark(self):
            return store.current_world_revision()

        def catch_up(self):
            return 0

        def search(self, _query, *, top_k, subject):
            if failure_kind == "world_store":
                raise StoreError(
                    ErrorCode.STORAGE_FAILURE,
                    "synthetic vector projection source read failure",
                    context={"failure_kind": failure_kind},
                )
            raise sqlite3.OperationalError("synthetic vector sidecar read failure")

    expected = (
        StoreError
        if failure_kind == "world_store"
        else sqlite3.OperationalError
    )
    with pytest.raises(expected):
        index.hybrid_recall(
            "synthetic durable memory query",
            vector_index=BrokenVectorIndex(),
            subject="user_1",
            limit=10,
        )


def test_chat_recall_excludes_foreign_owner_rapport_observation_from_shared_ai_self_subject(
    tmp_path,
):
    db = tmp_path / "shared-ai-self-rapport-observation-recall.sqlite"
    store = SQLiteWorldStore(db)
    learned_at = NOW - timedelta(hours=1)
    marker = "synthetic owner two Rapport observation recall marker"
    foreign = Observation(
        object_id="obs_synthetic_user_2_rapport_chat_recall",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_test_only_owner_isolation",
        source_kind="ai_self_cognition",
        modality="text",
        value=marker,
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "ai_self_owner_id": "user_2",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [foreign],
        OperationRequest(
            operation_name="test.seed.foreign_rapport_chat_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed a user_2-only AI-self Rapport observation",
            idempotency_key="test:foreign-rapport-chat-observation",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    raw_candidates = index.recall_candidates(
        marker,
        subject=AI_SELF_SUBJECT_ID,
        dimension="dim:ai_rapport_depth",
        object_types=("observation",),
        limit=10,
    )
    assert foreign.object_id in {hit.object_id for hit in raw_candidates.hits}

    def model(snapshot):
        card_ids = {card["object_id"] for card in snapshot.cockpit["memory_cards"]}
        assert foreign.object_id not in card_ids
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": marker, "limit": 10},
                    ),
                )
            )
        search = snapshot.capability_history[-1]
        assert search.ok is True
        assert foreign.object_id not in {
            item["object_id"] for item in search.data
        }
        return ModelDirective(response="owner-scoped recall isolated")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    result = runtime.run_turn(
        session_id="synthetic-owner-isolation-chat",
        turn_index=1,
        user_input="synthetic test-only: retrieve the Rapport observation marker",
        current_topic=marker,
        occurred_at=NOW,
    )
    assert result.runtime.response == "owner-scoped recall isolated"
    assert [item.name for item in result.runtime.capability_history] == [
        "search_world"
    ]




def test_live_turn_and_all_dimensions_reconcile_pending_ai_self_rapport_projection(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "same-process-ai-self-live-read-recovery.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    observed_at = datetime.now(timezone.utc)
    promise_event_at = observed_at - timedelta(days=2)
    turn_at = observed_at + timedelta(minutes=2)

    def model(snapshot):
        history = snapshot.capability_history
        if not history:
            cards = snapshot.cockpit["memory_cards"]
            assert any(
                card["object_id"] == promise_id
                and card["dimension"] == "dim:ai_rapport_depth"
                for card in cards
            )
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(name="inspect_ai_self_mind", arguments={}),
                )
            )
        if len(history) == 1:
            inspection = history[-1]
            assert inspection.ok is True
            assert len(inspection.data["rapport_history"]) == 1
            assert inspection.data["outstanding_promises"][0]["desc"] == promise_text
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="request_all_dimensions_projection",
                        arguments={
                            "dimensions": ["dim:ai_rapport_depth"],
                            "window_start": (promise_event_at - timedelta(minutes=1)).isoformat(),
                            "window_end": (promise_event_at + timedelta(minutes=5)).isoformat(),
                        },
                    ),
                )
            )
        projection = history[-1]
        assert projection.ok is True
        items = [
            item
            for slice_ in projection.data["slices"]
            for item in slice_["items"]
        ]
        assert any(
            item["object_id"] == promise_id
            and item["dimension"] == "dim:ai_rapport_depth"
            for item in items
        )
        return ModelDirective(response="当前态聊天读取与 ALL_DIMENSIONS 均已看到修复后的 Rapport 投影。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    original_record_point = runtime.ai_self_tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption before live-read Rapport projection")
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        runtime.ai_self_tracker.dimension_curves,
        "record_point",
        fail_curve_write_once,
    )
    promise_text = "synthetic test-only AI-self promise for live chat read recovery"
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        runtime.ai_self_tracker.record_promise(
            description=promise_text,
            committed_at=promise_event_at,
        )
    persisted = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if item.get("content") == promise_text
    ]
    assert len(persisted) == 1
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is True
    promise_id = str(persisted[0]["object_id"])

    result = runtime.run_turn(
        session_id="synthetic-ai-self-live-read-recovery",
        turn_index=1,
        user_input="请检查并回顾你的 Rapport 当前状态。",
        current_topic="rapport_tier 亲和陪伴",
        occurred_at=turn_at,
    )
    assert result.runtime.response == "当前态聊天读取与 ALL_DIMENSIONS 均已看到修复后的 Rapport 投影。"
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False


def test_dimension_summary_scheduler_reconciles_pending_ai_self_rapport_projection(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "same-process-ai-self-summary-recovery.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    observed_at = datetime.now(timezone.utc)
    promise_event_at = observed_at - timedelta(days=3)
    summary_inputs = []

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
        dimension_summary_handler=lambda prepared: (
            summary_inputs.append(prepared)
            or "synthetic AI-self Rapport summary from recovered curve evidence"
        ),
    )
    original_record_point = runtime.ai_self_tracker.dimension_curves.record_point
    failures = 0

    def fail_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption before summary source projection")
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        runtime.ai_self_tracker.dimension_curves,
        "record_point",
        fail_curve_write_once,
    )
    promise_text = "synthetic test-only AI-self promise for summary read recovery"
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        runtime.ai_self_tracker.record_promise(
            description=promise_text,
            committed_at=promise_event_at,
        )
    promise_rows = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if item.get("content") == promise_text
    ]
    assert len(promise_rows) == 1
    promise_id = str(promise_rows[0]["object_id"])
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is True

    scheduled = runtime.run_due_dimension_summaries(
        now=observed_at + timedelta(minutes=2),
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert summary_inputs
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False

    recovered_points = runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(recovered_points) == 1
    recovered_point = recovered_points[0]
    assert recovered_point.source_evidence_set_ref is not None
    evidence_payload = store.get_payload(
        recovered_point.source_evidence_set_ref.object_id,
        revision=recovered_point.source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence_payload["member_refs"]
    } == {(promise_id, 1)}

    prepared_source_refs = {
        (source.object_id, source.revision)
        for prepared in summary_inputs
        for source in prepared.sources
    }
    assert (recovered_point.object_id, recovered_point.revision) in prepared_source_refs
    assert scheduled.commits
    committed_summaries = [
        store.get_payload(commit.object_id, revision=commit.revision)
        for commit in scheduled.commits
    ]
    assert any(
        (ref["object_id"], ref["revision"])
        == (recovered_point.object_id, recovered_point.revision)
        for summary in committed_summaries
        for ref in summary["source_refs"]
    )


def test_live_rapport_recovery_barrier_isolated_between_users_in_shared_world(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "shared-world-live-rapport-recovery-owner-isolation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    event_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    turn_at = event_at + timedelta(minutes=5)
    promise_text = "synthetic test-only same-event Promise for two AI-self owners"
    runtime_a = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic user_1 no-op"),
        subject_id="user_1",
    )
    runtime_b = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic user_2 no-op"),
        subject_id="user_2",
    )

    original_record_point = runtime_a.ai_self_tracker.dimension_curves.record_point
    failures = 0

    def fail_user_a_projection_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic user_1 Rapport projection interruption")
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        runtime_a.ai_self_tracker.dimension_curves,
        "record_point",
        fail_user_a_projection_once,
    )
    with pytest.raises(RuntimeError, match="synthetic user_1 Rapport projection interruption"):
        runtime_a.ai_self_tracker.record_promise(
            description=promise_text,
            committed_at=event_at,
        )
    promise_a_rows = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if item.get("content") == promise_text
        and item.get("metadata", {}).get("target_user_id") == "user_1"
    ]
    assert len(promise_a_rows) == 1
    promise_a_id = promise_a_rows[0]["object_id"]
    assert runtime_a.ai_self_tracker._rapport_snapshot_reconciliation_pending is True
    assert runtime_a.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth"
    ) == []

    # The same event identity and content for user_2 must remain independent.
    promise_b = runtime_b.ai_self_tracker.record_promise(
        description=promise_text,
        committed_at=event_at,
    )
    assert promise_b.promise_id != promise_a_id
    assert runtime_b.ai_self_tracker._rapport_snapshot_reconciliation_pending is False
    points_b_before_turn = runtime_b.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points_b_before_turn) == 1
    point_b = points_b_before_turn[0]
    evidence_b = store.get_payload(
        point_b.source_evidence_set_ref.object_id,
        revision=point_b.source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence_b["member_refs"]
    } == {(promise_b.promise_id, 1)}

    def user_b_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="request_all_dimensions_projection",
                        arguments={
                            "dimensions": ["dim:ai_rapport_depth"],
                            "window_start": (event_at - timedelta(minutes=1)).isoformat(),
                            "window_end": (event_at + timedelta(minutes=2)).isoformat(),
                        },
                    ),
                )
            )
        projection = snapshot.capability_history[-1]
        assert projection.ok is True
        projected = [
            item
            for slice_ in projection.data["slices"]
            for item in slice_["items"]
        ]
        assert any(item["object_id"] == point_b.object_id for item in projected)
        return ModelDirective(response="synthetic user_2 projection remains owner-isolated")

    runtime_b.cognitive_runtime.model_handler = user_b_model
    result = runtime_b.run_turn(
        session_id="synthetic-user-2-ai-self-isolation",
        turn_index=1,
        user_input="检查我的 AI Self Rapport 轨迹。",
        current_topic="dim:ai_rapport_depth",
        occurred_at=turn_at,
    )
    assert result.runtime.response == "synthetic user_2 projection remains owner-isolated"
    assert runtime_a.ai_self_tracker._rapport_snapshot_reconciliation_pending is True
    assert runtime_b.ai_self_tracker._rapport_snapshot_reconciliation_pending is False
    assert runtime_a.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth"
    ) == []
    assert [
        item.promise_id
        for item in runtime_b.ai_self_tracker.get_all_promises()
    ] == [promise_b.promise_id]

    # Repairing user_1 afterwards must not alter user_2's existing projection.
    runtime_a.ai_self_tracker.reconcile_pending_rapport_snapshot()
    points_a_after_repair = runtime_a.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    points_b_after_repair = runtime_b.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(points_a_after_repair) == 1
    assert len(points_b_after_repair) == 1
    evidence_a = store.get_payload(
        points_a_after_repair[0].source_evidence_set_ref.object_id,
        revision=points_a_after_repair[0].source_evidence_set_ref.revision,
    )
    evidence_b_after = store.get_payload(
        points_b_after_repair[0].source_evidence_set_ref.object_id,
        revision=points_b_after_repair[0].source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence_a["member_refs"]
    } == {(promise_a_id, 1)}
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence_b_after["member_refs"]
    } == {(promise_b.promise_id, 1)}
    assert runtime_a.ai_self_tracker._rapport_snapshot_reconciliation_pending is False


def test_interrupted_ai_self_rapport_summary_survives_restart_and_chat_recall(tmp_path, monkeypatch):
    db = tmp_path / "interrupted-ai-self-rapport-summary-restart-chat.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    now = datetime.now(timezone.utc)
    event_at = now - timedelta(days=3)
    promise_text = "synthetic_test_only Promise persisted before interrupted Rapport projection"
    summary_marker = "synthetic_test_only AI Self Rapport recovery summary durable recall marker"
    first_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
        dimension_summary_handler=lambda prepared: (
            summary_marker + ": "
            + " ".join(source.text for source in prepared.sources)
        ),
    )

    original_record_point = first_runtime.ai_self_tracker.dimension_curves.record_point
    failures = 0

    def interrupt_curve_write_once(**kwargs):
        nonlocal failures
        if failures == 0:
            failures += 1
            raise RuntimeError("synthetic interruption before Rapport CurvePoint write")
        return original_record_point(**kwargs)

    monkeypatch.setattr(
        first_runtime.ai_self_tracker.dimension_curves,
        "record_point",
        interrupt_curve_write_once,
    )
    with pytest.raises(RuntimeError, match="synthetic interruption before Rapport CurvePoint write"):
        first_runtime.ai_self_tracker.record_promise(
            description=promise_text,
            committed_at=event_at,
        )
    persisted_claims = [
        item for item in store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=AI_SELF_SUBJECT_ID,
        )
        if item.get("content") == promise_text
        and item.get("metadata", {}).get("target_user_id") == "user_1"
    ]
    assert len(persisted_claims) == 1
    promise_id = persisted_claims[0]["object_id"]
    assert first_runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is True
    assert first_runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth"
    ) == []

    # Summary maintenance must cross the live recovery barrier and consume the
    # exact EvidenceSet-backed CurvePoint created by the replay.
    scheduled = first_runtime.run_due_dimension_summaries(
        now=now + timedelta(minutes=2),
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert first_runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False
    recovered_points = first_runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(recovered_points) == 1
    recovered_point = recovered_points[0]
    assert recovered_point.source_evidence_set_ref is not None
    evidence = store.get_payload(
        recovered_point.source_evidence_set_ref.object_id,
        revision=recovered_point.source_evidence_set_ref.revision,
    )
    assert {
        (ref["object_id"], ref["revision"])
        for ref in evidence["member_refs"]
    } == {(promise_id, 1)}

    committed_ai_self_summaries = []
    for receipt in scheduled.commits:
        payload = store.get_payload(receipt.object_id, revision=receipt.revision)
        metadata = payload.get("metadata") or {}
        if (
            payload.get("object_type") == ObjectType.SUMMARY.value
            and metadata.get("dimension") == "dim:ai_rapport_depth"
            and metadata.get("ai_self_owner_id") == "user_1"
            and payload.get("summary_status") == "current"
        ):
            committed_ai_self_summaries.append((receipt, payload))
    assert len(committed_ai_self_summaries) == 1
    summary_receipt, summary_payload = committed_ai_self_summaries[0]
    summary_source_refs = {
        (ref["object_id"], ref["revision"])
        for ref in summary_payload["source_refs"]
    }
    assert (recovered_point.object_id, recovered_point.revision) in summary_source_refs
    assert summary_payload["subject_id"] == AI_SELF_SUBJECT_ID
    assert summary_marker in summary_payload["content"]

    # Reopen both the durable World and search index; a fresh chat runtime must
    # automatically recall the exact Summary revision without a manual repair.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    observed = {"card_ids": set(), "search_revisions": {}}

    def recall_model(snapshot):
        observed["card_ids"].update(
            card["object_id"] for card in snapshot.cockpit["memory_cards"]
        )
        if not snapshot.capability_history:
            assert summary_receipt.object_id in observed["card_ids"]
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": summary_marker, "limit": 20},
                    ),
                )
            )
        assert len(snapshot.capability_history) == 1
        result = snapshot.capability_history[-1]
        assert result.ok is True
        observed["search_revisions"] = {
            item["object_id"]: item["revision"]
            for item in result.data
        }
        assert observed["search_revisions"].get(summary_receipt.object_id) == summary_receipt.revision
        return ModelDirective(response="Recovered AI Self Rapport Summary was recalled after restart.")

    restarted_runtime = FusedTurnRuntime(
        store=reopened_store,
        index=reopened_index,
        model_handler=recall_model,
        subject_id="user_1",
    )
    turn = restarted_runtime.run_turn(
        session_id="synthetic-ai-self-rapport-summary-restart-chat",
        turn_index=1,
        user_input=f"请根据之前的记忆继续：{summary_marker}",
        current_topic=summary_marker,
        occurred_at=now + timedelta(minutes=5),
    )
    assert turn.runtime.termination_reason == "responded"
    assert turn.runtime.response == "Recovered AI Self Rapport Summary was recalled after restart."
    assert summary_receipt.object_id in observed["card_ids"]
    assert observed["search_revisions"][summary_receipt.object_id] == summary_receipt.revision


def test_synthetic_all_dimensions_retries_when_promise_ledger_advances_during_projection(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-all-dimensions-ledger-race.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    monkeypatch.setattr(peer, "record_rapport_snapshot", lambda **_kwargs: None)
    runtime._active_turn_time = datetime.now(timezone.utc) + timedelta(minutes=5)
    original_project = AllDimensionsProjectionService.project
    calls = 0

    def advance_during_projection(service, **kwargs):
        nonlocal calls
        calls += 1
        result = original_project(service, **kwargs)
        if calls == 1:
            peer.record_promise(
                description="synthetic_test_only Promise arrives during ALL_DIMENSIONS source selection",
                committed_at=datetime.now(timezone.utc),
            )
        return result

    monkeypatch.setattr(AllDimensionsProjectionService, "project", advance_during_projection)
    projection = runtime._request_all_dimensions_projection(
        dimensions=("dim:ai_rapport_depth",),
        window_start=(runtime._active_turn_time - timedelta(days=1)).isoformat(),
        window_end=(runtime._active_turn_time + timedelta(days=1)).isoformat(),
    )

    assert calls == 2
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False
    assert projection["world_revision"] <= store.current_world_revision()
    items = [
        item
        for slice_ in projection["slices"]
        for item in slice_["items"]
    ]
    assert any(item["object_type"] == "dimension_curve_point" for item in items)


def test_synthetic_summary_scheduler_rejects_sources_invalidated_during_generation(
    tmp_path,
):
    db = tmp_path / "synthetic-summary-ledger-race.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    promise_event_at = datetime.now(timezone.utc) - timedelta(days=3)
    peer = None
    peer_advanced = False

    def generate(_prepared):
        nonlocal peer_advanced
        if peer is not None and not peer_advanced:
            peer.record_promise(
                description="synthetic_test_only Promise advances after Summary source preparation",
                committed_at=promise_event_at + timedelta(minutes=1),
            )
            peer_advanced = True
        return "synthetic_test_only Summary must not publish from invalidated Rapport sources"

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
        dimension_summary_handler=generate,
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    runtime.ai_self_tracker.record_promise(
        description="synthetic_test_only first Promise seeds Summary window",
        committed_at=promise_event_at,
    )
    peer._rapport_snapshot_reconciled_fingerprint = peer._rapport_promise_revision_fingerprint()
    monkeypatch_peer = peer.record_rapport_snapshot
    peer.record_rapport_snapshot = lambda **_kwargs: None
    result = runtime.run_due_dimension_summaries(
        now=promise_event_at + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )
    peer.record_rapport_snapshot = monkeypatch_peer

    assert result.failed
    assert not result.commits
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False
    current_points = runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert current_points[-1].metadata["active_promises"] == 2



def test_synthetic_ordinary_turn_recovers_peer_ledger_advance_after_rapport_post_cas_fingerprint(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-ordinary-turn-post-cas-peer-advance.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only ordinary turn recovered the peer Promise"
        ),
        subject_id="user_1",
    )
    writer = runtime.ai_self_tracker
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    monkeypatch.setattr(peer, "record_rapport_snapshot", lambda **_kwargs: None)

    first_event_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    second_event_at = first_event_at + timedelta(minutes=1)
    original_fingerprint = writer._rapport_promise_revision_fingerprint
    fingerprint_reads = 0

    def advance_peer_after_post_cas_fingerprint_read(claims=None):
        nonlocal fingerprint_reads
        fingerprint_reads += 1
        observed = original_fingerprint(claims)
        if fingerprint_reads == 3:
            # record_promise calls this third time after the CurvePoint CAS.
            # Commit the peer Promise only after the fingerprint value has been
            # read but before the writer caches that value and clears pending.
            peer.record_promise(
                description=(
                    "synthetic_test_only peer Promise lands after the post-CAS fingerprint read"
                ),
                committed_at=second_event_at,
            )
        return observed

    monkeypatch.setattr(
        writer,
        "_rapport_promise_revision_fingerprint",
        advance_peer_after_post_cas_fingerprint_read,
    )
    writer.record_promise(
        description="synthetic_test_only initial Promise for the ordinary-turn race",
        committed_at=first_event_at,
    )

    assert fingerprint_reads >= 3
    # The deliberately narrow race leaves the writer's in-memory cache stale.
    assert writer._rapport_snapshot_reconciliation_pending is False
    stale_point = writer.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=False,
        limit=1,
    )[0]
    assert stale_point.metadata["active_promises"] == 1

    outcome = runtime.run_turn(
        session_id="synthetic-post-cas-peer-promise-recovery",
        turn_index=1,
        user_input="synthetic_test_only continue after the peer updated AI Self memory",
        current_topic=None,
        occurred_at=datetime.now(timezone.utc) + timedelta(seconds=1),
    )

    assert outcome.runtime.termination_reason == "responded"
    assert outcome.runtime.response == (
        "synthetic_test_only ordinary turn recovered the peer Promise"
    )
    current = writer.get_mind_summary()
    assert {
        item["desc"] for item in current["outstanding_promises"]
    } == {
        "synthetic_test_only initial Promise for the ordinary-turn race",
        "synthetic_test_only peer Promise lands after the post-CAS fingerprint read",
    }
    latest_point = writer.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=False,
        limit=1,
    )[0]
    assert latest_point.metadata["active_promises"] == 2
    assert writer._rapport_snapshot_reconciliation_pending is False



@pytest.mark.parametrize("source_path", ["topic_match", "memory_directive_anchor", "antecedent_fallback"])
def test_synthetic_recommendation_delivery_rechecks_source_admission_on_all_paths(
    tmp_path,
    source_path,
):
    db = tmp_path / f"synthetic-recommendation-delivery-{source_path}.sqlite"
    store = SQLiteWorldStore(db)
    ingest = ConversationIngestor(store, subject_id="user_1")
    source_text = {
        "topic_match": "synthetic direct topic source: cobalt project filing protocol",
        "memory_directive_anchor": "请记住 synthetic memory directive source: cobalt archive protocol",
        "antecedent_fallback": "synthetic antecedent source: cobalt folder migration details",
    }[source_path]
    prior = ingest.commit_turn(
        session_id=f"synthetic-prior-{source_path}",
        turn_index=1,
        user_text=source_text,
        assistant_text="synthetic assistant echo is not a recommendation source",
        occurred_at=NOW - timedelta(days=1),
    )
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only delivery guard completed"
        ),
        subject_id="user_1",
    )
    index.rebuild()

    admission = {"allow": True, "target_calls": 0}

    def external_admission(object_id, _object_type, _payload):
        if object_id == prior.user_observation_id:
            admission["target_calls"] += 1
            return admission["allow"]
        return True

    runtime._external_source_admission = external_admission
    recommender = ProactiveMemoryRecommender(
        index=index,
        store=runtime._cutoff_store(NOW),
        default_limit=5,
        source_admission=lambda object_id, object_type, payload: (
            runtime._admit_memory_source_at(
                object_id,
                object_type,
                payload,
                knowledge_cutoff=NOW,
            )
        ),
    )
    options = {
        "topic_match": {
            "current_topic": "cobalt project filing",
        },
        "memory_directive_anchor": {
            "current_topic": "unmatched synthetic directive topic",
            "memory_directive_reference": True,
            "current_utterance": "我刚才让你记住的那句话是什么？",
        },
        "antecedent_fallback": {
            "current_topic": "unmatched synthetic antecedent query 88429",
            "antecedent_fallback": True,
        },
    }[source_path]
    bundle = recommender.recommend(
        subject_id="user_1",
        source_subject_ids=("user_1",),
        as_of=NOW,
        **options,
    )
    selected = next(
        card for card in bundle.cards
        if card.object_id == prior.user_observation_id
    )
    expected_reason = {
        "topic_match": "current_topic_index_overlap",
        "memory_directive_anchor": "explicit_memory_directive_anchor",
        "antecedent_fallback": "cross_session_antecedent_candidate",
    }[source_path]
    assert selected.match_reason == expected_reason
    assert admission["target_calls"] >= 1

    # Simulate a durable source-admission decision between candidate selection
    # and context delivery. Every source path converges at the same prompt boundary.
    admission["allow"] = False
    final_check = runtime._recommendation_delivery_guard(selected, as_of=NOW)
    assert final_check.ok is False
    assert final_check.reason == "source_admission_rejected"
    assert admission["target_calls"] >= 2


@pytest.mark.parametrize("cutoff_is_after_peer_write", [False, True])
def test_synthetic_ordinary_turn_retries_recommendation_after_peer_ledger_advance_without_cutoff_leak(
    tmp_path,
    monkeypatch,
    cutoff_is_after_peer_write,
):
    db = tmp_path / f"synthetic-recommendation-snapshot-fence-{cutoff_is_after_peer_write}.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    peer_receipt = {}
    calls = {"count": 0}

    cutoff = (
        datetime.now(timezone.utc) + timedelta(days=1)
        if cutoff_is_after_peer_write
        else NOW
    )
    observed = {"card_ids": set()}

    def model(snapshot):
        card_ids = {card["object_id"] for card in snapshot.cockpit["memory_cards"]}
        observed["card_ids"] = card_ids
        promise_id = peer_receipt["promise"].promise_id
        if cutoff_is_after_peer_write:
            assert promise_id in card_ids
        else:
            # The peer claim and its repaired CurvePoint are learned after this
            # turn's fixed knowledge cutoff; reconciliation must not time-travel.
            assert promise_id not in card_ids
        return ModelDirective(
            response="synthetic_test_only recommendation snapshot fence completed"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    original_recommend = ProactiveMemoryRecommender.recommend

    def advance_peer_during_first_selection(recommender, **kwargs):
        result = original_recommend(recommender, **kwargs)
        calls["count"] += 1
        if calls["count"] == 1:
            peer_receipt["promise"] = peer.record_promise(
                description="synthetic_test_only peer ledger marker for ordinary turn recommendation",
                committed_at=(
                    cutoff - timedelta(minutes=1)
                    if cutoff_is_after_peer_write
                    else cutoff + timedelta(minutes=1)
                ),
            )
        return result

    monkeypatch.setattr(
        ProactiveMemoryRecommender,
        "recommend",
        advance_peer_during_first_selection,
    )

    result = runtime.run_turn(
        session_id=f"synthetic-recommendation-snapshot-fence-{cutoff_is_after_peer_write}",
        turn_index=1,
        user_input="我们之前讨论过这个，继续",
        current_topic="synthetic peer ledger marker",
        occurred_at=cutoff,
    )

    assert result.runtime.response == (
        "synthetic_test_only recommendation snapshot fence completed"
    )
    assert calls["count"] == 2
    assert result.recommendation.world_revision <= store.current_world_revision()
    assert (peer_receipt["promise"].promise_id in observed["card_ids"]) is cutoff_is_after_peer_write



def test_synthetic_ordinary_turn_rechecks_promise_snapshot_after_context_assembly(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-final-prompt-snapshot-fence.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    cutoff = datetime.now(timezone.utc) + timedelta(days=1)
    peer_description = (
        "synthetic_test_only peer Promise committed between context assembly and model delivery"
    )
    peer_receipt = {}
    assembly_calls = {"count": 0}
    selection_calls = {"count": 0}

    def model(snapshot):
        promises = snapshot.cockpit["ai_identity"]["outstanding_promises"]
        assert any(item["desc"] == peer_description for item in promises)
        return ModelDirective(
            response="synthetic_test_only final prompt snapshot fence completed"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    original_assemble = runtime.context_controller.assemble

    def advance_peer_after_first_context(**kwargs):
        assembled = original_assemble(**kwargs)
        assembly_calls["count"] += 1
        if assembly_calls["count"] == 1:
            peer_receipt["promise"] = peer.record_promise(
                description=peer_description,
                committed_at=cutoff - timedelta(minutes=1),
            )
        return assembled

    monkeypatch.setattr(
        runtime.context_controller,
        "assemble",
        advance_peer_after_first_context,
    )
    original_recommend = ProactiveMemoryRecommender.recommend

    def count_recommendation_selection(recommender, **kwargs):
        selection_calls["count"] += 1
        return original_recommend(recommender, **kwargs)

    monkeypatch.setattr(
        ProactiveMemoryRecommender,
        "recommend",
        count_recommendation_selection,
    )
    result = runtime.run_turn(
        session_id="synthetic-final-prompt-snapshot-fence",
        turn_index=1,
        user_input="继续之前的 synthetic peer Promise 记忆",
        current_topic="synthetic peer Promise memory",
        occurred_at=cutoff,
    )

    assert result.runtime.response == (
        "synthetic_test_only final prompt snapshot fence completed"
    )
    assert peer_receipt["promise"].promise_id
    assert assembly_calls["count"] == 2
    assert selection_calls["count"] == 2



def test_synthetic_summary_unchanged_fast_path_reprepares_after_peer_promise_race(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-summary-unchanged-fast-path-race.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    promise_event_at = datetime.now(timezone.utc) - timedelta(days=4)
    now = datetime.now(timezone.utc) + timedelta(days=1)
    summaries_generated = []

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
        dimension_summary_handler=lambda prepared: (
            summaries_generated.append(prepared)
            or "synthetic_test_only Summary generated from guarded sources"
        ),
    )
    runtime.ai_self_tracker.record_promise(
        description="synthetic_test_only original Promise for stable Summary",
        committed_at=promise_event_at,
    )
    initial = runtime.run_due_dimension_summaries(
        now=now,
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )
    assert initial.commits

    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    scheduler = runtime.dimension_summary_scheduler
    original_unchanged = scheduler._unchanged
    race = {"injected": False}

    def advance_peer_during_unchanged(prepared):
        was_unchanged = original_unchanged(prepared)
        if not race["injected"]:
            race["injected"] = True
            peer.record_promise(
                description="synthetic_test_only peer Promise arrives inside unchanged Summary check",
                committed_at=promise_event_at + timedelta(minutes=1),
            )
        return was_unchanged

    monkeypatch.setattr(scheduler, "_unchanged", advance_peer_during_unchanged)
    summaries_before = len(summaries_generated)
    result = runtime.run_due_dimension_summaries(
        now=now,
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )

    assert race["injected"] is True
    assert result.failed == ()
    assert result.commits
    assert not result.skipped_unchanged
    generated = summaries_generated[summaries_before:]
    assert generated
    current_points = runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert current_points[-1].metadata["active_promises"] == 2
    refreshed_ref = (current_points[-1].object_id, current_points[-1].revision)
    assert any(
        refreshed_ref in {
            (source.object_id, source.revision)
            for source in prepared.sources
        }
        for prepared in generated
    )



def test_synthetic_first_turn_after_restart_recovers_ai_self_memory_and_fully_catches_up_index(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-restart-first-turn-memory-catchup.sqlite"
    store = SQLiteWorldStore(db)
    writer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    # Simulate a process crash after the durable Promise commit but before its
    # separate EvidenceSet/CurvePoint projection commit.
    monkeypatch.setattr(writer, "record_rapport_snapshot", lambda **_kwargs: None)
    promise = writer.record_promise(
        description="synthetic_test_only restart recovery Promise for first ordinary turn",
        committed_at=datetime.now(timezone.utc) - timedelta(minutes=2),
    )
    assert writer._rapport_snapshot_reconciliation_pending is True
    assert writer.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    ) == []

    prior = ConversationIngestor(store, subject_id="user_1").commit_turn(
        session_id="synthetic-restart-prior-session",
        turn_index=1,
        user_text="synthetic_test_only restart memory anchor: rapport_tier 亲和陪伴",
        assistant_text="synthetic_test_only prior assistant echo is not a memory source",
        occurred_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only first turn recovered durable memory"
        ),
        subject_id="user_1",
    )

    recovered_points = runtime.ai_self_tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )
    assert len(recovered_points) == 1
    recovered_point = recovered_points[0]
    assert recovered_point.source_evidence_set_ref is not None
    assert runtime.ai_self_tracker._rapport_snapshot_reconciliation_pending is False

    # Rebuildable index is deliberately empty while World and recovered CurvePoint
    # are durable. The first pass only indexes one complete commit; subsequent
    # catch_up passes must drain the remaining lag before recommendation begins.
    index.drop_projection()
    assert index.lag() > 0
    original_catch_up = index.catch_up
    catch_up_calls = {"count": 0}

    def partial_first_catch_up(*, max_rows=50_000):
        catch_up_calls["count"] += 1
        if catch_up_calls["count"] == 1:
            applied = original_catch_up(max_rows=1)
            assert applied > 0
            assert index.lag() > 0
            return applied
        return original_catch_up(max_rows=max_rows)

    monkeypatch.setattr(index, "catch_up", partial_first_catch_up)
    visible = {}

    def model(snapshot):
        ids = {card["object_id"] for card in snapshot.cockpit["memory_cards"]}
        visible["ids"] = ids
        assert recovered_point.object_id in ids
        assert prior.user_observation_id in ids
        assert promise.promise_id
        return ModelDirective(
            response="synthetic_test_only first turn recovered durable memory"
        )

    runtime.cognitive_runtime.model_handler = model
    result = runtime.run_turn(
        session_id="synthetic-restart-first-turn-current",
        turn_index=1,
        user_input="继续之前关于 rapport_tier 亲和陪伴的讨论",
        current_topic="rapport_tier 亲和陪伴",
        occurred_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    assert result.runtime.response == (
        "synthetic_test_only first turn recovered durable memory"
    )
    assert catch_up_calls["count"] >= 2
    assert index.lag() == 0
    assert recovered_point.object_id in visible["ids"]
    assert prior.user_observation_id in visible["ids"]



def test_synthetic_chat_delivery_rejects_current_summary_after_new_source_arrives(
    tmp_path,
):
    db = tmp_path / "synthetic-summary-read-side-freshness.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    baseline_now = datetime.now(timezone.utc)
    event_at = baseline_now - timedelta(days=4)
    # The CurvePoint is durably learned now even though its event time is historical.
    # Generate the Summary only after the source container is actually visible.
    summary_now = baseline_now + timedelta(seconds=1)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
        dimension_summary_handler=lambda _prepared: (
            "synthetic_test_only Summary pinned to the first Rapport CurvePoint"
        ),
    )
    runtime.ai_self_tracker.record_promise(
        description="synthetic_test_only first Promise summarized before peer advance",
        committed_at=event_at,
    )
    created = runtime.run_due_dimension_summaries(
        now=summary_now,
        scales=(SummaryScale.DAY,),
        dimensions=("dim:ai_rapport_depth",),
        max_jobs=8,
    )
    assert created.commits
    summaries = [
        store.get_payload(item.object_id, revision=item.revision)
        for item in created.commits
        if store.get_payload(item.object_id, revision=item.revision).get("object_type")
        == ObjectType.SUMMARY.value
    ]
    summary_payload = next(
        item for item in summaries
        if item.get("metadata", {}).get("dimension") == "dim:ai_rapport_depth"
        and item.get("summary_status") == "current"
    )
    card = SimpleNamespace(
        object_id=summary_payload["object_id"],
        revision=summary_payload["revision"],
        object_type=ObjectType.SUMMARY.value,
    )
    before = runtime._recommendation_delivery_guard(
        card,
        as_of=datetime.now(timezone.utc) + timedelta(minutes=1),
    )
    assert before.ok is True

    # A new admitted Promise creates a distinct CurvePoint in the same summary
    # window; the old CurvePoint remains individually current, so only a
    # complete source-set comparison can detect the stale CURRENT Summary.
    runtime.ai_self_tracker.record_promise(
        description="synthetic_test_only second Promise arrives before stale Summary maintenance",
        committed_at=event_at + timedelta(minutes=1),
    )
    still_current = store.get_payload(summary_payload["object_id"])
    assert still_current["summary_status"] == "current"

    after = runtime._recommendation_delivery_guard(
        card,
        as_of=datetime.now(timezone.utc) + timedelta(minutes=2),
    )
    assert after.ok is False
    assert after.reason == "summary_source_snapshot_stale"
    # The read gate denies this stale snapshot even though scheduler maintenance
    # has not yet persisted the forward STALE revision.
    assert store.get_payload(summary_payload["object_id"])["summary_status"] == "current"



def test_synthetic_antecedent_without_topic_recovers_ai_rapport_curvepoint(tmp_path):
    db = tmp_path / "synthetic-antecedent-no-topic-rapport.sqlite"
    store = SQLiteWorldStore(db)
    cutoff = datetime.now(timezone.utc) + timedelta(minutes=5)
    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    tracker.record_promise(
        description="synthetic_test_only durable AI-self Rapport CurvePoint fallback anchor",
        committed_at=cutoff - timedelta(minutes=2),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
    )
    recommender = ProactiveMemoryRecommender(
        index=index,
        store=runtime._cutoff_store(cutoff),
        default_limit=5,
        source_admission=lambda object_id, object_type, payload: (
            runtime._recommendation_source_is_admitted(
                object_id,
                object_type,
                payload,
                knowledge_cutoff=cutoff,
            )
        ),
    )
    result = recommender.recommend(
        current_topic=None,
        subject_id="user_1",
        source_subject_ids=("user_1", AI_SELF_SUBJECT_ID),
        history_needed=False,
        antecedent_fallback=True,
        as_of=cutoff,
    )
    point = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )[-1]
    card = next(item for item in result.cards if item.object_id == point.object_id)
    assert card.match_reason == "ai_self_rapport_antecedent"


def test_synthetic_recovered_rapport_card_survives_large_conversation_summary_budget_pressure():
    from aios_core.context.controller import ContextController
    from aios_core.recommendation.proactive import MemoryCard, RecommendationBundle

    curve_card = MemoryCard(
        object_id="synthetic_curve_rapport",
        revision=1,
        object_type=ObjectType.DIMENSION_CURVE_POINT.value,
        dimension="dim:ai_rapport_depth",
        excerpt="synthetic_test_only recovered AI-self Rapport CurvePoint",
        retrieval_score=0,
        match_reason="ai_self_rapport_antecedent",
    )
    recommendation = RecommendationBundle(
        current_topic="synthetic relationship continuity",
        topic_gate_open=True,
        world_revision=1,
        index_watermark=1,
        cards=(curve_card,),
        reason="synthetic_test_only antecedent fallback",
    )
    controller = ContextController(default_token_budget=128)
    context = controller.assemble(
        user_input="继续之前的讨论",
        current_topic="synthetic relationship continuity",
        recommendation=recommendation,
        conversation_summaries=(
            {"summary": "synthetic_test_only oversized same-session digest " * 400},
        ),
        token_budget=128,
        card_guard=lambda _card: PromptCardCheck(ok=True, reason="ok"),
    )
    assert [card.object_id for card in context.memory_cards] == [
        "synthetic_curve_rapport"
    ]
    assert context.dropped_sections.get("conversation_summaries") == 1
    assert context.truncated is True


def test_synthetic_summary_freshness_recovers_nested_lower_scale_source_missing_from_index(
    tmp_path,
):
    from aios_core.ingest.conversation import INTERACTION_DIMENSION
    from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

    db = tmp_path / "synthetic-summary-nested-index-fallback.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    summary_now = datetime.now(timezone.utc)
    ingest = ConversationIngestor(store, subject_id="user_1")
    ingest.commit_turn(
        session_id="synthetic-week-a",
        turn_index=1,
        user_text="synthetic_test_only nested summary source fact alpha",
        assistant_text="synthetic assistant response alpha is not user fact",
        occurred_at=summary_now - timedelta(days=8),
    )
    ingest.commit_turn(
        session_id="synthetic-week-b",
        turn_index=1,
        user_text="synthetic_test_only nested summary source fact beta",
        assistant_text="synthetic assistant response beta is not user fact",
        occurred_at=summary_now - timedelta(days=7),
    )
    index.rebuild()
    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic_test_only {prepared.granularity} "
            + " ".join(source.text for source in prepared.sources)
        ),
        subject_id="user_1",
    )
    result = scheduler.run_due(
        now=summary_now,
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=20,
    )
    assert result.commits
    summaries = [
        store.get_payload(receipt.object_id, revision=receipt.revision)
        for receipt in result.commits
        if store.get_payload(receipt.object_id, revision=receipt.revision).get("object_type")
        == ObjectType.SUMMARY.value
    ]
    week = next(item for item in summaries if item.get("granularity") == "week")
    day_refs = [
        ref for ref in week["source_refs"]
        if store.get_payload(ref["object_id"], revision=ref["revision"]).get("granularity")
        == "day"
    ]
    assert day_refs

    day_id = day_refs[0]["object_id"]
    with index._connect() as conn:
        conn.execute("DELETE FROM search_postings WHERE object_id=?", (day_id,))
        conn.execute("DELETE FROM search_doc WHERE object_id=?", (day_id,))
        conn.execute("DELETE FROM search_occurred WHERE object_id=?", (day_id,))
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
    )
    assert runtime._summary_source_snapshot_is_fresh(
        week,
        as_of=summary_now + timedelta(minutes=2),
    ) is True


def test_synthetic_summary_freshness_fails_closed_when_large_window_search_page_saturates(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-summary-large-window-saturation.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_1",
    )
    cutoff = datetime.now(timezone.utc) + timedelta(minutes=2)
    saturated_page = SimpleNamespace(
        lag=0,
        hits=[SimpleNamespace(object_id=f"synthetic_hit_{i}") for i in range(72)],
    )
    monkeypatch.setattr(index, "search_mind", lambda **_kwargs: saturated_page)
    summary_payload = {
        "object_id": "synthetic_large_window_summary",
        "subject_id": "user_1",
        "object_type": ObjectType.SUMMARY.value,
        "metadata": {"dimension": "dim:synthetic_large_window"},
        "granularity": "day",
        "summary_time": {
            "start": (cutoff - timedelta(days=365)).isoformat(),
            "end": cutoff.isoformat(),
        },
        "coverage": {"max_source_objects": 1},
        "source_refs": [{"object_id": "synthetic_source", "revision": 1}],
    }
    assert runtime._summary_source_snapshot_is_fresh(
        summary_payload,
        as_of=cutoff,
    ) is False



def test_synthetic_ordinary_turn_recovers_ai_rapport_antecedent_end_to_end_with_owner_isolation(
    tmp_path,
):
    db = tmp_path / "synthetic-ordinary-turn-rapport-antecedent-e2e.sqlite"
    store = SQLiteWorldStore(db)
    cutoff = NOW + timedelta(minutes=5)
    tracker = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    receipt = tracker.record_promise(
        description=(
            "synthetic_test_only end-to-end AI-self Rapport continuity anchor "
            "for a cross-session elliptical follow-up"
        ),
        committed_at=cutoff - timedelta(minutes=2),
    )
    point = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth",
        ascending=True,
    )[-1]
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    seen = {}

    def model(snapshot):
        topic_state = snapshot.cockpit["task_context"]["topic_state"]
        cards = snapshot.cockpit["memory_cards"]
        seen["topic_state"] = topic_state
        seen["cards"] = cards
        assert topic_state["antecedent_recall_needed"] is True
        assert topic_state["history_may_help"] is True
        assert any(
            item["object_id"] == point.object_id
            and item["match_reason"] == "ai_self_rapport_antecedent"
            for item in cards
        )
        return ModelDirective(
            response="synthetic_test_only recovered Rapport reached ordinary-turn model"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    result = runtime.run_turn(
        session_id="synthetic-rapport-cross-session-current",
        turn_index=1,
        user_input="继续",
        current_topic=None,
        occurred_at=cutoff,
    )

    assert receipt.promise_id
    assert result.runtime.response == (
        "synthetic_test_only recovered Rapport reached ordinary-turn model"
    )
    assert any(
        item["object_id"] == point.object_id
        for item in result.context.model_dump(mode="python")["memory_cards"]
    )
    assert result.recommendation.reason in {
        "cross_session_antecedent_candidates",
        "topic_matched_history_with_antecedent_candidates",
    }

    # AI_SELF_SUBJECT_ID is a shared structural subject; its Rapport projection
    # must still be owner-scoped to the user whose Promise ledger produced it.
    other_user_runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic no-op"),
        subject_id="user_2",
    )
    point_payload = store.get_payload(point.object_id, revision=point.revision)
    assert other_user_runtime._recommendation_source_is_admitted(
        point.object_id,
        ObjectType.DIMENSION_CURVE_POINT.value,
        point_payload,
        knowledge_cutoff=cutoff,
    ) is False



def test_synthetic_ordinary_turn_reselects_after_non_promise_source_arrives_during_context_assembly(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-final-world-snapshot-fence.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    cutoff = NOW + timedelta(minutes=10)
    peer_ingestor = ConversationIngestor(store, subject_id="user_1")
    peer_result = {}
    assemblies = {"count": 0}
    model_observed = {"ids": set()}

    def model(snapshot):
        ids = {
            item["object_id"]
            for item in snapshot.cockpit["memory_cards"]
        }
        model_observed["ids"].update(ids)
        assert peer_result["turn"].user_observation_id in ids
        return ModelDirective(
            response="synthetic_test_only non-Promise source reached final model handoff"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    original_assemble = runtime.context_controller.assemble

    def commit_peer_after_context_assembly(**kwargs):
        assembled = original_assemble(**kwargs)
        assemblies["count"] += 1
        if assemblies["count"] == 1:
            # This is a durable Observation write, deliberately not an AI-Self
            # Promise update. Promise fingerprint alone cannot detect this race.
            peer_result["turn"] = peer_ingestor.commit_turn(
                session_id="synthetic-peer-memory-source",
                turn_index=1,
                user_text=(
                    "synthetic_test_only cobalt archive retrieval detail "
                    "arrived after the first prompt context was assembled"
                ),
                assistant_text="synthetic assistant echo is not a memory source",
                occurred_at=cutoff - timedelta(minutes=1),
            )
        return assembled

    monkeypatch.setattr(
        runtime.context_controller,
        "assemble",
        commit_peer_after_context_assembly,
    )
    result = runtime.run_turn(
        session_id="synthetic-current-world-fence",
        turn_index=1,
        user_input="我们之前讨论的 cobalt archive retrieval",
        occurred_at=cutoff,
    )

    assert result.runtime.response == (
        "synthetic_test_only non-Promise source reached final model handoff"
    )
    assert assemblies["count"] == 2
    assert (
        peer_result["turn"].user_observation_id
        in {
            item.object_id
            for item in result.recommendation.cards
        }
    )
    assert peer_result["turn"].user_observation_id in model_observed["ids"]
    assert index.lag() == 0



def test_synthetic_ordinary_turn_ignores_non_promise_source_learned_after_cutoff(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-future-knowledge-cutoff-fence.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    cutoff = NOW + timedelta(minutes=20)
    peer_ingestor = ConversationIngestor(store, subject_id="user_1")
    peer_result = {}
    assemblies = {"count": 0}
    observed = {}
    recommendation_snapshots = []
    original_recommend = ProactiveMemoryRecommender.recommend

    def record_recommendation_snapshot(recommender, **kwargs):
        cutoff_revision = store.world_revision_at_knowledge_cutoff(kwargs["as_of"])
        bundle = original_recommend(recommender, **kwargs)
        recommendation_snapshots.append((cutoff_revision, bundle.world_revision))
        return bundle

    monkeypatch.setattr(
        ProactiveMemoryRecommender,
        "recommend",
        record_recommendation_snapshot,
    )

    def model(snapshot):
        ids = {
            item["object_id"]
            for item in snapshot.cockpit["memory_cards"]
        }
        observed["ids"] = ids
        assert peer_result["turn"].user_observation_id not in ids
        return ModelDirective(
            response="synthetic_test_only future-learned source stayed beyond cutoff"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    original_assemble = runtime.context_controller.assemble

    def commit_future_peer_after_context(**kwargs):
        assembled = original_assemble(**kwargs)
        assemblies["count"] += 1
        if assemblies["count"] == 1:
            peer_result["turn"] = peer_ingestor.commit_turn(
                session_id="synthetic-future-knowledge-session",
                turn_index=1,
                user_text=(
                    "synthetic_test_only future learned memory must not enter "
                    "the earlier turn's knowledge snapshot"
                ),
                assistant_text="synthetic future assistant echo is not a memory source",
                occurred_at=cutoff + timedelta(minutes=1),
            )
        return assembled

    monkeypatch.setattr(
        runtime.context_controller,
        "assemble",
        commit_future_peer_after_context,
    )
    result = runtime.run_turn(
        session_id="synthetic-historical-current-turn",
        turn_index=1,
        user_input="Recall the synthetic future learned memory boundary",
        current_topic="synthetic future learned memory boundary",
        occurred_at=cutoff,
    )

    assert result.runtime.response == (
        "synthetic_test_only future-learned source stayed beyond cutoff"
    )
    # A post-cutoff write changes the global revision, but not the knowledge
    # revision visible to this turn. No discard/reassembly is warranted.
    assert assemblies["count"] == 1
    assert peer_result["turn"].user_observation_id not in observed["ids"]
    # Compare the bundle with the cutoff revision sampled when that bundle was
    # selected. The later model handoff may include unrelated in-turn ledger
    # commits, so a post-handoff global revision is a different snapshot.
    assert len(recommendation_snapshots) == 1
    assert recommendation_snapshots[0][0] == recommendation_snapshots[0][1]
    assert result.recommendation.world_revision == recommendation_snapshots[0][1]



def test_synthetic_ordinary_turn_detects_in_cutoff_write_between_final_revision_and_index_samples(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-double-collect-cutoff-fence.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    cutoff = NOW + timedelta(minutes=30)
    peer_ingestor = ConversationIngestor(store, subject_id="user_1")
    peer_result = {}
    context_state = {"assembled": False, "assemblies": 0}
    injected = {"done": False}
    original_assemble = None
    original_cutoff_revision = store.world_revision_at_knowledge_cutoff
    recommendation_snapshots = []
    original_recommend = ProactiveMemoryRecommender.recommend

    def record_recommendation_snapshot(recommender, **kwargs):
        cutoff_revision = original_cutoff_revision(kwargs["as_of"])
        bundle = original_recommend(recommender, **kwargs)
        recommendation_snapshots.append(
            (cutoff_revision, bundle.world_revision, bundle.index_watermark)
        )
        return bundle

    def model(snapshot):
        cards = snapshot.cockpit["memory_cards"]
        assert any(
            card["object_id"] == peer_result["turn"].user_observation_id
            for card in cards
        )
        return ModelDirective(
            response="synthetic_test_only double-collected cutoff source reached model"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    original_assemble = runtime.context_controller.assemble

    def mark_context_assembled(**kwargs):
        value = original_assemble(**kwargs)
        context_state["assembled"] = True
        context_state["assemblies"] += 1
        return value

    def inject_after_first_final_cutoff_sample(value):
        revision = original_cutoff_revision(value)
        if context_state["assembled"] and not injected["done"]:
            injected["done"] = True
            peer_result["turn"] = peer_ingestor.commit_turn(
                session_id="synthetic-in-cutoff-peer-session",
                turn_index=1,
                user_text=(
                    "synthetic_test_only in-cutoff memory written between "
                    "the final World revision and index-watermark samples"
                ),
                assistant_text="synthetic peer echo is not a memory source",
                occurred_at=cutoff - timedelta(minutes=1),
            )
        return revision

    monkeypatch.setattr(runtime.context_controller, "assemble", mark_context_assembled)
    monkeypatch.setattr(
        store,
        "world_revision_at_knowledge_cutoff",
        inject_after_first_final_cutoff_sample,
    )
    monkeypatch.setattr(
        ProactiveMemoryRecommender,
        "recommend",
        record_recommendation_snapshot,
    )

    result = runtime.run_turn(
        session_id="synthetic-double-collect-current-session",
        turn_index=1,
        user_input="Recall the in-cutoff synthetic memory",
        current_topic="in-cutoff synthetic memory",
        occurred_at=cutoff,
    )

    assert injected["done"] is True
    assert context_state["assemblies"] == 2
    assert result.runtime.response == (
        "synthetic_test_only double-collected cutoff source reached model"
    )
    assert any(
        card.object_id == peer_result["turn"].user_observation_id
        for card in result.recommendation.cards
    )
    # The cutoff write must advance the next selection's pinned identity.
    # Do not compare against the global revision after model execution.
    assert len(recommendation_snapshots) >= 2
    assert recommendation_snapshots[0][0] < recommendation_snapshots[-1][0]
    assert (
        recommendation_snapshots[-1][0]
        == recommendation_snapshots[-1][1]
        == result.recommendation.world_revision
    )
    assert recommendation_snapshots[-1][2] >= result.recommendation.world_revision
    assert index.watermark() >= result.recommendation.world_revision

def test_synthetic_ordinary_turn_reselects_all_owner_pages_after_mixed_owner_read(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-dual-owner-mixed-snapshot.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    # record_promise records learned_at from the real UTC clock, independently
    # of its committed_at/event timestamp. Keep the synthetic knowledge cutoff
    # safely ahead of that write so this test actually exercises an in-cutoff race.
    cutoff = datetime.now(timezone.utc) + timedelta(hours=1)
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    topic = "synthetic dual owner snapshot marker"
    peer_receipt = {}
    injected = {"done": False}
    user_page_watermarks = []
    ai_self_page_watermarks = []
    recommendation_snapshots = []

    original_hybrid_recall = index.hybrid_recall

    def inject_between_owner_reads(query_text, **kwargs):
        page = original_hybrid_recall(query_text, **kwargs)
        if kwargs.get("subject") == "user_1":
            user_page_watermarks.append(page.index_watermark)
            if not injected["done"]:
                injected["done"] = True
                peer_receipt["promise"] = peer.record_promise(
                    description=(
                        "synthetic_test_only dual owner snapshot marker written "
                        "between User and AI Self reads"
                    ),
                    committed_at=cutoff - timedelta(hours=2),
                )
        elif kwargs.get("subject") == AI_SELF_SUBJECT_ID:
            ai_self_page_watermarks.append(page.index_watermark)
        return page

    monkeypatch.setattr(index, "hybrid_recall", inject_between_owner_reads)

    original_recommend = ProactiveMemoryRecommender.recommend

    def record_recommendation_snapshot(recommender, **kwargs):
        cutoff_revision = store.world_revision_at_knowledge_cutoff(kwargs["as_of"])
        bundle = original_recommend(recommender, **kwargs)
        recommendation_snapshots.append(
            (cutoff_revision, bundle.world_revision, bundle.index_watermark)
        )
        return bundle

    monkeypatch.setattr(
        ProactiveMemoryRecommender,
        "recommend",
        record_recommendation_snapshot,
    )

    def model(snapshot):
        card_ids = {
            card["object_id"] for card in snapshot.cockpit["memory_cards"]
        }
        assert peer_receipt["promise"].promise_id in card_ids
        return ModelDirective(
            response="synthetic_test_only both owner pages were reselected consistently"
        )

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="user_1",
    )
    result = runtime.run_turn(
        session_id="synthetic-dual-owner-mixed-snapshot",
        turn_index=1,
        user_input="Recall the synthetic dual owner snapshot marker",
        current_topic=topic,
        occurred_at=cutoff,
    )

    assert injected["done"] is True
    assert len(recommendation_snapshots) >= 2
    assert len(user_page_watermarks) >= 2
    assert len(ai_self_page_watermarks) >= 2
    # The first recommendation's User page predates the peer write, while its
    # AI-Self page sees the new indexed Promise. That mixed bundle must be dropped.
    assert user_page_watermarks[0] < ai_self_page_watermarks[0]
    # The retry starts from the advanced projection and rereads both owners.
    assert user_page_watermarks[1] >= ai_self_page_watermarks[0]
    assert recommendation_snapshots[0][0] == recommendation_snapshots[0][1]
    assert recommendation_snapshots[1][0] == recommendation_snapshots[1][1]
    assert recommendation_snapshots[0][1] < recommendation_snapshots[1][1]
    assert (
        recommendation_snapshots[-1][0]
        == result.recommendation.world_revision
    )
    promise_payload = store.get_payload(
        peer_receipt["promise"].promise_id,
        revision=peer_receipt["promise"].revision,
    )
    promise_learned_at = datetime.fromisoformat(promise_payload["learned_at"])
    assert promise_learned_at <= cutoff
    assert result.recommendation.index_watermark >= result.recommendation.world_revision
    assert any(
        card.object_id == peer_receipt["promise"].promise_id
        for card in result.recommendation.cards
    )
    assert result.runtime.response == (
        "synthetic_test_only both owner pages were reselected consistently"
    )




def test_synthetic_counter_evidence_stays_audit_only_and_historical_claims_compare(tmp_path):
    db = tmp_path / "synthetic-counter-evidence-admission.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)

    def commit_observation(object_id, value, at, *, source_class=SourceClass.USER):
        payload = Observation(
            object_id=object_id,
            subject_id="user_1",
            occurred=TemporalExtent.point(at),
            learned_at=at,
            recorded_at=at,
            created_by="test.synthetic_counter_evidence",
            source_kind="test_external",
            modality="text",
            value=f"synthetic_test_only {value}",
            metadata={"dimension": "dim:user_ai_interaction"},
        )
        store.commit(
            [payload],
            OperationRequest(
                operation_name="test.synthetic_counter_evidence.seed",
                expected_world_revision=store.current_world_revision(),
                reason="seed synthetic-only counter-evidence admission case",
                idempotency_key=f"test:synthetic-counter:{object_id}",
                source_class=source_class,
            ),
        )
        return ObjectRef(object_id=object_id, revision=1)

    old_ref = commit_observation(
        "obs_synthetic_counter_old_preference",
        "old preference source",
        NOW - timedelta(minutes=20),
    )
    new_ref = commit_observation(
        "obs_synthetic_counter_new_preference",
        "new explicit preference source",
        NOW - timedelta(minutes=19),
    )
    garbage_ref = commit_observation(
        "obs_synthetic_counter_confirmed_garbage",
        "expired synthetic promotion",
        NOW - timedelta(minutes=18),
        source_class=SourceClass.SENSOR,
    )
    clean_ref = commit_observation(
        "obs_synthetic_counter_clean_support",
        "clean support after garbage review",
        NOW - timedelta(minutes=17),
        source_class=SourceClass.SENSOR,
    )
    index.rebuild()
    writer = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    )

    original = writer.commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only the user preferred concise answers",
            evidence_refs=(old_ref,),
            confidence=0.9,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=NOW - timedelta(minutes=15),
    )
    revised = CognitionRevisionService(
        store=store,
        index=index,
        subject_id="user_1",
    ).apply(
        ClaimRevisionRequest(
            target_ref=ObjectRef(object_id=original.claim_id, revision=1),
            mode="revise",
            reason="synthetic_test_only explicit newer preference",
            evidence_refs=(new_ref,),
            counter_evidence_refs=(old_ref,),
            replacement_content="synthetic_test_only the user now prefers detailed answers",
            confidence=0.98,
        ),
        changed_at=NOW - timedelta(minutes=14),
    )
    assert revised.new_revision == 2

    garbage_claim = writer.commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only expired promotion source before review",
            evidence_refs=(garbage_ref,),
            confidence=0.9,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=NOW - timedelta(minutes=13),
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=garbage_claim.claim_id, revision=1),
        record_refs=(garbage_ref,),
        candidate_reason="synthetic_test_only expired one-off promotion",
        submitted_at=NOW - timedelta(minutes=12),
    )
    confirmed = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="synthetic_test_only independently confirmed garbage",
        reviewed_at=NOW - timedelta(minutes=11),
        reviewer_id="synthetic-test-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    index.catch_up()

    counter_supported = writer.commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only clean support with garbage retained only as counter evidence",
            evidence_refs=(clean_ref,),
            counter_evidence_refs=(garbage_ref,),
            confidence=0.98,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=NOW - timedelta(minutes=10),
    )

    # The writer intentionally mirrors the same negative pin in member_refs and
    # counter_refs. Admission must preserve it as audit lineage, not positive support.
    counter_supported_payload = store.get_payload(
        counter_supported.claim_id,
        revision=1,
    )
    counter_set_ref = counter_supported_payload["counter_evidence_set_refs"][0]
    counter_set = store.get_payload(
        counter_set_ref["object_id"],
        revision=int(counter_set_ref["revision"]),
    )
    garbage_ref_payload = {
        "object_id": garbage_ref.object_id,
        "revision": garbage_ref.revision,
    }
    assert counter_set["member_refs"] == [garbage_ref_payload]
    assert counter_set["counter_refs"] == [garbage_ref_payload]

    # A normal preference revision also creates a writer-owned counter mirror.
    ordinary_counter_ref = store.get_payload(
        original.claim_id,
        revision=2,
    )["counter_evidence_set_refs"][-1]
    ordinary_counter_set = store.get_payload(
        ordinary_counter_ref["object_id"],
        revision=int(ordinary_counter_ref["revision"]),
    )

    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
        summary_subject_ids=("user_1",),
    )
    # Ordinary chat/search admission must not expose a counter-only EvidenceSet.
    assert admission.is_admitted(
        ordinary_counter_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        ordinary_counter_set,
    ) is False
    # Explicit audit reads are allowed for normal correction evidence.
    assert admission.is_admitted(
        ordinary_counter_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        ordinary_counter_set,
        allow_counter_only_audit=True,
    ) is True
    # The confirmed-garbage counter remains auditable, but not ordinary memory.
    assert admission.is_admitted(
        counter_set_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_set,
    ) is False
    assert admission.is_admitted(
        counter_set_ref["object_id"],
        ObjectType.EVIDENCE_SET.value,
        counter_set,
        allow_counter_only_audit=True,
    ) is True

    def seed_positive_overlap_evidence_set(
        object_id,
        *,
        positive_field,
        created_by="cognition_writeback:counter_evidence",
    ):
        learned_at = NOW - timedelta(minutes=8)
        payload = EvidenceSet(
            object_id=object_id,
            subject_id="user_1",
            occurred=TemporalExtent.point(learned_at),
            learned_at=learned_at,
            recorded_at=learned_at,
            created_by=created_by,
            purpose="synthetic_test_only positive/counter overlap must remain positive",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=learned_at,
                world_revision=store.current_world_revision(),
            ),
            member_refs=[garbage_ref],
            support_refs=[garbage_ref] if positive_field == "support_refs" else [],
            counter_refs=[garbage_ref],
            context_refs=[garbage_ref] if positive_field == "context_refs" else [],
            selection_method="resident_model_selected_pinned_world_evidence",
            coverage=EvidenceCoverage(
                expected_count=1,
                observed_count=1,
                coverage_ratio=1.0,
            ),
            metadata={
                "dimension": "dim:user_ai_interaction",
                "writeback_kind": "cognition_counter_evidence",
            },
        )
        store.commit(
            [payload],
            OperationRequest(
                operation_name="test.synthetic_counter_evidence.positive_overlap",
                expected_world_revision=store.current_world_revision(),
                reason=(
                    "seed synthetic positive support/context overlap "
                    "with confirmed garbage"
                ),
                idempotency_key=f"test:counter-positive-overlap:{object_id}",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
        return payload

    positive_support_set = seed_positive_overlap_evidence_set(
        "evs_synthetic_counter_positive_support_overlap",
        positive_field="support_refs",
    )
    positive_context_set = seed_positive_overlap_evidence_set(
        "evs_synthetic_counter_positive_context_overlap",
        positive_field="context_refs",
    )
    untrusted_member_set = seed_positive_overlap_evidence_set(
        "evs_synthetic_counter_untrusted_member_overlap",
        positive_field="member_refs",
        created_by="test.synthetic_not_a_counter_writer",
    )
    # Only the known writer may declare a member/counter overlap audit-only.
    # Metadata alone must not downgrade a regular member_refs positive pin.
    # Explicit support/context declarations must also remain positive.
    for positive_set in (
        positive_support_set,
        positive_context_set,
        untrusted_member_set,
    ):
        assert admission.is_admitted(
            positive_set.object_id,
            ObjectType.EVIDENCE_SET.value,
            positive_set.model_dump(mode="json"),
            allow_counter_only_audit=True,
        ) is False

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(
            response="synthetic_test_only no model call required"
        ),
    )
    runtime._active_turn_time = NOW
    compared = runtime._compare_claims(
        [
            {"object_id": original.claim_id, "revision": 1},
            {"object_id": original.claim_id, "revision": 2},
            {"object_id": counter_supported.claim_id, "revision": 1},
        ]
    )
    assert [item["claim"]["revision"] for item in compared[:2]] == [1, 2]
    assert compared[0]["claim"]["content"].endswith("concise answers")
    assert compared[1]["counter_evidence_sets"][0]["counter_refs"] == [
        {"object_id": old_ref.object_id, "revision": old_ref.revision}
    ]
    assert compared[2]["support_evidence_sets"][0]["support_refs"] == [
        {"object_id": clean_ref.object_id, "revision": clean_ref.revision}
    ]
    assert compared[2]["counter_evidence_sets"][0]["member_refs"] == [
        garbage_ref_payload
    ]
    assert compared[2]["counter_evidence_sets"][0]["counter_refs"] == [
        garbage_ref_payload
    ]
    with pytest.raises(ValueError, match="source admission policy"):
        writer.commit_claim(
            ClaimWriteRequest(
                content="synthetic_test_only must not resurrect confirmed garbage",
                evidence_refs=(garbage_ref,),
                confidence=0.99,
                dimension="dim:user_ai_interaction",
            ),
            learned_at=NOW - timedelta(minutes=9),
        )
    with pytest.raises(ValueError, match="source admission policy"):
        runtime._inspect_world_object(
            garbage_ref.object_id,
            revision=garbage_ref.revision,
        )
    search_ids = {
        item["object_id"]
        for item in runtime._search_world("expired synthetic promotion", limit=20)
    }
    assert garbage_ref.object_id not in search_ids
    assert counter_set_ref["object_id"] not in search_ids

    def evidence_hit(evidence_set):
        return MindSearchHit(
            object_id=evidence_set.object_id,
            revision=1,
            object_type=ObjectType.EVIDENCE_SET.value,
            subject_id="user_1",
            score=1.0,
            dimension="dim:user_ai_interaction",
            excerpt="synthetic_test_only evidence audit boundary",
        )

    def evidence_prompt_card(evidence_set):
        return SimpleNamespace(
            object_id=evidence_set.object_id,
            revision=1,
            object_type=ObjectType.EVIDENCE_SET.value,
        )

    # Counter-only sets are audit-readable through compare, never direct inspect,
    # prompt cards, or search-hit admission.
    for audit_set in (ordinary_counter_set, counter_set):
        with pytest.raises(ValueError, match="source admission policy"):
            runtime._inspect_world_object(audit_set["object_id"], revision=1)
        assert runtime._search_hit_is_admitted(
            evidence_hit(EvidenceSet.model_validate(audit_set))
        ) is False
        assert runtime._recommendation_delivery_guard(
            evidence_prompt_card(EvidenceSet.model_validate(audit_set)),
            as_of=NOW,
        ).ok is False

    for positive_set in (positive_support_set, positive_context_set):
        with pytest.raises(ValueError, match="source admission policy"):
            runtime._inspect_world_object(positive_set.object_id, revision=1)
        assert runtime._search_hit_is_admitted(evidence_hit(positive_set)) is False
        assert runtime._recommendation_delivery_guard(
            evidence_prompt_card(positive_set),
            as_of=NOW,
        ).ok is False


def test_synthetic_concurrent_completion_recovery_converges_on_durable_assistant_output(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    db = tmp_path / "synthetic-completion-recovery-race.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    model_calls = []

    def model(_snapshot):
        model_calls.append("called")
        return ModelDirective(response="synthetic_test_only model must not be called")

    runtime = FusedTurnRuntime(store=store, index=index, model_handler=model)
    session_id = "synthetic-completion-race-session"
    turn_index = 1
    user_input = "synthetic_test_only recover durable assistant completion"
    occurred_at = NOW
    occurred_iso = occurred_at.isoformat().replace("+00:00", "Z")
    _, _, assistant_id = runtime.ingestor._turn_identity(session_id, turn_index)

    runtime.turn_executions.claim(
        subject_id=runtime.subject_id,
        session_id=session_id,
        turn_index=turn_index,
        user_input=user_input,
        occurred_at=occurred_iso,
        assistant_id=assistant_id,
    )
    before = runtime.inspect_turn_execution(
        session_id=session_id,
        turn_index=turn_index,
        user_input=user_input,
        occurred_at=occurred_at,
    )
    assert before.state == "started"
    assert before.assistant_ref is None
    assert before.retry_authorized is False
    assert before.retry_count == 0
    assert before.model_attempts == []

    committed = runtime.ingestor.commit_turn(
        session_id=session_id,
        turn_index=turn_index,
        user_text=user_input,
        assistant_text="synthetic_test_only durable assistant receipt",
        occurred_at=occurred_at,
    )
    interrupted = runtime.inspect_turn_execution(
        session_id=session_id,
        turn_index=turn_index,
        user_input=user_input,
        occurred_at=occurred_at,
    )
    assert interrupted.state == "started"
    assert interrupted.assistant_ref is not None
    assert interrupted.assistant_ref.object_id == committed.assistant_observation_id
    assert interrupted.retry_authorized is False
    assert interrupted.retry_count == 0
    assert interrupted.model_attempts == []

    def recover():
        return runtime.recover_turn_completion(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
            evidence="synthetic_test_only concurrent durable assistant completion recovery",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: recover(), range(2)))

    assert all(result.state == "completed" for result in results)
    assert all(
        result.assistant_ref == interrupted.assistant_ref
        for result in results
    )
    assert all(result.retry_authorized is False for result in results)
    assert all(result.retry_count == 0 for result in results)
    assert all(result.model_attempts == [] for result in results)
    final = runtime.inspect_turn_execution(
        session_id=session_id,
        turn_index=turn_index,
        user_input=user_input,
        occurred_at=occurred_at,
    )
    assert final.state == "completed"
    assert final.assistant_ref == interrupted.assistant_ref
    assert final.retry_authorized is False
    assert final.retry_count == 0
    assert final.model_attempts == []
    assert model_calls == []
    assistant_rows = [
        payload
        for payload in store.list_payloads()
        if payload.get("object_type") == ObjectType.OBSERVATION.value
        and payload.get("object_id") == committed.assistant_observation_id
    ]
    assert len(assistant_rows) == 1



def test_synthetic_index_catchup_no_progress_fails_closed_before_model_call(tmp_path, monkeypatch):
    db = tmp_path / "synthetic-index-catchup-no-progress.sqlite"
    store = SQLiteWorldStore(db)
    prior = ConversationIngestor(store, subject_id="user_1").commit_turn(
        session_id="synthetic-index-catchup-prior",
        turn_index=1,
        user_text="synthetic_test_only durable memory anchor before index failure",
        assistant_text="synthetic_test_only prior assistant output",
        occurred_at=NOW - timedelta(minutes=2),
    )
    index = WorldSearchIndex(db, store=store)
    runtime_calls = []
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: (
            runtime_calls.append(snapshot)
            or ModelDirective(response="synthetic_test_only must never be produced")
        ),
        subject_id="user_1",
    )

    index.drop_projection()
    assert index.lag() > 0
    catch_up_calls = []

    def no_progress(*, max_rows=50_000):
        catch_up_calls.append(max_rows)
        return 0

    monkeypatch.setattr(index, "catch_up", no_progress)
    with pytest.raises(
        RuntimeError,
        match="search index has durable World lag but catch_up made no progress",
    ):
        runtime.run_turn(
            session_id="synthetic-index-catchup-current",
            turn_index=1,
            user_input="synthetic_test_only ask using the durable memory anchor",
            current_topic="synthetic_test_only memory anchor",
            occurred_at=NOW,
        )

    _, _, assistant_id = runtime.ingestor._turn_identity(
        "synthetic-index-catchup-current", 1
    )
    assert catch_up_calls == [50_000]
    assert runtime_calls == []
    assert index.lag() > 0
    assert store.get_payload(prior.user_observation_id) is not None
    assert assistant_id not in {
        payload["object_id"]
        for payload in store.list_payloads(object_type=ObjectType.OBSERVATION)
    }
    # The current user input is durably admitted before projection recovery;
    # fail-closed recall must not erase that valid input.
    _, user_id, _ = runtime.ingestor._turn_identity(
        "synthetic-index-catchup-current", 1
    )
    assert store.get_payload(user_id) is not None

def test_synthetic_prompt_snapshot_fence_exhaustion_fails_closed_before_model_dispatch(
    tmp_path,
    monkeypatch,
):
    db = tmp_path / "synthetic-prompt-snapshot-fence-exhaustion.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    model_calls = []
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda snapshot: (
            model_calls.append(snapshot)
            or ModelDirective(response="synthetic_test_only must never be delivered")
        ),
        subject_id="user_1",
    )
    peer = AISelfMindTracker(
        store=store,
        ai_subject_id=AI_SELF_SUBJECT_ID,
        user_subject_id="user_1",
    )
    cutoff = datetime.now(timezone.utc) + timedelta(days=1)
    assembly_descriptions = []
    original_assemble = runtime.context_controller.assemble

    def advance_peer_after_each_prompt_assembly(*args, **kwargs):
        assembled = original_assemble(*args, **kwargs)
        attempt = len(assembly_descriptions) + 1
        description = (
            "synthetic_test_only peer Promise invalidates prompt snapshot "
            f"on assembly {attempt}"
        )
        peer.record_promise(
            description=description,
            committed_at=cutoff - timedelta(minutes=10 - attempt),
        )
        assembly_descriptions.append(description)
        return assembled

    monkeypatch.setattr(
        runtime.context_controller,
        "assemble",
        advance_peer_after_each_prompt_assembly,
    )
    session_id = "synthetic-prompt-snapshot-exhaustion"
    turn_index = 1
    user_input = "synthetic_test_only keep memory snapshot stable before response"

    with pytest.raises(
        RuntimeError,
        match="memory source World revision kept changing before ordinary-turn model delivery",
    ):
        runtime.run_turn(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            current_topic="synthetic prompt snapshot stability",
            occurred_at=cutoff,
        )

    assert len(assembly_descriptions) == 3
    assert len(set(assembly_descriptions)) == 3
    assert model_calls == []
    _, user_observation_id, assistant_observation_id = runtime.ingestor._turn_identity(
        session_id, turn_index
    )
    assert store.get_payload(user_observation_id) is not None
    assert not any(
        payload.get("object_id") == assistant_observation_id
        for payload in store.list_payloads()
    )
    execution = runtime.inspect_turn_execution(
        session_id=session_id,
        turn_index=turn_index,
        user_input=user_input,
        occurred_at=cutoff,
    )
    assert execution.state == "started"
    assert execution.assistant_ref is None

