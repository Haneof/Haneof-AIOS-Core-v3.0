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
from typing import Any, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.enums import ClaimType, ErrorCode, MaintenanceClass, ObjectType, SourceClass, SummaryStatus
from aios_core.contracts.models import (
    Claim,
    Dependency,
    DimensionCurvePoint,
    DimensionDefinition,
    EvidenceSet,
    Summary,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import TemporalExtent, TimePrecision, as_utc
from aios_core.query.search import MindSearchHit, WorldSearchIndex, derive_dimension
from aios_core.cleaning.admission import GarbageSourceAdmission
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
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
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
        self.source_subject_ids = tuple(dict.fromkeys((subject_id, *(source_subject_ids or ()))))
        self.max_source_objects = max_source_objects
        # This durable evidence-chain gate is mandatory at both prepare and
        # commit; a custom callback may narrow the admitted source set, never widen it.
        self._durable_source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=self.source_subject_ids,
        )
        self.source_admission = source_admission

    def _summary_id(self, dimension: str, granularity: str,
                    start: datetime, end: datetime) -> str:
        parts = (dimension, granularity, start.isoformat(), end.isoformat())
        scoped = "sum_" + _stable_id(self.subject_id, *parts)
        legacy = "sum_" + _stable_id(*parts)
        for candidate in (scoped, legacy):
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

    def _source_is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
    ) -> bool:
        if not self._durable_source_admission(object_id, object_type, payload):
            return False
        return (
            self.source_admission is None
            or bool(self.source_admission(object_id, object_type, payload))
        )

    def _curve_point_is_admissible(
        self,
        payload: dict[str, Any],
        *,
        expected_dimension: str,
    ) -> bool:
        """Validate dimension-curve provenance before it enters a summary."""
        try:
            point = DimensionCurvePoint.model_validate(payload)
            metadata = payload.get("metadata")
            if not isinstance(metadata, dict):
                return False
            if metadata.get("dimension") != expected_dimension:
                return False
            dimension_ref = point.dimension_ref
            if dimension_ref.revision is None:
                return False
            raw_dimension = self.store.get_payload(
                dimension_ref.object_id,
                revision=dimension_ref.revision,
            )
            dimension = DimensionDefinition.model_validate(raw_dimension)
            if (
                dimension.subject_id != point.subject_id
                or (dimension.metadata or {}).get("dimension_key") != expected_dimension
            ):
                return False

            if expected_dimension != "dim:ai_rapport_depth":
                return True

            evidence_ref = point.source_evidence_set_ref
            if evidence_ref is None or evidence_ref.revision is None:
                return False
            evidence = EvidenceSet.model_validate(
                self.store.get_payload(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                )
            )
            evidence_cutoff = as_utc(
                evidence.knowledge_window.knowledge_cutoff,
                "rapport_evidence.knowledge_cutoff",
            )
            evidence_world_revision = int(evidence.knowledge_window.world_revision)
            context_refs = {
                (ref.object_id, ref.revision)
                for ref in evidence.context_refs
                if ref.revision is not None
            }
            if (
                evidence.subject_id != point.subject_id
                or evidence.selection_method != "ai_self.promise_ledger.snapshot.v1"
                or evidence.stale
                or len(context_refs) != len(evidence.context_refs)
                or (dimension_ref.object_id, dimension_ref.revision) not in context_refs
                or evidence.occurred.start != point.point_time
                or evidence.learned_at != point.learned_at
                or metadata.get("rapport_evidence_set_id") != evidence.object_id
            ):
                return False

            # The dimension revision itself must have been visible at this
            # evidence cut, not merely exist in today's World.
            dimension_learned_at = as_utc(
                datetime.fromisoformat(
                    str(raw_dimension["learned_at"]).replace("Z", "+00:00")
                ),
                "rapport_dimension.learned_at",
            )
            dimension_revision_record = self.store.object_revision_record(
                dimension_ref.object_id,
                revision=dimension_ref.revision,
            )
            if (
                dimension_learned_at > evidence_cutoff
                or int(dimension_revision_record["world_revision"]) > evidence_world_revision
            ):
                return False

            member_refs = {
                (ref.object_id, ref.revision)
                for ref in evidence.member_refs
                if ref.revision is not None
            }
            if not member_refs or len(member_refs) != len(evidence.member_refs):
                return False
            statuses: dict[tuple[str, int], str] = {}
            for object_id, revision in member_refs:
                raw_claim = self.store.get_payload(object_id, revision=revision)
                claim = Claim.model_validate(raw_claim)
                if (
                    claim.subject_id != point.subject_id
                    or claim.claim_type is not ClaimType.PROMISE
                    or claim.metadata.get("dimension") != "dim:ai_promises_ledger"
                ):
                    return False
                claim_learned_at = as_utc(
                    datetime.fromisoformat(
                        str(raw_claim["learned_at"]).replace("Z", "+00:00")
                    ),
                    "rapport_promise.learned_at",
                )
                claim_revision_record = self.store.object_revision_record(
                    object_id,
                    revision=revision,
                )
                if (
                    claim_learned_at > evidence_cutoff
                    or int(claim_revision_record["world_revision"]) > evidence_world_revision
                ):
                    return False
                status = str(claim.metadata.get("promise_status") or "promised")
                if status not in {"promised", "fulfilled", "cancelled"}:
                    return False
                statuses[(object_id, revision)] = status

            support_pairs = [
                (ref.object_id, ref.revision)
                for ref in evidence.support_refs
            ]
            counter_pairs = [
                (ref.object_id, ref.revision)
                for ref in evidence.counter_refs
            ]
            support_refs = set(support_pairs)
            counter_refs = set(counter_pairs)
            if (
                len(support_refs) != len(support_pairs)
                or len(counter_refs) != len(counter_pairs)
            ):
                return False
            expected_support = {
                ref for ref, status in statuses.items() if status == "fulfilled"
            }
            expected_counter = {
                ref for ref, status in statuses.items() if status == "promised"
            }
            if (
                support_refs != expected_support
                or counter_refs != expected_counter
            ):
                return False

            active = len(expected_counter)
            fulfilled = len(expected_support)
            cancelled = sum(1 for status in statuses.values() if status == "cancelled")
            expected_score = max(0.1, min(1.0, 0.5 + fulfilled * 0.1 - active * 0.05))
            expected_rate = (
                fulfilled / (fulfilled + cancelled)
                if fulfilled + cancelled > 0
                else 1.0
            )
            expected_tier = (
                "深厚共生 (Comrade)"
                if expected_score >= 0.75
                else "亲和陪伴 (Old Friend)"
                if expected_score >= 0.45
                else "严谨克制 (Expert Advisor)"
            )
            return (
                abs(float(point.value) - expected_score) < 1e-9
                and metadata.get("active_promises") == active
                and metadata.get("fulfilled_promises") == fulfilled
                and abs(float(metadata.get("fulfilment_rate")) - expected_rate) < 1e-9
                and metadata.get("rapport_tier") == expected_tier
            )
        except (StoreError, TypeError, ValueError, KeyError, AttributeError):
            return False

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
            if (raw["subject_id"] not in self.source_subject_ids
                    or raw["revision"] != source.revision
                    or raw["object_type"] != source.object_type):
                raise ValueError("summary source must be current, typed and within scope")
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
    ) -> DimensionSummaryInput:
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
                ):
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
                        payload.get("summary_status") != SummaryStatus.CURRENT
                        or payload.get("status", "active") != "active"
                        or derive_dimension(payload, ObjectType.SUMMARY.value) != dimension
                    ):
                        continue
                    source_granularity = str(payload.get("granularity") or "")
                    source_rank = _SUMMARY_SCALE_RANK.get(source_granularity)
                    if source_rank is None or source_rank >= target_rank:
                        continue
                    extent = payload.get("summary_time")
                    if not isinstance(extent, dict):
                        continue
                    raw_start, raw_end = extent.get("start"), extent.get("end")
                    if not isinstance(raw_start, str) or not isinstance(raw_end, str):
                        continue
                    try:
                        summary_start = as_utc(
                            datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
                            "summary_time.start",
                        )
                        summary_end = as_utc(
                            datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
                            "summary_time.end",
                        )
                    except ValueError:
                        continue
                    if summary_start < start or summary_end > end:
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
