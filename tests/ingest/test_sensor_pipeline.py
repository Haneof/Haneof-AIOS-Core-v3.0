"""Unit test suite for WearableSensorPipeline (Window 83).

Validates:
1. IMU 50Hz compression (Article 33.1): raw 50Hz wave strictly collapsed into
   MacroMotionState, error bound holds, compression ratio > 50x.
2. Fall detection (Iron Rule 3): dual-condition impact escalation triggers P0 safety alert.
3. Optical PPG: resting rate collapsed into EpisodeMean, acute arrhythmia escalated.
4. Multimodal & Iron Rule 4: zero raw binary bloat in SQLite; substandard photo and
   street noise physically purged (<5ms); 180-day TTL voiceprint lifecycle.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aios_core.contracts.enums import ObjectType, WakePriority
from aios_core.contracts.time import utc_now
from aios_core.ingest.sensor_pipeline import WearableSensorPipeline
from aios_core.storage.sqlite_store import SQLiteWorldStore

UTC = timezone.utc


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "test_sensor_world.db"
        yield SQLiteWorldStore(db_path)


@pytest.fixture
def pipeline(store: SQLiteWorldStore):
    return WearableSensorPipeline(store, subject_id="tester_001")


def test_imu_50hz_stream_collapses_and_bounds_error(pipeline: WearableSensorPipeline, store: SQLiteWorldStore):
    # Simulate 50Hz resting IMU stream for 100 seconds (5,000 samples)
    step_us = 20_000  # 20ms = 50Hz
    samples = [(i * step_us, 1.0 + (i % 3) * 0.05) for i in range(5_000)]

    summary, obs_list = pipeline.ingest_imu_stream(samples)

    assert summary.raw_samples_count == 5_000
    assert summary.compressed_observations_count <= 10
    assert summary.compression_ratio > 100.0
    assert not summary.p0_critical_alert

    # Verify persisted in SQLite
    for obs in obs_list:
        payload = store.get_payload(obs.object_id)
        assert payload is not None
        assert payload["source_kind"] == "wearable_imu"
        assert payload["metadata"]["dimension"] == "dim:wearable_motion"
        assert payload["data_quality"]["error_bound_holds"] is True
        assert payload["data_quality"]["hardware_derivative_computed"] is False


def test_imu_dual_condition_impact_triggers_p0_fall_alert(pipeline: WearableSensorPipeline, store: SQLiteWorldStore):
    # Simulate steady walking then sudden high-g fall impact
    step_us = 20_000
    samples = [(i * step_us, 1.0) for i in range(2_000)]
    # Insert sharp impact at sample 1000: jumping from 1.0g to 14.5g
    samples[1000] = (1000 * step_us, 14.5)

    summary, obs_list = pipeline.ingest_imu_stream(samples)

    assert summary.p0_critical_alert is True
    assert any("FALL_DETECTED" in alert for alert in summary.alerts)

    # Check that an impact observation was persisted with P0 priority
    impact_obs = [o for o in obs_list if o.source_kind == "wearable_imu_impact"]
    assert len(impact_obs) >= 1
    assert impact_obs[0].value["suspect_fall"] is True
    assert impact_obs[0].value["wake_priority"] == WakePriority.P0_CRITICAL_SAFETY.value
    assert impact_obs[0].occurred.end == impact_obs[0].occurred.start + timedelta(
        seconds=max(0.1, impact_obs[0].value["duration_s"])
    )
    impact_payload = store.get_payload(impact_obs[0].object_id)
    assert impact_payload["metadata"]["dimension"] == "dim:wearable_motion"
    assert impact_payload["metadata"]["source_batch_sample_count"] == len(samples)
    assert len(impact_payload["metadata"]["source_batch_digest"]) == 64
    assert impact_payload["metadata"]["source_record_range"]["sample_count"] == impact_obs[0].value["sample_count"]


def test_ppg_steady_resting_collapses_to_episode_mean(pipeline: WearableSensorPipeline, store: SQLiteWorldStore):
    # 1 hour of resting heart rate (3,600 samples, 70 bpm +- 1.5)
    now = utc_now()
    samples = [(now + timedelta(seconds=i), 70.0 + (i % 4) * 0.5) for i in range(3_600)]

    summary, obs_list = pipeline.ingest_ppg_stream(samples)

    assert summary.raw_samples_count == 3_600
    assert summary.compressed_observations_count <= 5
    assert summary.compression_ratio > 500.0
    assert not summary.p0_critical_alert

    for obs in obs_list:
        assert obs.source_kind == "wearable_ppg"
        assert store.get_payload(obs.object_id)["metadata"]["dimension"] == "dim:wearable_vitals"
        assert obs.value["mean_bpm"] == pytest.approx(70.75, abs=1.0)


def test_ppg_acute_arrhythmia_triggers_anomaly_escalation(pipeline: WearableSensorPipeline, store: SQLiteWorldStore):
    now = utc_now()
    samples = [(now + timedelta(seconds=i), 72.0) for i in range(300)]
    # Acute ventricular tachycardia surge: spikes to 185 bpm
    samples.extend([(now + timedelta(seconds=300 + i), 185.0) for i in range(30)])

    summary, obs_list = pipeline.ingest_ppg_stream(samples)

    assert summary.p0_critical_alert is True
    anomaly_obs = [o for o in obs_list if o.source_kind == "wearable_ppg_anomaly"]
    assert len(anomaly_obs) >= 1
    assert anomaly_obs[0].value["peak_bpm"] == 185.0
    assert anomaly_obs[0].value["wake_priority"] == WakePriority.P0_CRITICAL_SAFETY.value
    assert anomaly_obs[0].occurred.end == anomaly_obs[0].occurred.start + timedelta(
        seconds=max(0.1, anomaly_obs[0].value["duration_s"])
    )
    anomaly_payload = store.get_payload(anomaly_obs[0].object_id)
    assert anomaly_payload["metadata"]["dimension"] == "dim:wearable_vitals"
    assert anomaly_payload["metadata"]["source_batch_sample_count"] == len(samples)
    assert len(anomaly_payload["metadata"]["source_batch_digest"]) == 64
    assert anomaly_payload["metadata"]["source_record_range"]["sample_count"] == anomaly_obs[0].value["sample_count"]


def test_audio_noise_purged_and_voiceprint_registered(pipeline: WearableSensorPipeline, store: SQLiteWorldStore):
    # 1. Environment noise is physically zeroed and discarded without DB write
    noisy_bytes = b"\x00\xFF" * 4096
    summary_noise, obs_noise = pipeline.ingest_audio_event(
        transcript="",
        raw_audio_bytes=noisy_bytes,
        is_environment_noise=True,
    )
    assert obs_noise is None
    assert summary_noise.compressed_observations_count == 0
    assert summary_noise.purged_bytes_count == 8192

    # 2. Clear speech with 128-dim voiceprint vector
    vp_vec = [0.1] * 128
    speech_bytes = b"\xAA\x55" * 2048
    summary_speech, obs_speech = pipeline.ingest_audio_event(
        transcript="老大，我们开始进行端侧内核调度开发",
        audio_feature_128=vp_vec,
        speaker_entity_id="entity:chief_architect",
        raw_audio_bytes=speech_bytes,
    )
    assert obs_speech is not None
    assert obs_speech.value["raw_bytes_retained"] is False
    assert obs_speech.raw_locator.startswith("wearable://")  # Logical source locator, never a blob
    assert obs_speech.value["speaker_entity_id"] == "entity:chief_architect"
    assert store.get_payload(obs_speech.object_id)["metadata"]["dimension"] == "dim:wearable_audio"

    # Verify voiceprint in registry
    vp_id = obs_speech.value["voiceprint_id"]
    profile = pipeline.voiceprint_registry.get(vp_id)
    assert profile is not None
    assert profile.entity_id == "entity:chief_architect"
    feature_payload = json.dumps(
        [float(value).hex() for value in vp_vec],
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    expected_feature_hash = hashlib.sha256(feature_payload).hexdigest()
    identity_payload = json.dumps(
        {
            "subject_id": "tester_001",
            "feature_hash": expected_feature_hash,
            "speaker_entity_id": "entity:chief_architect",
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    expected_voiceprint_id = f"vp:{hashlib.sha256(identity_payload).hexdigest()}"
    assert profile.feature_hash == expected_feature_hash
    assert vp_id == expected_voiceprint_id


def test_camera_substandard_photo_purged_and_good_photo_captioned_only(
    pipeline: WearableSensorPipeline, store: SQLiteWorldStore
):
    garbage_bytes = b"\x00" * 10240
    # Quality < 0.4 -> dropped
    summary_bad, obs_bad = pipeline.ingest_camera_snapshot(
        caption="模糊抖动照片",
        quality_score=0.25,
        raw_image_bytes=garbage_bytes,
    )
    assert obs_bad is None
    assert summary_bad.compressed_observations_count == 0
    assert summary_bad.purged_bytes_count == 10240

    # Good quality photo (0.85) -> only Caption persisted, raw bytes purged
    good_bytes = b"\x11\x22" * 5120
    summary_good, obs_good = pipeline.ingest_camera_snapshot(
        caption="办公室白板上的 AIOS 架构图",
        quality_score=0.85,
        raw_image_bytes=good_bytes,
    )
    assert obs_good is not None
    assert obs_good.value["caption"] == "办公室白板上的 AIOS 架构图"
    assert obs_good.raw_locator.startswith("wearable://")  # Logical source locator, never a blob
    assert obs_good.value["raw_bytes_retained"] is False
    assert obs_good.data_quality["raw_image_purged"] is True
    assert store.get_payload(obs_good.object_id)["metadata"]["dimension"] == "dim:wearable_camera"


def test_wearable_pipeline_uses_stable_canonical_source_identity(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    batch_start = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    samples = [(i * 20_000, 1.0 + (i % 3) * 0.05) for i in range(500)]

    _, first = pipeline.ingest_imu_stream(samples, started_at=batch_start)
    _, replay = pipeline.ingest_imu_stream(samples, started_at=batch_start)

    assert first
    assert [item.object_id for item in replay] == [item.object_id for item in first]
    for item in first:
        payload = store.get_payload(item.object_id)
        metadata = payload["metadata"]
        assert metadata["adapter_id"] == "wearable.wearable_imu.v1"
        assert metadata["external_record_id"]
        assert metadata["external_revision"] == "1"
        assert metadata["source_digest"]
        assert len(metadata["source_batch_digest"]) == 64
        assert metadata["source_batch_sample_count"] == len(samples)
        assert metadata["source_class"] == "sensor"
        assert metadata["legacy_pipeline"] == "WearableSensorPipeline"
        assert metadata["source_identity_granularity"] == "compressed_observation_range"
        source_range = metadata["source_record_range"]
        assert source_range["sample_count"] == payload["value"]["sample_count"]
        assert source_range["first_occurred_at"] == payload["occurred"]["start"]
        assert source_range["last_occurred_at"] == payload["occurred"]["end"]
        assert payload["raw_locator"].startswith("wearable://user_1/wearable_imu/")
        assert metadata["source_family"] == "wearable_sensor"
        assert metadata["device"] == "band_imu_6axis"


def test_wearable_audio_and_camera_keep_logical_source_locators_only(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    event_at = datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc)

    _, audio = pipeline.ingest_audio_event(
        transcript="确认早晨会议记录进入音频维度。",
        occurred_at=event_at,
    )
    _, image = pipeline.ingest_camera_snapshot(
        caption="白板上的多维记忆结构。",
        quality_score=0.9,
        raw_image_bytes=b"binary-that-must-not-persist",
        occurred_at=event_at,
    )

    assert audio is not None and image is not None
    for item, adapter in (
        (audio, "wearable.wearable_mic.v1"),
        (image, "wearable.wearable_camera.v1"),
    ):
        payload = store.get_payload(item.object_id)
        assert payload["metadata"]["adapter_id"] == adapter
        assert payload["raw_locator"].startswith("wearable://")
        assert "binary" not in payload["raw_locator"]
        assert payload["metadata"]["source_digest"]
        assert item.occurred.start == event_at


def test_wearable_same_samples_from_different_devices_do_not_collide(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    started_at = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
    samples = [(i * 20_000, 1.0 + (i % 3) * 0.05) for i in range(500)]

    _, device_a = pipeline.ingest_imu_stream(
        samples,
        started_at=started_at,
        device="band-imu-A",
    )
    _, device_b = pipeline.ingest_imu_stream(
        samples,
        started_at=started_at,
        device="band-imu-B",
    )

    assert device_a and device_b
    assert {item.object_id for item in device_a}.isdisjoint(
        {item.object_id for item in device_b}
    )
    assert {
        store.get_payload(item.object_id)["metadata"]["device"]
        for item in device_a
    } == {"band-imu-A"}
    assert {
        store.get_payload(item.object_id)["metadata"]["device"]
        for item in device_b
    } == {"band-imu-B"}


def test_wearable_audio_and_camera_event_ids_are_stable_and_conflict_on_mutation(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    event_at = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)

    _, audio_first = pipeline.ingest_audio_event(
        transcript="当天的讨论确认了记忆系统维护计划。",
        occurred_at=event_at,
        source_event_id="mic-event-004",
        device="mic-A",
    )
    _, audio_replay = pipeline.ingest_audio_event(
        transcript="当天的讨论确认了记忆系统维护计划。",
        occurred_at=event_at,
        source_event_id="mic-event-004",
        device="mic-A",
    )
    assert audio_first is not None and audio_replay is not None
    assert audio_first.object_id == audio_replay.object_id
    with pytest.raises(ValueError, match="source record identity conflict"):
        pipeline.ingest_audio_event(
            transcript="同一事件 ID 却提交了不同内容。",
            occurred_at=event_at,
            source_event_id="mic-event-004",
            device="mic-A",
        )

    _, image_first = pipeline.ingest_camera_snapshot(
        caption="当天会议室白板上的计划。",
        quality_score=0.9,
        occurred_at=event_at,
        source_event_id="camera-event-004",
        device="camera-A",
    )
    _, image_replay = pipeline.ingest_camera_snapshot(
        caption="当天会议室白板上的计划。",
        quality_score=0.9,
        occurred_at=event_at,
        source_event_id="camera-event-004",
        device="camera-A",
    )
    assert image_first is not None and image_replay is not None
    assert image_first.object_id == image_replay.object_id
    with pytest.raises(ValueError, match="source record identity conflict"):
        pipeline.ingest_camera_snapshot(
            caption="同一事件 ID 却提交了另一张图的描述。",
            quality_score=0.9,
            occurred_at=event_at,
            source_event_id="camera-event-004",
            device="camera-A",
        )


def test_invalid_wearable_event_identity_still_purges_raw_media(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    audio = bytearray(b"must-be-purged-before-validation")
    with pytest.raises(ValueError, match="requires occurred_at"):
        pipeline.ingest_audio_event(
            transcript="一条有效语音文本。",
            raw_audio_bytes=audio,
            source_event_id="event-without-time",
        )
    camera = bytearray(b"must-also-be-purged-before-validation")
    with pytest.raises(ValueError, match="requires occurred_at"):
        pipeline.ingest_camera_snapshot(
            caption="一张有效图片描述。",
            quality_score=0.9,
            raw_image_bytes=camera,
            source_event_id="event-without-time",
        )
    assert pipeline.byte_sink.retained_bytes == 0
    assert len(pipeline.byte_sink) == 0
    assert audio == bytearray(len(audio))
    assert camera == bytearray(len(camera))
    assert store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1") == []


def test_wearable_numeric_samples_reject_nonfinite_and_out_of_order_inputs(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    started_at = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="finite numeric"):
        pipeline.ingest_imu_stream(
            [(0, 1.0), (20_000, float("nan"))],
            started_at=started_at,
        )
    with pytest.raises(ValueError, match="strictly ordered"):
        pipeline.ingest_imu_stream(
            [(20_000, 1.0), (0, 1.0)],
            started_at=started_at,
        )
    with pytest.raises(ValueError, match="finite numeric"):
        pipeline.ingest_ppg_stream(
            [
                (started_at, 70.0),
                (started_at + timedelta(seconds=1), float("inf")),
            ]
        )
    with pytest.raises(ValueError, match="strictly ordered"):
        pipeline.ingest_ppg_stream(
            [
                (started_at + timedelta(seconds=1), 70.0),
                (started_at, 71.0),
            ]
        )
    assert store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1") == []


@pytest.mark.parametrize("invalid_value", [True, False, "72.5"])
@pytest.mark.parametrize("sensor", ["imu", "ppg"])
def test_wearable_sensor_samples_reject_bool_and_numeric_string_before_world_write(
    tmp_path, invalid_value, sensor
):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    started_at = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    before = store.current_world_revision()

    with pytest.raises(ValueError, match="finite numeric values"):
        if sensor == "imu":
            pipeline.ingest_imu_stream(
                [(0, 1), (20_000, invalid_value)],
                started_at=started_at,
            )
        else:
            pipeline.ingest_ppg_stream(
                [
                    (started_at, 70),
                    (started_at + timedelta(seconds=1), invalid_value),
                ]
            )

    assert store.current_world_revision() == before
    assert store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1") == []


def test_wearable_camera_quality_and_audio_features_fail_closed_after_media_discard(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")

    bad_quality_bytes = bytearray(b"bad-quality-image")
    with pytest.raises(ValueError, match="quality_score must be a finite number"):
        pipeline.ingest_camera_snapshot(
            caption="quality must be bounded",
            quality_score=float("nan"),
            raw_image_bytes=bad_quality_bytes,
        )
    assert bad_quality_bytes == bytearray(len(bad_quality_bytes))

    out_of_range_bytes = bytearray(b"out-of-range-image")
    with pytest.raises(ValueError, match="quality_score must be a finite number"):
        pipeline.ingest_camera_snapshot(
            caption="quality must be bounded",
            quality_score=1.01,
            raw_image_bytes=out_of_range_bytes,
        )
    assert out_of_range_bytes == bytearray(len(out_of_range_bytes))

    audio_bytes = bytearray(b"bad-feature-audio")
    with pytest.raises(ValueError, match="exactly 128 values"):
        pipeline.ingest_audio_event(
            transcript="an event with an invalid feature vector",
            audio_feature_128=[0.1] * 127,
            raw_audio_bytes=audio_bytes,
        )
    assert audio_bytes == bytearray(len(audio_bytes))
    assert pipeline.byte_sink.retained_bytes == 0
    assert store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1") == []


def test_voiceprint_similarity_never_transfers_an_explicit_entity_binding(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    feature = [0.1] * 128
    event_at = datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)

    _, first = pipeline.ingest_audio_event(
        transcript="第一位说话人的语音。",
        audio_feature_128=feature,
        speaker_entity_id="entity:person-a",
        occurred_at=event_at,
        source_event_id="audio-person-a",
    )
    _, second = pipeline.ingest_audio_event(
        transcript="第二位说话人的语音。",
        audio_feature_128=feature,
        speaker_entity_id="entity:person-b",
        occurred_at=event_at,
        source_event_id="audio-person-b",
    )

    assert first is not None and second is not None
    assert first.value["voiceprint_id"] != second.value["voiceprint_id"]
    assert pipeline.voiceprint_registry.get(first.value["voiceprint_id"]).entity_id == "entity:person-a"
    assert pipeline.voiceprint_registry.get(second.value["voiceprint_id"]).entity_id == "entity:person-b"


def test_voiceprint_lsh_rejects_nonfinite_and_zero_vectors():
    from aios_core.ingest.multimodal_edge import VoiceprintLSHIndex

    index = VoiceprintLSHIndex(seed=9, lsh_planes=16)
    with pytest.raises(ValueError, match="finite values"):
        index.add("vp:nan", [float("nan")] + [0.1] * 127)
    with pytest.raises(ValueError, match="finite values"):
        index.add("vp:inf", [float("inf")] + [0.1] * 127)
    with pytest.raises(ValueError, match="zero vector"):
        index.add("vp:zero", [0.0] * 128)

    valid = [0.1 + (position * 0.0001) for position in range(128)]
    index.add("vp:valid", valid, entity_id="entity:valid")
    with pytest.raises(ValueError, match="finite values"):
        index.candidate_search([float("nan")] + [0.1] * 127)
    with pytest.raises(ValueError, match="zero vector"):
        index.candidate_search([0.0] * 128)
    with pytest.raises(ValueError, match="entity_id must be None or a non-blank string"):
        index.add("vp:blank-entity", valid, entity_id=" ")
    with pytest.raises(ValueError, match="entity_id must be None or a non-blank string"):
        index.candidate_search(valid, entity_id="")


def test_voiceprint_lsh_candidates_never_cross_speaker_entity_bindings():
    from aios_core.ingest.multimodal_edge import VoiceprintLSHIndex

    index = VoiceprintLSHIndex(seed=7, lsh_planes=32)
    feature = [0.1 + (position * 0.0001) for position in range(128)]
    index.add("vp:person-a", feature, entity_id="entity:person-a")
    index.add("vp:person-b", feature, entity_id="entity:person-b")
    index.add("vp:unbound", feature)

    assert index.candidate_search(feature, entity_id="entity:person-a") == [
        ("vp:person-a", 0)
    ]
    assert index.candidate_search(feature, entity_id="entity:person-b") == [
        ("vp:person-b", 0)
    ]
    # An unbound query cannot inherit a known person's voiceprint.
    assert index.candidate_search(feature) == [("vp:unbound", 0)]
    with pytest.raises(LookupError, match="requested entity binding"):
        index.assign_slice(feature, entity_id="entity:unknown")
    assert index.assign_slice(feature, entity_id="entity:person-a") == "vp:person-a"


def test_voiceprint_registry_rehydrates_ttl_and_ignores_late_contact():
    from aios_core.ingest.multimodal_edge import (
        VoiceprintProfile,
        VoiceprintTTLRegistry,
    )

    first_seen = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    voiceprint_id = "vp:ttl-rehydration-regression"
    profile = VoiceprintProfile(
        voiceprint_id=voiceprint_id,
        entity_id=None,
        feature_hash="a" * 64,
        first_detected_at=first_seen,
        last_contact_at=first_seen,
    )
    ttl = timedelta(days=180)
    expiry = first_seen + ttl

    def restored_tombstone():
        # A fresh runtime restores only durable metadata; a due sweep must
        # recreate the TTL tombstone rather than silently treating it as active.
        registry = VoiceprintTTLRegistry(ttl_days=180)
        registry.restore(profile)
        assert registry.sweep(expiry) == [voiceprint_id]
        tombstone = registry.get(voiceprint_id)
        assert tombstone is not None and tombstone.is_tombstone
        assert tombstone.last_contact_at == first_seen
        return registry

    # Backlog delivered just before expiry is not a new contact and must not
    # reverse a tombstone created by the due sweep.
    before_boundary = restored_tombstone().note_contact(
        voiceprint_id,
        expiry - timedelta(microseconds=1),
    )
    assert before_boundary.is_tombstone is True
    assert before_boundary.last_contact_at == first_seen

    # A real contact at the exact TTL boundary is new event-time evidence and
    # may revive the profile. The >= expiry semantics match sweep().
    at_boundary_registry = restored_tombstone()
    at_boundary = at_boundary_registry.note_contact(voiceprint_id, expiry)
    assert at_boundary.is_tombstone is False
    assert at_boundary.last_contact_at == expiry

    # A genuinely newer observed contact after the boundary also revives.
    after_boundary_registry = restored_tombstone()
    after_boundary = after_boundary_registry.note_contact(
        voiceprint_id,
        expiry + timedelta(microseconds=1),
    )
    assert after_boundary.is_tombstone is False
    assert after_boundary.last_contact_at == expiry + timedelta(microseconds=1)

    # Once revived, exact duplicate and older events cannot move last_contact
    # backwards or otherwise alter the profile.
    replayed = after_boundary_registry.note_contact(
        voiceprint_id,
        expiry + timedelta(microseconds=1),
    )
    delayed = after_boundary_registry.note_contact(
        voiceprint_id,
        first_seen + timedelta(days=179),
    )
    assert replayed == after_boundary
    assert delayed == after_boundary

    tombstone = restored_tombstone().get(voiceprint_id)
    assert tombstone is not None

    # Restoring an older ACTIVE snapshot cannot erase a durable tombstone.
    stale_restore = VoiceprintTTLRegistry(ttl_days=180)
    stale_restore.restore(tombstone)
    stale_active = profile.model_copy(
        update={"last_contact_at": expiry - timedelta(microseconds=1), "is_tombstone": False}
    )
    merged_stale = stale_restore.restore(stale_active)
    assert merged_stale.is_tombstone is True
    assert merged_stale.last_contact_at == first_seen

    # A genuinely post-expiry ACTIVE snapshot may win, but a pre-expiry
    # delayed contact cannot move the tombstone's expiry anchor forward.
    revived_restore = VoiceprintTTLRegistry(ttl_days=180)
    revived_restore.restore(tombstone)
    valid_active = profile.model_copy(
        update={"last_contact_at": expiry, "is_tombstone": False}
    )
    merged_valid = revived_restore.restore(valid_active)
    assert merged_valid.is_tombstone is False
    assert merged_valid.last_contact_at == expiry

    tombstone_wins = VoiceprintTTLRegistry(ttl_days=180)
    newer_tombstone = tombstone.model_copy(
        update={"last_contact_at": expiry - timedelta(days=1), "is_tombstone": True}
    )
    tombstone_wins.restore(profile)
    merged_tombstone = tombstone_wins.restore(newer_tombstone)
    assert merged_tombstone.is_tombstone is True
    assert merged_tombstone.last_contact_at == newer_tombstone.last_contact_at


def test_voiceprint_rejects_zero_vector_before_persisting_audio(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    with pytest.raises(ValueError, match="must not be the zero vector"):
        pipeline.ingest_audio_event(
            transcript="无法形成有效声纹向量。",
            audio_feature_128=[0.0] * 128,
            source_event_id="zero-voice-vector",
            occurred_at=datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc),
        )
    assert store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1") == []


def test_audio_rejects_blank_speaker_entity_before_world_write(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    with pytest.raises(ValueError, match="speaker_entity_id must be None or a non-blank string"):
        pipeline.ingest_audio_event(
            transcript="无效实体绑定不得进入 World。",
            audio_feature_128=[0.1] * 128,
            speaker_entity_id=" ",
            occurred_at=datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc),
            source_event_id="audio-blank-speaker-001",
        )
    assert store.list_payloads(
        object_type=ObjectType.OBSERVATION,
        subject_id="user_1",
    ) == []
    assert len(pipeline.voiceprint_registry.active_hot) == 0
    assert len(pipeline._voiceprint_index) == 0


def test_audio_source_identity_conflict_does_not_leave_orphan_voiceprint(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="user_1")
    event_at = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    feature_a = [0.1 + (index * 0.0001) for index in range(128)]
    feature_b = [0.2 + (index * 0.0001) for index in range(128)]

    _, first = pipeline.ingest_audio_event(
        transcript="同一个来源事件的原始事实。",
        audio_feature_128=feature_a,
        speaker_entity_id="entity:person-a",
        occurred_at=event_at,
        source_event_id="audio-conflict-identity-001",
        device="mic-A",
    )
    assert first is not None
    first_voiceprint_id = first.value["voiceprint_id"]
    second_identity_payload = json.dumps(
        {
            "subject_id": "user_1",
            "feature_hash": hashlib.sha256(
                json.dumps(
                    [float(value).hex() for value in feature_b],
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ).hexdigest(),
            "speaker_entity_id": "entity:person-a",
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    orphan_voiceprint_id = (
        f"vp:{hashlib.sha256(second_identity_payload).hexdigest()}"
    )

    with pytest.raises(ValueError, match="source record identity conflict"):
        pipeline.ingest_audio_event(
            transcript="同一个来源事件的原始事实。",
            audio_feature_128=feature_b,
            speaker_entity_id="entity:person-a",
            occurred_at=event_at,
            source_event_id="audio-conflict-identity-001",
            device="mic-A",
        )

    assert pipeline.voiceprint_registry.get(first_voiceprint_id) is not None
    assert pipeline.voiceprint_registry.get(orphan_voiceprint_id) is None
    assert not pipeline._voiceprint_index.contains(orphan_voiceprint_id)
    assert len(store.list_payloads(
        object_type=ObjectType.OBSERVATION,
        subject_id="user_1",
    )) == 1


def test_wearable_audio_event_replays_across_pipeline_restart(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    event_at = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    feature = [0.1 + (index * 0.0001) for index in range(128)]

    first_pipeline = WearableSensorPipeline(store, subject_id="user_1")
    _, first = first_pipeline.ingest_audio_event(
        transcript="重启后仍然是同一条语音事件。",
        audio_feature_128=feature,
        speaker_entity_id="entity:person-a",
        occurred_at=event_at,
        source_event_id="cross-restart-audio-007",
        device="mic-A",
    )

    restarted_pipeline = WearableSensorPipeline(store, subject_id="user_1")
    # Startup must restore the profile from WorldStore before another feature arrives.
    first_profile = restarted_pipeline.voiceprint_registry.get(
        first.value["voiceprint_id"]
    )
    assert first_profile is not None
    assert first_profile.entity_id == "entity:person-a"
    assert first_profile.feature_hash == first.value["voiceprint_feature_hash"]
    assert first_profile.first_detected_at == first.learned_at
    assert first_profile.last_contact_at == first.recorded_at
    restored_contact_at = first_profile.last_contact_at
    # Raw 128-D vectors are not persisted, so the rebuilt LSH index starts empty.
    assert not restarted_pipeline._voiceprint_index.contains(first.value["voiceprint_id"])

    _, replay = restarted_pipeline.ingest_audio_event(
        transcript="重启后仍然是同一条语音事件。",
        audio_feature_128=feature,
        speaker_entity_id="entity:person-a",
        occurred_at=event_at,
        source_event_id="cross-restart-audio-007",
        device="mic-A",
    )

    assert first is not None and replay is not None
    assert first.object_id == replay.object_id
    assert first.value["voiceprint_id"] == replay.value["voiceprint_id"]
    assert restarted_pipeline._voiceprint_index.contains(replay.value["voiceprint_id"])
    # Replaying the same source event must not manufacture a later contact time.
    assert (
        restarted_pipeline.voiceprint_registry.get(replay.value["voiceprint_id"]).last_contact_at
        == restored_contact_at
    )

    # The immutable identity fingerprint is persisted with the canonical World fact.
    feature_payload = json.dumps(
        [float(value).hex() for value in feature],
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    expected_feature_hash = hashlib.sha256(feature_payload).hexdigest()
    identity_payload = json.dumps(
        {
            "subject_id": "user_1",
            "feature_hash": expected_feature_hash,
            "speaker_entity_id": "entity:person-a",
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    expected_voiceprint_id = f"vp:{hashlib.sha256(identity_payload).hexdigest()}"
    persisted = store.get_payload(first.object_id)
    assert persisted["value"]["voiceprint_id"] == expected_voiceprint_id
    assert persisted["value"]["voiceprint_feature_hash"] == expected_feature_hash
    assert persisted["value"]["speaker_entity_id"] == "entity:person-a"
    assert persisted["metadata"]["source_identity_replay_safe"] is True
    assert persisted["metadata"]["source_event_id"] == "cross-restart-audio-007"
    assert len(store.list_payloads(object_type=ObjectType.OBSERVATION, subject_id="user_1")) == 1


@pytest.mark.parametrize("invalid_value", [True, False, "72.5"])
@pytest.mark.parametrize("sensor", ["imu", "ppg"])
def test_wearable_sensor_strict_numeric_guard_rejects_before_compression(
    tmp_path, invalid_value, sensor
):
    """Malformed sample types must fail before compression or durable World writes."""
    store = SQLiteWorldStore(tmp_path / "strict-numeric-sensor.sqlite")
    pipeline = WearableSensorPipeline(store, subject_id="synthetic_m2_numeric_owner")
    started_at = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)
    compressor_calls = []

    def record_compression(samples):
        compressor_calls.append(tuple(samples))

    if sensor == "imu":
        pipeline._imu_compressor.compress = record_compression
        samples = [(0, 1), (20_000, invalid_value)]
        ingest = lambda: pipeline.ingest_imu_stream(
            samples,
            started_at=started_at,
        )
    else:
        pipeline._hr_compressor.compress = record_compression
        samples = [
            (started_at, 70),
            (started_at + timedelta(seconds=1), invalid_value),
        ]
        ingest = lambda: pipeline.ingest_ppg_stream(samples)

    with pytest.raises(ValueError, match="finite numeric values"):
        ingest()

    assert compressor_calls == []
    assert store.current_world_revision() == 0
    assert store.list_payloads(
        object_type=ObjectType.OBSERVATION,
        subject_id="synthetic_m2_numeric_owner",
    ) == []
