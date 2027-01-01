"""M4 regression: MERGED/SPLIT related refs must resolve to EventAnchors."""

from datetime import timedelta

import pytest

from aios_core.contracts.enums import EventStatus, ObjectType
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.events.service import (
    EventDimensionService,
    EventTransitionRequest,
    EventWriteRequest,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore
from test_v3_event_dimension import NOW, _observation


@pytest.mark.parametrize(
    ("target_status", "expected_field"),
    [
        (EventStatus.MERGED, "merged_into_ref"),
        (EventStatus.SPLIT, "split_child_refs"),
    ],
)
def test_related_transition_refs_require_exact_event_anchor_type(
    tmp_path, target_status, expected_field
):
    db = tmp_path / f"event-related-ref-{target_status.value}.sqlite"
    store = SQLiteWorldStore(db)
    service = EventDimensionService(store=store, subject_id="user_1")

    source_evidence = _observation(
        store, f"obs_related_source_{target_status.value}", NOW
    )
    invalid_observation = _observation(
        store, f"obs_related_invalid_{target_status.value}", NOW + timedelta(minutes=1)
    )

    def make_event(label, evidence_ref, at):
        receipt = service.form_event(
            EventWriteRequest(
                title=f"Synthetic {label} {target_status.value}",
                interpretation="Synthetic EventAnchor used only for lifecycle type validation.",
                event_time=TemporalExtent.point(at),
                evidence_refs=(evidence_ref,),
                confidence=0.9,
            ),
            learned_at=at + timedelta(minutes=1),
        )
        return ObjectRef(object_id=receipt.event_id, revision=1)

    source_ref = make_event("source", source_evidence, NOW + timedelta(minutes=2))
    before_invalid = store.current_world_revision()
    invalid_request = EventTransitionRequest(
        event_ref=source_ref,
        new_status=target_status,
        reason="Reject non-Event related reference.",
        evidence_refs=(source_evidence,),
        related_event_refs=(invalid_observation,),
    )
    with pytest.raises(ValueError, match="related event reference must target an EventAnchor"):
        service.transition(invalid_request, changed_at=NOW + timedelta(minutes=5))
    assert store.current_world_revision() == before_invalid
    assert store.get_payload(source_ref.object_id)["event_status"] == EventStatus.CANDIDATE.value
    assert store.get_payload(source_ref.object_id)["revision"] == 1

    valid_evidence = _observation(
        store, f"obs_related_valid_{target_status.value}", NOW + timedelta(minutes=6)
    )
    valid_event_ref = make_event(
        "valid-related", valid_evidence, NOW + timedelta(minutes=7)
    )
    accepted = service.transition(
        EventTransitionRequest(
            event_ref=source_ref,
            new_status=target_status,
            reason="Accept exact same-owner EventAnchor related reference.",
            evidence_refs=(source_evidence,),
            related_event_refs=(valid_event_ref,),
        ),
        changed_at=NOW + timedelta(minutes=10),
    )
    assert accepted.new_status == target_status.value
    transitioned = store.get_payload(source_ref.object_id, revision=2)
    if expected_field == "merged_into_ref":
        assert transitioned[expected_field] == valid_event_ref.model_dump(mode="json")
    else:
        assert transitioned[expected_field] == [
            valid_event_ref.model_dump(mode="json")
        ]
    related_dependencies = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if item.get("dependent_ref", {}).get("object_id") == source_ref.object_id
        and item.get("dependency_ref", {}).get("object_id") == valid_event_ref.object_id
    ]
    assert len(related_dependencies) == 1
