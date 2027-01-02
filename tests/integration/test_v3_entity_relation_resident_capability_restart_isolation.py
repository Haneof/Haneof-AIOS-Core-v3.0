from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def _observation(object_id: str, subject_id: str, value: str) -> Observation:
    occurred_at = NOW - timedelta(days=1)
    return Observation(
        object_id=object_id,
        subject_id=subject_id,
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="test.entity_relation_resident",
        source_kind="test_external",
        modality="text",
        value=value,
        metadata={"dimension": "dim:entities"},
    )


def _run_registered_capability(
    *,
    store: SQLiteWorldStore,
    index: WorldSearchIndex,
    subject_id: str,
    session_id: str,
    occurred_at: datetime,
    call: CapabilityCall,
):
    def model(snapshot):
        if snapshot.capability_history:
            return ModelDirective(response="Synthetic local capability probe completed.")
        return ModelDirective(capability_calls=(call,))

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id=subject_id,
    )
    result = runtime.run_turn(
        session_id=session_id,
        turn_index=1,
        user_input=f"Synthetic local {call.name} capability probe.",
        current_topic=None,
        occurred_at=occurred_at,
    )
    assert result.runtime.termination_reason == "responded"
    assert len(result.runtime.capability_history) == 1
    capability_result = result.runtime.capability_history[0]
    assert capability_result.name == call.name
    return capability_result


def _ref_pair(ref: dict) -> tuple[str, int]:
    return ref["object_id"], ref["revision"]


