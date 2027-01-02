"""Evidence-pinned two-pass cognitive garbage review and retraction.

A first semantic pass may submit a candidate, but cannot remove source data. A
separate conservative reviewer must explicitly confirm or reject it. Rejection
only records an immutable candidate revision. Confirmation records its intent,
then uses the forward-only cognition revision service to retract the associated
Claim while retaining the canonical source Observation.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any, Callable, Literal, Mapping, Sequence

from aios_core.contracts.enums import ErrorCode, GarbageReviewState, ObjectType, SourceClass
from aios_core.contracts.models import (
    Claim,
    Dependency,
    EvidenceSet,
    GarbageReviewCandidate,
    Observation,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
from aios_core.storage.idempotency import canonical_json_dumps
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


def _stable_id(prefix: str, *parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


_CONFIRMATION_SELECTION_METHOD = "validated_second_pass_confirmation_v1"


class GarbageRetractionService:
    """Only a durable, pinned second-pass confirmation may authorize Claim retraction."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        evidence_subject_ids: Sequence[str] | None = None,
    ) -> None:
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("subject_id must not be blank")
        self.store = store
        self.index = index
        self.subject_id = subject_id.strip()
        allowed = tuple(dict.fromkeys((self.subject_id, *(evidence_subject_ids or ()))))
        self.evidence_subject_ids = frozenset(
            str(item).strip() for item in allowed if str(item).strip()
        )
        if not self.evidence_subject_ids:
            raise ValueError("evidence_subject_ids must contain at least one subject")
        self._revision = CognitionRevisionService(
            store=store,
            index=index,
            subject_id=self.subject_id,
            evidence_subject_ids=tuple(self.evidence_subject_ids),
        )

    @staticmethod
    def _pinned_ref(ref: ObjectRef, label: str) -> dict[str, Any]:
        if ref.revision is None or ref.revision < 1:
            raise ValueError(f"{label} must pin an exact revision")
        return {"object_id": ref.object_id, "revision": int(ref.revision)}

    @staticmethod
    def _expected_reason(candidate: GarbageReviewCandidate) -> str:
        return (
            f"garbage review candidate {candidate.object_id}: "
            f"{candidate.review_reason}"
        )

    def _confirmation_marker(
        self,
        candidate_ref: ObjectRef,
        candidate: GarbageReviewCandidate,
    ) -> dict[str, Any]:
        assert candidate.reviewed_at is not None
        return {
            "schema_version": 1,
            "decision": "confirm",
            "candidate_ref": self._pinned_ref(candidate_ref, "candidate_ref"),
            "claim_ref": self._pinned_ref(candidate.target_claim_ref, "claim_ref"),
            "record_refs": [
                self._pinned_ref(ref, "record_ref") for ref in candidate.record_refs
            ],
            "candidate_reason": candidate.candidate_reason,
            "reason": candidate.review_reason,
            "reviewer_id": candidate.reviewer_id,
            "reviewed_at": as_utc(candidate.reviewed_at, "candidate.reviewed_at").isoformat(),
        }

    def _validate_source_refs(self, refs: Sequence[ObjectRef]) -> None:
        if not refs:
            raise ValueError("confirmation requires at least one pinned Observation")
        seen: set[tuple[str, int]] = set()
        for ref in refs:
            self._pinned_ref(ref, "record_ref")
            key = (ref.object_id, int(ref.revision))
            if key in seen:
                raise ValueError("confirmation record_refs must be unique")
            seen.add(key)
            raw = self.store.get_payload(ref.object_id, revision=ref.revision)
            observation = Observation.model_validate(raw)
            latest = self.store.get_payload(ref.object_id)
            if observation.subject_id not in self.evidence_subject_ids:
                raise ValueError("record_ref crosses the configured evidence subject scope")
            if int(latest.get("revision") or 0) != int(ref.revision):
                raise ValueError("record_ref must pin the current Observation revision")
            if observation.status != "active":
                raise ValueError("confirmation source Observation must be active")

    def record_confirmation(self, *, candidate_ref: ObjectRef) -> ObjectRef:
        """Persist the exact CONFIRMING candidate and its pinned source/Claim lineage."""
        self._pinned_ref(candidate_ref, "candidate_ref")
        review = GarbageReviewService(
            store=self.store,
            index=self.index,
            subject_id=self.subject_id,
            evidence_subject_ids=tuple(self.evidence_subject_ids),
        )
        candidate = review.get_candidate(candidate_ref)
        if candidate.review_state is not GarbageReviewState.CONFIRMING:
            raise ValueError("only a durable CONFIRMING candidate can produce confirmation evidence")
        latest_candidate = self.store.get_payload(candidate.object_id)
        if int(latest_candidate.get("revision") or 0) != int(candidate_ref.revision):
            raise ValueError("confirmation candidate must pin its current revision")

        claim_payload = self.store.get_payload(
            candidate.target_claim_ref.object_id,
            revision=candidate.target_claim_ref.revision,
        )
        latest_claim = self.store.get_payload(candidate.target_claim_ref.object_id)
        if claim_payload.get("object_type") != ObjectType.CLAIM.value:
            raise ValueError("candidate target must reference a Claim")
        if str(claim_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("candidate Claim crosses the configured subject scope")
        expected_reason = self._expected_reason(candidate)
        latest_claim_revision = int(latest_claim.get("revision") or 0)
        target_revision = int(candidate.target_claim_ref.revision or 0)
        if latest_claim_revision == target_revision:
            if latest_claim.get("status") != "active":
                raise ValueError("candidate target Claim is not active")
        elif latest_claim_revision == target_revision + 1:
            metadata = latest_claim.get("metadata") or {}
            if (
                latest_claim.get("status") != "retracted"
                or metadata.get("revision_mode") != "retract"
                or metadata.get("revision_reason") != expected_reason
                or metadata.get("supersedes_revision") != target_revision
            ):
                raise ValueError("candidate Claim advanced for a different reason")
        else:
            raise ValueError("candidate Claim advanced unexpectedly")
        self._validate_source_refs(candidate.record_refs)

        marker = self._confirmation_marker(candidate_ref, candidate)
        evidence_id = _stable_id("evs_cleaning_confirm", self.subject_id, marker)
        existing_payload = None
        try:
            existing_payload = self.store.get_payload(evidence_id)
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
        if existing_payload is not None:
            existing = EvidenceSet.model_validate(existing_payload)
            if (
                existing.subject_id != self.subject_id
                or existing.selection_method != _CONFIRMATION_SELECTION_METHOD
                or existing.metadata.get("cleaning_confirmation") != marker
                or int(existing_payload.get("revision") or 0) != 1
            ):
                raise ValueError("confirmation identity exists with different or advanced content")
            return ObjectRef(object_id=evidence_id, revision=1)

        confirmed_at = as_utc(candidate.reviewed_at, "candidate.reviewed_at")
        world_revision = int(self.store.current_world_revision())
        confirmation_ref = ObjectRef(object_id=evidence_id, revision=1)
        evidence = EvidenceSet(
            object_id=evidence_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(confirmed_at),
            learned_at=confirmed_at,
            recorded_at=confirmed_at,
            created_by="cleaning.second_pass_confirmation",
            purpose=f"second-pass confirmation for candidate {candidate.object_id}",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=confirmed_at,
                world_revision=world_revision,
            ),
            member_refs=list(candidate.record_refs),
            context_refs=[candidate_ref, candidate.target_claim_ref],
            selection_method=_CONFIRMATION_SELECTION_METHOD,
            metadata={"cleaning_confirmation": marker},
        )
        dependencies = [
            Dependency(
                object_id=_stable_id(
                    "dep_cleaning_confirm",
                    evidence_id,
                    ref.object_id,
                    ref.revision,
                ),
                subject_id=self.subject_id,
                occurred=TemporalExtent.point(confirmed_at),
                learned_at=confirmed_at,
                recorded_at=confirmed_at,
                created_by="cleaning.second_pass_confirmation:dependency",
                dependent_ref=confirmation_ref,
                dependency_ref=ref,
                dependency_type="evidence_set_contains_source",
            )
            for ref in candidate.record_refs
        ]
        operation_key = _stable_id("cleaning_confirmation", self.subject_id, marker)
        operation = OperationRequest(
            operation_id=f"op_{operation_key}",
            operation_name="cleaning.record_second_pass_confirmation",
            arguments={
                "candidate_ref": marker["candidate_ref"],
                "claim_ref": marker["claim_ref"],
                "record_refs": marker["record_refs"],
                "confirmation_ref": confirmation_ref.model_dump(mode="json"),
            },
            expected_world_revision=world_revision,
            reason="persist validated second-pass confirmation bound to exact World revisions",
            idempotency_key=f"cleaning-second-pass-confirmation:{operation_key}",
            source_class=SourceClass.AI_COGNITION,
        )
        self.store.commit([evidence, *dependencies], operation)
        return confirmation_ref

    def _load_confirmation(
        self,
        *,
        confirmation_ref: ObjectRef,
        claim_ref: ObjectRef,
        record_refs: Sequence[ObjectRef],
    ) -> tuple[GarbageReviewCandidate, str]:
        self._pinned_ref(confirmation_ref, "confirmation_ref")
        self._pinned_ref(claim_ref, "claim_ref")
        payload = self.store.get_payload(
            confirmation_ref.object_id,
            revision=confirmation_ref.revision,
        )
        if payload.get("object_type") != ObjectType.EVIDENCE_SET.value:
            raise ValueError("confirmation_ref must reference an EvidenceSet")
        if str(payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("confirmation EvidenceSet crosses the configured subject scope")
        if str(payload.get("status") or "active") != "active" or bool(payload.get("stale")):
            raise ValueError("confirmation EvidenceSet must be active and current")
        latest_confirmation = self.store.get_payload(confirmation_ref.object_id)
        if int(latest_confirmation.get("revision") or 0) != int(confirmation_ref.revision):
            raise ValueError("confirmation_ref must pin the current EvidenceSet revision")
        evidence = EvidenceSet.model_validate(payload)
        if evidence.selection_method != _CONFIRMATION_SELECTION_METHOD:
            raise ValueError("EvidenceSet is not a validated second-pass confirmation")
        marker = evidence.metadata.get("cleaning_confirmation")
        if not isinstance(marker, dict) or marker.get("schema_version") != 1:
            raise ValueError("confirmation EvidenceSet metadata is missing or unsupported")

        candidate_ref = ObjectRef.model_validate(marker.get("candidate_ref"))
        review = GarbageReviewService(
            store=self.store,
            index=self.index,
            subject_id=self.subject_id,
            evidence_subject_ids=tuple(self.evidence_subject_ids),
        )
        candidate = review.get_candidate(candidate_ref)
        expected_marker = self._confirmation_marker(candidate_ref, candidate)
        if marker != expected_marker:
            raise ValueError("persisted confirmation does not match its pinned candidate revision")
        if candidate.review_state is not GarbageReviewState.CONFIRMING:
            raise ValueError("confirmation must pin the candidate's CONFIRMING revision")
        if candidate.target_claim_ref != claim_ref:
            raise ValueError("confirmation does not bind this exact Claim revision")
        if list(candidate.record_refs) != list(record_refs):
            raise ValueError("confirmation does not bind this exact Observation revision set")
        expected_members = [
            ref.model_dump(mode="json") for ref in candidate.record_refs
        ]
        actual_members = [
            ref.model_dump(mode="json") for ref in evidence.member_refs
        ]
        if actual_members != expected_members:
            raise ValueError("confirmation EvidenceSet members do not match candidate records")
        expected_context = [
            candidate_ref.model_dump(mode="json"),
            candidate.target_claim_ref.model_dump(mode="json"),
        ]
        actual_context = [
            ref.model_dump(mode="json") for ref in evidence.context_refs
        ]
        if actual_context != expected_context:
            raise ValueError("confirmation EvidenceSet context does not match candidate and Claim")

        latest_candidate = self.store.get_payload(candidate.object_id)
        candidate_latest_revision = int(latest_candidate.get("revision") or 0)
        if candidate_latest_revision == int(candidate_ref.revision):
            if latest_candidate.get("review_state") != GarbageReviewState.CONFIRMING.value:
                raise ValueError("candidate is no longer awaiting confirmation replay")
        elif candidate_latest_revision == int(candidate_ref.revision) + 1:
            latest_retraction = latest_candidate.get("retraction_claim_ref") or {}
            if (
                latest_candidate.get("review_state") != GarbageReviewState.CONFIRMED.value
                or latest_retraction.get("object_id") != claim_ref.object_id
                or int(latest_retraction.get("revision") or 0) != int(claim_ref.revision or 0) + 1
            ):
                raise ValueError("candidate advanced after confirmation for a different reason")
        else:
            raise ValueError("candidate revision advanced unexpectedly after confirmation")

        self._validate_source_refs(candidate.record_refs)
        latest_claim = self.store.get_payload(claim_ref.object_id)
        target_revision = int(claim_ref.revision or 0)
        latest_claim_revision = int(latest_claim.get("revision") or 0)
        expected_reason = self._expected_reason(candidate)
        if latest_claim_revision == target_revision:
            if latest_claim.get("status") != "active":
                raise ValueError("confirmed Claim target is not active")
        elif latest_claim_revision == target_revision + 1:
            metadata = latest_claim.get("metadata") or {}
            if (
                latest_claim.get("status") != "retracted"
                or metadata.get("revision_mode") != "retract"
                or metadata.get("revision_reason") != expected_reason
                or metadata.get("supersedes_revision") != target_revision
            ):
                raise ValueError("Claim target advanced after confirmation for a different reason")
        else:
            raise ValueError("Claim target revision advanced unexpectedly")
        return candidate, expected_reason

    def retract(
        self,
        *,
        claim_ref: ObjectRef,
        record_refs: Sequence[ObjectRef],
        confirmation_ref: ObjectRef,
        changed_at: datetime,
    ) -> Any:
        """Retract only when a pinned confirmation binds this candidate, Claim, and source set."""
        _candidate, reason = self._load_confirmation(
            confirmation_ref=confirmation_ref,
            claim_ref=claim_ref,
            record_refs=record_refs,
        )
        request = ClaimRevisionRequest(
            target_ref=claim_ref,
            mode="retract",
            reason=reason,
            evidence_refs=(confirmation_ref,),
        )
        return self._revision.apply(request, changed_at=changed_at)

class GarbageReviewService:
    """Durable two-pass semantic review; deliberately contains no keyword classifier.

    The first pass creates a candidate with pinned Claim/Observation references.
    The second pass is supplied as a reviewer callable. Only a validated confirm
    decision reaches Claim retraction. Rejection is auditable and non-destructive.
    """

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        evidence_subject_ids: Sequence[str] | None = None,
    ) -> None:
        self.store = store
        self.index = index
        self.subject_id = str(subject_id).strip()
        allowed = tuple(dict.fromkeys((self.subject_id, *(evidence_subject_ids or ()))))
        self.evidence_subject_ids = frozenset(
            str(item).strip() for item in allowed if str(item).strip()
        )
        if not self.subject_id or not self.evidence_subject_ids:
            raise ValueError("garbage review requires a target subject and evidence subjects")

    def _supported_record_refs(self, claim: Claim) -> frozenset[tuple[str, int]]:
        supported: set[tuple[str, int]] = set()
        for evidence_ref in claim.support_evidence_set_refs:
            if evidence_ref.revision is None:
                raise ValueError("Claim support evidence must pin exact revisions")
            evidence = EvidenceSet.model_validate(
                self.store.get_payload(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                )
            )
            if evidence.subject_id != self.subject_id:
                raise ValueError("Claim evidence set crosses the target Claim subject scope")
            for source_ref in evidence.support_refs:
                if source_ref.revision is None:
                    raise ValueError("Claim support sources must pin exact revisions")
                supported.add((source_ref.object_id, int(source_ref.revision)))
        return frozenset(supported)

    def _validate_candidate_support(
        self,
        candidate: GarbageReviewCandidate,
    ) -> Claim:
        claim = Claim.model_validate(
            self.store.get_payload(
                candidate.target_claim_ref.object_id,
                revision=candidate.target_claim_ref.revision,
            )
        )
        if claim.subject_id != self.subject_id:
            raise ValueError("garbage review candidate target Claim subject mismatch")
        supported = self._supported_record_refs(claim)
        candidate_records = {
            (ref.object_id, int(ref.revision))
            for ref in candidate.record_refs
            if ref.revision is not None
        }
        if (
            len(candidate_records) != len(candidate.record_refs)
            or not candidate_records
            or not candidate_records.issubset(supported)
        ):
            raise ValueError(
                "garbage candidate source is not pinned support evidence for the target Claim"
            )
        return claim

    def submit_candidate(
        self,
        *,
        claim_ref: ObjectRef,
        record_refs: Sequence[ObjectRef],
        candidate_reason: str,
        submitted_at: datetime,
    ) -> ObjectRef:
        if claim_ref.revision is None:
            raise ValueError("claim_ref must pin an exact Claim revision")
        pinned_records = tuple(sorted(
            record_refs,
            key=lambda ref: (ref.object_id, int(ref.revision or 0)),
        ))
        if not pinned_records or any(ref.revision is None for ref in pinned_records):
            raise ValueError("record_refs must contain pinned source revisions")
        if not candidate_reason.strip():
            raise ValueError("candidate_reason must not be blank")
        learned = as_utc(submitted_at, "submitted_at")

        claim_payload = self.store.get_payload(
            claim_ref.object_id, revision=claim_ref.revision
        )
        claim = Claim.model_validate(claim_payload)
        latest_claim = self.store.get_payload(claim_ref.object_id)
        if claim.subject_id != self.subject_id:
            raise ValueError("garbage candidate Claim is outside the configured subject scope")
        if int(latest_claim.get("revision") or 0) != claim_ref.revision:
            raise ValueError("garbage candidate must target the current Claim revision")
        if claim.status != "active":
            raise ValueError("garbage candidate requires an active Claim")

        supported_records = set(self._supported_record_refs(claim))
        for record_ref in pinned_records:
            raw = self.store.get_payload(
                record_ref.object_id, revision=record_ref.revision
            )
            Observation.model_validate(raw)
            if str(raw.get("subject_id") or "") not in self.evidence_subject_ids:
                raise ValueError(
                    "garbage candidate source crosses the configured evidence subject scope"
                )
            if (record_ref.object_id, int(record_ref.revision)) not in supported_records:
                raise ValueError(
                    "garbage candidate source is not pinned support evidence for the target Claim"
                )

        identity = {
            "claim_ref": claim_ref.model_dump(mode="json"),
            "record_refs": [ref.model_dump(mode="json") for ref in pinned_records],
        }
        candidate_id = _stable_id("grc", identity)
        try:
            existing = GarbageReviewCandidate.model_validate(
                self.store.get_payload(candidate_id)
            )
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
        else:
            if (
                existing.target_claim_ref != claim_ref
                or existing.record_refs != list(pinned_records)
                or existing.candidate_reason != candidate_reason.strip()
            ):
                raise ValueError("candidate identity already exists with different content")
            return ObjectRef(object_id=existing.object_id, revision=existing.revision)

        candidate = GarbageReviewCandidate(
            object_id=candidate_id,
            subject_id=self.subject_id,
            learned_at=learned,
            recorded_at=learned,
            created_by="garbage_review:first_pass_candidate",
            target_claim_ref=claim_ref,
            record_refs=list(pinned_records),
            candidate_reason=candidate_reason.strip(),
            review_state=GarbageReviewState.PENDING,
            metadata={"review_protocol": "two_pass_semantic_review_v1"},
        )
        candidate_ref = ObjectRef(object_id=candidate_id, revision=1)
        objects: list[Any] = [candidate]
        edges = [
            ("garbage_review_candidate_targets_claim", claim_ref),
            *[("garbage_review_candidate_targets_record", ref) for ref in pinned_records],
        ]
        for dependency_type, target_ref in edges:
            dependency_id = _stable_id(
                "dep", candidate_id, 1, dependency_type,
                target_ref.object_id, target_ref.revision,
            )
            objects.append(
                Dependency(
                    object_id=dependency_id,
                    subject_id=self.subject_id,
                    learned_at=learned,
                    recorded_at=learned,
                    created_by="garbage_review:candidate_dependency",
                    dependent_ref=candidate_ref,
                    dependency_ref=target_ref,
                    dependency_type=dependency_type,
                )
            )
        operation_key = _stable_id("submit", candidate_id)
        operation = OperationRequest(
            operation_id=f"op_{operation_key}",
            operation_name="cleaning.submit_garbage_review_candidate",
            arguments={
                "candidate_ref": candidate_ref.model_dump(mode="json"),
                "target_claim_ref": claim_ref.model_dump(mode="json"),
                "record_refs": [ref.model_dump(mode="json") for ref in pinned_records],
            },
            expected_world_revision=int(self.store.current_world_revision()),
            reason="submit evidence-pinned semantic garbage review candidate",
            idempotency_key=f"garbage-review-submit:{operation_key}",
            source_class=SourceClass.AI_COGNITION,
        )
        self.store.commit(objects, operation)
        if self.index is not None:
            self.index.catch_up()
        return candidate_ref

    def list_pending_candidates(self) -> tuple[GarbageReviewCandidate, ...]:
        rows = self.store.iter_latest_payloads(
            object_type=ObjectType.GARBAGE_REVIEW_CANDIDATE,
            subject_id=self.subject_id,
        )
        visible: list[GarbageReviewCandidate] = []
        for row in rows:
            try:
                candidate_ref = ObjectRef(
                    object_id=str(row.get("object_id") or ""),
                    revision=int(row.get("revision") or 0),
                )
                candidate = self.get_candidate(candidate_ref)
            except (StoreError, ValueError):
                # A malformed or forged durable candidate must never be offered
                # to the reviewer merely because it was inserted below this service.
                continue
            if candidate.review_state not in {
                GarbageReviewState.PENDING,
                GarbageReviewState.CONFIRMING,
            }:
                continue
            # AI-Self Claims share one subject id, but their source evidence is
            # scoped to the initiating user. Never surface another user's review
            # candidate merely because its target Claim belongs to AI Self.
            source_subjects = {
                str(self.store.get_payload(ref.object_id, revision=ref.revision).get("subject_id") or "")
                for ref in candidate.record_refs
            }
            if source_subjects.issubset(self.evidence_subject_ids):
                visible.append(candidate)
        return tuple(visible)

    def get_candidate(self, candidate_ref: ObjectRef) -> GarbageReviewCandidate:
        if candidate_ref.revision is None:
            raise ValueError("candidate_ref must pin an exact candidate revision")
        payload = self.store.get_payload(
            candidate_ref.object_id, revision=candidate_ref.revision
        )
        candidate = GarbageReviewCandidate.model_validate(payload)
        if candidate.subject_id != self.subject_id:
            raise ValueError("garbage review candidate crosses the configured subject scope")
        target_payload = self.store.get_payload(
            candidate.target_claim_ref.object_id,
            revision=candidate.target_claim_ref.revision,
        )
        target_claim = Claim.model_validate(target_payload)
        if target_claim.subject_id != self.subject_id:
            raise ValueError("garbage review candidate target Claim subject mismatch")
        supported_records = self._supported_record_refs(target_claim)
        for ref in candidate.record_refs:
            raw = self.store.get_payload(ref.object_id, revision=ref.revision)
            Observation.model_validate(raw)
            if str(raw.get("subject_id") or "") not in self.evidence_subject_ids:
                raise ValueError(
                    "garbage candidate source crosses the configured evidence subject scope"
                )
            if (ref.object_id, int(ref.revision)) not in supported_records:
                raise ValueError(
                    "garbage candidate source is not pinned support evidence for the target Claim"
                )
        return candidate

    def review_payload(self, candidate_ref: ObjectRef) -> dict[str, Any]:
        candidate = self.get_candidate(candidate_ref)
        claim_payload = self.store.get_payload(
            candidate.target_claim_ref.object_id,
            revision=candidate.target_claim_ref.revision,
        )
        claim = Claim.model_validate(claim_payload)
        records: list[dict[str, Any]] = []
        for ref in candidate.record_refs:
            raw = self.store.get_payload(ref.object_id, revision=ref.revision)
            observation = Observation.model_validate(raw)
            encoded = observation.model_dump(mode="json")
            records.append({
                "ref": ref.model_dump(mode="json"),
                "source_kind": observation.source_kind,
                "modality": observation.modality,
                "occurred": encoded.get("occurred"),
                "value": encoded.get("value"),
                "unit": observation.unit,
                "data_quality": encoded.get("data_quality"),
            })
        return {
            "candidate_ref": candidate_ref.model_dump(mode="json"),
            "candidate_reason": candidate.candidate_reason,
            "target_claim": {
                "ref": candidate.target_claim_ref.model_dump(mode="json"),
                "content": claim.content,
                "claim_type": claim.claim_type.value,
                "knowledge_state": claim.knowledge_state.value,
                "confidence": claim.confidence,
            },
            "source_records": records,
        }

    def _commit_candidate_revision(self, candidate: GarbageReviewCandidate) -> None:
        latest = self.store.get_payload(candidate.object_id)
        if int(latest.get("revision") or 0) + 1 != candidate.revision:
            raise ValueError("garbage review candidate revision is stale")
        operation_key = _stable_id(
            "review",
            candidate.object_id,
            candidate.revision,
            candidate.review_state.value,
            candidate.review_reason,
            candidate.reviewer_id,
            candidate.reviewed_at.isoformat() if candidate.reviewed_at else None,
        )
        operation = OperationRequest(
            operation_id=f"op_{operation_key}",
            operation_name="cleaning.review_garbage_review_candidate",
            arguments={
                "candidate_ref": {
                    "object_id": candidate.object_id,
                    "revision": candidate.revision,
                },
                "review_state": candidate.review_state.value,
                "review_reason": candidate.review_reason,
                "reviewer_id": candidate.reviewer_id,
            },
            expected_world_revision=int(self.store.current_world_revision()),
            reason=f"record garbage review state {candidate.review_state.value}",
            idempotency_key=f"garbage-review:{operation_key}",
            source_class=SourceClass.AI_COGNITION,
        )
        candidate_ref = ObjectRef(
            object_id=candidate.object_id,
            revision=candidate.revision,
        )
        dependency_targets = [
            ("garbage_review_candidate_targets_claim", candidate.target_claim_ref),
            *[
                ("garbage_review_candidate_targets_record", ref)
                for ref in candidate.record_refs
            ],
        ]
        if candidate.review_state is GarbageReviewState.CONFIRMED:
            assert candidate.retraction_claim_ref is not None
            dependency_targets.append((
                "garbage_review_candidate_confirmed_by_retraction",
                candidate.retraction_claim_ref,
            ))
        dependencies = [
            Dependency(
                object_id=_stable_id(
                    "dep", candidate.object_id, candidate.revision,
                    dependency_type, target_ref.object_id, target_ref.revision,
                ),
                subject_id=self.subject_id,
                learned_at=candidate.learned_at,
                recorded_at=candidate.recorded_at,
                created_by="garbage_review:revision_dependency",
                dependent_ref=candidate_ref,
                dependency_ref=target_ref,
                dependency_type=dependency_type,
            )
            for dependency_type, target_ref in dependency_targets
        ]
        self.store.commit([candidate, *dependencies], operation)
        if self.index is not None:
            self.index.catch_up()

    def review_candidate(
        self,
        *,
        candidate_ref: ObjectRef,
        decision: Literal["confirm", "reject"],
        reason: str | None,
        reviewed_at: datetime,
        reviewer_id: str = "resident_ai",
    ) -> GarbageReviewCandidate:
        if candidate_ref.revision is None:
            raise ValueError("candidate_ref must pin an exact candidate revision")
        if decision not in {"confirm", "reject"}:
            raise ValueError("decision must be confirm or reject")
        if not reviewer_id.strip():
            raise ValueError("reviewer_id must not be blank")
        current = GarbageReviewCandidate.model_validate(
            self.store.get_payload(candidate_ref.object_id)
        )
        if current.subject_id != self.subject_id:
            raise ValueError("garbage review candidate crosses the configured subject scope")
        # Direct review_candidate callers must receive the same validation as the
        # model-mediated path, including resumed CONFIRMING candidates.
        self.get_candidate(
            ObjectRef(object_id=current.object_id, revision=current.revision)
        )

        if current.review_state is GarbageReviewState.PENDING and decision == "confirm":
            target_latest = self.store.get_payload(current.target_claim_ref.object_id)
            if (
                int(target_latest.get("revision") or 0) != current.target_claim_ref.revision
                or target_latest.get("status") != "active"
            ):
                raise ValueError(
                    "candidate target Claim changed; leave the candidate pending for a fresh review"
                )

        if current.review_state in {
            GarbageReviewState.CONFIRMED,
            GarbageReviewState.REJECTED,
        }:
            expected = (
                "confirm" if current.review_state is GarbageReviewState.CONFIRMED
                else "reject"
            )
            if decision != expected:
                raise ValueError("candidate already has the opposite terminal decision")
            if reason is not None and reason.strip() != current.review_reason:
                raise ValueError("terminal review decision is immutable")
            return current

        if current.review_state is GarbageReviewState.PENDING:
            if candidate_ref.revision != current.revision:
                raise ValueError("pending candidate reference is stale")
            if reason is None or not reason.strip():
                raise ValueError("semantic review decision requires a nonblank reason")
            reviewed = as_utc(reviewed_at, "reviewed_at")
            next_state = (
                GarbageReviewState.CONFIRMING
                if decision == "confirm"
                else GarbageReviewState.REJECTED
            )
            intent = GarbageReviewCandidate.model_validate({
                **current.model_dump(mode="python"),
                "revision": current.revision + 1,
                "learned_at": reviewed,
                "recorded_at": reviewed,
                "review_state": next_state,
                "review_reason": reason.strip(),
                "reviewer_id": reviewer_id.strip(),
                "reviewed_at": reviewed,
            })
            self._commit_candidate_revision(intent)
            current = intent
        else:
            if current.review_state is not GarbageReviewState.CONFIRMING:
                raise ValueError(f"unsupported garbage review state: {current.review_state}")
            if decision != "confirm":
                raise ValueError("a confirming candidate cannot switch to rejection")
            if reason is not None and reason.strip() != current.review_reason:
                raise ValueError("confirming review reason is immutable")
            if candidate_ref.revision not in {current.revision - 1, current.revision}:
                raise ValueError("confirming candidate reference is stale")

        if current.review_state is GarbageReviewState.REJECTED:
            return current

        target_latest = self.store.get_payload(current.target_claim_ref.object_id)
        target_revision = int(current.target_claim_ref.revision or 0)
        expected_reason = (
            f"garbage review candidate {current.object_id}: {current.review_reason}"
        )
        latest_revision = int(target_latest.get("revision") or 0)
        if latest_revision == target_revision:
            if target_latest.get("status") != "active":
                raise ValueError("candidate target Claim is no longer active; refusing retraction")
        elif latest_revision == target_revision + 1:
            metadata = target_latest.get("metadata") or {}
            if (
                target_latest.get("status") != "retracted"
                or metadata.get("revision_mode") != "retract"
                or metadata.get("revision_reason") != expected_reason
                or metadata.get("supersedes_revision") != target_revision
            ):
                raise ValueError(
                    "candidate target Claim advanced for a different reason; refusing replay"
                )
        else:
            raise ValueError("candidate target Claim advanced unexpectedly; refusing retraction")

        retraction = GarbageRetractionService(
            store=self.store,
            index=self.index,
            subject_id=self.subject_id,
            evidence_subject_ids=tuple(self.evidence_subject_ids),
        )
        confirmation_ref = retraction.record_confirmation(
            candidate_ref=ObjectRef(
                object_id=current.object_id,
                revision=current.revision,
            )
        )
        receipt = retraction.retract(
            claim_ref=current.target_claim_ref,
            record_refs=current.record_refs,
            confirmation_ref=confirmation_ref,
            changed_at=current.reviewed_at,
        )
        reviewed_at = as_utc(current.reviewed_at, "reviewed_at")
        # The final CONFIRMED receipt is committed after the Claim retraction.
        # Give this audit revision a strictly later knowledge time so its pinned
        # retraction Claim@N+1 is visible under WorldStore's learned_at cutoff.
        confirmed_at = reviewed_at + timedelta(microseconds=1)
        confirmed = GarbageReviewCandidate.model_validate({
            **current.model_dump(mode="python"),
            "revision": current.revision + 1,
            "learned_at": confirmed_at,
            "recorded_at": confirmed_at,
            "review_state": GarbageReviewState.CONFIRMED,
            "retraction_claim_ref": ObjectRef(
                object_id=receipt.claim_id,
                revision=receipt.new_revision,
            ),
        })
        self._commit_candidate_revision(confirmed)
        return confirmed

    def review_candidate_with_model(
        self,
        *,
        candidate_ref: ObjectRef,
        reviewer: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        reviewed_at: datetime,
        reviewer_id: str = "resident_ai",
    ) -> GarbageReviewCandidate:
        """Review pending candidates once; resume confirming intents without another model call."""
        if candidate_ref.revision is None:
            raise ValueError("candidate_ref must pin an exact candidate revision")
        # Always inspect the latest candidate state. A prior call may already have
        # durably stored CONFIRMING while the caller only knows the original ref.
        latest = GarbageReviewCandidate.model_validate(
            self.store.get_payload(candidate_ref.object_id)
        )
        if latest.subject_id != self.subject_id:
            raise ValueError("garbage review candidate crosses the configured subject scope")
        if latest.review_state in {
            GarbageReviewState.CONFIRMED,
            GarbageReviewState.REJECTED,
        }:
            return latest
        if latest.review_state is GarbageReviewState.CONFIRMING:
            # The model verdict and reason are already durable. Recovery is pure
            # local replay and must not incur another provider call.
            return self.review_candidate(
                candidate_ref=candidate_ref,
                decision="confirm",
                reason=latest.review_reason,
                reviewed_at=latest.reviewed_at,
                reviewer_id=latest.reviewer_id or reviewer_id,
            )
        if candidate_ref.revision != latest.revision:
            raise ValueError("pending garbage review candidate reference is stale")
        payload = self.review_payload(candidate_ref)
        result = reviewer(payload)
        if not isinstance(result, Mapping) or set(result) != {"decision", "reason"}:
            raise ValueError("garbage reviewer must return exactly decision and reason")
        decision = str(result["decision"]).strip()
        reason = str(result["reason"]).strip()
        if decision not in {"confirm", "reject"} or not reason:
            raise ValueError("garbage reviewer output must contain confirm/reject and a reason")
        return self.review_candidate(
            candidate_ref=candidate_ref,
            decision=decision,  # type: ignore[arg-type]
            reason=reason,
            reviewed_at=reviewed_at,
            reviewer_id=reviewer_id,
        )


def current_claim_ref(store: SQLiteWorldStore, claim_id: str) -> ObjectRef:
    """Return the current pinned revision of a Claim."""
    payload = store.get_payload(claim_id)
    return ObjectRef(object_id=claim_id, revision=int(payload.get("revision") or 1))
