"""Legacy vector sidecar subject-backfill regression (synthetic/local only)."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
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
        / "src" / "aios_core" / "query" / "vector_index.py"
    )
    spec = importlib.util.spec_from_file_location(
        "_aios_vector_index_legacy_backfill_test_module", source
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

    def revisions_after(self, world_revision: int, *, limit: int, complete_commits: bool):
        assert complete_commits is True
        return [
            row for row in self.rows
            if int(row["world_revision"]) > world_revision
        ][:limit]


class _SyntheticProvider:
    model_id = "synthetic-legacy-backfill-v1"
    dim = 3

    def __init__(self) -> None:
        self.vectors = {
            "query": [1.0, 0.0, 0.0],
            "owner-a": [0.8, 0.6, 0.0],
            "owner-b": [1.0, 0.0, 0.0],
        }

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(self.vectors[text]) for text in texts]


def _row(world_revision: int, object_id: str, subject_id: str, text: str):
    return {
        "world_revision": world_revision,
        "object_id": object_id,
        "revision": 1,
        "subject_id": subject_id,
        "object_type": "CLAIM",
        "payload_json": json.dumps({"text": text}, sort_keys=True),
    }


@pytest.fixture
def vector_module():
    return _load_vector_index_module()


def test_subject_search_rebuilds_legacy_sidecar_without_owner_metadata(
    tmp_path: Path, vector_module
) -> None:
    """Legacy unscoped rows are discarded before any subject-filtered recall."""
    db_path = tmp_path / "legacy-world.sqlite.vector"
    provider = _SyntheticProvider()
    store = _SyntheticStore([
        _row(1, "claim:owner-a", "subject-A", "owner-a"),
        _row(2, "claim:owner-b", "subject-B", "owner-b"),
    ])
    authoritative_snapshot = json.loads(json.dumps(store.rows, sort_keys=True))

    # The legacy schema predates subject_id and contains an unscoped stale row.
    import struct
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE vector_docs(
                object_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                model_id TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vector BLOB NOT NULL,
                text_sha256 TEXT NOT NULL,
                PRIMARY KEY(object_id, revision)
            );
            CREATE TABLE vector_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        conn.execute(
            "INSERT INTO vector_docs VALUES(?, ?, ?, ?, ?, ?)",
            (
                "claim:legacy-unscoped", 1, provider.model_id, 3,
                struct.pack("<fff", 1.0, 0.0, 0.0), "legacy",
            ),
        )
        conn.executemany(
            "INSERT INTO vector_meta(key, value) VALUES(?, ?)",
            [("vector_watermark_world_revision", "99"),
             ("vector_model_id", provider.model_id),
             ("vector_dim", "3")],
        )

    index = vector_module.WorldVectorIndex(db_path, store=store, provider=provider)
    hits = index.search("query", subject="subject-A", top_k=10, min_cosine=0.1)

    assert [(hit.object_id, hit.revision) for hit in hits] == [
        ("claim:owner-a", 1)
    ]
    with index._connect() as conn:
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(vector_docs)").fetchall()
        }
        assert "subject_id" in columns
        rows = conn.execute(
            "SELECT object_id, subject_id FROM vector_docs ORDER BY object_id"
        ).fetchall()
        marker = conn.execute(
            "SELECT value FROM vector_meta WHERE key=?",
            ("subject_filter_backfill_required",),
        ).fetchone()
    assert [(str(row["object_id"]), str(row["subject_id"])) for row in rows] == [
        ("claim:owner-a", "subject-A"),
        ("claim:owner-b", "subject-B"),
    ]
    assert marker is None
    assert index.watermark() == store.current_world_revision() == 2
    assert store.rows == authoritative_snapshot
