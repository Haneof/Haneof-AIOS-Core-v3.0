"""Wearable hardware sensor streaming pipeline for AIOS 3.0.

Constitutional Mandates:
1. Article 33.1: IMU strictly prohibited from dumping 50Hz raw points to database.
   Must use adaptive deadband compression (AdaptiveTemporalCompressor) to extract
   macro motion states (STATIC, SLEEP, WALK, RUN, VEHICLE, UNKNOWN).
2. Heart rate (PPG): Stable periods stored strictly as episode means;
   arrhythmia / sudden surges escalated to high-priority anomaly observations.
3. Fall detection: Dual-condition impact surge (magnitude + relative jump)
   escalated to WakePriority.P0_CRITICAL_SAFETY with sub-50ms bypass trigger.
4. Iron Rule 4 & Article 33.5: No raw binary bloat on edge. Substandard photos
   (<0.4 quality) and ambient audio noise physically purged (RawByteSink);
   only semantic Captions and structured features are persisted.
5. Voiceprint LSH (128-dim) with 180-day TTL tombstone state machine.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from aios_core.contracts.enums import ObjectType, SourceClass, WakePriority
from aios_core.contracts.models import Observation
from aios_core.ingest.reality import RealityIngestService, RealityRecord, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.contracts.time import TemporalExtent, as_utc, utc_now
from aios_core.ingest.multimodal_edge import (
    EdgeMultimodalCleaner,
    FEATURE_DIM,
    QualityGate,
    RawByteSink,
    VoiceprintLSHIndex,
    VoiceprintProfile,
    VoiceprintTTLRegistry,
    assess_image_quality,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.tools.adaptive_temporal_compressor import (
    AdaptiveScalarCompressor,
    AdaptiveTemporalCompressor,
    ImpactWaveform,
    MacroMotionState,
)


def _canonical_source_time(value: datetime, field_name: str) -> str:
    """Match the UTC Z shape used by durable TemporalExtent JSON."""
    return as_utc(value, field_name).isoformat().replace("+00:00", "Z")


def _strict_finite_sensor_value(value: object, sensor_name: str) -> float:
    """Accept only finite real numeric samples; never coerce bools or strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{sensor_name} samples must contain finite numeric values")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{sensor_name} samples must contain finite numeric values")
    return numeric


@dataclass(frozen=True, slots=True)
class SensorIngestSummary:
    """Audit summary for a wearable sensor stream ingestion batch."""

    raw_samples_count: int
    compressed_observations_count: int
    compression_ratio: float
    p0_critical_alert: bool
    purged_bytes_count: int
    alerts: tuple[str, ...] = ()


