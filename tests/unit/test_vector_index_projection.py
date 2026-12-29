"""Isolated regression tests for the rebuildable semantic vector sidecar.

These tests intentionally stub the keyword-text extractor boundary. They exercise
WorldVectorIndex persistence, subject scoping, revision replacement, tombstones,
and model binding without importing the separately governed query.search module.
All embeddings and world rows are synthetic; no model download or network is used.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest


def _load_vector_index_module():
    """Load vector_index with a synthetic search.index_texts_for boundary."""
    search_stub = types.ModuleType("aios_core.query.search")

    def index_texts_for(payload: dict[str, Any], object_type: str) -> list[str]:
        value = payload.get("text")
        if isinstance(value, str) and value.strip():
            return [value]
        return []

    search_stub.index_texts_for = index_texts_for  # type: ignore[attr-defined]
    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "aios_core"
        / "query"
        / "vector_index.py"
    )
    spec = importlib.util.spec_from_file_location(
        "_aios_vector_index_isolated_test_module", source
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"aios_core.query.search": search_stub}):
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)
    return module


class _SyntheticStore:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = list(rows or [])

    def current_world_revision(self) -> int:
        return max((int(row["world_revision"]) for row in self.rows), default=0)

    def revisions_after(
        self,
        world_revision: int,
        *,
        limit: int,
        complete_commits: bool,
    ) -> list[dict[str, Any]]:
        assert complete_commits is True
        pending = [
            row for row in self.rows
            if int(row["world_revision"]) > world_revision
        ]
        return pending[:limit]


class _SyntheticProvider:
    model_id = "synthetic-vector-model-v1"
    dim = 3

    def __init__(self, vectors: dict[str, list[float]], *, model_id: str | None = None):
        self.vectors = vectors
        if model_id is not None:
            self.model_id = model_id

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(self.vectors[text]) for text in texts]


def _world_row(
    world_revision: int,
    object_id: str,
    revision: int,
    subject_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "world_revision": world_revision,
        "object_id": object_id,
        "revision": revision,
        "subject_id": subject_id,
        "object_type": "CLAIM",
        "payload_json": json.dumps(payload, sort_keys=True),
    }


@pytest.fixture
def vector_module():
    return _load_vector_index_module()


def test_subject_is_filtered_before_vector_top_k(tmp_path: Path, vector_module) -> None:
    """A stronger cross-subject match must not crowd out the active subject."""
    store = _SyntheticStore([
        _world_row(1, "claim:other-best", 1, "subject-B", {"text": "other-best"}),
        _world_row(2, "claim:mine-best", 1, "subject-A", {"text": "mine-best"}),
        _world_row(3, "claim:mine-next", 1, "subject-A", {"text": "mine-next"}),
    ])
    provider = _SyntheticProvider({
        "query": [1.0, 0.0, 0.0],
        "other-best": [1.0, 0.0, 0.0],
        "mine-best": [0.8, 0.6, 0.0],
        "mine-next": [0.6, 0.8, 0.0],
    })
    index = vector_module.WorldVectorIndex(
        tmp_path / "world.sqlite.vector", store=store, provider=provider
    )

    hits = index.search("query", subject="subject-A", top_k=1)

    assert [hit.object_id for hit in hits] == ["claim:mine-best"]
    assert hits[0].revision == 1
    assert hits[0].cosine == pytest.approx(0.8)


def test_revision_replacement_and_tombstone_remove_old_vectors(
    tmp_path: Path, vector_module
) -> None:
    """Only the latest revision remains, and a pruned object leaves no vector."""
    store = _SyntheticStore([
        _world_row(1, "claim:mutable", 1, "subject-A", {"text": "old-text"}),
    ])
    provider = _SyntheticProvider({
        "old-text": [1.0, 0.0, 0.0],
        "new-text": [0.0, 1.0, 0.0],
        "query-old": [1.0, 0.0, 0.0],
        "query-new": [0.0, 1.0, 0.0],
    })
    db_path = tmp_path / "world.sqlite.vector"
    index = vector_module.WorldVectorIndex(db_path, store=store, provider=provider)

    assert index.catch_up() == 1
    assert [hit.object_id for hit in index.search("query-old")] == ["claim:mutable"]

    store.rows.append(
        _world_row(2, "claim:mutable", 2, "subject-A", {"text": "new-text"})
    )
    assert index.catch_up() == 1
    new_hits = index.search("query-new")
    assert [(hit.object_id, hit.revision) for hit in new_hits] == [
        ("claim:mutable", 2)
    ]
    with index._connect() as conn:
        revisions = conn.execute(
            "SELECT revision FROM vector_docs WHERE object_id=?",
            ("claim:mutable",),
        ).fetchall()
    assert [int(row["revision"]) for row in revisions] == [2]

    store.rows.append(
        _world_row(3, "claim:mutable", 3, "subject-A", {"pruned": True})
    )
    assert index.catch_up() == 1
    assert index.search("query-new") == []
    with index._connect() as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM vector_docs WHERE object_id=?",
            ("claim:mutable",),
        ).fetchone()
    assert int(remaining["n"]) == 0


def test_provider_model_change_requires_rebuild(tmp_path: Path, vector_module) -> None:
    """A same-dimension model swap must not silently reuse old embeddings."""
    store = _SyntheticStore([
        _world_row(1, "claim:model-bound", 1, "subject-A", {"text": "document"}),
    ])
    db_path = tmp_path / "world.sqlite.vector"
    original = _SyntheticProvider({
        "query": [1.0, 0.0, 0.0],
        "document": [1.0, 0.0, 0.0],
    })
    vector_module.WorldVectorIndex(db_path, store=store, provider=original).catch_up()

    replacement = _SyntheticProvider(
        {"query": [1.0, 0.0, 0.0], "document": [1.0, 0.0, 0.0]},
        model_id="synthetic-vector-model-v2",
    )
    index = vector_module.WorldVectorIndex(db_path, store=store, provider=replacement)

    with pytest.raises(RuntimeError, match="call rebuild"):
        index.search("query")


def test_vector_sidecar_loss_rebuilds_from_world_without_mutating_authority(tmp_path: Path, vector_module) -> None:
    """A deleted derived sidecar can be rebuilt without writing authoritative World state."""
    world_rows = [
        _world_row(1, "claim:rebuild-a", 1, "subject-A", {"text": "rebuild-a"}),
        _world_row(2, "claim:rebuild-b", 1, "subject-B", {"text": "rebuild-b"}),
        _world_row(3, "claim:rebuild-c", 1, "subject-A", {"text": "rebuild-c"}),
    ]
    store = _SyntheticStore(world_rows)
    provider = _SyntheticProvider({
        "query": [1.0, 0.0, 0.0],
        "rebuild-a": [0.8, 0.6, 0.0],
        "rebuild-b": [1.0, 0.0, 0.0],
        "rebuild-c": [0.6, 0.8, 0.0],
    })
    world_snapshot = json.loads(json.dumps(store.rows, sort_keys=True))
    world_revision_before = store.current_world_revision()
    sidecar_path = tmp_path / "authoritative-world.sqlite.vector"

    original = vector_module.WorldVectorIndex(
        sidecar_path,
        store=store,
        provider=provider,
    )
    assert original.rebuild() == len(world_rows)
    original_hits = original.search(
        "query",
        subject="subject-A",
        top_k=10,
        min_cosine=0.1,
    )
    original_signature = [
        (hit.object_id, hit.revision, hit.cosine)
        for hit in original_hits
    ]
    assert [item[0] for item in original_signature] == [
        "claim:rebuild-a",
        "claim:rebuild-c",
    ]
    assert sidecar_path.exists()

    # Simulate complete loss of the derived projection file. Do not touch the
    # authoritative synthetic World store or its commit/revision history.
    sidecar_path.unlink()
    assert not sidecar_path.exists()

    recovered = vector_module.WorldVectorIndex(
        sidecar_path,
        store=store,
        provider=provider,
    )
    assert recovered.watermark() == 0
    assert recovered.rebuild() == len(world_rows)
    recovered_signature = [
        (hit.object_id, hit.revision, hit.cosine)
        for hit in recovered.search(
            "query",
            subject="subject-A",
            top_k=10,
            min_cosine=0.1,
        )
    ]

    assert recovered_signature == original_signature
    assert recovered.lag() == 0
    assert store.current_world_revision() == world_revision_before
    assert store.rows == world_snapshot
