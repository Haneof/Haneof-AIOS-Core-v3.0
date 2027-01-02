from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ai_world import AI_SELF_SUBJECT_ID
from aios_core.cleaning.admission import AI_SELF_MAINTENANCE_DIMENSION, GarbageSourceAdmission
from aios_core.contracts.enums import ErrorCode, ObjectType, SourceClass
from aios_core.contracts.refs import ObjectRef
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.ingest import (
    AUDIT_DIMENSION,
    MechanicalSeriesPolicy,
    MediaDescriptorRecord,
    NumericSample,
    RealityIngestService,
    RealityRecord,
    SourceIdentityConflict,
    SourceAdapterSpec,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.summaries.dimension_summary import DimensionSummaryService
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


NOW = datetime(2026, 9, 20, 15, 0, tzinfo=timezone.utc)


def _world(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, RealityIngestService(store=store, index=index)


def test_payment_and_order_remain_independent_source_dimensions(tmp_path):
    store, index, service = _world(tmp_path)
    payment = SourceAdapterSpec(
        adapter_id="android.payment.v1",
        source_kind="payment",
        dimension="dim:payment",
        source_class=SourceClass.USER,
        default_modality="structured_record",
    )
    order = SourceAdapterSpec(
        adapter_id="android.order.v1",
        source_kind="order",
        dimension="dim:order",
        source_class=SourceClass.USER,
        default_modality="structured_record",
    )

    p = service.ingest_record(
        payment,
        RealityRecord(
            external_record_id="pay-1001",
            occurred_at=datetime(
                2026, 9, 20, 8, 0, tzinfo=timezone(timedelta(hours=8))
            ),
            received_at=NOW,
            value={"amount": 38.5, "currency": "CNY", "merchant": "coffee-shop"},
            source_locator="content://wallet/payments/pay-1001",
            provenance={"provider": "wallet"},
        ),
    )
    o = service.ingest_record(
        order,
        RealityRecord(
            external_record_id="order-5001",
            occurred_at=datetime(
                2026, 9, 20, 8, 0, tzinfo=timezone(timedelta(hours=8))
            ),
            received_at=NOW,
            value={"item": "coffee", "quantity": 1},
            source_locator="content://shopping/orders/order-5001",
            provenance={"provider": "shopping-app"},
        ),
    )

    pp = store.get_payload(p.observation_id)
    op = store.get_payload(o.observation_id)

    assert pp["metadata"]["dimension"] == "dim:payment"
    assert op["metadata"]["dimension"] == "dim:order"
    assert pp["source_kind"] == "payment"
    assert op["source_kind"] == "order"
    assert pp["occurred"]["start"].startswith("2026-09-20T00:00:00")
    assert pp["raw_locator"] == "content://wallet/payments/pay-1001"

    objects = store.list_payloads()
    assert not any(item["object_type"] == "claim" for item in objects)
    assert not any(item["object_type"] == "relation" for item in objects)

    pay_hits = index.recall_candidates(
        "pay-1001",
        dimension="dim:payment",
        object_types=["observation"],
    )
    # Structured facts are not forced through a semantic text projection.
    assert pay_hits.status == "ok"


def test_exact_source_retry_reuses_fact_but_mutated_identity_conflicts(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="note-1",
        occurred_at=NOW,
        received_at=NOW,
        value="买牛奶",
        source_locator="content://notes/note-1",
    )

    first = service.ingest_record(spec, record)
    second = service.ingest_record(spec, record)

    assert second.observation_id == first.observation_id
    assert second.reused_existing is True
    assert store.current_world_revision() == first.world_revision

    with pytest.raises(ValueError, match="identity conflict"):
        service.ingest_record(
            spec,
            record.model_copy(update={"value": "买咖啡"}),
        )


def test_ordinary_reality_record_replay_preserves_stable_operation_receipt_after_restart(tmp_path):
    db = tmp_path / "ordinary-reality-stable-receipt.sqlite"
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.stable_receipt.v1",
        source_kind="synthetic_test_only_stable_receipt",
        dimension="dim:synthetic_test_only_stable_receipt",
        source_class=SourceClass.USER,
        schema_version="1",
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="synthetic_test_only_stable_receipt_1",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW,
        value={"text": "synthetic_test_only durable source receipt"},
        source_locator="synthetic://stable-receipt/1",
        provenance={"fixture": "synthetic_test_only"},
    )

    first_store = SQLiteWorldStore(db)
    first_index = WorldSearchIndex(db, store=first_store)
    first_index.rebuild()
    first_service = RealityIngestService(store=first_store, index=first_index)
    first = first_service.ingest_record(spec, record)
    assert first.reused_existing is False
    assert first.operation_id is not None
    assert first.commit_result is not None
    assert first.commit_result.operation_id == first.operation_id
    assert first.commit_result.idempotent_replay is False
    first_payload = first_store.get_payload(first.observation_id, revision=1)
    first_world_revision = first_store.current_world_revision()

    # An unrelated synthetic source write makes a stale-current-revision receipt
    # observable if replay incorrectly substitutes current_world_revision().
    peer = RealityRecord(
        external_record_id="synthetic_test_only_stable_receipt_peer",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW + timedelta(minutes=1),
        value={"text": "synthetic_test_only unrelated peer"},
        source_locator="synthetic://stable-receipt/peer",
        provenance={"fixture": "synthetic_test_only"},
    )
    first_service.ingest_record(spec, peer)
    advanced_world_revision = first_store.current_world_revision()
    assert advanced_world_revision > first_world_revision

    del first_service, first_index, first_store
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    reopened_service = RealityIngestService(store=reopened_store, index=reopened_index)

    replay = reopened_service.ingest_record(spec, record)
    assert replay.reused_existing is True
    assert replay.observation_id == first.observation_id
    assert replay.operation_id == first.operation_id
    assert replay.commit_result is not None
    assert replay.commit_result == first.commit_result
    assert replay.commit_result.operation_id == replay.operation_id
    assert replay.commit_result.world_revision == first_world_revision
    assert replay.commit_result.object_refs == first.commit_result.object_refs
    assert replay.commit_result.idempotent_replay is False
    assert replay.world_revision == first.world_revision == first_world_revision
    assert reopened_store.current_world_revision() == advanced_world_revision
    assert reopened_store.get_payload(replay.observation_id, revision=1) == first_payload

    with pytest.raises(SourceIdentityConflict, match="source record identity conflict"):
        reopened_service.ingest_record(
            spec,
            record.model_copy(update={"value": {"text": "synthetic_test_only mutation"}}),
        )
    assert reopened_store.current_world_revision() == advanced_world_revision
    assert reopened_store.get_payload(replay.observation_id, revision=1) == first_payload

def test_media_descriptor_persists_text_not_raw_binary(tmp_path):
    store, index, service = _world(tmp_path)
    camera = SourceAdapterSpec(
        adapter_id="camera.caption.v1",
        source_kind="camera",
        dimension="dim:camera_visual",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )

    descriptor = MediaDescriptorRecord(
        external_record_id="photo-1",
        occurred_at=NOW,
        received_at=NOW,
        descriptor="桌上有一台打开的笔记本电脑和一杯水。",
        descriptor_kind="image_caption",
        source_locator="media://camera/photo-1",
        provenance={"caption_model": "upstream-vision"},
        object_facts=("笔记本电脑可见", "水杯可见"),
    )
    receipt = service.ingest_media_descriptor(camera, descriptor)
    payload = store.get_payload(receipt.observation_id)

    assert receipt.operation_id is not None
    assert receipt.commit_result is not None
    assert receipt.commit_result.operation_id == receipt.operation_id
    assert receipt.commit_result.idempotent_replay is False
    assert payload["modality"] == "image_caption"
    assert "笔记本电脑" in payload["value"]
    assert payload["metadata"]["provenance"]["raw_media_retained"] is False
    assert "raw_bytes" not in payload

    hits = index.recall_candidates(
        "笔记本电脑",
        object_types=["observation"],
    )
    assert receipt.observation_id in {hit.object_id for hit in hits.hits}

    revision_before_replay = store.current_world_revision()
    replay = service.ingest_media_descriptor(camera, descriptor)
    assert replay.reused_existing is True
    assert replay.world_revision == receipt.world_revision
    assert replay.operation_id == receipt.operation_id
    assert replay.commit_result == receipt.commit_result
    assert replay.commit_result is not None
    assert replay.commit_result.idempotent_replay is False
    assert store.current_world_revision() == revision_before_replay



def test_invalid_media_descriptor_creates_idempotent_ingest_failure_audit(tmp_path):
    store, _, service = _world(tmp_path)
    camera = SourceAdapterSpec(
        adapter_id="camera.caption.invalid.v1",
        source_kind="camera",
        dimension="dim:camera_visual",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )
    valid = MediaDescriptorRecord(
        external_record_id="photo-invalid-descriptor-7",
        occurred_at=NOW,
        received_at=NOW,
        descriptor="有效的初始描述。",
        descriptor_kind="image_caption",
        source_locator="media://camera/photo-invalid-descriptor-7",
    )
    malformed = valid.model_copy(update={"descriptor": ""})

    receipt = service.ingest_media_descriptor(camera, malformed)
    audit = store.get_payload(receipt.audit_observation_id, revision=1)
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert audit["value"]["external_record_id"] == "photo-invalid-descriptor-7"
    assert audit["value"]["field_errors"][0]["location"] == "descriptor"
    assert not any(
        item.get("source_kind") == "camera"
        and (item.get("metadata") or {}).get("external_record_id")
        == "photo-invalid-descriptor-7"
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )

    revision_before_replay = store.current_world_revision()
    replay = service.ingest_media_descriptor(camera, malformed)
    assert replay.audit_observation_id == receipt.audit_observation_id
    assert store.current_world_revision() == revision_before_replay



def test_synthetic_invalid_reality_mappings_without_id_keep_distinct_failure_audits(tmp_path):
    """Different invalid payloads stay distinct without storing raw rejected values."""
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.notes.mapping.v1",
        source_kind="note",
        dimension="dim:synthetic_test_only_notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    common = {
        "received_at": NOW,
        "value": "synthetic_test_only invalid mapping value",
        "source_locator": "synthetic://synthetic_test_only/missing-external-id",
    }
    first_invalid_timestamp = "synthetic_test_only invalid timestamp alpha"
    second_invalid_timestamp = "synthetic_test_only invalid timestamp beta"

    first = service.ingest_mapping(
        spec,
        {**common, "occurred_at": first_invalid_timestamp},
        failure_time=NOW,
    )
    second = service.ingest_mapping(
        spec,
        {**common, "occurred_at": second_invalid_timestamp},
        failure_time=NOW,
    )

    assert first.audit_observation_id != second.audit_observation_id
    for receipt, rejected_timestamp in (
        (first, first_invalid_timestamp),
        (second, second_invalid_timestamp),
    ):
        audit = store.get_payload(receipt.audit_observation_id, revision=1)
        field_errors = audit["value"]["field_errors"]
        input_identity = next(
            item for item in field_errors if item["location"] == "$input"
        )
        assert input_identity["type"].startswith("sha256:")
        assert rejected_timestamp not in str(audit)
        assert common["value"] not in str(audit)
        assert audit["metadata"]["mechanical_ingest_failure"] is True
        assert audit["metadata"]["dimension"] == AUDIT_DIMENSION

    # An exact retry remains idempotent, while a different rejected payload does not.
    replay = service.ingest_mapping(
        spec,
        {**common, "occurred_at": first_invalid_timestamp},
        failure_time=NOW,
    )
    assert replay.audit_observation_id == first.audit_observation_id
    assert store.current_world_revision() == 2


