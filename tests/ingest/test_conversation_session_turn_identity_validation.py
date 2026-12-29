"""M1 regression: reject malformed conversation source identity before World writes."""

from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType
from aios_core.ingest.conversation import ConversationIngestor
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)
ENTRYPOINTS = ("commit_user_input", "commit_assistant_output", "commit_turn")
INVALID_SESSIONS = (None, 123, "", "  \t\n")
INVALID_TURNS = (True, False, 3.5, "3", 0, -1)


def _invoke(ingestor, entrypoint, *, session_id, turn_index):
    common = {
        "session_id": session_id,
        "turn_index": turn_index,
        "occurred_at": NOW,
    }
    if entrypoint == "commit_user_input":
        return ingestor.commit_user_input(
            **common,
            user_text="[SYNTHETIC] valid user message",
        )
    if entrypoint == "commit_assistant_output":
        return ingestor.commit_assistant_output(
            **common,
            assistant_text="[SYNTHETIC] valid assistant message",
        )
    return ingestor.commit_turn(
        **common,
        user_text="[SYNTHETIC] valid user message",
        assistant_text="[SYNTHETIC] valid assistant message",
    )


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
@pytest.mark.parametrize("invalid_session", INVALID_SESSIONS)
def test_invalid_session_identity_is_rejected_before_any_world_write(
    tmp_path,
    entrypoint,
    invalid_session,
):
    store = SQLiteWorldStore(tmp_path / "invalid-session.sqlite")
    ingestor = ConversationIngestor(store, subject_id="synthetic_m1_owner")

    with pytest.raises(ValueError, match="session_id must be non-blank text"):
        _invoke(
            ingestor,
            entrypoint,
            session_id=invalid_session,
            turn_index=1,
        )

    assert store.current_world_revision() == 0
    assert store.list_payloads(object_type=ObjectType.OBSERVATION) == []


@pytest.mark.parametrize("entrypoint", ENTRYPOINTS)
@pytest.mark.parametrize("invalid_turn", INVALID_TURNS)
def test_invalid_turn_identity_is_rejected_before_any_world_write(
    tmp_path,
    entrypoint,
    invalid_turn,
):
    store = SQLiteWorldStore(tmp_path / "invalid-turn.sqlite")
    ingestor = ConversationIngestor(store, subject_id="synthetic_m1_owner")

    with pytest.raises(ValueError, match="turn_index must be a positive integer"):
        _invoke(
            ingestor,
            entrypoint,
            session_id="synthetic-session",
            turn_index=invalid_turn,
        )

    assert store.current_world_revision() == 0
    assert store.list_payloads(object_type=ObjectType.OBSERVATION) == []
