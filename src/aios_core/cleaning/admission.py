"""Durable source admission based on confirmed cognition-layer retractions.

Canonical Reality observations are retained. A confirmed garbage retraction creates
an immutable Claim revision, a pinned EvidenceSet and Dependency edges back to the
exact source revisions. This policy uses that durable dependency graph rather than
caller-controlled metadata flags.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from aios_core.contracts.enums import ObjectType
from aios_core.contracts.models import Claim, Dependency, EvidenceSet
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import as_utc
from aios_core.storage.sqlite_store import SQLiteWorldStore


class GarbageSourceAdmission:
    """Exclude exact source revisions cited by any durably retracted Claim.

    Retraction is a historical event. Its dependency edge remains authoritative
    even if a later process adds another Claim revision. The snapshot refreshes
    whenever the authoritative World revision advances.
    """

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        subject_ids: Iterable[str],
    ) -> None:
        subjects = tuple(dict.fromkeys(
            str(value).strip() for value in subject_ids if str(value).strip()
        ))
        if not subjects:
            raise ValueError("source admission requires at least one subject")
        self.store = store
        self.subject_ids = subjects
        self._world_revision = -1
        self._knowledge_cutoff: datetime | None = None
        self._excluded: frozenset[tuple[str, int]] = frozenset()
        self._summary_exclusion_cache: dict[tuple[str, int], bool] = {}

    def _dependencies(
        self,
        *,
        subject_id: str,
        dependency_type: str,
        dependent_ref: ObjectRef,
        knowledge_cutoff: datetime | None = None,
    ) -> list[Dependency]:
        rows = self.store.iter_latest_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id=subject_id,
            knowledge_cutoff=knowledge_cutoff,
            payload_equals={
                "dependency_type": dependency_type,
                "dependent_ref.object_id": dependent_ref.object_id,
                "dependent_ref.revision": dependent_ref.revision,
            },
        )
        return [Dependency.model_validate(row) for row in rows]

    def _rebuild(
        self,
        world_revision: int,
        knowledge_cutoff: datetime | None,
    ) -> None:
        excluded: set[tuple[str, int]] = set()
        for subject_id in self.subject_ids:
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

                try:
                    raw_claim = self.store.get_payload(
                        claim_ref.object_id,
                        revision=claim_ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    claim = Claim.model_validate(raw_claim)
                    raw_evidence = self.store.get_payload(
                        evidence_ref.object_id,
                        revision=evidence_ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                    evidence = EvidenceSet.model_validate(raw_evidence)
                except Exception as exc:
                    raise ValueError(
                        "durable garbage retraction dependency chain is incomplete"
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
                if durable_refs != declared_refs:
                    raise ValueError(
                        "durable garbage source evidence dependencies are incomplete"
                    )
                excluded.update(declared_refs)
                excluded.add((claim.object_id, claim.revision - 1))

        self._excluded = frozenset(excluded)
        self._summary_exclusion_cache.clear()
        self._world_revision = world_revision
        self._knowledge_cutoff = knowledge_cutoff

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
        cached = self._summary_exclusion_cache.get(key)
        if cached is not None:
            return cached
        if key in visiting:
            # A cyclic summary dependency cannot be admitted as trustworthy memory.
            self._summary_exclusion_cache[key] = True
            return True
        if str(payload.get("object_type") or "") != ObjectType.SUMMARY.value:
            return False

        subject_id = str(payload.get("subject_id") or "")
        refs_payload = payload.get("source_refs")
        if subject_id not in self.subject_ids or not isinstance(refs_payload, list):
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

        summary_ref = ObjectRef(object_id=object_id, revision=revision)
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        # Single-dimension summaries and the cross-dimension daily digest have
        # distinct edge types for audit queries. Both are Summary provenance,
        # and both must be recursively checked against their exact pinned refs.
        dependency_type = (
            "digest_uses_day_summary"
            if metadata.get("summary_kind") == "cross_dimension_daily_digest"
            or metadata.get("dimension") == "dim:daily_digest"
            else "summary_uses_source"
        )
        edges = self._dependencies(
            subject_id=subject_id,
            dependency_type=dependency_type,
            dependent_ref=summary_ref,
            knowledge_cutoff=knowledge_cutoff,
        )
        durable_refs = {
            (edge.dependency_ref.object_id, edge.dependency_ref.revision)
            for edge in edges
            if edge.dependency_ref.revision is not None
        }
        if durable_refs != declared_refs:
            self._summary_exclusion_cache[key] = True
            return True

        visiting.add(key)
        excluded = False
        try:
            for source_id, source_revision in declared_refs:
                try:
                    source = self.store.get_payload(
                        source_id,
                        revision=source_revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                except Exception:
                    excluded = True
                    break
                if str(source.get("subject_id") or "") not in self.subject_ids:
                    excluded = True
                    break
                if self._summary_is_excluded(
                    object_id=source_id,
                    revision=source_revision,
                    payload=source,
                    visiting=visiting,
                    knowledge_cutoff=knowledge_cutoff,
                ):
                    excluded = True
                    break
        finally:
            visiting.discard(key)

        self._summary_exclusion_cache[key] = excluded
        return excluded

    def is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
        *,
        knowledge_cutoff: datetime | None = None,
    ) -> bool:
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
        if str(object_type) == ObjectType.SUMMARY.value:
            return not self._summary_is_excluded(
                object_id=object_id,
                revision=source_revision,
                payload=payload,
                visiting=set(),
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