def test_invalid_media_descriptor_without_external_id_uses_locator_identity_and_content_digest_conflict(
    tmp_path,
):
    store, _, service = _world(tmp_path)
    camera = SourceAdapterSpec(
        adapter_id="camera.caption.missing-id.v1",
        source_kind="camera",
        dimension="dim:camera_visual",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )
    base = {
        "occurred_at": NOW,
        "received_at": NOW,
        "descriptor_kind": "image_caption",
        "source_locator": "media://camera/unknown",
    }
    first_mapping = {
        **base,
        "descriptor": "synthetic_test_only first rejected descriptor",
    }

    first = service.ingest_media_descriptor(camera, first_mapping)
    assert first.audit_observation_id is not None
    revision_after_first = store.current_world_revision()

    # Exact retry: same owner + adapter + locator identity, no additional write.
    replay = service.ingest_media_descriptor(camera, first_mapping)
    assert replay.audit_observation_id == first.audit_observation_id
    assert store.current_world_revision() == revision_after_first

    first_payload = store.get_payload(first.audit_observation_id, revision=1)
    assert first_payload["source_kind"] == "ingest_audit"
    assert first_payload["value"]["external_record_id"] is None
    assert first_payload["metadata"]["failure_digest"]
    assert any(
        item["location"] == "external_record_id"
        for item in first_payload["value"]["field_errors"]
    )
    assert not any(
        item["location"] == "$input"
        for item in first_payload["value"]["field_errors"]
    )
    assert "synthetic_test_only first rejected descriptor" not in str(first_payload)
    assert not any(
        item.get("source_kind") == "camera"
        and (item.get("raw_locator") or "") == base["source_locator"]
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )

    # Same owner + adapter + locator, changed content: same ID, digest conflict.
    changed_mapping = {
        **base,
        "descriptor": "synthetic_test_only second rejected descriptor",
    }
    with pytest.raises(ValueError, match="ingest failure identity conflict"):
        service.ingest_media_descriptor(camera, changed_mapping)

    assert store.current_world_revision() == revision_after_first
    assert store.get_payload(first.audit_observation_id, revision=1) == first_payload
    assert "synthetic_test_only second rejected descriptor" not in str(first_payload)


def test_invalid_binary_record_creates_auditable_ingest_failure(tmp_path):
    store, _, service = _world(tmp_path)
    camera = SourceAdapterSpec(
        adapter_id="camera.raw.v1",
        source_kind="camera",
        dimension="dim:camera_visual",
        source_class=SourceClass.SENSOR,
        default_modality="image",
    )

    receipt = service.ingest_mapping(
        camera,
        {
            "external_record_id": "raw-photo-1",
            "occurred_at": NOW,
            "received_at": NOW,
            "value": b"not-allowed-as-long-term-world-fact",
            "source_locator": "media://camera/raw-photo-1",
        },
        failure_time=NOW,
    )
    audit = store.get_payload(receipt.audit_observation_id)

    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
    assert audit["value"]["external_record_id"] == "raw-photo-1"
    assert audit["metadata"]["mechanical_ingest_failure"] is True


@pytest.mark.parametrize(
    ("invalid_field", "invalid_content"),
    [
        ("value", {"nested": ["synthetic_test_only", float("nan")]}),
        ("provenance", {"nested": {"reading": float("inf")}}),
        ("data_quality", {"nested": [float("-inf")]}),
    ],
)
def test_synthetic_nonfinite_reality_payloads_are_audited_before_durable_encoding(
    tmp_path,
    invalid_field,
    invalid_content,
):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.nonfinite.v1",
        source_kind="synthetic_test_only_sensor",
        dimension="dim:synthetic_test_only_nonfinite",
        source_class=SourceClass.SENSOR,
        default_modality="structured",
    )
    payload = {
        "external_record_id": f"synthetic_test_only_nonfinite_{invalid_field}",
        "occurred_at": NOW,
        "received_at": NOW,
        "value": "synthetic_test_only ordinary structured fact",
        "provenance": {"fixture": "synthetic_test_only"},
        "data_quality": {"fixture": "synthetic_test_only"},
    }
    payload[invalid_field] = invalid_content

    receipt = service.ingest_mapping(spec, payload, failure_time=NOW)
    audit = store.get_payload(receipt.audit_observation_id, revision=1)
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
    assert audit["value"]["field_errors"]
    assert not any(
        item.get("source_kind") == spec.source_kind
        and item.get("metadata", {}).get("external_record_id")
        == payload["external_record_id"]
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )


def test_synthetic_structured_reality_payloads_are_validated_before_commit(tmp_path):
    """Reject malformed structured values at ingestion without leaking payloads."""
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.structured.v1",
        source_kind="synthetic_test_only_structured",
        dimension="dim:synthetic_test_only_structured",
        source_class=SourceClass.USER,
        default_modality="structured",
    )

    cyclic = []
    cyclic.append(cyclic)
    malformed = (
        ("non_string_mapping_key", {"nested": {7: "synthetic_test_only invalid key"}}),
        ("cyclic_provenance", None),
        ("invalid_utf8_value", "synthetic_test_only invalid surrogate: \ud800"),
    )
    receipts = []
    for case, invalid_value in malformed:
        payload = {
            "occurred_at": NOW,
            "received_at": NOW,
            "value": "synthetic_test_only structured fact marker",
            "provenance": {"fixture": "synthetic_test_only"},
            "data_quality": {"fixture": "synthetic_test_only"},
        }
        if case == "non_string_mapping_key":
            payload.pop("external_record_id", None)
            payload["value"] = invalid_value
        elif case == "cyclic_provenance":
            payload["provenance"] = {"loop": cyclic}
        else:
            payload["value"] = invalid_value
        receipt = service.ingest_mapping(spec, payload, failure_time=NOW)
        assert hasattr(receipt, "audit_observation_id")
        audit = store.get_payload(receipt.audit_observation_id, revision=1)
        assert audit["source_kind"] == "ingest_audit"
        assert audit["metadata"]["mechanical_ingest_failure"] is True
        assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
        assert any(item["location"] == "$input" for item in audit["value"]["field_errors"])
        assert "synthetic_test_only invalid key" not in str(audit)
        assert "invalid surrogate" not in str(audit)
        receipts.append(receipt.audit_observation_id)

    assert len(set(receipts)) == len(receipts)
    assert not any(
        item.get("source_kind") == spec.source_kind
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )

    # Valid non-numeric JSON structures remain legal long-term facts.
    valid = service.ingest_mapping(
        spec,
        {
            "external_record_id": "synthetic_test_only_valid_structured_1",
            "occurred_at": NOW,
            "received_at": NOW,
            "value": {
                "status": "synthetic_test_only",
                "enabled": False,
                "ordinal": 0,
                "labels": ["synthetic_test_only", "valid"],
            },
            "provenance": {"source": "synthetic_test_only"},
            "data_quality": {"validated": True},
        },
        failure_time=NOW,
    )
    assert hasattr(valid, "observation_id")
    persisted = store.get_payload(valid.observation_id)
    assert persisted["value"]["enabled"] is False
    assert persisted["value"]["ordinal"] == 0


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        " \t\n ",
        {},
        [],
        [None, "  "],
        {"caption": " ", "metrics": []},
    ],
)
def test_empty_reality_values_are_audited_without_persisting_fact_observations(
    tmp_path,
    value,
):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.empty.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )

    receipt = service.ingest_mapping(
        spec,
        {
            "external_record_id": "empty-note-1",
            "occurred_at": NOW,
            "received_at": NOW,
            "value": value,
        },
        failure_time=NOW,
    )

    assert hasattr(receipt, "audit_observation_id")
    audit = store.get_payload(receipt.audit_observation_id)
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert any(
        item["source_kind"] == "ingest_audit"
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
    )
    assert not any(
        item["source_kind"] == "note"
        and item["metadata"].get("dimension") == "dim:notes"
        for item in store.list_payloads(object_type=ObjectType.OBSERVATION)
    )


@pytest.mark.parametrize("value", [0, False])
def test_zero_and_false_are_valid_reality_fact_values(tmp_path, value):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="sensor.scalar.v1",
        source_kind="scalar_sensor",
        dimension="dim:scalar",
        source_class=SourceClass.SENSOR,
        default_modality="structured",
    )

    receipt = service.ingest_record(
        spec,
        RealityRecord(
            external_record_id=f"scalar-{int(value)}",
            occurred_at=NOW,
            received_at=NOW,
            value=value,
        ),
    )

    persisted = store.get_payload(receipt.observation_id)
    assert persisted["value"] is value


