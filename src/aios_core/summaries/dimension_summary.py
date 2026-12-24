"""Single-dimension temporal summaries for AIOS v3.0.

The system selects a time window and source objects. A real cognitive model produces
the descriptive summary text. This service validates provenance and commits the
result; it does not infer cross-dimensional meaning or causality.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.enums import (
    ClaimType,
    DimensionLifecycle,
    ErrorCode,
    MaintenanceClass,
    ObjectType,
    SourceClass,
    SummaryStatus,
)
from aios_core.contracts.models import (
    Claim,
    Dependency,
    DimensionCurvePoint,
    DimensionDefinition,
    EvidenceSet,
    Summary,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.curves.provenance import (
    AI_PROMISES_DIMENSION,
    AI_RAPPORT_DIMENSION,
    AI_SELF_SUBJECT_ID,
    AI_SELF_OWNER_SCOPED_DIMENSIONS,
    ai_self_memory_is_owned_by_user,
    dimension_curve_point_is_admissible,
)
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import TemporalExtent, TimePrecision, as_utc
from aios_core.query.search import MindSearchHit, WorldSearchIndex, derive_dimension
from aios_core.cleaning.admission import (
    AI_SELF_MAINTENANCE_DIMENSION,
    AI_SELF_SUBJECT_ID,
    GarbageSourceAdmission,
)
from aios_core.storage.idempotency import canonical_json_dumps
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


class DimensionSummarySource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    object_id: str
    revision: int = Field(ge=1)
    object_type: str
    occurred_at: datetime | None = None
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_time(self) -> "DimensionSummarySource":
        if self.occurred_at is not None:
            as_utc(self.occurred_at, "occurred_at")
        return self


class DimensionSummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    subject_id: str = ""  # Legacy unbound inputs must be prepared again before commit.
    include_summary_sources: bool = False
    dimension: str = Field(min_length=1)
    granularity: str = Field(min_length=1)
    window_start: datetime
    window_end: datetime
    source_world_revision: int = Field(ge=0)
    sources: tuple[DimensionSummarySource, ...]
    truncated: bool = False
    # The source cap and admission policy used at prepare time. commit()
    # re-prepares with the same values, so both sides stay consistent.
    max_source_objects: int = Field(default=500, ge=1)
    admission_filtered: bool = False

    @model_validator(mode="after")
    def validate_window(self) -> "DimensionSummaryInput":
        start = as_utc(self.window_start, "window_start")
        end = as_utc(self.window_end, "window_end")
        if end < start:
            raise ValueError("window_end must not be before window_start")
        return self


@dataclass(frozen=True, slots=True)
class SummaryCommit:
    object_id: str
    revision: int
    world_revision: int
    reused_existing: bool = False


def _stable_id(*parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _text_from_payload(payload: dict[str, Any]) -> str:
    object_type = str(payload.get("object_type") or "")
    if object_type == "observation":
        value = payload.get("value")
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    if object_type == "event":
        return " | ".join(
            part for part in (
                str(payload.get("title") or "").strip(),
                str(payload.get("interpretation") or "").strip(),
            ) if part
        )
    if object_type == "claim":
        return str(payload.get("content") or "")
    if object_type == "summary":
        return str(payload.get("content") or "")
    if object_type == "entity":
        names = [payload.get("canonical_name"), *(payload.get("aliases") or [])]
        return " / ".join(str(x) for x in names if x)
    if object_type == "dimension_curve_point":
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        dimension = metadata.get("dimension")
        value = payload.get("value")
        granularity = payload.get("granularity")
        parts = []
        if isinstance(dimension, str) and dimension.strip():
            parts.append(dimension.strip())
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parts.append(f"value={float(value):.6g}")
        if isinstance(granularity, str) and granularity.strip():
            parts.append(f"granularity={granularity.strip()}")
        for key in (
            "rapport_tier",
            "active_promises",
            "fulfilled_promises",
            "fulfilment_rate",
        ):
            selected = metadata.get(key)
            if isinstance(selected, str) and selected.strip():
                parts.append(f"{key}={selected.strip()}")
            elif isinstance(selected, (int, float)) and not isinstance(selected, bool):
                parts.append(f"{key}={float(selected):.6g}")
        return " | ".join(parts)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)[:2000]


def _occurred_start(payload: dict[str, Any]) -> datetime | None:
    occurred = payload.get("occurred")
    if isinstance(occurred, dict):
        raw = occurred.get("start")
        if isinstance(raw, str):
            try:
                return as_utc(datetime.fromisoformat(raw), "occurred.start")
            except ValueError:
                pass
    raw = payload.get("recorded_at")
    if isinstance(raw, str):
        try:
            return as_utc(datetime.fromisoformat(raw), "recorded_at")
        except ValueError:
            pass
    return None


_SUMMARY_SCALE_RANK = {
    "day": 0,
    "week": 1,
    "month": 2,
    "quarter": 3,
    "half_year": 4,
    "year": 5,
    "multi_year": 6,
    "multi_year_3y": 6,
    "multi_year_5y": 7,
    "decade": 8,
}

def summary_window_is_within(
    summary_payload: Mapping[str, Any],
    *,
    window_start: datetime,
    window_end: datetime,
) -> bool:
    """Return whether a child Summary's complete extent fits its parent window."""
    extent = summary_payload.get("summary_time")
    if not isinstance(extent, Mapping):
        return False
    raw_start, raw_end = extent.get("start"), extent.get("end")
    if not isinstance(raw_start, str) or not isinstance(raw_end, str):
        return False
    try:
        child_start = as_utc(
            datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
            "child_summary.start",
        )
        child_end = as_utc(
            datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
            "child_summary.end",
        )
        parent_start = as_utc(window_start, "parent_summary.start")
        parent_end = as_utc(window_end, "parent_summary.end")
    except (TypeError, ValueError, OverflowError):
        return False
    return parent_start <= child_start <= child_end <= parent_end


