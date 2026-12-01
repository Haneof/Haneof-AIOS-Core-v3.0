"""Step-1 wiring: FusedTurnRuntime + HeadlessCore actually use the vector index.

The Step-1 code landed with turn_runtime unwired (no caller passed a
vector index, so live behaviour was keyword-only). These tests prove the
wiring:

  * a live turn with a vector index surfaces vector/hybrid memory cards
    that the keyword-only path misses (paraphrase query, zero token
    overlap with the target);
  * without a vector index the runtime is byte-identical to before
    (keyword-only);
  * a historical knowledge cutoff (replayed turn) stays keyword-only —
    the as_of safeguard is not bypassed by the wiring;
  * a broken vector index fails closed to keyword-only, never to an error;
  * HeadlessCore enables the vector index by default (Step-1 go-live);
    when the model/cache is unavailable the build fails soft to
    keyword-only (no surprise hard failure at startup); a failed build
    degrades to keyword-only and startup still succeeds.

The vector index here uses the deterministic stub provider (no model
download, no network); the real-provider offline eval lives in
tests/query/test_vector_wiring_real_history_eval.py.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    SourceClass,
    TemporalExtent,
    new_object_id,
)
from aios_core.query.search import WorldSearchIndex, tokens_for
from aios_core.query.vector_index import WorldVectorIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage import SQLiteWorldStore

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


class StubProvider:
    """Maps exact texts to fixed unit vectors; anything else -> [0,0,0,1]."""

    model_id = "stub/wiring-v1"
    dim = 4

    def __init__(self, vec_map: dict[str, list[float]] | None = None) -> None:
        self.vec_map = vec_map or {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(self.vec_map.get(t, [0.0, 0.0, 0.0, 1.0])) for t in texts]


class BrokenProvider:
    model_id = "stub/broken-v1"
    dim = 4

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("model unavailable (test)")


def _model(snapshot):  # noqa: ARG001 - stub resident model
    return ModelDirective(response="收到。")


def _commit_observation(
    store: SQLiteWorldStore,
    text: str,
    *,
    subject_id: str = "user_1",
    at: datetime = NOW,
) -> str:
    object_id = new_object_id(ObjectType.OBSERVATION)
    store.commit(
        [
            Observation(
                object_id=object_id,
                subject_id=subject_id,
                occurred=TemporalExtent.point(at),
                learned_at=at,
                recorded_at=at,
                created_by="turn.vector.wiring.test",
                source_kind="conversation",
                modality="text",
                value=text,
            )
        ],
        OperationRequest(
            operation_name="turn.vector.wiring.test.ingest",
            expected_world_revision=store.current_world_revision(),
            reason="step 1 wiring test fixture",
            idempotency_key=f"wiring-test-{object_id}",
            source_class=SourceClass.PLATFORM,
        ),
    )
    return object_id


def _build_runtime(tmp_path, *, vector_index=None):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        vector_index=vector_index,
        model_handler=_model,
    )
    return store, index, runtime


# Target fact + paraphrase query (zero token overlap, asserted).
TARGET_TEXT = "弟弟的生日是五月三号"
PARAPHRASE_QUERY = "还记得家里最小的孩子每年几月几号过吗"


def _seed_target(store: SQLiteWorldStore) -> str:
    return _commit_observation(store, TARGET_TEXT, at=NOW)


def _query_turn(runtime, *, session_id: str, at: datetime):
    return runtime.run_turn(
        session_id=session_id,
        turn_index=1,
        user_input=PARAPHRASE_QUERY,
        occurred_at=at,
    )


# ---------------------------------------------------------------------------
# Store helper: has_revisions_learned_after
# ---------------------------------------------------------------------------


def test_store_has_revisions_learned_after(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    assert store.has_revisions_learned_after(NOW) is False
    assert store.has_revisions_learned_after(NOW - timedelta(days=365)) is False

    _commit_observation(store, TARGET_TEXT, at=NOW)

    # learned_at == NOW is not "after" NOW.
    assert store.has_revisions_learned_after(NOW) is False
    assert store.has_revisions_learned_after(NOW - timedelta(seconds=1)) is True
    assert store.has_revisions_learned_after(NOW + timedelta(seconds=1)) is False


# ---------------------------------------------------------------------------
# Runtime wiring
# ---------------------------------------------------------------------------


def test_run_turn_without_vector_index_is_keyword_only(tmp_path):
    store, _index, runtime = _build_runtime(tmp_path)
    target_id = _seed_target(store)
    assert not (tokens_for(PARAPHRASE_QUERY) & tokens_for(TARGET_TEXT))

    result = _query_turn(runtime, session_id="s2", at=NOW + timedelta(hours=1))

    assert result.runtime.termination_reason == "responded"
    assert target_id not in {c.object_id for c in result.recommendation.cards}
    assert all(
        c.match_reason == "current_topic_index_overlap"
        for c in result.recommendation.cards
    )


def test_run_turn_with_vector_index_surfaces_paraphrase(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    target_id = _seed_target(store)
    vec = WorldVectorIndex(
        tmp_path / "vectors.db",
        store=store,
        provider=StubProvider(
            {
                TARGET_TEXT: [1.0, 0.0, 0.0, 0.0],
                PARAPHRASE_QUERY: [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )
    assert vec.rebuild() == 1

    runtime = FusedTurnRuntime(
        store=store, index=index, vector_index=vec, model_handler=_model
    )
    assert runtime.vector_index is vec
    result = _query_turn(runtime, session_id="s2", at=NOW + timedelta(hours=1))

    assert result.runtime.termination_reason == "responded"
    assert target_id in {c.object_id for c in result.recommendation.cards}
    card = next(c for c in result.recommendation.cards if c.object_id == target_id)
    assert card.match_reason in {"vector_semantic_match", "hybrid_keyword_vector"}


def test_run_turn_with_vector_index_historical_cutoff_stays_keyword(tmp_path):
    """A replayed turn (cutoff in the past) must not see vector recall.

    The target fact is learned AFTER the replayed turn's cutoff, so the
    wired vector index must stay out — the recommendation is exactly the
    keyword-only one. This is the as_of safeguard; the wiring must not
    bypass it.
    """
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    target_id = _seed_target(store)  # learned_at == NOW
    vec = WorldVectorIndex(
        tmp_path / "vectors.db",
        store=store,
        provider=StubProvider(
            {
                TARGET_TEXT: [1.0, 0.0, 0.0, 0.0],
                PARAPHRASE_QUERY: [1.0, 0.0, 0.0, 0.0],
            }
        ),
    )
    assert vec.rebuild() == 1
    assert store.has_revisions_learned_after(NOW - timedelta(days=1)) is True

    runtime = FusedTurnRuntime(
        store=store, index=index, vector_index=vec, model_handler=_model
    )
    # Replayed turn: occurred a day before the fact was learned.
    result = _query_turn(runtime, session_id="s2", at=NOW - timedelta(days=1))

    assert result.runtime.termination_reason == "responded"
    assert target_id not in {c.object_id for c in result.recommendation.cards}
    assert all(
        c.match_reason == "current_topic_index_overlap"
        for c in result.recommendation.cards
    )


def test_run_turn_with_broken_vector_index_falls_back(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    index = WorldSearchIndex(store.db_path, store=store)
    index.rebuild()
    target_id = _seed_target(store)
    vec = WorldVectorIndex(tmp_path / "vectors.db", store=store, provider=BrokenProvider())

    runtime = FusedTurnRuntime(
        store=store, index=index, vector_index=vec, model_handler=_model
    )
    result = _query_turn(runtime, session_id="s2", at=NOW + timedelta(hours=1))

    assert result.runtime.termination_reason == "responded"
    assert target_id not in {c.object_id for c in result.recommendation.cards}


# ---------------------------------------------------------------------------
# HeadlessCore wiring
# ---------------------------------------------------------------------------


def test_headless_defaults_to_vector_enabled(tmp_path):
    """The Step-1 go-live default: hybrid recall is on unless disabled.

    The flag is left at its default (never passed): with a usable model
    cache the core must build the vector index and a paraphrase turn
    must surface the vector-only target. Skipped when the model cannot
    be loaded, so a clean checkout without the model cache still
    passes the suite.
    """
    from aios_core.headless.core import HeadlessConfig, HeadlessCore
    from aios_core.query.vector_index import FastEmbedProvider

    cache_dir = Path.home() / "workspace" / "aios_step1_models_fastembed_cache"
    kwargs = {"cache_dir": str(cache_dir)} if cache_dir.is_dir() else {}
    try:
        provider = FastEmbedProvider(**kwargs)
        provider.embed(["probe"])
    except Exception as exc:  # model download / cache unavailable
        pytest.skip(f"embedding model unavailable: {exc}")

    # The default itself (the switch under test): on unless disabled.
    assert (
        HeadlessConfig(world_path=tmp_path / "world.sqlite").vector_index_enabled
        is True
    )

    core = HeadlessCore(
        config=HeadlessConfig(
            world_path=tmp_path / "world.sqlite",
            vector_cache_dir=cache_dir if cache_dir.is_dir() else None,
        ),
        model_handler=_model,
    )
    with core.start():
        assert core.vector_index is not None
        assert core.runtime is not None
        assert core.runtime.vector_index is core.vector_index
        status = core.status()
        assert status["vector_index_enabled"] is True

        store = core.store
        assert store is not None
        target_id = _commit_observation(store, TARGET_TEXT, at=NOW)
        assert not (tokens_for(PARAPHRASE_QUERY) & tokens_for(TARGET_TEXT))

        result = core.submit_user_turn(
            session_id="s2",
            turn_index=1,
            user_input=PARAPHRASE_QUERY,
            occurred_at=NOW + timedelta(hours=1),
        )
        assert target_id in {c.object_id for c in result.recommendation.cards}
        card = next(
            c for c in result.recommendation.cards if c.object_id == target_id
        )
        assert card.match_reason in {"vector_semantic_match", "hybrid_keyword_vector"}


def test_headless_vector_build_failure_degrades_to_keyword_only(tmp_path):
    """An unbuildable sidecar path must not fail startup."""
    from aios_core.headless.core import HeadlessConfig, HeadlessCore

    core = HeadlessCore(
        config=HeadlessConfig(
            world_path=tmp_path / "world.sqlite",
            vector_index_enabled=True,
            # Parent dir does not exist: the sidecar SQLite open fails.
            vector_index_path=tmp_path / "no_such_dir" / "vectors.db",
        ),
        model_handler=_model,
    )
    with core.start():
        assert core.vector_index is None
        assert core.runtime is not None
        assert core.runtime.vector_index is None
        assert core.status()["vector_index_enabled"] is False


def test_headless_vector_enabled_uses_hybrid_when_model_available(tmp_path):
    """End-to-end through the production entry point (real embedding model).

    Skipped when the model cannot be loaded, so a clean checkout without
    the model cache still passes the suite.
    """
    from aios_core.headless.core import HeadlessConfig, HeadlessCore
    from aios_core.query.vector_index import FastEmbedProvider

    cache_dir = Path.home() / "workspace" / "aios_step1_models_fastembed_cache"
    kwargs = {"cache_dir": str(cache_dir)} if cache_dir.is_dir() else {}
    try:
        provider = FastEmbedProvider(**kwargs)
        provider.embed(["probe"])
    except Exception as exc:  # model download / cache unavailable
        pytest.skip(f"embedding model unavailable: {exc}")

    config = HeadlessConfig(
        world_path=tmp_path / "world.sqlite",
        vector_index_enabled=True,
        vector_cache_dir=cache_dir if cache_dir.is_dir() else None,
    )
    core = HeadlessCore(config=config, model_handler=_model)
    with core.start():
        assert core.vector_index is not None
        assert core.runtime is not None
        assert core.runtime.vector_index is core.vector_index
        status = core.status()
        assert status["vector_index_enabled"] is True

        store = core.store
        assert store is not None
        target_id = _commit_observation(store, TARGET_TEXT, at=NOW)
        assert not (tokens_for(PARAPHRASE_QUERY) & tokens_for(TARGET_TEXT))

        result = core.submit_user_turn(
            session_id="s2",
            turn_index=1,
            user_input=PARAPHRASE_QUERY,
            occurred_at=NOW + timedelta(hours=1),
        )
        assert target_id in {c.object_id for c in result.recommendation.cards}
        card = next(
            c for c in result.recommendation.cards if c.object_id == target_id
        )
        assert card.match_reason in {"vector_semantic_match", "hybrid_keyword_vector"}