def test_numeric_series_is_mechanically_compressed_and_preserves_changes(tmp_path):
    store, _, service = _world(tmp_path)
    hr = SourceAdapterSpec(
        adapter_id="sensor.heart_rate.v1",
        source_kind="heart_rate",
        dimension="dim:heart_rate",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    values = [100, 101, 100, 115, 120, 80, 81, 80]
    samples = [
        NumericSample(
            external_record_id=f"hr-{i}",
            occurred_at=NOW + timedelta(minutes=i),
            value=float(value),
            source_locator=f"sensor://heart_rate/hr-{i}",
        )
        for i, value in enumerate(values)
    ]

    receipt = service.ingest_numeric_series(
        hr,
        series_id="hr-session-1",
        samples=samples,
        policy=MechanicalSeriesPolicy(
            tolerance=3.0,
            change_threshold=10.0,
            max_gap_seconds=120.0,
        ),
        unit="bpm",
        received_at=NOW + timedelta(minutes=10),
    )

    assert receipt.input_sample_count == len(samples)
    assert len(receipt.segment_observation_ids) < len(samples)
    assert len(receipt.change_observation_ids) == 2

    segments = [
        store.get_payload(object_id)
        for object_id in receipt.segment_observation_ids
    ]
    changes = [
        store.get_payload(object_id)
        for object_id in receipt.change_observation_ids
    ]
    assert all(item["object_type"] == "observation" for item in segments + changes)
    assert all(
        item["metadata"]["dimension"] == "dim:heart_rate"
        for item in segments + changes
    )
    assert all(
        item["metadata"].get("mechanical_threshold_event") is True
        for item in changes
    )
    assert not any(
        item["object_type"] == ObjectType.CLAIM.value
        for item in store.list_payloads()
    )

    retry = service.ingest_numeric_series(
        hr,
        series_id="hr-session-1",
        samples=samples,
        policy=MechanicalSeriesPolicy(
            tolerance=3.0,
            change_threshold=10.0,
            max_gap_seconds=120.0,
        ),
        unit="bpm",
        received_at=NOW + timedelta(minutes=10),
    )
    assert retry.reused_existing_count == (
        len(receipt.segment_observation_ids)
        + len(receipt.change_observation_ids)
    )


def test_adapter_requires_explicit_source_dimension_and_nonsemantic_source_class():
    with pytest.raises(ValueError, match="start with 'dim:'"):
        SourceAdapterSpec(
            adapter_id="bad",
            source_kind="payment",
            dimension="finance",
            source_class=SourceClass.USER,
            default_modality="structured",
        )

    with pytest.raises(ValueError, match="USER or SENSOR"):
        SourceAdapterSpec(
            adapter_id="bad-ai",
            source_kind="payment",
            dimension="dim:payment",
            source_class=SourceClass.AI_COGNITION,
            default_modality="structured",
        )




def test_synthetic_test_only_invalid_numeric_batches_create_idempotent_ingest_failure_audits(tmp_path):
    store, _, service = _world(tmp_path)
    sensor = SourceAdapterSpec(
        adapter_id="synthetic_test_only.sensor.numeric.invalid.v1",
        source_kind="synthetic_test_only_temperature",
        dimension="dim:synthetic_test_only_temperature",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    policy = MechanicalSeriesPolicy(
        tolerance=0.1,
        change_threshold=0.5,
        max_gap_seconds=300,
    )
    good = NumericSample(
        external_record_id="synthetic_test_only_sample_invalid_1",
        occurred_at=NOW,
        value=21.5,
        source_locator="synthetic_test_only://temperature/1",
    )
    malformed_non_finite = good.model_copy(update={"value": float("nan")})
    duplicate = good.model_copy(
        update={"occurred_at": NOW + timedelta(seconds=1), "value": 21.6}
    )
    cases = (
        ("synthetic_test_only_numeric_empty_batch_1", (), "samples must not be empty"),
        ("synthetic_test_only_numeric_duplicate_id_batch_1", (good, duplicate), "duplicate external_record_id"),
        ("synthetic_test_only_numeric_non_finite_batch_1", (malformed_non_finite,), "finite"),
    )

    for series_id, samples, expected_error in cases:
        receipt = service.ingest_numeric_series(
            sensor,
            series_id=series_id,
            samples=samples,
            policy=policy,
            unit="celsius",
            received_at=NOW,
        )
        audit = store.get_payload(receipt.audit_observation_id, revision=1)
        assert audit["source_kind"] == "ingest_audit"
        assert audit["metadata"]["mechanical_ingest_failure"] is True
        assert audit["value"]["external_record_id"] == series_id
        assert audit["value"]["field_errors"]
        assert any(
            expected_error.casefold() in item["type"].casefold()
            or expected_error.casefold() in item["location"].casefold()
            for item in audit["value"]["field_errors"]
        )

        revision_before_replay = store.current_world_revision()
        replay = service.ingest_numeric_series(
            sensor,
            series_id=series_id,
            samples=samples,
            policy=policy,
            unit="celsius",
            received_at=NOW,
        )
        assert replay.audit_observation_id == receipt.audit_observation_id
        assert store.current_world_revision() == revision_before_replay

    assert not any(
        item.get("modality") in {"numeric_segment", "numeric_change"}
        and (item.get("metadata") or {}).get("series_id") in {
            "synthetic_test_only_numeric_empty_batch_1",
            "synthetic_test_only_numeric_duplicate_id_batch_1",
            "synthetic_test_only_numeric_non_finite_batch_1",
        }
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )



def test_invalid_numeric_mapping_without_series_id_has_distinct_audit_identity(tmp_path):
    store, _, service = _world(tmp_path)
    sensor = SourceAdapterSpec(
        adapter_id="sensor.numeric.missing-id.v1",
        source_kind="temperature",
        dimension="dim:temperature",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    policy = {
        "tolerance": 0.1,
        "change_threshold": 0.5,
        "max_gap_seconds": 300,
    }
    first_samples = [{
        "external_record_id": "sample-1",
        "occurred_at": NOW,
        "value": 21.5,
    }]
    second_samples = [{
        "external_record_id": "sample-2",
        "occurred_at": NOW,
        "value": 22.5,
    }]
    first = service.ingest_numeric_series(
        sensor,
        series_id=None,
        samples=first_samples,
        policy=policy,
        received_at=NOW,
    )
    second = service.ingest_numeric_series(
        sensor,
        series_id=None,
        samples=second_samples,
        policy=policy,
        received_at=NOW,
    )
    assert first.audit_observation_id != second.audit_observation_id
    first_payload = store.get_payload(first.audit_observation_id, revision=1)
    second_payload = store.get_payload(second.audit_observation_id, revision=1)
    assert any(item["location"] == "$input" for item in first_payload["value"]["field_errors"])
    assert any(item["location"] == "$input" for item in second_payload["value"]["field_errors"])
    assert "sample-1" not in str(first_payload)
    assert "sample-2" not in str(second_payload)


def test_structured_identity_hash_prevents_delimiter_boundary_collision(tmp_path):
    store, _, service = _world(tmp_path)
    first_spec = SourceAdapterSpec(
        adapter_id="a|b",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    second_spec = SourceAdapterSpec(
        adapter_id="a",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )

    first = service.ingest_record(
        first_spec,
        RealityRecord(
            external_record_id="c",
            occurred_at=NOW,
            received_at=NOW,
            value="first",
        ),
    )
    second = service.ingest_record(
        second_spec,
        RealityRecord(
            external_record_id="b|c",
            occurred_at=NOW,
            received_at=NOW,
            value="second",
        ),
    )

    assert first.observation_id != second.observation_id
    assert len(store.list_payloads(object_type=ObjectType.OBSERVATION)) == 2


def test_identity_text_is_canonicalized_and_subjects_are_isolated(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    spec = SourceAdapterSpec(
        adapter_id="  notes.v1  ",
        source_kind="  note  ",
        dimension="  dim:notes  ",
        source_class=SourceClass.USER,
        schema_version="  1  ",
        default_modality="  text  ",
    )
    record = RealityRecord(
        external_record_id="  note-1  ",
        external_revision="  7  ",
        occurred_at=NOW,
        received_at=NOW,
        value="买牛奶",
    )

    assert spec.adapter_id == "notes.v1"
    assert spec.dimension == "dim:notes"
    assert record.external_record_id == "note-1"
    assert record.external_revision == "7"

    user_one = RealityIngestService(store=store, subject_id=" user_1 ")
    user_two = RealityIngestService(store=store, subject_id="user_2")

    one = user_one.ingest_record(spec, record)
    one_retry = user_one.ingest_record(
        spec,
        record.model_copy(
            update={
                "external_record_id": "note-1",
                "external_revision": "7",
            }
        ),
    )
    two = user_two.ingest_record(spec, record)

    assert one_retry.observation_id == one.observation_id
    assert one_retry.reused_existing is True
    assert two.observation_id != one.observation_id
    assert store.get_payload(one.observation_id)["subject_id"] == "user_1"
    assert store.get_payload(two.observation_id)["subject_id"] == "user_2"


def test_same_source_revision_cannot_silently_change_adapter_semantics(tmp_path):
    store, _, service = _world(tmp_path)
    base = SourceAdapterSpec(
        adapter_id="notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="note-1",
        external_revision="3",
        occurred_at=NOW,
        received_at=NOW,
        value="same source payload",
        source_locator="content://notes/note-1",
    )
    service.ingest_record(base, record)

    rerouted = base.model_copy(update={"dimension": "dim:relationship"})
    with pytest.raises(ValueError, match="adapter semantics"):
        service.ingest_record(rerouted, record)

    reclassified = base.model_copy(update={"source_class": SourceClass.SENSOR})
    with pytest.raises(ValueError, match="adapter semantics"):
        service.ingest_record(reclassified, record)


def test_generic_reality_record_preserves_time_interval(tmp_path):
    store, _, service = _world(tmp_path)
    calendar = SourceAdapterSpec(
        adapter_id="calendar.v1",
        source_kind="calendar_event",
        dimension="dim:calendar",
        source_class=SourceClass.USER,
        default_modality="structured_record",
    )
    end = NOW + timedelta(hours=2)

    receipt = service.ingest_record(
        calendar,
        RealityRecord(
            external_record_id="meeting-1",
            occurred_at=NOW,
            occurred_end_at=end,
            received_at=NOW - timedelta(minutes=1),
            value={"title": "project review"},
        ),
    )
    payload = store.get_payload(receipt.observation_id)

    assert payload["occurred"]["start"].startswith(NOW.isoformat().replace("+00:00", ""))
    assert payload["occurred"]["end"].startswith(end.isoformat().replace("+00:00", ""))
    assert payload["metadata"]["occurred_end_at_original"] == end.isoformat()


def test_non_not_found_storage_failure_is_not_misclassified_as_missing(
    tmp_path,
    monkeypatch,
):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="note-1",
        occurred_at=NOW,
        received_at=NOW,
        value="x",
    )

    def broken_get_payload(*args, **kwargs):
        raise StoreError(
            ErrorCode.STORAGE_FAILURE,
            "simulated corrupt payload",
            context={"reason": "test_corruption"},
        )

    monkeypatch.setattr(store, "get_payload", broken_get_payload)
    with pytest.raises(StoreError) as exc_info:
        service.ingest_record(spec, record)
    assert exc_info.value.code == ErrorCode.STORAGE_FAILURE


def test_retry_through_commit_path_is_idempotent_under_race_window(
    tmp_path,
    monkeypatch,
):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="note-race",
        occurred_at=NOW,
        received_at=NOW,
        value="same logical request",
    )

    first = service.ingest_record(spec, record)
    first_revision = store.current_world_revision()

    monkeypatch.setattr(service, "_get_payload_if_exists", lambda object_id: None)
    replay = service.ingest_record(spec, record)

    assert replay.observation_id == first.observation_id
    assert replay.reused_existing is True
    assert store.current_world_revision() == first_revision


def test_numeric_series_rejects_mutated_content_under_same_series_identity(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="sensor.hr.v1",
        source_kind="heart_rate",
        dimension="dim:heart_rate",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    samples = [
        NumericSample(
            external_record_id="hr-1",
            occurred_at=NOW,
            value=70.0,
        ),
        NumericSample(
            external_record_id="hr-2",
            occurred_at=NOW + timedelta(seconds=30),
            value=71.0,
        ),
    ]
    policy = MechanicalSeriesPolicy(
        tolerance=10.0,
        change_threshold=20.0,
        max_gap_seconds=60.0,
    )
    service.ingest_numeric_series(
        spec,
        series_id="window-1",
        samples=samples,
        policy=policy,
        unit="bpm",
        received_at=NOW + timedelta(minutes=1),
    )

    mutated = [
        samples[0],
        samples[1].model_copy(update={"value": 72.0}),
    ]
    with pytest.raises(ValueError, match="numeric series identity conflict"):
        service.ingest_numeric_series(
            spec,
            series_id="window-1",
            samples=mutated,
            policy=policy,
            unit="bpm",
            received_at=NOW + timedelta(minutes=2),
        )

    with pytest.raises(ValueError, match="numeric series identity conflict"):
        service.ingest_numeric_series(
            spec,
            series_id="window-1",
            samples=samples,
            policy=policy.model_copy(update={"tolerance": 11.0}),
            unit="bpm",
            received_at=NOW + timedelta(minutes=2),
        )


def test_numeric_contract_rejects_non_finite_values():
    with pytest.raises(ValueError):
        NumericSample(
            external_record_id="bad",
            occurred_at=NOW,
            value=float("nan"),
        )
    with pytest.raises(ValueError):
        MechanicalSeriesPolicy(
            tolerance=float("inf"),
            change_threshold=1.0,
            max_gap_seconds=60.0,
        )


def test_synthetic_test_only_public_ingest_boundary_revalidates_model_copy_mutations(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.notes.v1",
        source_kind="note",
        dimension="dim:synthetic_test_only_notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="synthetic_test_only_note_1",
        occurred_at=NOW,
        received_at=NOW,
        value="synthetic_test_only valid text",
    )

    dirty_spec = spec.model_copy(
        update={"source_class": SourceClass.AI_COGNITION}
    )
    with pytest.raises(ValueError, match="USER or SENSOR"):
        service.ingest_record(dirty_spec, record)

    dirty_record = record.model_copy(update={"value": b"synthetic_test_only raw bytes"})
    with pytest.raises(ValueError, match="raw binary payloads"):
        service.ingest_record(spec, dirty_record)

    sensor = SourceAdapterSpec(
        adapter_id="synthetic_test_only.sensor.hr.v1",
        source_kind="synthetic_test_only_heart_rate",
        dimension="dim:synthetic_test_only_heart_rate",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    samples = (
        NumericSample(
            external_record_id="synthetic_test_only_hr_1",
            occurred_at=NOW,
            value=70.0,
        ),
        NumericSample(
            external_record_id="synthetic_test_only_hr_2",
            occurred_at=NOW + timedelta(seconds=10),
            value=71.0,
        ),
    )
    dirty_policy = MechanicalSeriesPolicy(
        tolerance=2.0,
        change_threshold=10.0,
        max_gap_seconds=60.0,
    ).model_copy(update={"change_threshold": 0.0})
    failed_policy = service.ingest_numeric_series(
        sensor,
        series_id="synthetic_test_only_dirty_policy_window",
        samples=samples,
        policy=dirty_policy,
        unit="bpm",
        received_at=NOW + timedelta(minutes=1),
    )
    policy_audit = store.get_payload(failed_policy.audit_observation_id, revision=1)
    assert policy_audit["metadata"]["mechanical_ingest_failure"] is True
    assert any(
        item["location"] in {"policy.change_threshold", "change_threshold"}
        for item in policy_audit["value"]["field_errors"]
    )
    assert not any(
        item.get("modality") in {"numeric_segment", "numeric_change"}
        and (item.get("metadata") or {}).get("series_id")
        == "synthetic_test_only_dirty_policy_window"
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )


def test_numeric_change_is_not_fabricated_across_unobserved_gap(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="sensor.temperature.v1",
        source_kind="temperature",
        dimension="dim:temperature",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    samples = (
        NumericSample(
            external_record_id="temp-1",
            occurred_at=NOW,
            value=20.0,
            source_locator="sensor://temperature/temp-1",
        ),
        NumericSample(
            external_record_id="temp-2",
            occurred_at=NOW + timedelta(minutes=30),
            value=35.0,
            source_locator="sensor://temperature/temp-2",
        ),
    )

    receipt = service.ingest_numeric_series(
        spec,
        series_id="gap-window",
        samples=samples,
        policy=MechanicalSeriesPolicy(
            tolerance=1.0,
            change_threshold=5.0,
            max_gap_seconds=60.0,
        ),
        unit="C",
        received_at=NOW + timedelta(minutes=31),
    )

    assert len(receipt.segment_observation_ids) == 2
    assert receipt.change_observation_ids == ()

    first_segment = store.get_payload(receipt.segment_observation_ids[0])
    second_segment = store.get_payload(receipt.segment_observation_ids[1])
    assert first_segment["metadata"]["source_record_range"] == {
        "first": "temp-1",
        "last": "temp-1",
        "count": 1,
    }
    assert second_segment["metadata"]["source_record_range"] == {
        "first": "temp-2",
        "last": "temp-2",
        "count": 1,
    }
    assert first_segment["metadata"]["source_locator_range"] == {
        "first": "sensor://temperature/temp-1",
        "last": "sensor://temperature/temp-1",
    }
    assert second_segment["metadata"]["source_locator_range"] == {
        "first": "sensor://temperature/temp-2",
        "last": "sensor://temperature/temp-2",
    }


def test_failure_audit_identity_preserves_external_revision_and_adapter_semantics(tmp_path):
    store, _, service = _world(tmp_path)
    spec_v1 = SourceAdapterSpec(
        adapter_id="calendar.v1",
        source_kind="calendar_event",
        dimension="dim:calendar",
        source_class=SourceClass.USER,
        schema_version="1",
        default_modality="structured_record",
    )
    spec_v2 = spec_v1.model_copy(update={"schema_version": "2"})

    first = service.ingest_mapping(
        spec_v1,
        {
            "external_record_id": "event-1",
            "external_revision": "1",
            "occurred_at": NOW,
            "value": b"invalid-binary",
            "source_locator": "content://calendar/event-1",
        },
        failure_time=NOW,
    )
    second = service.ingest_mapping(
        spec_v1,
        {
            "external_record_id": "event-1",
            "external_revision": "2",
            "occurred_at": NOW,
            "value": b"invalid-binary",
            "source_locator": "content://calendar/event-1",
        },
        failure_time=NOW + timedelta(seconds=1),
    )
    third = service.ingest_mapping(
        spec_v2,
        {
            "external_record_id": "event-1",
            "external_revision": "2",
            "occurred_at": NOW,
            "value": b"invalid-binary",
            "source_locator": "content://calendar/event-1",
        },
        failure_time=NOW + timedelta(seconds=2),
    )

    assert len({
        first.audit_observation_id,
        second.audit_observation_id,
        third.audit_observation_id,
    }) == 3

    p1 = store.get_payload(first.audit_observation_id)
    p2 = store.get_payload(second.audit_observation_id)
    p3 = store.get_payload(third.audit_observation_id)
    assert p1["value"]["external_revision"] == "1"
    assert p2["value"]["external_revision"] == "2"
    assert p3["metadata"]["source_schema_version"] == "2"
    assert p3["metadata"]["failure_digest"]


def test_nested_binary_in_model_value_is_rejected_without_recursive_crash(tmp_path):
    from pydantic import BaseModel

    class WrappedPayload(BaseModel):
        blob: bytes

    _, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="wrapped.v1",
        source_kind="wrapped",
        dimension="dim:wrapped",
        source_class=SourceClass.USER,
        default_modality="structured",
    )

    with pytest.raises(ValueError, match="raw binary payloads"):
        service.ingest_record(
            spec,
            RealityRecord(
                external_record_id="wrapped-1",
                occurred_at=NOW,
                received_at=NOW,
                value=WrappedPayload(blob=b"abc"),
            ),
        )

    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(ValueError):
        service.ingest_record(
            spec,
            RealityRecord(
                external_record_id="cycle-1",
                occurred_at=NOW,
                received_at=NOW,
                value=cyclic,
            ),
        )


def test_large_numeric_segment_keeps_compact_source_provenance(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="sensor.steps.v1",
        source_kind="step_counter",
        dimension="dim:steps",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    samples = tuple(
        NumericSample(
            external_record_id=f"step-{i:04d}",
            occurred_at=NOW + timedelta(seconds=i),
            value=1000.0 + (i % 2),
            source_locator=f"sensor://steps/{i:04d}",
        )
        for i in range(1000)
    )

    receipt = service.ingest_numeric_series(
        spec,
        series_id="steps-window-large",
        samples=samples,
        policy=MechanicalSeriesPolicy(
            tolerance=2.0,
            change_threshold=100.0,
            max_gap_seconds=2.0,
        ),
        unit="count",
        received_at=NOW + timedelta(minutes=30),
    )

    assert len(receipt.segment_observation_ids) == 1
    payload = store.get_payload(receipt.segment_observation_ids[0])
    metadata = payload["metadata"]
    assert metadata["source_record_range"] == {
        "first": "step-0000",
        "last": "step-0999",
        "count": 1000,
    }
    assert "source_record_ids" not in metadata
    assert "source_locators" not in metadata
    assert metadata["source_record_ids_digest"]


def test_mapping_ingest_surfaces_mutated_source_identity_without_failure_audit(tmp_path):
    store, _, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.mapping.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    original = {
        "external_record_id": "mapped-note-17",
        "external_revision": "4",
        "occurred_at": NOW,
        "received_at": NOW,
        "value": "先记下这份原始便笺。",
        "source_locator": "content://notes/17",
    }
    first = service.ingest_mapping(spec, original, failure_time=NOW)
    assert first.reused_existing is False

    mutated = {**original, "value": "被悄悄替换的另一份便笺。"}
    with pytest.raises(SourceIdentityConflict, match="source record identity conflict"):
        service.ingest_mapping(spec, mutated, failure_time=NOW + timedelta(seconds=1))

    payloads = store.list_payloads(subject_id="user_1")
    assert store.get_payload(first.observation_id)["value"] == "先记下这份原始便笺。"
    assert not any(
        item.get("source_kind") == "ingest_audit"
        and item.get("value", {}).get("external_record_id") == "mapped-note-17"
        for item in payloads
    )



def test_rejected_ingest_audit_cannot_ground_claim_recall_or_summary_after_restart(
    tmp_path,
):
    """Failed-source audit stays inspectable but cannot re-enter memory cognition."""
    from aios_core.cleaning import GarbageSourceAdmission
    from aios_core.contracts.refs import ObjectRef
    from aios_core.runtime.capabilities import CapabilityCall
    from aios_core.runtime.cognitive_runtime import ModelDirective
    from aios_core.runtime.turn_runtime import FusedTurnRuntime
    from aios_core.writeback.cognition import (
        ClaimWriteRequest,
        CognitionWritebackService,
    )

    db = tmp_path / "rejected-ingest-audit-quarantine.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    camera = SourceAdapterSpec(
        adapter_id="camera.raw.quarantine.v1",
        source_kind="camera",
        dimension="dim:camera_visual",
        source_class=SourceClass.SENSOR,
        default_modality="image",
    )
    receipt = service.ingest_mapping(
        camera,
        {
            "external_record_id": "camera-raw-blocked-49018",
            "external_revision": "1",
            "occurred_at": NOW,
            "received_at": NOW,
            "value": b"rejected raw camera bytes must never become cognition",
            "source_locator": "media://camera/raw-blocked-49018",
        },
        failure_time=NOW,
    )
    audit = store.get_payload(receipt.audit_observation_id, revision=1)
    audit_ref = ObjectRef(object_id=receipt.audit_observation_id, revision=1)

    # Preserve the rejected input and its deterministic audit explanation.
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert audit["value"]["external_record_id"] == "camera-raw-blocked-49018"
    assert "raw_bytes" not in audit
    assert GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    ).is_admitted(
        audit_ref.object_id,
        ObjectType.OBSERVATION.value,
        audit,
    ) is False

    # Simulate a legacy/imported CURRENT Summary that bypassed the writer gate.
    # Its exact source edge is structurally complete, but the source is a failed
    # ingest audit and must invalidate the whole Summary at read time.
    from aios_core.contracts.enums import MaintenanceClass, SummaryStatus
    from aios_core.contracts.models import Dependency, Summary
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.refs import SourceRef
    from aios_core.contracts.time import TemporalExtent, TimePrecision

    summary_id = "sum_bypassed_failed_ingest_audit_001"
    summary_window = TemporalExtent(
        start=NOW - timedelta(days=1),
        end=NOW,
        precision=TimePrecision.DAY,
    )
    forged_summary = Summary(
        object_id=summary_id,
        subject_id="user_1",
        occurred=summary_window,
        learned_at=NOW + timedelta(minutes=1),
        recorded_at=NOW + timedelta(minutes=1),
        source_refs=[SourceRef(object_id=audit_ref.object_id, revision=1)],
        created_by="test:legacy-imported-summary",
        summary_time=summary_window,
        granularity="day",
        content="伪造的失败输入汇总，不应进入长期记忆。",
        source_world_revision=int(store.current_world_revision()),
        coverage={
            "dimension": AUDIT_DIMENSION,
            "source_count": 1,
            "truncated": False,
        },
        summary_status=SummaryStatus.CURRENT,
        metadata={
            "dimension": AUDIT_DIMENSION,
            "summary_kind": "single_dimension_temporal",
        },
    )
    summary_ref = ObjectRef(object_id=summary_id, revision=1)
    support_edge = Dependency(
        object_id="dep_bypassed_failed_ingest_audit_source",
        subject_id="user_1",
        learned_at=NOW + timedelta(minutes=1),
        recorded_at=NOW + timedelta(minutes=1),
        created_by="test:legacy-imported-summary",
        dependent_ref=summary_ref,
        dependency_ref=audit_ref,
        dependency_type="summary_uses_source",
    )
    store.commit(
        [forged_summary, support_edge],
        OperationRequest(
            operation_name="test.seed_bypassed_failed_ingest_summary",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed a structurally complete but inadmissible imported summary",
            idempotency_key="test:bypassed-failed-ingest-summary",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        ),
    )
    forged_payload = store.get_payload(summary_id, revision=1)
    assert forged_payload["summary_status"] == SummaryStatus.CURRENT.value
    assert GarbageSourceAdmission(
        store=store,
        subject_ids=("user_1",),
    ).is_admitted(
        summary_id,
        ObjectType.SUMMARY.value,
        forged_payload,
    ) is False

    # SourceClass.SENSOR is retained as adapter provenance, but the mechanical
    # failure marker prevents direct Claim writeback from treating the audit as
    # accepted reality evidence.
    with pytest.raises(ValueError, match="leaf-grounded evidence closure rejected"):
        CognitionWritebackService(
            store=store,
            index=index,
            subject_id="user_1",
        ).commit_claim(
            ClaimWriteRequest(
                content="不应从一条录入失败审计推断长期事实。",
                evidence_refs=(audit_ref,),
                confidence=0.99,
                dimension="dim:camera_visual",
            ),
            learned_at=NOW + timedelta(minutes=1),
        )
    assert not any(
        item.get("object_type") == "claim"
        and item.get("content") == "不应从一条录入失败审计推断长期事实。"
        for item in store.list_payloads(subject_id="user_1")
    )

    search_query = "camera-raw-blocked-49018"
    raw_index_candidates = index.recall_candidates(
        search_query,
        subject="user_1",
        object_types=(ObjectType.OBSERVATION.value,),
        limit=10,
    )
    assert receipt.audit_observation_id in {
        hit.object_id for hit in raw_index_candidates.hits
    }

    def search_model(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": search_query, "limit": 10},
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.name == "search_world"
        assert result.ok is True
        assert receipt.audit_observation_id not in {
            item["object_id"] for item in result.data
        }
        return ModelDirective(response="录入失败审计已隔离，不进入聊天记忆。")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=search_model,
        dimension_summary_handler=lambda _prepared: "不应生成失败审计总结",
    )
    first_chat = runtime.run_turn(
        session_id="rejected-audit-search-before-restart",
        turn_index=1,
        user_input="请判断之前那条外部输入是否可作为长期记忆。",
        occurred_at=NOW + timedelta(minutes=2),
    )
    assert first_chat.runtime.response == "录入失败审计已隔离，不进入聊天记忆。"

    # Even the normal dimension-summary scheduler must not consume the audit.
    scheduled = runtime.run_due_dimension_summaries(
        now=NOW + timedelta(days=2),
        scales=("day",),
        dimensions=(AUDIT_DIMENSION,),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert scheduled.commits == ()
    assert not any(
        item.get("object_type") == "summary"
        and item.get("metadata", {}).get("dimension") == AUDIT_DIMENSION
        and item.get("summary_status") == "current"
        and item.get("object_id") != summary_id
        for item in store.list_payloads(subject_id="user_1")
    )

    # The audit remains directly readable for operations, while a fresh runtime
    # after restart applies the same admission boundary to an ordinary chat query.
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    persisted_audit = reopened.get_payload(
        receipt.audit_observation_id,
        revision=1,
    )
    assert persisted_audit["metadata"]["mechanical_ingest_failure"] is True
    restarted = FusedTurnRuntime(
        store=reopened,
        index=reopened_index,
        model_handler=search_model,
        dimension_summary_handler=lambda _prepared: "不应生成失败审计总结",
    )
    second_chat = restarted.run_turn(
        session_id="rejected-audit-search-after-restart",
        turn_index=1,
        user_input="继续检查此前那项输入的处理结果。",
        occurred_at=NOW + timedelta(days=2, minutes=5),
    )
    assert second_chat.runtime.response == "录入失败审计已隔离，不进入聊天记忆。"

@pytest.mark.parametrize("failure_stage", ["index_catch_up", "observation_listener"])
def test_post_commit_reality_errors_are_not_recorded_as_invalid_input_audits(
    tmp_path,
    monkeypatch,
    failure_stage,
):
    store, index, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="notes.post-commit.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    payload = {
        "external_record_id": f"note-post-commit-{failure_stage}",
        "external_revision": "1",
        "occurred_at": NOW,
        "received_at": NOW,
        "value": "valid source record committed before a post-commit failure",
    }
    original_catch_up = index.catch_up

    if failure_stage == "index_catch_up":
        def fail_catch_up(*args, **kwargs):
            raise ValueError("synthetic index catch-up failure after World commit")

        monkeypatch.setattr(index, "catch_up", fail_catch_up)
    else:
        def fail_listener(_ref):
            raise ValueError("synthetic observation listener failure after World commit")

        service.observation_listener = fail_listener

    with pytest.raises(ValueError, match="synthetic .* failure after World commit"):
        service.ingest_mapping(spec, payload, failure_time=NOW)

    observations = list(
        store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )
    persisted = [
        item for item in observations
        if (item.get("metadata") or {}).get("external_record_id")
        == payload["external_record_id"]
    ]
    assert len(persisted) == 1
    persisted_id = persisted[0]["object_id"]
    assert persisted[0]["metadata"].get("mechanical_ingest_failure") is not True

    failure_audits = [
        item for item in observations
        if item.get("modality") == "adapter_failure"
        and (item.get("value") or {}).get("external_record_id")
        == payload["external_record_id"]
    ]
    assert failure_audits == []
    committed_world_revision = store.current_world_revision()

    # Recovery/retry must reuse the committed source identity and replay the
    # deterministic post-commit observer so derived wake work is not lost.
    observed_notifications = []
    monkeypatch.setattr(index, "catch_up", original_catch_up)
    service.observation_listener = observed_notifications.append
    retry = service.ingest_mapping(spec, payload, failure_time=NOW)
    assert retry.observation_id == persisted_id
    assert retry.reused_existing is True
    assert len(observed_notifications) == 1
    assert observed_notifications[0].object_id == persisted_id
    assert observed_notifications[0].revision == 1
    assert store.current_world_revision() == committed_world_revision


def test_synthetic_external_revision_supersession_is_atomic_and_historical(tmp_path):
    store, index, service = _world(tmp_path)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.lifecycle.v1",
        source_kind="synthetic_test_only_reality",
        dimension="dim:synthetic_test_only_reality",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    first_record = RealityRecord(
        external_record_id="synthetic_test_only_external_1",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW,
        value="synthetic_test_only prior revision fact",
        provenance={"fixture": "synthetic_test_only"},
    )
    first = service.ingest_record(spec, first_record)
    claim = CognitionWritebackService(
        store=store, index=index, subject_id="user_1"
    ).commit_claim(
        ClaimWriteRequest(
            content="synthetic_test_only claim based on old source",
            evidence_refs=(ObjectRef(object_id=first.observation_id, revision=1),),
            confidence=0.9,
            dimension="dim:synthetic_test_only_reality",
            metadata={"synthetic_test_only": True},
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    day_start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    summaries = DimensionSummaryService(
        store=store,
        index=index,
        subject_id="user_1",
        source_subject_ids=("user_1",),
        admission_subject_ids=("user_1",),
    )
    prepared = summaries.prepare(
        dimension="dim:synthetic_test_only_reality",
        granularity="day",
        window_start=day_start,
        window_end=day_start + timedelta(days=1) - timedelta(microseconds=1),
    )
    summary = summaries.commit(
        prepared,
        content="synthetic_test_only summary of prior source",
        generated_at=NOW + timedelta(minutes=2),
    )
    changed_at = NOW + timedelta(minutes=5)
    replacement_record = RealityRecord(
        external_record_id="synthetic_test_only_external_1",
        external_revision="2",
        supersedes_external_revision="1",
        occurred_at=NOW,
        received_at=changed_at,
        value="synthetic_test_only corrected replacement fact",
        provenance={"fixture": "synthetic_test_only"},
    )
    replacement = service.ingest_record(spec, replacement_record)
    assert replacement.operation_id is not None
    assert replacement.commit_result is not None
    assert replacement.commit_result.idempotent_replay is False
    replacement_revision_before_replay = store.current_world_revision()
    replacement_replay = service.ingest_record(spec, replacement_record)
    assert replacement_replay.reused_existing is True
    assert replacement_replay.world_revision == replacement.world_revision
    assert replacement_replay.operation_id == replacement.operation_id
    assert replacement_replay.commit_result == replacement.commit_result
    assert replacement_replay.commit_result is not None
    assert replacement_replay.commit_result.idempotent_replay is False
    assert store.current_world_revision() == replacement_revision_before_replay
    assert replacement.superseded_ref == ObjectRef(object_id=first.observation_id, revision=1)
    assert store.get_payload(first.observation_id)["status"] == "superseded"
    assert store.get_payload(replacement.observation_id)["status"] == "active"
    assert store.get_payload(claim.claim_id)["status"] == "stale_review_required"
    assert store.get_payload(claim.evidence_set_id)["stale"] is True
    assert store.get_payload(summary.object_id)["summary_status"] == "stale"
    assert store.get_payload(summary.object_id)["status"] == "stale_review_required"

    before = index.recall_candidates(
        "synthetic_test_only prior revision fact",
        subject="user_1",
        dimension="dim:synthetic_test_only_reality",
        object_types=("observation",),
        as_of=NOW + timedelta(minutes=4),
    )
    after = index.recall_candidates(
        "synthetic_test_only corrected replacement fact",
        subject="user_1",
        dimension="dim:synthetic_test_only_reality",
        object_types=("observation",),
        as_of=changed_at,
    )
    assert first.observation_id in {hit.object_id for hit in before.hits}
    assert replacement.observation_id in {hit.object_id for hit in after.hits}
    assert first.observation_id not in {hit.object_id for hit in after.hits}

    admission = GarbageSourceAdmission(store=store, subject_ids=("user_1",))
    historical_cutoff = NOW + timedelta(minutes=4)
    original = store.get_payload(first.observation_id, revision=1)
    original_claim = store.get_payload(claim.claim_id, revision=1)
    original_evidence_set = store.get_payload(claim.evidence_set_id, revision=1)
    assert admission.is_admitted(
        first.observation_id, ObjectType.OBSERVATION.value, original,
        knowledge_cutoff=historical_cutoff,
    )
    assert admission.is_admitted(
        claim.claim_id, ObjectType.CLAIM.value, original_claim,
        knowledge_cutoff=historical_cutoff,
    )
    assert admission.is_admitted(
        claim.evidence_set_id, ObjectType.EVIDENCE_SET.value, original_evidence_set,
        knowledge_cutoff=historical_cutoff,
    )
    assert not admission.is_admitted(
        first.observation_id, ObjectType.OBSERVATION.value, original,
        knowledge_cutoff=changed_at,
    )
    assert not admission.is_admitted(
        claim.claim_id, ObjectType.CLAIM.value, original_claim,
        knowledge_cutoff=changed_at,
    )
    assert not admission.is_admitted(
        claim.evidence_set_id, ObjectType.EVIDENCE_SET.value, original_evidence_set,
        knowledge_cutoff=changed_at,
    )
    historical_summary = store.get_payload(summary.object_id, knowledge_cutoff=historical_cutoff)
    assert historical_summary["summary_status"] == "current"

    recalled = []

    def model_handler(snapshot):
        if not snapshot.capability_history:
            return ModelDirective(
                capability_calls=(
                    CapabilityCall(
                        name="search_world",
                        arguments={"query": "synthetic_test_only", "limit": 50},
                    ),
                )
            )
        result = snapshot.capability_history[-1]
        assert result.ok is True
        recalled.extend(result.data)
        return ModelDirective(response="synthetic_test_only source lifecycle chat recall completed")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model_handler,
        subject_id="user_1",
    )
    outcome = runtime.run_turn(
        session_id="synthetic_test_only_source_lifecycle_recall",
        turn_index=1,
        user_input="Search synthetic_test_only source memory.",
        current_topic="synthetic_test_only source memory",
        occurred_at=changed_at + timedelta(minutes=1),
    )
    assert outcome.runtime.response == "synthetic_test_only source lifecycle chat recall completed"
    recalled_ids = {item["object_id"] for item in recalled}
    assert replacement.observation_id in recalled_ids
    assert first.observation_id not in recalled_ids

    retry_world_revision = store.current_world_revision()
    notifications = []
    service.observation_listener = notifications.append
    replayed_retired_source = service.ingest_record(spec, first_record)
    assert replayed_retired_source.reused_existing is True
    assert replayed_retired_source.observation_id == first.observation_id
    assert replayed_retired_source.world_revision == first.world_revision
    assert replayed_retired_source.operation_id == first.operation_id
    assert replayed_retired_source.commit_result == first.commit_result
    assert notifications == []
    assert store.current_world_revision() == retry_world_revision

    with pytest.raises(ValueError, match="supersedes_external_revision"):
        service.ingest_record(
            spec,
            RealityRecord(
                external_record_id="synthetic_test_only_external_1",
                external_revision="3",
                occurred_at=NOW,
                received_at=changed_at + timedelta(minutes=2),
                value="synthetic_test_only unpinned third revision rejected",
                provenance={"fixture": "synthetic_test_only"},
            ),
        )


def test_synthetic_source_withdrawal_preserves_history_and_hides_current_revision(tmp_path):
    store, index, service = _world(tmp_path)
    database_path = store.db_path
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.withdrawal.v1",
        source_kind="synthetic_test_only_withdrawal",
        dimension="dim:synthetic_test_only_withdrawal",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    original_record = RealityRecord(
        external_record_id="synthetic_test_only_withdrawal_1",
        occurred_at=NOW,
        received_at=NOW,
        value="synthetic_test_only withdraw me",
        provenance={"fixture": "synthetic_test_only"},
    )
    first = service.ingest_record(spec, original_record)
    withdrawn_at = NOW + timedelta(minutes=3)
    withdrawal_reason = "synthetic_test_only adapter source was withdrawn upstream"
    result = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_withdrawal_1",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=withdrawal_reason,
    )
    assert result.world_revision > first.world_revision
    assert store.get_payload(first.observation_id, revision=1)["status"] == "active"
    assert store.get_payload(first.observation_id)["status"] == "retracted"
    assert store.get_payload(first.observation_id)["metadata"]["source_lifecycle"]["action"] == "withdrawn"

    # Simulate process restart: discard the original Store/Service objects and
    # reconstruct them against the same durable SQLite database.
    restarted_store = SQLiteWorldStore(database_path)
    restarted_index = WorldSearchIndex(database_path, store=restarted_store)
    restarted_index.rebuild()
    restarted_service = RealityIngestService(
        store=restarted_store,
        index=restarted_index,
    )
    retry_world_revision = restarted_store.current_world_revision()
    notifications = []
    restarted_service.observation_listener = notifications.append

    replayed_withdrawal = restarted_service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_withdrawal_1",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=withdrawal_reason,
    )
    assert replayed_withdrawal.idempotent_replay is True
    assert replayed_withdrawal.operation_id == result.operation_id
    assert replayed_withdrawal.world_revision == result.world_revision
    assert restarted_store.current_world_revision() == retry_world_revision
    assert notifications == []

    # Change only the reason: a different request must not be accepted as
    # the exact replay or rewrite the previously committed lifecycle event.
    with pytest.raises(ValueError, match="exactly one active current revision"):
        restarted_service.withdraw_record(
            spec,
            external_record_id="synthetic_test_only_withdrawal_1",
            external_revision="1",
            withdrawn_at=withdrawn_at,
            reason="synthetic_test_only changed reason only",
        )
    assert restarted_store.current_world_revision() == retry_world_revision

    # Change only the timestamp: this must be rejected independently too.
    with pytest.raises(ValueError, match="exactly one active current revision"):
        restarted_service.withdraw_record(
            spec,
            external_record_id="synthetic_test_only_withdrawal_1",
            external_revision="1",
            withdrawn_at=withdrawn_at + timedelta(minutes=1),
            reason=withdrawal_reason,
        )
    assert restarted_store.current_world_revision() == retry_world_revision

    historical = restarted_store.get_payload(first.observation_id, revision=1)
    current = restarted_store.get_payload(first.observation_id)
    assert historical["status"] == "active"
    assert current["status"] == "retracted"
    lifecycle = current["metadata"]["source_lifecycle"]
    assert lifecycle["action"] == "withdrawn"
    assert lifecycle["changed_at"] == withdrawn_at.isoformat()
    assert lifecycle["reason"] == withdrawal_reason

    admission = GarbageSourceAdmission(
        store=restarted_store,
        subject_ids=("user_1",),
    )
    assert not admission.is_admitted(
        first.observation_id,
        ObjectType.OBSERVATION.value,
        current,
    )

    replayed_withdrawn_source = restarted_service.ingest_record(spec, original_record)
    assert replayed_withdrawn_source.reused_existing is True
    assert replayed_withdrawn_source.observation_id == first.observation_id
    assert notifications == []
    assert restarted_store.current_world_revision() == retry_world_revision



def test_synthetic_reality_withdrawal_cannot_be_replayed_across_subjects_after_restart(
    tmp_path,
):
    store, index, service = _world(tmp_path)
    database_path = store.db_path
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.subject_withdrawal.v1",
        source_kind="synthetic_test_only_subject_withdrawal",
        dimension="dim:synthetic_test_only_subject_withdrawal",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    source = service.ingest_record(
        spec,
        RealityRecord(
            external_record_id="synthetic_test_only_shared_subject_identity",
            external_revision="1",
            occurred_at=NOW,
            received_at=NOW,
            value="synthetic_test_only user_1 private withdrawal source",
            provenance={"fixture": "synthetic_test_only"},
        ),
    )
    withdrawn_at = NOW + timedelta(minutes=3)
    reason = "synthetic_test_only exact source withdrawal for user_1"
    original = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_subject_identity",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=reason,
    )
    assert store.get_payload(source.observation_id)["status"] == "retracted"
    revision_after_withdrawal = store.current_world_revision()

    # Reconstruct the durable World/index after discarding the original objects.
    del service
    del index
    del store
    reopened_store = SQLiteWorldStore(database_path)
    reopened_index = WorldSearchIndex(database_path, store=reopened_store)
    reopened_index.rebuild()

    # The same adapter and external identity under another ordinary user subject
    # must map to a different source identity and reveal no withdrawal receipt.
    other_subject_service = RealityIngestService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_2",
    )
    with pytest.raises(
        ValueError,
        match="withdrawal target does not exist for the exact external identity",
    ):
        other_subject_service.withdraw_record(
            spec,
            external_record_id="synthetic_test_only_shared_subject_identity",
            external_revision="1",
            withdrawn_at=withdrawn_at,
            reason=reason,
        )
    assert reopened_store.current_world_revision() == revision_after_withdrawal

    # The original subject can still replay its exact lifecycle operation after
    # restart, while the other subject cannot address or reveal that receipt.
    original_subject_service = RealityIngestService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_1",
    )
    replay = original_subject_service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_subject_identity",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=reason,
    )
    assert replay.idempotent_replay is True
    assert replay.operation_id == original.operation_id
    assert replay.world_revision == original.world_revision
    assert reopened_store.current_world_revision() == revision_after_withdrawal
    assert reopened_store.get_payload(source.observation_id, revision=1)["status"] == "active"
    assert reopened_store.get_payload(source.observation_id)["status"] == "retracted"


