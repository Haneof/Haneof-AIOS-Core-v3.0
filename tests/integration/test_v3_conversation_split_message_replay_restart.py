"""M1 regression: split conversation ingestion exact replay across clean restarts."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import ObjectType
from aios_core.errors import AIOSProtocolError
from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)


def _open(db):
    store = SQLiteWorldStore(db)
    return store, ConversationIngestor(store, subject_id="synthetic_m1_owner")


def test_split_user_and_assistant_messages_replay_exactly_after_restart(tmp_path):
    db = tmp_path / "split-conversation-replay.sqlite"
    session_id = "synthetic-m1-split-replay"
    user_text = "[SYNTHETIC] persist user input before inference"
    assistant_text = "[SYNTHETIC] persist assistant output after inference"

    # First process: user input is independently durable before assistant output.
    store1, ingest1 = _open(db)
    user_first = ingest1.commit_user_input(
        session_id=session_id, turn_index=7, user_text=user_text, occurred_at=NOW
    )
    assert user_first.idempotent_replay is False
    assert user_first.world_revision == 1
    payloads = store1.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(payloads) == 1
    assert payloads[0]["metadata"]["role"] == "user"
    assert payloads[0]["value"] == user_text
    del ingest1, store1

    # Second process: exact user replay must return the original write.
    store2, ingest2 = _open(db)
    user_replay = ingest2.commit_user_input(
        session_id=session_id, turn_index=7, user_text=user_text, occurred_at=NOW
    )
    assert user_replay.observation_id == user_first.observation_id
    assert user_replay.world_revision == user_first.world_revision == 1
    assert user_replay.idempotent_replay is True
    assert store2.current_world_revision() == 1

    # Same role/turn identity with changed content must fail closed.
    with pytest.raises(AIOSProtocolError):
        ingest2.commit_user_input(
            session_id=session_id,
            turn_index=7,
            user_text="[SYNTHETIC] changed user input",
            occurred_at=NOW,
        )
    assert store2.current_world_revision() == 1

    assistant_first = ingest2.commit_assistant_output(
        session_id=session_id,
        turn_index=7,
        assistant_text=assistant_text,
        occurred_at=NOW + timedelta(seconds=1),
    )
    assert assistant_first.idempotent_replay is False
    assert assistant_first.world_revision == 2
    assert store2.current_world_revision() == 2
    del ingest2, store2

    # Third process: assistant exact replay must not write another revision.
    store3, ingest3 = _open(db)
    assistant_replay = ingest3.commit_assistant_output(
        session_id=session_id,
        turn_index=7,
        assistant_text=assistant_text,
        occurred_at=NOW + timedelta(seconds=1),
    )
    assert assistant_replay.observation_id == assistant_first.observation_id
    assert assistant_replay.world_revision == assistant_first.world_revision == 2
    assert assistant_replay.idempotent_replay is True
    assert store3.current_world_revision() == 2

    with pytest.raises(AIOSProtocolError):
        ingest3.commit_assistant_output(
            session_id=session_id,
            turn_index=7,
            assistant_text="[SYNTHETIC] changed assistant output",
            occurred_at=NOW + timedelta(seconds=1),
        )
    assert store3.current_world_revision() == 2

    payloads = store3.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(payloads) == 2
    by_role = {item["metadata"]["role"]: item for item in payloads}
    assert set(by_role) == {"user", "assistant"}
    assert by_role["user"]["object_id"] == user_first.observation_id
    assert by_role["assistant"]["object_id"] == assistant_first.observation_id
    assert all(item["metadata"]["dimension"] == INTERACTION_DIMENSION for item in payloads)
    assert all(item["metadata"]["session_id"] == session_id for item in payloads)
    assert all(item["metadata"]["turn_index"] == 7 for item in payloads)
