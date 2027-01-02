"""AISelfMindTracker: AI Self Mind Dimensions, Double-Entry Promises Ledger, and Symbiotic Rapport.

Fulfills Problem 3 & Arbitration Item 4:
- Establishes AI's own first-class subjectivity (subject_id="ai_agent_self").
- Implements Double-Entry Promise Ledger (复式记账承诺账本):
  * Debit (借方负债): AI records commitments/promises made to user (ClaimType.PROMISE)
  * Credit Red-line Offset (贷方红字冲销): When fulfilled or cancelled, appends a credit offset revision
  * Eliminates hollow promises / unfulfilled commitments
- Symbiotic Rapport Assessment: Evaluates interaction longevity, promise fulfilment rate,
  and adjusts the 3-tier symbiotic posture (COMRADE, OLD_FRIEND, EXPERT_ADVISOR) without
  preachy or sycophantic behavior.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from typing import Any, Sequence

from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import (
    ClaimType,
    DimensionLifecycle,
    ErrorCode,
    KnowledgeState,
    MaintenanceClass,
    ObjectType,
    SourceClass,
)
from aios_core.contracts.ids import new_object_id
from aios_core.contracts.models import (
    Claim,
    DimensionDefinition,
    EvidenceSet,
    ObjectRef,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import SourceRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, as_utc
from aios_core.curves.dimension_curve import DimensionCurvePointReceipt, DimensionCurveTracker
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


class PromiseStatus(StrEnum):
    PROMISED = "promised"      # Debit liability: promise made
    FULFILLED = "fulfilled"    # Credit offset: fulfilled as promised
    CANCELLED = "cancelled"    # Credit offset: user or situation cancelled
    EXPIRED = "expired"        # Overdue liability


class SymbioticPosture(StrEnum):
    COMRADE = "comrade"                # 平等战友：干练、坦诚、共担风险
    OLD_FRIEND = "old_friend"          # 倾听老友：温和、包容、陪伴支持
    EXPERT_ADVISOR = "expert_advisor"  # 专家顾问：严谨、理性、数据佐证


@dataclass(frozen=True, slots=True)
class PromiseReceipt:
    promise_id: str
    revision: int
    status: PromiseStatus
    description: str
    world_revision: int


@dataclass(frozen=True, slots=True)
class PromiseEntry:
    promise_id: str
    revision: int
    description: str
    committed_at: datetime
    due_time: datetime | None
    status: PromiseStatus
    fulfilment_note: str | None
    red_line_offset_receipt: str | None
    state_changed_at: datetime
    state_known_at: datetime


@dataclass(frozen=True, slots=True)
class RapportAssessment:
    subject_id: str
    rapport_score: float
    rapport_tier: str
    active_promises_count: int
    fulfilled_promises_count: int
    fulfilment_rate: float
    current_posture: SymbioticPosture
    summary: str


class AISelfMindTracker:
    """Manages AI self subjectivity, promises ledger (double-entry accounting), and rapport."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        ai_subject_id: str = "ai_agent_self",
        user_subject_id: str = "user_1",
    ) -> None:
        self.store = store
        self.ai_subject_id = ai_subject_id
        self.user_subject_id = user_subject_id
        self.source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=(ai_subject_id, user_subject_id),
            summary_subject_ids=(ai_subject_id, user_subject_id),
        )
        self.dimension_curves = DimensionCurveTracker(
            store=store,
            subject_id=ai_subject_id,
            admission_subject_ids=(ai_subject_id, user_subject_id),
            ai_self_owner_id=user_subject_id,
        )
        # A durable Promise revision and its Rapport projection are separate
        # commits. Keep same-process retries able to repair the projection if
        # the second commit is interrupted; startup reconciliation remains the
        # crash-recovery path.
        self._rapport_snapshot_reconciliation_pending = False
        # Track the owner-local Promise ledger observed by this tracker. Another
        # long-lived runtime may commit a Promise revision in the same World while
        # this instance's in-memory pending flag remains false.
        self._rapport_snapshot_reconciled_fingerprint: tuple[tuple[str, int], ...] | None = None
        # AI-Self dimensions are part of the resident model's baseline WORLD MAP,
        # not a side effect that should wait for the first promise write.
        # This also repairs pre-existing worlds as soon as the tracker is attached.
        self._ensure_ai_dimensions()
        self._reconcile_latest_rapport_snapshot()

    def _ensure_ai_dimensions(self) -> None:
        """Ensure standard AI self cognitive dimensions exist in the store."""
        # Discover each seed independently. A partially bootstrapped World must
        # repair whichever axis is missing; checking only the promises ledger can
        # leave the rapport axis absent indefinitely.
        existing_ids = {
            str(payload.get("object_id") or "")
            for payload in self.store.iter_latest_payloads(
                object_type=ObjectType.DIMENSION_DEFINITION,
                subject_id=self.ai_subject_id,
            )
        }
        now = datetime.now(timezone.utc)
        definitions: list[DimensionDefinition] = []
        if "dim:ai_promises_ledger" not in existing_ids:
            definitions.append(
                DimensionDefinition(
                    object_id="dim:ai_promises_ledger",
                    subject_id=self.ai_subject_id,
                    occurred=TemporalExtent.point(now),
                    learned_at=now,
                    recorded_at=now,
                    created_by="system",
                    name="AI承诺负债与兑现账本",
                    description="复式记账法记录AI向用户做出的承诺与红字冲销记录",
                    data_shape="text",
                    lifecycle=DimensionLifecycle.ACTIVE,
                    metadata={"dimension_key": "dim:ai_promises_ledger"},
                )
            )
        if "dim:ai_rapport_depth" not in existing_ids:
            definitions.append(
                DimensionDefinition(
                    object_id="dim:ai_rapport_depth",
                    subject_id=self.ai_subject_id,
                    occurred=TemporalExtent.point(now),
                    learned_at=now,
                    recorded_at=now,
                    created_by="system",
                    name="共生羁绊深度与默契历程",
                    description="AI与用户的互信、履约率与共生默契度量",
                    data_shape="scalar",
                    lifecycle=DimensionLifecycle.ACTIVE,
                    metadata={"dimension_key": "dim:ai_rapport_depth"},
                )
            )
        if definitions:
            missing_ids = tuple(sorted(item.object_id for item in definitions))
            expected_revision = self.store.current_world_revision()
            try:
                self.store.commit(
                    definitions,
                    OperationRequest(
                        operation_name="ai_self.bootstrap_dimensions",
                        arguments={"missing_dimensions": list(missing_ids)},
                        expected_world_revision=expected_revision,
                        reason="Bootstrap missing AI self mind dimensions",
                        idempotency_key=(
                            f"bootstrap_ai_self_dims:{','.join(missing_ids)}:{expected_revision}"
                        ),
                        source_class=SourceClass.AI_COGNITION,
                    ),
                )
            except StoreError as exc:
                # A concurrent runtime may have won the same bootstrap race.
                # Accept the conflict only after rereading every required object.
                if exc.code not in {
                    ErrorCode.VERSION_CONFLICT,
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                }:
                    raise
                repaired_ids = {
                    str(payload.get("object_id") or "")
                    for payload in self.store.iter_latest_payloads(
                        object_type=ObjectType.DIMENSION_DEFINITION,
                        subject_id=self.ai_subject_id,
                    )
                }
                if not set(missing_ids).issubset(repaired_ids):
                    raise

        # FIX-DIMENSION-SEED-NOT-VISIBLE backfill: worlds bootstrapped before the
        # metadata fix already hold these definitions with `metadata == {}`, and the
        # creation branch above is skipped for them. Without a backfill those worlds
        # permanently keep a WORLD MAP that omits both axes. Repair in place, keeping
        # one revision of audit history, and never overwrite a key that is already set.
        for key in ("dim:ai_promises_ledger", "dim:ai_rapport_depth"):
            try:
                payload = self.store.get_payload(key)
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    continue
                raise
            metadata = payload.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            has_dimension_key = metadata.get("dimension_key") == key
            current_lifecycle = str(
                payload.get("lifecycle") or DimensionLifecycle.CANDIDATE.value
            )
            promote_builtin_seed = current_lifecycle == DimensionLifecycle.CANDIDATE.value
            if has_dimension_key and not promote_builtin_seed:
                continue
            updated_payload = {
                **payload,
                "metadata": {**metadata, "dimension_key": key},
                "revision": int(payload["revision"]) + 1,
            }
            if promote_builtin_seed:
                updated_payload["lifecycle"] = DimensionLifecycle.ACTIVE
            definition = DimensionDefinition.model_validate(updated_payload)
            try:
                self.store.commit(
                    [definition],
                    OperationRequest(
                        operation_name="ai_self.backfill_builtin_dimension_contract",
                        arguments={
                            "dimension_key": key,
                            "promoted_candidate_to_active": promote_builtin_seed,
                        },
                        expected_world_revision=self.store.current_world_revision(),
                        reason="expose and activate the resident AI-Self built-in dimension",
                        idempotency_key=f"backfill-dimension-key:{key}:{payload['revision']}",
                        source_class=SourceClass.MAINTENANCE,
                        maintenance_class=MaintenanceClass.INDEX_META,
                    ),
                )
            except StoreError as exc:
                if exc.code not in {
                    ErrorCode.VERSION_CONFLICT,
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                }:
                    raise
                refreshed = self.store.get_payload(key)
                refreshed_metadata = refreshed.get("metadata")
                if not (
                    isinstance(refreshed_metadata, dict)
                    and refreshed_metadata.get("dimension_key") == key
                ):
                    raise

    def _rapport_promise_revision_fingerprint(
        self,
        claims: list[dict[str, Any]] | None = None,
    ) -> tuple[tuple[str, int], ...]:
        """Identify the latest Promise revisions for this owner, excluding peers."""
        rows = claims
        if rows is None:
            rows = self.store.list_payloads(
                object_type=ObjectType.CLAIM,
                subject_id=self.ai_subject_id,
            )
        fingerprint = []
        for payload in rows:
            metadata = payload.get("metadata")
            if (
                not isinstance(metadata, dict)
                or metadata.get("dimension") != "dim:ai_promises_ledger"
                or str(metadata.get("target_user_id") or "user_1") != self.user_subject_id
            ):
                continue
            object_id = str(payload.get("object_id") or "")
            if not object_id or payload.get("deleted_at") is not None:
                continue
            if not self.source_admission.is_admitted(
                object_id,
                ObjectType.CLAIM.value,
                payload,
            ):
                continue
            from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

            if not ai_self_memory_is_owned_by_user(
                self.store,
                object_id,
                ObjectType.CLAIM.value,
                payload,
                owner_user_id=self.user_subject_id,
            ):
                continue
            fingerprint.append((object_id, int(payload.get("revision") or 1)))
        return tuple(sorted(fingerprint))

    def _reconcile_latest_rapport_snapshot(self) -> None:
        """Replay every durable promise revision to repair interrupted curve writes."""
        history: list[PromiseEntry] = []
        current_claims = self.store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=self.ai_subject_id,
        )
        observed_fingerprint = self._rapport_promise_revision_fingerprint(current_claims)
        for current in current_claims:
            metadata = current.get("metadata")
            if (
                not isinstance(metadata, dict)
                or metadata.get("dimension") != "dim:ai_promises_ledger"
                or str(metadata.get("target_user_id") or "user_1") != self.user_subject_id
            ):
                continue
            object_id = str(current.get("object_id") or "")
            if not object_id:
                continue
            revision_record = self.store.object_revision_record(
                object_id,
                revision=int(current["revision"]),
            )
            latest_revision = int(revision_record["latest_revision"])
            for revision in range(1, latest_revision + 1):
                try:
                    payload = self.store.get_payload(object_id, revision=revision)
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        continue
                    raise
                payload_metadata = payload.get("metadata")
                if (
                    not isinstance(payload_metadata, dict)
                    or payload_metadata.get("dimension") != "dim:ai_promises_ledger"
                    or str(payload_metadata.get("target_user_id") or "user_1")
                    != self.user_subject_id
                ):
                    continue
                from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

                raw_revision_known_at = payload.get("learned_at")
                if isinstance(raw_revision_known_at, str):
                    try:
                        raw_revision_known_at = datetime.fromisoformat(
                            raw_revision_known_at.replace("Z", "+00:00")
                        )
                    except ValueError:
                        continue
                try:
                    revision_known_at = as_utc(
                        raw_revision_known_at,
                        "promise.learned_at",
                    )
                except (TypeError, ValueError):
                    continue
                if not ai_self_memory_is_owned_by_user(
                    self.store,
                    object_id,
                    ObjectType.CLAIM.value,
                    payload,
                    owner_user_id=self.user_subject_id,
                    knowledge_cutoff=revision_known_at,
                ):
                    continue
                history.append(self._promise_entry_from_payload(payload))

        # Replay each distinct knowable ledger snapshot in knowledge order.
        # Multiple objects learned in one atomic cut collapse to one aggregate.
        snapshots: dict[datetime, datetime] = {}
        for entry in history:
            current_event_time = snapshots.get(entry.state_known_at)
            if current_event_time is None:
                snapshots[entry.state_known_at] = entry.state_changed_at
            else:
                snapshots[entry.state_known_at] = max(
                    current_event_time,
                    entry.state_changed_at,
                )
        for knowledge_cutoff, event_time in sorted(snapshots.items()):
            self.record_rapport_snapshot(
                known_at=event_time,
                knowledge_cutoff=knowledge_cutoff,
            )

        # Legacy Worlds can contain a promise ledger older than the rapport
        # dimension itself. Historical replay correctly skips cuts before the
        # dimension existed; create one current, evidence-backed anchor only
        # when there are durable promises but no rapport curve at all.
        if history and not self.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            limit=1,
        ):
            latest_state_time = max(item.state_changed_at for item in history)
            self.record_rapport_snapshot(
                known_at=latest_state_time,
                knowledge_cutoff=datetime.now(timezone.utc),
            )

        # Cache only the ledger snapshot captured at the start of this replay.
        # A peer runtime may commit concurrently; the live barrier compares a
        # fresh fingerprint and repeats rather than declaring that newer revision
        # reconciled.
        self._rapport_snapshot_reconciled_fingerprint = observed_fingerprint

    def reconcile_pending_rapport_snapshot(
        self,
    ) -> tuple[tuple[str, int], ...]:
        """Repair owner-local Promise projections and return the reconciled ledger token.

        Consumers use the returned fingerprint to fence source selection: if the
        owner-local ledger changes while a projection is being prepared, they must
        discard that selection and retry against the next reconciled token.
        """
        for _attempt in range(3):
            current_fingerprint = self._rapport_promise_revision_fingerprint()
            if (
                not self._rapport_snapshot_reconciliation_pending
                and current_fingerprint == self._rapport_snapshot_reconciled_fingerprint
            ):
                return current_fingerprint
            self._reconcile_latest_rapport_snapshot()
            latest_fingerprint = self._rapport_promise_revision_fingerprint()
            if latest_fingerprint == self._rapport_snapshot_reconciled_fingerprint:
                self._rapport_snapshot_reconciliation_pending = False
                return latest_fingerprint
            # A concurrent Promise writer advanced this owner during replay.
            # Keep the barrier pending and replay the newer ledger snapshot.
            self._rapport_snapshot_reconciliation_pending = True
        raise RuntimeError(
            "AI-self Promise ledger kept changing during Rapport reconciliation"
        )

    def record_rapport_snapshot(
        self,
        *,
        known_at: datetime,
        knowledge_cutoff: datetime | None = None,
        require_current_ledger_match: bool = False,
    ) -> DimensionCurvePointReceipt | None:
        """Persist an evidence-backed snapshot with separate event and knowledge times.

        Live Promise writes require their pinned snapshot to still match the
        owner-local ledger at the CurvePoint commit boundary. Historical replay
        deliberately opts out so older knowledge cuts remain reconstructible.
        """
        point_time = as_utc(known_at, "known_at")
        cutoff = as_utc(
            knowledge_cutoff or point_time,
            "knowledge_cutoff",
        )
        promises = self.get_all_promises(as_of=cutoff)
        snapshot_fingerprint = tuple(sorted(
            (item.promise_id, item.revision) for item in promises
        ))
        assessment = self.evaluate_rapport(as_of=cutoff)
        try:
            dimension = self.store.get_payload(
                "dim:ai_rapport_depth",
                knowledge_cutoff=cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                # The rapport dimension did not yet exist at this historical cut.
                # Do not project a dimension backward before it was introduced.
                return None
            raise
        dimension_ref = ObjectRef(
            object_id="dim:ai_rapport_depth",
            revision=int(dimension["revision"]),
        )
        dimension_learned_at = as_utc(
            datetime.fromisoformat(
                str(dimension["learned_at"]).replace("Z", "+00:00")
            ),
            "rapport_dimension.learned_at",
        )
        # point_time describes when the promise state changed; learned/recorded
        # timestamps describe when this snapshot was actually made durable.
        snapshot_recorded_at = max(
            cutoff,
            dimension_learned_at,
            datetime.now(timezone.utc),
        )
        member_refs = [
            ObjectRef(object_id=item.promise_id, revision=item.revision)
            for item in promises
        ]
        if not member_refs:
            # Empty rapport is represented by the dimension's neutral definition;
            # never invent a relationship event during process startup.
            return None
        support_refs = [
            ObjectRef(object_id=item.promise_id, revision=item.revision)
            for item in promises
            if item.status == PromiseStatus.FULFILLED
        ]
        counter_refs = [
            ObjectRef(object_id=item.promise_id, revision=item.revision)
            for item in promises
            if item.status == PromiseStatus.PROMISED
        ]
        evidence_material = "|".join(
            f"{item.promise_id}:{item.revision}:{item.status.value}"
            for item in promises
        )
        knowledge_world_revision = self.store.world_revision_at_knowledge_cutoff(cutoff)
        owner_part = "" if self.user_subject_id == "user_1" else f"{self.user_subject_id}|"
        evidence_digest = hashlib.sha256(
            (
                f"{self.ai_subject_id}|{owner_part}{point_time.isoformat()}|"
                f"{cutoff.isoformat()}|{knowledge_world_revision}|{evidence_material}"
            ).encode("utf-8")
        ).hexdigest()[:24]
        evidence_id = f"evset:ai_rapport:{evidence_digest}"
        expected_world_revision = self.store.current_world_revision()
        evidence = EvidenceSet(
            object_id=evidence_id,
            subject_id=self.ai_subject_id,
            occurred=TemporalExtent.point(point_time),
            learned_at=snapshot_recorded_at,
            recorded_at=snapshot_recorded_at,
            created_by="ai_self:rapport_curve",
            purpose="Ground deterministic AI-self rapport score in the promise ledger at a pinned cutoff",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=cutoff,
                world_revision=knowledge_world_revision,
            ),
            member_refs=member_refs,
            support_refs=support_refs,
            context_refs=[dimension_ref],
            counter_refs=counter_refs,
            selection_method="ai_self.promise_ledger.snapshot.v1",
            aggregation_method="bounded_rapport_score",
            aggregation_version="v1",
            coverage={
                "expected_count": len(member_refs),
                "observed_count": len(member_refs),
                "coverage_ratio": 1.0,
            },
            metadata={"ai_self_owner_id": self.user_subject_id},
        )
        # A retry after an interrupted curve write, or a peer tracker racing
        # this same recovery, must reuse the exact durable EvidenceSet. Concurrent
        # writers may lose either the idempotency-key race or the World-revision CAS.
        try:
            persisted_evidence = self.store.get_payload(evidence_id, revision=1)
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
            try:
                self.store.commit(
                    [evidence],
                    OperationRequest(
                        operation_name="ai_self.record_rapport_evidence",
                        arguments={
                            "dimension_id": "dim:ai_rapport_depth",
                            "promise_count": len(member_refs),
                            "support_count": len(support_refs),
                            "counter_count": len(counter_refs),
                        },
                        expected_world_revision=expected_world_revision,
                        reason="Pin promise-ledger selection behind an AI-self rapport point",
                        idempotency_key=f"ai-self-rapport-evidence:{evidence_id}",
                        source_class=SourceClass.AI_COGNITION,
                    ),
                )
            except StoreError as commit_exc:
                if commit_exc.code not in {
                    ErrorCode.VERSION_CONFLICT,
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                }:
                    raise
            persisted_evidence = self.store.get_payload(evidence_id, revision=1)

        persisted_evidence_model = EvidenceSet.model_validate(persisted_evidence)
        expected_evidence_payload = evidence.model_dump(mode="json")
        persisted_evidence_payload = persisted_evidence_model.model_dump(mode="json")
        # Persistence times legitimately differ when two trackers race to create
        # the same deterministic snapshot. Every semantic field, including the
        # owner, source refs and historical KnowledgeWindow, must still match.
        for time_field in ("learned_at", "recorded_at"):
            expected_evidence_payload.pop(time_field, None)
            persisted_evidence_payload.pop(time_field, None)
        if persisted_evidence_payload != expected_evidence_payload:
            raise ValueError(
                "Rapport EvidenceSet identity already exists with different pinned content"
            )

        persisted_snapshot_time = as_utc(
            datetime.fromisoformat(
                str(persisted_evidence["learned_at"]).replace("Z", "+00:00")
            ),
            "rapport_evidence.learned_at",
        )
        evidence_ref = ObjectRef(
            object_id=evidence_id,
            revision=int(persisted_evidence["revision"]),
        )
        point_expected_world_revision = None
        if require_current_ledger_match:
            # Read the revision first, then fingerprint the owner-local ledger.
            # A Promise commit before the fingerprint is detected directly; a
            # commit after it invalidates this revision lease at CurvePoint CAS.
            point_expected_world_revision = self.store.current_world_revision()
            if self._rapport_promise_revision_fingerprint() != snapshot_fingerprint:
                self._rapport_snapshot_reconciliation_pending = True
                return None
        point_visibility_cutoff = max(snapshot_recorded_at, persisted_snapshot_time)
        for point in self.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            start_time=point_time,
            end_time=point_time,
            knowledge_cutoff=point_visibility_cutoff,
        ):
            if point.source_evidence_set_ref == evidence_ref:
                if require_current_ledger_match:
                    latest_fingerprint = self._rapport_promise_revision_fingerprint()
                    if latest_fingerprint == snapshot_fingerprint:
                        self._rapport_snapshot_reconciled_fingerprint = latest_fingerprint
                        self._rapport_snapshot_reconciliation_pending = False
                    else:
                        self._rapport_snapshot_reconciliation_pending = True
                return None
        try:
            receipt = self.dimension_curves.record_point(
                dimension_ref=dimension_ref,
                point_time=point_time,
                value=assessment.rapport_score,
                confidence=0.8,
                granularity="hour",
                source_evidence_set_ref=evidence_ref,
                created_by="ai_self:rapport_curve",
                recorded_at=persisted_snapshot_time,
                learned_at=persisted_snapshot_time,
                identity_key=evidence_id,
                knowledge_cutoff=cutoff,
                expected_world_revision=point_expected_world_revision,
                metadata={
                    "dimension": "dim:ai_rapport_depth",
                    "ai_self_owner_id": self.user_subject_id,
                    "rapport_evidence_set_id": evidence_id,
                    "rapport_tier": assessment.rapport_tier,
                    "active_promises": assessment.active_promises_count,
                    "fulfilled_promises": assessment.fulfilled_promises_count,
                    "fulfilment_rate": assessment.fulfilment_rate,
                },
            )
            if require_current_ledger_match:
                latest_fingerprint = self._rapport_promise_revision_fingerprint()
                if latest_fingerprint == snapshot_fingerprint:
                    self._rapport_snapshot_reconciled_fingerprint = latest_fingerprint
                    self._rapport_snapshot_reconciliation_pending = False
                else:
                    self._rapport_snapshot_reconciliation_pending = True
            return receipt
        except StoreError as commit_exc:
            if commit_exc.code not in {
                ErrorCode.VERSION_CONFLICT,
                ErrorCode.IDEMPOTENCY_CONFLICT,
            }:
                raise
            if (
                require_current_ledger_match
                and self._rapport_promise_revision_fingerprint() != snapshot_fingerprint
            ):
                self._rapport_snapshot_reconciliation_pending = True
                return None
            # A peer tracker may have won the same stable CurvePoint identity
            # after our pre-read. Reuse only the same owner and exact EvidenceSet.
            for point in self.dimension_curves.query_points(
                "dim:ai_rapport_depth",
                start_time=point_time,
                end_time=point_time,
                knowledge_cutoff=point_visibility_cutoff,
            ):
                if (
                    point.source_evidence_set_ref == evidence_ref
                    and abs(point.value - assessment.rapport_score) < 1e-12
                    and str(point.metadata.get("ai_self_owner_id") or "user_1")
                    == self.user_subject_id
                ):
                    if require_current_ledger_match:
                        latest_fingerprint = self._rapport_promise_revision_fingerprint()
                        if latest_fingerprint == snapshot_fingerprint:
                            self._rapport_snapshot_reconciled_fingerprint = latest_fingerprint
                            self._rapport_snapshot_reconciliation_pending = False
                        else:
                            self._rapport_snapshot_reconciliation_pending = True
                    return None
            raise

    def _validate_pinned_context_evidence(
        self,
        context_ref: ObjectRef,
        *,
        known_at: datetime,
    ) -> SourceRef:
        """Validate one pinned EvidenceSet and its complete visible source closure."""
        if context_ref.revision is None:
            raise ValueError("context_evidence_refs requires pinned revisions")
        known_cutoff = as_utc(known_at, "context_evidence.known_at")
        try:
            source_payload = self.store.get_payload(
                context_ref.object_id,
                revision=context_ref.revision,
                knowledge_cutoff=known_cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                raise ValueError(
                    "context evidence was not yet known at the promise decision time"
                ) from exc
            raise
        source_evidence = EvidenceSet.model_validate(source_payload)
        if not self.source_admission.is_admitted(
            context_ref.object_id,
            ObjectType.EVIDENCE_SET.value,
            source_payload,
            knowledge_cutoff=known_cutoff,
        ):
            raise ValueError("context evidence rejected by source admission policy")
        allowed_subjects = {self.ai_subject_id, self.user_subject_id}
        if source_evidence.subject_id not in allowed_subjects:
            raise ValueError("context evidence crosses AI-self/user subject boundary")
        if (
            source_evidence.selector is not None
            and source_evidence.selector.subject_id not in allowed_subjects
        ):
            raise ValueError("context evidence selector crosses AI-self/user subject boundary")
        if source_evidence.stale:
            raise ValueError(
                f"context evidence {context_ref.object_id}@{context_ref.revision} is stale"
            )
        evidence_learned_at = as_utc(
            source_evidence.learned_at,
            "context_evidence.learned_at",
        )
        evidence_cutoff = as_utc(
            source_evidence.knowledge_window.knowledge_cutoff,
            "context_evidence.knowledge_cutoff",
        )
        if evidence_learned_at > known_cutoff or evidence_cutoff > known_cutoff:
            raise ValueError(
                "context evidence was not yet known when the promise was recorded"
            )
        from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

        if not ai_self_memory_is_owned_by_user(
            self.store,
            context_ref.object_id,
            ObjectType.EVIDENCE_SET.value,
            source_payload,
            owner_user_id=self.user_subject_id,
            knowledge_cutoff=evidence_cutoff,
        ):
            raise ValueError("context evidence contains another AI-self user's private memory")
        evidence_refs = (
            *source_evidence.member_refs,
            *source_evidence.support_refs,
            *source_evidence.counter_refs,
            *source_evidence.context_refs,
            *(source_evidence.selector.dimension_refs if source_evidence.selector else ()),
        )
        for evidence_ref in dict.fromkeys(evidence_refs):
            if evidence_ref.revision is None:
                raise ValueError("context evidence contains an unpinned source reference")
            try:
                referenced_payload = self.store.get_payload(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                    knowledge_cutoff=evidence_cutoff,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    raise ValueError(
                        "context evidence source was not yet known at its pinned knowledge cutoff"
                    ) from exc
                raise
            if str(referenced_payload.get("subject_id") or "") not in allowed_subjects:
                raise ValueError(
                    "context evidence contains a source outside AI-self/user subjects"
                )
            if not ai_self_memory_is_owned_by_user(
                self.store,
                evidence_ref.object_id,
                str(referenced_payload.get("object_type") or ""),
                referenced_payload,
                owner_user_id=self.user_subject_id,
                knowledge_cutoff=evidence_cutoff,
            ):
                raise ValueError(
                    "context evidence contains another AI-self user's private memory"
                )
            if not self.source_admission.is_admitted(
                evidence_ref.object_id,
                str(referenced_payload.get("object_type") or ""),
                referenced_payload,
                knowledge_cutoff=evidence_cutoff,
            ):
                raise ValueError("context evidence source rejected by source admission policy")
            referenced_learned_at = as_utc(
                datetime.fromisoformat(
                    str(referenced_payload["learned_at"]).replace("Z", "+00:00")
                ),
                "context_evidence.source.learned_at",
            )
            if referenced_learned_at > evidence_cutoff:
                raise ValueError(
                    "context evidence contains a source learned after its knowledge cutoff"
                )
            revision_record = self.store.object_revision_record(
                evidence_ref.object_id,
                revision=evidence_ref.revision,
            )
            if int(revision_record["world_revision"]) > source_evidence.knowledge_window.world_revision:
                raise ValueError(
                    "context evidence contains a source beyond its pinned World revision"
                )
        return SourceRef(
            object_id=context_ref.object_id,
            revision=context_ref.revision,
        )

    def record_promise(
        self,
        *,
        description: str,
        due_time: datetime | None = None,
        context_evidence_refs: Sequence[ObjectRef] = (),
        committed_at: datetime | None = None,
    ) -> PromiseReceipt:
        """Record a debit liability: an explicit promise or commitment made by AI to the user."""
        clean_desc = description.strip()
        if not clean_desc:
            raise ValueError("Promise description must not be blank")
        self._ensure_ai_dimensions()
        self.reconcile_pending_rapport_snapshot()

        dt = as_utc(committed_at or datetime.now(timezone.utc), "committed_at")
        due_dt = as_utc(due_time, "due_time") if due_time is not None else None
        learned_at = datetime.now(timezone.utc)

        identity_material = json.dumps(
            {
                "subject_id": self.ai_subject_id,
                "target_user_id": self.user_subject_id,
                "asserted_at": dt.isoformat(),
                "content": clean_desc,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        promise_id = f"clm_promise_{hashlib.sha256(identity_material).hexdigest()[:16]}"
        # Preserve old user_1 event identities during rollout, but never let a
        # different user's tracker reuse the legacy shared-subject identifier.
        if self.user_subject_id == "user_1":
            legacy_identity = json.dumps(
                {
                    "subject_id": self.ai_subject_id,
                    "asserted_at": dt.isoformat(),
                    "content": clean_desc,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            legacy_id = f"clm_promise_{hashlib.sha256(legacy_identity).hexdigest()[:16]}"
            if legacy_id != promise_id:
                try:
                    legacy_payload = self.store.get_payload(legacy_id)
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise
                else:
                    legacy_meta = legacy_payload.get("metadata") or {}
                    if (
                        legacy_payload.get("subject_id") == self.ai_subject_id
                        and legacy_meta.get("dimension") == "dim:ai_promises_ledger"
                        and str(legacy_meta.get("target_user_id") or "user_1") == "user_1"
                    ):
                        promise_id = legacy_id

        normalized_context_refs = sorted(
            set(context_evidence_refs),
            key=lambda item: (item.object_id, int(item.revision or 0)),
        )
        source_refs = [
            self._validate_pinned_context_evidence(item, known_at=learned_at)
            for item in normalized_context_refs
        ]

        meta = {
            "promise_status": PromiseStatus.PROMISED.value,
            "accounting_type": "DEBIT_LIABILITY",
            "due_time": due_dt.isoformat() if due_dt else None,
            "target_user_id": self.user_subject_id,
            "ai_self_owner_id": self.user_subject_id,
            "dimension": "dim:ai_promises_ledger",
        }

        try:
            existing_payload = self.store.get_payload(promise_id)
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
        else:
            existing_claim = Claim.model_validate(existing_payload)
            if (
                existing_claim.subject_id != self.ai_subject_id
                or existing_claim.claim_type is not ClaimType.PROMISE
                or existing_claim.content != clean_desc
                or existing_claim.asserted_at != dt
                or existing_claim.metadata.get("dimension") != "dim:ai_promises_ledger"
                or existing_claim.metadata.get("due_time")
                != (due_dt.isoformat() if due_dt else None)
                or str(existing_claim.metadata.get("target_user_id") or "user_1")
                != self.user_subject_id
                or existing_claim.source_refs != source_refs
            ):
                raise ValueError("promise identity conflict for the same event identity")
            revision_record = self.store.object_revision_record(
                promise_id,
                revision=existing_claim.revision,
            )
            return PromiseReceipt(
                promise_id=promise_id,
                revision=existing_claim.revision,
                status=PromiseStatus(
                    existing_claim.metadata.get(
                        "promise_status",
                        PromiseStatus.PROMISED.value,
                    )
                ),
                description=clean_desc,
                world_revision=int(revision_record["world_revision"]),
            )

        claim = Claim(
            object_id=promise_id,
            subject_id=self.ai_subject_id,
            occurred=TemporalExtent.point(dt),
            learned_at=learned_at,
            recorded_at=learned_at,
            created_by="ai_self:promise_engine",
            source_refs=source_refs,
            claimant_id=self.ai_subject_id,
            claim_type=ClaimType.PROMISE,
            content=clean_desc,
            asserted_at=dt,
            knowledge_state=KnowledgeState.REPORTED,
            confidence=1.0,
            metadata=meta,
        )

        expected_rev = self.store.current_world_revision()
        op = OperationRequest(
            operation_name="ai_self.record_promise",
            expected_world_revision=expected_rev,
            reason=f"Record commitment liability: {clean_desc[:30]}",
            idempotency_key=f"record_promise_{promise_id}_{expected_rev}",
            source_class=SourceClass.AI_COGNITION,
        )
        self._rapport_snapshot_reconciliation_pending = True
        commit_res = self.store.commit([claim], op)
        self.record_rapport_snapshot(
            known_at=dt,
            knowledge_cutoff=learned_at,
            require_current_ledger_match=True,
        )

        return PromiseReceipt(
            promise_id=promise_id,
            revision=1,
            status=PromiseStatus.PROMISED,
            description=clean_desc,
            world_revision=commit_res.world_revision,
        )

    def _load_promise_claim(self, promise_id: str) -> Claim:
        """Load only a current AI-owned promise-ledger Claim for state transitions."""
        payload = self.store.get_payload(promise_id)
        if str(payload.get("subject_id") or "") != self.ai_subject_id:
            raise ValueError(f"{promise_id} crosses runtime subject scope")
        claim = Claim.model_validate(payload)
        if not self.source_admission.is_admitted(
            promise_id,
            ObjectType.CLAIM.value,
            payload,
        ):
            raise ValueError("promise evidence rejected by source admission policy")
        if (
            claim.claim_type is not ClaimType.PROMISE
            or claim.metadata.get("dimension") != "dim:ai_promises_ledger"
            or str(claim.metadata.get("target_user_id") or "user_1")
            != self.user_subject_id
        ):
            raise ValueError(f"{promise_id} is not an AI-self promise-ledger entry")
        from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

        if not ai_self_memory_is_owned_by_user(
            self.store,
            promise_id,
            ObjectType.CLAIM.value,
            payload,
            owner_user_id=self.user_subject_id,
            knowledge_cutoff=claim.learned_at,
        ):
            raise ValueError(
                "promise evidence contains another AI-self user's private memory"
            )
        return claim

    def fulfill_promise(
        self,
        *,
        promise_id: str,
        fulfilment_evidence_ref: ObjectRef | None = None,
        fulfilment_note: str = "Fulfilled as committed",
        fulfilled_at: datetime | None = None,
    ) -> PromiseReceipt:
        """Record credit red-line offset (贷方红字冲销): Marks promise as FULFILLED."""
        self.reconcile_pending_rapport_snapshot()
        old_claim = self._load_promise_claim(promise_id)
        cur_status = old_claim.metadata.get("promise_status")
        if cur_status != PromiseStatus.PROMISED.value:
            metadata = old_claim.metadata
            stored_time = metadata.get("fulfilled_at")
            same_time = bool(stored_time) if fulfilled_at is None else False
            if fulfilled_at is not None and stored_time:
                same_time = as_utc(fulfilled_at, "fulfilled_at") == as_utc(
                    datetime.fromisoformat(str(stored_time).replace("Z", "+00:00")),
                    "stored_fulfilled_at",
                )
            stored_evidence = metadata.get("fulfilment_evidence_ref")
            same_evidence = (
                stored_evidence is None
                if fulfilment_evidence_ref is None
                else (
                    isinstance(stored_evidence, dict)
                    and stored_evidence.get("object_id") == fulfilment_evidence_ref.object_id
                    and stored_evidence.get("revision") == fulfilment_evidence_ref.revision
                )
            )
            if (
                cur_status == PromiseStatus.FULFILLED.value
                and metadata.get("fulfilment_note") == fulfilment_note
                and same_time
                and same_evidence
            ):
                revision_record = self.store.object_revision_record(
                    old_claim.object_id,
                    revision=old_claim.revision,
                )
                return PromiseReceipt(
                    promise_id=old_claim.object_id,
                    revision=old_claim.revision,
                    status=PromiseStatus.FULFILLED,
                    description=old_claim.content,
                    world_revision=int(revision_record["world_revision"]),
                )
            raise ValueError(f"Cannot fulfill promise in status {cur_status}")

        dt = as_utc(fulfilled_at or datetime.now(timezone.utc), "fulfilled_at")
        lrn_at = max(datetime.now(timezone.utc), old_claim.learned_at)
        rec_at = lrn_at
        new_source_refs = list(old_claim.source_refs)
        new_source_refs.append(
            SourceRef(object_id=old_claim.object_id, revision=old_claim.revision)
        )
        meta = dict(old_claim.metadata)
        meta.setdefault("target_user_id", self.user_subject_id)
        meta["promise_status"] = PromiseStatus.FULFILLED.value
        meta["accounting_type"] = "CREDIT_RED_LINE_OFFSET"
        meta["fulfilment_note"] = fulfilment_note
        meta["fulfilled_at"] = dt.isoformat()
        meta["supersedes_revision"] = old_claim.revision
        if fulfilment_evidence_ref is not None:
            validated_fulfilment_ref = self._validate_pinned_context_evidence(
                fulfilment_evidence_ref,
                known_at=lrn_at,
            )
            meta["fulfilment_evidence_ref"] = validated_fulfilment_ref.model_dump(
                mode="python"
            )
            new_source_refs.append(validated_fulfilment_ref)
        new_source_refs = sorted(
            set(new_source_refs),
            key=lambda item: (item.object_id, int(item.revision or 0)),
        )

        new_claim = Claim(
            object_id=old_claim.object_id,
            revision=old_claim.revision + 1,
            subject_id=old_claim.subject_id,
            occurred=old_claim.occurred,
            learned_at=lrn_at,
            recorded_at=rec_at,
            created_by="ai_self:promise_engine",
            source_refs=new_source_refs,
            claimant_id=old_claim.claimant_id,
            claim_type=ClaimType.PROMISE,
            content=old_claim.content,
            asserted_at=old_claim.asserted_at,
            knowledge_state=KnowledgeState.REPORTED,
            confidence=1.0,
            metadata=meta,
        )

        expected_rev = self.store.current_world_revision()
        op = OperationRequest(
            operation_name="ai_self.fulfill_promise",
            expected_world_revision=expected_rev,
            reason=f"Credit red-line offset for promise {promise_id}",
            idempotency_key=f"fulfill_promise_{promise_id}_{new_claim.revision}_{expected_rev}",
            source_class=SourceClass.AI_COGNITION,
        )
        self._rapport_snapshot_reconciliation_pending = True
        commit_res = self.store.commit([new_claim], op)
        self.record_rapport_snapshot(
            known_at=dt,
            knowledge_cutoff=lrn_at,
            require_current_ledger_match=True,
        )

        return PromiseReceipt(
            promise_id=new_claim.object_id,
            revision=new_claim.revision,
            status=PromiseStatus.FULFILLED,
            description=new_claim.content,
            world_revision=commit_res.world_revision,
        )

    def cancel_promise(
        self,
        *,
        promise_id: str,
        cancellation_reason: str,
        cancelled_at: datetime | None = None,
    ) -> PromiseReceipt:
        """Cancel promise due to user instruction or environmental change (credit offset)."""
        self.reconcile_pending_rapport_snapshot()
        old_claim = self._load_promise_claim(promise_id)
        cur_status = old_claim.metadata.get("promise_status")
        if cur_status != PromiseStatus.PROMISED.value:
            metadata = old_claim.metadata
            stored_time = metadata.get("cancelled_at")
            same_time = bool(stored_time) if cancelled_at is None else False
            if cancelled_at is not None and stored_time:
                same_time = as_utc(cancelled_at, "cancelled_at") == as_utc(
                    datetime.fromisoformat(str(stored_time).replace("Z", "+00:00")),
                    "stored_cancelled_at",
                )
            if (
                cur_status == PromiseStatus.CANCELLED.value
                and metadata.get("cancellation_reason") == cancellation_reason
                and same_time
            ):
                revision_record = self.store.object_revision_record(
                    old_claim.object_id,
                    revision=old_claim.revision,
                )
                return PromiseReceipt(
                    promise_id=old_claim.object_id,
                    revision=old_claim.revision,
                    status=PromiseStatus.CANCELLED,
                    description=old_claim.content,
                    world_revision=int(revision_record["world_revision"]),
                )
            raise ValueError(f"Cannot cancel promise in status {cur_status}")

        dt = as_utc(cancelled_at or datetime.now(timezone.utc), "cancelled_at")
        meta = dict(old_claim.metadata)
        meta.setdefault("target_user_id", self.user_subject_id)
        meta["promise_status"] = PromiseStatus.CANCELLED.value
        meta["accounting_type"] = "CREDIT_CANCEL_OFFSET"
        meta["cancellation_reason"] = cancellation_reason
        meta["cancelled_at"] = dt.isoformat()
        meta["supersedes_revision"] = old_claim.revision

        lrn_at = max(datetime.now(timezone.utc), old_claim.learned_at)
        rec_at = lrn_at

        new_claim = Claim(
            object_id=old_claim.object_id,
            revision=old_claim.revision + 1,
            subject_id=old_claim.subject_id,
            occurred=old_claim.occurred,
            learned_at=lrn_at,
            recorded_at=rec_at,
            created_by="ai_self:promise_engine",
            source_refs=sorted(
                {*old_claim.source_refs, SourceRef(
                    object_id=old_claim.object_id,
                    revision=old_claim.revision,
                )},
                key=lambda item: (item.object_id, int(item.revision or 0)),
            ),
            claimant_id=old_claim.claimant_id,
            claim_type=ClaimType.PROMISE,
            content=old_claim.content,
            asserted_at=old_claim.asserted_at,
            knowledge_state=KnowledgeState.REPORTED,
            confidence=1.0,
            metadata=meta,
        )

        expected_rev = self.store.current_world_revision()
        op = OperationRequest(
            operation_name="ai_self.cancel_promise",
            expected_world_revision=expected_rev,
            reason=f"Credit cancel offset for promise {promise_id}",
            idempotency_key=f"cancel_promise_{promise_id}_{new_claim.revision}_{expected_rev}",
            source_class=SourceClass.AI_COGNITION,
        )
        self._rapport_snapshot_reconciliation_pending = True
        commit_res = self.store.commit([new_claim], op)
        self.record_rapport_snapshot(known_at=dt, knowledge_cutoff=lrn_at)
        self._rapport_snapshot_reconciliation_pending = False

        return PromiseReceipt(
            promise_id=new_claim.object_id,
            revision=new_claim.revision,
            status=PromiseStatus.CANCELLED,
            description=new_claim.content,
            world_revision=commit_res.world_revision,
        )

    @staticmethod
    def _promise_entry_from_payload(payload: dict[str, Any]) -> PromiseEntry:
        metadata = payload.get("metadata") or {}
        raw_status = metadata.get("promise_status", PromiseStatus.PROMISED.value)
        due_str = metadata.get("due_time")
        due_dt = (
            datetime.fromisoformat(due_str.replace("Z", "+00:00"))
            if due_str
            else None
        )
        learned_at = as_utc(
            datetime.fromisoformat(
                str(payload["learned_at"]).replace("Z", "+00:00")
            ),
            "promise.learned_at",
        )
        raw_state_time = (
            metadata.get("fulfilled_at")
            or metadata.get("cancelled_at")
            or payload.get("asserted_at")
            or payload["learned_at"]
        )
        state_changed_at = as_utc(
            datetime.fromisoformat(
                str(raw_state_time).replace("Z", "+00:00")
            ),
            "promise.state_changed_at",
        )
        return PromiseEntry(
            promise_id=payload["object_id"],
            revision=int(payload["revision"]),
            description=payload["content"],
            committed_at=datetime.fromisoformat(
                payload["asserted_at"].replace("Z", "+00:00")
            ),
            due_time=due_dt,
            status=PromiseStatus(raw_status),
            fulfilment_note=metadata.get("fulfilment_note"),
            red_line_offset_receipt=metadata.get("accounting_type"),
            state_changed_at=state_changed_at,
            state_known_at=learned_at,
        )

    def get_all_promises(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[PromiseEntry]:
        """Fetch promises visible at the requested knowledge cutoff."""
        payloads = self.store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id=self.ai_subject_id,
            knowledge_cutoff=as_of,
        )
        entries: list[PromiseEntry] = []
        for p in payloads:
            if p.get("deleted_at") is not None:
                continue
            meta = p.get("metadata") or {}
            if (
                meta.get("dimension") != "dim:ai_promises_ledger"
                or str(meta.get("target_user_id") or "user_1") != self.user_subject_id
            ):
                continue
            if not self.source_admission.is_admitted(
                str(p.get("object_id") or ""),
                ObjectType.CLAIM.value,
                p,
                knowledge_cutoff=as_of,
            ):
                continue
            from aios_core.curves.provenance import ai_self_memory_is_owned_by_user

            if not ai_self_memory_is_owned_by_user(
                self.store,
                str(p.get("object_id") or ""),
                ObjectType.CLAIM.value,
                p,
                owner_user_id=self.user_subject_id,
                knowledge_cutoff=as_of,
            ):
                continue

            entries.append(self._promise_entry_from_payload(p))
        return entries

    def get_active_promises(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[PromiseEntry]:
        """Return outstanding promises as known at the requested knowledge cut."""
        return [
            p for p in self.get_all_promises(as_of=as_of)
            if p.status == PromiseStatus.PROMISED
        ]

    def evaluate_rapport(
        self,
        *,
        as_of: datetime | None = None,
    ) -> RapportAssessment:
        """Evaluate symbiotic rapport from promises visible at the requested cut."""
        promises = self.get_all_promises(as_of=as_of)
        active_count = sum(1 for p in promises if p.status == PromiseStatus.PROMISED)
        fulfilled_count = sum(1 for p in promises if p.status == PromiseStatus.FULFILLED)
        cancelled_count = sum(1 for p in promises if p.status == PromiseStatus.CANCELLED)

        closed_total = fulfilled_count + cancelled_count
        fulfilment_rate = (fulfilled_count / max(1, closed_total)) if closed_total > 0 else 1.0

        # Base rapport score starts at 0.5 (neutral friendly)
        rapport_score = 0.5 + (fulfilled_count * 0.1) - (active_count * 0.05)
        rapport_score = max(0.1, min(1.0, rapport_score))

        if rapport_score >= 0.75:
            tier = "深厚共生 (Comrade)"
            posture = SymbioticPosture.COMRADE
            summary = "互信与履约率极高，采用干练平等战友姿态交流"
        elif rapport_score >= 0.45:
            tier = "亲和陪伴 (Old Friend)"
            posture = SymbioticPosture.OLD_FRIEND
            summary = "互动稳定温和，采用包容老友姿态陪伴"
        else:
            tier = "严谨克制 (Expert Advisor)"
            posture = SymbioticPosture.EXPERT_ADVISOR
            summary = "履约负债偏多或初始磨合，采用严谨理性顾问姿态"

        return RapportAssessment(
            subject_id=self.ai_subject_id,
            rapport_score=rapport_score,
            rapport_tier=tier,
            active_promises_count=active_count,
            fulfilled_promises_count=fulfilled_count,
            fulfilment_rate=fulfilment_rate,
            current_posture=posture,
            summary=summary,
        )

    def get_mind_summary(
        self,
        *,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        """Export compact AI self status at the supplied knowledge cutoff.

        A live read is also a repair checkpoint for a Promise revision whose
        Rapport projection was interrupted. Historical reads remain read-only
        so recovery cannot be projected backward across a knowledge cutoff.
        """
        if as_of is None:
            self.reconcile_pending_rapport_snapshot()
        rapport = self.evaluate_rapport(as_of=as_of)
        active_promises = self.get_active_promises(as_of=as_of)
        rapport_points = self.dimension_curves.query_points(
            "dim:ai_rapport_depth",
            ascending=False,
            limit=6,
            knowledge_cutoff=as_of,
        )
        rapport_history = [
            {
                "observed_at": point.point_time.isoformat(),
                "score": point.value,
                "velocity": point.velocity,
                "acceleration": point.acceleration,
                "tier": (point.metadata or {}).get("rapport_tier"),
                "active_promises": (point.metadata or {}).get("active_promises"),
                "fulfilled_promises": (point.metadata or {}).get("fulfilled_promises"),
                "evidence_set_ref": (
                    point.source_evidence_set_ref.model_dump(mode="json")
                    if point.source_evidence_set_ref is not None
                    else None
                ),
            }
            for point in reversed(rapport_points)
        ]
        return {
            "ai_self_subject": self.ai_subject_id,
            "posture": rapport.current_posture.value,
            "rapport_score": rapport.rapport_score,
            "rapport_tier": rapport.rapport_tier,
            "rapport_history": rapport_history,
            "outstanding_promises": [
                {"promise_id": p.promise_id, "desc": p.description, "due": str(p.due_time)}
                for p in active_promises[:3]
            ],
            "ethical_invariants": [
                "绝对保护用户生命安全 (P0硬穿透)",
                "历史事实不可篡改 (铁律二)",
                "杜绝做题UI与多选问卷交互",
                "反爹味、反谄媚，守住平等真诚",
            ],
        }
