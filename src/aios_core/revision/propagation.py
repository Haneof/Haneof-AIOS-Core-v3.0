"""Plan forward-only invalidation; the caller commits it WITH the root change.

This is mechanical dependency maintenance, not replacement cognition. Scope is
supplied by a trusted private-world coordinator, never inferred from all users.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from aios_core.contracts.base import WorldObject
from aios_core.contracts.enums import ObjectType, SummaryStatus
from aios_core.contracts.models import Dependency
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.registry import canonical_model_for_object_type
from aios_core.storage.idempotency import canonical_json_dumps
from aios_core.storage.sqlite_store import SQLiteWorldStore


def _ai_self_owner(payload: dict) -> str | None:
    metadata = payload.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    raw_owner = metadata.get("ai_self_owner_id")
    if raw_owner is None:
        raw_owner = metadata.get("target_user_id")
    if raw_owner is None:
        return "user_1" if payload.get("subject_id") == "ai_agent_self" else None
    if not isinstance(raw_owner, str) or not raw_owner.strip():
        raise ValueError("AI-Self dependency endpoint has an invalid owner tag")
    return raw_owner.strip()


@dataclass(frozen=True)
class InvalidationPlan:
    objects: tuple[WorldObject, ...]
    stale_refs: tuple[tuple[str, int], ...]
    skipped_refs: tuple[tuple[str, int], ...]


def plan_invalidation(
    store: SQLiteWorldStore, *, changed_ref: ObjectRef,
    changed_at: datetime, reason: str, subject_ids: Sequence[str],
    stale_dependency_type: str = "stale_due_to_superseded_cognition",
    ai_self_owner_id: str | None = None,
) -> InvalidationPlan:
    allowed = frozenset(subject_ids)
    payloads: dict[tuple[str, int | None], dict] = {}

    def payload(ref: ObjectRef) -> dict:
        key = (ref.object_id, ref.revision)
        if key not in payloads:
            payloads[key] = store.get_payload(ref.object_id, revision=ref.revision)
        return payloads[key]

    if changed_ref.revision is None or payload(changed_ref)["subject_id"] not in allowed:
        raise ValueError("invalidation root must be pinned within the private-world scope")
    root_payload = payload(changed_ref)
    if root_payload["subject_id"] == "ai_agent_self" and ai_self_owner_id is None:
        ai_self_owner_id = _ai_self_owner(root_payload) or "user_1"
    if ai_self_owner_id is not None:
        if _ai_self_owner(root_payload) not in {None, ai_self_owner_id}:
            raise ValueError("invalidation root does not belong to the requested AI-Self owner")
    dependencies = []
    for raw in store.list_payloads(object_type=ObjectType.DEPENDENCY):
        if raw["subject_id"] not in allowed:
            continue
        edge = Dependency.model_validate(raw)
        # Check endpoints too: the edge's own subject is not an authorization
        # to traverse or revise an unrelated private World's objects.
        if any(payload(ref)["subject_id"] not in allowed for ref in
               (edge.dependent_ref, edge.dependency_ref)):
            continue
        if ai_self_owner_id is not None:
            endpoint_payloads = (payload(edge.dependent_ref), payload(edge.dependency_ref))
            owner_tags = [
                _ai_self_owner(item)
                for item in endpoint_payloads
                if item["subject_id"] == "ai_agent_self"
            ]
            if any(tag is not None and tag != ai_self_owner_id for tag in owner_tags):
                continue
        dependencies.append(edge)

    adjacency: dict[tuple[str, int], list[ObjectRef]] = {}
    for edge in dependencies:
        if edge.dependency_ref.revision is None or edge.dependent_ref.revision is None:
            continue
        dependency_key = (
            edge.dependency_ref.object_id,
            int(edge.dependency_ref.revision),
        )
        adjacency.setdefault(dependency_key, []).append(edge.dependent_ref)

    root_key = (changed_ref.object_id, int(changed_ref.revision))
    visited = {root_key}
    queue = [changed_ref]
    queue_index = 0
    causes_by_dependent: dict[tuple[str, int], list[ObjectRef]] = {}
    while queue_index < len(queue):
        predecessor = queue[queue_index]
        queue_index += 1
        predecessor_key = (predecessor.object_id, int(predecessor.revision))
        for dependent_ref in adjacency.get(predecessor_key, ()):
            if dependent_ref.revision is None:
                continue
            dependent_key = (
                dependent_ref.object_id,
                int(dependent_ref.revision),
            )
            if dependent_key == root_key:
                continue
            direct_causes = causes_by_dependent.setdefault(dependent_key, [])
            if not any(
                item.object_id == predecessor.object_id
                and item.revision == predecessor.revision
                for item in direct_causes
            ):
                direct_causes.append(predecessor)
            if dependent_key not in visited:
                visited.add(dependent_key)
                queue.append(dependent_ref)

    objects: list[WorldObject] = []
    stale, skipped = [], []
    for key, direct_causes in causes_by_dependent.items():
        object_id, old_revision = key
        latest = payload(ObjectRef(object_id=object_id))
        if latest["revision"] != old_revision or latest["subject_id"] not in allowed:
            skipped.append(key)
            continue
        ref = ObjectRef(object_id=object_id, revision=old_revision)
        kind = ObjectType(latest["object_type"])
        if (
            kind is ObjectType.GARBAGE_REVIEW_CANDIDATE
            and latest.get("review_state") == "confirming"
            # Compare the full pinned ObjectRef, including revision: a
            # confirmation for Claim@N must not protect a candidate targeting
            # another revision of the same Claim object.
            and latest.get("target_claim_ref") == changed_ref.model_dump(mode="json")
        ):
            # This candidate is the durable two-pass decision record that is
            # causing this exact Claim retraction. Invalidating it in the same
            # propagation would stale its own recovery token and strand review.
            # Source-record changes and all other candidate/Claim dependencies
            # still follow normal invalidation.
            skipped.append(key)
            continue
        data = dict(latest)
        old_revision = int(data["revision"])
        data.update(revision=old_revision + 1, learned_at=changed_at,
                    recorded_at=changed_at, status="stale_review_required")
        metadata = dict(data.get("metadata") or {})
        markers = list(metadata.get("stale_due_to_refs") or [])
        causal_refs: list[ObjectRef] = [changed_ref]
        for direct_cause in direct_causes:
            if not any(
                item.object_id == direct_cause.object_id
                and item.revision == direct_cause.revision
                for item in causal_refs
            ):
                causal_refs.append(direct_cause)
        for causal_ref in causal_refs:
            marker = causal_ref.model_dump(mode="json")
            if marker not in markers:
                markers.append(marker)
        metadata.update(stale_due_to_refs=markers, stale_reason=reason,
                        stale_at=changed_at.isoformat())
        data["metadata"] = metadata
        if kind is ObjectType.EVIDENCE_SET:
            data["stale"] = True
        elif kind is ObjectType.SUMMARY:
            data["summary_status"] = SummaryStatus.STALE.value
        elif kind is ObjectType.COGNITIVE_POLICY:
            # A policy version IS its World revision. An invalidation is an
            # auditable new version, not an automatic new learned policy value.
            data.update(version=old_revision + 1, previous_version=old_revision,
                        rollback_pointer=old_revision, changed_at=changed_at,
                        changed_by="dependency_propagation", reason=reason)
        obj = canonical_model_for_object_type(kind).model_validate(data)
        objects.append(obj)
        stale.append(key)
        # Keep the original direct-cause edges and give every edge type a
        # distinct deterministic identity. Source-lifecycle Summary staleness
        # additionally preserves the Summary's complete original pinned closure.
        emitted_edges: set[tuple[str, int, str, int, str]] = set()

        def append_stale_dependency(
            dependency_ref: ObjectRef, dependency_type: str,
        ) -> None:
            if dependency_ref.revision is None:
                return
            edge_key = (
                obj.object_id, int(obj.revision),
                dependency_ref.object_id, int(dependency_ref.revision),
                dependency_type,
            )
            if edge_key in emitted_edges:
                return
            emitted_edges.add(edge_key)
            identity = [
                obj.object_id,
                obj.revision,
                dependency_ref.object_id,
                dependency_ref.revision,
                dependency_type,
            ]
            suffix = hashlib.sha256(
                canonical_json_dumps(identity).encode()
            ).hexdigest()[:24]
            objects.append(Dependency(
                object_id=f"dep_stale_{suffix}", subject_id=obj.subject_id,
                learned_at=changed_at, recorded_at=changed_at,
                created_by="cognition_revision:propagation",
                dependent_ref=ObjectRef(object_id=obj.object_id, revision=obj.revision),
                dependency_ref=dependency_ref,
                dependency_type=dependency_type,
            ))

        for causal_ref in direct_causes:
            append_stale_dependency(causal_ref, stale_dependency_type)

        if (
            kind is ObjectType.SUMMARY
            and stale_dependency_type == "stale_due_to_source_lifecycle"
        ):
            preserved_source_keys: set[tuple[str, int]] = set()
            for raw_source_ref in latest.get("source_refs") or ():
                if not isinstance(raw_source_ref, dict):
                    continue
                source_object_id = raw_source_ref.get("object_id")
                source_revision = raw_source_ref.get("revision")
                if not isinstance(source_object_id, str) or not source_object_id:
                    continue
                if source_revision is None:
                    continue
                source_ref = ObjectRef(
                    object_id=source_object_id,
                    revision=int(source_revision),
                )
                source_key = (source_ref.object_id, int(source_ref.revision))
                if source_key in preserved_source_keys:
                    continue
                preserved_source_keys.add(source_key)
                if source_ref.object_id == obj.object_id:
                    continue

                source_payload = payload(source_ref)
                if source_payload["subject_id"] not in allowed:
                    continue
                if ai_self_owner_id is not None:
                    endpoint_payloads = (latest, source_payload)
                    owner_tags = [
                        _ai_self_owner(item)
                        for item in endpoint_payloads
                        if item["subject_id"] == "ai_agent_self"
                    ]
                    if any(
                        tag is not None and tag != ai_self_owner_id
                        for tag in owner_tags
                    ):
                        continue
                append_stale_dependency(
                    source_ref, "stale_summary_preserves_source"
                )
    return InvalidationPlan(tuple(objects), tuple(stale), tuple(skipped))
