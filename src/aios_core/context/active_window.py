"""ActiveRollingWindow: Strict 6-turn streaming rolling context window for AIOS 3.0.

Fulfills 争议六 & 问题一:
- Enforces an ergonomic 5~6 turn bounded front-end active window (<= 1500 tokens).
- When a turn slides out of the active window, it automatically queues for background
  streaming extraction without stalling user-facing dialogue (< 1s first-token latency).
- Each turn is bidirectional-linked to durable Observation records in SQLiteWorldStore.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from typing import TYPE_CHECKING, Any, Sequence

from aios_core.context.budget_policy import resolve_context_budget_policy
from aios_core.context.tokenization import count_text_tokens
from aios_core.contracts.models import ObjectRef
from aios_core.contracts.time import as_utc

if TYPE_CHECKING:
    from aios_core.storage.sqlite_store import SQLiteWorldStore


def _estimate_tokens(text: str) -> int:
    return count_text_tokens(text)


@dataclass(frozen=True, slots=True)
class ActiveTurn:
    turn_index: int
    user_text: str
    user_observation_ref: ObjectRef
    occurred_at: datetime
    assistant_text: str | None = None
    assistant_observation_ref: ObjectRef | None = None
    estimated_tokens: int = 0

    def as_context_turn(self) -> dict[str, Any]:
        return {
            "turn_index": self.turn_index,
            "user_text": self.user_text,
            "user_ref": self.user_observation_ref.model_dump(mode="python"),
            "assistant_text": self.assistant_text,
            "assistant_ref": (
                self.assistant_observation_ref.model_dump(mode="python")
                if self.assistant_observation_ref
                else None
            ),
            "occurred_at": self.occurred_at.isoformat(),
            "estimated_tokens": self.estimated_tokens,
        }


class ActiveRollingWindow:
    """Bounded active dialogue window with automatic slide-out buffering for background extraction.

    Durable Persistence (DEF-003 Remediation):
    When an optional `store` (SQLiteWorldStore) is attached, overflow turns that slide out of
    the front-end active window are immediately persisted into `active_window_overflow_staging`.
    This guarantees that even under wearable power cuts, battery drain, or hard restarts,
    slid-out conversation turns waiting for background extraction are never lost in volatile memory.
    """

    def __init__(
        self,
        *,
        max_active_turns: int | None = None,
        max_token_budget: int | None = None,
        session_id: str = "default_session",
        subject_id: str | None = None,
        store: SQLiteWorldStore | None = None,
    ) -> None:
        # Omitted -> policy (which also honours AIOS_BUDGET_* overrides); an
        # explicit argument still wins.
        policy = resolve_context_budget_policy(
            active_window_max_turns=max_active_turns,
            active_window_token_budget=max_token_budget,
        )
        max_active_turns = policy.active_window_max_turns
        max_token_budget = policy.active_window_token_budget

        if max_active_turns < 1:
            raise ValueError("max_active_turns must be at least 1")
        if max_token_budget < 256:
            raise ValueError("max_token_budget must be at least 256")

        owner = subject_id.strip() if isinstance(subject_id, str) else ""
        if store is not None and not owner:
            raise ValueError("subject_id is required when ActiveRollingWindow uses a store")

        self.max_active_turns = max_active_turns
        self.max_token_budget = max_token_budget
        self.session_id = session_id
        self.subject_id = owner or None
        self.store = store
        self._active_turns: list[ActiveTurn] = []
        self._pending_extract_turns: list[ActiveTurn] = []

        if self.store is not None:
            self._ensure_staging_table()
            self._load_persisted_pending()

    @staticmethod
    def _create_staging_table(conn: Any) -> None:
        conn.execute(
            """
            CREATE TABLE active_window_overflow_staging (
                subject_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                user_text TEXT NOT NULL,
                user_ref_id TEXT NOT NULL,
                user_ref_rev INTEGER NOT NULL,
                assistant_text TEXT,
                assistant_ref_id TEXT,
                assistant_ref_rev INTEGER,
                occurred_at TEXT NOT NULL,
                estimated_tokens INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                staged_at TEXT NOT NULL,
                PRIMARY KEY (subject_id, session_id, turn_index)
            )
            """
        )

    def _legacy_row_owner(self, row: dict[str, Any]) -> str | None:
        """Resolve an old staging row only from two exact, matching Observation pins.

        The text check is essential: the legacy conflict clause could replace text
        without replacing its refs, so ref ownership alone cannot prove the text's
        owner. Anything incomplete or inconsistent remains quarantined.
        """
        if self.store is None:
            return None
        try:
            owners: list[str] = []
            for role in ("user", "assistant"):
                object_id = row.get(f"{role}_ref_id")
                revision = row.get(f"{role}_ref_rev")
                staged_text = row.get(f"{role}_text")
                if (
                    not isinstance(object_id, str)
                    or not object_id
                    or type(revision) is not int
                    or revision < 1
                    or not isinstance(staged_text, str)
                ):
                    return None

                record = self.store.object_revision_record(
                    object_id,
                    revision=revision,
                )
                if record.get("object_type") != "observation":
                    return None
                owner = str(record.get("subject_id") or "").strip()
                if not owner:
                    return None

                payload = self.store.get_payload(object_id, revision=revision)
                metadata = payload.get("metadata")
                if (
                    payload.get("object_id") != object_id
                    or payload.get("object_type") != "observation"
                    or payload.get("subject_id") != owner
                    or not isinstance(payload.get("value"), str)
                    or payload["value"].strip() != staged_text.strip()
                    or not isinstance(metadata, dict)
                    or metadata.get("role") != role
                    or metadata.get("session_id") != row.get("session_id")
                    or metadata.get("turn_index") != row.get("turn_index")
                ):
                    return None
                owners.append(owner)

            if len(owners) != 2 or owners[0] != owners[1]:
                return None
            return owners[0]
        except Exception:
            # Missing, pruned, malformed, or otherwise unverifiable pins never
            # acquire an inferred account owner.
            return None

    def _ensure_staging_table(self) -> None:
        if self.store is None:
            return

        legacy_table = "active_window_overflow_staging_legacy_pre_owner_v1"
        required_legacy_columns = {
            "session_id",
            "turn_index",
            "user_text",
            "user_ref_id",
            "user_ref_rev",
            "assistant_text",
            "assistant_ref_id",
            "assistant_ref_rev",
            "occurred_at",
            "estimated_tokens",
            "status",
            "staged_at",
        }
        with self.store._connection() as conn:
            table = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                ("active_window_overflow_staging",),
            ).fetchone()
            if table is None:
                self._create_staging_table(conn)
                conn.commit()
                return

            info = conn.execute(
                "PRAGMA table_info(active_window_overflow_staging)"
            ).fetchall()
            columns = {row["name"] for row in info}
            if "subject_id" in columns:
                primary_key = [
                    row["name"]
                    for row in sorted(info, key=lambda item: item["pk"])
                    if row["pk"]
                ]
                if primary_key != ["subject_id", "session_id", "turn_index"]:
                    raise RuntimeError(
                        "active-window staging schema is not owner-scoped; refusing to load it"
                    )
                return

            if not required_legacy_columns.issubset(columns):
                raise RuntimeError(
                    "legacy active-window staging schema is incomplete; refusing migration"
                )
            legacy_name_exists = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (legacy_table,),
            ).fetchone()
            if legacy_name_exists is not None:
                raise RuntimeError(
                    "legacy active-window quarantine table already exists; refusing migration"
                )
            legacy_rows = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT session_id, turn_index, user_text, user_ref_id, user_ref_rev,
                           assistant_text, assistant_ref_id, assistant_ref_rev,
                           occurred_at, estimated_tokens, status, staged_at
                    FROM active_window_overflow_staging
                    ORDER BY session_id, turn_index
                    """
                ).fetchall()
            ]

        # Resolve owners using exact pinned World revisions before opening the
        # schema transaction. The subsequent row-snapshot equality check prevents
        # migration if a legacy writer changed staging during this resolution.
        owner_by_key = {
            (row["session_id"], row["turn_index"]): self._legacy_row_owner(row)
            for row in legacy_rows
        }

        with self.store._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            info = conn.execute(
                "PRAGMA table_info(active_window_overflow_staging)"
            ).fetchall()
            current_columns = {row["name"] for row in info}
            if "subject_id" in current_columns:
                conn.commit()
                return
            current_rows = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT session_id, turn_index, user_text, user_ref_id, user_ref_rev,
                           assistant_text, assistant_ref_id, assistant_ref_rev,
                           occurred_at, estimated_tokens, status, staged_at
                    FROM active_window_overflow_staging
                    ORDER BY session_id, turn_index
                    """
                ).fetchall()
            ]
            if current_rows != legacy_rows:
                conn.rollback()
                raise RuntimeError(
                    "legacy active-window staging changed during owner resolution; refusing migration"
                )

            conn.execute(
                "ALTER TABLE active_window_overflow_staging "
                f"RENAME TO {legacy_table}"
            )
            self._create_staging_table(conn)
            for row in legacy_rows:
                owner = owner_by_key.get((row["session_id"], row["turn_index"]))
                if not owner:
                    # The pre-owner row remains only in the legacy quarantine
                    # table and is never restored to any account.
                    continue
                conn.execute(
                    """
                    INSERT INTO active_window_overflow_staging (
                        subject_id, session_id, turn_index, user_text,
                        user_ref_id, user_ref_rev, assistant_text,
                        assistant_ref_id, assistant_ref_rev, occurred_at,
                        estimated_tokens, status, staged_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        owner,
                        row["session_id"],
                        row["turn_index"],
                        row["user_text"],
                        row["user_ref_id"],
                        row["user_ref_rev"],
                        row["assistant_text"],
                        row["assistant_ref_id"],
                        row["assistant_ref_rev"],
                        row["occurred_at"],
                        row["estimated_tokens"],
                        row["status"],
                        row["staged_at"],
                    ),
                )
            conn.commit()

    def _load_persisted_pending(self) -> None:
        if self.store is None:
            return
        with self.store._connection() as conn:
            cur = conn.execute(
                """
                SELECT session_id, turn_index, user_text, user_ref_id, user_ref_rev,
                       assistant_text, assistant_ref_id, assistant_ref_rev,
                       occurred_at, estimated_tokens
                FROM active_window_overflow_staging
                WHERE subject_id = ? AND session_id = ? AND status = 'pending'
                ORDER BY turn_index ASC
                """,
                (self.subject_id, self.session_id),
            )
            for row in cur.fetchall():
                user_ref = ObjectRef(object_id=row["user_ref_id"], revision=row["user_ref_rev"])
                assistant_ref = (
                    ObjectRef(object_id=row["assistant_ref_id"], revision=row["assistant_ref_rev"])
                    if row["assistant_ref_id"]
                    else None
                )
                dt = datetime.fromisoformat(row["occurred_at"])
                turn = ActiveTurn(
                    turn_index=row["turn_index"],
                    user_text=row["user_text"],
                    user_observation_ref=user_ref,
                    occurred_at=dt,
                    assistant_text=row["assistant_text"],
                    assistant_observation_ref=assistant_ref,
                    estimated_tokens=row["estimated_tokens"],
                )
                self._pending_extract_turns.append(turn)

    def _persist_evicted_turn(self, turn: ActiveTurn) -> None:
        if self.store is None:
            return
        with self.store._connection() as conn:
            conn.execute(
                """
                INSERT INTO active_window_overflow_staging (
                    subject_id, session_id, turn_index, user_text,
                    user_ref_id, user_ref_rev, assistant_text,
                    assistant_ref_id, assistant_ref_rev, occurred_at,
                    estimated_tokens, status, staged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                ON CONFLICT(subject_id, session_id, turn_index) DO UPDATE SET
                    user_text = excluded.user_text,
                    assistant_text = excluded.assistant_text,
                    status = 'pending',
                    staged_at = excluded.staged_at
                """,
                (
                    self.subject_id,
                    self.session_id,
                    turn.turn_index,
                    turn.user_text,
                    turn.user_observation_ref.object_id,
                    turn.user_observation_ref.revision or 1,
                    turn.assistant_text,
                    turn.assistant_observation_ref.object_id if turn.assistant_observation_ref else None,
                    turn.assistant_observation_ref.revision if turn.assistant_observation_ref else None,
                    turn.occurred_at.isoformat(),
                    turn.estimated_tokens,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    @property
    def active_turns(self) -> list[ActiveTurn]:
        return list(self._active_turns)

    @property
    def pending_extract_turns(self) -> list[ActiveTurn]:
        return list(self._pending_extract_turns)

    def total_active_tokens(self) -> int:
        return sum(t.estimated_tokens for t in self._active_turns)

    def record_turn(
        self,
        *,
        turn_index: int,
        user_text: str,
        user_observation_ref: ObjectRef,
        occurred_at: datetime,
        assistant_text: str | None = None,
        assistant_observation_ref: ObjectRef | None = None,
    ) -> tuple[ActiveTurn, list[ActiveTurn]]:
        """Record a completed or in-progress turn and slide out overflow turns if budget exceeded."""
        dt = as_utc(occurred_at, "occurred_at")

        if user_observation_ref.revision is None or user_observation_ref.revision < 1:
            raise ValueError("user_observation_ref requires pinned revision")
        if assistant_observation_ref is not None:
            if assistant_observation_ref.revision is None or assistant_observation_ref.revision < 1:
                raise ValueError("assistant_observation_ref requires pinned revision")

        est_tokens = _estimate_tokens(user_text) + _estimate_tokens(assistant_text or "")

        turn = ActiveTurn(
            turn_index=turn_index,
            user_text=user_text.strip(),
            user_observation_ref=user_observation_ref,
            occurred_at=dt,
            assistant_text=assistant_text.strip() if assistant_text else None,
            assistant_observation_ref=assistant_observation_ref,
            estimated_tokens=est_tokens,
        )

        self._active_turns.append(turn)

        # Enforce bounds: max turns limit and token budget limit
        slid_out: list[ActiveTurn] = []

        while len(self._active_turns) > self.max_active_turns:
            evicted = self._active_turns.pop(0)
            slid_out.append(evicted)
            self._pending_extract_turns.append(evicted)
            self._persist_evicted_turn(evicted)

        while self.total_active_tokens() > self.max_token_budget and len(self._active_turns) > 1:
            evicted = self._active_turns.pop(0)
            slid_out.append(evicted)
            self._pending_extract_turns.append(evicted)
            self._persist_evicted_turn(evicted)

        return turn, slid_out

    def ack_extracted(self, turn_indices: Sequence[int]) -> int:
        """Acknowledge turns that have been extracted and condensed into summaries by background workers."""
        ack_set = set(turn_indices)
        original_count = len(self._pending_extract_turns)
        self._pending_extract_turns = [
            t for t in self._pending_extract_turns if t.turn_index not in ack_set
        ]
        if self.store is not None:
            with self.store._connection() as conn:
                for idx in ack_set:
                    conn.execute(
                        "UPDATE active_window_overflow_staging SET status = 'extracted' "
                        "WHERE subject_id = ? AND session_id = ? AND turn_index = ?",
                        (self.subject_id, self.session_id, idx),
                    )
                conn.commit()
        return original_count - len(self._pending_extract_turns)

    def get_context_slice(self) -> list[dict[str, Any]]:
        """Produce the context slice representation ready for ModelContextBundle."""
        return [t.as_context_turn() for t in self._active_turns]
