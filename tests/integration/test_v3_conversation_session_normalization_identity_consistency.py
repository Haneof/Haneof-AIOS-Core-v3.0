"M1 regression: normalized conversation session IDs retain one durable identity."

from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType
from aios_core.errors import AIOSProtocolError
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)
CANONICAL_SESSION = "synthetic-normalized-session"
PADDED_SESSIONS = ("  synthetic-normalized-session  ", "\t synthetic-normalized-session \n")


def _open(db):
    store = SQLiteWorldStore(db)
    ingestor = ConversationIngestor(store, subject_id="synthetic_m1_normalization_owner")
    return store, ingestor


def _commit(ingestor, entrypoint, session_id, *, changed=False):
    user_text = (
        "[SYNTHETIC] changed user input"
        if changed
        else "[SYNTHETIC] stable user input"
    )
    assistant_text = (
        "[SYNTHETIC] changed assistant output"
        if changed
        else "[SYNTHETIC] stable assistant output"
    )
    common = {
        "session_id": session_id,
        "turn_index": 11,
        "occurred_at": NOW,
    }
    if entrypoint == "commit_user_input":
        return ingestor.commit_user_input(**common, user_text=user_text)
    if entrypoint == "commit_assistant_output":
        return ingestor.commit_assistant_output(**common, assistant_text=assistant_text)
    return ingestor.commit_turn(
        **common,
        user_text=user_text,
        assistant_text=assistant_text,
    )


def _expected_observation_count(entrypoint):
    return 2 if entrypoint == "commit_turn" else 1


def _assert_canonical_observations(store, entrypoint, expected_ids):
    observations = store.list_payloads(object_type=ObjectType.OBSERVATION)
    assert len(observations) == _expected_observation_count(entrypoint)
    assert {item["object_id"] for item in observations} == set(expected_ids)
    assert all(
        item["metadata"]["session_id"] == CANONICAL_SESSION
        for item in observations
    )
    assert all(
        item["raw_locator"].startswith(
            f"conversation://synthetic_m1_normalization_owner/{CANONICAL_SESSION}/"
        )
        for item in observations
    )


@pytest.mark.parametrize(
    "entrypoint",
    ("commit_user_input", "commit_assistant_output", "commit_turn"),
)
@pytest.mark.parametrize("padded_session", PADDED_SESSIONS)
def test_equivalent_session_ids_replay_same_identity_after_restart(
    tmp_path,
    entrypoint,
    padded_session,
):
    db = tmp_path / f"{entrypoint}-session-normalization.sqlite"

    store1, ingestor1 = _open(db)
    first = _commit(ingestor1, entrypoint, padded_session)
    assert first.idempotent_replay is False
    assert first.world_revision == 1

    if entrypoint == "commit_turn":
        expected_ids = (
            first.user_observation_id,
            first.assistant_observation_id,
        )
    else:
        expected_ids = (first.observation_id,)

    _assert_canonical_observations(store1, entrypoint, expected_ids)
    first_revision = store1.current_world_revision()
    del ingestor1, store1

    # A fresh process using the canonical spelling must replay the padded write.
    store2, ingestor2 = _open(db)
    replay = _commit(ingestor2, entrypoint, CANONICAL_SESSION)
    assert replay.idempotent_replay is True
    assert replay.world_revision == first.world_revision == first_revision
    if entrypoint == "commit_turn":
        assert replay.user_observation_id == first.user_observation_id
        assert replay.assistant_observation_id == first.assistant_observation_id
    else:
        assert replay.observation_id == first.observation_id
    assert store2.current_world_revision() == first_revision
    _assert_canonical_observations(store2, entrypoint, expected_ids)

    # Different text under another spelling of the same normalized identity
    # must conflict instead of creating a second logical conversation source.
    changed_spelling = (
        PADDED_SESSIONS[1]
        if padded_session == PADDED_SESSIONS[0]
        else PADDED_SESSIONS[0]
    )
    with pytest.raises(AIOSProtocolError):
        _commit(ingester2, entrypoint, changed_spelling, changed=True)

    assert store2.current_world_revision() == first_revision
    _assert_canonical_observations(store2, entrypoint, expected_ids)
