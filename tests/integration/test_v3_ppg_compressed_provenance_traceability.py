"""M3 regression: compressed PPG facts retain a complete traceability envelope."""

from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.ingest.sensor_pipeline import WearableSensorPipeline
from aios_core.storage.sqlite_store import SQLiteWorldStore


UTC = timezone.utc
OWNER = "synthetic_m3_ppg_owner"
DEVICE = "synthetic-ppg-device"
START = datetime(2026, 12, 30, 3, 0, tzinfo=UTC)


def test_compressed_ppg_observations_preserve_canonical_source_ranges_and_provenance(
    tmp_path,
):
    store = SQLiteWorldStore(tmp_path / "ppg-provenance.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id=OWNER)
    samples = [
        (START + timedelta(seconds=index), 70.0 + (index % 4) * 0.5)
        for index in range(180)
    ]

    summary, observations = pipeline.ingest_ppg_stream(
        samples,
        device=DEVICE,
    )

    assert summary.raw_samples_count == len(samples)
    assert summary.compressed_observations_count == len(observations)
    assert observations
    assert summary.purged_bytes_count == 0
    assert summary.p0_critical_alert is False

    persisted = [
        store.get_payload(item.object_id)
        for item in observations
    ]
    assert all(item["object_type"] == ObjectType.OBSERVATION.value for item in persisted)
    assert not store.list_payloads(
        object_type=ObjectType.CLAIM,
        subject_id=OWNER,
    )

    accounted_samples = 0
    batch_digests = set()
    for payload in persisted:
        metadata = payload["metadata"]
        value = payload["value"]
        data_quality = payload["data_quality"]

        assert payload["subject_id"] == OWNER
        assert payload["source_kind"] == "wearable_ppg"
        assert payload["modality"] == "vital_hr"
        assert payload["unit"] == "bpm"
        assert metadata["dimension"] == "dim:wearable_vitals"

        # Canonical adapter identity and schema are explicit and auditable.
        assert metadata["adapter_id"] == "wearable.wearable_ppg.v1"
        assert metadata["source_schema_version"] == "1"
        assert metadata["source_class"] == SourceClass.SENSOR.value
        assert metadata["external_record_id"]
        assert metadata["external_revision"] == "1"
        assert len(metadata["external_record_id"]) == 64
        assert len(metadata["source_digest"]) == 64
        assert all(
            character in "0123456789abcdef"
            for character in metadata["source_digest"]
        )

        # The original batch and the compressed sub-range remain distinguishable.
        assert metadata["source_family"] == "wearable_sensor"
        assert metadata["legacy_pipeline"] == "WearableSensorPipeline"
        assert metadata["source_identity_granularity"] == "compressed_observation_range"
        assert metadata["device"] == DEVICE
        assert metadata["source_batch_sample_count"] == len(samples)
        assert len(metadata["source_batch_digest"]) == 64
        batch_digests.add(metadata["source_batch_digest"])

        source_range = metadata["source_record_range"]
        assert source_range["first_occurred_at"] == payload["occurred"]["start"]
        assert source_range["last_occurred_at"] == payload["occurred"]["end"]
        assert source_range["sample_count"] == value["sample_count"]
        assert payload["occurred"]["start"].endswith("Z")
        assert payload["occurred"]["end"].endswith("Z")
        assert payload["raw_locator"].startswith(
            f"wearable://{OWNER}/wearable_ppg/"
        )
        accounted_samples += source_range["sample_count"]

        # Cleaning remains mechanical: it records compression policy, not diagnosis.
        assert data_quality["compression_type"] == "EPISODE_MEAN"
        assert data_quality["steady_tolerance"] == 4.0
        assert "suspect_arrhythmia" not in value
        assert "diagnosis" not in value

    assert accounted_samples == len(samples)
    assert len(batch_digests) == 1
