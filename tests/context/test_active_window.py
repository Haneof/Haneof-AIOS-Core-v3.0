from datetime import datetime, timedelta, timezone
import pytest

from aios_core.context.active_window import ActiveRollingWindow
from aios_core.contracts.models import ObjectRef
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 10, 19, 10, 0, tzinfo=timezone.utc)


def test_record_turn_within_bound():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)

    for i in range(1, 4):
        turn, slid_out = win.record_turn(
            turn_index=i,
            user_text=f"用户第 {i} 句话",
            user_observation_ref=ObjectRef(object_id=f"obs_user_{i}", revision=1),
            assistant_text=f"助手第 {i} 句回复",
            assistant_observation_ref=ObjectRef(object_id=f"obs_asst_{i}", revision=1),
            occurred_at=NOW + timedelta(minutes=i),
        )
        assert turn.turn_index == i
        assert len(slid_out) == 0

    assert len(win.active_turns) == 3
    assert len(win.pending_extract_turns) == 0

    context_slice = win.get_context_slice()
    assert len(context_slice) == 3
    assert context_slice[0]["user_text"] == "用户第 1 句话"


def test_slide_out_when_turn_limit_exceeded():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)

    # Record 8 turns
    all_slid_out = []
    for i in range(1, 9):
        _, slid = win.record_turn(
            turn_index=i,
            user_text=f"问题 {i}",
            user_observation_ref=ObjectRef(object_id=f"obs_u_{i}", revision=1),
            assistant_text=f"答案 {i}",
            assistant_observation_ref=ObjectRef(object_id=f"obs_a_{i}", revision=1),
            occurred_at=NOW + timedelta(minutes=i),
        )
        all_slid_out.extend(slid)

    # Max turns is 6, so turns 1 and 2 must have slid out
    assert len(win.active_turns) == 6
    assert win.active_turns[0].turn_index == 3
    assert win.active_turns[-1].turn_index == 8

    assert len(all_slid_out) == 2
    assert all_slid_out[0].turn_index == 1
    assert all_slid_out[1].turn_index == 2

    assert len(win.pending_extract_turns) == 2

    # Acknowledge extraction
    acked = win.ack_extracted([1])
    assert acked == 1
    assert len(win.pending_extract_turns) == 1
    assert win.pending_extract_turns[0].turn_index == 2

    acked2 = win.ack_extracted([2])
    assert acked2 == 1
    assert len(win.pending_extract_turns) == 0


def test_token_budget_overflow_eviction():
    # Strict 300 token budget
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=300)

    # Turn 1: 50 tokens
    win.record_turn(
        turn_index=1,
        user_text="短问题",
        user_observation_ref=ObjectRef(object_id="obs_u_1", revision=1),
        occurred_at=NOW,
    )

    # CJK-heavy text; the canonical CJK-aware estimate is well above the 300-token budget.
    long_text = "这是一段非常冗长的回复内容。" * 100
    _, slid_out = win.record_turn(
        turn_index=2,
        user_text="长问题",
        user_observation_ref=ObjectRef(object_id="obs_u_2", revision=1),
        assistant_text=long_text,
        assistant_observation_ref=ObjectRef(object_id="obs_a_2", revision=1),
        occurred_at=NOW + timedelta(minutes=1),
    )

    # Turn 1 must be evicted to prevent exceeding budget
    assert len(slid_out) >= 1
    assert slid_out[0].turn_index == 1
    assert len(win.active_turns) == 1
    assert win.active_turns[0].turn_index == 2


def test_pinned_revision_enforcement():
    win = ActiveRollingWindow()

    # Unpinned user observation ref raises ValueError
    with pytest.raises(ValueError, match="user_observation_ref requires pinned revision"):
        win.record_turn(
            turn_index=1,
            user_text="你好",
            user_observation_ref=ObjectRef(object_id="obs_u_1"),  # unpinned
            occurred_at=NOW,
        )


def _seed_conversation_turn(
    store,
    *,
    subject_id,
    session_id,
    turn_index,
    user_text,
    assistant_text,
):
    return ConversationIngestor(store, subject_id=subject_id).commit_turn(
        session_id=session_id,
        turn_index=turn_index,
        user_text=user_text,
        assistant_text=assistant_text,
        occurred_at=NOW + timedelta(minutes=turn_index),
    )


