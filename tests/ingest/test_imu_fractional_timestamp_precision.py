"""M2 regression for IMU offsets that collide at datetime microsecond precision."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ingest.sensor_pipeline import WearableSensorPipeline
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.tools.adaptive_temporal_compressor import CompressionResult


def _pipeline(tmp_path):
    store = SQLiteWorldStore(tmp_path / "imu-fractional-precision.sqlite")
    return store, WearableSensorPipeline(store, subject_id="user_1")


def test_imu_fractional_offsets_preserve_distinct_normalized_microseconds(tmp_path):
    store, pipeline = _pipeline(tmp_path)
    started_at = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)
    captured = []

    def capture(samples):
        captured.extend(samples)
        return CompressionResult(
            raw_sample_count=len(samples),
            macro_states=(),
            impacts=(),
            max_absorption_error=0.0,
            tolerance=0.12,
            error_bound_holds=True,
        )

    pipeline._imu_compressor.compress = capture
    before = store.current_world_revision()
    pipeline.ingest_imu_stream([(10.2, 1.0), (11.4, 1.1)], started_at=started_at)

    assert [at for at, _ in captured] == [
        started_at + timedelta(microseconds=10),
        started_at + timedelta(microseconds=11),
    ]
    assert store.current_world_revision() == before
    assert store.list_payloads(subject_id="user_1") == []


def test_imu_fractional_offsets_colliding_after_normalization_fail_before_compression(tmp_path):
    store, pipeline = _pipeline(tmp_path)
    started_at = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)
    calls = []

    def capture(samples):
        calls.append(tuple(samples))
        return CompressionResult(
            raw_sample_count=len(samples),
            macro_states=(),
            impacts=(),
            max_absorption_error=0.0,
            tolerance=0.12,
            error_bound_holds=True,
        )

    pipeline._imu_compressor.compress = capture
    before = store.current_world_revision()

    with pytest.raises(ValueError, match="microsecond timestamp precision"):
        pipeline.ingest_imu_stream([(10.1, 1.0), (10.2, 1.1)], started_at=started_at)

    assert calls == []
    assert store.current_world_revision() == before
    assert store.list_payloads(subject_id="user_1") == []