class WearableSensorPipeline:
    """Stream purifier and fact synthesizer for 23cm wearable band hardware sensors."""

    def __init__(
        self,
        world_store: SQLiteWorldStore,
        *,
        subject_id: str = "user_default",
        imu_epsilon: float = 2.0,
        imu_curvature_budget: float = 4.0,
        voiceprint_ttl_days: int = 180,
        index: WorldSearchIndex | None = None,
    ) -> None:
        self._store = world_store
        self._subject_id = subject_id
        self._index = index or WorldSearchIndex(world_store.db_path, store=world_store)
        self._reality_ingest = RealityIngestService(
            store=world_store,
            index=self._index,
            subject_id=subject_id,
        )
        self._imu_compressor = AdaptiveTemporalCompressor(
            epsilon=imu_epsilon,
            curvature_budget=imu_curvature_budget,
            impact_magnitude=3.0,
            impact_jump=10.0,
        )
        self._hr_compressor = AdaptiveScalarCompressor(
            tolerance=4.0,
            spike_delta=30.0,
            min_episode_span_s=10.0,
            sample_interval_s=1.0,
        )
        self._byte_sink = RawByteSink()
        self._voiceprint_registry = VoiceprintTTLRegistry(ttl_days=voiceprint_ttl_days)
        self._voiceprint_index = VoiceprintLSHIndex(seed=20260918, lsh_planes=96)
        self._restore_voiceprint_registry()
        self._voiceprint_registry.sweep(utc_now())
        self._multimodal_cleaner = EdgeMultimodalCleaner(
            quality_gate=QualityGate(),
        )

    def _restore_voiceprint_registry(self) -> None:
        """Rebuild privacy-safe voiceprint identity/TTL metadata from World facts.

        Raw 128-D features are intentionally not stored in World. The LSH index
        therefore remains empty after a restart until a matching live feature is
        supplied again; persisted identity and TTL history are still restored.
        """
        for payload in self._store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id=self._subject_id,
        ):
            if payload.get("subject_id") != self._subject_id:
                continue
            if payload.get("source_kind") != "wearable_mic":
                continue
            value = payload.get("value")
            if not isinstance(value, Mapping):
                continue
            voiceprint_id = value.get("voiceprint_id")
            feature_hash = value.get("voiceprint_feature_hash")
            if not isinstance(voiceprint_id, str) or not voiceprint_id.startswith("vp:"):
                continue
            if not isinstance(feature_hash, str) or len(feature_hash) != 64:
                continue
            entity_id = value.get("speaker_entity_id")
            if entity_id is not None and (
                not isinstance(entity_id, str) or not entity_id.strip()
            ):
                continue
            if any(character not in "0123456789abcdef" for character in feature_hash):
                continue
            try:
                identity_payload = json.dumps(
                    {
                        "subject_id": self._subject_id,
                        "feature_hash": feature_hash,
                        "speaker_entity_id": entity_id,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
                expected_voiceprint_id = (
                    f"vp:{hashlib.sha256(identity_payload).hexdigest()}"
                )
            except (TypeError, ValueError):
                continue
            if voiceprint_id != expected_voiceprint_id:
                # A malformed/cross-subject identity must not be restored as fact.
                continue
            first_seen = payload.get("learned_at") or payload.get("recorded_at")
            last_seen = payload.get("recorded_at") or first_seen
            if not isinstance(first_seen, str) or not isinstance(last_seen, str):
                continue
            try:
                profile = VoiceprintProfile(
                    voiceprint_id=voiceprint_id,
                    entity_id=entity_id,
                    feature_hash=feature_hash,
                    first_detected_at=as_utc(
                        datetime.fromisoformat(first_seen.replace("Z", "+00:00")),
                        "first_detected_at",
                    ),
                    last_contact_at=as_utc(
                        datetime.fromisoformat(last_seen.replace("Z", "+00:00")),
                        "last_contact_at",
                    ),
                )
            except (TypeError, ValueError):
                # A malformed historical observation must not poison runtime
                # initialization or create an identity from untrusted metadata.
                continue
            self._voiceprint_registry.restore(profile)

    def _commit_observations(
        self,
        obs_list: Sequence[Observation],
        reason: str,
    ) -> list[Observation]:
        """Persist legacy wearable output through the canonical Reality adapter.

        The wearable compressors remain mechanical and keep their existing output
        contract. Their compact observations gain the same immutable source
        identity, schema, digest, locator and provenance envelope as other Reality
        inputs before entering WorldStore.
        """
        canonical: list[Observation] = []
        for observation in obs_list:
            metadata = dict(observation.metadata or {})
            dimension = str(metadata.get("dimension") or "").strip()
            source_kind = str(observation.source_kind or "").strip()
            if not dimension.startswith("dim:") or not source_kind:
                raise ValueError(
                    "wearable observation requires an explicit dimension and source_kind"
                )
            occurred_at = observation.occurred.start
            if occurred_at is None:
                raise ValueError("wearable observation requires a source start time")
            occurred_end_at = observation.occurred.end
            identity = {
                "subject_id": self._subject_id,
                "source_kind": source_kind,
                "dimension": dimension,
                "modality": observation.modality,
                "occurred_at": occurred_at.isoformat(),
                "occurred_end_at": (
                    occurred_end_at.isoformat() if occurred_end_at is not None else None
                ),
                "value": observation.value,
                "unit": observation.unit,
                "data_quality": dict(observation.data_quality or {}),
                "metadata": metadata,
            }
            source_event_id = metadata.get("source_event_id")
            if source_event_id is not None:
                stable_identity = [
                    "wearable_event",
                    self._subject_id,
                    source_kind,
                    str(metadata.get("device") or ""),
                    str(source_event_id),
                ]
                identity_bytes = json.dumps(
                    stable_identity,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            else:
                identity_bytes = json.dumps(
                    identity,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                    allow_nan=False,
                ).encode("utf-8")
            external_record_id = hashlib.sha256(identity_bytes).hexdigest()
            adapter_id = f"wearable.{source_kind}.v1"
            spec = SourceAdapterSpec(
                adapter_id=adapter_id,
                source_kind=source_kind,
                dimension=dimension,
                source_class=SourceClass.SENSOR,
                schema_version="1",
                default_modality=observation.modality,
            )
            source_locator = (
                str(observation.raw_locator).strip()
                if observation.raw_locator is not None
                and str(observation.raw_locator).strip()
                else (
                    f"wearable://{self._subject_id}/{source_kind}/"
                    f"{external_record_id}"
                )
            )
            sample_count = (
                int(observation.value.get("sample_count") or 1)
                if isinstance(observation.value, Mapping)
                else 1
            )
            record = RealityRecord(
                external_record_id=external_record_id,
                external_revision="1",
                occurred_at=occurred_at,
                occurred_end_at=occurred_end_at,
                received_at=observation.recorded_at,
                value=observation.value,
                modality=observation.modality,
                unit=observation.unit,
                source_locator=source_locator,
                data_quality=dict(observation.data_quality or {}),
                provenance={
                    **metadata,
                    "source_family": str(metadata.get("source_family") or "wearable_sensor"),
                    "legacy_pipeline": "WearableSensorPipeline",
                    "legacy_created_by": observation.created_by,
                    "source_record_range": {
                        "first_occurred_at": _canonical_source_time(occurred_at, "occurred_at"),
                        "last_occurred_at": (
                            _canonical_source_time(occurred_end_at, "occurred_end_at")
                            if occurred_end_at is not None
                            else _canonical_source_time(occurred_at, "occurred_at")
                        ),
                        "sample_count": sample_count,
                    },
                    "source_identity_granularity": "compressed_observation_range",
                },
            )
            receipt = self._reality_ingest.ingest_record(spec, record)
            canonical.append(
                Observation.model_validate(
                    self._store.get_payload(receipt.observation_id)
                )
            )
        return canonical

    @staticmethod
    def _sample_batch_digest(
        *,
        device: str,
        samples: Sequence[tuple[Any, float]],
    ) -> str:
        """Hash raw sensor samples without retaining them in the World."""
        normalized = []
        for occurred_at, value in samples:
            timestamp = (
                occurred_at.isoformat()
                if isinstance(occurred_at, datetime)
                else int(occurred_at)
            )
            normalized.append((timestamp, float(value)))
        encoded = json.dumps(
            {"device": str(device), "samples": normalized},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def byte_sink(self) -> RawByteSink:
        return self._byte_sink

    @property
    def voiceprint_registry(self) -> VoiceprintTTLRegistry:
        return self._voiceprint_registry

    def ingest_imu_stream(
        self,
        samples: Sequence[tuple[int | float | datetime, float]],
        *,
        device: str = "band_imu_6axis",
        started_at: datetime | None = None,
    ) -> tuple[SensorIngestSummary, list[Observation]]:
        """Ingest raw 50Hz accelerometry stream without raw DB flooding.
        
        Extracts MacroMotionState and escalates dual-condition ImpactWaveform.
        """
        if not samples:
            return SensorIngestSummary(0, 0, 1.0, False, 0), []

        if not isinstance(device, str) or not device.strip():
            raise ValueError("device must not be blank")
        now = utc_now()
        batch_start = as_utc(started_at, "started_at") if started_at is not None else now
        first_t = samples[0][0]
        if isinstance(first_t, (int, float)) and not isinstance(first_t, bool):
            normalized_samples: list[tuple[datetime, float]] = []
            previous_at: datetime | None = None
            for offset, raw_value in samples:
                if isinstance(offset, bool) or not isinstance(offset, (int, float)):
                    raise ValueError("IMU batch timestamps must use one consistent numeric or datetime type")
                if not math.isfinite(float(offset)) or float(offset) < 0:
                    raise ValueError("IMU relative timestamps must be finite and non-negative")
                # datetime stores microsecond precision. Round the numeric offset
                # through timedelta, then validate ordering after normalization;
                # otherwise distinct sub-microsecond offsets can truncate to the
                # same timestamp and reach the compressor as a false ordered batch.
                occurred_at = batch_start + timedelta(microseconds=float(offset))
                if previous_at is not None and occurred_at <= previous_at:
                    raise ValueError(
                        "IMU samples must be strictly ordered at microsecond timestamp precision"
                    )
                value = _strict_finite_sensor_value(raw_value, "IMU")
                normalized_samples.append((occurred_at, value))
                previous_at = occurred_at
            dt_samples = normalized_samples
            replay_safe = started_at is not None
        elif isinstance(first_t, datetime):
            normalized_samples = []
            previous_at: datetime | None = None
            for raw_at, raw_value in samples:
                if not isinstance(raw_at, datetime):
                    raise ValueError("IMU batch timestamps must use one consistent numeric or datetime type")
                at = as_utc(raw_at, "IMU timestamp")
                if previous_at is not None and at <= previous_at:
                    raise ValueError("IMU samples must be strictly ordered by timestamp")
                value = _strict_finite_sensor_value(raw_value, "IMU")
                normalized_samples.append((at, value))
                previous_at = at
            dt_samples = normalized_samples
            replay_safe = True
        else:
            raise ValueError("IMU timestamps must be numeric offsets or aware datetimes")

        result = self._imu_compressor.compress(dt_samples)
        batch_digest = self._sample_batch_digest(device=device, samples=dt_samples)
        batch_metadata = {
            "source_batch_digest": batch_digest,
            "source_batch_sample_count": len(samples),
            "source_identity_replay_safe": replay_safe,
            "device": device,
        }
        created_obs: list[Observation] = []
        alerts: list[str] = []
        is_p0 = False

        # 1. Macro Motion States
        for macro in result.macro_states:
            obs = Observation(
                object_id=f"obs:imu:macro:{uuid.uuid4().hex[:12]}",
                subject_id=self._subject_id,
                learned_at=now,
                recorded_at=now,
                created_by="pipeline:wearable_imu",
                source_kind="wearable_imu",
                metadata={
                    "dimension": "dim:wearable_motion",
                    "source_family": "wearable_sensor",
                    **batch_metadata,
                },
                modality="motion",
                value={
                    "motion_class": macro.motion_class,
                    "mean_g": macro.mean_g,
                    "rms_g": macro.rms_g,
                    "variance": macro.variance,
                    "sample_count": macro.sample_count,
                    "duration_s": macro.duration_s,
                },
                unit="g",
                data_quality={
                    "compression_ratio": macro.compression_ratio,
                    "error_bound_holds": result.error_bound_holds,
                    "hardware_derivative_computed": False,
                },
                occurred=TemporalExtent(start=macro.start_time, end=macro.end_time),
            )
            created_obs.append(obs)

        # 2. Impacts and Fall Detection
        for impact in result.impacts:
            if impact.suspect_fall:
                is_p0 = True
                alerts.append(f"FALL_DETECTED: peak_g={impact.peak_g:.2f}g")

            obs = Observation(
                object_id=f"obs:imu:impact:{uuid.uuid4().hex[:12]}",
                subject_id=self._subject_id,
                learned_at=now,
                recorded_at=now,
                created_by="pipeline:wearable_imu",
                source_kind="wearable_imu_impact",
                metadata={
                    "dimension": "dim:wearable_motion",
                    "source_family": "wearable_sensor",
                    **batch_metadata,
                },
                modality="motion_impact",
                value={
                    "peak_g": impact.peak_g,
                    "duration_s": impact.duration_s,
                    "sample_count": len(impact.samples),
                    "suspect_fall": impact.suspect_fall,
                    "wake_priority": WakePriority.P0_CRITICAL_SAFETY.value if impact.suspect_fall else WakePriority.P1_TIME_CRITICAL.value,
                },
                unit="g",
                data_quality={
                    "hardware_derivative_computed": False,
                    "max_samples_clamped": len(impact.samples) <= 32,
                },
                occurred=TemporalExtent(
                    start=impact.onset_time,
                    end=impact.onset_time
                    + timedelta(seconds=max(0.1, impact.duration_s)),
                ),
            )
            created_obs.append(obs)

        created_obs = self._commit_observations(created_obs, "IMU stream ingest")

        ratio = (len(samples) / len(created_obs)) if created_obs else 1.0
        summary = SensorIngestSummary(
            raw_samples_count=len(samples),
            compressed_observations_count=len(created_obs),
            compression_ratio=ratio,
            p0_critical_alert=is_p0,
            purged_bytes_count=0,
            alerts=tuple(alerts),
        )
        return summary, created_obs

    def ingest_ppg_stream(
        self,
        samples: Sequence[tuple[datetime, float]],
        *,
        device: str = "band_ppg_optical",
    ) -> tuple[SensorIngestSummary, list[Observation]]:
        """Ingest continuous heart rate optical PPG stream.
        
        Compresses steady periods to episode means; escalates arrhythmias.
        """
        if not samples:
            return SensorIngestSummary(0, 0, 1.0, False, 0), []

        if not isinstance(device, str) or not device.strip():
            raise ValueError("device must not be blank")
        normalized_samples: list[tuple[datetime, float]] = []
        previous_at: datetime | None = None
        for raw_at, raw_value in samples:
            if not isinstance(raw_at, datetime):
                raise ValueError("PPG timestamps must be datetimes")
            at = as_utc(raw_at, "PPG timestamp")
            if previous_at is not None and at <= previous_at:
                raise ValueError("PPG samples must be strictly ordered by timestamp")
            value = _strict_finite_sensor_value(raw_value, "PPG")
            normalized_samples.append((at, value))
            previous_at = at
        result = self._hr_compressor.compress(normalized_samples)
        batch_digest = self._sample_batch_digest(device=device, samples=normalized_samples)
        batch_metadata = {
            "source_batch_digest": batch_digest,
            "source_batch_sample_count": len(samples),
            "source_identity_replay_safe": True,
            "device": device,
        }
        created_obs: list[Observation] = []
        alerts: list[str] = []
        is_p0 = False
        now = utc_now()

        # 1. Steady Episode Means
        for ep in result.episodes:
            obs = Observation(
                object_id=f"obs:ppg:mean:{uuid.uuid4().hex[:12]}",
                subject_id=self._subject_id,
                learned_at=now,
                recorded_at=now,
                created_by="pipeline:wearable_ppg",
                source_kind="wearable_ppg",
                metadata={
                    "dimension": "dim:wearable_vitals",
                    "source_family": "wearable_sensor",
                    **batch_metadata,
                },
                modality="vital_hr",
                value={
                    "mean_bpm": ep.mean_value,
                    "min_bpm": ep.min_value,
                    "max_bpm": ep.max_value,
                    "sample_count": ep.sample_count,
                    "duration_s": ep.duration_s,
                },
                unit="bpm",
                data_quality={
                    "compression_type": "EPISODE_MEAN",
                    "steady_tolerance": 4.0,
                },
                occurred=TemporalExtent(start=ep.start_time, end=ep.end_time),
            )
            created_obs.append(obs)

        # 2. Anomalies (Arrhythmia, PVC, Tachycardia)
        for anomaly in result.anomalies:
            peak_bpm = anomaly.peak_value
            base_bpm = anomaly.baseline_value
            delta_bpm = peak_bpm - base_bpm
            if delta_bpm >= 45.0 or peak_bpm >= 170.0 or peak_bpm <= 40.0:
                is_p0 = True
                alerts.append(f"ACUTE_CARDIAC_ANOMALY: peak={peak_bpm}bpm delta={delta_bpm}bpm")

            obs = Observation(
                object_id=f"obs:ppg:anomaly:{uuid.uuid4().hex[:12]}",
                subject_id=self._subject_id,
                learned_at=now,
                recorded_at=now,
                created_by="pipeline:wearable_ppg",
                source_kind="wearable_ppg_anomaly",
                metadata={
                    "dimension": "dim:wearable_vitals",
                    "source_family": "wearable_sensor",
                    **batch_metadata,
                },
                modality="vital_hr_anomaly",
                value={
                    "peak_bpm": peak_bpm,
                    "delta_bpm": delta_bpm,
                    "baseline_bpm": base_bpm,
                    "sample_count": int(anomaly.sample_count or len(anomaly.samples)),
                    "duration_s": anomaly.duration_s,
                    "suspect_arrhythmia": True,
                    "wake_priority": WakePriority.P0_CRITICAL_SAFETY.value if is_p0 else WakePriority.P1_TIME_CRITICAL.value,
                },
                unit="bpm",
                data_quality={
                    "compression_type": "ANOMALY_ESCALATED",
                },
                occurred=TemporalExtent(
                    start=anomaly.onset_time,
                    end=anomaly.onset_time
                    + timedelta(seconds=max(0.1, anomaly.duration_s)),
                ),
            )
            created_obs.append(obs)

        created_obs = self._commit_observations(created_obs, "PPG stream ingest")

        ratio = (len(samples) / len(created_obs)) if created_obs else 1.0
        summary = SensorIngestSummary(
            raw_samples_count=len(samples),
            compressed_observations_count=len(created_obs),
            compression_ratio=ratio,
            p0_critical_alert=is_p0,
            purged_bytes_count=0,
            alerts=tuple(alerts),
        )
        return summary, created_obs

    def ingest_audio_event(
        self,
        *,
        transcript: str,
        audio_feature_128: Sequence[float] | None = None,
        speaker_entity_id: str | None = None,
        raw_audio_bytes: bytes | bytearray | None = None,
        is_environment_noise: bool = False,
        occurred_at: datetime | None = None,
        source_event_id: str | None = None,
        device: str = "band_wearable_mic",
    ) -> tuple[SensorIngestSummary, Observation | None]:
        """Ingest mic audio event with Voiceprint LSH, 180d TTL, and Iron Rule 4 byte purging."""
        purged_bytes = 0
        if raw_audio_bytes:
            purged_bytes = len(raw_audio_bytes)
            # Iron Rule 4: Substandard/transient raw audio bytes physically zeroed & discarded
            self._byte_sink.discard_unretained(raw_audio_bytes)
        if source_event_id is not None:
            source_event_id = str(source_event_id).strip()
            if not source_event_id:
                raise ValueError("source_event_id must not be blank")
            if occurred_at is None:
                raise ValueError("stable audio source_event_id requires occurred_at")
        if not isinstance(device, str) or not device.strip():
            raise ValueError("device must not be blank")
        if speaker_entity_id is not None and (
            not isinstance(speaker_entity_id, str) or not speaker_entity_id.strip()
        ):
            raise ValueError("speaker_entity_id must be None or a non-blank string")

        if is_environment_noise or not transcript.strip():
            # Street noise / chatter without intelligible content -> zero DB bloat
            return SensorIngestSummary(
                raw_samples_count=1,
                compressed_observations_count=0,
                compression_ratio=1.0,
                p0_critical_alert=False,
                purged_bytes_count=purged_bytes,
                alerts=("ENVIRONMENT_NOISE_PURGED",),
            ), None

        voiceprint_id = None
        voiceprint_feature_hash = None
        now = utc_now()

        if audio_feature_128 is not None:
            feature = tuple(float(value) for value in audio_feature_128)
            if len(feature) != FEATURE_DIM:
                raise ValueError(f"audio_feature_128 must contain exactly {FEATURE_DIM} values")
            if any(not math.isfinite(value) for value in feature):
                raise ValueError("audio_feature_128 must contain finite numeric values")
            feature_norm = math.hypot(*feature)
            if not math.isfinite(feature_norm):
                raise ValueError("audio_feature_128 norm must be finite")
            if feature_norm == 0.0:
                raise ValueError("audio_feature_128 must not be the zero vector")
            feature_payload = json.dumps(
                [float(value).hex() for value in feature],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            feat_hash = hashlib.sha256(feature_payload).hexdigest()
            voiceprint_feature_hash = feat_hash
            identity = json.dumps(
                {
                    "subject_id": self._subject_id,
                    "feature_hash": feat_hash,
                    "speaker_entity_id": speaker_entity_id,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            stable_identity = hashlib.sha256(identity).hexdigest()
            voiceprint_id = f"vp:{stable_identity}"
            existing_profile = self._voiceprint_registry.get(voiceprint_id)
            if existing_profile is not None and (
                existing_profile.entity_id != speaker_entity_id
                or existing_profile.feature_hash != feat_hash
            ):
                raise ValueError("voiceprint identity conflicts with speaker entity binding")
            # Do not mutate the registry or candidate index until the canonical
            # Reality/World ingest succeeds. A source-identity conflict must leave
            # no in-memory voiceprint that is absent from durable World facts.

        event_at = as_utc(occurred_at, "occurred_at") if occurred_at is not None else now
        obs = Observation(
            object_id=f"obs:audio:{uuid.uuid4().hex[:12]}",
            subject_id=self._subject_id,
            learned_at=now,
            recorded_at=now,
            created_by="pipeline:wearable_audio",
            source_kind="wearable_mic",
            metadata={
                "dimension": "dim:wearable_audio",
                "source_family": "wearable_sensor",
                "device": device.strip(),
                "source_identity_replay_safe": source_event_id is not None,
                **(
                    {"source_event_id": source_event_id}
                    if source_event_id is not None
                    else {}
                ),
            },
            modality="audio_transcript",
            value={
                "transcript": transcript,
                "voiceprint_id": voiceprint_id,
                "voiceprint_feature_hash": voiceprint_feature_hash,
                "speaker_entity_id": speaker_entity_id,
                "raw_bytes_retained": False,
            },
            raw_locator=None,  # Zero binary locator in durable world
            data_quality={
                "raw_purged": True,
                "purged_bytes": purged_bytes,
            },
            occurred=TemporalExtent(start=event_at, end=event_at),
        )
        obs = self._commit_observations([obs], "Audio event ingest")[0]
        if voiceprint_id is not None and voiceprint_feature_hash is not None:
            canonical_contact = as_utc(
                obs.recorded_at, "canonical audio recorded_at"
            )
            restored_profile = self._voiceprint_registry.get(voiceprint_id)
            if restored_profile is None:
                self._voiceprint_registry.register(
                    VoiceprintProfile(
                        voiceprint_id=voiceprint_id,
                        entity_id=speaker_entity_id,
                        feature_hash=voiceprint_feature_hash,
                        first_detected_at=as_utc(
                            obs.learned_at, "canonical audio learned_at"
                        ),
                        last_contact_at=canonical_contact,
                    )
                )
            if not self._voiceprint_index.contains(voiceprint_id):
                self._voiceprint_index.add(
                    voiceprint_id, feature, speaker_entity_id
                )
            self._voiceprint_registry.note_contact(
                voiceprint_id,
                canonical_contact,
            )

        summary = SensorIngestSummary(
            raw_samples_count=1,
            compressed_observations_count=1,
            compression_ratio=1.0,
            p0_critical_alert=False,
            purged_bytes_count=purged_bytes,
            alerts=(),
        )
        return summary, obs

    def ingest_camera_snapshot(
        self,
        *,
        caption: str,
        quality_score: float,
        raw_image_bytes: bytes | bytearray | None = None,
        occurred_at: datetime | None = None,
        source_event_id: str | None = None,
        device: str = "band_wearable_camera",
    ) -> tuple[SensorIngestSummary, Observation | None]:
        """Ingest wearable camera snapshot with Article 33.5 quality gate and byte purge."""
        purged_bytes = 0
        if raw_image_bytes:
            purged_bytes = len(raw_image_bytes)
            self._byte_sink.discard_unretained(raw_image_bytes)
        if source_event_id is not None:
            source_event_id = str(source_event_id).strip()
            if not source_event_id:
                raise ValueError("source_event_id must not be blank")
            if occurred_at is None:
                raise ValueError("stable camera source_event_id requires occurred_at")
        if not isinstance(device, str) or not device.strip():
            raise ValueError("device must not be blank")

        if isinstance(quality_score, bool) or not isinstance(quality_score, (int, float)):
            raise ValueError("quality_score must be a finite number between 0 and 1")
        if not math.isfinite(float(quality_score)) or not 0.0 <= float(quality_score) <= 1.0:
            raise ValueError("quality_score must be a finite number between 0 and 1")

        # Quality Gate (< 0.4 discarded immediately per Constitution)
        if quality_score < 0.4 or not caption.strip():
            return SensorIngestSummary(
                raw_samples_count=1,
                compressed_observations_count=0,
                compression_ratio=1.0,
                p0_critical_alert=False,
                purged_bytes_count=purged_bytes,
                alerts=("POOR_IMAGE_QUALITY_PURGED",),
            ), None

        now = utc_now()
        event_at = as_utc(occurred_at, "occurred_at") if occurred_at is not None else now
        obs = Observation(
            object_id=f"obs:image:{uuid.uuid4().hex[:12]}",
            subject_id=self._subject_id,
            learned_at=now,
            recorded_at=now,
            created_by="pipeline:wearable_camera",
            source_kind="wearable_camera",
            metadata={
                "dimension": "dim:wearable_camera",
                "source_family": "wearable_sensor",
                "device": device.strip(),
                "source_identity_replay_safe": source_event_id is not None,
                **(
                    {"source_event_id": source_event_id}
                    if source_event_id is not None
                    else {}
                ),
            },
            modality="image_caption",
            value={
                "caption": caption,
                "quality_score": quality_score,
                "raw_bytes_retained": False,
            },
            raw_locator=None,  # Iron Rule 4: never store raw binary images in SQLite
            data_quality={
                "quality_score": quality_score,
                "raw_image_purged": True,
                "purged_bytes": purged_bytes,
            },
            occurred=TemporalExtent(start=event_at, end=event_at),
        )
        obs = self._commit_observations([obs], "Camera snapshot ingest")[0]

        summary = SensorIngestSummary(
            raw_samples_count=1,
            compressed_observations_count=1,
            compression_ratio=1.0,
            p0_critical_alert=False,
            purged_bytes_count=purged_bytes,
            alerts=(),
        )
        return summary, obs
