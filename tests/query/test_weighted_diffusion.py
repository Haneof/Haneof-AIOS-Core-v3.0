"""Step-2 weighted activation diffusion (optimisation plan §5 step 2).

A question comes in, hybrid recall finds seed memories, and diffusion
brings out related ones along the hyperlink graph. Edge weights are
rebuildable derived data (degree-normalised structural edges, relation
confidence for entity-entity edges); every diffused memory carries its
full path so each step is explainable and its score auditable.

Calibration (hand-computed, locked by these tests): with the defaults
(decay 0.85, min_score 0.02, max_hops 6), same-evidence (2 hops),
same-anchor (4 hops) and same-entity (6 hops) relatives are returned,
while a 51-anchor hub's observations and disconnected components are
not. The real-history habitation fixtures contain no traverser edges
at all (0 entities / anchors / evidence sets / relations — probe
2026-11-29), so diffusion over them is correctly empty; the offline
acceptance therefore runs on this controlled synthetic world where the
related / unrelated split is known by construction, plus a store-level
test that the same structure loads from real committed objects.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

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
from aios_core.errors import AIOSProtocolError
from aios_core.query.hyperlink_traverser import EntityHyperlinkGraphTraverser
from aios_core.query.search import WorldSearchIndex
from aios_core.storage import SQLiteWorldStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
DECAY = 0.85


# ---------------------------------------------------------------------------
# Synthetic graph (register_* level): known related / unrelated split.
#
#   P1 - A1 - E1 - {Ot, Or1};  A1 - E2 - Or2;  P1 - A2 - E3 - Or3
#   P1 <-relation 0.9-> P2 - A4 - E4 - Or4        (7 hops from Ot)
#   P9 - A9 - E9 - Ou1                            (disconnected)
#   P_hub - A1 + 50 anchors - Oh0..Oh49           (hub noise)
# ---------------------------------------------------------------------------


def _build_synthetic_traverser() -> EntityHyperlinkGraphTraverser:
    t = EntityHyperlinkGraphTraverser()
    t.register_entity_link("P1", ["弟弟"], ["A1", "A2"], canonical_name="弟弟", entity_type="person")
    t.register_anchor_link("A1", ["E1", "E2"], title="anchor1")
    t.register_anchor_link("A2", ["E3"], title="anchor2")
    t.register_evidence_link("E1", ["Ot", "Or1"], purpose="e1")
    t.register_evidence_link("E2", ["Or2"], purpose="e2")
    t.register_evidence_link("E3", ["Or3"], purpose="e3")
    for oid, txt in [
        ("Ot", "seed target"),
        ("Or1", "shares evidence"),
        ("Or2", "shares anchor"),
        ("Or3", "shares entity"),
    ]:
        t.register_observation(oid, content=txt)
    t.register_entity_link("P2", ["同事"], ["A4"], canonical_name="同事", entity_type="person")
    t.register_relation_link("P1", "P2", confidence=0.9, relation_type="colleague")
    t.register_anchor_link("A4", ["E4"], title="anchor4")
    t.register_evidence_link("E4", ["Or4"], purpose="e4")
    t.register_observation("Or4", content="via relation")
    t.register_entity_link("P9", ["陌生人"], ["A9"], canonical_name="陌生人", entity_type="person")
    t.register_anchor_link("A9", ["E9"], title="anchor9")
    t.register_evidence_link("E9", ["Ou1"], purpose="e9")
    t.register_observation("Ou1", content="unrelated")
    t.register_entity_link(
        "P_hub", ["hub"], ["A1"] + [f"Ah{i}" for i in range(50)],
        canonical_name="hub", entity_type="person",
    )
    for i in range(50):
        t.register_anchor_link(f"Ah{i}", [f"Eh{i}"], title=f"hub anchor {i}")
        t.register_evidence_link(f"Eh{i}", [f"Oh{i}"], purpose="hub ev")
        t.register_observation(f"Oh{i}", content=f"hub obs {i}")
    return t


# ---------------------------------------------------------------------------
# Edge weights
# ---------------------------------------------------------------------------


def test_edge_weight_relation_is_confidence():
    t = _build_synthetic_traverser()
    assert t.edge_weight("P1", "P2") == 0.9
    assert t.edge_weight("P2", "P1") == 0.9  # symmetric


def test_register_relation_link_invalid_endpoints_raise_protocol_error():
    t = EntityHyperlinkGraphTraverser()
    with pytest.raises(AIOSProtocolError) as exc_info:
        t.register_relation_link("P1", "P1", confidence=0.9)
    assert exc_info.value.context["reason"] == "invalid_relation_endpoints"


def test_register_relation_link_invalid_confidence_raises_protocol_error():
    t = EntityHyperlinkGraphTraverser()
    with pytest.raises(AIOSProtocolError) as exc_info:
        t.register_relation_link("P1", "P2", confidence=1.5)
    assert exc_info.value.context["reason"] == "invalid_relation_confidence"


@pytest.mark.parametrize(
    ("kwargs", "seed_score", "reason"),
    [
        ({"decay": 0.0}, 1.0, "invalid_diffusion_decay"),
        ({"min_score": 1.0}, 1.0, "invalid_diffusion_min_score"),
        ({"max_hops": 0}, 1.0, "invalid_diffusion_budget"),
        ({"max_expansions": 0}, 1.0, "invalid_diffusion_budget"),
        ({"max_results": 0}, 1.0, "invalid_diffusion_budget"),
        ({}, 1.5, "invalid_diffusion_seed_score"),
    ],
)
def test_diffuse_invalid_parameters_raise_protocol_error(kwargs, seed_score, reason):
    t = EntityHyperlinkGraphTraverser()
    t.register_observation("seed", content="seed")
    with pytest.raises(AIOSProtocolError) as exc_info:
        t.diffuse([("seed", seed_score)], **kwargs)
    assert exc_info.value.context["reason"] == reason


def test_build_from_store_skips_invalid_persisted_relation_confidence():
    class InvalidRelationStore:
        def list_payloads(self, *, object_type):
            if object_type == ObjectType.ENTITY:
                return [
                    {"object_id": "entity-a", "aliases": [], "canonical_name": "A", "entity_kind": "person"},
                    {"object_id": "entity-b", "aliases": [], "canonical_name": "B", "entity_kind": "person"},
                    {"object_id": "entity-c", "aliases": [], "canonical_name": "C", "entity_kind": "person"},
                    {"object_id": "entity-d", "aliases": [], "canonical_name": "D", "entity_kind": "person"},
                ]
            if object_type == ObjectType.RELATION:
                return [
                    {
                        "object_id": "relation-invalid",
                        "left": {"object_id": "entity-a"},
                        "right": {"object_id": "entity-b"},
                        "confidence": 1.5,
                    },
                    {
                        "object_id": "relation-valid",
                        "left": {"object_id": "entity-c"},
                        "right": {"object_id": "entity-d"},
                        "confidence": 0.8,
                    },
                ]
            return []

        def current_world_revision(self):
            return 7

    traverser = EntityHyperlinkGraphTraverser()
    report = traverser.build_from_store(InvalidRelationStore())

    assert report.entities_loaded == 4
    assert report.relations_loaded == 1
    assert report.payloads_skipped == 1
    assert traverser.edge_weight("entity-a", "entity-b") == 0.0
    assert traverser.edge_weight("entity-c", "entity-d") == 0.8


def test_edge_weight_hub_weaker_than_specific():
    t = _build_synthetic_traverser()
    # A hub edge (A1 - P_hub, 51-anchor hub) must be far weaker than a
    # specific edge (Ot - E1, degree 1 x 3).
    assert t.edge_weight("A1", "P_hub") < t.edge_weight("Ot", "E1")
    assert t.edge_weight("A1", "P_hub") < 0.3
    assert t.edge_weight("Ot", "E1") > 0.7
    # Symmetric, and no edge means zero.
    assert t.edge_weight("Ot", "E1") == t.edge_weight("E1", "Ot")
    assert t.edge_weight("Ot", "Ou1") == 0.0
    assert t.edge_weight("Ot", "NOPE") == 0.0


# ---------------------------------------------------------------------------
# Diffusion: precision / recall on the known split
# ---------------------------------------------------------------------------


def test_diffuse_returns_related_in_score_order():
    t = _build_synthetic_traverser()
    res = t.diffuse([("Ot", 1.0)])
    ids = [m.observation_id for m in res.memories]
    # Related (2/4/6 hops) in, in score order; nothing else.
    assert ids == ["Or1", "Or2", "Or3"]
    scores = [m.score for m in res.memories]
    assert scores[0] > scores[1] > scores[2]
    # Hand-computed calibration bands (decay 0.85, fourth-root degrees).
    assert 0.40 < scores[0] < 0.43  # Or1, 2 hops
    assert 0.10 < scores[1] < 0.12  # Or2, 4 hops
    assert 0.03 < scores[2] < 0.04  # Or3, 6 hops
    assert res.truncated is False
    assert res.seeds == ["Ot"]
    assert res.skipped_seeds == []


def test_diffuse_excludes_unrelated_and_hub():
    t = _build_synthetic_traverser()
    res = t.diffuse([("Ot", 1.0)], max_hops=8)
    ids = {m.observation_id for m in res.memories}
    assert "Ou1" not in ids  # disconnected component
    assert not any(i.startswith("Oh") for i in ids)  # hub noise
    # The 7-hop relation path is reachable once the hop budget allows it.
    assert "Or4" in ids
    assert res.memories[-1].observation_id == "Or4"  # weakest, last


def test_diffuse_relation_path_from_entity_seed():
    t = _build_synthetic_traverser()
    # From an entity seed the relation hop is only 4 hops to an observation.
    res = t.diffuse([("P1", 1.0)])
    ids = {m.observation_id for m in res.memories}
    assert {"Or1", "Or2", "Or3", "Or4", "Ot"} <= ids
    assert "Ou1" not in ids
    assert not any(i.startswith("Oh") for i in ids)


# ---------------------------------------------------------------------------
# Explainability: every step auditable from the path alone
# ---------------------------------------------------------------------------


def test_diffuse_path_is_explainable_and_auditable():
    t = _build_synthetic_traverser()
    res = t.diffuse([("Ot", 1.0)], max_hops=8)
    for mem in res.memories:
        assert mem.path, f"{mem.observation_id} has no path"
        assert mem.hops == len(mem.path)
        assert mem.seed_object_id == "Ot"
        # Path starts at the seed and ends at the memory.
        assert mem.path[0].from_node_id == "Ot"
        assert mem.path[-1].to_node_id == mem.observation_id
        # Every step's edge exists and its weight matches the index.
        for step in mem.path:
            assert step.edge_weight > 0.0
            assert step.edge_weight == t.edge_weight(step.from_node_id, step.to_node_id)
            assert step.from_level != step.to_level or step.edge_kind == "related_to"
        # Score recomputes exactly from the path: seed x Π(decay x w).
        recomputed = 1.0
        for step in mem.path:
            recomputed *= DECAY * step.edge_weight
        assert abs(recomputed - mem.score) < 1e-9, mem.observation_id
        # Cumulative scores along the path strictly decrease.
        cums = [s.cumulative_score for s in mem.path]
        assert cums == sorted(cums, reverse=True)
        assert abs(cums[-1] - mem.score) < 1e-9


def test_diffuse_deterministic():
    t = _build_synthetic_traverser()
    a = t.diffuse([("Ot", 1.0)], max_hops=8)
    b = t.diffuse([("Ot", 1.0)], max_hops=8)
    assert [(m.observation_id, m.score) for m in a.memories] == [
        (m.observation_id, m.score) for m in b.memories
    ]


# ---------------------------------------------------------------------------
# Safety: empty worlds, unknown seeds, budgets
# ---------------------------------------------------------------------------


def test_diffuse_empty_and_unknown():
    empty = EntityHyperlinkGraphTraverser()
    assert empty.diffuse([("Ot", 1.0)]).memories == []

    # Observations with no edges diffuse to nothing (correct empty result).
    lonely = EntityHyperlinkGraphTraverser()
    lonely.register_observation("Ox", content="alone")
    assert lonely.diffuse([("Ox", 1.0)]).memories == []

    t = _build_synthetic_traverser()
    res = t.diffuse([("Ot", 1.0), ("NOPE", 1.0)])
    assert res.skipped_seeds == ["NOPE"]
    assert [m.observation_id for m in res.memories] == ["Or1", "Or2", "Or3"]


def test_diffuse_respects_budgets():
    t = _build_synthetic_traverser()
    assert len(t.diffuse([("Ot", 1.0)], max_results=2).memories) == 2
    starved = t.diffuse([("Ot", 1.0)], max_expansions=3)
    assert starved.truncated is True
    assert starved.expansions_used <= 3


# ---------------------------------------------------------------------------
# Store level: the same structure loaded from real committed objects
# ---------------------------------------------------------------------------


def _commit(store: SQLiteWorldStore, objects, *, key: str) -> None:
    store.commit(
        objects,
        OperationRequest(
            operation_name=f"test.weighted_diffusion.{key}",
            expected_world_revision=store.current_world_revision(),
            reason="step 2 diffusion fixture",
            idempotency_key=f"diffusion-test-{key}",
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
        created_by="test.weighted_diffusion",
        source_kind="conversation",
        modality="text",
        value=text,
    )


def _ref(object_id: str) -> ObjectRef:
    return ObjectRef(object_id=object_id, revision=1)


def _build_store_world(tmp_path):
    """Real objects: Oa -E1- Ob, Oa -A1- Oc, Oa -relation-> Od.

    Oa -E1- Ob (2 hops), Oa -A1(E2)- Oc (4 hops),
    Oa -A1-P1 -relation(0.9)- P2-A2-E3- Od (7 hops).
    """
    store = SQLiteWorldStore(tmp_path / "world.db")
    ids = {name: new_object_id(ObjectType.OBSERVATION) for name in ("Oa", "Ob", "Oc", "Od")}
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
            created_by="test.weighted_diffusion",
            purpose="diffusion fixture evidence",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=NOW, world_revision=store.current_world_revision()
            ),
            member_refs=[_ref(m) for m in members],
            selection_method="test.weighted_diffusion",
        )

    _commit(
        store,
        [
            _obs(ids["Oa"], "seed observation"),
            _obs(ids["Ob"], "shares evidence with seed"),
            _obs(ids["Oc"], "shares anchor with seed"),
            _obs(ids["Od"], "across a relation from seed"),
            evs(ids["E1"], [ids["Oa"], ids["Ob"]]),
            evs(ids["E2"], [ids["Oc"]]),
            evs(ids["E3"], [ids["Od"]]),
            Entity(
                object_id=ids["P1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                entity_kind="person",
                canonical_name="seed person",
                aliases=["seed"],
            ),
            Entity(
                object_id=ids["P2"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                entity_kind="person",
                canonical_name="related person",
                aliases=["related"],
            ),
            EventAnchor(
                object_id=ids["A1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                title="seed anchor",
                interpretation="anchor holding the seed evidence",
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
                created_by="test.weighted_diffusion",
                title="related anchor",
                interpretation="anchor across the relation",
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
                created_by="test.weighted_diffusion",
                left=_ref(ids["P1"]),
                relation_type="colleague",
                right=_ref(ids["P2"]),
                evidence_set_refs=[_ref(ids["E1"])],
                confidence=0.9,
            ),
        ],
        key="world",
    )
    return store, ids


def test_build_from_store_loads_relations_and_diffuses(tmp_path):
    store, ids = _build_store_world(tmp_path)
    trav = EntityHyperlinkGraphTraverser()
    rep = trav.build_from_store(store)
    assert rep.entities_loaded == 2
    assert rep.anchors_loaded == 2
    assert rep.evidence_sets_loaded == 3
    assert rep.observations_loaded == 4
    assert rep.relations_loaded == 1
    wm = trav.index_watermark()
    assert wm.edges > 0

    res = trav.diffuse([(ids["Oa"], 1.0)])
    got = [m.observation_id for m in res.memories]
    assert got == [ids["Ob"], ids["Oc"]]
    assert 0.40 < res.memories[0].score < 0.43
    assert 0.11 < res.memories[1].score < 0.13

    res8 = trav.diffuse([(ids["Oa"], 1.0)], max_hops=8)
    assert [m.observation_id for m in res8.memories] == [
        ids["Ob"],
        ids["Oc"],
        ids["Od"],
    ]
    # The relation hop is visible in the path.
    assert any(
        s.edge_kind == "related_to" for s in res8.memories[2].path
    )
    # Rebuildability: a fresh traverser from the same store agrees.
    trav2 = EntityHyperlinkGraphTraverser()
    trav2.build_from_store(store)
    res2 = trav2.diffuse([(ids["Oa"], 1.0)], max_hops=8)
    assert [(m.observation_id, m.score) for m in res2.memories] == [
        (m.observation_id, m.score) for m in res8.memories
    ]


# ---------------------------------------------------------------------------
# search.py integration: recall finds the seed, diffusion brings the rest
# ---------------------------------------------------------------------------


def test_diffuse_recall_brings_what_recall_misses(tmp_path):
    texts = {
        "Oa": "弟弟的生日是五月三号",
        "Ob": "蛋糕订了巧克力味的",
        "Oc": "聚会那天还放了烟花",
        "Od": "他后来也来了现场",
    }
    # Rebuild the same structure with query-bearing texts.
    store = SQLiteWorldStore(tmp_path / "world3.db")
    nids = {name: new_object_id(ObjectType.OBSERVATION) for name in texts}
    nids["E1"] = new_object_id(ObjectType.EVIDENCE_SET)
    nids["E2"] = new_object_id(ObjectType.EVIDENCE_SET)
    nids["E3"] = new_object_id(ObjectType.EVIDENCE_SET)
    nids["P1"] = new_object_id(ObjectType.ENTITY)
    nids["P2"] = new_object_id(ObjectType.ENTITY)
    nids["A1"] = new_object_id(ObjectType.EVENT)
    nids["A2"] = new_object_id(ObjectType.EVENT)
    nids["R1"] = new_object_id(ObjectType.RELATION)

    def evs2(eid: str, members) -> EvidenceSet:
        return EvidenceSet(
            object_id=eid,
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW),
            learned_at=NOW,
            recorded_at=NOW,
            created_by="test.weighted_diffusion",
            purpose="diffusion fixture evidence",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=NOW, world_revision=store.current_world_revision()
            ),
            member_refs=[_ref(m) for m in members],
            selection_method="test.weighted_diffusion",
        )

    _commit(
        store,
        [
            _obs(nids["Oa"], texts["Oa"]),
            _obs(nids["Ob"], texts["Ob"]),
            _obs(nids["Oc"], texts["Oc"]),
            _obs(nids["Od"], texts["Od"]),
            evs2(nids["E1"], [nids["Oa"], nids["Ob"]]),
            evs2(nids["E2"], [nids["Oc"]]),
            evs2(nids["E3"], [nids["Od"]]),
            Entity(
                object_id=nids["P1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                entity_kind="person",
                canonical_name="家人",
                aliases=["弟弟"],
            ),
            Entity(
                object_id=nids["P2"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                entity_kind="person",
                canonical_name="同事",
                aliases=["小王"],
            ),
            EventAnchor(
                object_id=nids["A1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                title="周末聚会",
                interpretation="大家一起吃饭",
                participant_refs=[_ref(nids["P1"])],
                evidence_set_refs=[_ref(nids["E1"]), _ref(nids["E2"])],
                confidence=0.9,
            ),
            EventAnchor(
                object_id=nids["A2"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                title="工作碰头",
                interpretation="聊了项目进度",
                participant_refs=[_ref(nids["P2"])],
                evidence_set_refs=[_ref(nids["E3"])],
                confidence=0.9,
            ),
            Relation(
                object_id=nids["R1"],
                subject_id="user_1",
                occurred=TemporalExtent.point(NOW),
                learned_at=NOW,
                recorded_at=NOW,
                created_by="test.weighted_diffusion",
                left=_ref(nids["P1"]),
                relation_type="同事",
                right=_ref(nids["P2"]),
                evidence_set_refs=[_ref(nids["E1"])],
                confidence=0.9,
            ),
        ],
        key="recall-world",
    )

    index = WorldSearchIndex(store.db_path, store=store)
    assert index.rebuild() >= 4  # at least the 4 text-bearing observations
    trav = EntityHyperlinkGraphTraverser()
    trav.build_from_store(store)

    query = "弟弟生日"
    page = index.hybrid_recall(query, subject="user_1", limit=20)
    recall_ids = {h.object_id for h in page.hits}
    assert nids["Oa"] in recall_ids  # recall finds the seed
    assert nids["Ob"] not in recall_ids  # recall misses the related ones
    assert nids["Oc"] not in recall_ids

    res = index.diffuse_recall(query, traverser=trav, subject="user_1", limit=20)
    got = {m.observation_id for m in res.memories}
    assert nids["Ob"] in got  # diffusion brings what recall missed
    assert nids["Oc"] in got
    assert nids["Oa"] not in got  # seeds are never returned as memories
    assert all(m.path for m in res.memories)