def test_synthetic_ai_self_source_invalidation_is_owner_scoped(tmp_path):
    db = tmp_path / "synthetic_test_only_owner_lifecycle.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index, subject_id=AI_SELF_SUBJECT_ID)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.ai_self_lifecycle.v1",
        source_kind="synthetic_test_only_ai_self",
        dimension="dim:ai_self_maintenance",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    cognition = CognitionWritebackService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
        evidence_subject_ids=(AI_SELF_SUBJECT_ID,),
    )
    with pytest.raises(ValueError, match="AI-Self owner id must not be blank"):
        service.ingest_record(
            spec,
            RealityRecord(
                external_record_id="synthetic_test_only_blank_owner_rejected",
                occurred_at=NOW,
                received_at=NOW,
                value="synthetic_test_only blank owner must be rejected",
                provenance={"ai_self_owner_id": " ", "fixture": "synthetic_test_only"},
            ),
        )
    source_by_owner = {}
    claim_by_owner = {}
    for owner in ("user_1", "user_2"):
        external_id = "synthetic_test_only_shared_external_owner_identity"
        source = service.ingest_record(
            spec,
            RealityRecord(
                external_record_id=external_id,
                occurred_at=NOW,
                received_at=NOW,
                value=f"synthetic_test_only owner {owner} source",
                provenance={"ai_self_owner_id": owner, "fixture": "synthetic_test_only"},
            ),
        )
        source_by_owner[owner] = source
        claim_by_owner[owner] = cognition.commit_claim(
            ClaimWriteRequest(
                content=f"synthetic_test_only owner {owner} claim",
                evidence_refs=(ObjectRef(object_id=source.observation_id, revision=1),),
                confidence=0.9,
                dimension="dim:ai_self_maintenance",
                metadata={"ai_self_owner_id": owner, "synthetic_test_only": True},
            ),
            learned_at=NOW + timedelta(minutes=1),
        )
    summaries_by_owner = {}
    day_start = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1) - timedelta(microseconds=1)
    for owner in ("user_1", "user_2"):
        summary_service = DimensionSummaryService(
            store=store,
            index=index,
            subject_id=owner,
            source_subject_ids=(AI_SELF_SUBJECT_ID,),
            admission_subject_ids=(AI_SELF_SUBJECT_ID, owner),
            ai_self_owner_id=owner,
        )
        prepared = summary_service.prepare(
            dimension=AI_SELF_MAINTENANCE_DIMENSION,
            granularity="day",
            window_start=day_start,
            window_end=day_end,
        )
        assert source_by_owner[owner].observation_id in {
            source.object_id for source in prepared.sources
        }
        summaries_by_owner[owner] = summary_service.commit(
            prepared,
            content=f"synthetic_test_only {owner} AI-Self owner day summary",
            generated_at=NOW + timedelta(minutes=2),
        )

    service.ingest_record(
        spec,
        RealityRecord(
            external_record_id="synthetic_test_only_shared_external_owner_identity",
            external_revision="2",
            supersedes_external_revision="1",
            occurred_at=NOW,
            received_at=NOW + timedelta(minutes=3),
            value="synthetic_test_only owner user_1 corrected source",
            provenance={"ai_self_owner_id": "user_1", "fixture": "synthetic_test_only"},
        ),
    )
    assert store.get_payload(claim_by_owner["user_1"].claim_id)["status"] == "stale_review_required"
    assert store.get_payload(claim_by_owner["user_2"].claim_id)["revision"] == 1
    assert store.get_payload(claim_by_owner["user_2"].claim_id)["status"] == "active"
    assert store.get_payload(summaries_by_owner["user_1"].object_id)["summary_status"] == "stale"
    assert store.get_payload(summaries_by_owner["user_2"].object_id)["summary_status"] == "current"
    assert store.get_payload(source_by_owner["user_1"].observation_id)["status"] == "superseded"
    assert store.get_payload(source_by_owner["user_2"].observation_id)["status"] == "active"
    assert source_by_owner["user_1"].observation_id != source_by_owner["user_2"].observation_id


