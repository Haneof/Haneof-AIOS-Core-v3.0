"""Forward-only cognition revision and dependency propagation for AIOS v3.0.

History is immutable. A correction creates a new revision of the same Claim object.
Objects that still depend on the exact superseded revision are not silently rewritten;
their current revisions are marked review-required so current retrieval cannot keep
treating the old cognition as settled truth.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.base import WorldObject
from aios_core.contracts.enums import (
    KnowledgeState,
    ObjectType,
    SourceClass,
    ErrorCode,
)
from aios_core.contracts.models import Claim, Dependency, EvidenceCoverage, EvidenceSet
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, as_utc
from aios_core.policy.evidence import CognitionEvidencePolicy
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.idempotency import (
    canonical_json_dumps,
    canonical_request_identity,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError

from .propagation import plan_invalidation

RevisionMode = Literal["revise", "retract"]

STATUS_ACTIVE = "active"
STATUS_RETRACTED = "retracted"
STATUS_REVIEW_REQUIRED = "stale_review_required"


class ClaimRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_ref: ObjectRef
    mode: RevisionMode
    reason: str = Field(min_length=1)
    evidence_refs: tuple[ObjectRef, ...] = Field(min_length=1)
    replacement_content: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    valid_time: TemporalExtent | None = None
    unknown_items: tuple[str, ...] | None = None
    counter_evidence_refs: tuple[ObjectRef, ...] = ()

    @model_validator(mode="after")
    def validate_request(self) -> "ClaimRevisionRequest":
        if self.target_ref.revision is None:
            raise ValueError("target_ref must pin an exact Claim revision")
        if not self.reason.strip():
            raise ValueError("reason must not be blank")
        for ref in self.evidence_refs:
            if ref.revision is None:
                raise ValueError("revision evidence must pin exact revisions")
        for ref in self.counter_evidence_refs:
            if ref.revision is None:
                raise ValueError("revision counter evidence must pin exact revisions")
        if self.mode == "revise" and not (self.replacement_content or "").strip():
            raise ValueError("revise requires replacement_content")
        if self.unknown_items is not None and any(not item.strip() for item in self.unknown_items):
            raise ValueError("unknown_items must not contain blank values")
        if self.mode == "retract":
            if self.valid_time is not None:
                raise ValueError("retract must not carry valid_time")
            if self.unknown_items is not None:
                raise ValueError("retract must not carry unknown_items")
            if self.counter_evidence_refs:
                raise ValueError(
                    "retract must not carry counter_evidence_refs; use evidence_refs as counter"
                )
            if self.replacement_content is not None and self.replacement_content.strip():
                raise ValueError("retract must not carry replacement_content")
        return self


@dataclass(frozen=True, slots=True)
class ClaimRevisionReceipt:
    claim_id: str
    previous_revision: int
    new_revision: int
    mode: str
    evidence_set_id: str
    stale_refs: tuple[tuple[str, int], ...]
    skipped_already_advanced_refs: tuple[tuple[str, int], ...]
    world_revision: int


def _stable_id(prefix: str, *parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


class CognitionRevisionService:
    """Revise/retract a Claim and propagate review-required state downstream."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        evidence_subject_ids: Sequence[str] | None = None,
        evidence_policy: CognitionEvidencePolicy | None = None,
    ) -> None:
        self.store = store
        self.index = index
        self.subject_id = subject_id
        allowed = tuple(evidence_subject_ids or (subject_id,))
        self.evidence_subject_ids = frozenset(
            str(item).strip() for item in allowed if str(item).strip()
        )
        if not self.evidence_subject_ids:
            raise ValueError("evidence_subject_ids must contain at least one subject")
        # C15-RCC-EVIDENCE-POLICY-001: structural, never optional. See
        # CognitionWritebackService.__init__ for the same contract.
        self.evidence_policy = evidence_policy or CognitionEvidencePolicy(
            store=store,
            index=index,
            subject_id=self.subject_id,
            allowed_subject_ids=tuple(self.evidence_subject_ids),
        )
        # Lazy import avoids a package-init cycle: aios_core.cleaning imports
        # its review pipeline, which itself imports this revision service.
        from aios_core.cleaning.admission import GarbageSourceAdmission

        self.source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=self.evidence_subject_ids,
            summary_subject_ids=self.evidence_subject_ids,
        )

    def apply(
        self,
        request: ClaimRevisionRequest,
        *,
        changed_at: datetime,
    ) -> ClaimRevisionReceipt:
        changed = as_utc(changed_at, "changed_at")
        current_world_revision = int(self.store.current_world_revision())
        target = request.target_ref
        # A revision decision cannot target a Claim that was not yet known
        # at that decision's historical knowledge cutoff.
        old_payload = self.store.get_payload(
            target.object_id,
            revision=target.revision,
            knowledge_cutoff=changed,
        )
        if old_payload.get("object_type") != ObjectType.CLAIM.value:
            raise ValueError("target_ref must point to a Claim")

        # The operation identity is derived from the PINNED target revision only,
        # so an identical recovered replay keeps the original durable identity even
        # though the first application already advanced the current revision. This
        # probe must run before the "only the current revision" guard below, which
        # is exactly the guard a legitimate replay would otherwise trip.
        operation_key = _stable_id(
            "revision",
            target.object_id,
            target.revision,
            request.mode,
            changed.isoformat(),
        )
        operation = OperationRequest(
            operation_id=f"op_{operation_key}",
            operation_name=f"cognition.{request.mode}_claim",
            arguments={
                "target": {
                    "object_id": target.object_id,
                    "revision": target.revision,
                },
                "mode": request.mode,
                "reason": request.reason,
                # `stale_count` is derived from the CURRENT dependency graph, so it
                # must not enter the fingerprinted arguments: the complete
                # canonical request carries request identity instead.
                "canonical_request_sha256": canonical_request_identity(
                    f"cognition.{request.mode}_claim",
                    request.model_dump(mode="json"),
                    changed.isoformat(),
                ),
            },
            expected_world_revision=current_world_revision,
            reason=(
                f"forward-only Claim {request.mode} with dependency propagation"
            ),
            idempotency_key=f"cognition-revision:{operation_key}",
            source_class=SourceClass.AI_COGNITION,
        )
        replay = self.store.replay_exact_operation(operation)
        if replay is not None:
            if self.index is not None:
                self.index.catch_up()
            marker = target.model_dump(mode="json")
            replayed_stale: list[tuple[str, int]] = []
            for object_id, revision in replay.object_refs:
                if str(object_id) == target.object_id or int(revision) < 2:
                    continue
                try:
                    raw = self.store.get_payload(str(object_id), revision=int(revision))
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise
                    continue
                markers = list((raw.get("metadata") or {}).get("stale_due_to_refs") or [])
                if marker in markers:
                    replayed_stale.append((str(object_id), int(revision) - 1))
            # `skipped_already_advanced_refs` reports refs the propagation planner
            # deliberately did NOT write, so there is no durable trace of it. An
            # exact replay performs no planning and reports none.
            return ClaimRevisionReceipt(
                claim_id=target.object_id,
                previous_revision=int(target.revision),
                new_revision=int(target.revision) + 1,
                mode=request.mode,
                evidence_set_id=_stable_id(
                    "evs_revision",
                    target.object_id,
                    target.revision,
                    request.mode,
                    tuple(
                        (ref.object_id, ref.revision) for ref in request.evidence_refs
                    ),
                    changed.isoformat(),
                ),
                stale_refs=tuple(replayed_stale),
                skipped_already_advanced_refs=(),
                world_revision=replay.world_revision,
            )

        latest_payload = self.store.get_payload(target.object_id)
        if int(latest_payload["revision"]) != int(target.revision):
            raise ValueError(
                "only the current Claim revision may be revised/retracted; "
                "inspect the latest revision first"
            )
        old_claim = Claim.model_validate(old_payload)
        if old_claim.subject_id != self.subject_id:
            raise ValueError(
                "revision target crosses the runtime subject scope: "
                f"{old_claim.subject_id!r} != {self.subject_id!r}"
            )
        if old_claim.status == STATUS_RETRACTED:
            raise ValueError(f"Claim is already retracted: status={old_claim.status!r}")
        # stale_review_required is intentionally revisable: propagation marks a
        # dependent for model review, and the resident AI must be able to replace
        # that stale revision with a new active understanding.

        # Subject isolation is checked first so cross-user refs keep reporting the
        # precise isolation violation rather than a generic closure failure.
        for ref in request.evidence_refs:
            evidence_payload = self.store.get_payload(
                ref.object_id,
                revision=ref.revision,
                knowledge_cutoff=changed,
            )
            evidence_subject = str(evidence_payload.get("subject_id") or "")
            if evidence_subject not in self.evidence_subject_ids:
                raise ValueError(
                    "revision evidence crosses the allowed subject scope: "
                    f"{ref.object_id}@{ref.revision} belongs to {evidence_subject!r}"
                )

        for ref in request.counter_evidence_refs:
            evidence_payload = self.store.get_payload(
                ref.object_id,
                revision=ref.revision,
                knowledge_cutoff=changed,
            )
            evidence_subject = str(evidence_payload.get("subject_id") or "")
            if evidence_subject not in self.evidence_subject_ids:
                raise ValueError(
                    "revision counter evidence crosses the allowed subject scope: "
                    f"{ref.object_id}@{ref.revision} belongs to {evidence_subject!r}"
                )

        self.evidence_policy.validate(
            request.evidence_refs,
            operation=f"cognition_revision.{request.mode}",
            knowledge_cutoff=changed,
        )
        if request.counter_evidence_refs:
            self.evidence_policy.validate(
                request.counter_evidence_refs,
                operation=f"cognition_revision.{request.mode}:counter_evidence",
                knowledge_cutoff=changed,
            )

        # Only revise.evidence_refs become positive support for the new Claim.
        # counter_evidence_refs remain a separately labeled negative channel.
        # For retract, evidence_refs themselves become counter evidence, including
        # confirmed garbage records used by GarbageReviewService; gating those
        # would make the garbage-retraction operation self-blocking.
        if request.mode == "revise":
            for ref in request.evidence_refs:
                payload = self.store.get_payload(
                    ref.object_id,
                    revision=ref.revision,
                    knowledge_cutoff=changed,
                )
                if not self.source_admission.is_admitted(
                    ref.object_id,
                    str(payload.get("object_type") or ""),
                    payload,
                    knowledge_cutoff=changed,
                ):
                    raise ValueError(
                        "revision positive evidence rejected by source admission policy: "
                        f"{ref.object_id}@{ref.revision}"
                    )

        evidence_set_id = _stable_id(
            "evs_revision",
            target.object_id,
            target.revision,
            request.mode,
            tuple((ref.object_id, ref.revision) for ref in request.evidence_refs),
            changed.isoformat(),
        )
        evidence_set = EvidenceSet(
            object_id=evidence_set_id,
            subject_id=old_claim.subject_id,
            learned_at=changed,
            recorded_at=changed,
            created_by="cognition_revision:evidence",
            purpose=f"{request.mode} Claim {target.object_id}@{target.revision}",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=changed,
                world_revision=current_world_revision,
            ),
            member_refs=list(request.evidence_refs),
            support_refs=list(request.evidence_refs) if request.mode == "revise" else [],
            counter_refs=list(request.evidence_refs) if request.mode == "retract" else [],
            selection_method="resident_model_selected_revision_evidence",
            coverage=EvidenceCoverage(
                expected_count=len(request.evidence_refs),
                observed_count=len(request.evidence_refs),
                coverage_ratio=1.0,
            ),
            metadata={
                "dimension": old_claim.metadata.get("dimension"),
                **{
                    key: old_claim.metadata[key]
                    for key in ("ai_world", "ai_domain")
                    if key in old_claim.metadata
                },
                "revision_mode": request.mode,
                "target_ref": {
                    "object_id": target.object_id,
                    "revision": target.revision,
                },
            },
        )
        evidence_ref = ObjectRef(object_id=evidence_set_id, revision=1)

        new_revision = int(old_claim.revision) + 1
        counter_evidence_set = None
        counter_evidence_ref = None
        if request.counter_evidence_refs:
            counter_evidence_set_id = _stable_id(
                "evs_revision_counter",
                target.object_id,
                target.revision,
                new_revision,
                tuple((ref.object_id, ref.revision) for ref in request.counter_evidence_refs),
                changed.isoformat(),
            )
            counter_evidence_set = EvidenceSet(
                object_id=counter_evidence_set_id,
                subject_id=old_claim.subject_id,
                learned_at=changed,
                recorded_at=changed,
                created_by="cognition_revision:counter_evidence",
                purpose=f"counter evidence for revised Claim {target.object_id}@{target.revision}",
                knowledge_window=KnowledgeWindow(
                    knowledge_cutoff=changed,
                    world_revision=current_world_revision,
                ),
                member_refs=list(request.counter_evidence_refs),
                counter_refs=list(request.counter_evidence_refs),
                selection_method="resident_model_selected_revision_counter_evidence",
                coverage=EvidenceCoverage(
                    expected_count=len(request.counter_evidence_refs),
                    observed_count=len(request.counter_evidence_refs),
                    coverage_ratio=1.0,
                ),
                metadata={
                    "dimension": old_claim.metadata.get("dimension"),
                    **{
                        key: old_claim.metadata[key]
                        for key in ("ai_world", "ai_domain")
                        if key in old_claim.metadata
                    },
                    "revision_mode": request.mode,
                    "target_ref": {
                        "object_id": target.object_id,
                        "revision": target.revision,
                    },
                },
            )
            counter_evidence_ref = ObjectRef(object_id=counter_evidence_set_id, revision=1)

        metadata = dict(old_claim.metadata)
        metadata.update(
            {
                "revision_mode": request.mode,
                "revision_reason": request.reason.strip(),
                "supersedes_revision": int(old_claim.revision),
                "revision_evidence_set_ref": {
                    "object_id": evidence_set_id,
                    "revision": 1,
                },
            }
        )

        if request.mode == "revise":
            counter_evidence_set_refs = list(old_claim.counter_evidence_set_refs)
            if counter_evidence_ref is not None:
                counter_evidence_set_refs.append(counter_evidence_ref)

            new_claim = Claim(
                **{
                    **old_claim.model_dump(mode="python", round_trip=True),
                    "revision": new_revision,
                    "content": request.replacement_content.strip(),
                    "confidence": (
                        old_claim.confidence
                        if request.confidence is None
                        else request.confidence
                    ),
                    "valid_time": (
                        old_claim.valid_time
                        if request.valid_time is None
                        else request.valid_time
                    ),
                    "unknown_items": (
                        old_claim.unknown_items
                        if request.unknown_items is None
                        else list(request.unknown_items)
                    ),
                    "status": STATUS_ACTIVE,
                    "knowledge_state": old_claim.knowledge_state,
                    "support_evidence_set_refs": [evidence_ref],
                    "counter_evidence_set_refs": counter_evidence_set_refs,
                    "learned_at": changed,
                    "recorded_at": changed,
                    "asserted_at": changed,
                    "metadata": metadata,
                }
            )
        else:
            new_claim = Claim(
                **{
                    **old_claim.model_dump(mode="python", round_trip=True),
                    "revision": new_revision,
                    "status": STATUS_RETRACTED,
                    "knowledge_state": KnowledgeState.CONFLICT,
                    "confidence": 0.0 if request.confidence is None else request.confidence,
                    "counter_evidence_set_refs": [
                        *old_claim.counter_evidence_set_refs,
                        evidence_ref,
                    ],
                    "learned_at": changed,
                    "recorded_at": changed,
                    "asserted_at": changed,
                    "metadata": metadata,
                }
            )

        objects: list[WorldObject] = [evidence_set]
        if counter_evidence_set is not None:
            objects.append(counter_evidence_set)
        objects.append(new_claim)

        claim_dep = Dependency(
            object_id=_stable_id(
                "dep",
                target.object_id,
                new_revision,
                evidence_set_id,
                1,
            ),
            subject_id=old_claim.subject_id,
            learned_at=changed,
            recorded_at=changed,
            created_by="cognition_revision:dependency",
            dependent_ref=ObjectRef(object_id=target.object_id, revision=new_revision),
            dependency_ref=evidence_ref,
            dependency_type=f"claim_{request.mode}_uses_evidence_set",
        )
        objects.append(claim_dep)

        if counter_evidence_set is not None and counter_evidence_ref is not None:
            counter_claim_dep = Dependency(
                object_id=_stable_id(
                    "dep",
                    target.object_id,
                    new_revision,
                    counter_evidence_set.object_id,
                    1,
                ),
                subject_id=old_claim.subject_id,
                learned_at=changed,
                recorded_at=changed,
                created_by="cognition_revision:dependency",
                dependent_ref=ObjectRef(object_id=target.object_id, revision=new_revision),
                dependency_ref=counter_evidence_ref,
                dependency_type="claim_uses_evidence_set",
            )
            objects.append(counter_claim_dep)

            for ref in request.counter_evidence_refs:
                objects.append(
                    Dependency(
                        object_id=_stable_id(
                            "dep",
                            counter_evidence_set.object_id,
                            1,
                            ref.object_id,
                            ref.revision,
                        ),
                        subject_id=old_claim.subject_id,
                        learned_at=changed,
                        recorded_at=changed,
                        created_by="cognition_revision:dependency",
                        dependent_ref=counter_evidence_ref,
                        dependency_ref=ref,
                        dependency_type="revision_evidence_set_contains_source",
                    )
                )

        for ref in request.evidence_refs:
            objects.append(
                Dependency(
                    object_id=_stable_id(
                        "dep",
                        evidence_set_id,
                        1,
                        ref.object_id,
                        ref.revision,
                    ),
                    subject_id=old_claim.subject_id,
                    learned_at=changed,
                    recorded_at=changed,
                    created_by="cognition_revision:dependency",
                    dependent_ref=evidence_ref,
                    dependency_ref=ref,
                    dependency_type="revision_evidence_set_contains_source",
                )
            )

        invalidation = plan_invalidation(
            self.store, changed_ref=target, changed_at=changed,
            reason=f"upstream Claim {target.object_id}@{target.revision} was {request.mode}d: {request.reason.strip()}",
            subject_ids=tuple(self.evidence_subject_ids | {self.subject_id}),
        )
        objects.extend(invalidation.objects)
        stale_refs = invalidation.stale_refs
        skipped = invalidation.skipped_refs

        result = self.store.commit(objects, operation)
        if self.index is not None:
            self.index.catch_up()

        return ClaimRevisionReceipt(
            claim_id=target.object_id,
            previous_revision=int(target.revision),
            new_revision=new_revision,
            mode=request.mode,
            evidence_set_id=evidence_set_id,
            stale_refs=tuple(stale_refs),
            skipped_already_advanced_refs=tuple(skipped),
            world_revision=result.world_revision,
        )