def _record_seeded_turn(window, commit, *, turn_index, user_text, assistant_text):
    window.record_turn(
        turn_index=turn_index,
        user_text=user_text,
        user_observation_ref=ObjectRef(
            object_id=commit.user_observation_id,
            revision=1,
        ),
        assistant_text=assistant_text,
        assistant_observation_ref=ObjectRef(
            object_id=commit.assistant_observation_id,
            revision=1,
        ),
        occurred_at=NOW + timedelta(minutes=turn_index),
    )


def _create_legacy_staging_table(store):
    with store._connection() as conn:
        conn.execute(
            """
            CREATE TABLE active_window_overflow_staging (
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
                PRIMARY KEY (session_id, turn_index)
            )
            """
        )
        conn.commit()


def _insert_legacy_staging_row(
    store,
    *,
    session_id,
    turn_index,
    user_text,
    user_ref,
    assistant_text,
    assistant_ref,
):
    with store._connection() as conn:
        conn.execute(
            """
            INSERT INTO active_window_overflow_staging (
                session_id, turn_index, user_text, user_ref_id, user_ref_rev,
                assistant_text, assistant_ref_id, assistant_ref_rev,
                occurred_at, estimated_tokens, status, staged_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                session_id,
                turn_index,
                user_text,
                user_ref.object_id,
                user_ref.revision,
                assistant_text,
                assistant_ref.object_id if assistant_ref else None,
                assistant_ref.revision if assistant_ref else None,
                NOW.isoformat(),
                12,
                NOW.isoformat(),
            ),
        )
        conn.commit()


def test_store_backed_active_window_requires_an_explicit_owner(tmp_path):
    store = SQLiteWorldStore(tmp_path / "missing-owner.sqlite")
    with pytest.raises(
        ValueError,
        match="subject_id is required when ActiveRollingWindow uses a store",
    ):
        ActiveRollingWindow(session_id="synthetic-shared-session", store=store)


def test_shared_world_same_session_and_turn_are_owner_isolated(tmp_path):
    store = SQLiteWorldStore(tmp_path / "shared-world-owner-isolation.sqlite")
    session_id = "synthetic-shared-session"
    windows = {}

    for owner, prefix in (("account_a", "A"), ("account_b", "B")):
        commits = [
            _seed_conversation_turn(
                store,
                subject_id=owner,
                session_id=session_id,
                turn_index=index,
                user_text=f"synthetic_test_only {prefix} user turn {index}",
                assistant_text=f"synthetic_test_only {prefix} assistant turn {index}",
            )
            for index in (1, 2)
        ]
        window = ActiveRollingWindow(
            max_active_turns=1,
            max_token_budget=1500,
            session_id=session_id,
            subject_id=owner,
            store=store,
        )
        for index, commit in enumerate(commits, start=1):
            _record_seeded_turn(
                window,
                commit,
                turn_index=index,
                user_text=f"synthetic_test_only {prefix} user turn {index}",
                assistant_text=f"synthetic_test_only {prefix} assistant turn {index}",
            )
        assert [turn.turn_index for turn in window.pending_extract_turns] == [1]
        windows[owner] = window

    # Both accounts may use the same SQLite file, session id, and turn index.
    # Their rows must coexist rather than overwrite one another.
    with store._connection() as conn:
        rows = conn.execute(
            """
            SELECT subject_id, session_id, turn_index, user_text, status
            FROM active_window_overflow_staging
            WHERE session_id=? AND turn_index=1
            ORDER BY subject_id
            """,
            (session_id,),
        ).fetchall()
    assert [(row["subject_id"], row["user_text"], row["status"]) for row in rows] == [
        ("account_a", "synthetic_test_only A user turn 1", "pending"),
        ("account_b", "synthetic_test_only B user turn 1", "pending"),
    ]

    # Restart both windows from the same database; each sees only its own row.
    restored_a = ActiveRollingWindow(
        session_id=session_id,
        subject_id="account_a",
        store=store,
    )
    restored_b = ActiveRollingWindow(
        session_id=session_id,
        subject_id="account_b",
        store=store,
    )
    assert [turn.user_text for turn in restored_a.pending_extract_turns] == [
        "synthetic_test_only A user turn 1"
    ]
    assert [turn.user_text for turn in restored_b.pending_extract_turns] == [
        "synthetic_test_only B user turn 1"
    ]

    # Acknowledging account A's turn must not acknowledge account B's same
    # session/turn identity.
    assert restored_a.ack_extracted([1]) == 1
    with store._connection() as conn:
        statuses = {
            row["subject_id"]: row["status"]
            for row in conn.execute(
                """
                SELECT subject_id, status
                FROM active_window_overflow_staging
                WHERE session_id=? AND turn_index=1
                """,
                (session_id,),
            ).fetchall()
        }
    assert statuses == {"account_a": "extracted", "account_b": "pending"}
    assert [turn.turn_index for turn in restored_b.pending_extract_turns] == [1]


def test_same_owner_different_sessions_restore_only_the_matching_session(tmp_path):
    store = SQLiteWorldStore(tmp_path / "same-owner-session-isolation.sqlite")
    owner = "account_local"
    for session_id in ("synthetic-session-one", "synthetic-session-two"):
        commits = [
            _seed_conversation_turn(
                store,
                subject_id=owner,
                session_id=session_id,
                turn_index=index,
                user_text=f"synthetic_test_only {session_id} user {index}",
                assistant_text=f"synthetic_test_only {session_id} assistant {index}",
            )
            for index in (1, 2)
        ]
        window = ActiveRollingWindow(
            max_active_turns=1,
            max_token_budget=1500,
            session_id=session_id,
            subject_id=owner,
            store=store,
        )
        for index, commit in enumerate(commits, start=1):
            _record_seeded_turn(
                window,
                commit,
                turn_index=index,
                user_text=f"synthetic_test_only {session_id} user {index}",
                assistant_text=f"synthetic_test_only {session_id} assistant {index}",
            )

    restored_one = ActiveRollingWindow(
        session_id="synthetic-session-one",
        subject_id=owner,
        store=store,
    )
    restored_two = ActiveRollingWindow(
        session_id="synthetic-session-two",
        subject_id=owner,
        store=store,
    )
    assert [turn.user_text for turn in restored_one.pending_extract_turns] == [
        "synthetic_test_only synthetic-session-one user 1"
    ]
    assert [turn.user_text for turn in restored_two.pending_extract_turns] == [
        "synthetic_test_only synthetic-session-two user 1"
    ]


def test_legacy_staging_migrates_only_two_matching_pinned_observation_owners(tmp_path):
    store = SQLiteWorldStore(tmp_path / "legacy-staging-owner-migration.sqlite")
    session_id = "synthetic-legacy-valid"
    commit = _seed_conversation_turn(
        store,
        subject_id="legacy_owner",
        session_id=session_id,
        turn_index=1,
        user_text="synthetic_test_only legacy pinned user text",
        assistant_text="synthetic_test_only legacy pinned assistant text",
    )
    _create_legacy_staging_table(store)
    _insert_legacy_staging_row(
        store,
        session_id=session_id,
        turn_index=1,
        user_text="synthetic_test_only legacy pinned user text",
        user_ref=ObjectRef(object_id=commit.user_observation_id, revision=1),
        assistant_text="synthetic_test_only legacy pinned assistant text",
        assistant_ref=ObjectRef(object_id=commit.assistant_observation_id, revision=1),
    )

    restored = ActiveRollingWindow(
        session_id=session_id,
        subject_id="legacy_owner",
        store=store,
    )
    other_account = ActiveRollingWindow(
        session_id=session_id,
        subject_id="other_account",
        store=store,
    )
    assert [turn.user_text for turn in restored.pending_extract_turns] == [
        "synthetic_test_only legacy pinned user text"
    ]
    assert other_account.pending_extract_turns == []
    with store._connection() as conn:
        migrated = conn.execute(
            """
            SELECT subject_id, session_id, turn_index
            FROM active_window_overflow_staging
            """
        ).fetchall()
        quarantined = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM active_window_overflow_staging_legacy_pre_owner_v1
            """
        ).fetchone()["count"]
    assert [(row["subject_id"], row["session_id"], row["turn_index"]) for row in migrated] == [
        ("legacy_owner", session_id, 1)
    ]
    # The immutable pre-owner snapshot is retained separately, never queried
    # by the runtime restore path.
    assert quarantined == 1


