"""M1 regression: identical session/turn coordinates remain owner-isolated."""

from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType
from aios_core.errors import AIOSProtocolError
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)
SESSION_ID = "synthetic-shared-session"
TURN_INDEX = 19


def _open(db, owner):
    store = SQLiteWorldStore(db)
    return store, ConversationIngestor(store, subject_id=owner)


def _commit(ingestor, owner, *, changed=False):
    suffix = "changed" if changed else "stable"
    return ingestor.commit_turn(
        session_id=SESSION_ID,
        turn_index=TURN_INDEX,
        user_text=f"[SYNTHETIC] {owner} {suffix} user message",
        assistant_text=f"[SYNTHETIC] {owner} {suffix} assistant message",
        occurred_at=NOW,
    )


def test_same_session_turn_identity_is_isolated_across_owners_after_restart(tmp_path):
    db = tmp_path / "cross-owner-conversation-identity.sqlite"
    owner_a = "synthetic_m1_owner_a"
    owner_b = "synthetic_m1_owner_b"

    store_a, ingest_a = _open(db, owner_a)
    first_a = _commit(ingest_a, owner_a)
    assert first_a.idempotent_replay is False
    assert first_a.world_revision == 1
    del ingest_a, store_a

    store_b, ingest_b = _open(db, owner_b)
    first_b = _commit(ingest_b, owner_b)
    assert first_b.idempotent_replay is False
    assert first_b.world_revision == 2
    assert {
        first_a.user_observation_id,
        first_a.assistant_observation_id,
    }.isdisjoint({
        first_b.user_observation_id,
        first_b.assistant_observation_id,
    })
    del ingest_b, store_b

    # Reopen the same world and replay in reverse owner order.
    store, ingest_b = _open(db, owner_b)
    replay_b = _commit(ingest_b, owner_b)
    assert replay_b.idempotent_replay is True
    assert replay_b.world_revision == first_b.world_revision == 2
    assert replay_b.user_observation_id == first_b.user_observation_id
    assert replay_b.assistant_observation_id == first_b.assistant_observation_id
    del ingest_b

    ingest_a = ConversationIngestor(store, subject_id=owner_a)
    replay_a = _commit(ingest_a, owner_a)
    assert replay_a.idempotent_replay is True
    assert replay_a.world_revision == first_a.world_revision == 1
    assert replay_a.user_observation_id == first_a.user_observation_id
    assert replay_a.assistant_observation_id == first_a.assistant_observation_id
    assert store.current_world_revision() == 2

    with pytest.raises(AIOSProtocolError):
        _commit(ingest_a, owner_a, changed=True)

    # A's rejected mutation must not poison B's independent replay identity.
    replay_b_again = _commit(ingest_b := ConversationIngestor(store, subject_id=owner_b), owner_b)
    assert replay_b_again.idempotent_replay is True
    assert replay_b_again.user_observation_id == first_b.user_observation_id
    assert replay_b_again.assistant_observation_id == first_b.assistant_observation_id
    assert store.current_world_revision() == 2

    observations = store.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(observations) == 4
    by_owner = {}
    for item in observations:
        by_owner.setdefault(item["subject_id"], []).append(item)
        assert item["metadata"]["session_id"] == SESSION_ID
        assert item["metadata"]["turn_index"] == TURN_INDEX
        assert item["raw_locator"].startswith(
            f"conversation://{item['subject_id']}/{SESSION_ID}/{TURN_INDEX}/"
        )

    assert set(by_owner) == {owner_a, owner_b}
    assert len(by_owner[owner_a]) == len(by_owner[owner_b]) == 2
    assert {item["metadata"]["role"] for item in by_owner[owner_a]} == {
        "user", "assistant"
    }
    assert {item["metadata"]["role"] for item in by_owner[owner_b]} == {
        "user", "assistant"
    }
    assert all(owner_a in item["value"] for item in by_owner[owner_a])
    assert all(owner_b in item["value"] for item in by_owner[owner_b])
