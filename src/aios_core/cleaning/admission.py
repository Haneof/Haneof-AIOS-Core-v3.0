"""Durable source admission based on confirmed cognition-layer retractions.

Canonical Reality observations are never deleted by cleaning. A confirmed garbage
retraction instead creates a forward Claim revision, a pinned EvidenceSet and
Dependency edges back to the exact source revisions. This policy recognizes only
that complete durable chain; caller-controlled metadata flags are not trusted.
"""

from __future__ import annotations

from typing import Any, Iterable

from aios_core.contracts.enums import ObjectType
from aios_core.contracts.models import Claim, Dependency, EvidenceSet
from aios_core.contracts.refs import ObjectRef
from aios_core.storage.sqlite_store import SQLiteWorldStore


class GarbageSourceAdmission:
    """Exclude exact source revisions cited by durably retracted Claims.

    The exclusion snapshot is rebuilt whenever the authoritative World revision
    advances. Newer revisions of a previously retracted source are not excluded
    unless a subsequent confirmed retraction explicitly cites that exact revision.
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
        self._excluded: frozenset[tuple[str, int]] = frozenset()

    def _dependencies(
        self,
        *,
        subject_id: str,
        dependency_type: str,
        dependent_ref: ObjectRef,
    ) -> list[Dependency]:
        rows = self.store.iter_latest_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id=subject_id,
            payload_equals={
                "dependency_type": dependency_type,
                "dependent_ref.object_id": dependent_ref.object_id,
                "dependent_ref.revision": dependent_ref.revision,
            },
        )
        return [Dependency.model_validate(row) for row in rows]

    def _rebuild(self, world_revision: int) -> None:
        excluded: set[tuple[str, int]] = set()
        for subject_id in self.subject_ids:
            for raw_claim in self.store.iter_latest_payloads(
                object_type=ObjectType.CLAIM,
                subject_id=subject_id,
            ):
                if raw_claim.get("status") != "retracted":
                    continue
                claim = Claim.model_validate(raw_claim)
                metadata = claim.metadata
                if (
                    metadata.get("revision_mode") != "retract"
                    or metadata.get("supersedes_revision") != claim.revision - 1
                    or claim.revision < 2
                ):
                    continue

                evidence_payload = metadata.get("revision_evidence_set_ref")
                if not isinstance(evidence_payload, dict):
                    continue
                try:
                    evidence_ref = ObjectRef.model_validate(evidence_payload)
                    if evidence_ref.revision is None:
                        continue
                    raw_evidence = self.store.get_payload(
                        evidence_ref.object_id,
                        revision=evidence_ref.revision,
                    )
                    evidence = EvidenceSet.model_validate(raw_evidence)
                except (ValueError, KeyError):
                    continue

                target_ref = evidence.metadata.get("target_ref")
                if (
                    evidence.subject_id != subject_id
                    or evidence.metadata.get("revision_mode") != "retract"
                    or target_ref != {
                        "object_id": claim.object_id,
                        "revision": claim.revision - 1,
                    }
                    or not evidence.counter_refs
                ):
                    continue

                claim_edges = self._dependencies(
                    subject_id=subject_id,
                    dependency_type="claim_retract_uses_evidence_set",
                    dependent_ref=ObjectRef(
                        object_id=claim.object_id,
                        revision=claim.revision,
                    ),
                )
                if not any(
                    edge.dependency_ref == evidence_ref
                    for edge in claim_edges
                ):
                    continue

                evidence_edges = self._dependencies(
                    subject_id=subject_id,
                    dependency_type="revision_evidence_set_contains_source",
                    dependent_ref=evidence_ref,
                )
                durable_refs = {
                    (edge.dependency_ref.object_id, edge.dependency_ref.revision)
                    for edge in evidence_edges
                }
                declared_refs = {
                    (ref.object_id, ref.revision)
                    for ref in evidence.counter_refs
                    if ref.revision is not None
                }
                if durable_refs != declared_refs:
                    continue
                excluded.update(declared_refs)

        self._excluded = frozenset(excluded)
        self._world_revision = world_revision

    def __call__(
        self,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
    ) -> bool:
        revision = self.store.current_world_revision()
        if revision != self._world_revision:
            self._rebuild(revision)
        source_revision = int(payload.get("revision") or 0)
        return (object_id, source_revision) not in self._excluded