def test_legacy_staging_with_mixed_owners_or_overwritten_text_is_quarantined(tmp_path):
    store = SQLiteWorldStore(tmp_path / "legacy-staging-quarantine.sqlite")
    cross_session = "synthetic-legacy-cross-owner"
    same_owner_session = "synthetic-legacy-overwritten-text"
    missing_assistant_session = "synthetic-legacy-missing-assistant"
    owner_a_cross = _seed_conversation_turn(
        store,
        subject_id="account_a",
        session_id=cross_session,
        turn_index=1,
        user_text="synthetic_test_only account A user",
        assistant_text="synthetic_test_only account A assistant",
    )
    owner_b_cross = _seed_conversation_turn(
        store,
        subject_id="account_b",
        session_id=cross_session,
        turn_index=1,
        user_text="synthetic_test_only account B user",
        assistant_text="synthetic_test_only account B assistant",
    )
    owner_a_overwritten = _seed_conversation_turn(
        store,
        subject_id="account_a",
        session_id=same_owner_session,
        turn_index=1,
        user_text="synthetic_test_only original pinned account A user",
        assistant_text="synthetic_test_only original pinned account A assistant",
    )
    owner_a_missing = _seed_conversation_turn(
        store,
        subject_id="account_a",
        session_id=missing_assistant_session,
        turn_index=1,
        user_text="synthetic_test_only missing assistant user",
        assistant_text="synthetic_test_only missing assistant output",
    )

    _create_legacy_staging_table(store)
    _insert_legacy_staging_row(
        store,
        session_id=cross_session,
        turn_index=1,
        user_text="synthetic_test_only account A user",
        user_ref=ObjectRef(object_id=owner_a_cross.user_observation_id, revision=1),
        assistant_text="synthetic_test_only account B assistant",
        assistant_ref=ObjectRef(object_id=owner_b_cross.assistant_observation_id, revision=1),
    )
    _insert_legacy_staging_row(
        store,
        session_id=same_owner_session,
        turn_index=1,
        user_text="synthetic_test_only overwritten account B text",
        user_ref=ObjectRef(object_id=owner_a_overwritten.user_observation_id, revision=1),
        assistant_text="synthetic_test_only original pinned account A assistant",
        assistant_ref=ObjectRef(object_id=owner_a_overwritten.assistant_observation_id, revision=1),
    )
    _insert_legacy_staging_row(
        store,
        session_id=missing_assistant_session,
        turn_index=1,
        user_text="synthetic_test_only missing assistant user",
        user_ref=ObjectRef(object_id=owner_a_missing.user_observation_id, revision=1),
        assistant_text=None,
        assistant_ref=None,
    )

    restored_a = ActiveRollingWindow(
        session_id=cross_session,
        subject_id="account_a",
        store=store,
    )
    restored_b = ActiveRollingWindow(
        session_id=cross_session,
        subject_id="account_b",
        store=store,
    )
    assert restored_a.pending_extract_turns == []
    assert restored_b.pending_extract_turns == []
    assert ActiveRollingWindow(
        session_id=same_owner_session,
        subject_id="account_a",
        store=store,
    ).pending_extract_turns == []
    assert ActiveRollingWindow(
        session_id=missing_assistant_session,
        subject_id="account_a",
        store=store,
    ).pending_extract_turns == []

    with store._connection() as conn:
        new_rows = conn.execute(
            "SELECT COUNT(*) AS count FROM active_window_overflow_staging"
        ).fetchone()["count"]
        old_rows = conn.execute(
            "SELECT COUNT(*) AS count FROM active_window_overflow_staging_legacy_pre_owner_v1"
        ).fetchone()["count"]
    assert new_rows == 0
    assert old_rows == 3


