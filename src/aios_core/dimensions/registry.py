"""AI-proposed dimension registration and lifecycle for AIOS v3.0.

The resident model decides whether a new observation axis is meaningful. This module
only enforces durable evidence, exact identity, legal lifecycle transitions and
resource-safe bookkeeping. It deliberately contains no "2 domains / 3 days / 70%"
semantic promotion gate.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.enums import (
    ErrorCode,
    DimensionLifecycle,
    MaintenanceClass,
    ObjectType,
    SourceClass,
)
from aios_core.contracts.models import (
    Dependency,
    DimensionDefinition,
    DimensionDerivation,
    EvidenceCoverage,
    EvidenceSet,
)
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.idempotency import (
    canonical_json_dumps,
    canonical_request_identity,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


_TERMINAL = {
    DimensionLifecycle.MERGED,
    DimensionLifecycle.SPLIT,
    DimensionLifecycle.REJECTED,
    DimensionLifecycle.ARCHIVED,
}

_ALLOWED_TRANSITIONS: Mapping[DimensionLifecycle, frozenset[DimensionLifecycle]] = {
    DimensionLifecycle.CANDIDATE: frozenset({
        DimensionLifecycle.TRIAL,
        DimensionLifecycle.REVISED,
        DimensionLifecycle.REJECTED,
    }),
    DimensionLifecycle.TRIAL: frozenset({
        DimensionLifecycle.ACTIVE,
        DimensionLifecycle.REVISED,
        DimensionLifecycle.REJECTED,
        DimensionLifecycle.DORMANT,
    }),
    DimensionLifecycle.ACTIVE: frozenset({
        DimensionLifecycle.LOW_ACTIVITY,
        DimensionLifecycle.DORMANT,
        DimensionLifecycle.MERGED,
        DimensionLifecycle.SPLIT,
        DimensionLifecycle.REVISED,
        DimensionLifecycle.ARCHIVED,
    }),
    DimensionLifecycle.LOW_ACTIVITY: frozenset({
        DimensionLifecycle.ACTIVE,
        DimensionLifecycle.DORMANT,
        DimensionLifecycle.MERGED,
        DimensionLifecycle.REVISED,
        DimensionLifecycle.ARCHIVED,
    }),
    DimensionLifecycle.DORMANT: frozenset({
        DimensionLifecycle.REACTIVATED,
        DimensionLifecycle.MERGED,
        DimensionLifecycle.ARCHIVED,
    }),
    DimensionLifecycle.REACTIVATED: frozenset({
        DimensionLifecycle.ACTIVE,
        DimensionLifecycle.DORMANT,
    }),
    DimensionLifecycle.REVISED: frozenset({
        DimensionLifecycle.TRIAL,
        DimensionLifecycle.ACTIVE,
        DimensionLifecycle.DORMANT,
        DimensionLifecycle.ARCHIVED,
    }),
    DimensionLifecycle.MERGED: frozenset(),
    DimensionLifecycle.SPLIT: frozenset(),
    DimensionLifecycle.REJECTED: frozenset(),
    DimensionLifecycle.ARCHIVED: frozenset(),
}


class DimensionProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_key: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    data_shape: str = Field(min_length=1)
    evidence_refs: tuple[ObjectRef, ...] = Field(min_length=1)
    why_existing_dimensions_are_insufficient: str = Field(min_length=1)
    continuity_rationale: str = Field(min_length=1)
    user_value_rationale: str = Field(min_length=1)
    maintenance_cost_rationale: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    update_method: str | None = None
    expected_value: str | None = None

    @model_validator(mode="after")
    def validate_request(self) -> "DimensionProposalRequest":
        for name in (
            "dimension_key",
            "name",
            "description",
            "data_shape",
            "why_existing_dimensions_are_insufficient",
            "continuity_rationale",
            "user_value_rationale",
            "maintenance_cost_rationale",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must not be blank")
        if not self.dimension_key.startswith("dim:"):
            raise ValueError("dimension_key must start with 'dim:'")
        for ref in self.evidence_refs:
            if ref.revision is None:
                raise ValueError("dimension proposal evidence must pin exact revisions")
        return self


class DimensionTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_ref: ObjectRef
    new_lifecycle: DimensionLifecycle
    reason: str = Field(min_length=1)
    evidence_refs: tuple[ObjectRef, ...] = Field(min_length=1)
    related_dimension_refs: tuple[ObjectRef, ...] = ()

    @model_validator(mode="after")
    def validate_request(self) -> "DimensionTransitionRequest":
        if self.dimension_ref.revision is None:
            raise ValueError("dimension_ref must pin an exact revision")
        if not self.reason.strip():
            raise ValueError("reason must not be blank")
        for ref in (*self.evidence_refs, *self.related_dimension_refs):
            if ref.revision is None:
                raise ValueError("transition references must pin exact revisions")
        if self.new_lifecycle in {
            DimensionLifecycle.MERGED,
            DimensionLifecycle.SPLIT,
        } and not self.related_dimension_refs:
            raise ValueError(
                f"{self.new_lifecycle.value} transition requires related_dimension_refs"
            )
        return self


@dataclass(frozen=True, slots=True)
class DimensionProposalReceipt:
    dimension_id: str
    dimension_key: str
    lifecycle: str
    evidence_set_id: str
    derivation_id: str
    world_revision: int


@dataclass(frozen=True, slots=True)
class DimensionTransitionReceipt:
    dimension_id: str
    previous_revision: int
    new_revision: int
    previous_lifecycle: str
    new_lifecycle: str
    evidence_set_id: str
    world_revision: int


def _stable_id(prefix: str, *parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def _source_refs(refs: Sequence[ObjectRef]) -> list[SourceRef]:
    return [
        SourceRef(object_id=ref.object_id, revision=ref.revision)
        for ref in refs
    ]


class DimensionRegistryService:
    """Durable dimension proposal + lifecycle state machine."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        source_admission: Any | None = None,
    ) -> None:
        self.store = store
        self.index = index
        self.subject_id = subject_id
        if source_admission is None:
            # Lazy import avoids a package initialization cycle through cleaning
            # pipeline -> cognition revision -> dimension registry.
            from aios_core.cleaning.admission import GarbageSourceAdmission

            source_admission = GarbageSourceAdmission(
                store=store,
                subject_ids=(self.subject_id,),
                summary_subject_ids=(self.subject_id,),
            )
        self.source_admission = source_admission

    def _is_admitted(
        self,
        object_id: str,
        payload: Mapping[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> bool:
        return self.source_admission.is_admitted(
            object_id,
            str(payload.get("object_type") or ""),
            dict(payload),
            knowledge_cutoff=knowledge_cutoff,
        )

    def _is_archived_terminal_registry_readable(
        self,
        object_id: str,
        payload: Mapping[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> bool:
        """Allow explicit registry inspection of an owner-local current Archived record.

        This is deliberately not a source-admission exception: the archived
        DimensionDefinition itself remains inadmissible as ordinary memory.
        Its pinned source refs must still be current, active, admitted, and
        owned by the same account.
        """
        lifecycle = DimensionLifecycle.ARCHIVED.value
        revision = payload.get("revision")
        if (
            str(payload.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value
            or str(payload.get("object_id") or "") != object_id
            or str(payload.get("subject_id") or "") != self.subject_id
            or str(payload.get("lifecycle") or "") != lifecycle
            or str(payload.get("status") or "").strip().lower() != lifecycle
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
        ):
            return False

        # is_admitted() has already rebuilt this cache for the same cutoff.
        # Do not turn a confirmed-garbage exclusion or mechanical ingest failure
        # into a registry visibility exception.
        excluded = getattr(self.source_admission, "_excluded", None)
        mechanical_failure = getattr(
            self.source_admission, "_is_mechanical_ingest_failure", None
        )
        if (
            not isinstance(excluded, (set, frozenset))
            or (object_id, revision) in excluded
            or not callable(mechanical_failure)
            or mechanical_failure(ObjectType.DIMENSION_DEFINITION.value, dict(payload))
        ):
            return False

        try:
            latest = self.store.get_payload(
                object_id,
                knowledge_cutoff=knowledge_cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return False
            raise
        if (
            str(latest.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value
            or str(latest.get("object_id") or "") != object_id
            or str(latest.get("subject_id") or "") != self.subject_id
            or latest.get("revision") != revision
            or str(latest.get("lifecycle") or "") != lifecycle
            or str(latest.get("status") or "").strip().lower() != lifecycle
        ):
            return False

        source_refs = payload.get("source_refs")
        if not isinstance(source_refs, list) or not source_refs:
            return False
        for source_ref in source_refs:
            if not isinstance(source_ref, Mapping):
                return False
            source_id = str(source_ref.get("object_id") or "").strip()
            source_revision = source_ref.get("revision")
            if (
                not source_id
                or isinstance(source_revision, bool)
                or not isinstance(source_revision, int)
                or source_revision < 1
            ):
                return False
            try:
                source_payload = self.store.get_payload(
                    source_id,
                    revision=source_revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    return False
                raise
            if (
                str(source_payload.get("subject_id") or "") != self.subject_id
                or source_payload.get("revision") != source_revision
                or not self._is_admitted(
                    source_id,
                    source_payload,
                    knowledge_cutoff=knowledge_cutoff,
                )
            ):
                return False
        return True

    def _is_merge_split_terminal_registry_readable(
        self,
        object_id: str,
        payload: Mapping[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> bool:
        """Allow explicit registry inspection of an owner-local current Merge/Split record.

        This is deliberately not a source-admission exception: a terminal
        DimensionDefinition remains inadmissible as ordinary memory. Its
        pinned source refs must still be same-owner and admitted.
        """
        lifecycle = str(payload.get("lifecycle") or "")
        terminal_lifecycles = {
            DimensionLifecycle.MERGED.value,
            DimensionLifecycle.SPLIT.value,
        }
        revision = payload.get("revision")
        if (
            str(payload.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value
            or str(payload.get("object_id") or "") != object_id
            or str(payload.get("subject_id") or "") != self.subject_id
            or lifecycle not in terminal_lifecycles
            or str(payload.get("status") or "").strip().lower() != lifecycle
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
        ):
            return False

        # is_admitted() has already rebuilt this cache for the same cutoff.
        # Do not turn confirmed garbage or mechanical ingest failure into a
        # registry visibility exception.
        excluded = getattr(self.source_admission, "_excluded", None)
        mechanical_failure = getattr(
            self.source_admission, "_is_mechanical_ingest_failure", None
        )
        if (
            not isinstance(excluded, (set, frozenset))
            or (object_id, revision) in excluded
            or not callable(mechanical_failure)
            or mechanical_failure(ObjectType.DIMENSION_DEFINITION.value, dict(payload))
        ):
            return False

        try:
            latest = self.store.get_payload(
                object_id,
                knowledge_cutoff=knowledge_cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return False
            raise
        if (
            str(latest.get("object_type") or "") != ObjectType.DIMENSION_DEFINITION.value
            or str(latest.get("object_id") or "") != object_id
            or str(latest.get("subject_id") or "") != self.subject_id
            or latest.get("revision") != revision
            or str(latest.get("lifecycle") or "") != lifecycle
            or str(latest.get("status") or "").strip().lower() != lifecycle
        ):
            return False

        source_refs = payload.get("source_refs")
        if not isinstance(source_refs, list) or not source_refs:
            return False
        for source_ref in source_refs:
            if not isinstance(source_ref, Mapping):
                return False
            source_id = str(source_ref.get("object_id") or "").strip()
            source_revision = source_ref.get("revision")
            if (
                not source_id
                or isinstance(source_revision, bool)
                or not isinstance(source_revision, int)
                or source_revision < 1
            ):
                return False
            try:
                source_payload = self.store.get_payload(
                    source_id,
                    revision=source_revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    return False
                raise
            if (
                str(source_payload.get("subject_id") or "") != self.subject_id
                or source_payload.get("revision") != source_revision
                or not self._is_admitted(
                    source_id,
                    source_payload,
                    knowledge_cutoff=knowledge_cutoff,
                )
            ):
                return False
        return True

    def current_dimensions(
        self,
        *,
        include_terminal: bool = False,
        knowledge_cutoff: datetime | None = None,
    ) -> tuple[DimensionDefinition, ...]:
        items: list[DimensionDefinition] = []
        cutoff = (
            None
            if knowledge_cutoff is None
            else as_utc(knowledge_cutoff, "dimension.knowledge_cutoff")
        )
        for payload in self.store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION,
            subject_id=self.subject_id,
            knowledge_cutoff=cutoff,
        ):
            object_id = str(payload.get("object_id") or "")
            admitted = self._is_admitted(
                object_id,
                payload,
                knowledge_cutoff=cutoff,
            )
            if not admitted and not (
                include_terminal
                and (
                    self._is_archived_terminal_registry_readable(
                        object_id,
                        payload,
                        knowledge_cutoff=cutoff,
                    )
                    or self._is_merge_split_terminal_registry_readable(
                        object_id,
                        payload,
                        knowledge_cutoff=cutoff,
                    )
                )
            ):
                continue
            item = DimensionDefinition.model_validate(payload)
            if not include_terminal and item.lifecycle in _TERMINAL:
                continue
            items.append(item)
        items.sort(
            key=lambda item: (
                str(item.metadata.get("dimension_key") or ""),
                item.object_id,
            )
        )
        return tuple(items)

    def find_by_key(
        self,
        dimension_key: str,
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> DimensionDefinition | None:
        clean = dimension_key.strip()
        for item in self.current_dimensions(
            include_terminal=True,
            knowledge_cutoff=knowledge_cutoff,
        ):
            if item.metadata.get("dimension_key") == clean:
                return item
        return None

    def _validate_refs_exist(
        self,
        refs: Sequence[ObjectRef],
        *,
        known_at: datetime,
    ) -> None:
        cutoff = as_utc(known_at, "dimension_evidence.known_at")
        for ref in refs:
            try:
                # Resolve the exact pinned revision through the same learned-at
                # cutoff that the resulting EvidenceSet will claim. Today's
                # existence is not proof it was knowable at the decision time.
                payload = self.store.get_payload(
                    ref.object_id,
                    revision=ref.revision,
                    knowledge_cutoff=cutoff,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    raise ValueError(
                        "dimension evidence/reference was not yet known at the "
                        f"requested knowledge time: {ref.object_id}@{ref.revision}"
                    ) from exc
                raise
            ref_subject = str(payload.get("subject_id") or "")
            if ref_subject != self.subject_id:
                raise ValueError(
                    "dimension evidence/reference crosses the runtime subject scope: "
                    f"{ref.object_id}@{ref.revision} belongs to {ref_subject!r}"
                )
            if not self._is_admitted(
                ref.object_id,
                payload,
                knowledge_cutoff=cutoff,
            ):
                raise ValueError(
                    "dimension evidence/reference rejected by source admission policy: "
                    f"{ref.object_id}@{ref.revision}"
                )

    def _evidence_set(
        self,
        *,
        purpose: str,
        refs: Sequence[ObjectRef],
        learned_at: datetime,
        dimension_key: str,
        mode: str,
    ) -> EvidenceSet:
        current_world_revision = self.store.world_revision_at_knowledge_cutoff(learned_at)
        evidence_id = _stable_id(
            "evs_dim",
            purpose,
            tuple((r.object_id, r.revision) for r in refs),
            learned_at.isoformat(),
        )
        return EvidenceSet(
            object_id=evidence_id,
            subject_id=self.subject_id,
            learned_at=learned_at,
            recorded_at=learned_at,
            created_by="dimension_registry:evidence",
            purpose=purpose,
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=learned_at,
                world_revision=current_world_revision,
            ),
            member_refs=list(refs),
            support_refs=list(refs),
            selection_method="resident_model_selected_dimension_evidence",
            coverage=EvidenceCoverage(
                expected_count=len(refs),
                observed_count=len(refs),
                coverage_ratio=1.0,
            ),
            metadata={
                "dimension": dimension_key,
                "dimension_registry_mode": mode,
            },
        )

    def propose(
        self,
        request: DimensionProposalRequest,
        *,
        proposed_at: datetime,
    ) -> DimensionProposalReceipt:
        proposed = as_utc(proposed_at, "proposed_at")
        key = request.dimension_key.strip()
        dimension_id = _stable_id("dimdef", self.subject_id, key)
        operation = OperationRequest(
            operation_name="dimension.propose",
            arguments={
                "dimension_key": key,
                "lifecycle": DimensionLifecycle.CANDIDATE.value,
                # dimension_id derives from the dimension key alone, so the
                # complete canonical request is what separates an identical
                # recovered replay from a changed proposal of the same key.
                "canonical_request_sha256": canonical_request_identity(
                    "dimension.propose",
                    request.model_dump(mode="json"),
                    proposed.isoformat(),
                ),
            },
            expected_world_revision=int(self.store.current_world_revision()),
            reason="resident AI proposed a new evidence-grounded observation axis",
            idempotency_key=f"dimension-proposal:{dimension_id}:1",
            source_class=SourceClass.AI_COGNITION,
        )
        # A different proposal of a dimension key that already exists keeps
        # raising the domain error below rather than the storage-level conflict,
        # so the proposal contract is unchanged. Only a genuine request conflict
        # is swallowed here; corrupt or skewed durable state still fails closed.
        try:
            replay = self.store.replay_exact_operation(operation)
        except StoreError as exc:
            if exc.code is not ErrorCode.IDEMPOTENCY_CONFLICT:
                raise
            replay = None
        if replay is not None:
            if self.index is not None:
                self.index.catch_up()
            return DimensionProposalReceipt(
                dimension_id=dimension_id,
                dimension_key=key,
                lifecycle=DimensionLifecycle.CANDIDATE.value,
                evidence_set_id=_stable_id(
                    "evs_dim",
                    f"support dimension proposal {key}",
                    tuple(
                        (r.object_id, r.revision) for r in request.evidence_refs
                    ),
                    proposed.isoformat(),
                ),
                derivation_id=_stable_id("dimder", dimension_id, 1),
                world_revision=replay.world_revision,
            )
        if self.find_by_key(key, knowledge_cutoff=proposed) is not None:
            raise ValueError(f"dimension_key already exists: {key}")

        self._validate_refs_exist(request.evidence_refs, known_at=proposed)

        evidence = self._evidence_set(
            purpose=f"support dimension proposal {key}",
            refs=request.evidence_refs,
            learned_at=proposed,
            dimension_key=key,
            mode="proposal",
        )
        evidence_ref = ObjectRef(object_id=evidence.object_id, revision=1)

        definition = DimensionDefinition(
            object_id=dimension_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(proposed),
            learned_at=proposed,
            recorded_at=proposed,
            source_refs=_source_refs(request.evidence_refs),
            created_by="dimension_registry:resident_ai",
            name=request.name.strip(),
            description=request.description.strip(),
            data_shape=request.data_shape.strip(),
            lifecycle=DimensionLifecycle.CANDIDATE,
            update_method=(
                request.update_method.strip()
                if request.update_method and request.update_method.strip()
                else None
            ),
            expected_value=(
                request.expected_value.strip()
                if request.expected_value and request.expected_value.strip()
                else None
            ),
            maintenance_policy={},
            metadata={
                "dimension_key": key,
                "proposal": {
                    "why_existing_dimensions_are_insufficient": request.why_existing_dimensions_are_insufficient.strip(),
                    "continuity_rationale": request.continuity_rationale.strip(),
                    "user_value_rationale": request.user_value_rationale.strip(),
                    "maintenance_cost_rationale": request.maintenance_cost_rationale.strip(),
                    "confidence": request.confidence,
                },
                "proposal_evidence_set_ref": {
                    "object_id": evidence.object_id,
                    "revision": 1,
                },
            },
        )
        definition_ref = ObjectRef(object_id=dimension_id, revision=1)

        derivation_id = _stable_id("dimder", dimension_id, 1)
        derivation = DimensionDerivation(
            object_id=derivation_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(proposed),
            learned_at=proposed,
            recorded_at=proposed,
            source_refs=_source_refs(request.evidence_refs),
            created_by="dimension_registry:resident_ai",
            output_dimension_ref=definition_ref,
            input_refs=list(request.evidence_refs),
            derivation_description=(
                request.why_existing_dimensions_are_insufficient.strip()
                + " | "
                + request.continuity_rationale.strip()
                + " | "
                + request.user_value_rationale.strip()
            ),
            applicable_scope={"dimension_key": key},
            applicable_time=TemporalExtent.unknown_time(),
            evidence_set_refs=[evidence_ref],
            confidence=request.confidence,
            metadata={"dimension_key": key},
        )

        dependencies: list[Dependency] = [
            Dependency(
                object_id=_stable_id("dep", dimension_id, 1, evidence.object_id, 1),
                subject_id=self.subject_id,
                learned_at=proposed,
                recorded_at=proposed,
                created_by="dimension_registry:dependency",
                dependent_ref=definition_ref,
                dependency_ref=evidence_ref,
                dependency_type="dimension_definition_uses_evidence_set",
            ),
            Dependency(
                object_id=_stable_id("dep", derivation_id, 1, evidence.object_id, 1),
                subject_id=self.subject_id,
                learned_at=proposed,
                recorded_at=proposed,
                created_by="dimension_registry:dependency",
                dependent_ref=ObjectRef(object_id=derivation_id, revision=1),
                dependency_ref=evidence_ref,
                dependency_type="dimension_derivation_uses_evidence_set",
            ),
        ]
        for ref in request.evidence_refs:
            dependencies.append(
                Dependency(
                    object_id=_stable_id(
                        "dep", evidence.object_id, 1, ref.object_id, ref.revision
                    ),
                    subject_id=self.subject_id,
                    learned_at=proposed,
                    recorded_at=proposed,
                    created_by="dimension_registry:dependency",
                    dependent_ref=evidence_ref,
                    dependency_ref=ref,
                    dependency_type="dimension_evidence_set_contains_source",
                )
            )

        result = self.store.commit(
            [evidence, definition, derivation, *dependencies],
            operation,
        )
        if self.index is not None:
            self.index.catch_up()

        return DimensionProposalReceipt(
            dimension_id=dimension_id,
            dimension_key=key,
            lifecycle=DimensionLifecycle.CANDIDATE.value,
            evidence_set_id=evidence.object_id,
            derivation_id=derivation_id,
            world_revision=result.world_revision,
        )

    def transition(
        self,
        request: DimensionTransitionRequest,
        *,
        changed_at: datetime,
    ) -> DimensionTransitionReceipt:
        changed = as_utc(changed_at, "changed_at")
        try:
            payload = self.store.get_payload(
                request.dimension_ref.object_id,
                revision=request.dimension_ref.revision,
                knowledge_cutoff=changed,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                raise ValueError(
                    "dimension transition target was not yet known at the requested "
                    f"knowledge time: {request.dimension_ref.object_id}@"
                    f"{request.dimension_ref.revision}"
                ) from exc
            raise
        if payload.get("object_type") != ObjectType.DIMENSION_DEFINITION.value:
            raise ValueError("dimension_ref must point to DimensionDefinition")
        if str(payload.get("subject_id") or "") != self.subject_id:
            raise ValueError(
                "dimension transition target crosses the runtime subject scope"
            )
        current_payload = self.store.get_payload(request.dimension_ref.object_id)
        if str(current_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError(
                "dimension transition target crosses the runtime subject scope"
            )

        # Resolve the durable operation identity from the PINNED revision only,
        # so an identical recovered replay keeps the original identity even
        # though the first application already advanced the current revision.
        replay_revision = int(payload["revision"]) + 1
        replay_target = DimensionLifecycle(request.new_lifecycle)
        operation = OperationRequest(
            operation_name="dimension.transition",
            arguments={
                "dimension_key": str(
                    (payload.get("metadata") or {}).get("dimension_key") or ""
                ),
                "from": str(payload.get("lifecycle") or ""),
                "to": replay_target.value,
                "canonical_request_sha256": canonical_request_identity(
                    "dimension.transition",
                    request.model_dump(mode="json"),
                    changed.isoformat(),
                ),
            },
            expected_world_revision=int(self.store.current_world_revision()),
            reason=request.reason.strip(),
            idempotency_key=(
                f"dimension-transition:{request.dimension_ref.object_id}:"
                f"{replay_revision}:{replay_target.value}"
            ),
            source_class=SourceClass.AI_COGNITION,
        )
        replay = self.store.replay_exact_operation(operation)
        if replay is not None:
            if self.index is not None:
                self.index.catch_up()
            replay_key = str(
                (payload.get("metadata") or {}).get("dimension_key") or ""
            )
            replay_from = str(payload.get("lifecycle") or "")
            return DimensionTransitionReceipt(
                dimension_id=request.dimension_ref.object_id,
                previous_revision=int(payload["revision"]),
                new_revision=replay_revision,
                previous_lifecycle=replay_from,
                new_lifecycle=replay_target.value,
                evidence_set_id=_stable_id(
                    "evs_dim",
                    (
                        f"support dimension transition {replay_key}: "
                        f"{replay_from}->{replay_target.value}"
                    ),
                    tuple(
                        (r.object_id, r.revision) for r in request.evidence_refs
                    ),
                    changed.isoformat(),
                ),
                world_revision=replay.world_revision,
            )
        if int(current_payload["revision"]) != int(request.dimension_ref.revision):
            raise ValueError("only the current DimensionDefinition revision may transition")

        current = DimensionDefinition.model_validate(payload)
        target = DimensionLifecycle(request.new_lifecycle)
        # Check lifecycle legality before ordinary-source admission. This keeps
        # terminal-state rejections deterministic without changing the global
        # source-admission policy. Exact replay is still returned above.
        if target not in _ALLOWED_TRANSITIONS.get(current.lifecycle, frozenset()):
            raise ValueError(
                f"illegal dimension lifecycle transition: "
                f"{current.lifecycle.value} -> {target.value}"
            )

        # Legal transitions retain the existing admission boundary. A
        # source-invalid definition may only be repaired through an
        # evidence-backed terminal rejection; all other promotions require
        # an admitted existing definition, and every transition still needs
        # admitted new refs.
        if (
            not self._is_admitted(
                request.dimension_ref.object_id,
                payload,
                knowledge_cutoff=changed,
            )
            and target is not DimensionLifecycle.REJECTED
        ):
            raise ValueError(
                "dimension transition target rejected by source admission policy"
            )

        self._validate_refs_exist(request.evidence_refs, known_at=changed)
        for related_ref in request.related_dimension_refs:
            try:
                related = self.store.get_payload(
                    related_ref.object_id,
                    revision=related_ref.revision,
                    knowledge_cutoff=changed,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    raise ValueError(
                        "related dimension was not yet known at the requested "
                        f"knowledge time: {related_ref.object_id}@{related_ref.revision}"
                    ) from exc
                raise
            if related.get("object_type") != ObjectType.DIMENSION_DEFINITION.value:
                raise ValueError("related_dimension_refs must point to dimensions")
            if str(related.get("subject_id") or "") != self.subject_id:
                raise ValueError(
                    "related dimension reference crosses the runtime subject scope"
                )
            if not self._is_admitted(
                related_ref.object_id,
                related,
                knowledge_cutoff=changed,
            ):
                raise ValueError(
                    "related dimension rejected by source admission policy"
                )

        key = str(current.metadata.get("dimension_key") or "").strip()
        if not key:
            raise ValueError("dimension definition is missing dimension_key metadata")

        evidence = self._evidence_set(
            purpose=(
                f"support dimension transition {key}: "
                f"{current.lifecycle.value}->{target.value}"
            ),
            refs=request.evidence_refs,
            learned_at=changed,
            dimension_key=key,
            mode="transition",
        )
        evidence_ref = ObjectRef(object_id=evidence.object_id, revision=1)

        metadata = dict(current.metadata)
        transitions = list(metadata.get("lifecycle_history") or [])
        transitions.append(
            {
                "from": current.lifecycle.value,
                "to": target.value,
                "reason": request.reason.strip(),
                "changed_at": changed.isoformat(),
                "evidence_set_ref": {
                    "object_id": evidence.object_id,
                    "revision": 1,
                },
                "related_dimension_refs": [
                    {
                        "object_id": ref.object_id,
                        "revision": ref.revision,
                    }
                    for ref in request.related_dimension_refs
                ],
            }
        )
        metadata["lifecycle_history"] = transitions

        new_revision = int(current.revision) + 1
        new_definition = DimensionDefinition.model_validate(
            {
                **current.model_dump(mode="python", round_trip=True),
                "revision": new_revision,
                "occurred": TemporalExtent.point(changed),
                "learned_at": changed,
                "recorded_at": changed,
                "source_refs": _source_refs(request.evidence_refs),
                "lifecycle": target,
                "status": (
                    target.value
                    if target in _TERMINAL
                    else "active"
                ),
                "metadata": metadata,
            }
        )
        definition_ref = ObjectRef(
            object_id=new_definition.object_id,
            revision=new_revision,
        )

        dependencies: list[Dependency] = [
            Dependency(
                object_id=_stable_id(
                    "dep",
                    new_definition.object_id,
                    new_revision,
                    evidence.object_id,
                    1,
                ),
                subject_id=self.subject_id,
                learned_at=changed,
                recorded_at=changed,
                created_by="dimension_registry:dependency",
                dependent_ref=definition_ref,
                dependency_ref=evidence_ref,
                dependency_type="dimension_lifecycle_uses_evidence_set",
            )
        ]
        for ref in request.evidence_refs:
            dependencies.append(
                Dependency(
                    object_id=_stable_id(
                        "dep", evidence.object_id, 1, ref.object_id, ref.revision
                    ),
                    subject_id=self.subject_id,
                    learned_at=changed,
                    recorded_at=changed,
                    created_by="dimension_registry:dependency",
                    dependent_ref=evidence_ref,
                    dependency_ref=ref,
                    dependency_type="dimension_transition_evidence_contains_source",
                )
            )

        result = self.store.commit(
            [evidence, new_definition, *dependencies],
            operation,
        )
        if self.index is not None:
            self.index.catch_up()

        return DimensionTransitionReceipt(
            dimension_id=new_definition.object_id,
            previous_revision=int(current.revision),
            new_revision=new_revision,
            previous_lifecycle=current.lifecycle.value,
            new_lifecycle=target.value,
            evidence_set_id=evidence.object_id,
            world_revision=result.world_revision,
        )