def test_entity_relation_resident_capabilities_survive_restart_and_isolate_owners(tmp_path):
    db = tmp_path / "entity-relation-resident-capabilities.sqlite"
    store = SQLiteWorldStore(db)
    evidence = {
        "user_1_alpha": _observation(
            "obs_entity_user_1_alpha",
            "user_1",
            "Synthetic evidence for owner one alpha.",
        ),
        "user_1_beta": _observation(
            "obs_entity_user_1_beta",
            "user_1",
            "Synthetic evidence for owner one beta.",
        ),
        "user_2_alpha": _observation(
            "obs_entity_user_2_alpha",
            "user_2",
            "Synthetic evidence for owner two alpha.",
        ),
    }
    store.commit(
        list(evidence.values()),
        OperationRequest(
            operation_name="test.seed.entity_relation_resident_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-local pinned evidence",
            idempotency_key="test:entity-relation-resident-evidence",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    alpha_user_1 = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_1",
        session_id="entity-user-1-alpha",
        occurred_at=NOW,
        call=CapabilityCall(
            name="propose_entity",
            arguments={
                "entity_key": "entity:alpha",
                "entity_kind": "person",
                "canonical_name": "Synthetic Alpha",
                "evidence_refs": [{"object_id": "obs_entity_user_1_alpha", "revision": 1}],
            },
        ),
    )
    assert alpha_user_1.ok is True
    alpha_user_1_id = alpha_user_1.data["entity_id"]
    assert alpha_user_1.data["revision"] == 1

    beta_user_1 = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_1",
        session_id="entity-user-1-beta",
        occurred_at=NOW + timedelta(minutes=1),
        call=CapabilityCall(
            name="propose_entity",
            arguments={
                "entity_key": "entity:beta",
                "entity_kind": "project",
                "canonical_name": "Synthetic Beta",
                "evidence_refs": [{"object_id": "obs_entity_user_1_beta", "revision": 1}],
            },
        ),
    )
    assert beta_user_1.ok is True
    beta_user_1_id = beta_user_1.data["entity_id"]
    assert beta_user_1.data["revision"] == 1

    alpha_user_2 = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_2",
        session_id="entity-user-2-alpha",
        occurred_at=NOW + timedelta(minutes=2),
        call=CapabilityCall(
            name="propose_entity",
            arguments={
                "entity_key": "entity:alpha",
                "entity_kind": "person",
                "canonical_name": "Synthetic Alpha",
                "evidence_refs": [{"object_id": "obs_entity_user_2_alpha", "revision": 1}],
            },
        ),
    )
    assert alpha_user_2.ok is True
    alpha_user_2_id = alpha_user_2.data["entity_id"]
    assert alpha_user_2.data["revision"] == 1
    assert alpha_user_1_id != alpha_user_2_id

    user_1_entities = store.list_payloads(
        object_type=ObjectType.ENTITY,
        subject_id="user_1",
    )
    user_2_entities = store.list_payloads(
        object_type=ObjectType.ENTITY,
        subject_id="user_2",
    )
    assert {item["metadata"]["entity_key"] for item in user_1_entities} == {
        "entity:alpha",
        "entity:beta",
    }
    assert {item["metadata"]["entity_key"] for item in user_2_entities} == {
        "entity:alpha",
    }
    assert {item["object_id"] for item in user_1_entities}.isdisjoint(
        {item["object_id"] for item in user_2_entities}
    )

    # Recreate the store and rebuild the derived index to exercise durable restart.
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    alpha_after_restart = store.get_payload(alpha_user_1_id)
    beta_after_restart = store.get_payload(beta_user_1_id)
    assert alpha_after_restart["subject_id"] == "user_1"
    assert alpha_after_restart["revision"] == 1
    assert beta_after_restart["subject_id"] == "user_1"
    assert beta_after_restart["revision"] == 1
    assert store.get_payload(alpha_user_2_id)["subject_id"] == "user_2"

    revised_alpha = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_1",
        session_id="entity-user-1-revise-alpha",
        occurred_at=NOW + timedelta(minutes=3),
        call=CapabilityCall(
            name="revise_entity",
            arguments={
                "entity_ref": {"object_id": alpha_user_1_id, "revision": 1},
                "reason": "Synthetic restart regression: revise the current owner-local Entity.",
                "evidence_refs": [{"object_id": "obs_entity_user_1_alpha", "revision": 1}],
                "canonical_name": "Synthetic Alpha Revised",
            },
        ),
    )
    assert revised_alpha.ok is True
    assert revised_alpha.data["entity_id"] == alpha_user_1_id
    assert revised_alpha.data["revision"] == 2

    relation_result = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_1",
        session_id="entity-user-1-upsert-relation",
        occurred_at=NOW + timedelta(minutes=4),
        call=CapabilityCall(
            name="upsert_relation",
            arguments={
                "left_ref": {"object_id": alpha_user_1_id, "revision": 2},
                "relation_type": "related_to",
                "right_ref": {"object_id": beta_user_1_id, "revision": 1},
                "evidence_refs": [{"object_id": "obs_entity_user_1_alpha", "revision": 1}],
                "confidence": 0.95,
                "reason": "Synthetic owner-local relation with pinned current endpoints.",
            },
        ),
    )
    assert relation_result.ok is True
    relation_id = relation_result.data["relation_id"]
    assert relation_result.data["revision"] == 1

    relation = store.get_payload(relation_id)
    assert relation["subject_id"] == "user_1"
    assert _ref_pair(relation["left"]) == (alpha_user_1_id, 2)
    assert _ref_pair(relation["right"]) == (beta_user_1_id, 1)
    assert [(item["object_id"], item["revision"]) for item in relation["source_refs"]] == [
        ("obs_entity_user_1_alpha", 1),
    ]
    relation_evidence_ref = relation["evidence_set_refs"][0]
    relation_evidence = store.get_payload(
        relation_evidence_ref["object_id"],
        revision=relation_evidence_ref["revision"],
    )
    assert relation_evidence["subject_id"] == "user_1"
    assert [
        (item["object_id"], item["revision"])
        for item in relation_evidence["member_refs"]
    ] == [("obs_entity_user_1_alpha", 1)]

    relation_dependencies = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if _ref_pair(item["dependent_ref"]) == (relation_id, 1)
    ]
    endpoint_dependencies = {
        item["dependency_type"]: _ref_pair(item["dependency_ref"])
        for item in relation_dependencies
        if item["dependency_type"] in {
            "relation_left_entity",
            "relation_right_entity",
        }
    }
    assert endpoint_dependencies == {
        "relation_left_entity": (alpha_user_1_id, 2),
        "relation_right_entity": (beta_user_1_id, 1),
    }
    assert any(
        item["dependency_type"] == "relation_uses_evidence_set"
        and _ref_pair(item["dependency_ref"])
        == (relation_evidence_ref["object_id"], relation_evidence_ref["revision"])
        for item in relation_dependencies
    )

    # Reopen once more and verify the complete relation graph is still durable.
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    persisted_alpha = store.get_payload(alpha_user_1_id)
    persisted_beta = store.get_payload(beta_user_1_id)
    persisted_relation = store.get_payload(relation_id)
    assert persisted_alpha["subject_id"] == "user_1"
    assert persisted_alpha["revision"] == 2
    assert persisted_alpha["canonical_name"] == "Synthetic Alpha Revised"
    assert persisted_beta["subject_id"] == "user_1"
    assert persisted_beta["revision"] == 1
    assert persisted_relation["subject_id"] == "user_1"
    assert _ref_pair(persisted_relation["left"]) == (alpha_user_1_id, 2)
    assert _ref_pair(persisted_relation["right"]) == (beta_user_1_id, 1)
    persisted_relation_dependencies = [
        item
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if _ref_pair(item["dependent_ref"]) == (relation_id, 1)
    ]
    assert {
        item["dependency_type"]: _ref_pair(item["dependency_ref"])
        for item in persisted_relation_dependencies
        if item["dependency_type"] in {
            "relation_left_entity",
            "relation_right_entity",
        }
    } == {
        "relation_left_entity": (alpha_user_1_id, 2),
        "relation_right_entity": (beta_user_1_id, 1),
    }

    relation_ids_before_rejection = {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.RELATION,
            subject_id="user_1",
        )
    }
    rejected_relation_dependencies_before = {
        item["object_id"]
        for item in persisted_relation_dependencies
    }
    rejected_cross_owner_relation = _run_registered_capability(
        store=store,
        index=index,
        subject_id="user_1",
        session_id="entity-user-1-rejects-user-2-endpoint",
        occurred_at=NOW + timedelta(minutes=5),
        call=CapabilityCall(
            name="upsert_relation",
            arguments={
                "left_ref": {"object_id": alpha_user_1_id, "revision": 2},
                "relation_type": "must_not_cross_owner",
                "right_ref": {"object_id": alpha_user_2_id, "revision": 1},
                "evidence_refs": [{"object_id": "obs_entity_user_1_alpha", "revision": 1}],
                "confidence": 0.9,
                "reason": "Synthetic negative case: reject a foreign owner endpoint.",
            },
        ),
    )
    assert rejected_cross_owner_relation.ok is False
    assert "crosses the runtime subject scope" in (
        rejected_cross_owner_relation.error_message or ""
    )
    assert {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.RELATION,
            subject_id="user_1",
        )
    } == relation_ids_before_rejection
    assert {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id="user_1",
        )
        if _ref_pair(item["dependent_ref"]) == (relation_id, 1)
    } == rejected_relation_dependencies_before
