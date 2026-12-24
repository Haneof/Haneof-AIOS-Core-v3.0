"""Deterministic scheduling for model-generated summaries across every dimension.

The scheduler owns time windows, dimension discovery, source selection, idempotent
skip logic and budgets. It never writes semantic summary text itself. A supplied
model handler receives a DimensionSummaryInput and returns descriptive content.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Callable, Mapping, Sequence

from aios_core.contracts.enums import ObjectType
from aios_core.contracts.time import as_utc
from aios_core.query.search import derive_dimension, WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.contracts.refs import ObjectRef
from aios_core.ai_world import AI_SELF_SUBJECT_ID

from .cognitive_derivation import CognitiveDerivationReconcileResult, CognitiveDerivationScheduler
from .daily_digest import DIGEST_DIMENSION, DailyDigestService
from .dimension_summary import DimensionSummaryInput, DimensionSummaryService, SummaryCommit

UTC = timezone.utc


class SummaryScale(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    HALF_YEAR = "half_year"
    YEAR = "year"
    MULTI_YEAR_3Y = "multi_year_3y"
    MULTI_YEAR_5Y = "multi_year_5y"
    DECADE = "decade"


SCALE_LADDER: tuple[SummaryScale, ...] = (
    SummaryScale.DAY,
    SummaryScale.WEEK,
    SummaryScale.MONTH,
    SummaryScale.QUARTER,
    SummaryScale.HALF_YEAR,
    SummaryScale.YEAR,
    SummaryScale.MULTI_YEAR_3Y,
    SummaryScale.MULTI_YEAR_5Y,
    SummaryScale.DECADE,
)


@dataclass(frozen=True, slots=True)
class ScheduledSummaryJob:
    dimension: str
    scale: SummaryScale
    window_start: datetime
    window_end: datetime
    source_count: int


@dataclass(frozen=True, slots=True)
class FailedSummaryJob:
    """A job whose model handler failed — recorded, never silently dropped."""

    job: ScheduledSummaryJob
    error: str


@dataclass(frozen=True, slots=True)
class SummaryScheduleResult:
    attempted_jobs: tuple[ScheduledSummaryJob, ...]
    commits: tuple[SummaryCommit, ...]
    skipped_unchanged: tuple[ScheduledSummaryJob, ...]
    skipped_empty: tuple[ScheduledSummaryJob, ...]
    truncated: bool
    failed: tuple[FailedSummaryJob, ...] = ()


def window_bounds(moment: datetime, scale: SummaryScale) -> tuple[datetime, datetime]:
    dt = as_utc(moment, "moment")
    if scale is SummaryScale.DAY:
        start = datetime(dt.year, dt.month, dt.day, tzinfo=UTC)
        return start, start + timedelta(days=1) - timedelta(microseconds=1)
    if scale is SummaryScale.WEEK:
        day = datetime(dt.year, dt.month, dt.day, tzinfo=UTC)
        start = day - timedelta(days=dt.isoweekday() - 1)
        return start, start + timedelta(days=7) - timedelta(microseconds=1)
    if scale is SummaryScale.MONTH:
        start = datetime(dt.year, dt.month, 1, tzinfo=UTC)
        month = dt.month % 12 + 1
        year = dt.year + (dt.month // 12)
        return start, datetime(year, month, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.QUARTER:
        month = ((dt.month - 1) // 3) * 3 + 1
        start = datetime(dt.year, month, 1, tzinfo=UTC)
        end_month = month + 3
        year = dt.year + (end_month - 1) // 12
        normalized = (end_month - 1) % 12 + 1
        return start, datetime(year, normalized, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.HALF_YEAR:
        month = 1 if dt.month <= 6 else 7
        start = datetime(dt.year, month, 1, tzinfo=UTC)
        end_month = month + 6
        year = dt.year + (end_month - 1) // 12
        normalized = (end_month - 1) % 12 + 1
        return start, datetime(year, normalized, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.YEAR:
        start = datetime(dt.year, 1, 1, tzinfo=UTC)
        return start, datetime(dt.year + 1, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.MULTI_YEAR_3Y:
        start_year = (dt.year // 3) * 3
        start = datetime(start_year, 1, 1, tzinfo=UTC)
        return start, datetime(start_year + 3, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.MULTI_YEAR_5Y:
        start_year = (dt.year // 5) * 5
        start = datetime(start_year, 1, 1, tzinfo=UTC)
        return start, datetime(start_year + 5, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
    if scale is SummaryScale.DECADE:
        start_year = (dt.year // 10) * 10
        start = datetime(start_year, 1, 1, tzinfo=UTC)
        return start, datetime(start_year + 10, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
    raise ValueError(f"unsupported summary scale: {scale}")


def previous_closed_window(now: datetime, scale: SummaryScale) -> tuple[datetime, datetime]:
    current_start, _ = window_bounds(now, scale)
    return window_bounds(current_start - timedelta(microseconds=1), scale)


class MultiScaleSummaryScheduler:
    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex,
        summary_handler: Callable[[DimensionSummaryInput], str],
        subject_id: str = "user_1",
        max_source_objects: int = 500,
        source_subject_ids: Sequence[str] | None = None,
        cognitive_derivation_scheduler: CognitiveDerivationScheduler | None = None,
        source_admission: Callable[[str, str, dict], bool] | None = None,
        dimension_source_caps: Mapping[str, int] | None = None,
        enable_daily_digest: bool = False,
        ai_self_owner_id: str | None = None,
        source_snapshot_guard: Callable[[], object] | None = None,
    ) -> None:
        """Schedule single-dimension summaries and retire legacy cross-dimension digests.

        ``enable_daily_digest`` remains as a compatibility argument, but enabling
        it is rejected: cross-dimension memory is now a transient ALL_DIMENSIONS
        projection, never a persisted Summary.
        """
        self.store = store
        self.index = index
        self.summary_handler = summary_handler
        self.subject_id = subject_id
        self.ai_self_owner_id = str(ai_self_owner_id or subject_id).strip()
        if not self.ai_self_owner_id:
            raise ValueError("ai_self_owner_id must not be blank")
        self.source_subject_ids = tuple(dict.fromkeys((subject_id, *(source_subject_ids or ()))))
        self.dimension_source_caps = dict(dimension_source_caps or {})
        self.source_snapshot_guard = source_snapshot_guard
        if enable_daily_digest:
            raise ValueError(
                "cross-dimension daily digest is retired; use the read-only ALL_DIMENSIONS projection"
            )
        self.enable_daily_digest = False
        self.service = DimensionSummaryService(
            store=store,
            index=index,
            subject_id=subject_id,
            max_source_objects=max_source_objects,
            source_subject_ids=(subject_id,),
            admission_subject_ids=self.source_subject_ids,
            source_admission=source_admission,
            ai_self_owner_id=self.ai_self_owner_id,
            source_snapshot_guard=self.source_snapshot_guard,
        )
        self._summary_services: dict[str, DimensionSummaryService] = {
            subject_id: self.service
        }
        self._summary_source_admission = source_admission
        self._max_source_objects = max_source_objects
        self.digest_service = DailyDigestService(
            store=store,
            index=index,
            subject_id=subject_id,
            source_subject_ids=self.source_subject_ids,
            source_admission=source_admission,
        )
        self._digest_services: dict[str, DailyDigestService] = {
            subject_id: self.digest_service
        }
        self.cognitive_derivation_scheduler = (
            cognitive_derivation_scheduler
            or CognitiveDerivationScheduler(
                store=store,
                index=index,
                subject_id=subject_id,
                allowed_subject_ids=self.source_subject_ids,
            )
        )
        self._cognitive_derivation_schedulers: dict[
            str, CognitiveDerivationScheduler
        ] = {subject_id: self.cognitive_derivation_scheduler}
        # Restart reconciliation must cover every summary owner, including
        # AI-self Worlds, not only the default user subject.
        for owner in self.source_subject_ids:
            if owner == subject_id:
                continue
            self._cognitive_derivation_schedulers[owner] = CognitiveDerivationScheduler(
                store=store,
                index=index,
                subject_id=owner,
                allowed_subject_ids=(owner,),
            )

    def _digest_service_for_owner(self, owner: str) -> DailyDigestService:
        service = self._digest_services.get(owner)
        if service is None:
            service = DailyDigestService(
                store=self.store,
                index=self.index,
                subject_id=owner,
                source_subject_ids=(owner,),
                source_admission=self._summary_source_admission,
            )
            self._digest_services[owner] = service
        return service

    def _retire_legacy_daily_digests(
        self,
        *,
        changed_at: datetime,
    ) -> tuple[SummaryCommit, ...]:
        """Retire every latest legacy Digest across all World owners, idempotently."""
        retired: list[SummaryCommit] = []
        for payload in self.store.list_payloads(object_type=ObjectType.SUMMARY):
            metadata = payload.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("dimension") != DIGEST_DIMENSION:
                continue
            summary_status = str(payload.get("summary_status") or "").strip().lower()
            if summary_status not in {"current", "stale"}:
                continue
            owner = str(payload.get("subject_id") or "").strip()
            extent = payload.get("summary_time")
            raw_start = extent.get("start") if isinstance(extent, dict) else None
            raw_end = extent.get("end") if isinstance(extent, dict) else None
            if not owner or str(payload.get("granularity") or "") != "day":
                if summary_status == "current":
                    raise ValueError(
                        f"cannot safely retire malformed current daily digest {payload.get('object_id')!r}"
                    )
                continue
            if not isinstance(raw_start, str) or not isinstance(raw_end, str):
                if summary_status == "current":
                    raise ValueError(
                        f"daily digest {payload.get('object_id')!r} has no parseable summary_time"
                    )
                continue
            try:
                window_start = as_utc(
                    datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
                    "daily_digest.summary_time.start",
                )
                window_end = as_utc(
                    datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
                    "daily_digest.summary_time.end",
                )
            except (TypeError, ValueError) as exc:
                if summary_status == "current":
                    raise ValueError(
                        f"daily digest {payload.get('object_id')!r} has an invalid summary_time"
                    ) from exc
                continue

            prepared = DimensionSummaryInput(
                subject_id=owner,
                dimension=DIGEST_DIMENSION,
                granularity="day",
                window_start=window_start,
                window_end=window_end,
                source_world_revision=int(self.store.current_world_revision()),
                sources=(),
                truncated=False,
                max_source_objects=max(1, self._max_source_objects),
            )
            result = self._digest_service_for_owner(owner).mark_stale_if_present(
                prepared,
                changed_at=changed_at,
                reason=(
                    "cross-dimension daily digest retired; use the read-only "
                    "ALL_DIMENSIONS projection"
                ),
            )
            if result is None or result.object_id != str(payload.get("object_id") or ""):
                raise RuntimeError(
                    f"legacy daily digest {payload.get('object_id')!r} could not be retired"
                )
            if not result.reused_existing:
                retired.append(
                    SummaryCommit(
                        object_id=result.object_id,
                        revision=result.revision,
                        world_revision=result.world_revision,
                        reused_existing=False,
                    )
                )
        return tuple(retired)

    def _derivation_scheduler_for_owner(
        self,
        owner: str,
    ) -> CognitiveDerivationScheduler:
        scheduler = self._cognitive_derivation_schedulers.get(owner)
        if scheduler is None:
            scheduler = CognitiveDerivationScheduler(
                store=self.store,
                index=self.index,
                subject_id=owner,
                allowed_subject_ids=(owner,),
            )
            self._cognitive_derivation_schedulers[owner] = scheduler
        return scheduler

    def reconcile_cognitive_derivation(self) -> CognitiveDerivationReconcileResult:
        """Re-ensure durable C14 opportunities independently for each owner."""

        results = [
            scheduler.reconcile()
            for _owner, scheduler in sorted(self._cognitive_derivation_schedulers.items())
        ]
        return CognitiveDerivationReconcileResult(
            examined=sum(result.examined for result in results),
            scheduled=tuple(
                receipt
                for result in results
                for receipt in result.scheduled
            ),
        )

    def _source_payloads(self) -> list[dict]:
        return [payload for subject in self.source_subject_ids
                for payload in self.store.list_payloads(subject_id=subject)]

    def active_dimensions(self) -> tuple[str, ...]:
        payloads = self._source_payloads()
        terminal = {"merged", "split", "rejected", "archived"}
        operational = {"trial", "active", "low_activity"}
        terminal_owners: set[tuple[str, str]] = set()
        not_ready_owners: set[tuple[str, str]] = set()
        dimensions: set[str] = set()

        for payload in payloads:
            if str(payload.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value:
                continue
            metadata = payload.get("metadata")
            key = metadata.get("dimension_key") if isinstance(metadata, dict) else None
            if not isinstance(key, str) or not key.strip():
                continue
            owner = str(payload.get("subject_id") or "")
            if not owner:
                continue
            identity = (owner, key.strip())
            lifecycle = str(payload.get("lifecycle") or "").strip().lower()
            if lifecycle in terminal:
                terminal_owners.add(identity)
            elif lifecycle in operational:
                dimensions.add(key.strip())
            else:
                # Candidate/REVISED/REACTIVATED/DORMANT are not currently
                # maintained dimensions. Raw facts wait for an explicit Trial or
                # Active transition before the summary ladder resumes.
                not_ready_owners.add(identity)

        for payload in payloads:
            object_type = str(payload.get("object_type") or "")
            if object_type == ObjectType.DIMENSION_DEFINITION.value:
                continue
            dimension = derive_dimension(payload, object_type)
            owner = str(payload.get("subject_id") or "")
            if (
                dimension
                and dimension != "dim_unclassified"
                and dimension != DIGEST_DIMENSION
                and (owner, dimension) not in terminal_owners
                and (owner, dimension) not in not_ready_owners
            ):
                dimensions.add(dimension)
        return tuple(sorted(dimensions))

    @staticmethod
    def _payload_time(payload: dict) -> datetime | None:
        occurred = payload.get("occurred")
        if isinstance(occurred, dict):
            raw = occurred.get("start")
            if isinstance(raw, str):
                try:
                    return as_utc(
                        datetime.fromisoformat(raw.replace("Z", "+00:00")),
                        "occurred.start",
                    )
                except ValueError:
                    pass
        raw = payload.get("recorded_at")
        if isinstance(raw, str):
            try:
                return as_utc(
                    datetime.fromisoformat(raw.replace("Z", "+00:00")),
                    "recorded_at",
                )
            except ValueError:
                pass
        return None

    def _candidate_windows(
        self,
        *,
        now: datetime,
        scale: SummaryScale,
        dimension: str,
        subject_id: str | None = None,
    ) -> tuple[tuple[datetime, datetime], ...]:
        current_start, _ = window_bounds(now, scale)
        windows: set[tuple[datetime, datetime]] = set()
        for payload in self._source_payloads():
            if subject_id is not None and payload.get("subject_id") != subject_id:
                continue
            object_type = str(payload.get("object_type") or "")
            if derive_dimension(payload, object_type) != dimension:
                continue
            at = self._payload_time(payload)
            if at is None:
                continue
            start, end = window_bounds(at, scale)
            if end < current_start:
                windows.add((start, end))
        return tuple(sorted(windows, key=lambda item: item[0]))

    @staticmethod
    def _source_identity(prepared: DimensionSummaryInput) -> tuple[tuple[str, int], ...]:
        return tuple((item.object_id, item.revision) for item in prepared.sources)

    def _matching_current_summary(self, prepared: DimensionSummaryInput) -> dict | None:
        # Summary ownership follows the prepared source subject, never the
        # scheduler's default user subject when a job is AI-self scoped.
        for payload in self.store.list_payloads(
            object_type=ObjectType.SUMMARY,
            subject_id=prepared.subject_id,
        ):
            metadata = payload.get("metadata")
            if not isinstance(metadata, dict) or metadata.get("dimension") != prepared.dimension:
                continue
            if (
                prepared.subject_id == AI_SELF_SUBJECT_ID
                and str(metadata.get("ai_self_owner_id") or "user_1")
                != self.ai_self_owner_id
            ):
                continue
            if str(payload.get("granularity") or "") != prepared.granularity:
                continue
            extent = payload.get("summary_time")
            if not isinstance(extent, dict):
                continue
            raw_start = extent.get("start")
            raw_end = extent.get("end")
            if not isinstance(raw_start, str) or not isinstance(raw_end, str):
                continue
            try:
                stored_start = as_utc(
                    datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
                    "summary_time.start",
                )
                stored_end = as_utc(
                    datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
                    "summary_time.end",
                )
            except ValueError:
                continue
            if stored_start != prepared.window_start:
                continue
            if stored_end != prepared.window_end:
                continue
            return payload
        return None

    def _dimension_owners(self, dimension: str) -> tuple[str, ...]:
        """Resolve operational owners without merging same-key data across Worlds."""
        owners: set[str] = set()
        operational = {"trial", "active", "low_activity"}
        blocked_owners: set[str] = set()
        has_registered_definition = False
        payloads = self._source_payloads()

        for payload in payloads:
            if str(payload.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value:
                continue
            metadata = payload.get("metadata")
            key = metadata.get("dimension_key") if isinstance(metadata, dict) else None
            if key != dimension:
                continue
            has_registered_definition = True
            owner = str(payload.get("subject_id") or "")
            if not owner:
                continue
            lifecycle = str(payload.get("lifecycle") or "").strip().lower()
            if lifecycle in operational:
                owners.add(owner)
            else:
                # Candidate/REVISED are not yet operating; DORMANT and all
                # terminal/transitional states must not receive scheduled summaries.
                blocked_owners.add(owner)

        # Include source-only legacy owners too, unless a registered definition for
        # that owner explicitly says the axis is not operational. This preserves
        # built-in dimensions and old data without allowing explicit dimensions=
        # arguments to bypass a dynamic definition's lifecycle.
        for payload in payloads:
            object_type = str(payload.get("object_type") or "")
            if derive_dimension(payload, object_type) != dimension:
                continue
            owner = str(payload.get("subject_id") or "")
            if owner and owner not in blocked_owners:
                owners.add(owner)

        if owners:
            return tuple(sorted(owners))
        # An explicitly registered but non-operational dimension must not fall back
        # to the scheduler's default owner; that would defeat the lifecycle gate.
        if has_registered_definition:
            return ()
        return (self.subject_id,)
    def _service_for_owner(self, owner: str) -> DimensionSummaryService:
        service = self._summary_services.get(owner)
        if service is None:
            service = DimensionSummaryService(
                store=self.store,
                index=self.index,
                subject_id=owner,
                max_source_objects=self._max_source_objects,
                source_subject_ids=(owner,),
                admission_subject_ids=self.source_subject_ids,
                source_admission=self._summary_source_admission,
                ai_self_owner_id=self.ai_self_owner_id,
                source_snapshot_guard=self.source_snapshot_guard,
            )
            self._summary_services[owner] = service
        return service

    def _unchanged(self, prepared: DimensionSummaryInput) -> bool:
        latest = self._matching_current_summary(prepared)
        if (latest is None or latest.get("summary_status") != "current"
                or latest.get("status", "active") != "active"):
            return False
        existing = tuple(
            (str(item.get("object_id")), int(item.get("revision") or 0))
            for item in (latest.get("source_refs") or [])
        )
        return existing == self._source_identity(prepared)

    def _prepare_with_snapshot_guard(
        self,
        service: DimensionSummaryService,
        **kwargs,
    ) -> tuple[DimensionSummaryInput, object | None]:
        """Select sources only across a stable owner-local AI-self ledger token."""
        for _attempt in range(3):
            before = (
                self.source_snapshot_guard()
                if self.source_snapshot_guard is not None
                else None
            )
            prepared = service.prepare(**kwargs)
            after = (
                self.source_snapshot_guard()
                if self.source_snapshot_guard is not None
                else before
            )
            if before == after:
                return prepared, after
        raise RuntimeError(
            "AI-self Promise ledger kept changing during Summary source selection"
        )

    def _unchanged_with_snapshot_guard(
        self,
        service: DimensionSummaryService,
        prepared: DimensionSummaryInput,
        source_snapshot_fingerprint: object | None,
        **prepare_kwargs,
    ) -> tuple[bool, DimensionSummaryInput, object | None]:
        """Skip only when the source identity and its guarded ledger token agree.

        The post-comparison token read closes the race where a peer Promise write
        lands after prepare() but while _unchanged() reads the current Summary.
        A changed token forces a fresh source selection before the skip decision.
        """
        for _attempt in range(3):
            if not self._unchanged(prepared):
                return False, prepared, source_snapshot_fingerprint
            current_fingerprint = (
                self.source_snapshot_guard()
                if self.source_snapshot_guard is not None
                else source_snapshot_fingerprint
            )
            if current_fingerprint == source_snapshot_fingerprint:
                return True, prepared, source_snapshot_fingerprint
            prepared, source_snapshot_fingerprint = (
                self._prepare_with_snapshot_guard(service, **prepare_kwargs)
            )
        raise RuntimeError(
            "AI-self Promise ledger kept changing during unchanged Summary check"
        )

    def run_due(
        self,
        *,
        now: datetime,
        scales: Sequence[SummaryScale] = SCALE_LADDER,
        max_jobs: int = 64,
        dimensions: Sequence[str] | None = None,
    ) -> SummaryScheduleResult:
        """Drain all closed windows that actually contain world material.

        Unlike a single previous-window tick, this derives candidate windows from the
        durable world. Process downtime therefore cannot permanently skip old windows,
        and late-arriving facts automatically reopen their historical window because
        the prepared source identity changes.
        """

        if max_jobs < 1:
            raise ValueError("max_jobs must be >= 1")
        current = as_utc(now, "now")
        jobs: list[ScheduledSummaryJob] = []
        # Migration precedes C14 reconciliation so a legacy digest cannot trigger
        # a fresh cognitive derivation while it is being retired.
        commits: list[SummaryCommit] = list(
            self._retire_legacy_daily_digests(changed_at=current)
        )
        dims = tuple(dict.fromkeys(
            str(item).strip()
            for item in (dimensions or self.active_dimensions())
            if str(item).strip()
        ))
        skipped_unchanged: list[ScheduledSummaryJob] = []
        skipped_empty: list[ScheduledSummaryJob] = []
        failed: list[FailedSummaryJob] = []
        truncated = False
        semantic_jobs = 0

        # Close the commit -> crash -> missing-Wake gap before doing new work.
        self.reconcile_cognitive_derivation()

        # Prepare every owner's eligible work before consuming the shared budget.
        # Execution then advances one candidate per owner per round, preventing a
        # lexically earlier owner's backlog from monopolizing every scheduler tick.
        pending_by_owner: dict[
            str,
            list[tuple[
                DimensionSummaryService,
                DimensionSummaryInput,
                ScheduledSummaryJob,
                object | None,
            ]],
        ] = {}

        for scale_value in scales:
            scale = SummaryScale(scale_value)
            for dimension in dims:
                for owner in self._dimension_owners(dimension):
                    service = self._service_for_owner(owner)
                    for start, end in self._candidate_windows(
                        now=current,
                        scale=scale,
                        dimension=dimension,
                        subject_id=owner,
                    ):
                        prepared, source_snapshot_fingerprint = (
                            self._prepare_with_snapshot_guard(
                                service,
                                dimension=dimension,
                                granularity=scale.value,
                                window_start=start,
                                window_end=end,
                                include_summary_sources=(scale is not SummaryScale.DAY),
                                max_source_objects=self.dimension_source_caps.get(dimension),
                            )
                        )
                        unchanged = False
                        if prepared.sources and not prepared.truncated:
                            unchanged, prepared, source_snapshot_fingerprint = (
                                self._unchanged_with_snapshot_guard(
                                    service,
                                    prepared,
                                    source_snapshot_fingerprint,
                                    dimension=dimension,
                                    granularity=scale.value,
                                    window_start=start,
                                    window_end=end,
                                    include_summary_sources=(scale is not SummaryScale.DAY),
                                    max_source_objects=self.dimension_source_caps.get(dimension),
                                )
                            )
                        job = ScheduledSummaryJob(
                            dimension=dimension,
                            scale=scale,
                            window_start=start,
                            window_end=end,
                            source_count=len(prepared.sources),
                        )
                        jobs.append(job)

                        if not prepared.sources:
                            service.mark_stale_if_present(
                                prepared,
                                changed_at=current,
                                reason="summary source window has no current admissible sources",
                            )
                            skipped_empty.append(job)
                            continue
                        if prepared.truncated:
                            service.mark_stale_if_present(
                                prepared,
                                changed_at=current,
                                reason="summary source window exceeds completeness cap",
                            )
                            truncated = True
                            continue
                        if unchanged:
                            skipped_unchanged.append(job)
                            continue
                        service.mark_stale_if_present(
                            prepared,
                            changed_at=current,
                            reason="summary source window changed; rebuilding from current sources",
                        )
                        pending_by_owner.setdefault(owner, []).append(
                            (service, prepared, job, source_snapshot_fingerprint)
                        )

        owner_order = tuple(sorted(pending_by_owner))
        while owner_order and any(pending_by_owner.values()):
            for owner in owner_order:
                owner_queue = pending_by_owner[owner]
                if not owner_queue:
                    continue
                if semantic_jobs >= max_jobs:
                    truncated = True
                    break

                service, prepared, job, prepared_snapshot_fingerprint = owner_queue.pop(0)
                try:
                    current_fingerprint = (
                        self.source_snapshot_guard()
                        if self.source_snapshot_guard is not None
                        else prepared_snapshot_fingerprint
                    )
                    if current_fingerprint != prepared_snapshot_fingerprint:
                        prepared, prepared_snapshot_fingerprint = (
                            self._prepare_with_snapshot_guard(
                                service,
                                dimension=job.dimension,
                                granularity=job.scale.value,
                                window_start=job.window_start,
                                window_end=job.window_end,
                                include_summary_sources=(job.scale is not SummaryScale.DAY),
                                max_source_objects=self.dimension_source_caps.get(job.dimension),
                            )
                        )
                        job = ScheduledSummaryJob(
                            dimension=job.dimension,
                            scale=job.scale,
                            window_start=job.window_start,
                            window_end=job.window_end,
                            source_count=len(prepared.sources),
                        )
                    if not prepared.sources:
                        service.mark_stale_if_present(
                            prepared,
                            changed_at=current,
                            reason="summary source window has no current admissible sources",
                        )
                        skipped_empty.append(job)
                        continue
                    if prepared.truncated:
                        service.mark_stale_if_present(
                            prepared,
                            changed_at=current,
                            reason="summary source window exceeds completeness cap",
                        )
                        truncated = True
                        continue
                    unchanged, prepared, prepared_snapshot_fingerprint = (
                        self._unchanged_with_snapshot_guard(
                            service,
                            prepared,
                            prepared_snapshot_fingerprint,
                            dimension=job.dimension,
                            granularity=job.scale.value,
                            window_start=job.window_start,
                            window_end=job.window_end,
                            include_summary_sources=(job.scale is not SummaryScale.DAY),
                            max_source_objects=self.dimension_source_caps.get(job.dimension),
                        )
                    )
                    job = ScheduledSummaryJob(
                        dimension=job.dimension,
                        scale=job.scale,
                        window_start=job.window_start,
                        window_end=job.window_end,
                        source_count=len(prepared.sources),
                    )
                    if not prepared.sources:
                        service.mark_stale_if_present(
                            prepared,
                            changed_at=current,
                            reason="summary source window has no current admissible sources",
                        )
                        skipped_empty.append(job)
                        continue
                    if prepared.truncated:
                        service.mark_stale_if_present(
                            prepared,
                            changed_at=current,
                            reason="summary source window exceeds completeness cap",
                        )
                        truncated = True
                        continue
                    if unchanged:
                        skipped_unchanged.append(job)
                        continue
                    content = self.summary_handler(prepared)
                except Exception as exc:  # noqa: BLE001
                    failed.append(
                        FailedSummaryJob(job=job, error=f"{type(exc).__name__}: {exc}")
                    )
                    continue
                if not isinstance(content, str) or not content.strip():
                    failed.append(
                        FailedSummaryJob(job=job, error="handler returned blank text")
                    )
                    continue
                try:
                    committed = service.commit(
                        prepared,
                        content=content,
                        generated_at=current,
                    )
                except Exception as exc:  # noqa: BLE001
                    failed.append(
                        FailedSummaryJob(job=job, error=f"{type(exc).__name__}: {exc}")
                    )
                    continue
                commits.append(committed)
                self._derivation_scheduler_for_owner(owner).ensure(
                    ObjectRef(
                        object_id=committed.object_id,
                        revision=committed.revision,
                    )
                )
                semantic_jobs += 1
            if semantic_jobs >= max_jobs:
                if any(pending_by_owner.values()):
                    truncated = True
                break

        return SummaryScheduleResult(
            attempted_jobs=tuple(jobs),
            commits=tuple(commits),
            skipped_unchanged=tuple(skipped_unchanged),
            skipped_empty=tuple(skipped_empty),
            truncated=truncated,
            failed=tuple(failed),
        )
