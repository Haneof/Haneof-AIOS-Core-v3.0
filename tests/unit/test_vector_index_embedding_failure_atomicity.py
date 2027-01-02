"""M6 regression: a failed embedding batch must not partially publish sidecar state.

This is a fully synthetic unit test. It loads vector_index behind a stub text
extractor and uses a deterministic local provider; it never downloads a model
or calls an external embedding service.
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
    search_stub = types.ModuleType("aios_core.query.search")

    def index_texts_for(payload: dict[str, Any], object_type: str) -> list[str]:
        value = payload.get("text")
        return [value] if isinstance(value, str) and value.strip() else []

    search_stub.index_texts_for = index_texts_for  # type: ignore[attr-defined]
    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "aios_core"
        / "query"
        / "vector_index.py"
    )
    spec = importlib.util.spec_from_file_location(
        "_aios_vector_index_failure_atomicity_test_module", source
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
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = list(rows)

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


class _BatchFaultProvider:
    model_id = "synthetic-m6-atomicity-v1"
    dim = 3

    def __init__(self) -> None:
        self.fail_second_batch = True
        self.batch_sizes: list[int] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.batch_sizes.append(len(texts))
        if self.fail_second_batch and len(self.batch_sizes) == 2:
            return [[1.0, 0.0] for _ in texts]
        return [[1.0, 0.0, 0.0] for _ in texts]


def _world_row(world_revision: int) -> dict[str, Any]:
    text = f"[SYNTHETIC] vector batch document {world_revision:02d}"
    return {
        "world_revision": world_revision,
        "object_id": f"claim:synthetic-{world_revision:02d}",
        "revision": 1,
        "subject_id": "synthetic-owner",
        "object_type": "CLAIM",
        "payload_json": json.dumps({"text": text}, sort_keys=True),
    }


def test_late_embedding_batch_failure_does_not_publish_partial_vectors_or_watermark(
    tmp_path: Path,
) -> None:
    module = _load_vector_index_module()
    rows = [_world_row(revision) for revision in range(1, 34)]
    store = _SyntheticStore(rows)
    provider = _BatchFaultProvider()
    index = module.WorldVectorIndex(
        tmp_path / "synthetic-world.sqlite.vector",
        store=store,
        provider=provider,
    )

    # The first 32-document batch embeds successfully. The second batch is
    # malformed, so phase 3 must not publish even the first batch's vectors.
    with pytest.raises(RuntimeError, match="wrong vector dimension"):
        index.catch_up(max_rows=100)

    assert provider.batch_sizes == [32, 1]
    assert index.watermark() == 0
    assert index.lag() == 33
    with index._connect() as conn:
        vector_count = conn.execute(
            "SELECT COUNT(*) AS n FROM vector_docs"
        ).fetchone()["n"]
        metadata = conn.execute(
            "SELECT key, value FROM vector_meta ORDER BY key"
        ).fetchall()
    assert int(vector_count) == 0
    assert [tuple(row) for row in metadata] == []

    # Repair only the synthetic provider and retry the exact same snapshot.
    # All 33 rows must be published together and the watermark moves once.
    provider.fail_second_batch = False
    assert index.catch_up(max_rows=100) == 33
    assert provider.batch_sizes == [32, 1, 32, 1]
    assert index.watermark() == 33
    assert index.lag() == 0
    with index._connect() as conn:
        vector_count = conn.execute(
            "SELECT COUNT(*) AS n FROM vector_docs"
        ).fetchone()["n"]
        watermark = conn.execute(
            "SELECT value FROM vector_meta WHERE key='vector_watermark_world_revision'"
        ).fetchone()
    assert int(vector_count) == 33
    assert int(watermark["value"]) == 33