def test_synthetic_ai_self_withdrawal_exact_replay_is_owner_scoped(tmp_path):
    db = tmp_path / "synthetic_test_only_ai_self_withdrawal_replay.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(
        store=store,
        index=index,
        subject_id=AI_SELF_SUBJECT_ID,
    )
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.ai_self_withdrawal_replay.v1",
        source_kind="synthetic_test_only_ai_self_withdrawal",
        dimension="dim:ai_self_maintenance",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    sources = {}
    for owner in ("user_1", "user_2"):
        sources[owner] = service.ingest_record(
            spec,
            RealityRecord(
                external_record_id="synthetic_test_only_shared_withdrawal_identity",
                external_revision="1",
                occurred_at=NOW,
                received_at=NOW,
                value=f"synthetic_test_only source belonging to {owner}",
                provenance={"ai_self_owner_id": owner, "fixture": "synthetic_test_only"},
            ),
        )

    changed_at = NOW + timedelta(minutes=3)
    reason = "synthetic_test_only exact owner-scoped upstream withdrawal"

    first_owner_result = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_withdrawal_identity",
        external_revision="1",
        withdrawn_at=changed_at,
        reason=reason,
        ai_self_owner_id="user_1",
    )
    after_first_withdrawal = store.current_world_revision()
    first_owner_replay = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_withdrawal_identity",
        external_revision="1",
        withdrawn_at=changed_at,
        reason=reason,
        ai_self_owner_id="user_1",
    )
    assert first_owner_replay.idempotent_replay is True
    assert first_owner_replay.operation_id == first_owner_result.operation_id
    assert first_owner_replay.world_revision == first_owner_result.world_revision
    assert store.current_world_revision() == after_first_withdrawal
    assert store.get_payload(sources["user_1"].observation_id)["status"] == "retracted"
    assert store.get_payload(sources["user_2"].observation_id)["status"] == "active"

    second_owner_result = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_withdrawal_identity",
        external_revision="1",
        withdrawn_at=changed_at,
        reason=reason,
        ai_self_owner_id="user_2",
    )
    after_second_withdrawal = store.current_world_revision()
    second_owner_replay = service.withdraw_record(
        spec,
        external_record_id="synthetic_test_only_shared_withdrawal_identity",
        external_revision="1",
        withdrawn_at=changed_at,
        reason=reason,
        ai_self_owner_id="user_2",
    )
    assert second_owner_replay.idempotent_replay is True
    assert second_owner_replay.operation_id == second_owner_result.operation_id
    assert second_owner_replay.world_revision == second_owner_result.world_revision
    assert second_owner_result.operation_id != first_owner_result.operation_id
    assert store.current_world_revision() == after_second_withdrawal
    assert store.get_payload(sources["user_1"].observation_id)["status"] == "retracted"
    assert store.get_payload(sources["user_2"].observation_id)["status"] == "retracted"
    # Simulate a full process restart after both owner-specific lifecycle
    # operations have committed. The new service must replay each exact operation
    # only within the owner scope that produced it.
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    restarted_service = RealityIngestService(
        store=reopened_store,
        index=reopened_index,
        subject_id=AI_SELF_SUBJECT_ID,
    )
    revision_before_restart_replays = reopened_store.current_world_revision()

    replayed_after_restart = {}
    for owner, original_result in (
        ("user_1", first_owner_result),
        ("user_2", second_owner_result),
    ):
        replayed = restarted_service.withdraw_record(
            spec,
            external_record_id="synthetic_test_only_shared_withdrawal_identity",
            external_revision="1",
            withdrawn_at=changed_at,
            reason=reason,
            ai_self_owner_id=owner,
        )
        replayed_after_restart[owner] = replayed
        assert replayed.idempotent_replay is True
        assert replayed.operation_id == original_result.operation_id
        assert replayed.world_revision == original_result.world_revision

    assert (
        replayed_after_restart["user_1"].operation_id
        != replayed_after_restart["user_2"].operation_id
    )
    assert reopened_store.current_world_revision() == revision_before_restart_replays
    assert reopened_store.get_payload(sources["user_1"].observation_id)["status"] == "retracted"
    assert reopened_store.get_payload(sources["user_2"].observation_id)["status"] == "retracted"

    # An owner absent from the two source lineages cannot replay either owner's
    # committed withdrawal, even though it presents the same external identity.
    with pytest.raises(ValueError, match="withdrawal target does not exist"):
        restarted_service.withdraw_record(
            spec,
            external_record_id="synthetic_test_only_shared_withdrawal_identity",
            external_revision="1",
            withdrawn_at=changed_at,
            reason=reason,
            ai_self_owner_id="user_3",
        )
    assert reopened_store.current_world_revision() == revision_before_restart_replays

