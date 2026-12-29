"""Synthetic regression coverage for EventAnchor participant provenance."""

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


NOW = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)


def _observation(store: SQLiteWorldStore, object_id: str, at: datetime) -> ObjectRef:
    observation = Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_event_participant_test",
        source_kind="synthetic",
        modality="text",
        value=f"synthetic participant/evidence {object_id}",
        metadata={"dimension": "dim:events", "synthetic_test_only": True},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.event.participant.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic Event participant/evidence fixture",
            idempotency_key=f"test:event-participant:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return ObjectRef(object_id=object_id, revision=1)


def test_event_transition_preserves_exact_participant_refs_without_promoting_new_evidence(tmp_path):
    db = tmp_path / "event-participants.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = EventDimensionService(store=store, index=index, subject_id="user_1")

    participant_a = _observation(store, "obs_event_participant_a", NOW)
    participant_b = _observation(store, "obs_event_participant_b", NOW + timedelta(minutes=1))
    initial_evidence = _observation(store, "obs_event_initial_evidence", NOW + timedelta(minutes=2))
    transition_evidence = _observation(store, "obs_event_transition_evidence", NOW + timedelta(minutes=3))

    created = service.form_event(
        EventWriteRequest(
            title="Synthetic multi-person meeting",
            interpretation="Synthetic event participant preservation fixture.",
            event_time=TemporalExtent.point(NOW),
            evidence_refs=(initial_evidence,),
            participant_refs=(participant_a, participant_b),
            confidence=0.9,
        ),
        learned_at=NOW + timedelta(minutes=4),
    )
    first = store.get_payload(created.event_id, revision=1)
    assert first["participant_refs"] == [
        participant_a.model_dump(mode="json"),
        participant_b.model_dump(mode="json"),
    ]

    transitioned = service.transition(
        EventTransitionRequest(
            event_ref=ObjectRef(object_id=created.event_id, revision=1),
            new_status=EventStatus.REVISED,
            reason="Synthetic evidence refresh; participant set is unchanged.",
            evidence_refs=(transition_evidence,),
            replacement_interpretation="Synthetic revised interpretation with same participants.",
        ),
        changed_at=NOW + timedelta(minutes=5),
    )
    second = store.get_payload(created.event_id, revision=2)
    expected_participants = [
        participant_a.model_dump(mode="json"),
        participant_b.model_dump(mode="json"),
    ]
    assert transitioned.new_revision == 2
    assert second["participant_refs"] == expected_participants
    assert second["participant_refs"] != [transition_evidence.model_dump(mode="json")]
    assert second["event_status"] == EventStatus.REVISED.value
    assert second["evidence_set_refs"] != first["evidence_set_refs"]
