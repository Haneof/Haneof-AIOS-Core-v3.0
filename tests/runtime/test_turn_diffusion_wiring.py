"""Step-2/3 wiring: diffusion enrichment actually reaches memory cards.

The Step-2 code landed with diffuse_recall unwired (no caller passed a
traverser, so live turns never saw a diffused memory). These tests prove
the wiring:

  * a live turn with diffusion enabled surfaces diffused memories that
    keyword recall misses, as cards with provenance (match_reason,
    diffusion_score, diffusion_seed_id, full diffusion_path);
  * without diffusion the runtime is exactly as before (seed-only);
  * a historical knowledge cutoff (replayed turn) gets no diffusion —
    the traverser is a current-view projection like the vector index;
  * a broken traverser fails closed to seed-only cards, never to an
    error (recommender level);
  * seeds are never returned as diffused memories (no duplicates).

The world reuses the Step-2 store fixture (Oa seed, Ob/Oc related via
shared evidence/anchor, Od across a relation); only the texts are
query-bearing so keyword recall finds the seed and misses the rest.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.contracts.models import Entity, EventAnchor, EvidenceSet, Relation
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow
from aios_core.query.hyperlink_traverser import EntityHyperlinkGraphTraverser
from aios_core.query.search import WorldSearchIndex
from aios_core.recommendation.proactive import ProactiveMemoryRecommender
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage import SQLiteWorldStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)

QUERY = "弟弟生日"


def _model(snapshot):  # noqa: ARG001 - stub resident model
    return ModelDirective(response="收到。")


def _commit(store: SQLiteWorldStore, objects, *, key: str) -> None:
    store.commit(
        objects,
        OperationRequest(
            operation_name=f"test.turn_diffusion_wiring.{key}",
            expected_world_revision=store.current_world_revision(),
            reason="step 3 diffusion wiring fixture",
            idempotency_key=f"diffusion-wiring-test-{key}",
            source_class=SourceClass.PLATFORM,
        ),
    )


def _obs(object_id: str, text: str) -> Observation:
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="test.turn_diffusion_wiring",
        source_kind="conversation",
        modality="text",
        value=text,
    )


def _ref(object_id: str) -> ObjectRef:
    return ObjectRef(object_id=object_id, revision=1)


def _build_diffusion_world(tmp_path):
    """Oa -E1- Ob (2 hops), Oa -A1(E2)- Oc (4 hops), Oa -relation- Od.

    Only Oa shares vocabulary with the query; Ob/Oc/Od are reachable
    solely by diffusion.
    """
    store = SQLiteWorldStore(tmp_path / "world.db")
    texts = {
        "Oa": "弟弟的生日是五月三号",
        "Ob": "蛋糕订了巧克力味的",
        "Oc": "聚会那天还放了烟花",
        "Od": "他后来也来了现场",
    }
    ids = {name: new_object_id(ObjectType.OBSERVATION) for name in texts}
    ids["E1"] = new_object_id(ObjectType.EVIDENCE_SET)
    ids["E2"] = new_object_id(ObjectType.EVIDENCE_SET)
    ids["E3"] = new_object_id(ObjectType.EVIDENCE_SET)
    ids["P1"] = new_object_id(ObjectType.ENTITY)
    ids["P2"] = new_object_id(ObjectType.ENTITY)
    ids["A1"] = new_object_id(ObjectType.EVENT)
    ids["A2"] = new_object_id(ObjectType.EVENT)
    ids["R1"] = new_object_id(ObjectType.RELATION)

    def evs(eid: str, members) -> EvidenceSet:
        return EvidenceSet(
            object_id=eid,
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW),
            learned_at=NOW,
            recorded_at=NOW,
            created_by="test.turn_diffusion_wiring",
            purpose="diffusion fixture evidence",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=NOW, world_revision=store.current_world_revision()
            ),
            member_refs=[_ref(m) for m in members],
            selection_method="test.turn_diffusion_wiring",
        )

    _commit(
        store,
        [
            _obs(ids["Oa"], texts["Oa"]),
            _obs(ids["Ob"], texts["Ob"]),
            _obs(ids["Oc"], texts["Oc"]),
            _obs(ids["Od"], texts["Od"]),
            evs(ids["E1"], [ids["Oa"], ids["Ob"]]),
            evs(ids["E2"], [ids["Oc"]]),
            evs(ids["E3"], [ids["Od"]]),
            Entity(
                object_id=ids["P1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.turn_diffusion_wiring",
                entity_kind="person",
                canonical_name="家人",
                aliases=["弟弟"],
            ),
            Entity(
                object_id=ids["P2"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.turn_diffusion_wiring",
                entity_kind="person",
                canonical_name="同事",
                aliases=["小王"],
            ),
            EventAnchor(
                object_id=ids["A1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.turn_diffusion_wiring",
                title="周末聚会",
                interpretation="大家一起吃饭",
                participant_refs=[_ref(ids["P1"])],
                evidence_set_refs=[_ref(ids["E1"]), _ref(ids["E2"])],
                confidence=0.9,
            ),
            EventAnchor(
                object_id=ids["A2"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.turn_diffusion_wiring",
                title="工作碰头",
                interpretation="聊了项目进度",
                participant_refs=[_ref(ids["P2"])],
                evidence_set_refs=[_ref(ids["E3"])],
                confidence=0.9,
            ),
            Relation(
                object_id=ids["R1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.turn_diffusion_wiring",
                left=_ref(ids["P1"]),
                relation_type="同事",
                right=_ref(ids["P2"]),
                evidence_set_refs=[_ref(ids["E1"])],
                confidence=0.9,
            ),
        ],
        key="world",
    )
    return store, ids


def _build_runtime(tmp_path, *, diffusion_enabled: bool):
    store, ids = _build_diffusion_world(tmp_path)
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() >= 4  # the 4 text-bearing observations
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=_model,
        diffusion_enabled=diffusion_enabled,
    )
    return store, index, runtime, ids


def _query_turn(runtime, *, session_id: str, at: datetime):
    return runtime.run_turn(
        session_id=session_id,
        turn_index=1,
        user_input=QUERY,
        occurred_at=at,
    )


# ---------------------------------------------------------------------------
# Turn-level wiring
# ---------------------------------------------------------------------------


def test_run_turn_with_diffusion_surfaces_diffused_cards(tmp_path):
    store, _index, runtime, ids = _build_runtime(tmp_path, diffusion_enabled=True)
    assert runtime.diffusion_enabled is True

    result = _query_turn(runtime, session_id="s2", at=NOW + timedelta(hours=1))

    assert result.runtime.termination_reason == "responded"
    card_ids = {c.object_id for c in result.recommendation.cards}
    # Recall finds the seed; diffusion brings what recall missed.
    assert ids["Oa"] in card_ids
    assert ids["Ob"] in card_ids
    assert ids["Oc"] in card_ids
    # The seed appears exactly once — diffuse() never returns seeds.
    assert [c.object_id for c in result.recommendation.cards].count(ids["Oa"]) == 1

    diffused = [
        c
        for c in result.recommendation.cards
        if c.match_reason == "diffusion_related_memory"
    ]
    assert {c.object_id for c in diffused} >= {ids["Ob"], ids["Oc"]}
    for card in diffused:
        assert 0.0 < (card.diffusion_score or 0.0) <= 1.0
        assert card.diffusion_seed_id in card_ids
        assert card.diffusion_path, "every diffused card carries its path"
        # The path starts at the seed and ends at the memory.
        assert card.diffusion_path[0].startswith(card.diffusion_seed_id)
        assert card.diffusion_path[-1].endswith(card.object_id)
    assert result.recommendation.reason.endswith("_with_diffusion")

    # The same cards survive the prompt guard into the assembled bundle.
    bundle_ids = {c.object_id for c in result.context.memory_cards}
    assert {ids["Oa"], ids["Ob"], ids["Oc"]} <= bundle_ids
    assert result.context.guard_rejections == ()
    assert result.context.dropped_sections.get("memory_cards_rejected", 0) == 0


def test_run_turn_without_diffusion_is_seed_only(tmp_path):
    _store, _index, runtime, ids = _build_runtime(
        tmp_path, diffusion_enabled=False
    )
    result = _query_turn(runtime, session_id="s2", at=NOW + timedelta(hours=1))

    assert result.runtime.termination_reason == "responded"
    card_ids = {c.object_id for c in result.recommendation.cards}
    assert ids["Oa"] in card_ids
    assert ids["Ob"] not in card_ids
    assert ids["Oc"] not in card_ids
    assert all(
        c.match_reason != "diffusion_related_memory"
        for c in result.recommendation.cards
    )
    assert not result.recommendation.reason.endswith("_with_diffusion")


def test_run_turn_with_diffusion_historical_cutoff_stays_seed_only(tmp_path):
    """A replayed turn (cutoff before the facts were learned) must not
    see diffusion — the traverser is a current-view projection, and the
    as_of safeguard must not be bypassed by the wiring."""
    _store, _index, runtime, ids = _build_runtime(
        tmp_path, diffusion_enabled=True
    )
    # Facts learned at NOW; the replayed turn ran a day earlier.
    result = _query_turn(runtime, session_id="s2", at=NOW - timedelta(days=1))

    assert result.runtime.termination_reason == "responded"
    assert ids["Oa"] not in {c.object_id for c in result.recommendation.cards}
    assert all(
        c.match_reason != "diffusion_related_memory"
        for c in result.recommendation.cards
    )


# ---------------------------------------------------------------------------
# Recommender-level: diffusion failure degrades, never fails the turn
# ---------------------------------------------------------------------------


class _BrokenTraverser:
    def knows(self, node_id: str) -> bool:
        return True

    def diffuse(self, seeds, **kwargs):  # noqa: ARG002 - stub
        raise RuntimeError("traverser unavailable (test)")


def test_recommend_with_broken_traverser_falls_back(tmp_path):
    store, ids = _build_diffusion_world(tmp_path)
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() >= 4
    recommender = ProactiveMemoryRecommender(index=index, store=store)

    bundle = recommender.recommend(
        current_topic=QUERY,
        subject_id="user_1",
        traverser=_BrokenTraverser(),  # type: ignore[arg-type]
    )

    card_ids = {c.object_id for c in bundle.cards}
    assert ids["Oa"] in card_ids  # seeds survive
    assert ids["Ob"] not in card_ids
    assert ids["Oc"] not in card_ids


def test_recommend_with_diffusion_uses_live_view_only(tmp_path):
    """Direct recommend(): diffusion runs on live views and is skipped
    for historical views even when a traverser is supplied."""
    store, ids = _build_diffusion_world(tmp_path)
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() >= 4
    traverser = EntityHyperlinkGraphTraverser()
    traverser.build_from_store(store)
    recommender = ProactiveMemoryRecommender(index=index, store=store)

    live = recommender.recommend(
        current_topic=QUERY, subject_id="user_1", traverser=traverser
    )
    assert {ids["Ob"], ids["Oc"]} <= {c.object_id for c in live.cards}

    historical = recommender.recommend(
        current_topic=QUERY,
        subject_id="user_1",
        as_of=NOW - timedelta(days=1),
        traverser=traverser,
    )
    assert ids["Ob"] not in {c.object_id for c in historical.cards}
    assert ids["Oc"] not in {c.object_id for c in historical.cards}


# ---------------------------------------------------------------------------
# Production entry point: HeadlessCore
# ---------------------------------------------------------------------------


def test_headless_diffusion_enabled_by_default(tmp_path):
    """The Step-2/3 go-live default: diffusion enrichment is on unless
    disabled. The traverser needs no model download, so — unlike the
    vector index — the build does not depend on the embedding cache:
    a live turn through the production entry point surfaces diffused
    cards, and status() reports the traverser."""
    from aios_core.headless.core import HeadlessConfig, HeadlessCore

    assert (
        HeadlessConfig(world_path=tmp_path / "world.sqlite").diffusion_enabled
        is True
    )

    store, ids = _build_diffusion_world(tmp_path)
    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() >= 4

    core = HeadlessCore(
        config=HeadlessConfig(
            world_path=tmp_path / "world.db",
            index_path=tmp_path / "index.sqlite",
            vector_index_enabled=False,
        ),
        model_handler=_model,
    )
    with core.start():
        assert core.runtime is not None
        assert core.runtime.diffusion_enabled is True
        status = core.status()
        assert status["diffusion_enabled"] is True
        assert status["diffusion_traverser_built"] is False  # lazy

        result = core.submit_user_turn(
            session_id="s2",
            turn_index=1,
            user_input=QUERY,
            occurred_at=NOW + timedelta(hours=1),
        )
        card_ids = {c.object_id for c in result.recommendation.cards}
        assert ids["Oa"] in card_ids
        assert {ids["Ob"], ids["Oc"]} <= card_ids

        status = core.status()
        assert status["diffusion_traverser_built"] is True
        assert status["diffusion_traverser_edges"] is not None
        assert status["diffusion_traverser_edges"] > 0


def test_headless_diffusion_disabled_stays_seed_only(tmp_path):
    from aios_core.headless.core import HeadlessConfig, HeadlessCore

    _store, ids = _build_diffusion_world(tmp_path)
    index = WorldSearchIndex(_store.db_path, store=_store)
    assert index.rebuild() >= 4

    core = HeadlessCore(
        config=HeadlessConfig(
            world_path=tmp_path / "world.db",
            index_path=tmp_path / "index.sqlite",
            vector_index_enabled=False,
            diffusion_enabled=False,
        ),
        model_handler=_model,
    )
    with core.start():
        assert core.runtime is not None
        assert core.runtime.diffusion_enabled is False
        result = core.submit_user_turn(
            session_id="s2",
            turn_index=1,
            user_input=QUERY,
            occurred_at=NOW + timedelta(hours=1),
        )
        card_ids = {c.object_id for c in result.recommendation.cards}
        assert ids["Oa"] in card_ids
        assert ids["Ob"] not in card_ids
        assert ids["Oc"] not in card_ids
