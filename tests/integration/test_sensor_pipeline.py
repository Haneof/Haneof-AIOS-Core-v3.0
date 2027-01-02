from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.ingest import AUDIT_DIMENSION, RealityIngestService, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 9, 20, 15, 0, tzinfo=timezone.utc)


def _world(tmp_path):
    db = tmp_path / "sensor_pipeline.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _service(store, index, subject_id):
    return RealityIngestService(store=store, index=index, subject_id=subject_id)


def _camera():
    return SourceAdapterSpec(
        adapter_id="synthetic_test_only.camera.failure_identity.v1",
        source_kind="synthetic_test_only_camera",
        dimension="dim:synthetic_test_only_camera",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )


def _rejected_media(
    external_record_id,
    *,
    revision="1",
    locator="synthetic://camera/stable-locator",
):
    return {
        "external_record_id": external_record_id,
        "external_revision": revision,
        "occurred_at": NOW,
        "received_at": NOW,
        "descriptor": "synthetic_test_only visible blue cup beside a notebook",
        "descriptor_kind": "image_caption",
        "source_locator": locator,
        "provenance": {"fixture": "synthetic_test_only"},
        # Keep the first valid fact and the second blank sentinel: this must
        # remain a rejected descriptor, not be silently cleaned into a fact.
        "object_facts": (
            "synthetic_test_only valid blue cup fact",
            "   ",
        ),
    }


@pytest.mark.parametrize("invalid_external_id", [None, "   ", 17])
def test_media_failure_fallback_identity_uses_adapter_locator_not_revision_or_content(
    tmp_path, invalid_external_id
):
    store, index = _world(tmp_path)
    service = _service(store, index, "account_alpha")
    camera = _camera()

    rejected = _rejected_media(invalid_external_id)
    first = service.ingest_media_descriptor(camera, rejected)
    assert first.audit_observation_id is not None
    audit = store.get_payload(first.audit_observation_id, revision=1)
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert audit["value"]["external_record_id"] is None
    assert audit["metadata"]["failure_digest"]
    assert "synthetic_test_only visible blue cup" not in str(audit)
    assert "synthetic_test_only valid blue cup fact" not in str(audit)

    revision_after_first = store.current_world_revision()
    changed_revision = _rejected_media(invalid_external_id, revision="2")
    replay = service.ingest_media_descriptor(camera, changed_revision)
    assert replay.audit_observation_id == first.audit_observation_id
    assert store.current_world_revision() == revision_after_first

    changed_content = {
        **rejected,
        "descriptor": "synthetic_test_only different descriptor under same locator",
        "object_facts": (
            "synthetic_test_only different valid fact",
            "   ",
        ),
    }
    with pytest.raises(ValueError, match="ingest failure identity conflict"):
        service.ingest_media_descriptor(camera, changed_content)
    assert store.current_world_revision() == revision_after_first
    persisted = store.get_payload(first.audit_observation_id, revision=1)
    assert "synthetic_test_only different descriptor" not in str(persisted)
    assert "synthetic_test_only different valid fact" not in str(persisted)


def test_media_failure_fallback_identity_is_owner_local_on_shared_device_store(tmp_path):
    store, index = _world(tmp_path)
    camera = _camera()
    alpha = _service(store, index, "account_alpha")
    beta = _service(store, index, "account_beta")
    rejected = _rejected_media(None)

    alpha_receipt = alpha.ingest_media_descriptor(camera, rejected)
    beta_receipt = beta.ingest_media_descriptor(camera, rejected)

    assert alpha_receipt.audit_observation_id is not None
    assert beta_receipt.audit_observation_id is not None
    assert alpha_receipt.audit_observation_id != beta_receipt.audit_observation_id
    alpha_audit = store.get_payload(alpha_receipt.audit_observation_id, revision=1)
    beta_audit = store.get_payload(beta_receipt.audit_observation_id, revision=1)
    assert alpha_audit["subject_id"] == "account_alpha"
    assert beta_audit["subject_id"] == "account_beta"

    beta_visible = {
        item["object_id"]
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="account_beta",
        )
    }
    alpha_visible = {
        item["object_id"]
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="account_alpha",
        )
    }
    assert alpha_receipt.audit_observation_id not in beta_visible
    assert beta_receipt.audit_observation_id not in alpha_visible
    assert alpha_receipt.audit_observation_id in alpha_visible
    assert beta_receipt.audit_observation_id in beta_visible

    revision_after_ingest = store.current_world_revision()
    del alpha, beta, index, store

    # Reopen the same device-local database and rebuild all derived state.
    reopened_store = SQLiteWorldStore(tmp_path / "sensor_pipeline.sqlite")
    reopened_index = WorldSearchIndex(
        tmp_path / "sensor_pipeline.sqlite",
        store=reopened_store,
    )
    reopened_index.rebuild()

    alpha_after_restart = reopened_store.get_payload(
        alpha_receipt.audit_observation_id,
        revision=1,
    )
    beta_after_restart = reopened_store.get_payload(
        beta_receipt.audit_observation_id,
        revision=1,
    )
    assert alpha_after_restart["subject_id"] == "account_alpha"
    assert beta_after_restart["subject_id"] == "account_beta"

    beta_visible_after_restart = {
        item["object_id"]
        for item in reopened_store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="account_beta",
        )
    }
    alpha_visible_after_restart = {
        item["object_id"]
        for item in reopened_store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="account_alpha",
        )
    }
    assert alpha_receipt.audit_observation_id not in beta_visible_after_restart
    assert beta_receipt.audit_observation_id not in alpha_visible_after_restart
    assert alpha_receipt.audit_observation_id in alpha_visible_after_restart
    assert beta_receipt.audit_observation_id in beta_visible_after_restart
    assert reopened_store.current_world_revision() == revision_after_ingest


def test_media_failure_without_reliable_locator_is_rejected_without_audit_id_or_write(
    tmp_path,
):
    store, index = _world(tmp_path)
    service = _service(store, index, "account_alpha")
    camera = _camera()
    rejected = _rejected_media(None, locator="   ")
    revision_before = store.current_world_revision()

    with pytest.raises(
        ValueError,
        match="source_locator is required for fallback ingest failure identity",
    ):
        service.ingest_media_descriptor(camera, rejected)

    assert store.current_world_revision() == revision_before
    audits = [
        item
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="account_alpha",
        )
        if item.get("source_kind") == "ingest_audit"
    ]
    assert audits == []
