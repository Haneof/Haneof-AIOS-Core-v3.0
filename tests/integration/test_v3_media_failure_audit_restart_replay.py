"""M2 regression: redacted media failure audits replay exactly after SQLite restart."""

from datetime import datetime, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.ingest import RealityIngestService, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)


def _service(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index, subject_id="user_1")
    return store, index, service


def _spec():
    return SourceAdapterSpec(
        adapter_id="synthetic_test_only.camera.failure_restart.v1",
        source_kind="synthetic_test_only_camera",
        dimension="dim:synthetic_test_only_camera",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )


def _rejected_mapping(object_fact):
    return {
        "external_record_id": "synthetic_test_only_media_failure_restart_001",
        "external_revision": "1",
        "occurred_at": NOW,
        "received_at": NOW,
        "descriptor": "synthetic_test_only descriptor must never enter failure audit",
        "descriptor_kind": "image_caption",
        "source_locator": "synthetic://camera/failure-restart-001",
        "provenance": {"fixture": "synthetic_test_only"},
        "object_facts": (
            "synthetic_test_only visible blue cup",
            object_fact,
        ),
    }


def test_media_failure_audit_exact_replay_is_redacted_and_write_free_after_restart(tmp_path):
    db = tmp_path / "media-failure-audit-restart.sqlite"
    original_mapping = _rejected_mapping("   ")
    first_store, first_index, first_service = _service(db)

    first = first_service.ingest_media_descriptor(_spec(), original_mapping)
    assert first.audit_observation_id is not None
    first_audit = first_store.get_payload(first.audit_observation_id, revision=1)
    assert first_audit["source_kind"] == "ingest_audit"
    assert first_audit["metadata"]["mechanical_ingest_failure"] is True
    assert first_audit["metadata"]["dimension"] == "dim:system_ingest_audit"
    errors = first_audit["value"]["field_errors"]
    assert any(item["location"] == "object_facts" for item in errors)
    assert "synthetic_test_only descriptor must never enter failure audit" not in str(first_audit)
    assert "synthetic_test_only visible blue cup" not in str(first_audit)
    assert not any(
        item.get("source_kind") == "synthetic_test_only_camera"
        and (item.get("metadata") or {}).get("external_record_id")
        == original_mapping["external_record_id"]
        for item in first_store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )
    original_world_revision = first_store.current_world_revision()
    original_audit_payload = first_audit

    del first_service, first_index, first_store
    reopened_store, reopened_index, reopened_service = _service(db)
    assert reopened_store.current_world_revision() == original_world_revision

    replay = reopened_service.ingest_media_descriptor(_spec(), original_mapping)
    assert replay.audit_observation_id == first.audit_observation_id
    assert reopened_store.current_world_revision() == original_world_revision
    assert reopened_store.get_payload(first.audit_observation_id, revision=1) == original_audit_payload
    assert (
        "synthetic_test_only changed rejected descriptor"
        not in str(original_audit_payload)
    )

    # Keep the second object_fact blank so this remains a rejected descriptor.
    # Change another content field to exercise failure_digest conflict.
    changed_mapping = _rejected_mapping("   ")
    changed_mapping["descriptor"] = (
        "synthetic_test_only changed rejected descriptor"
    )
    assert changed_mapping["object_facts"][1].strip() == ""
    from pytest import raises

    with raises(ValueError, match="ingest failure identity conflict"):
        reopened_service.ingest_media_descriptor(_spec(), changed_mapping)
    assert reopened_store.current_world_revision() == original_world_revision
    assert reopened_store.get_payload(first.audit_observation_id, revision=1) == original_audit_payload
