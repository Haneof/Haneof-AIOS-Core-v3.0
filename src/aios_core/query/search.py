"""M1-017/M1-018 预开工内核：世界检索的投影面（宪法第 89/36/95/96/27/86.4 条）。

治理声明
--------
本模块是 **M1 的预开工件**：M0-022R 签核、M1 Gate 开启之前，不得接入任何
运行路径（唤醒/会话/工作台）。它只依赖 `SQLiteWorldStore` 的公共读面
（``revisions_after`` / ``current_world_revision``），保持"唯一写入服务"
边界：索引是可重建投影，坏了删表重建，永不与真相争辩。

为什么自研倒排而第一版不用 FTS5
--------------------------------
本构建的 FTS5 `unicode61` 不做 CJK 分词、`trigram` 拒绝两个字符的查询
（"妈妈"这类双字中文词必然失配）。宪法第 89 条的入口是中文关键词共现，
因此 v1 直接实现设计书 §3.4-T2 的物理计划：

    posting-AND 交集 ∩ occurred 时间过滤 ∩ 实体消歧前置 ∩ 双视图截止

FTS5 仍是可替换适配器（第 18 条反教条）：对外只暴露 ``co_search``。

三条硬纪律
----------
1. **白名单抽取**：只索引契约文本字段，禁止把 payload 整包拷进索引（第 18 条
   反冗余；haystack 是检索辅助位，可整体重建）；
2. **消歧先于交集**（第 36 条）：别名解析出的实体编号参与匹配；歧义别名不
   自动二选一，标记 ``ambiguous`` 交还调用方；
3. **水位即诚实**（第 86.4 条）：任何返回都携带 ``lag``；strict 模式下落后
   直接 STALE_INDEX，禁止把旧索引装成新世界。
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

from aios_core.contracts.enums import ErrorCode
from aios_core.contracts.time import as_utc
from aios_core.storage.sqlite_store import StoreError

_WORD_RE = re.compile(r"[a-z0-9_]+")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ID_STRIP_RE = re.compile(r"[^a-z0-9]")

# 白名单：object_type -> 可索引文本字段（契约内声明，绝不整包拷贝）。
_TEXT_FIELDS: dict[str, tuple[str, ...]] = {
    "claim": ("content",),
    "observation": ("value",),
    "event": ("title", "interpretation"),
    "task": ("title", "next_step"),
    "action": ("action_type", "expected_outcome"),
    "outcome": ("outcome_state",),
    "operation_experience": ("problem_type", "result_summary"),
    "communication_experience": ("scenario", "style", "tone"),
    "cognitive_policy": ("policy_id", "scope", "reason", "evaluation_window"),
    "wake": ("rule_id", "dedupe_key"),
    "entity": ("canonical_name",),
    "relation": ("relation_type",),
    "goal": ("title", "description"),
    "dimension_definition": ("name", "description", "expected_value"),
    "dimension_derivation": ("derivation_description",),
    "summary": ("content",),
    "prediction": ("expected_change", "reasoning"),
    "reinterpretation": ("statement",),
    "life_chapter": ("chapter_title",),
    "narrative_segment": ("title", "description", "theme_tags"),
    "dimension_curve_point": ("anomaly_description",),
    "tool_proposal": ("capability_gap", "expected_benefit", "validation_plan", "use_cases", "current_limitations"),
}
_TIME_FIELDS: dict[str, tuple[str, ...]] = {
    "event": ("event_time",),
    "prediction": ("time_window",),
    "relation": ("valid_time",),
    "reinterpretation": ("valid_time",),
}
_EXCERPT_LIMIT = 200
_WATERMARK_KEY = "search_watermark_world_revision"
_CATCHUP_MAX_ROWS = 50_000



def derive_dimension(payload: dict, object_type: str) -> str:
    """Return an explicit projection dimension only.

    R5/R6 boundary: Search may project an already-declared dimension, but it
    must not infer a user semantic dimension from source_kind or natural-language
    keywords. If no explicit dimension is present, the projection remains
    unclassified and the cognitive runtime may interpret it later.
    """

    _ = object_type
    dim = payload.get("dimension")
    if isinstance(dim, str) and dim.strip():
        return dim.strip()

    dims = payload.get("dimensions")
    if isinstance(dims, list):
        for candidate in dims:
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()

    metadata = payload.get("metadata")
    if isinstance(metadata, dict):
        meta_dim = metadata.get("dimension")
        if isinstance(meta_dim, str) and meta_dim.strip():
            return meta_dim.strip()
        meta_dims = metadata.get("dimensions")
        if isinstance(meta_dims, list):
            for candidate in meta_dims:
                if isinstance(candidate, str) and candidate.strip():
                    return candidate.strip()

    return "dim_unclassified"

def tokens_for(text: str) -> set[str]:
    """ASCII 词元 + CJK 二元组（bi-gram）。

    双字中文词（"妈妈""生日"）在 bi-gram 下即完整词元；长句命中为"所有
    bigram 共现"的近似召回，由 ``co_search`` 的 haystack 子串复核保证精确。
    """

    lowered = text.lower()
    tokens = set(_WORD_RE.findall(lowered))
    for run in _CJK_RUN_RE.findall(lowered):
        if len(run) == 1:
            tokens.add(run)
        tokens.update(a + b for a, b in zip(run, run[1:]))
    return tokens


def index_texts_for(payload: dict, object_type: str) -> list[str]:
    """Return only contract-whitelisted searchable text for one World object.

    Shared by keyword and semantic projections. This is mechanical indexing,
    not a durable write or semantic interpretation; unknown fields are ignored.
    """
    texts: list[str] = []
    if object_type == "dimension_curve_point":
        # Numeric trajectories are first-class dimension memory. Project only
        # the declared dimension/value and a small, contract-owned rapport
        # metadata allowlist; never dump arbitrary metadata into search.
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        dimension = metadata.get("dimension")
        if isinstance(dimension, str) and dimension.strip():
            texts.append(dimension.strip())
        value = payload.get("value")
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        ):
            texts.append(f"value {float(value):.6g}")
        granularity = payload.get("granularity")
        if isinstance(granularity, str) and granularity.strip():
            texts.append(f"granularity {granularity.strip()}")
        for key in (
            "rapport_tier",
            "active_promises",
            "fulfilled_promises",
            "fulfilment_rate",
        ):
            selected = metadata.get(key)
            if isinstance(selected, str) and selected.strip():
                texts.append(f"{key} {selected.strip()}")
            elif (
                isinstance(selected, (int, float))
                and not isinstance(selected, bool)
                and math.isfinite(float(selected))
            ):
                texts.append(f"{key} {float(selected):.6g}")
    for name in _TEXT_FIELDS.get(object_type, ()):
        value = payload.get(name)
        if object_type == "observation" and name == "value":
            texts.extend(_iter_projection_scalar_texts(value))
        elif (
            isinstance(value, list)
            and (
                (object_type == "tool_proposal" and name in {"use_cases", "current_limitations"})
                or (object_type == "narrative_segment" and name == "theme_tags")
            )
        ):
            texts.extend(
                item.strip()
                for item in value
                if isinstance(item, str) and item.strip()
            )
        elif isinstance(value, str) and value.strip():
            texts.append(value.strip())
    if object_type == "dimension_definition":
        metadata = payload.get("metadata")
        if isinstance(metadata, dict):
            dimension_key = metadata.get("dimension_key")
            if isinstance(dimension_key, str) and dimension_key.strip():
                texts.append(dimension_key.strip())
    return texts


def normalize_alias(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _id_token(kind: str, object_id: str) -> str:
    return kind + _ID_STRIP_RE.sub("", object_id.lower())


def _iter_ref_ids(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        object_id = node.get("object_id")
        if isinstance(object_id, str) and "revision" in node:
            yield object_id
        for value in node.values():
            yield from _iter_ref_ids(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_ref_ids(item)


def _iter_projection_scalar_texts(node: Any) -> Iterator[str]:
    """Flatten JSON-like scalars for the rebuildable Observation search projection.

    This is mechanical projection only: mapping keys and scalar values become
    searchable text, with deterministic key ordering and original list ordering.
    It never rewrites the durable Observation and never infers semantic meaning.
    """

    if isinstance(node, str):
        text = node.strip()
        if text:
            yield text
        return
    if node is None:
        yield "null"
        return
    if isinstance(node, bool):
        yield "true" if node else "false"
        return
    if isinstance(node, (int, float)):
        try:
            yield json.dumps(node, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            return
        return
    if isinstance(node, dict):
        for key in sorted(node):
            if not isinstance(key, str):
                continue
            key_text = key.strip()
            if key_text:
                yield key_text
            yield from _iter_projection_scalar_texts(node[key])
        return
    if isinstance(node, list):
        for item in node:
            yield from _iter_projection_scalar_texts(item)


def _extent_us(payload: dict, object_type: str) -> tuple[int | None, int | None]:
    extent = None
    for name in _TIME_FIELDS.get(object_type, ()) + ("occurred",):
        candidate = payload.get(name)
        if isinstance(candidate, dict) and not candidate.get("unknown", False):
            extent = candidate
            break
    if extent is None:
        for fallback_key in ("learned_at", "recorded_at"):
            val = payload.get(fallback_key)
            if isinstance(val, str):
                try:
                    us = int(as_utc(datetime.fromisoformat(val), "extent").timestamp() * 1_000_000)
                    return us, us
                except (ValueError, TypeError):
                    pass
        return None, None

    def _us(value: Any) -> int | None:
        if not isinstance(value, str):
            return None
        try:
            return int(as_utc(datetime.fromisoformat(value), "extent").timestamp() * 1_000_000)
        except ValueError:
            return None

    return _us(extent.get("start")), _us(extent.get("end"))


@dataclass(frozen=True)
class SearchHit:
    object_id: str
    revision: int
    object_type: str
    subject_id: str
    score: int
    excerpt: str


@dataclass
class SearchPage:
    status: str  # "ok" | "stale_index"
    lag: int
    world_revision: int
    index_watermark: int
    hits: list[SearchHit] = field(default_factory=list)
    ambiguous_keywords: dict[str, list[str]] = field(default_factory=dict)



@dataclass(frozen=True)
class MindSearchHit:
    object_id: str
    revision: int
    object_type: str
    subject_id: str
    score: int
    dimension: str
    excerpt: str
    is_annotation: bool = False
    related_entity_ids: list[str] = field(default_factory=list)
    estimated_tokens: int = 0
    retrieval_source: str = "keyword"


@dataclass
class MindSearchPage:
    status: str  # "ok" | "stale_index"
    lag: int
    world_revision: int
    index_watermark: int
    hits: list[MindSearchHit] = field(default_factory=list)
    total_estimated_tokens: int = 0
    query_intent: str = ""


@dataclass(frozen=True)
class PromptCardCheck:
    """Store-backed verdict for one candidate memory card at prompt time."""

    ok: bool
    reason: str


class WorldSearchIndex:
    """Rebuildable projection index over one AIOS world database."""

    def __init__(self, db_path: str | Path, *, store: Any) -> None:
        self.db_path = str(db_path)
        self._store = store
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

    @staticmethod
    def _raise_index_read_failure(exc: sqlite3.Error, *, operation: str) -> None:
        """Do not turn an unavailable search projection into an empty memory result."""
        raise StoreError(
            ErrorCode.STORAGE_FAILURE,
            "search index read failed; retry recall from a rebuilt/current projection",
            context={
                "operation": operation,
                "reason": "search_index_read_failure",
            },
        ) from exc

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS search_postings(
                    token TEXT NOT NULL,
                    object_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    PRIMARY KEY(token, object_id, revision)
                );
                CREATE TABLE IF NOT EXISTS search_occurred(
                    object_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    subject_id TEXT NOT NULL,
                    object_type TEXT NOT NULL,
                    occurred_start_us INTEGER,
                    occurred_end_us INTEGER,
                    dimension TEXT DEFAULT '',
                    PRIMARY KEY(object_id, revision)
                );
                CREATE TABLE IF NOT EXISTS search_annotations(
                    annotation_id TEXT PRIMARY KEY,
                    target_object_id TEXT NOT NULL,
                    target_object_type TEXT NOT NULL,
                    reinterpretation_claim TEXT NOT NULL,
                    is_invalidating INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    dimension TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS search_doc(
                    object_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    haystack TEXT NOT NULL,
                    excerpt TEXT NOT NULL,
                    PRIMARY KEY(object_id, revision)
                );
                CREATE TABLE IF NOT EXISTS search_alias(
                    alias_norm TEXT NOT NULL,
                    entity_object_id TEXT NOT NULL,
                    PRIMARY KEY(alias_norm, entity_object_id)
                );
                CREATE TABLE IF NOT EXISTS search_tombstones(
                    object_id TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS search_meta(
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            try:
                conn.execute("ALTER TABLE search_occurred ADD COLUMN dimension TEXT DEFAULT ''")
            except sqlite3.OperationalError as exc:
                # Idempotent compatibility only: every other SQL failure (busy,
                # locked, malformed schema, unavailable DB) must abort indexing.
                if "duplicate column name" not in str(exc).lower():
                    raise

    def drop_projection(self) -> None:
        """索引可弃（第 86.4 条：投影坏了删掉重建，不许与真相谈判）。"""

        with self._connect() as conn:
            conn.executescript(
                """
                DROP TABLE IF EXISTS search_postings;
                DROP TABLE IF EXISTS search_occurred;
                DROP TABLE IF EXISTS search_doc;
                DROP TABLE IF EXISTS search_alias;
                DROP TABLE IF EXISTS search_tombstones;
                DROP TABLE IF EXISTS search_meta;
                DROP TABLE IF EXISTS search_annotations;
                """
            )
        self._ensure_schema()

    # ---------------- watermarks ----------------

    def watermark(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM search_meta WHERE key=?", (_WATERMARK_KEY,)
            ).fetchone()
        return int(row["value"]) if row else 0

    def lag(self) -> int:
        return max(0, int(self._store.current_world_revision()) - self.watermark())

    # ---------------- incremental build ----------------

    def catch_up(self, *, max_rows: int = _CATCHUP_MAX_ROWS) -> int:
        """Apply commit-order deltas. Returns number of rows indexed.

        Truncation is cut at a world-revision boundary so a partial batch can
        never leave a watermark that skips objects of one logical commit.
        """

        if type(max_rows) is not int or max_rows < 1:
            raise ValueError("max_rows must be a positive integer")
        # Serialize watermark read + publication, including concurrent catch_up
        # callers. A slower reader must never move the projection cursor backwards.
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "SELECT value FROM search_meta WHERE key=?", (_WATERMARK_KEY,)
            ).fetchone()
            start = int(cursor["value"]) if cursor else 0
            rows = self._store.revisions_after(
                start, limit=max_rows, complete_commits=True
            )
            if not rows:
                conn.commit()
                return 0
            cut = int(rows[-1]["world_revision"])
            for row in rows:
                self._index_row(conn, row)
            conn.execute(
                "INSERT OR REPLACE INTO search_meta(key, value) VALUES(?, ?)",
                (_WATERMARK_KEY, str(cut)),
            )
            self._catch_up_annotations(conn)
            conn.commit()
        return len(rows)

    def rebuild(self) -> int:
        self.drop_projection()
        applied = 0
        while True:
            n = self.catch_up()
            applied += n
            if n == 0:
                return applied

    def _index_row(self, conn: sqlite3.Connection, row: dict) -> None:
        object_id = str(row["object_id"])
        revision = int(row["revision"])
        object_type = str(row["object_type"])
        subject_id = str(row["subject_id"])
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            return  # 损坏行：跳过并留给水位审计，索引绝不反向污染世界
        if not isinstance(payload, dict):
            return

        texts = index_texts_for(payload, object_type)
        tokens: set[str] = set()
        for text in texts:
            tokens |= tokens_for(text)

        revision_kind = row.get("revision_kind", "content")
        if revision_kind == "tombstone":
            conn.execute("INSERT OR REPLACE INTO search_tombstones(object_id) VALUES(?)", (object_id,))
            return

        tokens.add(_id_token("sub", subject_id))
        for ref_id in _iter_ref_ids(payload):
            tokens.add(_id_token("ref", ref_id))

        if object_type == "entity":
            tokens.add(_id_token("ent", object_id))
            names = [payload.get("canonical_name"), *(payload.get("aliases") or [])]
            for name in names:
                if isinstance(name, str) and name.strip():
                    tokens |= tokens_for(name)
                    conn.execute(
                        "INSERT OR IGNORE INTO search_alias(alias_norm, entity_object_id) VALUES(?, ?)",
                        (normalize_alias(name), object_id),
                    )

        haystack = "\n".join(texts)
        joined = haystack.lower()
        dim = derive_dimension(payload, object_type)
        tokens.add(_id_token("dim", dim))
        if tokens:
            conn.executemany(
                "INSERT OR IGNORE INTO search_postings(token, object_id, revision) VALUES(?,?,?)",
                [(token, object_id, revision) for token in tokens],
            )

        start_us, end_us = _extent_us(payload, object_type)
        conn.execute(
            """
            INSERT OR REPLACE INTO search_occurred(
                object_id, revision, subject_id, object_type, occurred_start_us, occurred_end_us, dimension
            ) VALUES(?,?,?,?,?,?,?)
            """,
            (object_id, revision, subject_id, object_type, start_us, end_us, dim),
        )
        conn.execute(
            "INSERT OR REPLACE INTO search_doc(object_id, revision, haystack, excerpt) VALUES(?,?,?,?)",
            (object_id, revision, joined, haystack[:_EXCERPT_LIMIT]),
        )

    # ---------------- query ----------------

    def _postings_for(self, conn: sqlite3.Connection, tokens: set[str]) -> dict[tuple[str, int], int]:
        if not tokens:
            return {}
        ordered = sorted(tokens)
        placeholders = ",".join("?" for _ in ordered)
        rows = conn.execute(
            f"""
            SELECT object_id, revision, COUNT(*) AS hit_tokens
            FROM search_postings
            WHERE token IN ({placeholders})
            GROUP BY object_id, revision
            """,
            ordered,
        ).fetchall()
        return {(r["object_id"], int(r["revision"])): int(r["hit_tokens"]) for r in rows}

    def co_search(
        self,
        keywords: list[str],
        *,
        subject: str | None = None,
        time_range: tuple[datetime, datetime] | None = None,
        limit: int = 50,
        strict_freshness: bool = False,
        view: str = "ANNOTATED",
        as_of: datetime | None = None,
        include_tombstones: bool = True,
    ) -> SearchPage:
        if not keywords or any(not kw.strip() for kw in keywords):
            raise ValueError("co_search requires non-blank keywords (第 89 条共现,不是单点通配)")
        current = int(self._store.current_world_revision())
        wm_before = self.watermark()
        if strict_freshness and wm_before < current:
            return SearchPage(status="stale_index", lag=current - wm_before,
                              world_revision=current, index_watermark=wm_before)
        if wm_before < current:
            self.catch_up()
        wm = self.watermark()

        per_kw: list[dict[tuple[str, int], int]] = []
        ambiguous: dict[str, list[str]] = {}
        with self._connect() as conn:
            for kw in keywords:
                tokens = set(tokens_for(kw))
                ent_rows = conn.execute(
                    "SELECT entity_object_id FROM search_alias WHERE alias_norm=?",
                    (normalize_alias(kw),),
                ).fetchall()
                ent_ids = sorted({r["entity_object_id"] for r in ent_rows})
                if len(ent_ids) > 1:
                    ambiguous[kw] = ent_ids  # 第 36 条：不自动合并身份
                elif len(ent_ids) == 1:
                    eid = ent_ids[0]
                    tokens.add(_id_token("ent", eid))
                    tokens.add(_id_token("ref", eid))
                    # 唯一解析到单实体→按别名全集展开召回（"母亲"→"妈妈"文本命中；
                    # 身份仍锚定实体编号，不改写任何对象）
                    for (alias,) in conn.execute(
                        "SELECT alias_norm FROM search_alias WHERE entity_object_id = ?", (eid,)
                    ):
                        tokens |= tokens_for(alias)
                hits = self._postings_for(conn, tokens)
                if not hits:
                    return SearchPage(status="ok", lag=current - wm, world_revision=current,
                                      index_watermark=wm, ambiguous_keywords=ambiguous)
                _ = tokens  # per-keyword token 集已折叠进 postings 命中
                per_kw.append(hits)
            candidates = set.intersection(*(set(h) for h in per_kw))
            if not candidates:
                return SearchPage(status="ok", lag=current - wm, world_revision=current,
                                  index_watermark=wm, ambiguous_keywords=ambiguous)
            page = self._finalize(conn, candidates, keywords, per_kw,
                                  subject=subject, time_range=time_range, limit=limit,
                                  lag=current - wm, current=current, wm=wm, ambiguous=ambiguous,
                                  view=view, as_of=as_of, include_tombstones=include_tombstones)
        return page

    def _finalize(
        self, conn: sqlite3.Connection, candidates: set[tuple[str, int]], keywords: list[str],
        per_kw: list[dict[tuple[str, int], int]], *, subject: str | None, time_range, limit: int,
        lag: int, current: int, wm: int, ambiguous: dict[str, list[str]],
        view: str = "ANNOTATED", as_of: datetime | None = None, include_tombstones: bool = True,
    ) -> SearchPage:
        if not include_tombstones:
            tombstones = {
                r[0] for r in conn.execute("SELECT object_id FROM search_tombstones").fetchall()
            }
            if hasattr(self._store, "is_latest_pruned"):
                def _is_pruned_or_refs_pruned(oid: str, rev: int) -> bool:
                    if oid in tombstones or self._store.is_latest_pruned(oid):
                        return True
                    p = self._store.get_payload(oid, revision=rev)
                    for ref_id in _iter_ref_ids(p):
                        if ref_id in tombstones or self._store.is_latest_pruned(ref_id):
                            return True
                        if ref_id.startswith("evidence_"):
                            ev_p = self._store.get_payload(ref_id)
                            for m in ev_p.get("member_refs", []):
                                if isinstance(m, dict):
                                    mid = m.get("object_id")
                                    if mid and (
                                        mid in tombstones
                                        or self._store.is_latest_pruned(mid)
                                    ):
                                        return True
                    return False
                candidates = {c for c in candidates if not _is_pruned_or_refs_pruned(c[0], c[1])}
            else:
                candidates = {c for c in candidates if c[0] not in tombstones}

        if view == "AS_KNOWN" and as_of is not None:
            # 双时态铁律：AS_KNOWN 回答“当时系统已经知道什么”，因此知识可见性
            # 必须由 learned_at 截止。occurred_at 只描述世界何时发生，不能证明
            # AIOS 当时已经知道该事件。缺失/损坏 learned_at 时 fail closed，避免
            # 把后来获知的过去事件泄漏进历史视图。
            candidates = {
                (oid, rev)
                for oid, rev in candidates
                if self._known_at_cutoff(conn, oid, rev, as_of)
            }

        pairs = sorted(candidates)
        # 50 万修订下的物理计划纪律（G-M1P/T2-I 禁扫描）：候选对经临时表
        # WITHOUT ROWID 主键 join，杜绝行值 IN 退化为 SCAN search_occurred。
        conn.execute(
            "CREATE TEMP TABLE IF NOT EXISTS search_candidates("
            "object_id TEXT NOT NULL, revision INTEGER NOT NULL,"
            "PRIMARY KEY(object_id, revision)) WITHOUT ROWID"
        )
        conn.execute("DELETE FROM search_candidates")
        conn.executemany("INSERT INTO search_candidates VALUES (?,?)", pairs)
        params: list[Any] = []
        sql = """
            SELECT o.object_id, o.revision, o.object_type, o.subject_id,
                   o.occurred_start_us, o.occurred_end_us,
                   d.haystack, d.excerpt
            FROM search_candidates c
            JOIN search_occurred o ON o.object_id = c.object_id AND o.revision = c.revision
            JOIN search_doc d ON d.object_id = o.object_id AND d.revision = o.revision
            WHERE 1=1
        """
        if subject is not None:
            sql += " AND o.subject_id = ?"
            params.append(subject)
        if time_range is not None:
            t0 = int(time_range[0].astimezone(timezone.utc).timestamp() * 1_000_000)
            t1 = int(time_range[1].astimezone(timezone.utc).timestamp() * 1_000_000)
            sql += (
                " AND o.occurred_start_us IS NOT NULL"
                " AND NOT (COALESCE(o.occurred_end_us, o.occurred_start_us) < ? OR o.occurred_start_us > ?)"
            )
            params.extend([t0, t1])
        rows = conn.execute(sql + " ORDER BY o.occurred_start_us DESC, o.object_id", params).fetchall()

        best: dict[str, sqlite3.Row] = {}
        for row in rows:  # 同对象取最新可见 revision（pinned 语义由调用方在展开层处理）
            best.setdefault(row["object_id"], row)

        hits: list[SearchHit] = []
        for row in best.values():
            haystack = row["haystack"] or ""
            ok = True
            for kw in keywords:
                kwl = kw.strip().lower()
                if kwl in haystack:
                    continue
                # 文本不命中时，仅当该关键词已被实体编号解析（引用命中）才放行
                resolved = sorted({r["entity_object_id"] for r in conn.execute(
                    "SELECT entity_object_id FROM search_alias WHERE alias_norm=?", (normalize_alias(kw),))})
                if len(resolved) == 1:
                    alias_variants = [r[0] for r in conn.execute(
                        "SELECT alias_norm FROM search_alias WHERE entity_object_id = ?", (resolved[0],))]
                    if any(v in haystack for v in alias_variants):
                        continue
                    token = _id_token("ent", resolved[0])
                    has_link = conn.execute(
                        "SELECT 1 FROM search_postings WHERE token=? AND object_id=? AND revision=? LIMIT 1",
                        (token, row["object_id"], row["revision"]),
                    ).fetchone()
                    token2 = _id_token("ref", resolved[0])
                    has_link = has_link or conn.execute(
                        "SELECT 1 FROM search_postings WHERE token=? AND object_id=? AND revision=? LIMIT 1",
                        (token2, row["object_id"], row["revision"]),
                    ).fetchone()
                    if has_link:
                        continue
                ok = False
                break
            if not ok:
                continue
            pair = (row["object_id"], int(row["revision"]))
            # Retrieval score is matched-token evidence only. Object type never
            # receives semantic priority here; the cognitive runtime judges
            # importance after retrieval.
            score = sum(hits.get(pair, 0) for hits in per_kw)
            hits.append(SearchHit(
                object_id=row["object_id"], revision=int(row["revision"]),
                object_type=row["object_type"], subject_id=row["subject_id"],
                score=score, excerpt=row["excerpt"] or "",
            ))
        hits.sort(key=lambda h: (-h.score, h.object_id))
        return SearchPage(status="ok", lag=lag, world_revision=current, index_watermark=wm,
                          hits=hits[:limit], ambiguous_keywords=ambiguous)


    def _catch_up_annotations(self, conn: sqlite3.Connection) -> None:
        """同步外挂注记表（retrospective_annotations）进入多维搜索投影。"""
        try:
            # 检查底层 store 是否有 retrospective_annotations 表
            cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='retrospective_annotations'")
            if not cur.fetchone():
                return
            rows = conn.execute(
                "SELECT annotation_id, target_object_id, target_object_type, "
                "reinterpretation_claim, is_invalidating, created_at, created_by "
                "FROM retrospective_annotations"
            ).fetchall()
            for r in rows:
                anno_id = str(r[0])
                target_id = str(r[1])
                target_type = str(r[2])
                claim_text = str(r[3])
                is_inv = int(r[4])
                created_at = str(r[5])
                created_by = str(r[6])
                target_dim_row = conn.execute(
                    "SELECT dimension, subject_id FROM search_occurred "
                    "WHERE object_id=? ORDER BY revision DESC LIMIT 1",
                    (target_id,),
                ).fetchone()
                if target_dim_row is None:
                    continue
                dim = (
                    str(target_dim_row[0]).strip()
                    if str(target_dim_row[0]).strip()
                    else "dim_unclassified"
                )
                annotation_subject = str(target_dim_row[1]).strip()
                if not annotation_subject:
                    continue

                tokens = set(tokens_for(claim_text))
                tokens.add(_id_token("sub", annotation_subject))
                tokens.add(_id_token("ref", target_id))
                tokens.add(_id_token("ent", target_id))
                tokens.add(_id_token("anno", anno_id))
                tokens.add(_id_token("dim", dim))

                conn.execute(
                    "INSERT OR REPLACE INTO search_annotations(annotation_id, target_object_id, target_object_type, "
                    "reinterpretation_claim, is_invalidating, created_at, created_by, dimension) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (anno_id, target_id, target_type, claim_text, is_inv, created_at, created_by, dim),
                )
                if tokens:
                    conn.executemany(
                        "INSERT OR IGNORE INTO search_postings(token, object_id, revision) VALUES(?,?,?)",
                        [(t, anno_id, 1) for t in tokens],
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO search_doc(object_id, revision, haystack, excerpt) VALUES(?,?,?,?)",
                    (anno_id, 1, claim_text.lower(), claim_text[:_EXCERPT_LIMIT]),
                )
                us = 0
                try:
                    us = int(
                        datetime.fromisoformat(created_at)
                        .astimezone(timezone.utc)
                        .timestamp()
                        * 1_000_000
                    )
                except (TypeError, ValueError, OverflowError, OSError):
                    us = 0
                conn.execute(
                    "INSERT OR REPLACE INTO search_occurred(object_id, revision, subject_id, object_type, "
                    "occurred_start_us, occurred_end_us, dimension) VALUES(?,?,?,?,?,?,?)",
                    (anno_id, 1, annotation_subject, "reinterpretation", us, us, dim),
                )
        except sqlite3.OperationalError as exc:
            # Absence is checked explicitly above. Schema/query failures in an existing
            # annotation table are index corruption and must not be hidden.
            raise RuntimeError("retrospective annotation projection failed") from exc

    def _known_at_cutoff(
        self,
        conn: sqlite3.Connection,
        object_id: str,
        revision: int,
        as_of: datetime,
    ) -> bool:
        """Return whether an indexed revision was knowable at the requested cutoff.

        This is the shared AS_KNOWN primitive for runtime-facing query paths.
        Knowledge time is learned_at for World objects and created_at for
        projection-only retrospective annotations. Missing, malformed, or naive
        timestamps fail closed.
        """

        cutoff = as_utc(as_of, "as_of")
        annotation = conn.execute(
            "SELECT created_at FROM search_annotations WHERE annotation_id=?",
            (object_id,),
        ).fetchone()
        raw_known_at: Any
        field_name: str
        if annotation is not None:
            raw_known_at = annotation["created_at"]
            field_name = "annotation_created_at"
        else:
            payload = self._store.get_payload(object_id, revision=revision)
            raw_known_at = payload.get("learned_at")
            field_name = "learned_at"
        if not isinstance(raw_known_at, str) or not raw_known_at.strip():
            return False
        try:
            known_at = as_utc(
                datetime.fromisoformat(raw_known_at),
                field_name,
            )
        except (TypeError, ValueError):
            return False
        return known_at <= cutoff

    _INACTIVE_CURRENT_STATUSES = {
        "retracted",
        "superseded",
        "stale_review_required",
        "stale",
        "archived",
        "rejected",
        "merged",
        "split",
    }

    def _payload_visible(self, payload: Mapping[str, Any]) -> bool:
        if bool(payload.get("pruned")):
            return False
        status = str(payload.get("status") or "active").strip().lower()
        if status in self._INACTIVE_CURRENT_STATUSES:
            return False
        if str(payload.get("object_type") or "") == "summary":
            if str(payload.get("summary_status") or "").strip().lower() == "stale":
                return False
        if str(payload.get("object_type") or "") == "evidence_set":
            if bool(payload.get("stale")):
                return False
        return True

    @staticmethod
    def _annotation_invalidates_at(
        raw_created_at: Any,
        cutoff: datetime | None,
    ) -> tuple[bool, str | None]:
        """Apply the prompt-guard invalidation rule to one annotation timestamp.

        A malformed timestamp fails closed because the system cannot prove that
        the invalidation was learned after the requested knowledge cut.
        """
        if cutoff is None:
            return True, "invalidated"
        if not isinstance(raw_created_at, str) or not raw_created_at.strip():
            return True, "invalid_annotation_timestamp"
        try:
            created_at = as_utc(
                datetime.fromisoformat(raw_created_at.replace("Z", "+00:00")),
                "annotation_created_at",
            )
        except (TypeError, ValueError):
            return True, "invalid_annotation_timestamp"
        if created_at <= cutoff:
            return True, "invalidated"
        return False, None

    def _invalidation_status(
        self,
        conn: sqlite3.Connection,
        object_id: str,
        *,
        as_of: datetime | None,
        exclude_annotation_id: str | None = None,
    ) -> tuple[bool, str | None]:
        sql = (
            "SELECT created_at FROM search_annotations "
            "WHERE target_object_id=? AND is_invalidating=1"
        )
        params: tuple[Any, ...] = (object_id,)
        if exclude_annotation_id is not None:
            sql += " AND annotation_id<>?"
            params = (*params, exclude_annotation_id)
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            invalidated, reason = self._annotation_invalidates_at(row["created_at"], as_of)
            if invalidated:
                return True, reason
        return False, None

    def _invalidated_object_ids(
        self,
        conn: sqlite3.Connection,
        object_ids: Sequence[str],
        *,
        as_of: datetime | None,
    ) -> set[str]:
        """Batch the same knowledge-time invalidation rule used at prompt time."""
        ids = tuple(sorted({str(value) for value in object_ids if str(value)}))
        invalidated: set[str] = set()
        for offset in range(0, len(ids), 400):
            chunk = ids[offset : offset + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                "SELECT target_object_id, created_at FROM search_annotations "
                f"WHERE is_invalidating=1 AND target_object_id IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                target_id = str(row["target_object_id"])
                is_invalid, _reason = self._annotation_invalidates_at(
                    row["created_at"],
                    as_of,
                )
                if is_invalid:
                    invalidated.add(target_id)
        return invalidated

    def get_annotation_target_payload(
        self,
        annotation_id: str,
        *,
        as_of: datetime | None = None,
    ) -> tuple[str, str, dict[str, Any]] | None:
        """Resolve a projection-only annotation to its target World payload.

        This is intentionally a data accessor, not an authorization decision.
        Callers must still run check_prompt_card() and source admission before
        exposing the annotation to a model.
        """
        if not isinstance(annotation_id, str) or not annotation_id.strip():
            return None
        try:
            cutoff = None if as_of is None else as_utc(as_of, "as_of")
        except (TypeError, ValueError):
            return None
        try:
            with self._connect() as conn:
                annotation = conn.execute(
                    "SELECT target_object_id, target_object_type, created_at "
                    "FROM search_annotations WHERE annotation_id=?",
                    (annotation_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            self._raise_index_read_failure(
                exc,
                operation="get_annotation_target_payload",
            )
        if annotation is None:
            return None
        created_raw = annotation["created_at"]
        if cutoff is not None:
            if not isinstance(created_raw, str) or not created_raw.strip():
                return None
            try:
                created = as_utc(
                    datetime.fromisoformat(created_raw.replace("Z", "+00:00")),
                    "annotation_created_at",
                )
            except (TypeError, ValueError):
                return None
            if created > cutoff:
                return None
        target_id = str(annotation["target_object_id"] or "").strip()
        target_type = str(annotation["target_object_type"] or "").strip()
        if not target_id or not target_type:
            return None
        try:
            payload = self._store.get_payload(target_id, knowledge_cutoff=cutoff)
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return None
            raise
        if payload.get("object_type") != target_type:
            return None
        return target_id, target_type, payload

    def check_prompt_card(
        self,
        object_id: str,
        revision: int,
        object_type: str,
        *,
        expected_subject_id: str | None = None,
        allowed_subject_ids: Sequence[str] | None = None,
        as_of: datetime | None = None,
    ) -> PromptCardCheck:
        """Revalidate a recalled card against World immediately before prompting.

        This checks exact revision, object type, subject, activity and invalidating
        annotations. It does not infer semantic contradictions or age-expire facts.
        Historical turns use the same knowledge-time cutoff as recall.
        """
        if (
            not isinstance(object_id, str)
            or not object_id.strip()
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
            or not isinstance(object_type, str)
            or not object_type.strip()
        ):
            return PromptCardCheck(ok=False, reason="invalid_reference")
        if expected_subject_id is not None and (
            not isinstance(expected_subject_id, str) or not expected_subject_id.strip()
        ):
            return PromptCardCheck(ok=False, reason="invalid_subject")
        subject_scope: frozenset[str] | None = None
        if allowed_subject_ids is not None:
            if isinstance(allowed_subject_ids, (str, bytes)):
                return PromptCardCheck(ok=False, reason="invalid_subject")
            try:
                allowed_subjects = tuple(allowed_subject_ids)
            except TypeError:
                return PromptCardCheck(ok=False, reason="invalid_subject")
            if not allowed_subjects or any(
                not isinstance(item, str) or not item.strip()
                for item in allowed_subjects
            ):
                return PromptCardCheck(ok=False, reason="invalid_subject")
            subject_scope = frozenset(allowed_subjects)
            if expected_subject_id is not None:
                subject_scope = subject_scope.intersection({expected_subject_id})
                if not subject_scope:
                    return PromptCardCheck(ok=False, reason="invalid_subject")
        elif expected_subject_id is not None:
            subject_scope = frozenset({expected_subject_id})
        try:
            cutoff = None if as_of is None else as_utc(as_of, "as_of")
        except (TypeError, ValueError):
            return PromptCardCheck(ok=False, reason="invalid_as_of")

        # Reinterpretations are projection-only rows without a World payload.
        # Resolve target ownership and invalidating status before prompt delivery.
        try:
            with self._connect() as conn:
                annotation = conn.execute(
                    "SELECT target_object_id, target_object_type, created_at, is_invalidating "
                    "FROM search_annotations WHERE annotation_id=?",
                    (object_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            self._raise_index_read_failure(
                exc,
                operation="check_prompt_card.annotation_lookup",
            )

        if annotation is not None:
            if object_type != "reinterpretation":
                return PromptCardCheck(ok=False, reason="type_mismatch")
            if bool(annotation["is_invalidating"]):
                return PromptCardCheck(ok=False, reason="invalidating_annotation")
            created_at = annotation["created_at"]
            if cutoff is not None:
                if not isinstance(created_at, str) or not created_at.strip():
                    return PromptCardCheck(ok=False, reason="invalid_annotation_timestamp")
                try:
                    created = as_utc(
                        datetime.fromisoformat(created_at.replace("Z", "+00:00")),
                        "annotation_created_at",
                    )
                except (TypeError, ValueError):
                    return PromptCardCheck(ok=False, reason="invalid_annotation_timestamp")
                if created > cutoff:
                    return PromptCardCheck(ok=False, reason="not_found")
            target_id = str(annotation["target_object_id"] or "").strip()
            if not target_id:
                return PromptCardCheck(ok=False, reason="invalid_annotation_target")
            try:
                target = self._store.get_payload(target_id, knowledge_cutoff=cutoff)
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    return PromptCardCheck(ok=False, reason="not_found")
                raise
            if target.get("object_type") != str(annotation["target_object_type"] or ""):
                return PromptCardCheck(ok=False, reason="annotation_target_type_mismatch")
            if subject_scope is not None and target.get("subject_id") not in subject_scope:
                return PromptCardCheck(ok=False, reason="subject_mismatch")
            # A projection-only annotation inherits the target's trust boundary.
            # It must not survive after its target is retracted, stale, archived,
            # pruned, tombstoned, or invalidated by a different annotation.
            if not self._payload_visible(target):
                return PromptCardCheck(ok=False, reason="inactive_status")
            try:
                with self._connect() as conn:
                    if cutoff is None:
                        tombstoned = conn.execute(
                            "SELECT 1 FROM search_tombstones WHERE object_id=?",
                            (target_id,),
                        ).fetchone() is not None
                    else:
                        tombstoned = False
                    if tombstoned:
                        return PromptCardCheck(ok=False, reason="tombstoned")
                    invalidated, invalidation_reason = self._invalidation_status(
                        conn,
                        target_id,
                        as_of=cutoff,
                    )
            except sqlite3.Error as exc:
                self._raise_index_read_failure(
                    exc,
                    operation="check_prompt_card.annotation_target_visibility",
                )
            if invalidated:
                return PromptCardCheck(
                    ok=False,
                    reason=invalidation_reason or "invalidated",
                )
            return PromptCardCheck(ok=True, reason="ok")

        if cutoff is None:
            try:
                with self._connect() as conn:
                    tombstoned = conn.execute(
                        "SELECT 1 FROM search_tombstones WHERE object_id=?",
                        (object_id,),
                    ).fetchone() is not None
            except sqlite3.Error as exc:
                self._raise_index_read_failure(
                    exc,
                    operation="check_prompt_card.tombstone_lookup",
                )
            if tombstoned:
                return PromptCardCheck(ok=False, reason="tombstoned")

        try:
            payload = self._store.get_payload(object_id, knowledge_cutoff=cutoff)
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return PromptCardCheck(ok=False, reason="not_found")
            raise

        if payload.get("object_type") != object_type:
            return PromptCardCheck(ok=False, reason="type_mismatch")
        if int(payload.get("revision", 0)) != revision:
            return PromptCardCheck(ok=False, reason="superseded_revision")
        if subject_scope is not None and payload.get("subject_id") not in subject_scope:
            return PromptCardCheck(ok=False, reason="subject_mismatch")
        if not self._payload_visible(payload):
            return PromptCardCheck(ok=False, reason="inactive_status")

        try:
            with self._connect() as conn:
                invalidated, invalidation_reason = self._invalidation_status(
                    conn,
                    object_id,
                    as_of=cutoff,
                )
        except sqlite3.Error as exc:
            self._raise_index_read_failure(
                exc,
                operation="check_prompt_card.invalidation_lookup",
            )
        if invalidated:
            return PromptCardCheck(
                ok=False,
                reason=invalidation_reason or "invalidated",
            )

        return PromptCardCheck(ok=True, reason="ok")

    def _payload_at_cutoff(
        self,
        object_id: str,
        as_of: datetime,
    ) -> Mapping[str, Any] | None:
        try:
            payload = self._store.get_payload(
                object_id,
                knowledge_cutoff=as_utc(as_of, "as_of"),
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return None
            raise
        raw_learned = payload.get("learned_at")
        if not isinstance(raw_learned, str) or not raw_learned.strip():
            return None
        try:
            learned_at = as_utc(datetime.fromisoformat(raw_learned), "learned_at")
        except (TypeError, ValueError):
            return None
        if learned_at > as_utc(as_of, "as_of"):
            return None
        return payload

    def _visible_in_current_view(
        self,
        object_id: str,
        revision: int,
        object_type: str,
    ) -> bool:
        """Return whether one indexed revision belongs in the default current view.

        Historical truth is still available through pinned revision reads. Current
        retrieval must not resurrect superseded cognition simply because old tokens
        still exist in the rebuildable index.
        """
        if object_type == "reinterpretation":
            # Projection-side retrospective annotations are authoritative only inside
            # the rebuildable index and intentionally have no WorldStore payload.
            return True
        payload = self._store.get_payload(object_id)
        if int(payload.get("revision", 0)) != int(revision):
            return False
        return self._payload_visible(payload)

    def search_mind(
        self,
        keywords: Sequence[str] = (),
        *,
        subject: Optional[str] = None,
        dimension: Optional[str] = None,
        claim_id: Optional[str] = None,
        entity_id: Optional[str] = None,
        annotation_id: Optional[str] = None,
        object_types: Optional[Sequence[str]] = None,
        time_range: Optional[Tuple[datetime, datetime]] = None,
        include_annotations: bool = True,
        include_inactive: bool = False,
        as_of: datetime | None = None,
        limit: int = 20,
    ) -> MindSearchPage:
        """宪法第二十章：多维心智联合感知检索入口。

        原生支持按**维度（Dimension）、主张（Claim）、实体（Entity）、注记（Annotation）**
        的多维正交联合精准检索，兼具时空窗剪裁与极简 Token 输出。
        """
        current = int(self._store.current_world_revision())
        wm_before = self.watermark()
        if wm_before < current:
            self.catch_up()
        wm = self.watermark()

        search_tokens: set[str] = set()
        for kw in keywords:
            search_tokens |= tokens_for(kw)
        if entity_id:
            search_tokens.add(_id_token("ent", entity_id))
            search_tokens.add(_id_token("ref", entity_id))
        if claim_id:
            search_tokens.add(_id_token("ref", claim_id))
        if annotation_id:
            search_tokens.add(_id_token("anno", annotation_id))

        with self._connect() as conn:
            # 如果提供了 search_tokens，根据 postings 交集加速
            if search_tokens:
                expanded_tokens = set(search_tokens)
                for kw in keywords:
                    ent_rows = conn.execute(
                        "SELECT entity_object_id FROM search_alias WHERE alias_norm=?",
                        (normalize_alias(kw),),
                    ).fetchall()
                    for (eid,) in ent_rows:
                        expanded_tokens.add(_id_token("ent", eid))
                        expanded_tokens.add(_id_token("ref", eid))
                        for (anorm,) in conn.execute(
                            "SELECT alias_norm FROM search_alias WHERE entity_object_id=?", (eid,)
                        ):
                            expanded_tokens |= tokens_for(anorm)

                hits_map = self._postings_for(conn, expanded_tokens)
                candidate_pairs = set(hits_map.keys())
            else:
                candidate_pairs = None

            params: list[Any] = []
            clauses = ["1=1"]
            if subject is not None:
                clauses.append("o.subject_id = ?")
                params.append(str(subject))
            if dimension:
                clauses.append("o.dimension = ?")
                params.append(dimension)
            if claim_id:
                clauses.append("(o.object_id = ? OR o.object_id IN (SELECT object_id FROM search_postings WHERE token = ?))")
                params.extend([claim_id, _id_token("ref", claim_id)])
            if annotation_id:
                clauses.append("(o.object_id = ? OR o.object_id IN (SELECT target_object_id FROM search_annotations WHERE annotation_id = ?))")
                params.extend([annotation_id, annotation_id])
            if object_types:
                placeholders = ",".join("?" for _ in object_types)
                clauses.append(f"o.object_type IN ({placeholders})")
                params.extend(object_types)
            if time_range:
                t0 = int(time_range[0].astimezone(timezone.utc).timestamp() * 1_000_000)
                t1 = int(time_range[1].astimezone(timezone.utc).timestamp() * 1_000_000)
                clauses.append(
                    "o.occurred_start_us IS NOT NULL AND NOT (COALESCE(o.occurred_end_us, o.occurred_start_us) < ? OR o.occurred_start_us > ?)"
                )
                params.extend([t0, t1])

            # 排除墓碑
            tombstones = {r[0] for r in conn.execute("SELECT object_id FROM search_tombstones").fetchall()}

            where_sql = " AND ".join(clauses)
            sql = f"""
                SELECT o.object_id, o.revision, o.object_type, o.subject_id, o.dimension,
                       d.haystack, d.excerpt,
                       a.target_object_id AS annotation_target_id,
                       a.target_object_type AS annotation_target_type,
                       a.is_invalidating AS annotation_is_invalidating
                FROM search_occurred o
                JOIN search_doc d ON d.object_id = o.object_id AND d.revision = o.revision
                LEFT JOIN search_annotations a ON a.annotation_id = o.object_id
                WHERE {where_sql}
                ORDER BY o.occurred_start_us DESC
            """
            rows = conn.execute(sql, params).fetchall()
            annotation_target_ids = tuple(sorted({
                str(row["annotation_target_id"])
                for row in rows
                if str(row["object_type"]) == "reinterpretation"
                and str(row["annotation_target_id"] or "").strip()
            }))
            invalidated_ids = self._invalidated_object_ids(
                conn,
                [
                    *(str(row["object_id"]) for row in rows),
                    *annotation_target_ids,
                ],
                as_of=None if as_of is None else as_utc(as_of, "as_of"),
            )

            mind_hits: list[MindSearchHit] = []
            total_toks = 0
            retrieved_object_ids: set[str] = set()
            retrieved_scores: dict[str, int] = {}
            retrieved_subjects: dict[str, str] = {}
            annotation_target_payloads: dict[str, dict[str, Any]] = {}
            if annotation_target_ids:
                if hasattr(self._store, "get_payloads_for_ids"):
                    annotation_target_payloads = self._store.get_payloads_for_ids(
                        annotation_target_ids,
                        knowledge_cutoff=as_of,
                    )
                else:
                    for target_id in annotation_target_ids:
                        try:
                            annotation_target_payloads[target_id] = self._store.get_payload(
                                target_id,
                                knowledge_cutoff=as_of,
                            )
                        except StoreError as exc:
                            if exc.code is not ErrorCode.NOT_FOUND:
                                raise

            for r in rows:
                oid = r["object_id"]
                rev = int(r["revision"])
                if as_of is None and oid in tombstones:
                    continue
                if oid in invalidated_ids:
                    continue
                if candidate_pairs is not None and (oid, rev) not in candidate_pairs:
                    continue
                if as_of is not None:
                    if str(r["object_type"]) == "reinterpretation":
                        if not self._known_at_cutoff(conn, str(oid), rev, as_of):
                            continue
                    else:
                        historical = self._payload_at_cutoff(str(oid), as_of)
                        if historical is None:
                            continue
                        if int(historical.get("revision", 0)) != rev:
                            continue
                        if not include_inactive and not self._payload_visible(historical):
                            continue
                elif not include_inactive and not self._visible_in_current_view(
                    str(oid),
                    rev,
                    str(r["object_type"]),
                ):
                    continue

                if str(r["object_type"]) == "reinterpretation":
                    target_id = str(r["annotation_target_id"] or "").strip()
                    target_type = str(r["annotation_target_type"] or "").strip()
                    target_payload = annotation_target_payloads.get(target_id)
                    if (
                        bool(r["annotation_is_invalidating"])
                        or not target_id
                        or not target_type
                        or target_id in invalidated_ids
                        or (as_of is None and target_id in tombstones)
                        or target_payload is None
                        or str(target_payload.get("object_type") or "") != target_type
                        or str(target_payload.get("subject_id") or "") != str(r["subject_id"])
                        or not self._payload_visible(target_payload)
                    ):
                        continue

                haystack = r["haystack"] or ""
                matched_all = True
                for kw in keywords:
                    if kw.lower() in haystack:
                        continue
                    resolved = sorted({
                        row[0] for row in conn.execute(
                            "SELECT entity_object_id FROM search_alias WHERE alias_norm=?", (normalize_alias(kw),)
                        ).fetchall()
                    })
                    if resolved:
                        alias_variants = [row[0] for row in conn.execute(
                            "SELECT alias_norm FROM search_alias WHERE entity_object_id = ?", (resolved[0],)
                        ).fetchall()]
                        if any(v in haystack for v in alias_variants):
                            continue
                        tok1 = _id_token("ent", resolved[0])
                        tok2 = _id_token("ref", resolved[0])
                        has_link = conn.execute(
                            "SELECT 1 FROM search_postings WHERE token IN (?,?) AND object_id=? LIMIT 1",
                            (tok1, tok2, oid),
                        ).fetchone()
                        if has_link:
                            continue

                    matched_all = False
                    break

                if not matched_all:
                    continue

                is_anno = (r["object_type"] == "reinterpretation")
                excerpt = r["excerpt"] or ""
                est_tok = max(10, len(excerpt) // 3)
                total_toks += est_tok
                retrieved_object_ids.add(oid)
                retrieved_subjects[oid] = str(r["subject_id"])
                retrieval_score = (
                    int(hits_map.get((oid, rev), 0))
                    if search_tokens
                    else 0
                )
                retrieved_scores[oid] = retrieval_score

                mind_hits.append(
                    MindSearchHit(
                        object_id=oid,
                        revision=rev,
                        object_type=r["object_type"],
                        subject_id=r["subject_id"],
                        score=retrieval_score,
                        dimension=r["dimension"] or "dim_unclassified",
                        excerpt=excerpt,
                        is_annotation=is_anno,
                        estimated_tokens=est_tok,
                    )
                )
                if len(mind_hits) >= limit:
                    break

            # 伴随外挂注记联动（如果包含注记且命中列表中有被注记的目标）
            if include_annotations and retrieved_object_ids:
                placeholders = ",".join("?" for _ in retrieved_object_ids)
                anno_rows = conn.execute(
                    f"""
                    SELECT annotation_id, target_object_id, target_object_type,
                           reinterpretation_claim, dimension, is_invalidating
                    FROM search_annotations
                    WHERE target_object_id IN ({placeholders})
                    """,
                    list(retrieved_object_ids),
                ).fetchall()
                for ar in anno_rows:
                    aid = str(ar[0])
                    if as_of is not None and not self._known_at_cutoff(
                        conn,
                        aid,
                        1,
                        as_of,
                    ):
                        continue
                    if bool(ar[5]):
                        continue
                    if aid not in retrieved_object_ids:
                        claim_txt = str(ar[3])
                        est_a_tok = max(10, len(claim_txt) // 3)
                        total_toks += est_a_tok
                        mind_hits.append(
                            MindSearchHit(
                                object_id=aid,
                                revision=1,
                                object_type="reinterpretation",
                                subject_id=retrieved_subjects.get(str(ar[1]), ""),
                                # Companion annotations inherit only the target
                                # retrieval score; Search does not grant semantic
                                # supremacy by object type.
                                score=retrieved_scores.get(str(ar[1]), 0),
                                dimension=str(ar[4]) or "dim_unclassified",
                                excerpt=f"[伴随注记] 指向 {ar[1]}: {claim_txt}",
                                is_annotation=True,
                                estimated_tokens=est_a_tok,
                            )
                        )

            # Stable retrieval ordering only; no object type is semantically privileged.
            mind_hits.sort(key=lambda h: (-h.score, -h.revision, h.object_id))

            intent_parts = list(keywords)
            if dimension:
                intent_parts.append(f"dim:{dimension}")
            if claim_id:
                intent_parts.append(f"claim:{claim_id}")
            if entity_id:
                intent_parts.append(f"entity:{entity_id}")
            if annotation_id:
                intent_parts.append(f"anno:{annotation_id}")

            return MindSearchPage(
                status="ok",
                lag=current - wm,
                world_revision=current,
                index_watermark=wm,
                hits=mind_hits[:limit],
                total_estimated_tokens=total_toks,
                query_intent=" ".join(intent_parts) or "all",
            )

    def recall_candidates(
        self,
        query_text: str,
        *,
        subject: str | None = None,
        dimension: str | None = None,
        object_types: Sequence[str] | None = None,
        time_range: Tuple[datetime, datetime] | None = None,
        include_inactive: bool = False,
        as_of: datetime | None = None,
        limit: int = 20,
    ) -> MindSearchPage:
        """Broad lexical candidate generation for AI/system callers.

        Candidate generation remains a rebuildable projection operation. Visibility,
        current revision, inactive-state and historical knowledge-cut authority are
        still verified against the World; the verification is batched rather than
        issuing per-candidate SQLite queries.
        """

        query = query_text.strip()
        if not query:
            raise ValueError("recall_candidates requires non-blank query_text")

        current = int(self._store.current_world_revision())
        wm_before = self.watermark()
        if wm_before < current:
            self.catch_up()
        wm = self.watermark()

        query_tokens = tokens_for(query)
        if not query_tokens:
            return MindSearchPage(
                status="ok",
                lag=current - wm,
                world_revision=current,
                index_watermark=wm,
                hits=[],
                total_estimated_tokens=0,
                query_intent=query,
            )

        cutoff = None if as_of is None else as_utc(as_of, "as_of")
        object_type_filter = set(object_types or ())
        if time_range is None:
            time_bounds: tuple[int, int] | None = None
        else:
            time_bounds = (
                int(time_range[0].astimezone(timezone.utc).timestamp() * 1_000_000),
                int(time_range[1].astimezone(timezone.utc).timestamp() * 1_000_000),
            )

        with self._connect() as conn:
            hits_map = self._postings_for(conn, query_tokens)
            if not hits_map:
                return MindSearchPage(
                    status="ok",
                    lag=current - wm,
                    world_revision=current,
                    index_watermark=wm,
                    hits=[],
                    total_estimated_tokens=0,
                    query_intent=query,
                )

            tombstones = (
                {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT object_id FROM search_tombstones"
                    ).fetchall()
                }
                if cutoff is None
                else set()
            )

            candidate_pairs = set(hits_map)
            object_ids = tuple(
                sorted({str(object_id) for object_id, _revision in candidate_pairs})
            )
            candidate_rows: dict[tuple[str, int], sqlite3.Row] = {}
            latest_index_revision: dict[str, int] = {}
            chunk_size = 400
            for offset in range(0, len(object_ids), chunk_size):
                chunk = object_ids[offset : offset + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                fetched = conn.execute(
                    f"""
                    SELECT o.object_id, o.revision, o.object_type, o.subject_id,
                           o.dimension, o.occurred_start_us, o.occurred_end_us,
                           d.excerpt, a.created_at AS annotation_created_at,
                           a.target_object_id AS annotation_target_id,
                           a.target_object_type AS annotation_target_type,
                           a.is_invalidating AS annotation_is_invalidating
                    FROM search_occurred o
                    JOIN search_doc d
                      ON d.object_id=o.object_id AND d.revision=o.revision
                    LEFT JOIN search_annotations a
                      ON a.annotation_id=o.object_id
                    WHERE o.object_id IN ({placeholders})
                    """,
                    tuple(chunk),
                ).fetchall()
                for row in fetched:
                    object_id = str(row["object_id"])
                    revision = int(row["revision"])
                    previous = latest_index_revision.get(object_id)
                    if previous is None or revision > previous:
                        latest_index_revision[object_id] = revision
                    pair = (object_id, revision)
                    if pair in candidate_pairs:
                        candidate_rows[pair] = row
            annotation_target_ids = {
                str(row["annotation_target_id"])
                for row in candidate_rows.values()
                if str(row["object_type"]) == "reinterpretation"
                and str(row["annotation_target_id"] or "").strip()
            }
            invalidated_ids = self._invalidated_object_ids(
                conn,
                (*object_ids, *annotation_target_ids),
                as_of=cutoff,
            )

        world_ids = tuple(
            sorted(
                {
                    object_id
                    for (object_id, revision), row in candidate_rows.items()
                    if str(row["object_type"]) != "reinterpretation"
                }
                | annotation_target_ids
            )
        )
        if hasattr(self._store, "get_payloads_for_ids"):
            world_payloads = self._store.get_payloads_for_ids(
                world_ids,
                knowledge_cutoff=cutoff,
            )
        else:
            world_payloads = {}
            for object_id in world_ids:
                try:
                    world_payloads[object_id] = self._store.get_payload(
                        object_id,
                        knowledge_cutoff=cutoff,
                    )
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise

        rows: list[tuple[sqlite3.Row, int]] = []
        for (object_id, revision), score in hits_map.items():
            if cutoff is None and object_id in tombstones:
                continue
            if str(object_id) in invalidated_ids:
                continue
            row = candidate_rows.get((str(object_id), int(revision)))
            if row is None:
                continue

            object_type = str(row["object_type"])
            if cutoff is not None:
                if object_type == "reinterpretation":
                    raw_created = row["annotation_created_at"]
                    if not isinstance(raw_created, str) or not raw_created.strip():
                        continue
                    try:
                        created_at = as_utc(
                            datetime.fromisoformat(raw_created),
                            "annotation_created_at",
                        )
                    except (TypeError, ValueError):
                        continue
                    if created_at > cutoff:
                        continue
                else:
                    historical = world_payloads.get(str(object_id))
                    if historical is None:
                        continue
                    if int(historical.get("revision", 0)) != int(revision):
                        continue
                    if not include_inactive and not self._payload_visible(historical):
                        continue
            else:
                if latest_index_revision.get(str(object_id)) != int(revision):
                    continue
                if object_type != "reinterpretation" and not include_inactive:
                    current_payload = world_payloads.get(str(object_id))
                    if current_payload is None:
                        continue
                    if int(current_payload.get("revision", 0)) != int(revision):
                        continue
                    if not self._payload_visible(current_payload):
                        continue

            if object_type == "reinterpretation":
                target_id = str(row["annotation_target_id"] or "").strip()
                target_type = str(row["annotation_target_type"] or "").strip()
                target_payload = world_payloads.get(target_id)
                if (
                    bool(row["annotation_is_invalidating"])
                    or not target_id
                    or not target_type
                    or target_id in invalidated_ids
                    or target_id in tombstones
                    or target_payload is None
                    or str(target_payload.get("object_type") or "") != target_type
                    or str(target_payload.get("subject_id") or "") != str(row["subject_id"])
                    or not self._payload_visible(target_payload)
                ):
                    continue

            if subject is not None and str(row["subject_id"]) != subject:
                continue
            if dimension is not None and str(row["dimension"] or "") != dimension:
                continue
            if object_type_filter and object_type not in object_type_filter:
                continue

            if time_bounds is not None:
                start_us = row["occurred_start_us"]
                end_us = row["occurred_end_us"]
                if start_us is None:
                    continue
                effective_end = int(end_us if end_us is not None else start_us)
                if effective_end < time_bounds[0] or int(start_us) > time_bounds[1]:
                    continue

            rows.append((row, int(score)))

        rows.sort(
            key=lambda item: (
                -item[1],
                -(
                    int(item[0]["occurred_start_us"])
                    if item[0]["occurred_start_us"] is not None
                    else -1
                ),
                str(item[0]["object_id"]),
            )
        )

        hits: list[MindSearchHit] = []
        total_tokens = 0
        for row, score in rows[: max(0, int(limit))]:
            excerpt = str(row["excerpt"] or "")
            estimated = max(10, len(excerpt) // 3)
            total_tokens += estimated
            hits.append(
                MindSearchHit(
                    object_id=str(row["object_id"]),
                    revision=int(row["revision"]),
                    object_type=str(row["object_type"]),
                    subject_id=str(row["subject_id"]),
                    score=score,
                    dimension=str(row["dimension"] or "dim_unclassified"),
                    excerpt=excerpt,
                    estimated_tokens=estimated,
                )
            )

        return MindSearchPage(
            status="ok",
            lag=current - wm,
            world_revision=current,
            index_watermark=wm,
            hits=hits,
            total_estimated_tokens=total_tokens,
            query_intent=query,
        )

    def dimension_directory(
        self,
        *,
        subject: str | None = None,
        as_of: datetime | None = None,
        include_inactive: bool = False,
        limit: int = 24,
    ) -> dict[str, Any]:
        """Return a compact mechanical L0 directory of dimensions in the current view.

        This is deliberately not semantic recall. It exposes only dimension identity,
        activity/count metadata and object-type availability so the resident model can
        decide which dimensions to expand with higher-level capabilities.
        """

        current = int(self._store.current_world_revision())
        wm_before = self.watermark()
        if wm_before < current:
            self.catch_up()
        wm = self.watermark()

        reference = None if as_of is None else as_of.astimezone(timezone.utc)
        reference_us = (
            None
            if reference is None
            else int(reference.timestamp() * 1_000_000)
        )
        day_us = 24 * 60 * 60 * 1_000_000
        week_us = 7 * day_us

        params: list[Any] = []
        clauses = ["1=1"]
        if subject is not None:
            clauses.append("o.subject_id = ?")
            params.append(str(subject))
        where_sql = " AND ".join(clauses)

        with self._connect() as conn:
            tombstones = {
                str(row[0])
                for row in conn.execute(
                    "SELECT object_id FROM search_tombstones"
                ).fetchall()
            }
            latest_join = (
                ""
                if reference is not None
                else """
                JOIN (
                    SELECT object_id, MAX(revision) AS max_revision
                    FROM search_occurred
                    GROUP BY object_id
                ) latest
                  ON latest.object_id=o.object_id
                 AND latest.max_revision=o.revision
                """
            )
            rows = conn.execute(
                f"""
                SELECT o.object_id, o.revision, o.object_type, o.subject_id,
                       o.dimension, o.occurred_start_us
                FROM search_occurred o
                {latest_join}
                WHERE {where_sql}
                """,
                params,
            ).fetchall()
            if reference is not None:
                historical_rows = []
                for row in rows:
                    object_id = str(row["object_id"])
                    revision = int(row["revision"])
                    if str(row["object_type"]) == "reinterpretation":
                        if self._known_at_cutoff(
                            conn,
                            object_id,
                            revision,
                            reference,
                        ):
                            historical_rows.append(row)
                        continue
                    payload = self._payload_at_cutoff(object_id, reference)
                    if payload is None:
                        continue
                    if int(payload.get("revision", 0)) == revision:
                        historical_rows.append(row)
                rows = historical_rows

        buckets: dict[str, dict[str, Any]] = {}
        for row in rows:
            object_id = str(row["object_id"])
            revision = int(row["revision"])
            object_type = str(row["object_type"])
            if reference is None and object_id in tombstones:
                continue
            if reference is not None and object_type != "reinterpretation":
                historical = self._payload_at_cutoff(object_id, reference)
                if historical is None:
                    continue
                if not include_inactive and not self._payload_visible(historical):
                    continue
            elif not include_inactive and not self._visible_in_current_view(
                object_id,
                revision,
                object_type,
            ):
                continue

            dimension = str(row["dimension"] or "dim_unclassified")
            bucket = buckets.setdefault(
                dimension,
                {
                    "dimension": dimension,
                    "current_object_count": 0,
                    "recent_24h_count": 0,
                    "recent_7d_count": 0,
                    "latest_occurred_us": None,
                    "object_types": set(),
                },
            )
            bucket["current_object_count"] += 1
            bucket["object_types"].add(object_type)

            occurred_us = row["occurred_start_us"]
            if occurred_us is None:
                continue
            occurred_us = int(occurred_us)
            latest = bucket["latest_occurred_us"]
            if latest is None or occurred_us > latest:
                bucket["latest_occurred_us"] = occurred_us
            if reference_us is not None and occurred_us <= reference_us:
                age = reference_us - occurred_us
                if age <= day_us:
                    bucket["recent_24h_count"] += 1
                if age <= week_us:
                    bucket["recent_7d_count"] += 1

        entries: list[dict[str, Any]] = []
        for bucket in buckets.values():
            latest_us = bucket.pop("latest_occurred_us")
            entries.append(
                {
                    **bucket,
                    "latest_activity_at": (
                        None
                        if latest_us is None
                        else datetime.fromtimestamp(
                            latest_us / 1_000_000,
                            tz=timezone.utc,
                        ).isoformat()
                    ),
                    "object_types": sorted(bucket["object_types"])[:8],
                }
            )

        entries.sort(
            key=lambda item: (
                -int(item["recent_24h_count"]),
                -int(item["recent_7d_count"]),
                str(item["dimension"]),
            )
        )
        bounded = max(1, min(int(limit), 64))
        return {
            "status": "ok",
            "lag": current - wm,
            "world_revision": current,
            "index_watermark": wm,
            "as_of": None if reference is None else reference.isoformat(),
            "dimensions": entries[:bounded],
            "truncated": len(entries) > bounded,
        }

    def recent_candidates(
        self,
        *,
        subject: str | None = None,
        object_types: Sequence[str] | None = None,
        include_inactive: bool = False,
        as_of: datetime | None = None,
        limit: int = 20,
    ) -> MindSearchPage:
        """Return a bounded recent-current candidate set without semantic ranking.

        This exists for ellipsis/deictic recovery where the current utterance may have
        no lexical overlap with its antecedent. Ordering is mechanical recency only;
        callers must preserve ambiguity and let the resident model decide relevance.
        """

        current = int(self._store.current_world_revision())
        wm_before = self.watermark()
        if wm_before < current:
            self.catch_up()
        wm = self.watermark()

        params: list[Any] = []
        clauses = ["1=1"]
        if subject is not None:
            clauses.append("o.subject_id = ?")
            params.append(str(subject))
        if object_types:
            placeholders = ",".join("?" for _ in object_types)
            clauses.append(f"o.object_type IN ({placeholders})")
            params.extend(object_types)

        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            tombstones = {
                str(row[0])
                for row in conn.execute(
                    "SELECT object_id FROM search_tombstones"
                ).fetchall()
            }
            latest_join = (
                ""
                if as_of is not None
                else """
                JOIN (
                    SELECT object_id, MAX(revision) AS max_revision
                    FROM search_occurred
                    GROUP BY object_id
                ) latest
                  ON latest.object_id=o.object_id
                 AND latest.max_revision=o.revision
                """
            )
            rows = conn.execute(
                f"""
                SELECT o.object_id, o.revision, o.object_type, o.subject_id,
                       o.dimension, o.occurred_start_us, d.excerpt
                FROM search_occurred o
                {latest_join}
                JOIN search_doc d
                  ON d.object_id=o.object_id AND d.revision=o.revision
                WHERE {where_sql}
                ORDER BY
                    CASE WHEN o.occurred_start_us IS NULL THEN 1 ELSE 0 END,
                    o.occurred_start_us DESC,
                    o.object_id ASC
                """,
                params,
            ).fetchall()

            hits: list[MindSearchHit] = []
            total_tokens = 0
            for row in rows:
                object_id = str(row["object_id"])
                revision = int(row["revision"])
                object_type = str(row["object_type"])
                if as_of is None and object_id in tombstones:
                    continue
                if as_of is not None:
                    if object_type == "reinterpretation":
                        if not self._known_at_cutoff(
                            conn,
                            object_id,
                            revision,
                            as_of,
                        ):
                            continue
                    else:
                        historical = self._payload_at_cutoff(object_id, as_of)
                        if historical is None:
                            continue
                        if int(historical.get("revision", 0)) != revision:
                            continue
                        if not include_inactive and not self._payload_visible(historical):
                            continue
                elif not include_inactive and not self._visible_in_current_view(
                    object_id,
                    revision,
                    object_type,
                ):
                    continue
                excerpt = str(row["excerpt"] or "")
                estimated = max(10, len(excerpt) // 3)
                total_tokens += estimated
                hits.append(
                    MindSearchHit(
                        object_id=object_id,
                        revision=revision,
                        object_type=str(row["object_type"]),
                        subject_id=str(row["subject_id"]),
                        score=0,
                        dimension=str(row["dimension"] or "dim_unclassified"),
                        excerpt=excerpt,
                        estimated_tokens=estimated,
                    )
                )
                if len(hits) >= max(0, int(limit)):
                    break

        return MindSearchPage(
            status="ok",
            lag=current - wm,
            world_revision=current,
            index_watermark=wm,
            hits=hits,
            total_estimated_tokens=total_tokens,
            query_intent="recent_current_candidates",
        )

    # ---------------- 快捷多维原语接口 ----------------

    def search_by_dimension(self, dimension: str, keywords: Sequence[str] = (), limit: int = 20) -> MindSearchPage:
        """按特定维度聚焦检索（如 dim_health, dim_finance, dim_social, dim_work）。"""
        return self.search_mind(keywords=keywords, dimension=dimension, limit=limit)

    def search_by_claim(self, claim_id: str, keywords: Sequence[str] = (), limit: int = 20) -> MindSearchPage:
        """按主张与证据链因果检索。"""
        return self.search_mind(keywords=keywords, claim_id=claim_id, limit=limit)

    def search_by_entity(
        self,
        entity_id: str,
        keywords: Sequence[str] = (),
        limit: int = 20,
        *,
        subject: str | None = None,
        as_of: datetime | None = None,
    ) -> MindSearchPage:
        """按实体关系网络检索，并可限定私有世界主体。"""
        return self.search_mind(
            keywords=keywords,
            subject=subject,
            entity_id=entity_id,
            as_of=as_of,
            limit=limit,
        )

    def search_by_annotation(self, annotation_id: str, limit: int = 20) -> MindSearchPage:
        """按外挂解释图层检索。"""
        return self.search_mind(annotation_id=annotation_id, limit=limit)



    def _verify_vector_candidates(
        self,
        conn: sqlite3.Connection,
        candidates: list[tuple[str, int, float]],
        *,
        subject: str | None,
        dimension: str | None,
        object_types: Sequence[str] | None,
        time_range: Tuple[datetime, datetime] | None,
        include_inactive: bool,
        as_of: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Verify raw vector candidates against the World and historical knowledge cut.

        Mirrors the verification inside ``recall_candidates`` for the
        no-cutoff path: tombstone exclusion, latest-revision check,
        payload revision match + visibility (skipped for
        ``reinterpretation`` and when ``include_inactive``), plus the
        caller-supplied subject / dimension / type / time filters.
        Returned rows keep the input (cosine-desc) order.
        """

        if not candidates:
            return []
        object_ids = tuple(sorted({oid for oid, _rev, _cos in candidates}))
        # Tombstones are current-view invalidations. A tombstone created
        # after the requested knowledge cut must not erase what was knowable then.
        tombstones = (
            {
                str(r[0])
                for r in conn.execute("SELECT object_id FROM search_tombstones").fetchall()
            }
            if as_of is None
            else set()
        )
        latest: dict[str, int] = {}
        rows: dict[tuple[str, int], sqlite3.Row] = {}
        chunk_size = 400
        for offset in range(0, len(object_ids), chunk_size):
            chunk = object_ids[offset : offset + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            fetched = conn.execute(
                f"""
                SELECT o.object_id, o.revision, o.object_type, o.subject_id,
                       o.dimension, o.occurred_start_us, o.occurred_end_us,
                       d.excerpt, a.created_at AS annotation_created_at
                FROM search_occurred o
                JOIN search_doc d
                  ON d.object_id=o.object_id AND d.revision=o.revision
                LEFT JOIN search_annotations a
                  ON a.annotation_id=o.object_id
                WHERE o.object_id IN ({placeholders})
                """,
                tuple(chunk),
            ).fetchall()
            for row in fetched:
                oid = str(row["object_id"])
                rev = int(row["revision"])
                previous = latest.get(oid)
                if previous is None or rev > previous:
                    latest[oid] = rev
                rows[(oid, rev)] = row

        invalidated_ids = self._invalidated_object_ids(
            conn,
            object_ids,
            as_of=None if as_of is None else as_utc(as_of, "as_of"),
        )
        world_ids = tuple(
            sorted(
                {
                    oid
                    for (oid, _rev) in rows
                    if str(rows[(oid, _rev)]["object_type"]) != "reinterpretation"
                }
            )
        )
        cutoff = None if as_of is None else as_utc(as_of, "as_of")
        if hasattr(self._store, "get_payloads_for_ids"):
            world_payloads = self._store.get_payloads_for_ids(
                world_ids,
                knowledge_cutoff=cutoff,
            )
        else:
            world_payloads = {}
            for object_id in world_ids:
                try:
                    world_payloads[object_id] = self._store.get_payload(
                        object_id,
                        knowledge_cutoff=cutoff,
                    )
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise

        if time_range is None:
            time_bounds: tuple[int, int] | None = None
        else:
            time_bounds = (
                int(time_range[0].astimezone(timezone.utc).timestamp() * 1_000_000),
                int(time_range[1].astimezone(timezone.utc).timestamp() * 1_000_000),
            )
        object_type_filter = set(object_types or ())

        verified: list[dict[str, Any]] = []
        for oid, rev, cosine in candidates:
            if oid in tombstones or oid in invalidated_ids:
                continue
            row = rows.get((oid, rev))
            if row is None:
                continue
            # The projection's latest revision is authoritative only for the
            # current view. Historical reads may legitimately select an older
            # World revision, which is verified against the payload at as_of below.
            if cutoff is None and latest.get(oid) != rev:
                continue
            object_type = str(row["object_type"])
            if object_type == "reinterpretation":
                # Projection-side annotations are not World revisions. Their own
                # created_at timestamp is the knowledge-time authority, and World
                # revision checks cannot detect annotations added after as_of.
                if cutoff is not None:
                    raw_created_at = row["annotation_created_at"]
                    if not isinstance(raw_created_at, str) or not raw_created_at.strip():
                        continue
                    try:
                        created_at = as_utc(
                            datetime.fromisoformat(raw_created_at),
                            "annotation_created_at",
                        )
                    except (TypeError, ValueError):
                        continue
                    if created_at > cutoff:
                        continue
            else:
                # Match the exact revision visible at the requested knowledge cut.
                # include_inactive relaxes status filtering, never revision identity.
                current_payload = world_payloads.get(oid)
                if current_payload is None:
                    continue
                if int(current_payload.get("revision", 0)) != rev:
                    continue
                if not include_inactive and not self._payload_visible(current_payload):
                    continue
            if subject is not None and str(row["subject_id"]) != subject:
                continue
            if dimension is not None and str(row["dimension"] or "") != dimension:
                continue
            if object_type_filter and object_type not in object_type_filter:
                continue
            if time_bounds is not None:
                start_us = row["occurred_start_us"]
                end_us = row["occurred_end_us"]
                if start_us is None:
                    continue
                effective_end = int(end_us if end_us is not None else start_us)
                if effective_end < time_bounds[0] or int(start_us) > time_bounds[1]:
                    continue
            verified.append(
                {
                    "object_id": oid,
                    "revision": rev,
                    "object_type": object_type,
                    "subject_id": str(row["subject_id"]),
                    "dimension": str(row["dimension"] or "dim_unclassified"),
                    "excerpt": str(row["excerpt"] or ""),
                    "cosine": cosine,
                }
            )
        return verified

    def hybrid_recall(
        self,
        query_text: str,
        *,
        vector_index: Any | None = None,
        subject: str | None = None,
        dimension: str | None = None,
        object_types: Sequence[str] | None = None,
        time_range: Tuple[datetime, datetime] | None = None,
        include_inactive: bool = False,
        as_of: datetime | None = None,
        limit: int = 20,
        vector_limit: int | None = None,
        rrf_k: int = 60,
    ) -> MindSearchPage:
        """Keyword + semantic-vector hybrid recall (Step 1).

        Runs ``recall_candidates`` (keyword, already verified) and the
        vector index (semantic, raw) together, verifies the vector-only
        candidates against the world with the same checks as the keyword
        path, then fuses both rankings with reciprocal rank fusion
        (``score = sum 1 / (rrf_k + rank)`` per channel present).

        Fallbacks — the keyword path never degrades:
        * ``vector_index`` is None -> identical to ``recall_candidates``.
        * ``as_of`` is set -> keyword-only (the vector view is
          current-only; historical cutoffs stay on the keyword path).
        * the vector index fails (missing model, missing dependency,
          empty index) -> keyword-only page.

        Fused ``score`` is ``int(rrf * 1_000_000)`` and is NOT
        comparable to keyword token-overlap counts; ordering inside the
        page is what carries the ranking. ``retrieval_source`` on each
        hit records which channel(s) produced it.
        """

        query = query_text.strip()
        if not query:
            raise ValueError("hybrid_recall requires non-blank query_text")
        if type(rrf_k) is not int or rrf_k < 1:
            raise ValueError("rrf_k must be a positive integer")
        if vector_index is None:
            return self.recall_candidates(
                query_text,
                subject=subject,
                dimension=dimension,
                object_types=object_types,
                time_range=time_range,
                include_inactive=include_inactive,
                as_of=as_of,
                limit=limit,
            )
        # The vector index is a current-view projection. It is safe for a historical
        # cutoff only when no durable revision was learned after that cutoff; in that
        # case the current World and as-of World views are identical. Otherwise use
        # the historical keyword path so later facts cannot leak into replay.
        if as_of is not None and self._store.has_revisions_learned_after(as_of):
            return self.recall_candidates(
                query_text,
                subject=subject,
                dimension=dimension,
                object_types=object_types,
                time_range=time_range,
                include_inactive=include_inactive,
                as_of=as_of,
                limit=limit,
            )

        current = int(self._store.current_world_revision())
        if self.watermark() < current:
            self.catch_up()
        try:
            if vector_index.watermark() < current:
                vector_index.catch_up()
            vec_candidates = vector_index.search(
                query,
                top_k=max(limit * 3, 50) if vector_limit is None else vector_limit,
                subject=subject,
            )
        except (StoreError, sqlite3.Error):
            # A missing/failed optional embedding provider may degrade to keyword
            # recall, but a WorldStore or vector-sidecar read failure is not an
            # empty semantic channel: surface the operational fault to the caller.
            raise
        except Exception:
            return self.recall_candidates(
                query_text,
                subject=subject,
                dimension=dimension,
                object_types=object_types,
                time_range=time_range,
                include_inactive=include_inactive,
                as_of=as_of,
                limit=limit,
            )

        kw_page = self.recall_candidates(
            query_text,
            subject=subject,
            dimension=dimension,
            object_types=object_types,
            time_range=time_range,
            include_inactive=include_inactive,
            as_of=as_of,
            limit=max(limit * 3, 50),
        )

        kw_ids = {(hit.object_id, hit.revision) for hit in kw_page.hits}
        vec_pairs = {(hit.object_id, hit.revision) for hit in vec_candidates}
        vec_only = [
            (hit.object_id, hit.revision, hit.cosine)
            for hit in vec_candidates
            if (hit.object_id, hit.revision) not in kw_ids
        ]
        verified_vec: list[dict[str, Any]] = []
        if vec_only:
            with self._connect() as conn:
                verified_vec = self._verify_vector_candidates(
                    conn,
                    vec_only,
                    subject=subject,
                    dimension=dimension,
                    object_types=object_types,
                    time_range=time_range,
                    include_inactive=include_inactive,
                    as_of=as_of,
                )

        kw_by_id = {hit.object_id: hit for hit in kw_page.hits}
        kw_score = {hit.object_id: int(hit.score) for hit in kw_page.hits}
        vec_by_id = {row["object_id"]: row for row in verified_vec}
        # Ranks: keyword ranks from the verified keyword page; vector ranks
        # from the raw vector ranking. A vector rank only counts when the
        # candidate survived verification (vec-only) or is already a
        # verified keyword hit (both channels, same revision).
        kw_rank = {hit.object_id: rank for rank, hit in enumerate(kw_page.hits, start=1)}
        vec_rank = {
            hit.object_id: rank for rank, hit in enumerate(vec_candidates, start=1)
        }
        fused: dict[str, float] = {}
        for oid, rank in kw_rank.items():
            fused[oid] = 1.0 / (rrf_k + rank)
        for oid, rank in vec_rank.items():
            if oid in vec_by_id or oid in kw_by_id:
                fused[oid] = fused.get(oid, 0.0) + 1.0 / (rrf_k + rank)

        merged: list[MindSearchHit] = []
        for oid in sorted(fused, key=lambda o: (-fused[o], -kw_score.get(o, 0), o)):
            fused_score = int(fused[oid] * 1_000_000)
            in_both = oid in kw_by_id and (
                oid in vec_by_id or (oid, kw_by_id[oid].revision) in vec_pairs
            )
            if in_both:
                base = kw_by_id[oid]
                merged.append(
                    MindSearchHit(
                        object_id=oid,
                        revision=base.revision,
                        object_type=base.object_type,
                        subject_id=base.subject_id,
                        score=fused_score,
                        dimension=base.dimension,
                        excerpt=base.excerpt,
                        estimated_tokens=base.estimated_tokens,
                        retrieval_source="hybrid",
                    )
                )
            elif oid in kw_by_id:
                base = kw_by_id[oid]
                merged.append(
                    MindSearchHit(
                        object_id=oid,
                        revision=base.revision,
                        object_type=base.object_type,
                        subject_id=base.subject_id,
                        score=fused_score,
                        dimension=base.dimension,
                        excerpt=base.excerpt,
                        estimated_tokens=base.estimated_tokens,
                        retrieval_source="keyword",
                    )
                )
            else:
                row = vec_by_id[oid]
                excerpt = str(row["excerpt"] or "")
                merged.append(
                    MindSearchHit(
                        object_id=oid,
                        revision=int(row["revision"]),
                        object_type=str(row["object_type"]),
                        subject_id=str(row["subject_id"]),
                        score=fused_score,
                        dimension=str(row["dimension"] or "dim_unclassified"),
                        excerpt=excerpt,
                        estimated_tokens=max(10, len(excerpt) // 3),
                        retrieval_source="vector",
                    )
                )

        hits = merged[: max(0, int(limit))]
        wm = min(self.watermark(), vector_index.watermark())
        return MindSearchPage(
            status="ok",
            lag=current - wm,
            world_revision=current,
            index_watermark=wm,
            hits=hits,
            total_estimated_tokens=sum(h.estimated_tokens for h in hits),
            query_intent=query,
        )

# 别名导出与类型对齐（最高法统命名规范）
MultidimensionalSearchEngine = WorldSearchIndex
