"""Step-1 hybrid recall: rebuildable semantic vector index (plan §5 step 1).

Authorization provenance: PM-SEARCH-LIST-FIELDS-INDEX-001.

Governance notes — same discipline as ``WorldSearchIndex`` (``search.py``):
------------------------------------------------------------------------
* The vector index is a **derived projection**, never truth. It is rebuilt
  from the SQLite world through the store's public ``revisions_after``
  replay surface. Drop it and it rebuilds; it never writes back to the
  world, and it never touches storage / writeback / revision / constitution.
* It indexes exactly the same whitelisted text as the keyword index
  (``search.index_texts_for``), so both indexes always agree on what text
  a revision contributes.
* The keyword path stays the fallback: ``WorldSearchIndex.hybrid_recall``
  with no vector index — or with a failed/unavailable one — behaves
  exactly like ``recall_candidates``.
* Embeddings are deterministic for a fixed provider ``model_id``. A
  ``model_id`` change invalidates the index: ``catch_up`` refuses and
  ``rebuild`` is required (vectors from another model must never be
  silently mixed in).

Storage: a sidecar SQLite file next to the keyword index database
(e.g. ``<keyword-db>.vector``). One row per object holds the *latest*
indexed revision only; older revisions are deleted on insert, and a
tombstone (``pruned`` payload) deletes the object's vector outright.
Query-time verification (latest revision, payload visibility, filters)
still happens in ``hybrid_recall`` — the vector index itself only
proposes candidates, exactly like the keyword postings table.

Scale note: ``search`` is a brute-force cosine scan (chunked, numpy).
That is deliberate for step 1: the world is thousands of objects, and a
scan keeps ranking exactly reproducible. Past ~100k vectors an
approximate index should replace the scan — that is future work, not
step 1.

Dependencies (optional): ``pip install -e ".[vector]"`` pulls
``fastembed`` (local ONNX embeddings, no API key, no network at query
time) and ``numpy``. Both are imported lazily, so the keyword-only
path keeps working without them.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import sqlite3
import math
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence

from aios_core.query.search import index_texts_for

_WATERMARK_KEY = "vector_watermark_world_revision"
_MODEL_ID_KEY = "vector_model_id"
_DIM_KEY = "vector_dim"
_CATCHUP_MAX_ROWS = 50_000
_EMBED_BATCH = 32
_SCAN_CHUNK = 5_000


class EmbeddingProvider(Protocol):
    """Minimal embedding surface a vector index needs.

    ``embed`` must be deterministic for a fixed ``model_id``: the same
    text always yields the same vector, so a rebuild reproduces the
    index bit-for-bit. Returned vectors need not be normalized; the
    index normalizes them before storage.
    """

    model_id: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FastEmbedProvider:
    """Local ONNX embeddings via fastembed (no API key, no network at query time).

    Default model ``BAAI/bge-small-zh-v1.5`` (24M params, 512-dim,
    Chinese-first retrieval model). Rationale over the alternatives:
    ``all-MiniLM-L6-v2`` is English-focused and measurably worse on
    Chinese paraphrase; the SiliconFlow BGE API needs an API key plus a
    network round-trip per query and makes the index unreproducible
    offline; ``sentence-transformers`` + torch pulls an ~800MB torch
    install for the same vectors fastembed serves from a 91MB ONNX file.
    """

    DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"

    def __init__(self, model_name: str = DEFAULT_MODEL, *, cache_dir: str | Path | None = None) -> None:
        self.model_id = model_name
        self._cache_dir = str(cache_dir) if cache_dir is not None else None
        self._model: Any = None
        self._dim: int | None = None

    @property
    def dim(self) -> int:
        if self._dim is None:
            # One probe embed resolves the dimension for any model id.
            self._dim = len(self.embed(["AIOS"])[0])
        return self._dim

    def _ensure_model(self) -> Any:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:  # pragma: no cover - missing optional dep
                raise RuntimeError(
                    "fastembed is not installed; install the vector extra: "
                    "pip install -e '.[vector]'"
                ) from exc
            kwargs: dict[str, Any] = {}
            if self._cache_dir is not None:
                kwargs["cache_dir"] = self._cache_dir
            self._model = TextEmbedding(self.model_id, **kwargs)
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        model = self._ensure_model()
        return [list(map(float, vec)) for vec in model.embed(list(texts))]


@dataclass(frozen=True)
class VectorHit:
    object_id: str
    revision: int
    cosine: float


class WorldVectorIndex:
    """Rebuildable semantic vector projection over one AIOS world database."""

    def __init__(self, db_path: str | Path, *, store: Any, provider: EmbeddingProvider) -> None:
        self.db_path = str(db_path)
        self._store = store
        self.provider = provider
        self._ensure_schema()

    # ---------------- schema / lifecycle ----------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vector_docs(
                    object_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    subject_id TEXT NOT NULL DEFAULT '',
                    model_id TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vector BLOB NOT NULL,
                    text_sha256 TEXT NOT NULL,
                    PRIMARY KEY(object_id, revision)
                );
                CREATE TABLE IF NOT EXISTS vector_meta(
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(vector_docs)").fetchall()
            }
            if "subject_id" not in columns:
                # Legacy vector caches have no subject metadata. Mark them
                # for a one-time rebuild from authoritative World revisions.
                conn.execute(
                    "ALTER TABLE vector_docs ADD COLUMN subject_id TEXT NOT NULL DEFAULT ''"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO vector_meta(key, value) VALUES(?, ?)",
                    ("subject_filter_backfill_required", "1"),
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_vector_docs_subject "
                "ON vector_docs(subject_id)"
            )

    def drop_projection(self) -> None:
        """Vector index is droppable (projection, not truth): drop + rebuild."""
        with self._connect() as conn:
            conn.executescript(
                """
                DROP TABLE IF EXISTS vector_docs;
                DROP TABLE IF EXISTS vector_meta;
                """
            )
        self._ensure_schema()

    # ---------------- watermarks ----------------

    def watermark(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM vector_meta WHERE key=?", (_WATERMARK_KEY,)
            ).fetchone()
        return int(row["value"]) if row else 0

    def lag(self) -> int:
        return max(0, int(self._store.current_world_revision()) - self.watermark())

    # ---------------- incremental build ----------------

    def catch_up(self, *, max_rows: int = _CATCHUP_MAX_ROWS) -> int:
        """Apply commit-order deltas. Returns number of rows indexed.

        Two phases: (1) snapshot the delta rows and compute their texts
        (short transaction, no model calls); (2) embed in batches;
        (3) write vectors + advance the watermark (short transaction).
        The watermark only ever moves forward, and writes are idempotent
        (same revision + same provider => same vector bytes), so a
        concurrent catch_up cannot corrupt the index.
        """

        if type(max_rows) is not int or max_rows < 1:
            raise ValueError("max_rows must be a positive integer")

        # Phase 1: snapshot deltas + model binding check.
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "SELECT value FROM vector_meta WHERE key=?", (_WATERMARK_KEY,)
            ).fetchone()
            start = int(cursor["value"]) if cursor else 0
            bound_model = conn.execute(
                "SELECT value FROM vector_meta WHERE key=?", (_MODEL_ID_KEY,)
            ).fetchone()
            bound_dim = conn.execute(
                "SELECT value FROM vector_meta WHERE key=?", (_DIM_KEY,)
            ).fetchone()
            conn.commit()
        if bound_model is not None and str(bound_model["value"]) != self.provider.model_id:
            raise RuntimeError(
                f"vector index was built with model {bound_model['value']!r}, "
                f"provider is {self.provider.model_id!r}; call rebuild() to re-index"
            )
        if bound_dim is not None and int(bound_dim["value"]) != int(self.provider.dim):
            raise RuntimeError(
                f"vector index was built with dimension {bound_dim['value']!r}, "
                f"provider dimension is {self.provider.dim!r}; call rebuild() to re-index"
            )
        if (bound_model is None) != (bound_dim is None):
            raise RuntimeError(
                "vector index model metadata is incomplete; call rebuild() to re-index"
            )

        rows = self._store.revisions_after(start, limit=max_rows, complete_commits=True)
        if not rows:
            return 0
        cut = int(rows[-1]["world_revision"])

        work: list[tuple[str, int, str, str, str, bool]] = []
        # oid, rev, subject_id, text, sha, pruned
        for row in rows:
            object_id = str(row["object_id"])
            revision = int(row["revision"])
            subject_id = str(row["subject_id"])
            object_type = str(row["object_type"])
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                continue  # damaged row: skip, leave to watermark audit
            if not isinstance(payload, dict):
                continue
            if bool(payload.get("pruned")):
                work.append((object_id, revision, subject_id, "", "", True))
                continue
            texts = index_texts_for(payload, object_type)
            if not texts:
                work.append((object_id, revision, subject_id, "", "", False))
                continue
            haystack = "\n".join(texts)
            work.append(
                (
                    object_id,
                    revision,
                    subject_id,
                    haystack,
                    hashlib.sha256(haystack.encode("utf-8")).hexdigest(),
                    False,
                )
            )

        # Phase 2: embed (no locks held).
        to_embed = [
            (oid, rev, text)
            for oid, rev, _subject, text, _sha, pruned in work
            if text and not pruned
        ]
        vectors: dict[tuple[str, int], bytes] = {}
        if to_embed:
            for offset in range(0, len(to_embed), _EMBED_BATCH):
                batch = to_embed[offset : offset + _EMBED_BATCH]
                raw = self.provider.embed([text for _oid, _rev, text in batch])
                if len(raw) != len(batch):
                    raise RuntimeError("embedding provider returned wrong batch size")
                for (oid, rev, _text), vector in zip(batch, raw):
                    values = [float(value) for value in vector]
                    if len(values) != int(self.provider.dim):
                        raise RuntimeError("embedding provider returned wrong vector dimension")
                    if any(not math.isfinite(value) for value in values):
                        raise RuntimeError(
                            "embedding provider returned non-finite vector values"
                        )
                    norm = math.hypot(*values)
                    if not math.isfinite(norm):
                        raise RuntimeError("embedding provider returned an invalid vector norm")
                    if norm == 0.0:
                        # A zero document embedding cannot contribute semantic recall.
                        # Omit it rather than materializing a useless zero vector row.
                        continue
                    values = [value / norm for value in values]
                    vectors[(oid, rev)] = struct.pack("<" + "f" * len(values), *values)

        # Phase 3: publish only if the snapshot watermark is still current.
        # Another catch_up may have published newer revisions while this worker
        # was embedding outside the lock. Publishing this stale batch would
        # re-introduce old object revisions alongside the newer vectors and let
        # stale candidates crowd the semantic Top-K before World verification.
        retry_after_snapshot = False
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "SELECT value FROM vector_meta WHERE key=?", (_WATERMARK_KEY,)
            ).fetchone()
            current_wm = int(cursor["value"]) if cursor else 0
            if current_wm != start:
                conn.rollback()
                retry_after_snapshot = True
            else:
                bound_model = conn.execute(
                    "SELECT value FROM vector_meta WHERE key=?", (_MODEL_ID_KEY,)
                ).fetchone()
                bound_dim = conn.execute(
                    "SELECT value FROM vector_meta WHERE key=?", (_DIM_KEY,)
                ).fetchone()
                if bound_model is not None and str(bound_model["value"]) != self.provider.model_id:
                    conn.rollback()
                    raise RuntimeError(
                        f"vector index was built with model {bound_model['value']!r}, "
                        f"provider is {self.provider.model_id!r}; call rebuild() to re-index"
                    )
                if bound_dim is not None and int(bound_dim["value"]) != int(self.provider.dim):
                    conn.rollback()
                    raise RuntimeError(
                        f"vector index was built with dimension {bound_dim['value']!r}, "
                        f"provider dimension is {self.provider.dim!r}; call rebuild() to re-index"
                    )
                if (bound_model is None) != (bound_dim is None):
                    conn.rollback()
                    raise RuntimeError(
                        "vector index model metadata is incomplete; call rebuild() to re-index"
                    )
                if bound_model is None:
                    conn.execute(
                        "INSERT INTO vector_meta(key, value) VALUES(?, ?)",
                        (_MODEL_ID_KEY, self.provider.model_id),
                    )
                    conn.execute(
                        "INSERT INTO vector_meta(key, value) VALUES(?, ?)",
                        (_DIM_KEY, str(self.provider.dim)),
                    )
                for oid, rev, subject_id, _text, sha, pruned in work:
                    conn.execute(
                        "DELETE FROM vector_docs WHERE object_id=? AND revision<?",
                        (oid, rev),
                    )
                    if pruned:
                        conn.execute("DELETE FROM vector_docs WHERE object_id=?", (oid,))
                        continue
                    vec = vectors.get((oid, rev))
                    if vec is None:
                        continue
                    conn.execute(
                        """INSERT OR REPLACE INTO vector_docs
                           (object_id, revision, subject_id, model_id, dim, vector, text_sha256)
                           VALUES(?,?,?,?,?,?,?)""",
                        (
                            oid,
                            rev,
                            subject_id,
                            self.provider.model_id,
                            self.provider.dim,
                            vec,
                            sha,
                        ),
                    )
                if cut > current_wm:
                    conn.execute(
                        "INSERT OR REPLACE INTO vector_meta(key, value) VALUES(?, ?)",
                        (_WATERMARK_KEY, str(cut)),
                    )
                conn.commit()
        if retry_after_snapshot:
            # Discard the stale calculation and take a fresh snapshot from the
            # winning watermark. The retry is bounded by actual concurrent
            # publishers: each retry observes an already committed watermark.
            return self.catch_up(max_rows=max_rows)
        return len(rows)

    def rebuild(self) -> int:
        self.drop_projection()
        applied = 0
        while True:
            n = self.catch_up()
            applied += n
            if n == 0:
                return applied

    # ---------------- query ----------------

    def search(
        self,
        query_text: str,
        *,
        top_k: int = 20,
        min_cosine: float = 0.0,
        subject: str | None = None,
    ) -> list[VectorHit]:
        """Brute-force cosine search over stored vectors (current view only).

        Returns raw candidates — no world verification here. Callers
        (``hybrid_recall``) verify latest revision, payload visibility
        and filters before presenting hits, exactly like the keyword path.

        Rows with cosine <= ``min_cosine`` are not hits: with a small
        index an unbounded top-k scan would otherwise return every object
        (even orthogonal ones) as a "match". The default 0.0 only excludes
        orthogonal/negative rows; ranking above the threshold is what
        separates related from unrelated (BGE's baseline cosine for
        unrelated pairs is ~0.35-0.45, so callers that need a stricter
        bar should pass an explicit ``min_cosine``).
        """

        query = query_text.strip()
        if not query:
            raise ValueError("search requires non-blank query_text")
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")

        if subject is not None:
            with self._connect() as conn:
                pending = conn.execute(
                    "SELECT value FROM vector_meta WHERE key=?",
                    ("subject_filter_backfill_required",),
                ).fetchone()
            if pending is not None and str(pending["value"]) == "1":
                # Rebuild legacy rows from the authoritative World revisions.
                self.rebuild()

        # Always validate the sidecar's model binding, even when its watermark
        # is current. A same-dimension provider swap must never query vectors
        # produced by a different embedding model.
        self.catch_up()

        raw_query = self.provider.embed([query])
        if len(raw_query) != 1:
            raise RuntimeError("embedding provider returned wrong query batch size")
        qvec = [float(value) for value in raw_query[0]]
        expected_dim = int(self.provider.dim)
        if len(qvec) != expected_dim:
            raise RuntimeError("embedding provider returned wrong query dimension")
        if any(not math.isfinite(value) for value in qvec):
            raise RuntimeError("embedding provider returned non-finite query vector values")
        norm = math.hypot(*qvec)
        if not math.isfinite(norm):
            raise RuntimeError("embedding provider returned an invalid query vector norm")
        if norm == 0.0:
            return []
        qvec = [value / norm for value in qvec]

        scored: list[tuple[float, str, int]] = []
        with self._connect() as conn:
            sql = "SELECT object_id, revision, dim, vector FROM vector_docs"
            params: tuple[str, ...] = ()
            if subject is not None:
                # Filter before cosine ranking and Top-K truncation.
                sql += " WHERE subject_id=?"
                params = (subject,)
            cursor = conn.execute(sql, params)
            while True:
                chunk = cursor.fetchmany(_SCAN_CHUNK)
                if not chunk:
                    break
                for row in chunk:
                    if int(row["dim"]) != expected_dim:
                        continue
                    vector = struct.unpack(
                        "<" + "f" * expected_dim, bytes(row["vector"])
                    )
                    cosine = sum(left * right for left, right in zip(vector, qvec))
                    if cosine > min_cosine:
                        scored.append(
                            (float(cosine), str(row["object_id"]), int(row["revision"]))
                        )
        top = heapq.nlargest(top_k, scored, key=lambda item: (item[0], item[1]))
        return [VectorHit(object_id=oid, revision=rev, cosine=cos) for cos, oid, rev in top]
