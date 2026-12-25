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
from aios_core.contracts.time import as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
from aios_core.storage.idempotency import canonical_json_dumps
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


def _stable_id(prefix: str, *parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


class GarbageRetractionService:
    """Retract cognition only after a confirmed, evidence-pinned review."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        evidence_subject_ids: Sequence[str] | None = None,
    ) -> None:
        self._revision = CognitionRevisionService(
            store=store,
            index=index,
            subject_id=subject_id,
            evidence_subject_ids=evidence_subject_ids,
        )

    def retract(
        self,
        *,
        claim_ref: ObjectRef,
        record_ref: ObjectRef | None = None,
        record_refs: Sequence[ObjectRef] | None = None,
        reason: str,
        changed_at: datetime,
    ) -> Any:
        """Retract the Claim with one or more exact source revisions as counter-evidence."""
        if record_ref is not None and record_refs is not None:
            raise ValueError("provide record_ref or record_refs, not both")
        if record_refs is not None:
            pinned_records = tuple(record_refs)
        elif record_ref is not None:
            pinned_records = (record_ref,)
        else:
            pinned_records = ()
        if not pinned_records or any(ref.revision is None for ref in pinned_records):
            raise ValueError("retraction requires pinned source record references")
        request = ClaimRevisionRequest(
            target_ref=claim_ref,
            mode="retract",
            reason=reason,
            evidence_refs=pinned_records,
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

        receipt = GarbageRetractionService(
            store=self.store,
            index=self.index,
            subject_id=self.subject_id,
            evidence_subject_ids=tuple(self.evidence_subject_ids),
        ).retract(
            claim_ref=current.target_claim_ref,
            record_refs=current.record_refs,
            reason=expected_reason,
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
