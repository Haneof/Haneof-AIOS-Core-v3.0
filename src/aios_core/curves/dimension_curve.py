"""DimensionCurveTracker: Higher-order cognitive derivative engine and curve tracker.

Fulfills Constitution Chapter 7 Article 23:
- Tracks temporal trajectories of cognitive dimensions across day/week/month/quarter granularities.
- Atomically computes first derivative (velocity) and second derivative (acceleration).
- Strictly enforces Ch.7 Art.23: Derivatives are NEVER computed on raw sensor observations;
  only on high-order cognitive dimensions.
- Detects cognitive trajectory inflection points (peaks, troughs, acceleration flips) and burnout risks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import math
from typing import Any, Callable, Mapping, Sequence

from aios_core.contracts.enums import ErrorCode, ObjectType, SourceClass
from aios_core.contracts.models import DimensionCurvePoint, ObjectRef
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent, as_utc
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


def _stable_id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256(
        "|".join(str(part) for part in parts).encode("utf-8")
    ).hexdigest()[:24]
    return f"{prefix}_{digest}"


@dataclass(frozen=True, slots=True)
class DimensionCurvePointReceipt:
    point_id: str
    revision: int
    dimension_id: str
    point_time: datetime
    value: float
    velocity: float | None
    acceleration: float | None
    anomaly_flag: bool
    world_revision: int


@dataclass(frozen=True, slots=True)
class InflectionEvent:
    dimension_id: str
    point_id: str
    point_time: datetime
    inflection_type: str  # "PEAK", "TROUGH", "ACCELERATION_FLIP"
    value: float
    velocity_before: float
    velocity_after: float
    description: str


class DimensionCurveTracker:
    """Tracks cognitive dimension curves and computes higher-order cognitive derivatives."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        subject_id: str = "user_1",
        admission_subject_ids: Sequence[str] | None = None,
        ai_self_owner_id: str = "user_1",
    ) -> None:
        self.store = store
        self.subject_id = subject_id
        self.ai_self_owner_id = str(ai_self_owner_id or "").strip()
        if not self.ai_self_owner_id:
            raise ValueError("ai_self_owner_id must not be blank")
        # Curves are durable model-facing memory. Every query and every new
        # source attachment reuses the same two-pass garbage/provenance admission.
        from aios_core.cleaning.admission import GarbageSourceAdmission

        allowed_subjects = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in (admission_subject_ids or (subject_id,))
                if str(item).strip()
            )
        )
        if not allowed_subjects:
            raise ValueError("admission_subject_ids must contain at least one subject")
        self.source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=allowed_subjects,
            summary_subject_ids=allowed_subjects,
        )

    def _is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> bool:
        return self.source_admission.is_admitted(
            object_id,
            object_type,
            payload,
            knowledge_cutoff=knowledge_cutoff,
        )


    def _validate_dimension_ref(
        self,
        ref: ObjectRef,
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> dict:
        """Validate referenced dimension at the caller's decision-time knowledge cut."""
        if ref.revision is None or ref.revision < 1:
            raise ValueError("dimension_ref requires pinned ObjectRef revision >= 1")
        payload = self.store.get_payload(
            ref.object_id,
            revision=ref.revision,
            knowledge_cutoff=knowledge_cutoff,
        )
        if str(payload.get("subject_id") or "") != self.subject_id:
            raise ValueError(f"{ref.object_id} crosses runtime subject scope")
        if not self._is_admitted(
            ref.object_id,
            str(payload.get("object_type") or ""),
            payload,
            knowledge_cutoff=knowledge_cutoff,
        ):
            raise ValueError(
                f"{ref.object_id}@{ref.revision} rejected by source admission policy"
            )

        obj_type = str(payload.get("object_type") or "")
        # Constitution Chapter 7 Article 23: strictly forbid raw sensor data as derivative basis
        if obj_type in {
            ObjectType.OBSERVATION.value,
            "observation",
            "raw_sensor",
            "sensor_frame",
        }:
            raise ValueError(
                "Constitution Ch.7 Art.23 violation: derivatives strictly forbidden on raw sensor layer"
            )
        return payload

    def _rapport_point_is_admitted(
        self,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Admit a historical Rapport snapshot without confusing its two clocks.

        The CurvePoint and EvidenceSet containers must be visible/current at the
        requested read cutoff. The immutable Promise revisions are validated by
        the provenance gate, while the latest Promise revisions are independently
        checked for current source admission so a later garbage decision still
        hides the old Rapport point from current reads.
        """
        from aios_core.curves.provenance import dimension_curve_point_is_admissible

        try:
            point = DimensionCurvePoint.model_validate(payload)
            point_revision = int(payload.get("revision") or 0)
            if (
                point_revision < 1
                or point.subject_id != self.subject_id
                or not self.source_admission._source_ref_is_current_and_active(
                    point.object_id,
                    point_revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                or point.source_evidence_set_ref is None
                or point.source_evidence_set_ref.revision is None
            ):
                return False

            evidence_ref = point.source_evidence_set_ref
            evidence_payload = self.store.get_payload(
                evidence_ref.object_id,
                revision=evidence_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            from aios_core.contracts.models import EvidenceSet

            evidence = EvidenceSet.model_validate(evidence_payload)
            evidence_cutoff = as_utc(
                evidence.knowledge_window.knowledge_cutoff,
                "rapport_evidence.knowledge_cutoff",
            )
            if (
                str(evidence_payload.get("object_type") or "")
                != ObjectType.EVIDENCE_SET.value
                or str(evidence_payload.get("subject_id") or "") != self.subject_id
                or bool(evidence_payload.get("stale"))
                or not self.source_admission._source_ref_is_current_and_active(
                    evidence_ref.object_id,
                    evidence_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                # Validate the immutable Promise/Evidence closure at the
                # snapshot's own knowledge cutoff, not today's latest cutoff.
                # A normal later fulfillment/cancellation revision must not
                # invalidate a previously admitted historical Rapport point.
                or not dimension_curve_point_is_admissible(
                    self.store,
                    payload,
                    expected_dimension="dim:ai_rapport_depth",
                    knowledge_cutoff=evidence_cutoff,
                    container_visibility_cutoff=point.learned_at,
                    expected_owner_id=self.ai_self_owner_id,
                )
            ):
                return False

            member_refs = evidence_payload.get("member_refs")
            if not isinstance(member_refs, list) or not member_refs:
                return False
            for raw_ref in member_refs:
                ref = ObjectRef.model_validate(raw_ref)
                if ref.revision is None:
                    return False
                latest_claim = self.store.get_payload(
                    ref.object_id,
                    knowledge_cutoff=knowledge_cutoff,
                )
                metadata = latest_claim.get("metadata")
                metadata = metadata if isinstance(metadata, dict) else {}
                if (
                    str(latest_claim.get("object_type") or "") != ObjectType.CLAIM.value
                    or str(latest_claim.get("subject_id") or "") != self.subject_id
                    or str(latest_claim.get("claim_type") or "").lower() != "promise"
                    or metadata.get("dimension") != "dim:ai_promises_ledger"
                    or str(metadata.get("target_user_id") or "user_1")
                    != self.ai_self_owner_id
                    or not self._is_admitted(
                        ref.object_id,
                        ObjectType.CLAIM.value,
                        latest_claim,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    return False
            return True
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return False
            raise
        except (TypeError, ValueError, KeyError, AttributeError):
            return False

    def query_points(
        self,
        dimension_id: str,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        ascending: bool = True,
        limit: int = 500,
        knowledge_cutoff: datetime | None = None,
    ) -> list[DimensionCurvePoint]:
        """Query curve points for a given cognitive dimension."""
        payloads = self.store.list_payloads(
            object_type=ObjectType.DIMENSION_CURVE_POINT,
            subject_id=self.subject_id,
            knowledge_cutoff=(
                None if knowledge_cutoff is None
                else as_utc(knowledge_cutoff, "knowledge_cutoff")
            ),
        )
        points: list[DimensionCurvePoint] = []
        for payload in payloads:
            dim_ref = payload.get("dimension_ref") or {}
            if str(dim_ref.get("object_id") or "") != dimension_id:
                continue
            if payload.get("deleted_at") is not None:
                continue
            if dimension_id == "dim:ai_rapport_depth":
                if not self._rapport_point_is_admitted(
                    dict(payload),
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    continue
            elif not self._is_admitted(
                str(payload.get("object_id") or ""),
                ObjectType.DIMENSION_CURVE_POINT.value,
                dict(payload),
                knowledge_cutoff=knowledge_cutoff,
            ):
                continue
            point = DimensionCurvePoint.model_validate(payload)
            if start_time is not None and point.point_time < start_time:
                continue
            if end_time is not None and point.point_time > end_time:
                continue
            points.append(point)

        points.sort(key=lambda p: p.point_time, reverse=not ascending)
        return points[:limit]

    def record_point(
        self,
        *,
        dimension_ref: ObjectRef,
        point_time: datetime,
        value: float,
        confidence: float = 0.5,
        granularity: str = "day",
        source_summary_ref: ObjectRef | None = None,
        source_evidence_set_ref: ObjectRef | None = None,
        anomaly_flag: bool = False,
        anomaly_description: str | None = None,
        created_by: str = "ai_cognition",
        recorded_at: datetime | None = None,
        learned_at: datetime | None = None,
        identity_key: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        knowledge_cutoff: datetime | None = None,
        expected_world_revision: int | None = None,
    ) -> DimensionCurvePointReceipt:
        """Atomically record a cognitive curve point and calculate its velocity and acceleration."""
        pt = as_utc(point_time, "point_time")
        cutoff = (
            None if knowledge_cutoff is None
            else as_utc(knowledge_cutoff, "knowledge_cutoff")
        )

        dim_payload = self._validate_dimension_ref(
            dimension_ref,
            knowledge_cutoff=cutoff,
        )
        dim_learned_str = str(dim_payload.get("learned_at") or "")
        dim_learned = (
            datetime.fromisoformat(dim_learned_str.replace("Z", "+00:00"))
            if dim_learned_str
            else pt
        )
        learned_dt = (
            max(as_utc(learned_at, "learned_at"), as_utc(dim_learned, "dimension.learned_at"))
            if learned_at is not None
            else max(pt, as_utc(dim_learned, "dimension.learned_at"))
        )
        # The historical cutoff selects the promise revisions inside a Rapport
        # EvidenceSet. The EvidenceSet itself is a newly persisted container and
        # becomes visible only at the point's actual learned_at. Keep those two
        # clocks separate: otherwise a just-written container is invisible to
        # its own CurvePoint write.
        is_ai_rapport = dimension_ref.object_id == "dim:ai_rapport_depth"
        point_known_at = max(
            learned_dt,
            cutoff if cutoff is not None else learned_dt,
        )

        if source_summary_ref is not None:
            if source_summary_ref.revision is None or source_summary_ref.revision < 1:
                raise ValueError("source_summary_ref requires pinned revision")
            summary_cutoff = (
                point_known_at
                if is_ai_rapport and source_summary_ref is not None
                else cutoff
            )
            summary_payload = self.store.get_payload(
                source_summary_ref.object_id,
                revision=source_summary_ref.revision,
                knowledge_cutoff=summary_cutoff,
            )
            if not self._is_admitted(
                source_summary_ref.object_id,
                str(summary_payload.get("object_type") or ""),
                summary_payload,
                knowledge_cutoff=summary_cutoff,
            ):
                raise ValueError("curve source Summary rejected by source admission policy")
            if dimension_ref.object_id == "dim:ai_rapport_depth":
                from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

                summary_metadata = summary_payload.get("metadata")
                if (
                    summary_payload.get("object_type") != ObjectType.SUMMARY.value
                    or str(summary_payload.get("subject_id") or "") != self.subject_id
                    or not isinstance(summary_metadata, dict)
                    or summary_metadata.get("dimension") != "dim:ai_rapport_depth"
                    or not ai_self_memory_is_owned_by_user(
                        self.store,
                        source_summary_ref.object_id,
                        ObjectType.SUMMARY.value,
                        summary_payload,
                        owner_user_id=self.ai_self_owner_id,
                        knowledge_cutoff=summary_cutoff,
                    )
                ):
                    raise ValueError("rapport source Summary belongs to another user owner or dimension")

        if source_evidence_set_ref is not None:
            if source_evidence_set_ref.revision is None or source_evidence_set_ref.revision < 1:
                raise ValueError("source_evidence_set_ref requires pinned revision")
            evidence_container_cutoff = (
                point_known_at if is_ai_rapport else cutoff
            )
            evidence_payload = self.store.get_payload(
                source_evidence_set_ref.object_id,
                revision=source_evidence_set_ref.revision,
                knowledge_cutoff=evidence_container_cutoff,
            )
            if is_ai_rapport:
                from aios_core.contracts.models import EvidenceSet
                from aios_core.curves.provenance import (
                    AI_RAPPORT_SELECTION_METHOD,
                    ai_self_memory_is_owned_by_user,
                )

                # The EvidenceSet is a newly persisted container. Check its own
                # visibility/currentness at point_known_at without recursively
                # applying that later cutoff to historical Promise revisions.
                if (
                    str(evidence_payload.get("object_type") or "")
                    != ObjectType.EVIDENCE_SET.value
                    or str(evidence_payload.get("subject_id") or "") != self.subject_id
                    or bool(evidence_payload.get("stale"))
                    or not self.source_admission._source_ref_is_current_and_active(
                        source_evidence_set_ref.object_id,
                        source_evidence_set_ref.revision,
                        knowledge_cutoff=evidence_container_cutoff,
                    )
                ):
                    raise ValueError(
                        "curve source EvidenceSet rejected by container admission policy"
                    )
                evidence = EvidenceSet.model_validate(evidence_payload)
                evidence_cutoff = as_utc(
                    evidence.knowledge_window.knowledge_cutoff,
                    "rapport_evidence.knowledge_cutoff",
                )
                if (
                    evidence.selection_method != AI_RAPPORT_SELECTION_METHOD
                    or (cutoff is not None and evidence_cutoff > cutoff)
                ):
                    raise ValueError(
                        "rapport EvidenceSet must pin a snapshot no later than the requested knowledge cutoff"
                    )

                # Validate the pinned Promise and dimension sources at the
                # historical decision cutoff. In particular, a later Promise
                # revision is not evidence that the earlier pinned revision was
                # invalid when the Rapport snapshot was made.
                for source_ref in (
                    *evidence.member_refs,
                    *evidence.support_refs,
                    *evidence.counter_refs,
                    *evidence.context_refs,
                ):
                    if source_ref.revision is None:
                        raise ValueError(
                            "rapport EvidenceSet source references must pin revisions"
                        )
                    try:
                        source_payload = self.store.get_payload(
                            source_ref.object_id,
                            revision=source_ref.revision,
                            knowledge_cutoff=evidence_cutoff,
                        )
                    except StoreError as exc:
                        if exc.code is ErrorCode.NOT_FOUND:
                            raise ValueError(
                                "Rapport EvidenceSet source is not visible at its historical cutoff"
                            ) from exc
                        raise
                    if not self._is_admitted(
                        source_ref.object_id,
                        str(source_payload.get("object_type") or ""),
                        source_payload,
                        knowledge_cutoff=evidence_cutoff,
                    ):
                        raise ValueError(
                            "Rapport EvidenceSet source rejected at its historical decision cutoff"
                        )

                if not ai_self_memory_is_owned_by_user(
                    self.store,
                    source_evidence_set_ref.object_id,
                    ObjectType.EVIDENCE_SET.value,
                    evidence_payload,
                    owner_user_id=self.ai_self_owner_id,
                    knowledge_cutoff=evidence_cutoff,
                ):
                    raise ValueError("rapport EvidenceSet belongs to another user owner")
            elif not self._is_admitted(
                source_evidence_set_ref.object_id,
                str(evidence_payload.get("object_type") or ""),
                evidence_payload,
                knowledge_cutoff=evidence_container_cutoff,
            ):
                raise ValueError("curve source EvidenceSet rejected by source admission policy")

        # Derivatives use prior points known when this point became durable.
        # For AI Rapport the container is persisted after its historical source
        # cutoff, so querying at that older cutoff would hide all replayed points.
        history_cutoff = point_known_at if is_ai_rapport else cutoff
        existing_points = self.query_points(
            dimension_ref.object_id,
            ascending=True,
            knowledge_cutoff=history_cutoff,
        )

        prev_point: DimensionCurvePoint | None = None
        for p in reversed(existing_points):
            if p.point_time < pt:
                prev_point = p
                break

        unit_seconds = 86400.0 if granularity == "day" else 3600.0 if granularity == "hour" else 1.0

        computed_velocity: float | None = None
        computed_acceleration: float | None = None

        if prev_point is not None:
            dt_seconds = (pt - prev_point.point_time).total_seconds()
            if dt_seconds > 0:
                dt_units = dt_seconds / unit_seconds
                computed_velocity = (float(value) - prev_point.value) / dt_units
                if prev_point.velocity is not None:
                    computed_acceleration = (computed_velocity - prev_point.velocity) / dt_units

        # Anomaly detection heuristic if not manually flagged
        final_anomaly_flag = anomaly_flag
        final_anomaly_desc = anomaly_description

        if not final_anomaly_flag and existing_points:
            values = [p.value for p in existing_points]
            mean_val = sum(values) / len(values)
            variance = sum((v - mean_val) ** 2 for v in values) / len(values)
            std_dev = math.sqrt(variance)
            if std_dev > 1e-4 and abs(float(value) - mean_val) > 3.0 * std_dev:
                final_anomaly_flag = True
                final_anomaly_desc = f"Value {value:.2f} deviates >3 sigma from historical mean {mean_val:.2f}"
            elif computed_velocity is not None and abs(computed_velocity) > 5.0:
                final_anomaly_flag = True
                final_anomaly_desc = f"Velocity magnitude {computed_velocity:.2f} exceeds rapid-change limit"

        if final_anomaly_flag and not (final_anomaly_desc or "").strip():
            final_anomaly_desc = "Cognitive derivative anomaly detected by tracker"

        if recorded_at is not None:
            rec = max(as_utc(recorded_at, "recorded_at"), learned_dt)
        else:
            rec = max(datetime.now(timezone.utc), pt, learned_dt)

        if identity_key is not None and not identity_key.strip():
            raise ValueError("identity_key must not be blank when supplied")
        effective_identity_key = identity_key
        if is_ai_rapport and effective_identity_key is None:
            effective_identity_key = f"owner:{self.ai_self_owner_id}"
        # Preserve the pre-owner-scoped ID for compatible replay, but make every
        # new AI-Rapport point ID tenant-aware even when the caller supplies a
        # shared event identity.
        legacy_point_id = _stable_id(
            "dcp", dimension_ref.object_id, pt.isoformat(), granularity,
            effective_identity_key or "",
        )
        point_id = (
            _stable_id(
                "dcp", dimension_ref.object_id, self.ai_self_owner_id,
                pt.isoformat(), granularity, effective_identity_key or "",
            )
            if is_ai_rapport else legacy_point_id
        )

        point_metadata = dict(metadata or {})
        if dimension_ref.object_id == "dim:ai_rapport_depth":
            supplied_owner = point_metadata.get("ai_self_owner_id")
            if supplied_owner is not None and str(supplied_owner) != self.ai_self_owner_id:
                raise ValueError("rapport curve point owner does not match tracker owner")
            point_metadata["ai_self_owner_id"] = self.ai_self_owner_id

        curve_point = DimensionCurvePoint(
            object_id=point_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(pt),
            learned_at=learned_dt,
            recorded_at=rec,
            created_by=created_by,
            dimension_ref=dimension_ref,
            point_time=pt,
            value=float(value),
            velocity=computed_velocity,
            acceleration=computed_acceleration,
            confidence=confidence,
            source_summary_ref=source_summary_ref,
            source_evidence_set_ref=source_evidence_set_ref,
            anomaly_flag=final_anomaly_flag,
            anomaly_description=final_anomaly_desc,
            granularity=granularity,
            metadata=point_metadata,
        )

        # A replay with the same identity must be a read, not a second write.
        # Compare all semantic fields so a reused identity cannot silently rewrite
        # an earlier point or attach different evidence to the same stable ID.
        existing_payload = None
        try:
            existing_payload = self.store.get_payload(point_id)
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
            if is_ai_rapport and legacy_point_id != point_id:
                try:
                    legacy_payload = self.store.get_payload(legacy_point_id)
                except StoreError as legacy_exc:
                    if legacy_exc.code is not ErrorCode.NOT_FOUND:
                        raise
                else:
                    legacy_metadata = legacy_payload.get("metadata")
                    legacy_metadata = legacy_metadata if isinstance(legacy_metadata, dict) else {}
                    legacy_owner = str(legacy_metadata.get("ai_self_owner_id") or "user_1")
                    if legacy_owner == self.ai_self_owner_id:
                        point_id = legacy_point_id
                        existing_payload = legacy_payload

        if existing_payload is not None:
            existing_point = DimensionCurvePoint.model_validate(existing_payload)
            same_identity = (
                existing_point.subject_id == curve_point.subject_id
                and existing_point.dimension_ref == curve_point.dimension_ref
                and existing_point.point_time == curve_point.point_time
                and existing_point.value == curve_point.value
                # Derivatives are projections over neighboring points and may
                # differ after a later rebuild; immutable source identity and
                # source value remain the idempotency contract.
                and existing_point.confidence == curve_point.confidence
                and existing_point.source_summary_ref == curve_point.source_summary_ref
                and existing_point.source_evidence_set_ref == curve_point.source_evidence_set_ref
                and existing_point.anomaly_flag == curve_point.anomaly_flag
                and existing_point.anomaly_description == curve_point.anomaly_description
                and existing_point.granularity == curve_point.granularity
                and {
                    **dict(existing_point.metadata),
                    "ai_self_owner_id": existing_point.metadata.get("ai_self_owner_id", "user_1"),
                } == {
                    **dict(curve_point.metadata),
                    "ai_self_owner_id": curve_point.metadata.get("ai_self_owner_id", "user_1"),
                }
            )
            if not same_identity:
                raise ValueError(
                    "curve point identity conflict: stable identity already has different content"
                )
            return DimensionCurvePointReceipt(
                point_id=point_id,
                revision=int(existing_payload.get("revision") or 1),
                dimension_id=dimension_ref.object_id,
                point_time=existing_point.point_time,
                value=existing_point.value,
                velocity=existing_point.velocity,
                acceleration=existing_point.acceleration,
                anomaly_flag=existing_point.anomaly_flag,
                world_revision=self.store.current_world_revision(),
            )

        expected_rev = (
            self.store.current_world_revision()
            if expected_world_revision is None
            else int(expected_world_revision)
        )
        op = OperationRequest(
            operation_name="curves.record_point",
            expected_world_revision=expected_rev,
            reason=f"Record curve point for dimension {dimension_ref.object_id}",
            idempotency_key=f"record_point_{point_id}_{expected_rev}",
            source_class=SourceClass.AI_COGNITION,
        )
        commit_res = self.store.commit([curve_point], op)

        return DimensionCurvePointReceipt(
            point_id=point_id,
            revision=1,
            dimension_id=dimension_ref.object_id,
            point_time=pt,
            value=float(value),
            velocity=computed_velocity,
            acceleration=computed_acceleration,
            anomaly_flag=final_anomaly_flag,
            world_revision=commit_res.world_revision,
        )

    def detect_inflection_points(
        self,
        dimension_id: str,
        *,
        min_points: int = 3,
        curvature_threshold: float = 0.3,
    ) -> list[InflectionEvent]:
        """Detect trajectory inflection points (peaks, troughs, rapid acceleration flips)."""
        points = self.query_points(dimension_id, ascending=True)
        if len(points) < min_points:
            return []

        inflections: list[InflectionEvent] = []

        for i in range(1, len(points) - 1):
            p_prev = points[i - 1]
            p_curr = points[i]
            p_next = points[i + 1]

            if p_curr.velocity is None or p_next.velocity is None:
                continue

            v_prev = p_curr.velocity
            v_next = p_next.velocity

            # Peak: velocity was positive, becomes negative
            if v_prev > curvature_threshold and v_next < -curvature_threshold:
                inflections.append(
                    InflectionEvent(
                        dimension_id=dimension_id,
                        point_id=p_curr.object_id,
                        point_time=p_curr.point_time,
                        inflection_type="PEAK",
                        value=p_curr.value,
                        velocity_before=v_prev,
                        velocity_after=v_next,
                        description=f"Local peak reached at value {p_curr.value:.2f}; trajectory shifting downward",
                    )
                )
            # Trough: velocity was negative, becomes positive
            elif v_prev < -curvature_threshold and v_next > curvature_threshold:
                inflections.append(
                    InflectionEvent(
                        dimension_id=dimension_id,
                        point_id=p_curr.object_id,
                        point_time=p_curr.point_time,
                        inflection_type="TROUGH",
                        value=p_curr.value,
                        velocity_before=v_prev,
                        velocity_after=v_next,
                        description=f"Local trough reached at value {p_curr.value:.2f}; trajectory recovering upward",
                    )
                )
            # Acceleration flip: sudden large sign flip in acceleration
            elif (
                p_curr.acceleration is not None
                and p_next.acceleration is not None
                and (p_curr.acceleration * p_next.acceleration < 0)
                and abs(p_next.acceleration - p_curr.acceleration) > (curvature_threshold * 2.0)
            ):
                inflections.append(
                    InflectionEvent(
                        dimension_id=dimension_id,
                        point_id=p_curr.object_id,
                        point_time=p_curr.point_time,
                        inflection_type="ACCELERATION_FLIP",
                        value=p_curr.value,
                        velocity_before=v_prev,
                        velocity_after=v_next,
                        description=f"Acceleration flip observed (acc={p_curr.acceleration:.2f} -> {p_next.acceleration:.2f})",
                    )
                )

        return inflections

    def detect_burnout_risk(
        self,
        dimension_id: str,
        *,
        consecutive_declines: int = 3,
        velocity_threshold: float = -0.2,
    ) -> dict:
        """Evaluate cognitive health and energetic exhaustion (Burnout) risk."""
        points = self.query_points(dimension_id, ascending=True)
        if len(points) < consecutive_declines:
            return {
                "burnout_detected": False,
                "dimension_id": dimension_id,
                "severity": "LOW",
                "reason": "Insufficient points for burnout trend analysis",
                "consecutive_declines": 0,
            }

        recent = points[-consecutive_declines:]
        negative_count = 0
        steep_drop_count = 0

        for pt in recent:
            if pt.velocity is not None:
                if pt.velocity < 0:
                    negative_count += 1
                if pt.velocity <= velocity_threshold:
                    steep_drop_count += 1

        is_burnout = negative_count >= consecutive_declines
        if is_burnout:
            severity = "CRITICAL" if steep_drop_count >= (consecutive_declines - 1) else "HIGH"
            reason = (
                f"Cognitive dimension {dimension_id} exhibited {negative_count} consecutive declining periods "
                f"with steep negative velocity (threshold {velocity_threshold})"
            )
            suggested_action = "Trigger proactive stress-relief prompt and throttle proactive interruptions."
        else:
            severity = "LOW"
            reason = "Cognitive trajectory within normal resilience bounds"
            suggested_action = "Maintain regular monitoring schedule"

        return {
            "burnout_detected": is_burnout,
            "dimension_id": dimension_id,
            "severity": severity,
            "reason": reason,
            "consecutive_declines": negative_count,
            "suggested_action": suggested_action,
        }