_PRECISION = {
    "day": TimePrecision.DAY,
    "week": TimePrecision.WEEK,
    "month": TimePrecision.MONTH,
    "quarter": TimePrecision.QUARTER,
    "half_year": TimePrecision.HALF_YEAR,
    "year": TimePrecision.YEAR,
    "multi_year": TimePrecision.MULTI_YEAR,
    "multi_year_3y": TimePrecision.MULTI_YEAR,
    "multi_year_5y": TimePrecision.MULTI_YEAR,
    "decade": TimePrecision.MULTI_YEAR,
}


class DimensionSummaryService:
    """Prepare and persist a summary for one dimension and one time window."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex,
        subject_id: str = "user_1",
        max_source_objects: int = 500,
        source_subject_ids: Sequence[str] | None = None,
        admission_subject_ids: Sequence[str] | None = None,
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
        ai_self_owner_id: str | None = None,
        source_snapshot_guard: Callable[[], object] | None = None,
    ) -> None:
        """``source_admission(object_id, object_type, payload) -> bool`` decides
        whether a candidate source may feed a summary. It is injected at
        construction time so prepare() and commit()'s internal re-check always
        apply the identical policy (e.g. drop sources flagged as noise by the
        cleaning pipeline). Admission must be deterministic.
        """
        if max_source_objects < 1:
            raise ValueError("max_source_objects must be >= 1")
        self.store = store
        self.index = index
        self.subject_id = subject_id
        default_ai_self_owner = "user_1" if subject_id == AI_SELF_SUBJECT_ID else subject_id
        self.ai_self_owner_id = str(ai_self_owner_id or default_ai_self_owner).strip()
        if not self.ai_self_owner_id:
            raise ValueError("ai_self_owner_id must not be blank")
        self.source_subject_ids = tuple(dict.fromkeys((subject_id, *(source_subject_ids or ()))))
        configured_admission_subjects = (
            self.source_subject_ids
            if admission_subject_ids is None
            else tuple(dict.fromkeys((subject_id, *admission_subject_ids)))
        )
        self.admission_subject_ids = configured_admission_subjects
        if not set(self.source_subject_ids).issubset(self.admission_subject_ids):
            raise ValueError("summary source owners must be included in the admission audit scope")
        self.max_source_objects = max_source_objects
        # Summary material is strictly owner-scoped, while its durable garbage
        # audit may be authored by another explicitly authorized owner whose
        # candidate cites this owner's Observation as evidence.
        self._durable_source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=self.admission_subject_ids,
            summary_subject_ids=self.source_subject_ids,
        )
        self.source_admission = source_admission
        # Runtime-owned live memory projections can provide a final owner-local
        # reconciliation fence before a Summary publication CAS.
        self.source_snapshot_guard = source_snapshot_guard

    def _summary_id(self, dimension: str, granularity: str,
                    start: datetime, end: datetime) -> str:
        parts = (dimension, granularity, start.isoformat(), end.isoformat())
        if self.subject_id == AI_SELF_SUBJECT_ID:
            scoped = "sum_" + _stable_id(self.subject_id, self.ai_self_owner_id, *parts)
            legacy_candidates = (
                ["sum_" + _stable_id(self.subject_id, *parts)]
                if self.ai_self_owner_id == "user_1"
                else []
            )
        else:
            scoped = "sum_" + _stable_id(self.subject_id, *parts)
            legacy_candidates = ["sum_" + _stable_id(*parts)]
        for candidate in (scoped, *legacy_candidates):
            try:
                raw = self.store.get_payload(candidate)
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    continue
                raise
            owned = raw.get("subject_id") == self.subject_id
            if not owned:
                if candidate == scoped:
                    raise ValueError("summary ID belongs to another subject")
                continue
            summary = Summary.model_validate(raw)
            if self.subject_id == AI_SELF_SUBJECT_ID:
                stored_owner = str(summary.metadata.get("ai_self_owner_id") or "user_1")
                if stored_owner != self.ai_self_owner_id:
                    if candidate == scoped:
                        raise ValueError("AI-self summary ID belongs to another user owner")
                    continue
            if (summary.metadata.get("dimension") != dimension
                    or summary.granularity != granularity
                    or summary.summary_time.start != start
                    or summary.summary_time.end != end):
                raise ValueError("summary ID does not match its owner/window")
            return candidate
        return scoped

    def _check_owner(self, prepared: DimensionSummaryInput) -> None:
        if prepared.subject_id != self.subject_id:
            raise ValueError("summary input must be bound to this subject; prepare again")

    def _validate_dimension_lifecycle(self, dimension: str) -> None:
        """Permit new summaries only for registered operational dimensions."""
        matches: list[DimensionDefinition] = []
        for payload in self.store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION,
            subject_id=self.subject_id,
        ):
            metadata = payload.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("dimension_key") != dimension:
                continue
            matches.append(DimensionDefinition.model_validate(payload))

        if len(matches) > 1:
            raise ValueError(
                f"registered dimension key is ambiguous for Summary: {dimension}"
            )
        if not matches:
            # Built-in/source dimensions have no dynamic DimensionDefinition.
            return

        lifecycle = matches[0].lifecycle
        if lifecycle not in {
            DimensionLifecycle.TRIAL,
            DimensionLifecycle.ACTIVE,
            DimensionLifecycle.LOW_ACTIVITY,
        }:
            raise ValueError(
                "Summary maintenance requires a registered dimension in "
                "trial/active/low_activity lifecycle: "
                f"{dimension} is {lifecycle.value}"
            )

    def _allowed_source_subjects(self, dimension: str) -> tuple[str, ...]:
        # The one registered AI-self maintenance dimension is intentionally
        # readable through a User-owned summary, but only from AI_SELF sources.
        if (
            dimension == AI_SELF_MAINTENANCE_DIMENSION
            and AI_SELF_SUBJECT_ID in self.source_subject_ids
        ):
            return (AI_SELF_SUBJECT_ID,)
        return (self.subject_id,)

    def _source_is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
    ) -> bool:
        if not self._durable_source_admission(object_id, object_type, payload):
            return False
        if not ai_self_memory_is_owned_by_user(
            self.store,
            object_id,
            object_type,
            payload,
            owner_user_id=self.ai_self_owner_id,
        ):
            return False
        return (
            self.source_admission is None
            or bool(self.source_admission(object_id, object_type, payload))
        )

    def _summary_source_snapshot_is_fresh(
        self,
        summary_payload: dict[str, Any],
        *,
        ancestry: tuple[str, ...] = (),
    ) -> bool:
        """Recursively reject CURRENT child Summaries whose pinned source set drifted."""
        summary_id = str(summary_payload.get("object_id") or "")
        if (
            not summary_id
            or summary_id in ancestry
            or len(ancestry) >= 12
            or summary_payload.get("object_type") != ObjectType.SUMMARY.value
            or summary_payload.get("summary_status") != SummaryStatus.CURRENT
            or summary_payload.get("status", "active") != "active"
            or summary_payload.get("stale", False)
        ):
            return False
        dimension = derive_dimension(
            summary_payload,
            ObjectType.SUMMARY.value,
        ).strip()
        if not dimension or dimension == "dim_unclassified":
            return False
        if str(summary_payload.get("subject_id") or "") != self.subject_id:
            return False
        if self.subject_id not in self._allowed_source_subjects(dimension):
            return False
        extent = summary_payload.get("summary_time")
        if not isinstance(extent, dict):
            return False
        raw_start, raw_end = extent.get("start"), extent.get("end")
        if not isinstance(raw_start, str) or not isinstance(raw_end, str):
            return False
        try:
            window_start = as_utc(
                datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
                "summary_time.start",
            )
            window_end = as_utc(
                datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
                "summary_time.end",
            )
        except (TypeError, ValueError, OverflowError):
            return False
        granularity = str(summary_payload.get("granularity") or "")
        scale_rank = _SUMMARY_SCALE_RANK.get(granularity)
        if scale_rank is None:
            return False
        coverage = summary_payload.get("coverage")
        coverage = coverage if isinstance(coverage, dict) else {}
        try:
            source_cap = int(coverage.get("max_source_objects") or self.max_source_objects)
        except (TypeError, ValueError, OverflowError):
            return False
        if source_cap < 1:
            return False
        raw_refs = summary_payload.get("source_refs")
        if not isinstance(raw_refs, list) or not raw_refs:
            return False
        expected_refs: set[tuple[str, int]] = set()
        for ref in raw_refs:
            if not isinstance(ref, dict):
                return False
            object_id = ref.get("object_id")
            revision = ref.get("revision")
            if (
                not isinstance(object_id, str)
                or not object_id.strip()
                or isinstance(revision, bool)
                or not isinstance(revision, int)
                or revision < 1
            ):
                return False
            identity = (object_id, revision)
            if identity in expected_refs:
                return False
            expected_refs.add(identity)

        prepared = self.prepare(
            dimension=dimension,
            granularity=granularity,
            window_start=window_start,
            window_end=window_end,
            include_summary_sources=(scale_rank > _SUMMARY_SCALE_RANK["day"]),
            max_source_objects=source_cap,
            _validate_nested_summaries=False,
        )
        selected_refs = {
            (source.object_id, source.revision)
            for source in prepared.sources
        }
        if prepared.truncated or not prepared.sources or selected_refs != expected_refs:
            return False

        next_ancestry = (*ancestry, summary_id)
        for source in prepared.sources:
            if source.object_type != ObjectType.SUMMARY.value:
                continue
            try:
                child_payload = self.store.get_payload(
                    source.object_id,
                    revision=source.revision,
                )
            except StoreError:
                return False
            if not self._summary_source_snapshot_is_fresh(
                child_payload,
                ancestry=next_ancestry,
            ):
                return False
        return True

    def _curve_point_is_admissible(
        self,
        payload: dict[str, Any],
        *,
        expected_dimension: str,
    ) -> bool:
        """Use the shared provenance gate for every dimension-curve consumer."""
        return dimension_curve_point_is_admissible(
            self.store,
            payload,
            expected_dimension=expected_dimension,
            expected_owner_id=self.ai_self_owner_id,
        )

    def _validate_sources(self, prepared: DimensionSummaryInput) -> None:
        if not prepared.sources:
            raise ValueError("cannot publish a dimension summary without admitted sources")
        self._check_owner(prepared)
        if prepared.truncated:
            raise ValueError("cannot publish a truncated summary as CURRENT")
        if prepared.source_world_revision > self.store.current_world_revision():
            raise ValueError("summary input refers to a future World revision")
        target_rank = _SUMMARY_SCALE_RANK.get(prepared.granularity)
        seen = set()
        for source in prepared.sources:
            raw = self.store.get_payload(source.object_id)
            # A caller must not label a newer source as belonging to an older cut.
            self.store.get_payload(
                source.object_id, revision=source.revision,
                as_of_world_revision=prepared.source_world_revision,
            )
            if (raw["subject_id"] not in self._allowed_source_subjects(prepared.dimension)
                    or raw["revision"] != source.revision
                    or raw["object_type"] != source.object_type):
                raise ValueError("summary source must be current, typed and within its dimension owner policy")
            if (raw.get("status", "active") in WorldSearchIndex._INACTIVE_CURRENT_STATUSES
                    or raw.get("summary_status", "current") != "current"
                    or raw.get("event_status") in {"rejected", "merged", "split"}
                    or raw.get("stale", False)):
                raise ValueError("summary source is not current/admissible")
            if derive_dimension(raw, source.object_type) != prepared.dimension:
                raise ValueError("summary source belongs to a different dimension")
            if (
                source.object_type == ObjectType.DIMENSION_CURVE_POINT.value
                and not self._curve_point_is_admissible(
                    raw,
                    expected_dimension=prepared.dimension,
                )
            ):
                raise ValueError("dimension curve source lacks valid pinned evidence provenance")
            if not self._source_is_admitted(
                source.object_id, source.object_type, raw
            ):
                raise ValueError("summary source rejected by source admission policy")
            if source.object_type == "summary":
                rank = _SUMMARY_SCALE_RANK.get(raw.get("granularity"))
                if (not prepared.include_summary_sources or rank is None
                        or target_rank is None or rank >= target_rank):
                    raise ValueError("summary sources must aggregate strictly bottom-up")
            if (source.text != _text_from_payload(raw)
                    or source.occurred_at != _occurred_start(raw)
                    or source.metadata != (raw.get("metadata") or {})):
                raise ValueError("summary source does not match its pinned revision")
            key = (source.object_id, source.revision)
            if key in seen:
                raise ValueError("duplicate summary source")
            seen.add(key)
        # A bounded input is not a completeness certificate by itself: new facts
        # may have arrived while the model was generating the summary. Recheck
        # selection as well as pinned revisions; the caller's CAS covers races
        # between this validation and publication.
        current = self.prepare(
            dimension=prepared.dimension, granularity=prepared.granularity,
            window_start=prepared.window_start, window_end=prepared.window_end,
            include_summary_sources=prepared.include_summary_sources,
            max_source_objects=prepared.max_source_objects,
        )
        current_refs = {(item.object_id, item.revision) for item in current.sources}
        if current.truncated or current_refs != seen:
            raise ValueError("summary source window changed or is incomplete; prepare again")

    def prepare(
        self,
        *,
        dimension: str,
        granularity: str,
        window_start: datetime,
        window_end: datetime,
        include_summary_sources: bool = False,
        max_source_objects: int | None = None,
        _validate_nested_summaries: bool = True,
    ) -> DimensionSummaryInput:
        self._validate_dimension_lifecycle(dimension)
        start = as_utc(window_start, "window_start")
        end = as_utc(window_end, "window_end")
        if end < start:
            raise ValueError("window_end must not be before window_start")
        effective_cap = self.max_source_objects if max_source_objects is None else max_source_objects
        if effective_cap < 1:
            raise ValueError("max_source_objects must be >= 1")

        self.index.catch_up()
        source_world_revision = int(self.store.current_world_revision())
        target_summary_id = self._summary_id(
            dimension,
            granularity,
            start,
            end,
        )
        target_rank = _SUMMARY_SCALE_RANK.get(granularity)
        allowed_source_subjects = self._allowed_source_subjects(dimension)

        # Fetch a bounded superset because same/higher-level Summary objects are
        # intentionally excluded below. Computing truncation before this filter can
        # both publish self-dependencies and hide valid lower-level sources.
        scan_limit = max(
            effective_cap + 1,
            min(10_000, effective_cap * 8 + 64),
        )
        hits = []
        saturated = self.index.lag() > 0
        for subject in self.source_subject_ids:
            page = self.index.search_mind(
                subject=subject, dimension=dimension,
                time_range=(start, end), limit=scan_limit,
            )
            hits.extend(page.hits)
            saturated |= len(page.hits) >= scan_limit

        eligible: list[tuple[Any, dict[str, Any]]] = []
        admission_filtered = False
        for hit in hits:
            if hit.object_id == target_summary_id:
                continue
            payload = self.store.get_payload(hit.object_id, revision=hit.revision)
            if str(payload.get("subject_id") or "") not in allowed_source_subjects:
                admission_filtered = True
                continue
            if hit.object_type == "summary":
                if not include_summary_sources:
                    continue
                source_granularity = str(payload.get("granularity") or "")
                source_rank = _SUMMARY_SCALE_RANK.get(source_granularity)
                # Summary aggregation is strictly bottom-up. Equal/higher scale
                # summaries can create direct self-dependency or inter-scale cycles.
                if (
                    target_rank is None
                    or source_rank is None
                    or source_rank >= target_rank
                    or not summary_window_is_within(
                        payload,
                        window_start=start,
                        window_end=end,
                    )
                ):
                    continue
                if _validate_nested_summaries and not self._summary_source_snapshot_is_fresh(
                    payload
                ):
                    admission_filtered = True
                    continue
            if (
                hit.object_type == ObjectType.DIMENSION_CURVE_POINT.value
                and not self._curve_point_is_admissible(
                    payload,
                    expected_dimension=dimension,
                )
            ):
                admission_filtered = True
                continue
            if not self._source_is_admitted(
                hit.object_id, hit.object_type, payload
            ):
                admission_filtered = True
                continue
            eligible.append((hit, payload))

        # A summary is already a bounded, canonical World object. When building a
        # higher-scale summary, recover any current lower-scale summaries omitted
        # by a lagging/rebuilt search projection directly from WorldStore. Raw
        # Reality selection remains index-based; this is only a completeness repair
        # for the bottom-up summary ladder and still passes the same admission gate.
        if include_summary_sources and target_rank is not None:
            indexed_refs = {
                (str(hit.object_id), int(hit.revision))
                for hit, _payload in eligible
            }
            for source_subject in self.source_subject_ids:
                for payload in self.store.iter_latest_payloads(
                    object_type=ObjectType.SUMMARY,
                    subject_id=source_subject,
                ):
                    summary_id = str(payload.get("object_id") or "")
                    summary_revision = int(payload.get("revision") or 0)
                    identity = (summary_id, summary_revision)
                    if not summary_id or summary_revision < 1 or identity in indexed_refs:
                        continue
                    if (
                        payload.get("subject_id") not in allowed_source_subjects
                        or payload.get("summary_status") != SummaryStatus.CURRENT
                        or payload.get("status", "active") != "active"
                        or derive_dimension(payload, ObjectType.SUMMARY.value) != dimension
                    ):
                        continue
                    source_granularity = str(payload.get("granularity") or "")
                    source_rank = _SUMMARY_SCALE_RANK.get(source_granularity)
                    if source_rank is None or source_rank >= target_rank:
                        continue
                    if not summary_window_is_within(
                        payload,
                        window_start=start,
                        window_end=end,
                    ):
                        continue
                    if _validate_nested_summaries and not self._summary_source_snapshot_is_fresh(
                        payload
                    ):
                        admission_filtered = True
                        continue
                    if not self._source_is_admitted(
                        summary_id, ObjectType.SUMMARY.value, payload
                    ):
                        admission_filtered = True
                        continue
                    synthetic_hit = MindSearchHit(
                        object_id=summary_id,
                        revision=summary_revision,
                        object_type=ObjectType.SUMMARY.value,
                        subject_id=source_subject,
                        score=0,
                        dimension=dimension,
                        excerpt=str(payload.get("content") or "")[:200],
                    )
                    eligible.append((synthetic_hit, payload))
                    indexed_refs.add(identity)

        truncated = (saturated or len(eligible) > effective_cap
                     or source_world_revision != self.store.current_world_revision())
        sources: list[DimensionSummarySource] = []
        for hit, payload in eligible[:effective_cap]:
            metadata = payload.get("metadata")
            sources.append(
                DimensionSummarySource(
                    object_id=hit.object_id,
                    revision=hit.revision,
                    object_type=hit.object_type,
                    occurred_at=_occurred_start(payload),
                    text=_text_from_payload(payload),
                    metadata=dict(metadata) if isinstance(metadata, dict) else {},
                )
            )

        sources.sort(
            key=lambda item: (
                item.occurred_at.timestamp() if item.occurred_at is not None else float("-inf"),
                item.object_id,
            )
        )
        return DimensionSummaryInput(
            subject_id=self.subject_id,
            include_summary_sources=include_summary_sources,
            dimension=dimension,
            granularity=granularity,
            window_start=start,
            window_end=end,
            source_world_revision=source_world_revision,
            sources=tuple(sources),
            truncated=truncated,
            max_source_objects=effective_cap,
            admission_filtered=admission_filtered,
        )

    def mark_stale_if_present(
        self,
        prepared: DimensionSummaryInput,
        *,
        changed_at: datetime,
        reason: str,
    ) -> SummaryCommit | None:
        """Forward-mark an existing window Summary stale when completeness is lost."""

        self._check_owner(prepared)
        expected_world_revision = int(self.store.current_world_revision())
        changed = as_utc(changed_at, "changed_at")
        object_id = self._summary_id(
            prepared.dimension, prepared.granularity,
            prepared.window_start, prepared.window_end,
        )
        try:
            latest_payload = self.store.get_payload(object_id)
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return None
            raise

        latest = Summary.model_validate(latest_payload)
        if latest.summary_status is SummaryStatus.STALE:
            return SummaryCommit(
                object_id=latest.object_id,
                revision=latest.revision,
                world_revision=int(self.store.current_world_revision()),
                reused_existing=True,
            )

        revision = latest.revision + 1
        metadata = dict(latest.metadata)
        metadata.update(
            {
                "dimension": prepared.dimension,
                "summary_kind": "single_dimension_temporal",
                "stale_reason": reason.strip(),
                "stale_at": changed.isoformat(),
                "stale_due_to_incomplete_source_window": True,
            }
        )
        stale = Summary.model_validate(
            {
                **latest.model_dump(mode="python", round_trip=True),
                "revision": revision,
                "learned_at": changed,
                "recorded_at": changed,
                "source_world_revision": int(self.store.current_world_revision()),
                "summary_status": SummaryStatus.STALE,
                "coverage": {
                    **dict(latest.coverage),
                    "truncated": True,
                    "stale_reason": reason.strip(),
                },
                "metadata": metadata,
            }
        )

        dependencies: list[Dependency] = []
        for ref in stale.source_refs:
            dependencies.append(
                Dependency(
                    object_id="dep_" + _stable_id(
                        stale.object_id,
                        revision,
                        ref.object_id,
                        ref.revision,
                        "stale_source",
                    ),
                    subject_id=self.subject_id,
                    learned_at=changed,
                    recorded_at=changed,
                    created_by="dimension_summary:dependency",
                    dependent_ref=ObjectRef(
                        object_id=stale.object_id,
                        revision=revision,
                    ),
                    dependency_ref=ObjectRef(
                        object_id=ref.object_id,
                        revision=ref.revision,
                    ),
                    dependency_type="stale_summary_preserves_source",
                )
            )

        op_key = _stable_id(
            "stale",
            object_id,
            revision,
            int(self.store.current_world_revision()),
            reason.strip(),
        )
        result = self.store.commit(
            [stale, *dependencies],
            OperationRequest(
                operation_id=f"op_summary_stale_{op_key}",
                operation_name="summary.mark_stale",
                arguments={
                    "summary_id": object_id,
                    "revision": revision,
                    "dimension": prepared.dimension,
                    "granularity": prepared.granularity,
                },
                expected_world_revision=expected_world_revision,
                reason=reason.strip(),
                idempotency_key=f"summary-stale:{op_key}",
                source_class=SourceClass.MAINTENANCE,
                maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
            ),
        )
        self.index.catch_up()
        return SummaryCommit(
            object_id=object_id,
            revision=revision,
            world_revision=result.world_revision,
            reused_existing=result.idempotent_replay,
        )

    def commit(
        self,
        prepared: DimensionSummaryInput,
        *,
        content: str,
        generated_at: datetime,
    ) -> SummaryCommit:
        expected_world_revision = int(self.store.current_world_revision())
        # Capture the publication lease before reconciliation. If the Promise
        # ledger advanced since source preparation, recovery writes its current
        # Rapport projection and invalidates this lease; if it advances after the
        # guard, the concurrent write invalidates the same CAS.
        if self.source_snapshot_guard is not None:
            self.source_snapshot_guard()
        self._validate_dimension_lifecycle(prepared.dimension)
        self._validate_sources(prepared)
        text = content.strip()
        if not text:
            raise ValueError("summary content must be non-blank")
        generated = as_utc(generated_at, "generated_at")

        object_id = self._summary_id(
            prepared.dimension, prepared.granularity,
            prepared.window_start, prepared.window_end,
        )

        latest: dict[str, Any] | None
        try:
            latest = self.store.get_payload(object_id)
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
            latest = None

        if (latest is not None and latest.get("summary_status") == "current"
                and latest.get("status", "active") == "active"
                and int(latest.get("source_world_revision", -1)) == prepared.source_world_revision):
            if str(latest.get("content") or "") != text:
                raise ValueError(
                    "the same source world revision is already summarized with different content"
                )
            return SummaryCommit(
                object_id=object_id,
                revision=int(latest["revision"]),
                world_revision=int(self.store.current_world_revision()),
                reused_existing=True,
            )

        revision = 1 if latest is None else int(latest["revision"]) + 1
        precision = _PRECISION.get(prepared.granularity, TimePrecision.UNKNOWN)
        summary_time = TemporalExtent(
            start=prepared.window_start,
            end=prepared.window_end,
            precision=precision,
        )
        summary = Summary(
            object_id=object_id,
            subject_id=self.subject_id,
            revision=revision,
            occurred=summary_time,
            learned_at=generated,
            recorded_at=generated,
            source_refs=[
                SourceRef(object_id=item.object_id, revision=item.revision)
                for item in prepared.sources
            ],
            created_by="dimension_summary:model",
            summary_time=summary_time,
            granularity=prepared.granularity,
            content=text,
            source_world_revision=prepared.source_world_revision,
            coverage={
                "dimension": prepared.dimension,
                "source_count": len(prepared.sources),
                "truncated": prepared.truncated,
                "max_source_objects": prepared.max_source_objects,
                "admission_filtered": prepared.admission_filtered,
            },
            summary_status=SummaryStatus.CURRENT,
            metadata={
                "dimension": prepared.dimension,
                "summary_kind": "single_dimension_temporal",
                **(
                    {"ai_self_owner_id": self.ai_self_owner_id}
                    if self.subject_id == AI_SELF_SUBJECT_ID
                    or prepared.dimension in AI_SELF_OWNER_SCOPED_DIMENSIONS
                    else {}
                ),
            },
        )

        op_key = _stable_id(
            object_id,
            revision,
            prepared.source_world_revision,
        )
        operation = OperationRequest(
            operation_id=f"op_summary_{op_key}",
            operation_name="summary.commit_dimension",
            arguments={
                "dimension": prepared.dimension,
                "granularity": prepared.granularity,
                "source_world_revision": prepared.source_world_revision,
            },
            expected_world_revision=expected_world_revision,
            reason="commit model-generated single-dimension temporal summary",
            idempotency_key=f"summary:{op_key}",
            source_class=SourceClass.MAINTENANCE,
            maintenance_class=MaintenanceClass.SUMMARY_REBUILD,
        )
        dependencies: list[Dependency] = []
        for item in prepared.sources:
            dep_id = "dep_" + _stable_id(
                object_id,
                revision,
                item.object_id,
                item.revision,
            )
            dependencies.append(
                Dependency(
                    object_id=dep_id,
                    subject_id=self.subject_id,
                    learned_at=generated,
                    recorded_at=generated,
                    created_by="dimension_summary:dependency",
                    dependent_ref=ObjectRef(object_id=object_id, revision=revision),
                    dependency_ref=ObjectRef(
                        object_id=item.object_id,
                        revision=item.revision,
                    ),
                    dependency_type="summary_uses_source",
                )
            )

        result = self.store.commit([summary, *dependencies], operation)
        self.index.catch_up()
        return SummaryCommit(
            object_id=object_id,
            revision=revision,
            world_revision=result.world_revision,
            reused_existing=result.idempotent_replay,
        )