def test_cjk_text_budget_evicts_only_oldest_turns_at_the_1500_threshold():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)
    slid_indices = []

    for turn_index in range(1, 7):
        turn, slid_out = win.record_turn(
            turn_index=turn_index,
            user_text="汉" * 250,
            user_observation_ref=ObjectRef(
                object_id=f"cjk_user_{turn_index}", revision=1
            ),
            assistant_text="字" * 250,
            assistant_observation_ref=ObjectRef(
                object_id=f"cjk_assistant_{turn_index}", revision=1
            ),
            occurred_at=NOW + timedelta(minutes=turn_index),
        )
        assert turn.estimated_tokens == 350
        slid_indices.extend(item.turn_index for item in slid_out)

    assert slid_indices == [1, 2]
    assert [turn.turn_index for turn in win.active_turns] == [3, 4, 5, 6]
    assert win.total_active_tokens() == 1400


def test_ascii_text_at_exactly_1500_tokens_is_not_evicted():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)

    for turn_index in range(1, 7):
        _, slid_out = win.record_turn(
            turn_index=turn_index,
            user_text="u" * 500,
            user_observation_ref=ObjectRef(
                object_id=f"ascii_user_{turn_index}", revision=1
            ),
            assistant_text="a" * 500,
            assistant_observation_ref=ObjectRef(
                object_id=f"ascii_assistant_{turn_index}", revision=1
            ),
            occurred_at=NOW + timedelta(minutes=turn_index),
        )
        assert slid_out == []

    assert [turn.turn_index for turn in win.active_turns] == [1, 2, 3, 4, 5, 6]
    assert win.total_active_tokens() == 1500