def test_numeric_series_exact_replay_after_sqlite_restart_preserves_original_world_revision(tmp_path):
    store, index, service = _world(tmp_path)
    db_path = store.db_path
    sensor = SourceAdapterSpec(
        adapter_id="synthetic_test_only.sensor.numeric.restart.v1",
        source_kind="synthetic_test_only_numeric_restart",
        dimension="dim:synthetic_test_only_numeric_restart",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    samples = [
        NumericSample(
            external_record_id="synthetic_test_only_sample_1",
            occurred_at=NOW,
            value=70.0,
            source_locator="sensor://synthetic/numeric-restart/1",
        ),
        NumericSample(
            external_record_id="synthetic_test_only_sample_2",
            occurred_at=NOW + timedelta(seconds=30),
            value=72.0,
            source_locator="sensor://synthetic/numeric-restart/2",
        ),
        NumericSample(
            external_record_id="synthetic_test_only_sample_3",
            occurred_at=NOW + timedelta(seconds=60),
            value=95.0,
            source_locator="sensor://synthetic/numeric-restart/3",
        ),
    ]
    policy = MechanicalSeriesPolicy(
        tolerance=3.0,
        change_threshold=10.0,
        max_gap_seconds=90.0,
    )
    received_at = NOW + timedelta(minutes=2)
    first = service.ingest_numeric_series(
        sensor,
        series_id="synthetic_test_only_numeric_series_restart",
        samples=samples,
        policy=policy,
        unit="synthetic_unit",
        received_at=received_at,
    )
    original_world_revision = first.world_revision
    derived_ids = (
        *first.segment_observation_ids,
        *first.change_observation_ids,
    )
    assert derived_ids
    assert first.reused_existing_count == 0

    # Advance the World after the sensor batch so a replay that merely returns
    # current_world_revision cannot accidentally satisfy the receipt contract.
    peer_spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.peer_sensor.v1",
        source_kind="synthetic_test_only_peer_sensor",
        dimension="dim:synthetic_test_only_peer_sensor",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    service.ingest_record(
        peer_spec,
        RealityRecord(
            external_record_id="synthetic_test_only_peer_record",
            occurred_at=NOW + timedelta(minutes=3),
            received_at=NOW + timedelta(minutes=3),
            value=88.0,
        ),
    )
    advanced_world_revision = store.current_world_revision()
    assert advanced_world_revision > original_world_revision

    # Discard all original objects, reopen the same durable SQLite World, and
    # rebuild its derived search index before retrying the exact immutable batch.
    del service
    del index
    del store
    reopened_store = SQLiteWorldStore(db_path)
    reopened_index = WorldSearchIndex(db_path, store=reopened_store)
    reopened_index.rebuild()
    restarted_service = RealityIngestService(
        store=reopened_store,
        index=reopened_index,
        subject_id="user_1",
    )
    replay = restarted_service.ingest_numeric_series(
        sensor,
        series_id="synthetic_test_only_numeric_series_restart",
        samples=samples,
        policy=policy,
        unit="synthetic_unit",
        received_at=received_at,
    )

    assert replay.segment_observation_ids == first.segment_observation_ids
    assert replay.change_observation_ids == first.change_observation_ids
    assert replay.input_sample_count == first.input_sample_count
    assert replay.reused_existing_count == len(derived_ids)
    assert replay.world_revision == original_world_revision
    assert reopened_store.current_world_revision() == advanced_world_revision

    # Changed sensor content under the same series identity remains fail-closed,
    # even after restart, and must not advance the World.
    mutated_samples = [
        samples[0],
        samples[1].model_copy(update={"value": 73.0}),
        samples[2],
    ]
    with pytest.raises(ValueError, match="numeric series identity conflict"):
        restarted_service.ingest_numeric_series(
            sensor,
            series_id="synthetic_test_only_numeric_series_restart",
            samples=mutated_samples,
            policy=policy,
            unit="synthetic_unit",
            received_at=received_at,
        )
    assert reopened_store.current_world_revision() == advanced_world_revision

def test_synthetic_supersession_exact_replay_returns_original_world_receipt_after_restart(tmp_path):
    db = tmp_path / "synthetic_test_only_supersession_receipt_replay.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    spec = SourceAdapterSpec(
        adapter_id="synthetic_test_only.supersession_receipt.v1",
        source_kind="synthetic_test_only_supersession_receipt",
        dimension="dim:synthetic_test_only_supersession_receipt",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    original = RealityRecord(
        external_record_id="synthetic_test_only_supersession_receipt_1",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW,
        value="synthetic_test_only original source revision",
        provenance={"fixture": "synthetic_test_only"},
    )
    replacement = RealityRecord(
        external_record_id="synthetic_test_only_supersession_receipt_1",
        external_revision="2",
        supersedes_external_revision="1",
        occurred_at=NOW,
        received_at=NOW + timedelta(minutes=2),
        value="synthetic_test_only corrected source revision",
        provenance={"fixture": "synthetic_test_only"},
    )
    first = service.ingest_record(spec, original)
    superseded = service.ingest_record(spec, replacement)
    assert superseded.operation_id is not None
    assert superseded.commit_result is not None
    assert superseded.commit_result.idempotent_replay is False
    assert superseded.superseded_ref == ObjectRef(
        object_id=first.observation_id, revision=1
    )
    revision_after_supersession = store.current_world_revision()

    # An unrelated durable source write advances World beyond the original
    # supersession operation receipt.
    peer = RealityRecord(
        external_record_id="synthetic_test_only_supersession_receipt_peer",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW + timedelta(minutes=3),
        value="synthetic_test_only unrelated peer source",
        provenance={"fixture": "synthetic_test_only"},
    )
    service.ingest_record(spec, peer)
    revision_after_peer = store.current_world_revision()
    assert revision_after_peer > revision_after_supersession

    restarted_store = SQLiteWorldStore(db)
    restarted_index = WorldSearchIndex(db, store=restarted_store)
    restarted_index.rebuild()
    restarted = RealityIngestService(
        store=restarted_store,
        index=restarted_index,
    )
    replay = restarted.ingest_record(spec, replacement)

    assert replay.reused_existing is True
    assert replay.observation_id == superseded.observation_id
    assert replay.superseded_ref == superseded.superseded_ref
    assert replay.operation_id == superseded.operation_id
    assert replay.commit_result is not None
    assert replay.commit_result == superseded.commit_result
    assert replay.commit_result.idempotent_replay is False
    assert replay.world_revision == superseded.world_revision
    assert replay.world_revision == revision_after_supersession
    assert restarted_store.current_world_revision() == revision_after_peer
    assert restarted_store.get_payload(first.observation_id)["status"] == "superseded"
    assert restarted_store.get_payload(replay.observation_id)["status"] == "active"

    with pytest.raises(SourceIdentityConflict, match="identity conflict"):
        restarted.ingest_record(
            spec,
            replacement.model_copy(
                update={"value": "synthetic_test_only mutated replacement"}
            ),
        )
    with pytest.raises(SourceIdentityConflict, match="identity conflict"):
        restarted.ingest_record(
            spec,
            replacement.model_copy(update={"supersedes_external_revision": "9"}),
        )
    assert restarted_store.current_world_revision() == revision_after_peer




def test_synthetic_valid_media_descriptor_exact_replay_after_sqlite_restart_preserves_original_receipt(
    tmp_path,
):
    db = tmp_path / "synthetic_test_only_media_descriptor_restart_replay.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    camera = SourceAdapterSpec(
        adapter_id="synthetic_test_only.camera.descriptor_restart.v1",
        source_kind="synthetic_test_only_camera_descriptor",
        dimension="dim:synthetic_test_only_camera_descriptor",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )
    descriptor = MediaDescriptorRecord(
        external_record_id="synthetic_test_only_media_descriptor_restart_1",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW,
        descriptor="synthetic_test_only a blue cup beside a closed notebook",
        descriptor_kind="image_caption",
        source_locator="synthetic://media/descriptor/restart-1",
        provenance={"fixture": "synthetic_test_only"},
        object_facts=("synthetic_test_only blue cup", "synthetic_test_only closed notebook"),
    )

    first = service.ingest_media_descriptor(camera, descriptor)
    first_payload = store.get_payload(first.observation_id)
    assert first_payload["metadata"]["provenance"]["raw_media_retained"] is False
    assert "raw_bytes" not in first_payload
    original_world_revision = first.world_revision

    peer = service.ingest_record(
        SourceAdapterSpec(
            adapter_id="synthetic_test_only.peer.v1",
            source_kind="synthetic_test_only_peer",
            dimension="dim:synthetic_test_only_peer",
            source_class=SourceClass.USER,
            default_modality="text",
        ),
        RealityRecord(
            external_record_id="synthetic_test_only_media_descriptor_peer",
            occurred_at=NOW,
            received_at=NOW + timedelta(minutes=1),
            value="synthetic_test_only peer advances World after descriptor",
            provenance={"fixture": "synthetic_test_only"},
        ),
    )
    advanced_world_revision = store.current_world_revision()
    assert advanced_world_revision > original_world_revision

    restarted_store = SQLiteWorldStore(db)
    restarted_index = WorldSearchIndex(db, store=restarted_store)
    restarted_index.rebuild()
    restarted = RealityIngestService(store=restarted_store, index=restarted_index)
    replay = restarted.ingest_media_descriptor(camera, descriptor)

    assert replay.observation_id == first.observation_id
    assert replay.operation_id == first.operation_id
    assert replay.commit_result is not None
    assert replay.commit_result == first.commit_result
    assert replay.commit_result.idempotent_replay is False
    assert replay.world_revision == original_world_revision
    assert replay.reused_existing is True
    assert restarted_store.current_world_revision() == advanced_world_revision
    replayed_payload = restarted_store.get_payload(first.observation_id)
    assert replayed_payload["value"] == first_payload["value"]
    assert replayed_payload["raw_locator"] == first_payload["raw_locator"]
    assert replayed_payload["metadata"]["provenance"]["raw_media_retained"] is False
    assert replayed_payload["metadata"]["object_facts_count"] == 2
    assert peer.observation_id != replay.observation_id

    with pytest.raises(SourceIdentityConflict, match="identity conflict"):
        restarted.ingest_media_descriptor(
            camera,
            descriptor.model_copy(
                update={"descriptor": "synthetic_test_only changed descriptor under same identity"}
            ),
        )
    assert restarted_store.current_world_revision() == advanced_world_revision



