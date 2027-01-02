"""Durable source admission based on confirmed cognition-layer retractions.

Canonical Reality observations are retained. A confirmed garbage retraction creates
an immutable Claim revision, a pinned EvidenceSet and Dependency edges back to the
exact source revisions. This policy uses that durable dependency graph rather than
caller-controlled metadata flags.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

from aios_core.contracts.enums import ClaimType, ErrorCode, GarbageReviewState, ObjectType
from aios_core.contracts.models import (
    Claim,
    Dependency,
    DimensionCurvePoint,
    EvidenceSet,
    GarbageReviewCandidate,
    Observation,
)
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import as_utc
from aios_core.query.search import derive_dimension
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


AI_SELF_SUBJECT_ID = "ai_agent_self"
AI_SELF_MAINTENANCE_DIMENSION = "dim:ai_self_maintenance"

# Keep read-time summary admission aligned with the writer bottom-up ladder.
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


class GarbageSourceAdmission:
    """Exclude source revisions only after a durable two-pass garbage confirmation.

    Ordinary cognition retractions also use ``counter_refs``; those references are
    valid correction evidence and must remain admissible. Garbage exclusion therefore
    requires the confirmed-candidate dependency chain plus exact evidence closure.
    """

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        subject_ids: Iterable[str],
        summary_subject_ids: Iterable[str] | None = None,
    ) -> None:
        subjects = tuple(dict.fromkeys(
            str(value).strip() for value in subject_ids if str(value).strip()
        ))
        if not subjects:
            raise ValueError("source admission requires at least one subject")
        summary_subjects = tuple(dict.fromkeys(
            str(value).strip()
            for value in (subjects if summary_subject_ids is None else summary_subject_ids)
            if str(value).strip()
        ))
        if not summary_subjects:
            raise ValueError("summary admission requires at least one subject")
        if not set(summary_subjects).issubset(subjects):
            raise ValueError("summary subjects must stay within the authorized admission scope")
        self.store = store
        # subject_ids bounds which owners' garbage-review audit chains can affect
        # admission. A review only excludes source records owned by the reviewed
        # Claim owner; cross-owner evidence is not garbage in the source owner's World.
        # summary_subject_ids separately scopes which owners may own readable summaries.
        self.subject_ids = subjects
        self.summary_subject_ids = summary_subjects
        self._world_revision = -1
        self._knowledge_cutoff: datetime | None = None
        self._excluded: frozenset[tuple[str, int]] = frozenset()
        self._summary_exclusion_cache: dict[tuple[str, int], bool] = {}
        self._claim_exclusion_cache: dict[tuple[str, int], bool] = {}
        self._evidence_exclusion_cache: dict[tuple[str, int], bool] = {}
        self._shared_ai_self_evidence_exclusion_cache: dict[tuple[str, int], bool] = {}

    def _read_payload_for_admission(
        self,
        object_id: str,
        *,
        revision: int | None = None,
        knowledge_cutoff: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Read a pinned provenance object without caching infrastructure faults.

        A missing immutable object/revision is a durable provenance failure and
        therefore excludes the dependent memory. Other storage errors are not
        semantic evidence that the source is garbage: propagate them so a transient
        read failure cannot poison the same-World-revision admission cache.
        """
        try:
            return self.store.get_payload(
                object_id,
                revision=revision,
                knowledge_cutoff=knowledge_cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return None
            raise

    _INACTIVE_SOURCE_STATUSES = frozenset({
        "retracted",
        "superseded",
        "stale_review_required",
        "stale",
        "archived",
        "rejected",
        "merged",
        "split",
    })

    def _source_ref_is_current_and_active(
        self,
        object_id: str,
        revision: int,
        *,
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Check the latest durable revision at a knowledge cut, not just its pin."""
        latest = self._read_payload_for_admission(
            object_id,
            knowledge_cutoff=knowledge_cutoff,
        )
        if latest is None or int(latest.get("revision") or 0) != int(revision):
            return False
        if str(latest.get("status") or "active").strip().lower() in self._INACTIVE_SOURCE_STATUSES:
            return False
        if latest.get("event_status") in {"rejected", "merged", "split"}:
            return False
        if (
            str(latest.get("object_type") or "") == ObjectType.SUMMARY.value
            and str(latest.get("summary_status") or "current").strip().lower() != "current"
        ):
            return False
        if (
            str(latest.get("object_type") or "") == ObjectType.EVIDENCE_SET.value
            and bool(latest.get("stale"))
        ):
            return False
        return True

    def _dependencies(
        self,
        *,
        subject_id: str,
        dependency_type: str,
        dependent_ref: ObjectRef,
        knowledge_cutoff: datetime | None = None,
        as_of_world_revision: int | None = None,
    ) -> list[Dependency]:
        rows = self.store.iter_latest_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id=subject_id,
            as_of_world_revision=as_of_world_revision,
            knowledge_cutoff=knowledge_cutoff,
            payload_equals={
                "dependency_type": dependency_type,
                "dependent_ref.object_id": dependent_ref.object_id,
                "dependent_ref.revision": dependent_ref.revision,
            },
        )
        return [Dependency.model_validate(row) for row in rows]

    def _confirmed_garbage_records(
        self,
        *,
        subject_id: str,
        knowledge_cutoff: datetime | None,
    ) -> dict[tuple[str, int], tuple[frozenset[tuple[str, int]], ObjectRef, GarbageReviewCandidate]]:
        """Return exact retraction revisions backed by a complete CONFIRMED audit."""
        rows = self.store.iter_latest_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id=subject_id,
            payload_equals={
                "dependency_type": "garbage_review_candidate_confirmed_by_retraction",
            },
            knowledge_cutoff=knowledge_cutoff,
        )
        confirmed: dict[tuple[str, int], frozenset[tuple[str, int]]] = {}
        for raw_edge in rows:
            edge = Dependency.model_validate(raw_edge)
            candidate_ref = edge.dependent_ref
            retraction_ref = edge.dependency_ref
            if candidate_ref.revision is None or retraction_ref.revision is None:
                raise ValueError("garbage confirmation dependency must pin both revisions")

            candidate_payload = self._read_payload_for_admission(
                candidate_ref.object_id,
                revision=candidate_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            retracted_payload = self._read_payload_for_admission(
                retraction_ref.object_id,
                revision=retraction_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if candidate_payload is None or retracted_payload is None:
                raise ValueError(
                    "confirmed garbage review dependency chain is incomplete"
                )
            try:
                candidate = GarbageReviewCandidate.model_validate(candidate_payload)
                retracted_claim = Claim.model_validate(retracted_payload)
            except Exception as exc:
                raise ValueError(
                    "confirmed garbage review dependency chain is invalid"
                ) from exc
            target_payload = self._read_payload_for_admission(
                candidate.target_claim_ref.object_id,
                revision=candidate.target_claim_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if target_payload is None:
                raise ValueError(
                    "confirmed garbage review target Claim is missing"
                )
            try:
                target_claim = Claim.model_validate(target_payload)
            except Exception as exc:
                raise ValueError(
                    "confirmed garbage review target Claim is invalid"
                ) from exc

            if (
                candidate.subject_id != subject_id
                or candidate.revision != candidate_ref.revision
                or candidate.review_state is not GarbageReviewState.CONFIRMED
                or candidate.retraction_claim_ref != retraction_ref
                or candidate.target_claim_ref.object_id != retraction_ref.object_id
                or candidate.target_claim_ref.revision is None
                or retraction_ref.revision != candidate.target_claim_ref.revision + 1
                or retracted_claim.subject_id != subject_id
                or retracted_claim.object_id != retraction_ref.object_id
                or retracted_claim.revision != retraction_ref.revision
                or retracted_claim.status != "retracted"
                or retracted_claim.metadata.get("revision_mode") != "retract"
                or retracted_claim.metadata.get("supersedes_revision")
                != candidate.target_claim_ref.revision
                or target_claim.subject_id != subject_id
                or target_claim.object_id != candidate.target_claim_ref.object_id
                or target_claim.revision != candidate.target_claim_ref.revision
            ):
                raise ValueError(
                    "confirmed garbage review dependency chain failed validation"
                )

            confirmation_edges = self._dependencies(
                subject_id=subject_id,
                dependency_type="garbage_review_candidate_confirmed_by_retraction",
                dependent_ref=candidate_ref,
                knowledge_cutoff=knowledge_cutoff,
            )
            if (
                len(confirmation_edges) != 1
                or confirmation_edges[0].dependency_ref != retraction_ref
            ):
                raise ValueError("confirmed garbage retraction edge is not exact")

            target_edges = self._dependencies(
                subject_id=subject_id,
                dependency_type="garbage_review_candidate_targets_claim",
                dependent_ref=candidate_ref,
                knowledge_cutoff=knowledge_cutoff,
            )
            if (
                len(target_edges) != 1
                or target_edges[0].dependency_ref != candidate.target_claim_ref
            ):
                raise ValueError("confirmed garbage candidate target edge is incomplete")

            record_edges = self._dependencies(
                subject_id=subject_id,
                dependency_type="garbage_review_candidate_targets_record",
                dependent_ref=candidate_ref,
                knowledge_cutoff=knowledge_cutoff,
            )
            candidate_records = {
                (ref.object_id, int(ref.revision))
                for ref in candidate.record_refs
                if ref.revision is not None
            }
            durable_records = {
                (item.dependency_ref.object_id, item.dependency_ref.revision)
                for item in record_edges
            }
            if (
                len(candidate_records) != len(candidate.record_refs)
                or len(record_edges) != len(candidate.record_refs)
                or durable_records != candidate_records
            ):
                raise ValueError("confirmed garbage source dependency closure is incomplete")

            supported_records: set[tuple[str, int]] = set()
            for evidence_ref in target_claim.support_evidence_set_refs:
                if evidence_ref.revision is None:
                    raise ValueError("target Claim support EvidenceSet must pin an exact revision")
                evidence_payload = self._read_payload_for_admission(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if evidence_payload is None:
                    raise ValueError("target Claim support EvidenceSet is missing")
                try:
                    evidence = EvidenceSet.model_validate(evidence_payload)
                except Exception as exc:
                    raise ValueError("target Claim support EvidenceSet is invalid") from exc
                if evidence.subject_id != subject_id:
                    raise ValueError("target Claim support EvidenceSet crosses subject scope")
                for support_ref in evidence.support_refs:
                    if support_ref.revision is None:
                        raise ValueError("target Claim support source must pin an exact revision")
                    supported_records.add((support_ref.object_id, int(support_ref.revision)))
            if not candidate_records.issubset(supported_records):
                raise ValueError(
                    "confirmed garbage source is not pinned support evidence for the target Claim"
                )

            for record_ref in candidate.record_refs:
                observation_payload = self._read_payload_for_admission(
                    record_ref.object_id,
                    revision=record_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if observation_payload is None:
                    raise ValueError(
                        "confirmed garbage source is not a durable Observation"
                    )
                try:
                    observation = Observation.model_validate(observation_payload)
                except Exception as exc:
                    raise ValueError(
                        "confirmed garbage source is not a valid Observation"
                    ) from exc
                if observation.subject_id not in self.subject_ids:
                    raise ValueError(
                        "confirmed garbage source crosses the configured subject scope"
                    )

            key = (retraction_ref.object_id, retraction_ref.revision)
            previous = confirmed.get(key)
            if previous is not None and previous != frozenset(candidate_records):
                raise ValueError("conflicting confirmed garbage records for one Claim revision")
            confirmed[key] = (frozenset(candidate_records), candidate_ref, candidate)

        return confirmed

    def _rebuild(
        self,
        world_revision: int,
        knowledge_cutoff: datetime | None,
    ) -> None:
        excluded: set[tuple[str, int]] = set()
        for subject_id in self.subject_ids:
            confirmed_garbage = self._confirmed_garbage_records(
                subject_id=subject_id,
                knowledge_cutoff=knowledge_cutoff,
            )
            # The immutable retraction Dependency is the event anchor. Do not
            # discover retractions by scanning only current Claims: a later Claim
            # revision must not erase the history of a confirmed garbage decision.
            all_dependencies = self.store.iter_latest_payloads(
                object_type=ObjectType.DEPENDENCY,
                subject_id=subject_id,
                payload_equals={
                    "dependency_type": "claim_retract_uses_evidence_set",
                },
                knowledge_cutoff=knowledge_cutoff,
            )
            for raw_edge in all_dependencies:
                if raw_edge.get("dependency_type") != "claim_retract_uses_evidence_set":
                    continue
                edge = Dependency.model_validate(raw_edge)
                claim_ref = edge.dependent_ref
                evidence_ref = edge.dependency_ref
                if claim_ref.revision is None or evidence_ref.revision is None:
                    raise ValueError("retraction dependency must pin claim and evidence revisions")
                # A normal user correction also retracts a Claim using counter
                # evidence. Only a separate, durable CONFIRMED garbage-review audit
                # authorizes excluding those exact source revisions.
                confirmation = confirmed_garbage.get(
                    (claim_ref.object_id, claim_ref.revision)
                )
                if confirmation is None:
                    continue
                confirmed_records, confirmed_candidate_ref, candidate = confirmation
                if confirmed_candidate_ref.revision is None or confirmed_candidate_ref.revision < 2:
                    raise ValueError("confirmed garbage candidate lacks its prior CONFIRMING revision")
                confirming_candidate_ref = ObjectRef(
                    object_id=confirmed_candidate_ref.object_id,
                    revision=confirmed_candidate_ref.revision - 1,
                )
                confirming_candidate_payload = self._read_payload_for_admission(
                    confirming_candidate_ref.object_id,
                    revision=confirming_candidate_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if confirming_candidate_payload is None:
                    raise ValueError("confirmed garbage candidate's CONFIRMING revision is missing")
                try:
                    confirming_candidate = GarbageReviewCandidate.model_validate(
                        confirming_candidate_payload
                    )
                except Exception as exc:
                    raise ValueError(
                        "confirmed garbage candidate's CONFIRMING revision is invalid"
                    ) from exc
                if (
                    confirming_candidate.object_id != candidate.object_id
                    or confirming_candidate.revision != confirming_candidate_ref.revision
                    or confirming_candidate.review_state is not GarbageReviewState.CONFIRMING
                    or confirming_candidate.retraction_claim_ref is not None
                    or confirming_candidate.target_claim_ref != candidate.target_claim_ref
                    or confirming_candidate.record_refs != candidate.record_refs
                    or confirming_candidate.candidate_reason != candidate.candidate_reason
                    or confirming_candidate.review_reason != candidate.review_reason
                    or confirming_candidate.reviewer_id != candidate.reviewer_id
                    or confirming_candidate.reviewed_at != candidate.reviewed_at
                ):
                    raise ValueError(
                        "confirmed garbage candidate does not extend its exact CONFIRMING revision"
                    )

                raw_claim = self._read_payload_for_admission(
                    claim_ref.object_id,
                    revision=claim_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                raw_evidence = self._read_payload_for_admission(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if raw_claim is None or raw_evidence is None:
                    raise ValueError(
                        "durable garbage retraction dependency chain is incomplete"
                    )
                try:
                    claim = Claim.model_validate(raw_claim)
                    evidence = EvidenceSet.model_validate(raw_evidence)
                except Exception as exc:
                    raise ValueError(
                        "durable garbage retraction dependency chain is invalid"
                    ) from exc

                metadata = claim.metadata
                target_ref = evidence.metadata.get("target_ref")
                if (
                    claim.subject_id != subject_id
                    or claim.revision != claim_ref.revision
                    or claim.status != "retracted"
                    or metadata.get("revision_mode") != "retract"
                    or metadata.get("supersedes_revision") != claim.revision - 1
                    or metadata.get("revision_evidence_set_ref")
                    != evidence_ref.model_dump(mode="json")
                    or evidence.subject_id != subject_id
                    or evidence.metadata.get("revision_mode") != "retract"
                    or target_ref != {
                        "object_id": claim.object_id,
                        "revision": claim.revision - 1,
                    }
                    or not evidence.counter_refs
                ):
                    raise ValueError(
                        "durable garbage retraction dependency chain failed validation"
                    )

                claim_edges = self._dependencies(
                    subject_id=subject_id,
                    dependency_type="claim_retract_uses_evidence_set",
                    dependent_ref=claim_ref,
                )
                if not any(candidate.object_id == edge.object_id for candidate in claim_edges):
                    raise ValueError("retraction Claim dependency is not durable/current")

                evidence_edges = self._dependencies(
                    subject_id=subject_id,
                    dependency_type="revision_evidence_set_contains_source",
                    dependent_ref=evidence_ref,
                )
                durable_refs = {
                    (candidate.dependency_ref.object_id, candidate.dependency_ref.revision)
                    for candidate in evidence_edges
                }
                declared_refs = {
                    (ref.object_id, ref.revision)
                    for ref in evidence.counter_refs
                    if ref.revision is not None
                }
                declared_member_refs = {
                    (ref.object_id, ref.revision)
                    for ref in evidence.member_refs
                    if ref.revision is not None
                }
                if declared_refs != declared_member_refs or evidence.support_refs:
                    raise ValueError(
                        "confirmed garbage counter evidence differs from the reviewed source refs"
                    )
                if durable_refs != declared_refs:
                    raise ValueError(
                        "durable garbage source evidence dependencies are incomplete"
                    )

                # Retraction evidence pins the second-pass confirmation EvidenceSet,
                # not the original Observations directly. Resolve that explicit
                # two-hop chain and compare its members with the reviewed candidate.
                resolved_records: set[tuple[str, int]] = set()
                for confirmation_id, confirmation_revision in declared_refs:
                    confirmation_payload = self._read_payload_for_admission(
                        confirmation_id,
                        revision=confirmation_revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    if confirmation_payload is None:
                        raise ValueError(
                            "confirmed garbage second-pass confirmation is missing"
                        )
                    try:
                        confirmation = EvidenceSet.model_validate(confirmation_payload)
                    except Exception as exc:
                        raise ValueError(
                            "confirmed garbage second-pass confirmation is invalid"
                        ) from exc
                    marker = confirmation.metadata.get("cleaning_confirmation")
                    expected_candidate = {
                        "object_id": confirming_candidate_ref.object_id,
                        "revision": confirming_candidate_ref.revision,
                    }
                    expected_claim = {
                        "object_id": candidate.target_claim_ref.object_id,
                        "revision": candidate.target_claim_ref.revision,
                    }
                    expected_records = [
                        {"object_id": ref.object_id, "revision": ref.revision}
                        for ref in confirming_candidate.record_refs
                    ]
                    if (
                        confirmation.subject_id != subject_id
                        or confirmation.selection_method != "validated_second_pass_confirmation_v1"
                        or not isinstance(marker, dict)
                        or marker.get("schema_version") != 1
                        or marker.get("decision") != "confirm"
                        or marker.get("candidate_ref") != expected_candidate
                        or marker.get("claim_ref") != expected_claim
                        or marker.get("record_refs") != expected_records
                        or confirmation.context_refs != [
                            ObjectRef.model_validate(expected_candidate),
                            ObjectRef.model_validate(expected_claim),
                        ]
                        or [
                            (ref.object_id, ref.revision)
                            for ref in confirmation.member_refs
                        ] != sorted(
                            (ref.object_id, ref.revision)
                            for ref in confirming_candidate.record_refs
                        )
                    ):
                        raise ValueError(
                            "confirmed garbage second-pass confirmation does not match reviewed source refs"
                        )
                    confirmation_edges = self._dependencies(
                        subject_id=subject_id,
                        dependency_type="evidence_set_contains_source",
                        dependent_ref=ObjectRef(
                            object_id=confirmation_id,
                            revision=confirmation_revision,
                        ),
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    confirmation_durable_refs = {
                        (edge.dependency_ref.object_id, edge.dependency_ref.revision)
                        for edge in confirmation_edges
                    }
                    if confirmation_durable_refs != {
                        (ref.object_id, ref.revision)
                        for ref in confirmation.member_refs
                    }:
                        raise ValueError(
                            "confirmed garbage second-pass source dependencies are incomplete"
                        )
                    resolved_records.update(confirmation_durable_refs)

                if resolved_records != set(confirmed_records):
                    raise ValueError(
                        "confirmed garbage counter evidence differs from the reviewed source refs"
                    )
                # Garbage is an owner-scoped cognition decision. When an AI-Self
                # Claim cites User dialogue as evidence, retracting that AI-Self Claim
                # must not hide independently owned User Observations.
                for source_id, source_revision in resolved_records:
                    source_payload = self._read_payload_for_admission(
                        source_id,
                        revision=source_revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    if source_payload is None:
                        raise ValueError(
                            "confirmed garbage source disappeared from its pinned revision"
                        )
                    if (
                        str(source_payload.get("object_type") or "") != ObjectType.OBSERVATION.value
                        or str(source_payload.get("subject_id") or "") not in self.subject_ids
                    ):
                        raise ValueError(
                            "confirmed garbage source is not an owner-scoped Observation"
                        )
                    excluded.add((source_id, source_revision))
                excluded.add((claim.object_id, claim.revision - 1))

        self._excluded = frozenset(excluded)
        self._summary_exclusion_cache.clear()
        self._claim_exclusion_cache.clear()
        self._evidence_exclusion_cache.clear()
        self._shared_ai_self_evidence_exclusion_cache.clear()
        self._world_revision = world_revision
        self._knowledge_cutoff = knowledge_cutoff

    @staticmethod
    def _is_mechanical_ingest_failure(
        object_type: str,
        payload: dict[str, Any],
    ) -> bool:
        metadata = payload.get("metadata")
        return (
            str(object_type) == ObjectType.OBSERVATION.value
            and (
                str(payload.get("source_kind") or "") == "ingest_audit"
                or (
                    isinstance(metadata, dict)
                    and metadata.get("mechanical_ingest_failure") is True
                )
            )
        )

    def _rapport_curve_point_is_excluded(
        self,
        *,
        payload: dict[str, Any],
        owner_user_id: str,
        visiting: set[tuple[str, int]],
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Validate a Summary's Rapport source across its two knowledge clocks.

        The durable CurvePoint/EvidenceSet containers are visible at the Summary
        cutoff, but the Promise revisions that explain the immutable score are
        resolved at the EvidenceSet's historical knowledge window. After that
        historical closure passes, inspect each Promise's latest visible revision
        for current owner and garbage admission so a later retraction still hides
        the old snapshot from current memory.
        """
        from aios_core.curves.provenance import (
            AI_PROMISES_DIMENSION,
            AI_RAPPORT_DIMENSION,
            ai_self_memory_is_owned_by_user,
            dimension_curve_point_is_admissible,
        )

        try:
            point = DimensionCurvePoint.model_validate(payload)
        except Exception:
            return True
        point_key = (point.object_id, int(payload.get("revision") or 0))
        if (
            point_key[1] < 1
            or point_key in visiting
            or point.subject_id != AI_SELF_SUBJECT_ID
            or point.source_evidence_set_ref is None
            or point.source_evidence_set_ref.revision is None
        ):
            return True
        if not dimension_curve_point_is_admissible(
            self.store,
            payload,
            expected_dimension=AI_RAPPORT_DIMENSION,
            knowledge_cutoff=knowledge_cutoff,
            container_visibility_cutoff=point.learned_at,
            expected_owner_id=owner_user_id,
        ):
            return True

        evidence_ref = point.source_evidence_set_ref
        evidence_payload = self._read_payload_for_admission(
            evidence_ref.object_id,
            revision=evidence_ref.revision,
            knowledge_cutoff=point.learned_at,
        )
        if (
            evidence_payload is None
            or str(evidence_payload.get("object_type") or "")
            != ObjectType.EVIDENCE_SET.value
            or str(evidence_payload.get("subject_id") or "") != AI_SELF_SUBJECT_ID
            or bool(evidence_payload.get("stale"))
            or not self._source_ref_is_current_and_active(
                evidence_ref.object_id,
                evidence_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
        ):
            return True
        try:
            evidence = EvidenceSet.model_validate(evidence_payload)
        except Exception:
            return True
        if not evidence.member_refs:
            return True

        visiting.add(point_key)
        try:
            for member_ref in evidence.member_refs:
                if member_ref.revision is None:
                    return True
                latest_claim = self._read_payload_for_admission(
                    member_ref.object_id,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if latest_claim is None:
                    return True
                latest_revision = int(latest_claim.get("revision") or 0)
                metadata = latest_claim.get("metadata")
                metadata = metadata if isinstance(metadata, dict) else {}
                if (
                    latest_revision < 1
                    or str(latest_claim.get("object_type") or "")
                    != ObjectType.CLAIM.value
                    or str(latest_claim.get("subject_id") or "") != AI_SELF_SUBJECT_ID
                    or str(latest_claim.get("claim_type") or "").lower() != "promise"
                    or metadata.get("dimension") != AI_PROMISES_DIMENSION
                    or str(metadata.get("target_user_id") or "user_1")
                    != owner_user_id
                    or not self._source_ref_is_current_and_active(
                        member_ref.object_id,
                        latest_revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    or not ai_self_memory_is_owned_by_user(
                        self.store,
                        member_ref.object_id,
                        ObjectType.CLAIM.value,
                        latest_claim,
                        owner_user_id=owner_user_id,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    or self._claim_is_excluded(
                        object_id=member_ref.object_id,
                        revision=latest_revision,
                        payload=latest_claim,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    return True
        finally:
            visiting.discard(point_key)
        return False

    def _summary_is_excluded(
        self,
        *,
        object_id: str,
        revision: int,
        payload: dict[str, Any],
        visiting: set[tuple[str, int]],
        knowledge_cutoff: datetime | None,
    ) -> bool:
        key = (object_id, revision)
        if key in self._excluded:
            return True
        if not self._source_ref_is_current_and_active(
            object_id, revision, knowledge_cutoff=knowledge_cutoff
        ):
            self._summary_exclusion_cache[key] = True
            return True
        cached = self._summary_exclusion_cache.get(key)
        if cached is not None:
            return cached
        if key in visiting:
            # A cyclic summary dependency cannot be admitted as trustworthy memory.
            self._summary_exclusion_cache[key] = True
            return True
        if str(payload.get("object_type") or "") != ObjectType.SUMMARY.value:
            return False
        if (
            str(payload.get("status") or "active").strip().lower() != "active"
            or str(payload.get("summary_status") or "current").strip().lower() != "current"
            or bool(payload.get("stale"))
        ):
            self._summary_exclusion_cache[key] = True
            return True

        subject_id = str(payload.get("subject_id") or "")
        refs_payload = payload.get("source_refs")
        if subject_id not in self.summary_subject_ids or not isinstance(refs_payload, list):
            self._summary_exclusion_cache[key] = True
            return True

        declared_refs: set[tuple[str, int]] = set()
        try:
            for raw_ref in refs_payload:
                # Summary.source_refs are SourceRef objects and may carry
                # source_locator; ObjectRef intentionally forbids extra fields.
                ref = SourceRef.model_validate(raw_ref)
                if ref.revision is None:
                    raise ValueError("summary source references must pin revisions")
                declared_refs.add((ref.object_id, ref.revision))
        except (TypeError, ValueError):
            self._summary_exclusion_cache[key] = True
            return True

        # A Summary without exact, unique source refs has no auditable provenance closure.
        # The builder already rejects empty/duplicate windows; the read-time gate must
        # also fail closed for imported, forged, or otherwise bypass-written summaries.
        if not declared_refs or len(declared_refs) != len(refs_payload):
            self._summary_exclusion_cache[key] = True
            return True

        # Summary revisions and their source Dependency edges are committed in
        # one World transaction. Pin only this edge closure to that immutable
        # commit so later edges cannot retroactively rewrite Summary provenance.
        try:
            summary_record = self.store.object_revision_record(
                object_id,
                revision=revision,
            )
        except StoreError as exc:
            if exc.code is not ErrorCode.NOT_FOUND:
                raise
            self._summary_exclusion_cache[key] = True
            return True
        except (KeyError, TypeError, ValueError, OverflowError):
            self._summary_exclusion_cache[key] = True
            return True

        summary_world_revision = (
            summary_record.get("world_revision")
            if isinstance(summary_record, Mapping)
            else None
        )
        if (
            not isinstance(summary_record, Mapping)
            or summary_record.get("object_id") != object_id
            or summary_record.get("revision") != revision
            or summary_record.get("object_type") != ObjectType.SUMMARY.value
            or summary_record.get("subject_id") != subject_id
            or str(summary_record.get("revision_kind") or "content") != "content"
            or not isinstance(summary_world_revision, int)
            or isinstance(summary_world_revision, bool)
            or summary_world_revision < 0
        ):
            self._summary_exclusion_cache[key] = True
            return True

        summary_ref = ObjectRef(object_id=object_id, revision=revision)
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        # The legacy cross-dimension daily digest is allowed to combine authorized
        # owners. The explicitly registered AI-self maintenance dimension also has
        # one narrow cross-owner contract: its User-readable summary may cite only
        # AI_SELF-owned sources. Every other single-dimension summary is same-owner.
        dimension = metadata.get("dimension")
        is_cross_dimension_digest = (
            metadata.get("summary_kind") == "cross_dimension_daily_digest"
            or dimension == "dim:daily_digest"
        )
        is_conversation_round = metadata.get("summary_kind") == "conversation_round"
        target_granularity = str(payload.get("granularity") or "").strip()
        target_rank = _SUMMARY_SCALE_RANK.get(target_granularity)
        if is_cross_dimension_digest:
            # The only cross-dimension contract is the legacy daily digest:
            # it may cite only authorized-owner day summaries.
            if dimension != "dim:daily_digest" or target_granularity != "day":
                self._summary_exclusion_cache[key] = True
                return True
        elif is_conversation_round:
            coverage = payload.get("coverage")
            coverage = coverage if isinstance(coverage, dict) else {}
            try:
                turn_start = int(metadata.get("turn_start"))
                turn_end = int(metadata.get("turn_end"))
                source_count = int(coverage.get("source_count"))
            except (TypeError, ValueError):
                self._summary_exclusion_cache[key] = True
                return True
            if (
                dimension != "dim:user_ai_interaction"
                or target_granularity != "conversation_round"
                or not str(metadata.get("session_id") or "").strip()
                or turn_start < 1
                or turn_end < turn_start
                or source_count != len(declared_refs)
                or source_count != (turn_end - turn_start + 1) * 2
                or coverage.get("complete") is not True
                or metadata.get("raw_drill_down_available") is not True
            ):
                self._summary_exclusion_cache[key] = True
                return True
        elif not isinstance(dimension, str) or not dimension.strip() or target_rank is None:
            self._summary_exclusion_cache[key] = True
            return True
        if is_cross_dimension_digest:
            allowed_source_subjects = self.summary_subject_ids
        elif dimension == AI_SELF_MAINTENANCE_DIMENSION:
            allowed_source_subjects = (
                (AI_SELF_SUBJECT_ID,)
                if AI_SELF_SUBJECT_ID in self.summary_subject_ids
                else ()
            )
        else:
            allowed_source_subjects = (subject_id,)
        dependency_type = (
            "digest_uses_day_summary"
            if is_cross_dimension_digest
            else "conversation_round_summary_uses_raw_dialogue"
            if is_conversation_round
            else "summary_uses_source"
        )
        edges = self._dependencies(
            subject_id=subject_id,
            dependency_type=dependency_type,
            dependent_ref=summary_ref,
            knowledge_cutoff=knowledge_cutoff,
            as_of_world_revision=summary_world_revision,
        )
        durable_refs = {
            (edge.dependency_ref.object_id, edge.dependency_ref.revision)
            for edge in edges
            if edge.dependency_ref.revision is not None
        }
        if len(edges) != len(declared_refs) or durable_refs != declared_refs:
            self._summary_exclusion_cache[key] = True
            return True

        visiting.add(key)
        excluded = False
        conversation_turn_roles: dict[int, set[str]] = {}
        try:
            for source_id, source_revision in declared_refs:
                source = self._read_payload_for_admission(
                    source_id,
                    revision=source_revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if source is None:
                    excluded = True
                    break
                if (
                    str(source.get("subject_id") or "") not in allowed_source_subjects
                    or not self._source_ref_is_current_and_active(
                        source_id, source_revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    excluded = True
                    break
                # A confirmed garbage audit excludes the exact source revision
                # even when the Observation itself remains physically intact.
                # Every derived Summary must inherit that decision before it can
                # enter chat recall, continuity, projections, or C14 scheduling.
                if (source_id, source_revision) in self._excluded:
                    excluded = True
                    break
                source_type = str(source.get("object_type") or "")
                if self._is_mechanical_ingest_failure(source_type, source):
                    excluded = True
                    break
                if (
                    str(source.get("status") or "active").strip().lower() != "active"
                    or bool(source.get("stale"))
                    or source.get("event_status") in {"rejected", "merged", "split"}
                ):
                    excluded = True
                    break
                if source_type == ObjectType.SUMMARY.value:
                    source_metadata = source.get("metadata")
                    source_metadata = source_metadata if isinstance(source_metadata, dict) else {}
                    source_dimension = source_metadata.get("dimension")
                    source_granularity = str(source.get("granularity") or "").strip()
                    if str(source.get("summary_status") or "current").strip().lower() != "current":
                        excluded = True
                        break
                    if is_cross_dimension_digest:
                        if (
                            source_granularity != "day"
                            or not isinstance(source_dimension, str)
                            or not source_dimension.strip()
                            or source_dimension == "dim:daily_digest"
                        ):
                            excluded = True
                            break
                    elif is_conversation_round:
                        excluded = True
                        break
                    else:
                        source_rank = _SUMMARY_SCALE_RANK.get(source_granularity)
                        if (
                            source_dimension != dimension
                            or source_rank is None
                            or target_rank is None
                            or source_rank >= target_rank
                        ):
                            excluded = True
                            break
                else:
                    # Maintenance summaries may legitimately aggregate both the
                    # dedicated maintenance axis and legacy AI-self source records.
                    # Keep this compatibility narrow; all other dimensions remain exact.
                    source_dimension = derive_dimension(source, source_type)
                    allowed_source_dimensions = (
                        {dimension, "dim:ai_self"}
                        if dimension == AI_SELF_MAINTENANCE_DIMENSION
                        else {dimension}
                    )
                    if (
                        is_cross_dimension_digest
                        or source_dimension not in allowed_source_dimensions
                    ):
                        excluded = True
                        break
                    elif dimension in {
                        "dim:ai_rapport_depth",
                        "dim:ai_promises_ledger",
                    }:
                        from aios_core.curves.provenance import (
                            LEGACY_AI_SELF_OWNER_ID,
                            ai_self_memory_is_owned_by_user,
                        )

                        summary_owner_id = str(
                            metadata.get("ai_self_owner_id")
                            or (
                                LEGACY_AI_SELF_OWNER_ID
                                if subject_id == AI_SELF_SUBJECT_ID
                                else subject_id
                            )
                        )
                        if (
                            not (
                                source_type == ObjectType.DIMENSION_CURVE_POINT.value
                                and dimension == "dim:ai_rapport_depth"
                            )
                            and not ai_self_memory_is_owned_by_user(
                                self.store,
                                source_id,
                                source_type,
                                source,
                                owner_user_id=summary_owner_id,
                                knowledge_cutoff=knowledge_cutoff,
                            )
                        ):
                            excluded = True
                            break
                    elif dimension == AI_SELF_MAINTENANCE_DIMENSION:
                        from aios_core.curves.provenance import (
                            LEGACY_AI_SELF_OWNER_ID,
                            ai_self_memory_is_owned_by_user,
                        )

                        summary_owner_id = str(
                            metadata.get("ai_self_owner_id")
                            or (
                                LEGACY_AI_SELF_OWNER_ID
                                if subject_id == AI_SELF_SUBJECT_ID
                                else subject_id
                            )
                        )
                        if not ai_self_memory_is_owned_by_user(
                            self.store,
                            source_id,
                            source_type,
                            source,
                            owner_user_id=summary_owner_id,
                            knowledge_cutoff=knowledge_cutoff,
                        ):
                            excluded = True
                            break
                    if is_conversation_round:
                        source_metadata = source.get("metadata")
                        source_metadata = (
                            source_metadata if isinstance(source_metadata, dict) else {}
                        )
                        if (
                            source_type != ObjectType.OBSERVATION.value
                            or source_metadata.get("dimension") != "dim:user_ai_interaction"
                            or str(source_metadata.get("session_id") or "")
                            != str(metadata.get("session_id") or "")
                            or str(source_metadata.get("role") or "") not in {"user", "assistant"}
                        ):
                            excluded = True
                            break
                        try:
                            source_turn = int(source_metadata.get("turn_index"))
                        except (TypeError, ValueError):
                            excluded = True
                            break
                        if not (turn_start <= source_turn <= turn_end):
                            excluded = True
                            break
                        role = str(source_metadata.get("role") or "")
                        roles_for_turn = conversation_turn_roles.setdefault(
                            source_turn,
                            set(),
                        )
                        if role in roles_for_turn:
                            excluded = True
                            break
                        roles_for_turn.add(role)
                # The full nested provenance closure is checked below after
                # confirming this pinned source is still its owner's current revision.
                # A source must still be the latest revision at this knowledge cut.
                latest_source = self._read_payload_for_admission(
                    source_id,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if latest_source is None:
                    excluded = True
                    break
                if int(latest_source.get("revision") or 0) != source_revision:
                    excluded = True
                    break
                if source_type == ObjectType.SUMMARY.value:
                    child_excluded = self._summary_is_excluded(
                        object_id=source_id,
                        revision=source_revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                elif source_type == ObjectType.CLAIM.value:
                    child_excluded = self._claim_is_excluded(
                        object_id=source_id,
                        revision=source_revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                elif (
                    source_type == ObjectType.DIMENSION_CURVE_POINT.value
                    and dimension == "dim:ai_rapport_depth"
                ):
                    summary_owner_id = str(
                        metadata.get("ai_self_owner_id") or "user_1"
                    )
                    child_excluded = self._rapport_curve_point_is_excluded(
                        payload=source,
                        owner_user_id=summary_owner_id,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                elif source_type == ObjectType.EVIDENCE_SET.value:
                    child_excluded = self._evidence_set_is_excluded(
                        object_id=source_id,
                        revision=source_revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                else:
                    source_key = (source_id, source_revision)
                    if source_key in visiting:
                        child_excluded = True
                    else:
                        visiting.add(source_key)
                        try:
                            child_excluded = self._referenced_objects_are_excluded(
                                payload=source,
                                visiting=visiting,
                                knowledge_cutoff=knowledge_cutoff,
                            )
                        finally:
                            visiting.discard(source_key)
                if child_excluded:
                    excluded = True
                    break
            if is_conversation_round and not excluded:
                expected_turns = set(range(turn_start, turn_end + 1))
                if (
                    set(conversation_turn_roles) != expected_turns
                    or any(
                        roles != {"user", "assistant"}
                        for roles in conversation_turn_roles.values()
                    )
                ):
                    excluded = True
        finally:
            visiting.discard(key)

        self._summary_exclusion_cache[key] = excluded
        return excluded

    def _shared_ai_self_observation_is_admitted(
        self,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Validate a private Observation only as hidden AI-self derivation input.

        The owner-scoped validator is deliberately separate from this reader's
        subject scope. It enforces the owner's confirmed-garbage audit without
        granting the reader access to the Observation or its private World.
        """
        source_subject = str(payload.get("subject_id") or "")
        source_key = (
            str(payload.get("object_id") or ""),
            int(payload.get("revision") or 0),
        )
        if (
            str(payload.get("object_type") or "") != ObjectType.OBSERVATION.value
            or not source_subject
            or source_subject == AI_SELF_SUBJECT_ID
            or source_subject in self.subject_ids
            or not source_key[0]
            or source_key[1] < 1
            or self._is_mechanical_ingest_failure(
                ObjectType.OBSERVATION.value,
                payload,
            )
            or source_key in self._excluded
            or not self._source_ref_is_current_and_active(
                source_key[0],
                source_key[1],
                knowledge_cutoff=knowledge_cutoff,
            )
        ):
            return False

        owner_admission = GarbageSourceAdmission(
            store=self.store,
            subject_ids=(source_subject,),
        )
        return owner_admission.is_admitted(
            source_key[0],
            ObjectType.OBSERVATION.value,
            payload,
            knowledge_cutoff=knowledge_cutoff,
        )

    def _evidence_set_is_excluded(
        self,
        *,
        object_id: str,
        revision: int,
        payload: dict[str, Any],
        visiting: set[tuple[str, int]],
        knowledge_cutoff: datetime | None,
        allow_shared_ai_self_derivation: bool = False,
        allow_counter_only: bool = False,
    ) -> bool:
        """Validate positive closure; preserve explicit counter evidence as audit lineage."""
        key = (object_id, revision)
        cache = (
            {}
            if allow_counter_only
            else (
                self._shared_ai_self_evidence_exclusion_cache
                if allow_shared_ai_self_derivation
                else self._evidence_exclusion_cache
            )
        )
        if key in self._excluded:
            return True
        if not self._source_ref_is_current_and_active(
            object_id, revision, knowledge_cutoff=knowledge_cutoff
        ):
            cache[key] = True
            return True
        cached = cache.get(key)
        if cached is not None:
            return cached
        if key in visiting:
            cache[key] = True
            return True
        try:
            evidence = EvidenceSet.model_validate(payload)
        except Exception:
            cache[key] = True
            return True
        if (
            str(payload.get("object_type") or "") != ObjectType.EVIDENCE_SET.value
            or evidence.subject_id not in self.subject_ids
            or evidence.stale
        ):
            cache[key] = True
            return True

        # Only known cognition writers mirror negative pins into member_refs.
        # Do not infer a counter role from arbitrary payload metadata alone, and
        # never remove an explicitly declared support_refs/context_refs pin.
        counter_ref_keys = {
            (ref.object_id, ref.revision)
            for ref in evidence.counter_refs
        }
        evidence_metadata = evidence.metadata
        writer_counter_member_mirror = (
            (
                evidence.created_by == "cognition_writeback:counter_evidence"
                and evidence_metadata.get("writeback_kind") == "cognition_counter_evidence"
            )
            or (
                evidence.created_by == "cognition_revision:counter_evidence"
                and evidence_metadata.get("revision_mode") == "revise"
            )
            or (
                evidence.created_by == "cognition_revision:evidence"
                and evidence_metadata.get("revision_mode") == "retract"
            )
        )
        member_positive_refs = tuple(
            ref
            for ref in evidence.member_refs
            if not (
                writer_counter_member_mirror
                and (ref.object_id, ref.revision) in counter_ref_keys
            )
        )
        # support_refs and context_refs are always positive declarations, even
        # when the same exact pin is also retained in counter_refs for audit.
        positive_refs = (
            *member_positive_refs,
            *evidence.support_refs,
            *evidence.context_refs,
        )
        counter_only = (
            bool(evidence.counter_refs)
            and evidence.selector is None
            and not positive_refs
            and len({(ref.object_id, ref.revision) for ref in evidence.counter_refs})
                == len(evidence.counter_refs)
            and all(ref.revision is not None for ref in evidence.counter_refs)
        )
        if counter_only and not allow_counter_only:
            cache[key] = True
            return True

        if allow_shared_ai_self_derivation:
            evidence_metadata = evidence.metadata
            evidence_domain = str(evidence_metadata.get("ai_domain") or "")
            evidence_dimension = evidence_metadata.get("dimension")
            if (
                evidence.subject_id != AI_SELF_SUBJECT_ID
                or evidence_metadata.get("ai_world") is not True
                or not (
                    (evidence_domain == "self" and evidence_dimension == "dim:ai_self")
                    or (
                        evidence_domain == "calibration"
                        and evidence_dimension == "dim:ai_calibration"
                    )
                )
                or evidence.selector is not None
                or evidence.counter_refs
                or evidence.context_refs
                or not evidence.member_refs
            ):
                cache[key] = True
                return True

        source_refs = positive_refs
        # A selector may describe how to find evidence, but dimension refs are
        # not the selected evidence itself. Selector-only EvidenceSets have no
        # durable source closure and must not be exposed as grounded memory.
        if not source_refs and not counter_only:
            cache[key] = True
            return True
        selector_dimension_refs = (
            evidence.selector.dimension_refs
            if evidence.selector is not None
            else ()
        )

        visiting.add(key)
        excluded = False
        try:
            # Selector dimension refs identify registered axes; they are not
            # observations or other evidence members. Validate their object
            # type separately instead of silently treating them as source facts.
            for counter_ref in evidence.counter_refs:
                if counter_ref.revision is None:
                    excluded = True
                    break
                counter_payload = self._read_payload_for_admission(
                    counter_ref.object_id,
                    revision=counter_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                # Negative evidence remains an audit reference after ordinary
                # retraction or confirmed-garbage review. It must still be pinned,
                # durable at this knowledge cut, and owned by the EvidenceSet's
                # subject; it is never positive support.
                if (
                    counter_payload is None
                    or str(counter_payload.get("subject_id") or "") != evidence.subject_id
                    or evidence.subject_id not in self.subject_ids
                ):
                    excluded = True
                    break

            for dimension_ref in selector_dimension_refs:
                if excluded:
                    break
                if dimension_ref.revision is None:
                    excluded = True
                    break
                dimension_payload = self._read_payload_for_admission(
                    dimension_ref.object_id,
                    revision=dimension_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if dimension_payload is None:
                    excluded = True
                    break
                if (
                    str(dimension_payload.get("object_type") or "")
                    != ObjectType.DIMENSION_DEFINITION.value
                    or str(dimension_payload.get("subject_id") or "")
                    not in self.subject_ids
                ):
                    excluded = True
                    break

            seen: set[tuple[str, int]] = set()
            shared_source_owner: str | None = None
            for ref in source_refs:
                if excluded:
                    break
                if ref.revision is None:
                    excluded = True
                    break
                ref_key = (ref.object_id, ref.revision)
                if ref_key in seen:
                    continue
                seen.add(ref_key)
                source = self._read_payload_for_admission(
                    ref.object_id,
                    revision=ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if source is None:
                    excluded = True
                    break
                source_type = str(source.get("object_type") or "")
                source_subject = str(source.get("subject_id") or "")
                if allow_shared_ai_self_derivation:
                    if (
                        source_type != ObjectType.OBSERVATION.value
                        or not source_subject
                        or source_subject == AI_SELF_SUBJECT_ID
                        or (
                            shared_source_owner is not None
                            and source_subject != shared_source_owner
                        )
                    ):
                        excluded = True
                        break
                    shared_source_owner = source_subject
                source_owner_admitted = source_subject in self.subject_ids
                if not source_owner_admitted and allow_shared_ai_self_derivation:
                    source_owner_admitted = self._shared_ai_self_observation_is_admitted(
                        source,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                if (
                    not source_owner_admitted
                    or self._is_mechanical_ingest_failure(source_type, source)
                    or ref_key in self._excluded
                    or not self._source_ref_is_current_and_active(
                        ref.object_id, ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    excluded = True
                    break
                if source_type == ObjectType.EVIDENCE_SET.value:
                    if self._evidence_set_is_excluded(
                        object_id=ref.object_id,
                        revision=ref.revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                        allow_shared_ai_self_derivation=allow_shared_ai_self_derivation,
                    ):
                        excluded = True
                        break
                elif source_type == ObjectType.SUMMARY.value:
                    if self._summary_is_excluded(
                        object_id=ref.object_id,
                        revision=ref.revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    ):
                        excluded = True
                        break
                elif source_type == ObjectType.CLAIM.value:
                    if self._claim_is_excluded(
                        object_id=ref.object_id,
                        revision=ref.revision,
                        payload=source,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                    ):
                        excluded = True
                        break
                else:
                    # Event and other first-class World containers may carry
                    # additional pinned provenance. Do not treat them as leaves:
                    # recursively validate their declared reference closure.
                    if ref_key in visiting:
                        excluded = True
                        break
                    visiting.add(ref_key)
                    try:
                        child_excluded = self._referenced_objects_are_excluded(
                            payload=source,
                            visiting=visiting,
                            knowledge_cutoff=knowledge_cutoff,
                        )
                    finally:
                        visiting.discard(ref_key)
                    if child_excluded:
                        excluded = True
                        break
        finally:
            visiting.discard(key)

        cache[key] = excluded
        return excluded

    def _historical_claim_revision_is_linked(
        self,
        object_id: str,
        revision: int,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Verify a complete same-owner revise/retract chain for explicit history reads."""
        try:
            requested = Claim.model_validate(payload)
            latest_payload = self._read_payload_for_admission(
                object_id,
                knowledge_cutoff=knowledge_cutoff,
            )
            if latest_payload is None:
                return False
            latest = Claim.model_validate(latest_payload)
        except Exception:
            return False
        if (
            requested.object_id != object_id
            or requested.revision != revision
            or requested.subject_id not in self.subject_ids
            or latest.object_id != object_id
            or latest.subject_id != requested.subject_id
            or latest.revision <= revision
        ):
            return False
        for next_revision in range(revision + 1, latest.revision + 1):
            raw = self._read_payload_for_admission(
                object_id,
                revision=next_revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if raw is None:
                return False
            try:
                linked = Claim.model_validate(raw)
            except Exception:
                return False
            metadata = linked.metadata
            if (
                linked.object_id != object_id
                or linked.revision != next_revision
                or linked.subject_id != requested.subject_id
                or metadata.get("revision_mode") not in {"revise", "retract"}
                or metadata.get("supersedes_revision") != next_revision - 1
            ):
                return False
        return True

    def _claim_is_excluded(
        self,
        *,
        object_id: str,
        revision: int,
        payload: dict[str, Any],
        visiting: set[tuple[str, int]],
        knowledge_cutoff: datetime | None,
        allow_historical_revision: bool = False,
    ) -> bool:
        """Reject Claims whose pinned evidence/source closure contains excluded sources."""
        key = (object_id, revision)
        if key in self._excluded:
            return True
        if not allow_historical_revision:
            if not self._source_ref_is_current_and_active(
                object_id, revision, knowledge_cutoff=knowledge_cutoff
            ):
                self._claim_exclusion_cache[key] = True
                return True
            cached = self._claim_exclusion_cache.get(key)
            if cached is not None:
                return cached
        if key in visiting:
            if not allow_historical_revision:
                self._claim_exclusion_cache[key] = True
            return True
        try:
            claim = Claim.model_validate(payload)
        except Exception:
            self._claim_exclusion_cache[key] = True
            return True

        claim_metadata = claim.metadata
        ai_domain = str(claim_metadata.get("ai_domain") or "")
        claim_dimension = claim_metadata.get("dimension")
        allow_shared_ai_self_derivation = (
            claim.subject_id == AI_SELF_SUBJECT_ID
            and claim_metadata.get("ai_world") is True
            and (
                (ai_domain == "self" and claim_dimension == "dim:ai_self")
                or (
                    ai_domain == "calibration"
                    and claim_dimension == "dim:ai_calibration"
                )
            )
        )

        # Positive support determines whether a Claim may enter memory. Counter
        # EvidenceSets are explicitly negative/audit lineage: they remain
        # inspectable through compare_claims even when they cite confirmed garbage.
        # They never become positive support through this path.
        evidence_refs: dict[tuple[str, int], ObjectRef] = {}
        for evidence_ref in claim.support_evidence_set_refs:
            if evidence_ref.revision is None:
                if not allow_historical_revision:
                    self._claim_exclusion_cache[key] = True
                return True
            evidence_refs[(evidence_ref.object_id, evidence_ref.revision)] = evidence_ref

        counter_evidence_refs: dict[tuple[str, int], ObjectRef] = {}
        for evidence_ref in claim.counter_evidence_set_refs:
            if evidence_ref.revision is None:
                if not allow_historical_revision:
                    self._claim_exclusion_cache[key] = True
                return True
            counter_evidence_refs[(evidence_ref.object_id, evidence_ref.revision)] = evidence_ref

        # A subset of first-class cognition (notably AI-self promises) pins
        # EvidenceSets through WorldObject.source_refs rather than Claim's typed
        # support_evidence_set_refs. Resolve both representations identically.
        direct_source_refs: dict[tuple[str, int], ObjectRef] = {}
        raw_source_refs = payload.get("source_refs") or []
        if not isinstance(raw_source_refs, list):
            self._claim_exclusion_cache[key] = True
            return True
        try:
            pinned_sources: list[ObjectRef] = []
            for raw_ref in raw_source_refs:
                source_ref = SourceRef.model_validate(raw_ref)
                if source_ref.revision is None:
                    self._claim_exclusion_cache[key] = True
                    return True
                pinned_sources.append(
                    ObjectRef(
                        object_id=source_ref.object_id,
                        revision=source_ref.revision,
                    )
                )
        except Exception:
            self._claim_exclusion_cache[key] = True
            return True

        for pinned in pinned_sources:
            source_payload = self._read_payload_for_admission(
                pinned.object_id,
                revision=pinned.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if source_payload is None:
                self._claim_exclusion_cache[key] = True
                return True
            source_key = (pinned.object_id, pinned.revision)
            if str(source_payload.get("object_type") or "") == ObjectType.EVIDENCE_SET.value:
                evidence_refs[source_key] = pinned
            else:
                direct_source_refs[source_key] = pinned

        # Cross-user sharing is limited to one direct EvidenceSet. A second
        # EvidenceSet, a direct source ref, or any nested Claim/container remains
        # subject-scoped and cannot be laundered through AI-self cognition.
        allow_shared_ai_self_derivation = (
            allow_shared_ai_self_derivation
            and len(evidence_refs) == 1
            and not direct_source_refs
        )

        # Counter-only lineage cannot ground a Claim. A Claim with positive roots
        # may additionally retain counter sets as a separate audit channel.
        if not evidence_refs and not direct_source_refs:
            excluded = bool(counter_evidence_refs)
            if not allow_historical_revision:
                self._claim_exclusion_cache[key] = excluded
            return excluded

        def is_same_promise_history_revision(
            source_ref: ObjectRef,
            source_payload: dict[str, Any],
        ) -> bool:
            """Recognize only a prior revision of this exact AI-self Promise.

            Promise state transitions pin their prior Claim revision as immutable
            lineage. That one edge is historical rather than a stale external source.
            The current revision must still carry every source pinned by the prior
            revision, so all external evidence is independently revalidated below.
            """
            if (
                source_ref.object_id != object_id
                or source_ref.revision is None
                or source_ref.revision >= revision
            ):
                return False
            source_key = (source_ref.object_id, source_ref.revision)
            # A durable garbage/retraction decision always outranks lineage.
            if source_key in self._excluded:
                return False
            if (
                source_payload.get("object_type") != ObjectType.CLAIM.value
                or source_payload.get("object_id") != object_id
                or int(source_payload.get("revision") or 0) != source_ref.revision
                or str(source_payload.get("status") or "active").strip().lower()
                in self._INACTIVE_SOURCE_STATUSES
            ):
                return False
            try:
                historical_claim = Claim.model_validate(source_payload)
            except Exception:
                return False

            current_metadata = claim.metadata
            historical_metadata = historical_claim.metadata
            if (
                claim.object_id != object_id
                or claim.revision != revision
                or claim.subject_id != AI_SELF_SUBJECT_ID
                or claim.claim_type is not ClaimType.PROMISE
                or current_metadata.get("dimension") != "dim:ai_promises_ledger"
                or historical_claim.subject_id != AI_SELF_SUBJECT_ID
                or historical_claim.claim_type is not ClaimType.PROMISE
                or historical_metadata.get("dimension") != "dim:ai_promises_ledger"
            ):
                return False

            def promise_owner(metadata: Mapping[str, Any]) -> str | None:
                target = str(metadata.get("target_user_id") or "user_1").strip()
                explicit_owner = metadata.get("ai_self_owner_id")
                if explicit_owner is not None and str(explicit_owner).strip() != target:
                    return None
                return target or None

            if (
                promise_owner(current_metadata) is None
                or promise_owner(current_metadata)
                != promise_owner(historical_metadata)
            ):
                return False

            # State transitions must preserve the prior revision's full positive
            # source closure. Those direct refs are checked by source_is_excluded;
            # do not recurse through the stale Claim as though it were latest.
            prior_refs = (
                *historical_claim.source_refs,
                *historical_claim.support_evidence_set_refs,
            )
            if any(ref.revision is None for ref in prior_refs):
                return False
            current_ref_keys = set(direct_source_refs) | set(evidence_refs)
            prior_ref_keys = {
                (ref.object_id, int(ref.revision))
                for ref in prior_refs
            }
            return prior_ref_keys.issubset(current_ref_keys)

        def source_is_excluded(source_ref: ObjectRef) -> bool:
            if source_ref.revision is None:
                return True
            source_key = (source_ref.object_id, source_ref.revision)
            if source_key in visiting:
                return True
            source_payload = self._read_payload_for_admission(
                source_ref.object_id,
                revision=source_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if source_payload is None:
                return True
            source_subject = str(source_payload.get("subject_id") or "")
            source_type = str(source_payload.get("object_type") or "")
            source_owner_admitted = source_subject in self.subject_ids
            if not source_owner_admitted and allow_shared_ai_self_derivation:
                source_owner_admitted = self._shared_ai_self_observation_is_admitted(
                    source_payload,
                    knowledge_cutoff=knowledge_cutoff,
                )
            if (
                not source_owner_admitted
                or self._is_mechanical_ingest_failure(source_type, source_payload)
                or source_key in self._excluded
            ):
                return True
            if (
                source_ref.object_id == object_id
                and source_ref.revision < revision
            ):
                return not is_same_promise_history_revision(source_ref, source_payload)
            if not self._source_ref_is_current_and_active(
                source_ref.object_id,
                source_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            ):
                return True
            if source_type == ObjectType.SUMMARY.value:
                return self._summary_is_excluded(
                    object_id=source_ref.object_id,
                    revision=source_ref.revision,
                    payload=source_payload,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                )
            if source_type == ObjectType.CLAIM.value:
                return self._claim_is_excluded(
                    object_id=source_ref.object_id,
                    revision=source_ref.revision,
                    payload=source_payload,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                )
            if source_type == ObjectType.EVIDENCE_SET.value:
                return self._evidence_set_is_excluded(
                    object_id=source_ref.object_id,
                    revision=source_ref.revision,
                    payload=source_payload,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                    allow_shared_ai_self_derivation=allow_shared_ai_self_derivation,
                )

            # Other pinned World containers may themselves carry provenance refs.
            # Traverse their closure too; ordinary leaf objects have no such refs.
            visiting.add(source_key)
            try:
                return self._referenced_objects_are_excluded(
                    payload=source_payload,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                )
            finally:
                visiting.discard(source_key)

        visiting.add(key)
        excluded = False
        try:
            for counter_ref in counter_evidence_refs.values():
                counter_payload = self._read_payload_for_admission(
                    counter_ref.object_id,
                    revision=counter_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if (
                    counter_payload is None
                    or str(counter_payload.get("object_type") or "")
                    != ObjectType.EVIDENCE_SET.value
                    or str(counter_payload.get("subject_id") or "") != claim.subject_id
                    or self._evidence_set_is_excluded(
                        object_id=counter_ref.object_id,
                        revision=int(counter_ref.revision),
                        payload=counter_payload,
                        visiting=visiting,
                        knowledge_cutoff=knowledge_cutoff,
                        allow_counter_only=True,
                    )
                ):
                    excluded = True
                    break

            for source_ref in direct_source_refs.values():
                if excluded:
                    break
                if source_is_excluded(source_ref):
                    excluded = True
                    break

            seen_evidence_refs: set[tuple[str, int]] = set()
            for evidence_ref in evidence_refs.values():
                if excluded:
                    break
                if evidence_ref.revision is None:
                    excluded = True
                    break
                evidence_key = (evidence_ref.object_id, evidence_ref.revision)
                if evidence_key in seen_evidence_refs:
                    continue
                seen_evidence_refs.add(evidence_key)
                evidence_payload = self._read_payload_for_admission(
                    evidence_ref.object_id,
                    revision=evidence_ref.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
                if evidence_payload is None:
                    excluded = True
                    break
                try:
                    evidence = EvidenceSet.model_validate(evidence_payload)
                except Exception:
                    excluded = True
                    break
                if (
                    evidence_payload.get("object_type") != ObjectType.EVIDENCE_SET.value
                    or evidence.subject_id not in self.subject_ids
                    or evidence.stale
                    or not self._source_ref_is_current_and_active(
                        evidence_ref.object_id, evidence_ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    excluded = True
                    break
                source_refs = (
                    *evidence.member_refs,
                    *evidence.support_refs,
                    *evidence.counter_refs,
                    *evidence.context_refs,
                )
                if not source_refs:
                    # Selector-only sets do not expose the exact source closure
                    # needed to re-evaluate admission of an existing Claim.
                    excluded = True
                    break
                seen_source_refs: set[tuple[str, int]] = set()
                for source_ref in source_refs:
                    if source_ref.revision is None:
                        excluded = True
                        break
                    source_key = (source_ref.object_id, source_ref.revision)
                    if source_key in seen_source_refs:
                        continue
                    seen_source_refs.add(source_key)
                    if source_is_excluded(source_ref):
                        excluded = True
                        break
        finally:
            visiting.discard(key)

        if not allow_historical_revision:
            self._claim_exclusion_cache[key] = excluded
        return excluded

    _PROVENANCE_REFERENCE_FIELDS = (
        "source_refs",
        "evidence_refs",
        "evidence_set_refs",
        "support_evidence_set_refs",
        "counter_evidence_set_refs",
        "input_refs",
        "counterexample_refs",
        "identity_claim_refs",
        "left",
        "right",
        "dimension_ref",
        "member_ref",
        "basis_refs",
        "output_dimension_ref",
        "primary_claim_refs",
        "participant_refs",
        "supersedes_refs",
        "merged_into_ref",
        "split_from_ref",
        "split_child_refs",
        "action_ref",
        "task_ref",
        "baseline_refs",
        "transition_evidence_set_refs",
        "source_claim_ref",
        "actual_outcome_ref",
        "target_ref",
        "evidence_set_ref",
        "claim_refs",
        "related_dimension_refs",
        "related_event_refs",
        "related_task_refs",
        "goal_ref",
        "reason_refs",
        "dependency_refs",
        "related_entity_refs",
        "execution_refs",
        "outcome_refs",
        "wake_ref",
        "supersedes_ref",
        "life_chapter_ref",
        "source_summary_ref",
        "source_evidence_set_ref",
        "key_event_refs",
        "key_claim_refs",
        "dimension_refs",
        "dependent_ref",
        "dependency_ref",
        "record_refs",
        "positive_case_refs",
        "negative_case_refs",
        "target_claim_ref",
        "retraction_claim_ref",
    )

    def _event_supersedes_lineage_is_valid(
        self,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Validate Event lineage without treating prior revisions as live source material."""
        if str(payload.get("object_type") or "") != ObjectType.EVENT.value:
            return True

        raw_refs = payload.get("supersedes_refs", [])
        if not isinstance(raw_refs, list):
            return False
        event_id = str(payload.get("object_id") or "").strip()
        subject_id = str(payload.get("subject_id") or "").strip()
        try:
            current_revision = int(payload.get("revision") or 0)
        except (TypeError, ValueError, OverflowError):
            return False

        if str(payload.get("event_status") or "") == "revised" and not raw_refs:
            return False
        if not raw_refs:
            return True
        if not event_id or not subject_id or current_revision < 2:
            return False

        seen: set[tuple[str, int]] = set()
        for raw_ref in raw_refs:
            if isinstance(raw_ref, Mapping) and isinstance(raw_ref.get("revision"), bool):
                return False
            try:
                ref = ObjectRef.model_validate(raw_ref)
            except Exception:
                return False
            if ref.revision is None:
                return False
            identity = (ref.object_id, int(ref.revision))
            if (
                identity in seen
                or ref.object_id != event_id
                or int(ref.revision) >= current_revision
            ):
                return False
            seen.add(identity)

            predecessor = self._read_payload_for_admission(
                ref.object_id,
                revision=int(ref.revision),
                knowledge_cutoff=knowledge_cutoff,
            )
            if (
                predecessor is None
                or str(predecessor.get("object_type") or "") != ObjectType.EVENT.value
                or str(predecessor.get("subject_id") or "") != subject_id
                or predecessor.get("revision") != int(ref.revision)
            ):
                return False
        return True

    def _referenced_objects_are_excluded(
        self,
        *,
        payload: dict[str, Any],
        visiting: set[tuple[str, int]],
        knowledge_cutoff: datetime | None,
    ) -> bool:
        """Recursively validate first-class pinned references on World containers."""
        raw_refs: list[Any] = []
        for field_name in self._PROVENANCE_REFERENCE_FIELDS:
            # Event supersession is historical identity lineage, not live source content.
            if (
                field_name == "supersedes_refs"
                and str(payload.get("object_type") or "") == ObjectType.EVENT.value
            ):
                continue
            value = payload.get(field_name)
            if isinstance(value, Mapping):
                raw_refs.append(value)
            elif isinstance(value, list):
                raw_refs.extend(value)

        for raw_ref in raw_refs:
            try:
                parsed = SourceRef.model_validate(raw_ref)
            except Exception:
                return True
            if parsed.revision is None:
                return True
            ref_key = (parsed.object_id, int(parsed.revision))
            if ref_key in self._excluded or ref_key in visiting:
                return True
            source = self._read_payload_for_admission(
                parsed.object_id,
                revision=parsed.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            if source is None:
                return True

            source_type = str(source.get("object_type") or "")
            source_subject = str(source.get("subject_id") or "")
            if (
                source_type == ObjectType.EVENT.value
                and not self._event_supersedes_lineage_is_valid(
                    source,
                    knowledge_cutoff=knowledge_cutoff,
                )
            ):
                return True
            if (
                source_subject not in self.subject_ids
                or self._is_mechanical_ingest_failure(source_type, source)
                or not self._source_ref_is_current_and_active(
                    parsed.object_id, parsed.revision,
                    knowledge_cutoff=knowledge_cutoff,
                )
            ):
                return True

            if source_type == ObjectType.SUMMARY.value:
                if self._summary_is_excluded(
                    object_id=parsed.object_id,
                    revision=int(parsed.revision),
                    payload=source,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    return True
                continue
            if source_type == ObjectType.CLAIM.value:
                if self._claim_is_excluded(
                    object_id=parsed.object_id,
                    revision=int(parsed.revision),
                    payload=source,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    return True
                continue
            if source_type == ObjectType.EVIDENCE_SET.value:
                if self._evidence_set_is_excluded(
                    object_id=parsed.object_id,
                    revision=int(parsed.revision),
                    payload=source,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    return True
                continue

            visiting.add(ref_key)
            try:
                if self._referenced_objects_are_excluded(
                    payload=source,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    return True
            finally:
                visiting.discard(ref_key)
        return False

    def is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
        allow_historical_claim_revision: bool = False,
        allow_counter_only_audit: bool = False,
    ) -> bool:
        # A rejected adapter payload remains an auditable World object, not memory.
        if self._is_mechanical_ingest_failure(object_type, payload):
            return False

        cutoff = (
            None
            if knowledge_cutoff is None
            else as_utc(knowledge_cutoff, "knowledge_cutoff")
        )
        world_revision = self.store.current_world_revision()
        if (
            world_revision != self._world_revision
            or cutoff != self._knowledge_cutoff
        ):
            self._rebuild(world_revision, cutoff)
        source_revision = int(payload.get("revision") or 0)
        if (object_id, source_revision) in self._excluded:
            return False
        historical_claim = (
            str(object_type) == ObjectType.CLAIM.value
            and allow_historical_claim_revision
            and self._historical_claim_revision_is_linked(
                object_id,
                source_revision,
                payload,
                knowledge_cutoff=cutoff,
            )
        )
        # Durable World objects must be current except for an explicit comparison
        # of a complete, same-owner Claim revision chain.
        if object_type in {kind.value for kind in ObjectType} and not historical_claim:
            if not self._source_ref_is_current_and_active(
                object_id, source_revision, knowledge_cutoff=cutoff
            ):
                return False
        if (
            str(object_type) == ObjectType.EVENT.value
            and not self._event_supersedes_lineage_is_valid(
                payload,
                knowledge_cutoff=cutoff,
            )
        ):
            return False
        if str(object_type) == ObjectType.SUMMARY.value:
            return not self._summary_is_excluded(
                object_id=object_id,
                revision=source_revision,
                payload=payload,
                visiting=set(),
                knowledge_cutoff=cutoff,
            )
        if str(object_type) == ObjectType.CLAIM.value:
            return not self._claim_is_excluded(
                object_id=object_id,
                revision=source_revision,
                payload=payload,
                visiting=set(),
                knowledge_cutoff=cutoff,
                allow_historical_revision=historical_claim,
            )
        if str(object_type) == ObjectType.EVIDENCE_SET.value:
            # Counter-only EvidenceSets are readable only through an explicit
            # audit request. Ordinary recall, search, and prompt callers retain
            # the default False so negative evidence cannot surface as memory.
            return not self._evidence_set_is_excluded(
                object_id=object_id,
                revision=source_revision,
                payload=payload,
                visiting=set(),
                knowledge_cutoff=cutoff,
                allow_counter_only=allow_counter_only_audit,
            )
        if (
            str(object_type) == ObjectType.DIMENSION_CURVE_POINT.value
            and str(payload.get("subject_id") or "") == AI_SELF_SUBJECT_ID
            and isinstance(payload.get("metadata"), dict)
            and payload["metadata"].get("dimension") == "dim:ai_rapport_depth"
        ):
            # Rapport points are immutable snapshots: their EvidenceSet pins
            # historical Promise revisions, while current admission must still
            # inspect the latest Promise revision for owner/garbage decisions.
            # The generic walker requires every EvidenceSet member to remain
            # latest, which incorrectly rejects a valid pre-cancellation point.
            from aios_core.curves.provenance import LEGACY_AI_SELF_OWNER_ID

            owner_user_id = str(
                payload["metadata"].get("ai_self_owner_id")
                or LEGACY_AI_SELF_OWNER_ID
            ).strip()
            if not owner_user_id:
                return False
            return not self._rapport_curve_point_is_excluded(
                payload=payload,
                owner_user_id=owner_user_id,
                visiting=set(),
                knowledge_cutoff=cutoff,
            )
        if any(payload.get(field_name) for field_name in self._PROVENANCE_REFERENCE_FIELDS):
            return not self._referenced_objects_are_excluded(
                payload=payload,
                visiting={(object_id, source_revision)},
                knowledge_cutoff=cutoff,
            )
        return True

    def __call__(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
    ) -> bool:
        return self.is_admitted(object_id, object_type, payload)