def test_mixed_cjk_ascii_text_uses_mixed_rates_and_oldest_first_eviction():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)
    user_text = "汉" * 100 + "u" * 400
    assistant_text = "a" * 400 + "字" * 100
    slid_indices = []

    for turn_index in range(1, 6):
        turn, slid_out = win.record_turn(
            turn_index=turn_index,
            user_text=user_text,
            user_observation_ref=ObjectRef(
                object_id=f"mixed_user_{turn_index}", revision=1
            ),
            assistant_text=assistant_text,
            assistant_observation_ref=ObjectRef(
                object_id=f"mixed_assistant_{turn_index}", revision=1
            ),
            occurred_at=NOW + timedelta(minutes=turn_index),
        )
        assert turn.estimated_tokens == 340
        slid_indices.extend(item.turn_index for item in slid_out)

    assert slid_indices == [1]
    assert [turn.turn_index for turn in win.active_turns] == [2, 3, 4, 5]
    assert win.total_active_tokens() == 1360


def test_single_oversized_newest_turn_is_retained_complete_without_truncation():
    win = ActiveRollingWindow(max_active_turns=6, max_token_budget=1500)
    user_text = "u" * 7000
    assistant_text = "a" * 7000

    turn, slid_out = win.record_turn(
        turn_index=1,
        user_text=user_text,
        user_observation_ref=ObjectRef(object_id="oversized_user", revision=1),
        assistant_text=assistant_text,
        assistant_observation_ref=ObjectRef(
            object_id="oversized_assistant", revision=1
        ),
        occurred_at=NOW,
    )

    assert turn.estimated_tokens == 3500
    assert slid_out == []
    assert len(win.active_turns) == 1
    assert win.active_turns[0].user_text == user_text
    assert win.active_turns[0].assistant_text == assistant_text
    assert win.total_active_tokens() == 3500
    assert win.pending_extract_turns == []


def test_separate_account_local_stores_with_same_session_id_remain_isolated(tmp_path):
    session_id = "synthetic_same_device_session_id"
    accounts = (
        (
            "account_a",
            "A",
            SQLiteWorldStore(tmp_path / "account_a.sqlite"),
        ),
        (
            "account_b",
            "B",
            SQLiteWorldStore(tmp_path / "account_b.sqlite"),
        ),
    )

    for owner, prefix, store in accounts:
        commits = [
            _seed_conversation_turn(
                store,
                subject_id=owner,
                session_id=session_id,
                turn_index=turn_index,
                user_text=f"synthetic_test_only {prefix} local user {turn_index}",
                assistant_text=f"synthetic_test_only {prefix} local assistant {turn_index}",
            )
            for turn_index in (1, 2)
        ]
        window = ActiveRollingWindow(
            max_active_turns=1,
            max_token_budget=1500,
            session_id=session_id,
            subject_id=owner,
            store=store,
        )
        for turn_index, commit in enumerate(commits, start=1):
            _record_seeded_turn(
                window,
                commit,
                turn_index=turn_index,
                user_text=f"synthetic_test_only {prefix} local user {turn_index}",
                assistant_text=f"synthetic_test_only {prefix} local assistant {turn_index}",
            )

        assert [turn.turn_index for turn in window.active_turns] == [2]
        assert [turn.user_text for turn in window.pending_extract_turns] == [
            f"synthetic_test_only {prefix} local user 1"
        ]

        restored = ActiveRollingWindow(
            session_id=session_id,
            subject_id=owner,
            store=store,
        )
        assert [turn.user_text for turn in restored.pending_extract_turns] == [
            f"synthetic_test_only {prefix} local user 1"
        ]
        # Active turns are intentionally in-memory; only pending extraction is restored.

