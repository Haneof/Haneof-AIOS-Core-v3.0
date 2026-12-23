from datetime import datetime, timedelta, timezone

from aios_core.context.continuity import ConversationContinuityService
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.query.search import WorldSearchIndex
from aios_core.recommendation.proactive import ProactiveMemoryRecommender
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def _system(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    ingest = ConversationIngestor(store)
    ingest.commit_turn(
        session_id="old-session",
        turn_index=1,
        user_text="智能索引和推荐机制一定要分开。",
        assistant_text="索引是公共能力，推荐只是调用方。",
        occurred_at=NOW - timedelta(days=10),
    )
    ingest.commit_turn(
        session_id="other-session",
        turn_index=1,
        user_text="妈妈生日准备买一个保温杯。",
        assistant_text="记录一下这个计划。",
        occurred_at=NOW - timedelta(days=8),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _commit_external_observation(store: SQLiteWorldStore) -> Observation:
    occurred = NOW - timedelta(days=2)
    observation = Observation(
        object_id="obs_external_badminton",
        subject_id="user_1",
        occurred=TemporalExtent.point(occurred),
        learned_at=occurred,
        recorded_at=occurred,
        created_by="test:calendar",
        source_kind="calendar",
        modality="text",
        value="周六的羽毛球课安排在上午十点。",
        metadata={"dimension": "dim:calendar"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.seed.external_observation",
            expected_world_revision=store.current_world_revision(),
            reason="seed T28 external fact regression",
            idempotency_key="t28-external-badminton",
            source_class=SourceClass.PLATFORM,
        ),
    )
    return observation


def test_no_topic_means_zero_historical_injection(tmp_path):
    store, index = _system(tmp_path)
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    bundle = recommender.recommend(current_topic=None)

    assert bundle.topic_gate_open is False
    assert bundle.cards == ()
    assert bundle.reason == "no_current_topic"


def test_topic_proactively_recalls_related_user_history(tmp_path):
    store, index = _system(tmp_path)
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    bundle = recommender.recommend(current_topic="智能索引")

    assert bundle.topic_gate_open is True
    assert bundle.cards
    assert all("生日" not in card.excerpt for card in bundle.cards)
    assert any(
        (store.get_payload(card.object_id, revision=card.revision).get("metadata") or {}).get("role")
        == "user"
        for card in bundle.cards
    )


def test_unrelated_topic_returns_empty_bundle(tmp_path):
    store, index = _system(tmp_path)
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    bundle = recommender.recommend(current_topic="天气预报")

    assert bundle.topic_gate_open is True
    assert bundle.cards == ()
    assert bundle.reason == "topic_has_no_matching_history"


def test_current_session_can_be_excluded_from_history_recommendation(tmp_path):
    store, index = _system(tmp_path)
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    bundle = recommender.recommend(
        current_topic="智能索引",
        exclude_session_id="old-session",
    )

    assert bundle.cards == ()


def test_assistant_raw_dialogue_is_not_ordinary_proactive_user_memory(tmp_path):
    store, index = _system(tmp_path)
    recommender = ProactiveMemoryRecommender(index=index, store=store)

    # The raw assistant Observation remains in the public rebuildable index.
    raw_search = index.recall_candidates("公共能力")
    assert any(
        (store.get_payload(hit.object_id, revision=hit.revision).get("metadata") or {}).get("role")
        == "assistant"
        for hit in raw_search.hits
    )

    # Same-session continuity also keeps the exact assistant turn available.
    continuity = ConversationContinuityService(store=store, index=index)
    recent = continuity.recent_turns(
        session_id="old-session",
        before_turn=2,
        limit=1,
    )
    assert recent[0]["assistant"]["text"] == "索引是公共能力，推荐只是调用方。"

    # But ordinary proactive memory must not recycle assistant raw prose as an
    # independent user/world fact.
    bundle = recommender.recommend(current_topic="公共能力")
    assert bundle.cards == ()
    assert bundle.reason == "topic_has_no_matching_history"

    fallback_bundle = recommender.recommend(
        current_topic="公共能力",
        antecedent_fallback=True,
    )
    assert all(
        (store.get_payload(card.object_id, revision=card.revision).get("metadata") or {}).get("role")
        != "assistant"
        for card in fallback_bundle.cards
    )


def test_external_fact_and_grounded_claim_remain_proactively_recallable(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    external = _commit_external_observation(store)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    writeback = CognitionWritebackService(store=store, index=index)
    receipt = writeback.commit_claim(
        ClaimWriteRequest(
            content="这次羽毛球课程需要提前十分钟到场。",
            evidence_refs=(ObjectRef(object_id=external.object_id, revision=1),),
            confidence=0.9,
            dimension="dim:planning",
        ),
        learned_at=NOW,
    )

    recommender = ProactiveMemoryRecommender(index=index, store=store)
    external_bundle = recommender.recommend(current_topic="羽毛球课安排")
    assert any(card.object_id == external.object_id for card in external_bundle.cards)

    claim_bundle = recommender.recommend(current_topic="提前十分钟到场")
    assert any(card.object_id == receipt.claim_id for card in claim_bundle.cards)

def test_runtime_can_recall_relevant_ai_self_world_without_widening_default_scope(tmp_path):
    store, index = _system(tmp_path)
    occurred = NOW - timedelta(days=1)
    ai_memory = Observation(
        object_id="obs:ai-self:rapport:recall-only",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(occurred),
        learned_at=occurred,
        recorded_at=occurred,
        created_by="test:ai_self_recall",
        source_kind="ai_self_mind",
        modality="text",
        value="AI-self rapport ledger records fulfilled promises and mutual trust trajectory.",
        metadata={
            "dimension": "dim:ai_rapport_depth",
            "rapport_tier": "亲和陪伴",
        },
    )
    store.commit(
        [ai_memory],
        OperationRequest(
            operation_name="test.seed_ai_self_recall_memory",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic AI-self dimension for scoped recall",
            idempotency_key="test:ai-self-rapport-recall",
            source_class=SourceClass.AI_COGNITION,
        ),
    )
    index.rebuild()
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    query = "fulfilled promises mutual trust trajectory rapport ledger"

    # Existing callers retain the single-user scope by default.
    user_only = recommender.recommend(
        current_topic=query,
        subject_id="user_1",
        as_of=NOW,
    )
    assert all(card.object_id != ai_memory.object_id for card in user_only.cards)

    # Runtime explicitly opens only the current user's World and AI-self World.
    multi_world = recommender.recommend(
        current_topic=query,
        subject_id="user_1",
        source_subject_ids=("user_1", "ai_agent_self"),
        as_of=NOW,
    )
    ai_cards = [card for card in multi_world.cards if card.object_id == ai_memory.object_id]
    assert len(ai_cards) == 1
    assert ai_cards[0].dimension == "dim:ai_rapport_depth"
    assert ai_cards[0].object_type == ObjectType.OBSERVATION.value


def test_multi_subject_recall_does_not_read_unlisted_worlds(tmp_path):
    store, index = _system(tmp_path)
    occurred = NOW - timedelta(days=1)
    foreign = Observation(
        object_id="obs:other-subject:private-memory",
        subject_id="user_2",
        occurred=TemporalExtent.point(occurred),
        learned_at=occurred,
        recorded_at=occurred,
        created_by="test:other_subject_recall",
        source_kind="test_private",
        modality="text",
        value="private heliotrope archive keyword appears only in another subject world",
        metadata={"dimension": "dim:private"},
    )
    store.commit(
        [foreign],
        OperationRequest(
            operation_name="test.seed_other_subject_recall",
            expected_world_revision=store.current_world_revision(),
            reason="seed subject excluded from the runtime authorization set",
            idempotency_key="test:other-subject-private-recall",
            source_class=SourceClass.USER,
        ),
    )
    index.rebuild()
    recommender = ProactiveMemoryRecommender(index=index, store=store)
    bundle = recommender.recommend(
        current_topic="heliotrope archive keyword",
        subject_id="user_1",
        source_subject_ids=("user_1", "ai_agent_self"),
        as_of=NOW,
    )
    assert all(card.object_id != foreign.object_id for card in bundle.cards)




def test_antecedent_fallback_reads_ai_self_but_never_unlisted_worlds(tmp_path):
    store, index = _system(tmp_path)
    occurred = NOW - timedelta(days=1)
    ai_memory = Observation(
        object_id="obs:ai-self:antecedent-fallback",
        subject_id="ai_agent_self",
        occurred=TemporalExtent.point(occurred),
        learned_at=occurred,
        recorded_at=occurred,
        created_by="test:ai_self_antecedent_fallback",
        source_kind="ai_self_mind",
        modality="text",
        value="AI Self maintains an internal calibration ledger for reliable reasoning patterns.",
        metadata={"dimension": "dim:ai_self"},
    )
    store.commit(
        [ai_memory],
        OperationRequest(
            operation_name="test.seed_ai_self_antecedent_fallback",
            expected_world_revision=store.current_world_revision(),
            reason="seed an authorized synthetic AI-Self antecedent",
            idempotency_key="test:ai-self-antecedent-fallback",
            source_class=SourceClass.AI_COGNITION,
        ),
    )

    foreign_memory = Observation(
        object_id="obs:user-two:antecedent-fallback-private",
        subject_id="user_2",
        occurred=TemporalExtent.point(NOW - timedelta(minutes=5)),
        learned_at=NOW - timedelta(minutes=5),
        recorded_at=NOW - timedelta(minutes=5),
        created_by="test:foreign_antecedent_fallback",
        source_kind="test_private",
        modality="text",
        value="User two private memory must remain outside this user's recall scope.",
        metadata={"dimension": "dim:private"},
    )
    store.commit(
        [foreign_memory],
        OperationRequest(
            operation_name="test.seed_unlisted_antecedent_world",
            expected_world_revision=store.current_world_revision(),
            reason="seed a World that is deliberately not authorized for recall",
            idempotency_key="test:unlisted-antecedent-world",
            source_class=SourceClass.USER,
        ),
    )
    index.rebuild()
    recommender = ProactiveMemoryRecommender(index=index, store=store)

    user_only = recommender.recommend(
        current_topic="follow up the current matter",
        subject_id="user_1",
        source_subject_ids=("user_1",),
        antecedent_fallback=True,
        as_of=NOW,
    )
    assert all(card.object_id != ai_memory.object_id for card in user_only.cards)

    multi_world = recommender.recommend(
        current_topic="follow up the current matter",
        subject_id="user_1",
        source_subject_ids=("user_1", "ai_agent_self"),
        antecedent_fallback=True,
        as_of=NOW,
    )
    assert any(card.object_id == ai_memory.object_id for card in multi_world.cards)
    assert all(card.object_id != foreign_memory.object_id for card in multi_world.cards)
