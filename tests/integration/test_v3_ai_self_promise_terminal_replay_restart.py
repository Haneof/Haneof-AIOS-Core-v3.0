"""M7 regression: exact terminal Promise transition replay after SQLite restart."""
from datetime import datetime, timedelta, timezone

import pytest

from aios_core.cognition.ai_self import AISelfMindTracker, PromiseStatus
from aios_core.storage.sqlite_store import SQLiteWorldStore


@pytest.mark.parametrize("transition", ["fulfill", "cancel"])
def test_exact_terminal_promise_replay_after_restart_is_write_free(tmp_path, transition):
    db = tmp_path / f"promise-terminal-replay-{transition}.sqlite"
    committed_at = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    transitioned_at = committed_at + timedelta(hours=1)
    description = f"[SYNTHETIC] M7 {transition} terminal replay after restart"
    transition_text = f"[SYNTHETIC] exact {transition} request"

    store = SQLiteWorldStore(db)
    tracker = AISelfMindTracker(store=store, user_subject_id="user_A")
    promise = tracker.record_promise(
        description=description,
        committed_at=committed_at,
    )
    initial_payload = store.get_payload(promise.promise_id, revision=1)
    assert initial_payload["metadata"]["ai_self_owner_id"] == "user_A"
    if transition == "fulfill":
        first = tracker.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note=transition_text,
            fulfilled_at=transitioned_at,
        )
        terminal_status = PromiseStatus.FULFILLED
    else:
        first = tracker.cancel_promise(
            promise_id=promise.promise_id,
            cancellation_reason=transition_text,
            cancelled_at=transitioned_at,
        )
        terminal_status = PromiseStatus.CANCELLED

    assert first.revision == 2
    assert first.status is terminal_status
    first_payload = store.get_payload(promise.promise_id, revision=2)
    assert first_payload["metadata"]["ai_self_owner_id"] == "user_A"
    first_curve = tracker.dimension_curves.query_points(
        "dim:ai_rapport_depth", ascending=True
    )
    first_curve_ids = [point.object_id for point in first_curve]
    first_world_revision = store.current_world_revision()
    first_revision_record = store.object_revision_record(
        promise.promise_id, revision=2
    )
    first_operation_world_revision = int(first_revision_record["world_revision"])

    # Reconstruct the entire SQLite-backed tracker boundary.
    del tracker, store
    reopened_store = SQLiteWorldStore(db)
    restarted = AISelfMindTracker(store=reopened_store, user_subject_id="user_A")
    world_before_replay = reopened_store.current_world_revision()
    assert world_before_replay == first_world_revision

    if transition == "fulfill":
        replay = restarted.fulfill_promise(
            promise_id=promise.promise_id,
            fulfilment_note=transition_text,
            fulfilled_at=transitioned_at,
        )
    else:
        replay = restarted.cancel_promise(
            promise_id=promise.promise_id,
            cancellation_reason=transition_text,
            cancelled_at=transitioned_at,
        )

    assert replay.promise_id == first.promise_id
    assert replay.revision == first.revision == 2
    assert replay.status is terminal_status
    assert replay.world_revision == first_operation_world_revision
    assert reopened_store.current_world_revision() == world_before_replay
    assert reopened_store.get_payload(promise.promise_id, revision=2) == first_payload
    reopened_initial = reopened_store.get_payload(promise.promise_id, revision=1)
    assert reopened_initial["metadata"]["ai_self_owner_id"] == "user_A"
    latest = reopened_store.get_payload(promise.promise_id)
    assert latest["revision"] == 2
    assert latest["metadata"]["ai_self_owner_id"] == "user_A"
    assert latest["metadata"]["promise_status"] == terminal_status.value

    replay_curve = restarted.dimension_curves.query_points(
        "dim:ai_rapport_depth", ascending=True
    )
    assert [point.object_id for point in replay_curve] == first_curve_ids