def test_synthetic_media_descriptor_empty_object_fact_is_redacted_and_idempotently_audited(
    tmp_path,
):
    store, _, service = _world(tmp_path)
    camera = SourceAdapterSpec(
        adapter_id="synthetic_test_only.camera.empty_object_fact.v1",
        source_kind="synthetic_test_only_camera",
        dimension="dim:synthetic_test_only_camera",
        source_class=SourceClass.SENSOR,
        default_modality="image_caption",
    )
    rejected = {
        "external_record_id": "synthetic_test_only_empty_object_fact_1",
        "external_revision": "1",
        "occurred_at": NOW,
        "received_at": NOW,
        "descriptor": "synthetic_test_only visible red mug on a wooden desk",
        "descriptor_kind": "image_caption",
        "source_locator": "synthetic://camera/empty-object-fact-1",
        "provenance": {"fixture": "synthetic_test_only"},
        "object_facts": (
            "synthetic_test_only visible red mug",
            "   ",
        ),
    }

    first = service.ingest_media_descriptor(camera, rejected)
    assert first.audit_observation_id is not None
    audit = store.get_payload(first.audit_observation_id, revision=1)
    assert audit["source_kind"] == "ingest_audit"
    assert audit["metadata"]["mechanical_ingest_failure"] is True
    assert audit["metadata"]["dimension"] == AUDIT_DIMENSION
    errors = audit["value"]["field_errors"]
    field_errors = [
        item for item in errors
        if item["location"].startswith("object_facts")
    ]
    assert field_errors
    assert all(item["type"] == "value_error" for item in field_errors)
    assert any(item["location"] == "object_facts" for item in field_errors)
    serialized_audit = str(audit)
    assert "synthetic_test_only visible red mug" not in serialized_audit
    assert "synthetic_test_only visible red mug on a wooden desk" not in serialized_audit
    assert "   " not in serialized_audit
    assert not any(
        item.get("source_kind") == "synthetic_test_only_camera"
        and (item.get("metadata") or {}).get("external_record_id")
        == rejected["external_record_id"]
        for item in store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id="user_1",
        )
    )

    revision_after_failure = store.current_world_revision()
    replay = service.ingest_media_descriptor(camera, rejected)
    assert replay.audit_observation_id == first.audit_observation_id
    assert store.current_world_revision() == revision_after_failure

    changed_rejected_value = {
        **rejected,
        "object_facts": (
            "synthetic_test_only different red mug sentinel",
            "   ",
        ),
    }
    with pytest.raises(ValueError, match="ingest failure identity conflict"):
        service.ingest_media_descriptor(camera, changed_rejected_value)
    assert store.current_world_revision() == revision_after_failure
    assert "synthetic_test_only different red mug sentinel" not in str(
        store.get_payload(first.audit_observation_id, revision=1)
    )
