"""M4 regression: exact Event transition replay after SQLite restart."""
from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import EventStatus, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.events.service import (
    EventDimensionService,
    EventTransitionRequest,
    EventWriteRequest,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)


def _seed_observation(store, object_id, at):
    obj = Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_event_transition_restart_test",
        source_kind="synthetic",
        modality="text",
        value=f"synthetic event transition fixture {object_id}",
        metadata={"dimension": "dim:events", "synthetic_test_only": True},
    )
    store.commit(
        [obj],
        OperationRequest(
            operation_name="test.event.transition.restart.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic Event transition fixture",
            idempotency_key=f"test:event-transition-restart:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return ObjectRef(object_id=object_id, revision=1)


def test_exact_event_transition_replay_after_sqlite_restart_is_write_free(tmp_path):
    db = tmp_path / "event-transition-restart.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = EventDimensionService(store=store, index=index, subject_id="user_1")

    participant = _seed_observation(store, "obs_event_restart_participant", NOW)
    initial_evidence = _seed_observation(
        store, "obs_event_restart_initial_evidence", NOW + timedelta(minutes=1)
    )
    transition_evidence = _seed_observation(
        store, "obs_event_restart_transition_evidence", NOW + timedelta(minutes=2)
    )
    created = service.form_event(
        EventWriteRequest(
            title="Synthetic restart replay event",
            interpretation="Synthetic event used for exact transition replay.",
            event_time=TemporalExtent.point(NOW),
            evidence_refs=(initial_evidence,),
            participant_refs=(participant,),
            confidence=0.9,
        ),
        learned_at=NOW + timedelta(minutes=3),
    )
    original = store.get_payload(created.event_id, revision=1)
    changed_at = NOW + timedelta(minutes=4)
    request = EventTransitionRequest(
        event_ref=ObjectRef(object_id=created.event_id, revision=1),
        new_status=EventStatus.REVISED,
        reason="Synthetic exact transition replay request.",
        evidence_refs=(transition_evidence,),
        replacement_interpretation="Synthetic revised interpretation after restart.",
    )
    first = service.transition(request, changed_at=changed_at)
    first_revision = store.get_payload(created.event_id, revision=2)
    first_world_revision = store.current_world_revision()

    assert first.new_revision == 2
    assert first.new_status == EventStatus.REVISED.value
    assert first_revision["participant_refs"] == original["participant_refs"]
    assert first_revision["evidence_set_refs"] == [
        *original["evidence_set_refs"],
        {
            "object_id": first.evidence_set_id,
            "revision": 1,
        },
    ]

    del service, index, store
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    restarted = EventDimensionService(
        store=reopened_store, index=reopened_index, subject_id="user_1"
    )
    before_replay = reopened_store.current_world_revision()
    replay = restarted.transition(request, changed_at=changed_at)

    assert replay.event_id == first.event_id
    assert replay.previous_revision == first.previous_revision
    assert replay.new_revision == first.new_revision == 2
    assert replay.previous_status == first.previous_status
    assert replay.new_status == first.new_status
    assert replay.evidence_set_id == first.evidence_set_id
    assert replay.world_revision == first.world_revision
    assert reopened_store.current_world_revision() == before_replay == first_world_revision
    assert reopened_store.get_payload(created.event_id, revision=2) == first_revision
    assert reopened_store.get_payload(created.event_id)["revision"] == 2
    assert reopened_store.get_payload(created.event_id, revision=2)["participant_refs"] == original["participant_refs"]
