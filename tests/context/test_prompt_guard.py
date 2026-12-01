"""Step-3 prompt guard + extractive rendering (optimisation plan §5 step 3).

The guard is the last gate before a memory card reaches the big model.
It re-verifies each card against the store at assembly time — the
cards that went stale between recall and assembly, and the cards that
arrived through a path that never passed recall's filter (diffusion),
are refused instead of reaching the prompt.

Refusal reasons (stable codes, locked here):
  * superseded_revision — a newer revision exists (the card's text was
    corrected after recall);
  * tombstoned — deleted (see the note in the test: the index's
    search_tombstones table is currently never populated by catch_up,
    a pre-existing upstream gap, so pruned objects are refused as
    superseded_revision until that projection is repaired);
  * inactive_status — latest revision retracted / superseded / stale /
    archived / rejected / merged / split / pruned;
  * invalidated — a retrospective annotation invalidates the object
    (the store's own contradiction signal);
  * stale_seed — a diffused card whose seed is itself no longer
    current/visible;
  * not_found — the object does not exist under the view.

Deliberately NOT checked: age-based expiry (an old fact is not an
expired fact) and numeric relevance floors (keyword / hybrid /
diffusion scores are not comparable across channels). Semantic
contradiction between two live facts is not deterministically
detectable and remains a documented gap.

The offline acceptance lives in
test_prompt_guard_offline_eval_false_recall_rate: bad cards fed to
assembly without the guard all reach the prompt (false-recall 1.0);
with the guard none do (0.0); and every rendered line carries a
resolvable fact id (anchor rate 1.0).
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from aios_core.context.controller import ContextController
from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.recommendation.proactive import MemoryCard, RecommendationBundle
from aios_core.runtime.grok_provider import _render_memory_cards
from aios_core.storage import SQLiteWorldStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def _commit(store: SQLiteWorldStore, objects, *, key: str) -> None:
    store.commit(
        objects,
        OperationRequest(
            operation_name=f"test.prompt_guard.{key}",
            expected_world_revision=store.current_world_revision(),
            reason="step 3 prompt guard fixture",
            idempotency_key=f"prompt-guard-test-{key}",
            source_class=SourceClass.PLATFORM,
        ),
    )


def _obs(
    object_id: str,
    text: str,
    *,
    revision: int = 1,
    learned_at: datetime = NOW,
) -> Observation:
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
    )


def _world(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    return store, index


def _card(object_id: str, revision: int, excerpt: str, **kwargs) -> MemoryCard:
    return MemoryCard(
        object_id=object_id,
        revision=revision,
        object_type="observation",
        dimension="dim_test",
        excerpt=excerpt,
        retrieval_score=100,
        **kwargs,
    )


def _seed_annotation_table(store: SQLiteWorldStore) -> str:
    """Fixture for the retrospective-annotation path.

    No in-repo producer writes retrospective_annotations (the index
    only projects it); the table is created here the way an external
    producer would, then projected by index.rebuild(). Returns the
    annotation id.
    """
    anno_id = new_object_id(ObjectType.OBSERVATION)
    conn = sqlite3.connect(store.db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS retrospective_annotations ("
            "annotation_id TEXT, target_object_id TEXT, "
            "target_object_type TEXT, reinterpretation_claim TEXT, "
            "is_invalidating INTEGER, created_at TEXT, created_by TEXT)"
        )
        conn.commit()
    finally:
        conn.close()
    return anno_id


def _insert_annotation(
    store: SQLiteWorldStore,
    anno_id: str,
    target_id: str,
    *,
    invalidating: bool,
    created_at: datetime = NOW,
) -> None:
    conn = sqlite3.connect(store.db_path)
    try:
        conn.execute(
            "INSERT INTO retrospective_annotations "
            "(annotation_id, target_object_id, target_object_type, "
            "reinterpretation_claim, is_invalidating, created_at, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                anno_id,
                target_id,
                "observation",
                "这条记忆是错的" if invalidating else "补充说明",
                1 if invalidating else 0,
                created_at.isoformat(),
                "test.prompt_guard",
            ),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Guard verdicts
# ---------------------------------------------------------------------------


def test_guard_admits_current_card(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="live")
    index.rebuild()

    check = index.check_prompt_card(oid, 1, "observation")
    assert check.ok is True
    assert check.reason == "ok"


def test_guard_refuses_superseded_revision(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="r1")
    _commit(
        store,
        [_obs(oid, "弟弟的生日是六月三号", revision=2)],
        key="r2",
    )
    index.rebuild()

    old = index.check_prompt_card(oid, 1, "observation")
    assert old.ok is False
    assert old.reason == "superseded_revision"
    new = index.check_prompt_card(oid, 2, "observation")
    assert new.ok is True


def test_guard_refuses_pruned_object(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="live")
    index.rebuild()
    store.prune(oid, authz_ref="test.prompt_guard", reason="test retraction")
    index.rebuild()

    # NOTE: the refusal reason is superseded_revision, not tombstoned:
    # prune appends a tombstone revision whose payload carries no
    # revision field, and the index's search_tombstones table is never
    # populated by catch_up (revisions_after does not select
    # revision_kind — pre-existing upstream gap). The verdict (refuse)
    # is what matters; the tombstoned code path is defense in depth
    # for the day the projection is repaired.
    check = index.check_prompt_card(oid, 1, "observation")
    assert check.ok is False
    assert check.reason == "superseded_revision"


def test_guard_refuses_unknown_object(tmp_path):
    store, index = _world(tmp_path)
    check = index.check_prompt_card("no-such-id", 1, "observation")
    assert check.ok is False
    assert check.reason == "not_found"


def test_guard_refuses_stale_seed(tmp_path):
    store, index = _world(tmp_path)
    seed = new_object_id(ObjectType.OBSERVATION)
    target = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(seed, "弟弟的生日是五月三号")], key="seed")
    _commit(store, [_obs(target, "妈妈喜欢吃辣的川菜")], key="target")
    index.rebuild()

    live = index.check_prompt_card(target, 1, "observation", seed_object_id=seed)
    assert live.ok is True

    store.prune(seed, authz_ref="test.prompt_guard", reason="test retraction")
    index.rebuild()
    stale = index.check_prompt_card(target, 1, "observation", seed_object_id=seed)
    assert stale.ok is False
    assert stale.reason == "stale_seed"


def test_guard_refuses_invalidated_object(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="live")
    anno_id = _seed_annotation_table(store)
    _insert_annotation(store, anno_id, oid, invalidating=True)
    index.rebuild()

    check = index.check_prompt_card(oid, 1, "observation")
    assert check.ok is False
    assert check.reason == "invalidated"


def test_guard_admits_reinterpretation_itself(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="live")
    anno_id = _seed_annotation_table(store)
    _insert_annotation(store, anno_id, oid, invalidating=False)
    index.rebuild()

    # The annotation is projection-only (no store payload); the guard
    # must not refuse it as not_found. A non-invalidating annotation
    # does not invalidate its target either.
    anno = index.check_prompt_card(anno_id, 1, "reinterpretation")
    assert anno.ok is True
    target = index.check_prompt_card(oid, 1, "observation")
    assert target.ok is True


def test_guard_historical_view_uses_cutoff(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(
        store,
        [_obs(oid, "弟弟的生日是五月三号", learned_at=NOW)],
        key="r1",
    )
    _commit(
        store,
        [
            _obs(
                oid,
                "弟弟的生日是六月三号",
                revision=2,
                learned_at=NOW + timedelta(days=1),
            )
        ],
        key="r2",
    )
    index.rebuild()

    # As of before the correction was learned, rev 1 is still current.
    as_of = index.check_prompt_card(
        oid, 1, "observation", as_of=NOW + timedelta(hours=6)
    )
    assert as_of.ok is True
    # In the current view the same card is superseded.
    current = index.check_prompt_card(oid, 1, "observation")
    assert current.ok is False
    assert current.reason == "superseded_revision"


@pytest.mark.parametrize(
    ("failed_query", "expected_reason"),
    [
        ("WHERE annotation_id=?", "guard_error:annotation_lookup"),
        ("FROM search_tombstones WHERE object_id=?", "guard_error:tombstone_lookup"),
        (
            "WHERE target_object_id=? AND is_invalidating=1",
            "guard_error:invalidation_lookup",
        ),
    ],
)
def test_guard_fails_closed_when_critical_index_lookup_raises(
    tmp_path, monkeypatch, failed_query, expected_reason
):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="lookup-failure")
    index.rebuild()

    original_connect = index._connect

    class _FailingConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, parameters=()):
            normalized = " ".join(sql.split())
            if failed_query in normalized:
                raise sqlite3.OperationalError("injected prompt-guard lookup failure")
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    @contextmanager
    def _connect_with_injected_failure():
        with original_connect() as connection:
            yield _FailingConnection(connection)

    monkeypatch.setattr(index, "_connect", _connect_with_injected_failure)
    result = index.check_prompt_card(oid, 1, "observation")

    assert result.ok is False
    assert result.reason == expected_reason


# ---------------------------------------------------------------------------
# Controller: refusals are recorded, never rendered back as recoverable
# ---------------------------------------------------------------------------


def _bundle(cards) -> RecommendationBundle:
    return RecommendationBundle(
        current_topic="弟弟生日",
        topic_gate_open=True,
        world_revision=1,
        index_watermark=1,
        cards=tuple(cards),
        reason="topic_matched_history",
    )


def test_assemble_refuses_bad_cards_and_records_rejections(tmp_path):
    store, index = _world(tmp_path)
    good = new_object_id(ObjectType.OBSERVATION)
    stale = new_object_id(ObjectType.OBSERVATION)
    pruned = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(good, "妈妈喜欢吃辣的川菜")], key="good")
    _commit(store, [_obs(stale, "弟弟的生日是五月三号")], key="stale-r1")
    _commit(
        store,
        [_obs(stale, "弟弟的生日是六月三号", revision=2)],
        key="stale-r2",
    )
    _commit(store, [_obs(pruned, "下周三去上海出差")], key="pruned")
    index.rebuild()
    store.prune(pruned, authz_ref="test.prompt_guard", reason="test")
    index.rebuild()

    cards = [
        _card(good, 1, "妈妈喜欢吃辣的川菜"),
        _card(stale, 1, "弟弟的生日是五月三号"),
        _card(pruned, 1, "下周三去上海出差"),
    ]
    controller = ContextController()
    bundle = controller.assemble(
        user_input="弟弟生日",
        current_topic="弟弟生日",
        recommendation=_bundle(cards),
        card_guard=lambda c: index.check_prompt_card(
            c.object_id, c.revision, c.object_type
        ),
    )

    assert {c.object_id for c in bundle.memory_cards} == {good}
    assert bundle.dropped_sections.get("memory_cards_rejected") == 2
    assert bundle.dropped_sections.get("memory_cards", 0) == 0
    rejected = {r["object_id"]: r["reason"] for r in bundle.guard_rejections}
    assert rejected[stale] == "superseded_revision"
    assert rejected[pruned] == "superseded_revision"
    # No refused excerpt leaks into the bundle.
    assert all(
        "生日是五月" not in str(r) and "上海出差" not in str(r)
        for r in bundle.guard_rejections
    )


def test_assemble_guard_failure_fails_closed_for_one_card(tmp_path):
    store, index = _world(tmp_path)
    good = new_object_id(ObjectType.OBSERVATION)
    rejected = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(good, "妈妈喜欢吃辣的川菜")], key="guard-good")
    _commit(store, [_obs(rejected, "弟弟的生日是五月三号")], key="guard-error")
    index.rebuild()

    def _guard(card):
        if card.object_id == rejected:
            raise RuntimeError("guard unavailable (test)")
        return index.check_prompt_card(card.object_id, card.revision, card.object_type)

    recent_turns = ({"user": "上一轮上下文必须保留"},)
    task_context = {"unrelated_note": "keep-this-context"}
    bundle = ContextController().assemble(
        user_input="弟弟生日",
        current_topic="弟弟生日",
        recommendation=_bundle(
            [
                _card(good, 1, "妈妈喜欢吃辣的川菜"),
                _card(rejected, 1, "弟弟的生日是五月三号"),
            ]
        ),
        recent_turns=recent_turns,
        task_context=task_context,
        card_guard=_guard,
    )

    # Only the card whose guard failed is refused; unrelated context survives.
    assert {card.object_id for card in bundle.memory_cards} == {good}
    assert bundle.user_input == "弟弟生日"
    assert bundle.recent_turns == recent_turns
    assert bundle.task_context == task_context
    assert bundle.dropped_sections.get("memory_cards_rejected") == 1
    assert bundle.guard_rejections == (
        {
            "object_id": rejected,
            "revision": 1,
            "reason": "guard_error:RuntimeError",
        },
    )
    assert "弟弟的生日是五月三号" not in str(bundle.as_cockpit())


def test_assemble_without_guard_admits_everything(tmp_path):
    """Baseline for the offline eval: with no guard, bad cards reach
    the bundle — the guard, not recall, is what removes them."""
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="r1")
    _commit(
        store, [_obs(oid, "弟弟的生日是六月三号", revision=2)], key="r2"
    )
    index.rebuild()

    bundle = ContextController().assemble(
        user_input="弟弟生日",
        current_topic="弟弟生日",
        recommendation=_bundle([_card(oid, 1, "弟弟的生日是五月三号")]),
    )
    assert {c.object_id for c in bundle.memory_cards} == {oid}


# ---------------------------------------------------------------------------
# Extractive rendering: every line pinned to a resolvable fact id
# ---------------------------------------------------------------------------


def test_render_anchors_fact_ids(tmp_path):
    store, index = _world(tmp_path)
    oid = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(oid, "弟弟的生日是五月三号")], key="live")
    index.rebuild()
    cards = [_card(oid, 1, "弟弟的生日是五月三号").model_dump(mode="python")]

    text = _render_memory_cards(cards)

    assert f"[fact:{oid}]" in text
    assert "弟弟的生日是五月三号" in text
    # The anchor resolves to the fact it names.
    assert store.get_payload(oid)["value"] == "弟弟的生日是五月三号"


def test_render_diffused_card_carries_provenance(tmp_path):
    store, index = _world(tmp_path)
    seed = new_object_id(ObjectType.OBSERVATION)
    target = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(seed, "弟弟的生日是五月三号")], key="seed")
    _commit(store, [_obs(target, "蛋糕订了巧克力味的")], key="target")
    index.rebuild()
    card = MemoryCard(
        object_id=target,
        revision=1,
        object_type="observation",
        dimension="dim_test",
        excerpt="蛋糕订了巧克力味的",
        retrieval_score=417000,
        match_reason="diffusion_related_memory",
        diffusion_score=0.417,
        diffusion_seed_id=seed,
        diffusion_path=(f"{seed} -contains-> {target}",),
    )

    text = _render_memory_cards([card.model_dump(mode="python")])

    assert f"[fact:{target}]" in text
    assert f"[via {seed} · 1 hops · score 0.42]" in text


def test_render_card_without_id_renders_without_anchor():
    # Legacy / synthetic cards without an id are rendered bare — an
    # anchor is never invented.
    text = _render_memory_cards(
        [{"excerpt": "some text", "object_type": "observation", "dimension": "d"}]
    )
    assert "some text" in text
    assert "[fact:" not in text


# ---------------------------------------------------------------------------
# Offline acceptance: false-recall rate + anchor rate
# ---------------------------------------------------------------------------


def test_prompt_guard_offline_eval_false_recall_rate(tmp_path):
    """Acceptance (plan step 3): expired / contradicted memories must
    not reach the prompt, and every admitted memory must be anchored
    to its fact id.

    World: 3 good cards + 4 bad cards (superseded revision, pruned,
    invalidated by annotation, diffused from a pruned seed). The bad
    cards are fed to assembly directly, bypassing recall, so the
    measurement isolates the guard: without it all 4 reach the prompt
    (false-recall 1.0); with it none do (0.0).
    """
    store, index = _world(tmp_path)
    good_ids = []
    for i, text in enumerate(
        ["妈妈喜欢吃辣的川菜", "下周三去上海出差", "弟弟爱喝可乐"]
    ):
        oid = new_object_id(ObjectType.OBSERVATION)
        _commit(store, [_obs(oid, text)], key=f"good-{i}")
        good_ids.append(oid)
    stale = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(stale, "旧说法")], key="stale-r1")
    _commit(store, [_obs(stale, "新说法", revision=2)], key="stale-r2")
    pruned = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(pruned, "删掉的记忆")], key="pruned")
    invalidated = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(invalidated, "被推翻的记忆")], key="invalidated")
    seed = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(seed, "种子记忆")], key="seed")
    diffused_target = new_object_id(ObjectType.OBSERVATION)
    _commit(store, [_obs(diffused_target, "带出来的记忆")], key="diffused")
    index.rebuild()

    anno_id = _seed_annotation_table(store)
    _insert_annotation(store, anno_id, invalidated, invalidating=True)
    store.prune(pruned, authz_ref="test.prompt_guard", reason="test")
    store.prune(seed, authz_ref="test.prompt_guard", reason="test")
    index.rebuild()

    good_cards = [_card(oid, 1, text) for oid, text in zip(
        good_ids, ["妈妈喜欢吃辣的川菜", "下周三去上海出差", "弟弟爱喝可乐"]
    )]
    bad_cards = [
        _card(stale, 1, "旧说法"),
        _card(pruned, 1, "删掉的记忆"),
        _card(invalidated, 1, "被推翻的记忆"),
        _card(
            diffused_target,
            1,
            "带出来的记忆",
            match_reason="diffusion_related_memory",
            diffusion_score=0.5,
            diffusion_seed_id=seed,
            diffusion_path=(f"{seed} -contains-> {diffused_target}",),
        ),
    ]
    all_cards = good_cards + bad_cards
    bad_ids = {c.object_id for c in bad_cards}

    controller = ContextController()

    # Baseline: no guard — every bad card reaches the prompt.
    baseline = controller.assemble(
        user_input="测评",
        current_topic="测评",
        recommendation=_bundle(all_cards),
    )
    baseline_bad = {c.object_id for c in baseline.memory_cards} & bad_ids
    assert len(baseline_bad) == len(bad_ids)
    false_recall_without_guard = len(baseline_bad) / len(bad_ids)
    assert false_recall_without_guard == 1.0

    # With the guard — no bad card reaches the prompt.
    guarded = controller.assemble(
        user_input="测评",
        current_topic="测评",
        recommendation=_bundle(all_cards),
        card_guard=lambda c: index.check_prompt_card(
            c.object_id, c.revision, c.object_type,
            seed_object_id=c.diffusion_seed_id,
        ),
    )
    guarded_bad = {c.object_id for c in guarded.memory_cards} & bad_ids
    false_recall_with_guard = len(guarded_bad) / len(bad_ids)
    assert false_recall_with_guard == 0.0
    assert {c.object_id for c in guarded.memory_cards} == set(good_ids)
    assert guarded.dropped_sections.get("memory_cards_rejected") == 4
    reasons = {r["object_id"]: r["reason"] for r in guarded.guard_rejections}
    assert reasons[stale] == "superseded_revision"
    assert reasons[pruned] == "superseded_revision"
    assert reasons[invalidated] == "invalidated"
    assert reasons[diffused_target] == "stale_seed"

    # Anchor rate: every rendered line carries a resolvable fact id,
    # and no bad card's text leaks into the prompt.
    rendered = _render_memory_cards(
        [c.model_dump(mode="python") for c in guarded.memory_cards]
    )
    lines = [ln for ln in rendered.splitlines() if ln.strip()]
    assert len(lines) == len(good_ids)
    anchored = 0
    for line in lines:
        assert "[fact:" in line
        fact_id = line.split("[fact:", 1)[1].split("]", 1)[0]
        assert store.get_payload(fact_id)["value"] in line
        anchored += 1
    assert anchored / len(lines) == 1.0
    for bad in bad_cards:
        assert bad.excerpt not in rendered
