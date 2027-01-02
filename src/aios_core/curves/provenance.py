"""Shared provenance validation for dimension curve points.

AI-self rapport curves are durable memory only when their exact source revisions
are pinned to an EvidenceSet whose knowledge window could see those revisions.
Both summary generation and ALL_DIMENSIONS projection use this gate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aios_core.contracts.enums import ClaimType, ErrorCode, ObjectType
from aios_core.contracts.models import (
    Claim,
    DimensionCurvePoint,
    DimensionDefinition,
    EvidenceSet,
)
from aios_core.contracts.refs import SourceRef
from aios_core.contracts.time import as_utc
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


AI_RAPPORT_DIMENSION = "dim:ai_rapport_depth"
AI_PROMISES_DIMENSION = "dim:ai_promises_ledger"
AI_RAPPORT_SELECTION_METHOD = "ai_self.promise_ledger.snapshot.v1"



AI_SELF_SUBJECT_ID = "ai_agent_self"
LEGACY_AI_SELF_OWNER_ID = "user_1"
AI_SELF_OWNER_SCOPED_DIMENSIONS = frozenset(
    {AI_RAPPORT_DIMENSION, AI_PROMISES_DIMENSION}
)


def ai_self_memory_is_owned_by_user(
    store: SQLiteWorldStore,
    object_id: str,
    object_type: str,
    payload: dict[str, Any],
    *,
    owner_user_id: str,
    knowledge_cutoff: datetime | None = None,
    visiting: set[tuple[str, int]] | None = None,
) -> bool:
    """Fail-closed tenant gate for AI-self Promise/Rapport memory and aggregates.

    Legacy untagged Promise/Rapport records belong only to user_1. Summary
    provenance is recursively inspected so aggregates cannot bypass this gate.
    """
    owner = str(owner_user_id or "").strip()
    if not owner:
        return False
    oid = str(object_id or payload.get("object_id") or "")
    kind = str(object_type or payload.get("object_type") or "")
    key = (oid, int(payload.get("revision") or 0))
    path = set() if visiting is None else visiting
    if key in path:
        return False
    metadata = payload.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    dimension = str(metadata.get("dimension") or "")
    subject = str(payload.get("subject_id") or "")

    # Owner tags apply to every explicitly owner-bound AI-self object, not
    # only dedicated Promise Claims and Rapport curve points.
    if (
        subject == AI_SELF_SUBJECT_ID
        and "ai_self_owner_id" in metadata
        and str(metadata.get("ai_self_owner_id") or "") != owner
    ):
        return False

    # Every Claim on the AI-self subject is account-local cognition. A
    # missing owner is legacy shared state and must fail closed, even when a
    # historical target_user_id would otherwise fall back to user_1.
    if (
        kind == ObjectType.CLAIM.value
        and subject == AI_SELF_SUBJECT_ID
        and str(metadata.get("ai_self_owner_id") or "") != owner
    ):
        return False

    if kind == ObjectType.CLAIM.value and subject == AI_SELF_SUBJECT_ID and dimension == AI_PROMISES_DIMENSION:
        if str(metadata.get("target_user_id") or LEGACY_AI_SELF_OWNER_ID) != owner:
            return False
        # A Promise Claim is an aggregate too: its source_refs can contain
        # EvidenceSets accepted before owner-aware admission was enforced.
        # Revalidate the full pinned closure on reads and transitions rather
        # than trusting the Claim's target_user_id tag alone.
        raw_refs = [
            ref
            for field_name in (
                "source_refs",
                "support_evidence_set_refs",
                "counter_evidence_set_refs",
            )
            for ref in (
                payload.get(field_name)
                if isinstance(payload.get(field_name), list)
                else []
            )
        ]
        fulfilment_ref = metadata.get("fulfilment_evidence_ref")
        if isinstance(fulfilment_ref, dict):
            raw_refs.append(fulfilment_ref)
        if not raw_refs:
            return True
        path.add(key)
        try:
            for raw in raw_refs:
                try:
                    ref = SourceRef.model_validate(raw)
                except (TypeError, ValueError, KeyError, AttributeError):
                    return False
                if ref.revision is None:
                    return False
                try:
                    child = store.get_payload(
                        ref.object_id,
                        revision=ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        return False
                    raise
                if not ai_self_memory_is_owned_by_user(
                    store,
                    ref.object_id,
                    str(child.get("object_type") or ""),
                    child,
                    owner_user_id=owner,
                    knowledge_cutoff=knowledge_cutoff,
                    visiting=path,
                ):
                    return False
        finally:
            path.discard(key)
        return True
    if kind == ObjectType.DIMENSION_CURVE_POINT.value and subject == AI_SELF_SUBJECT_ID and dimension == AI_RAPPORT_DIMENSION:
        if str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID) != owner:
            return False
        raw_summary_ref = payload.get("source_summary_ref")
        if raw_summary_ref is None:
            return True
        try:
            summary_ref = SourceRef.model_validate(raw_summary_ref)
        except (TypeError, ValueError, KeyError, AttributeError):
            return False
        if summary_ref.revision is None:
            return False
        try:
            summary_payload = store.get_payload(
                summary_ref.object_id,
                revision=summary_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return False
            raise
        summary_metadata = summary_payload.get("metadata")
        if (
            summary_payload.get("object_type") != ObjectType.SUMMARY.value
            or str(summary_payload.get("subject_id") or "") != subject
            or not isinstance(summary_metadata, dict)
            or summary_metadata.get("dimension") != AI_RAPPORT_DIMENSION
        ):
            return False
        path.add(key)
        try:
            return ai_self_memory_is_owned_by_user(
                store,
                summary_ref.object_id,
                ObjectType.SUMMARY.value,
                summary_payload,
                owner_user_id=owner,
                knowledge_cutoff=knowledge_cutoff,
                visiting=path,
            )
        finally:
            path.discard(key)

    is_rapport_evidence = (
        kind == ObjectType.EVIDENCE_SET.value
        and payload.get("selection_method") == AI_RAPPORT_SELECTION_METHOD
    )
    if is_rapport_evidence:
        if str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID) != owner:
            return False
        refs = payload.get("member_refs")
        if not isinstance(refs, list) or not refs:
            return False
        path.add(key)
        try:
            for raw in refs:
                try:
                    ref = SourceRef.model_validate(raw)
                except (TypeError, ValueError, KeyError, AttributeError):
                    return False
                if ref.revision is None:
                    return False
                try:
                    child = store.get_payload(
                        ref.object_id,
                        revision=ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        return False
                    raise
                if not ai_self_memory_is_owned_by_user(
                    store,
                    ref.object_id,
                    str(child.get("object_type") or ""),
                    child,
                    owner_user_id=owner,
                    knowledge_cutoff=knowledge_cutoff,
                    visiting=path,
                ):
                    return False
        finally:
            path.discard(key)
        return True

    # Context EvidenceSets may nest other EvidenceSets before reaching a
    # Promise Claim. Walk all pinned members so an otherwise-valid shared
    # ai_agent_self subject cannot launder another user's target_user_id.
    if kind == ObjectType.EVIDENCE_SET.value:
        raw_refs = [
            ref
            for field_name in ("member_refs", "support_refs", "counter_refs", "context_refs")
            for ref in (
                payload.get(field_name)
                if isinstance(payload.get(field_name), list)
                else []
            )
        ]
        selector = payload.get("selector")
        if isinstance(selector, dict):
            dimension_refs = selector.get("dimension_refs")
            if isinstance(dimension_refs, list):
                raw_refs.extend(dimension_refs)
        if not raw_refs:
            return True
        path.add(key)
        try:
            for raw in raw_refs:
                try:
                    ref = SourceRef.model_validate(raw)
                except (TypeError, ValueError, KeyError, AttributeError):
                    return False
                if ref.revision is None:
                    return False
                try:
                    child = store.get_payload(
                        ref.object_id,
                        revision=ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        return False
                    raise
                if not ai_self_memory_is_owned_by_user(
                    store,
                    ref.object_id,
                    str(child.get("object_type") or ""),
                    child,
                    owner_user_id=owner,
                    knowledge_cutoff=knowledge_cutoff,
                    visiting=path,
                ):
                    return False
        finally:
            path.discard(key)
        return True

    # EventAnchors can be provenance containers, including immutable lineage edges.
    # Walk every model-pinned reference so a neutral event cannot launder a
    # foreign owner's Promise/Rapport evidence through the shared AI-self subject.
    if kind == ObjectType.EVENT.value:
        if (
            subject == AI_SELF_SUBJECT_ID
            and dimension in AI_SELF_OWNER_SCOPED_DIMENSIONS
            and str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID)
            != owner
        ):
            return False
        raw_refs: list[Any] = []
        for field_name in (
            "primary_claim_refs",
            "participant_refs",
            "evidence_set_refs",
            "support_evidence_set_refs",
            "counter_evidence_set_refs",
            "supersedes_refs",
            "split_child_refs",
        ):
            refs = payload.get(field_name, [])
            if not isinstance(refs, list):
                return False
            raw_refs.extend(refs)
        for field_name in ("merged_into_ref", "split_from_ref"):
            ref = payload.get(field_name)
            if ref is not None:
                raw_refs.append(ref)
        if not raw_refs:
            return True
        path.add(key)
        try:
            for raw in raw_refs:
                try:
                    ref = SourceRef.model_validate(raw)
                except (TypeError, ValueError, KeyError, AttributeError):
                    return False
                if ref.revision is None:
                    return False
                try:
                    child = store.get_payload(
                        ref.object_id,
                        revision=ref.revision,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        return False
                    raise
                if not ai_self_memory_is_owned_by_user(
                    store,
                    ref.object_id,
                    str(child.get("object_type") or ""),
                    child,
                    owner_user_id=owner,
                    knowledge_cutoff=knowledge_cutoff,
                    visiting=path,
                ):
                    return False
        finally:
            path.discard(key)
        return True

    # AI-self is a shared World subject. For generic objects in one of the
    # per-user Promise/Rapport dimensions, subject_id alone is insufficient:
    # enforce the same owner tag used by the dedicated Claim/CurvePoint paths.
    # This also applies when such an object is reached recursively from an
    # owner-pinned Rapport EvidenceSet or Summary.
    if (
        subject == AI_SELF_SUBJECT_ID
        and dimension in AI_SELF_OWNER_SCOPED_DIMENSIONS
        and kind != ObjectType.SUMMARY.value
    ):
        return (
            str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID)
            == owner
        )

    if kind == ObjectType.SUMMARY.value:
        refs = payload.get("source_refs")
        scoped = (
            subject == AI_SELF_SUBJECT_ID
            or "ai_self_owner_id" in metadata
            or dimension in AI_SELF_OWNER_SCOPED_DIMENSIONS
        )
        if scoped:
            if str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID) != owner:
                return False
            if not isinstance(refs, list) or not refs:
                return False
        if isinstance(refs, list) and refs:
            path.add(key)
            try:
                for raw in refs:
                    try:
                        ref = SourceRef.model_validate(raw)
                    except (TypeError, ValueError, KeyError, AttributeError):
                        return False
                    if ref.revision is None:
                        return False
                    try:
                        child = store.get_payload(
                            ref.object_id,
                            revision=ref.revision,
                            knowledge_cutoff=knowledge_cutoff,
                        )
                    except StoreError as exc:
                        if exc.code is ErrorCode.NOT_FOUND:
                            return False
                        raise
                    if not ai_self_memory_is_owned_by_user(
                        store,
                        ref.object_id,
                        str(child.get("object_type") or ""),
                        child,
                        owner_user_id=owner,
                        knowledge_cutoff=knowledge_cutoff,
                        visiting=path,
                    ):
                        return False
            finally:
                path.discard(key)
    return True


def dimension_curve_point_is_admissible(
    store: SQLiteWorldStore,
    payload: dict[str, Any],
    *,
    expected_dimension: str,
    knowledge_cutoff: datetime | None = None,
    container_visibility_cutoff: datetime | None = None,
    expected_owner_id: str = LEGACY_AI_SELF_OWNER_ID,
) -> bool:
    """Validate Rapport lineage with separate container and Promise clocks.

    The container_visibility_cutoff controls when the persisted EvidenceSet
    container can be read. It defaults to the CurvePoint's durable learned_at.
    The knowledge_cutoff remains the historical cutoff used for the dimension,
    Summary and immutable Promise/provenance closure.
    """
    try:
        point = DimensionCurvePoint.model_validate(payload)
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("dimension") != expected_dimension:
            return False

        dimension_ref = point.dimension_ref
        if dimension_ref.revision is None:
            return False
        raw_dimension = store.get_payload(
            dimension_ref.object_id,
            revision=dimension_ref.revision,
            knowledge_cutoff=knowledge_cutoff,
        )
        dimension = DimensionDefinition.model_validate(raw_dimension)
        if (
            dimension.subject_id != point.subject_id
            or (dimension.metadata or {}).get("dimension_key") != expected_dimension
        ):
            return False

        # Non-rapport curves still require a real pinned dimension definition.
        if expected_dimension != AI_RAPPORT_DIMENSION:
            return True

        # Summary is an optional second provenance edge. It must be a same-owner,
        # same-subject Rapport summary on every read path, not merely at write time.
        if not ai_self_memory_is_owned_by_user(
            store,
            point.object_id,
            ObjectType.DIMENSION_CURVE_POINT.value,
            payload,
            owner_user_id=expected_owner_id,
            knowledge_cutoff=knowledge_cutoff,
        ):
            return False

        evidence_ref = point.source_evidence_set_ref
        if evidence_ref is None or evidence_ref.revision is None:
            return False
        # The EvidenceSet is a durable container created after the Promise
        # snapshot it describes. Read that container at its own visibility time;
        # keep all of its pinned Promise/provenance reads on knowledge_cutoff.
        container_cutoff = as_utc(
            container_visibility_cutoff
            if container_visibility_cutoff is not None
            else point.learned_at,
            "rapport_evidence.container_visibility_cutoff",
        )
        evidence = EvidenceSet.model_validate(
            store.get_payload(
                evidence_ref.object_id,
                revision=evidence_ref.revision,
                knowledge_cutoff=container_cutoff,
            )
        )
        if not ai_self_memory_is_owned_by_user(
            store,
            evidence.object_id,
            ObjectType.EVIDENCE_SET.value,
            evidence.model_dump(mode="json"),
            owner_user_id=expected_owner_id,
            knowledge_cutoff=knowledge_cutoff,
        ):
            return False
        evidence_cutoff = as_utc(
            evidence.knowledge_window.knowledge_cutoff,
            "rapport_evidence.knowledge_cutoff",
        )
        evidence_world_revision = int(evidence.knowledge_window.world_revision)
        context_pairs = [
            (ref.object_id, ref.revision)
            for ref in evidence.context_refs
        ]
        context_refs = {
            pair for pair in context_pairs if pair[1] is not None
        }
        if (
            evidence.subject_id != point.subject_id
            or evidence.selection_method != AI_RAPPORT_SELECTION_METHOD
            or evidence.stale
            or len(context_refs) != len(evidence.context_refs)
            or len(context_refs) != len(context_pairs)
            or (dimension_ref.object_id, dimension_ref.revision) not in context_refs
            or evidence.occurred.start != point.point_time
            or evidence.learned_at != point.learned_at
            or metadata.get("rapport_evidence_set_id") != evidence.object_id
            or str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID)
            != expected_owner_id
        ):
            return False

        dimension_learned_at = as_utc(
            datetime.fromisoformat(
                str(raw_dimension["learned_at"]).replace("Z", "+00:00")
            ),
            "rapport_dimension.learned_at",
        )
        dimension_revision = store.object_revision_record(
            dimension_ref.object_id,
            revision=dimension_ref.revision,
        )
        if (
            dimension_learned_at > evidence_cutoff
            or int(dimension_revision["world_revision"]) > evidence_world_revision
        ):
            return False

        member_pairs = [
            (ref.object_id, ref.revision)
            for ref in evidence.member_refs
        ]
        member_refs = {
            pair for pair in member_pairs if pair[1] is not None
        }
        if (
            not member_refs
            or len(member_refs) != len(evidence.member_refs)
            or len(member_refs) != len(member_pairs)
        ):
            return False

        statuses: dict[tuple[str, int], str] = {}
        for object_id, revision in member_refs:
            raw_claim = store.get_payload(
                object_id,
                revision=revision,
                knowledge_cutoff=knowledge_cutoff,
            )
            claim = Claim.model_validate(raw_claim)
            if (
                claim.subject_id != point.subject_id
                or claim.claim_type is not ClaimType.PROMISE
                or claim.metadata.get("dimension") != AI_PROMISES_DIMENSION
                or str(claim.metadata.get("target_user_id") or LEGACY_AI_SELF_OWNER_ID)
                != expected_owner_id
            ):
                return False
            claim_learned_at = as_utc(
                datetime.fromisoformat(
                    str(raw_claim["learned_at"]).replace("Z", "+00:00")
                ),
                "rapport_promise.learned_at",
            )
            claim_revision = store.object_revision_record(
                object_id,
                revision=revision,
            )
            if (
                claim_learned_at > evidence_cutoff
                or int(claim_revision["world_revision"]) > evidence_world_revision
            ):
                return False
            status = str(claim.metadata.get("promise_status") or "promised")
            if status not in {"promised", "fulfilled", "cancelled"}:
                return False
            statuses[(object_id, revision)] = status

        support_pairs = [
            (ref.object_id, ref.revision)
            for ref in evidence.support_refs
        ]
        counter_pairs = [
            (ref.object_id, ref.revision)
            for ref in evidence.counter_refs
        ]
        support_refs = set(support_pairs)
        counter_refs = set(counter_pairs)
        if (
            len(support_refs) != len(support_pairs)
            or len(counter_refs) != len(counter_pairs)
        ):
            return False

        expected_support = {
            ref for ref, status in statuses.items() if status == "fulfilled"
        }
        expected_counter = {
            ref for ref, status in statuses.items() if status == "promised"
        }
        if support_refs != expected_support or counter_refs != expected_counter:
            return False

        active = len(expected_counter)
        fulfilled = len(expected_support)
        cancelled = sum(status == "cancelled" for status in statuses.values())
        expected_score = max(0.1, min(1.0, 0.5 + fulfilled * 0.1 - active * 0.05))
        expected_rate = (
            fulfilled / (fulfilled + cancelled)
            if fulfilled + cancelled > 0
            else 1.0
        )
        expected_tier = (
            "深厚共生 (Comrade)"
            if expected_score >= 0.75
            else "亲和陪伴 (Old Friend)"
            if expected_score >= 0.45
            else "严谨克制 (Expert Advisor)"
        )
        raw_rate = metadata.get("fulfilment_rate")
        if not isinstance(raw_rate, (int, float)) or isinstance(raw_rate, bool):
            return False
        return (
            abs(float(point.value) - expected_score) < 1e-9
            and metadata.get("active_promises") == active
            and metadata.get("fulfilled_promises") == fulfilled
            and abs(float(raw_rate) - expected_rate) < 1e-9
            and metadata.get("rapport_tier") == expected_tier
            and str(metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID)
            == expected_owner_id
        )
    except StoreError as exc:
        if exc.code is ErrorCode.NOT_FOUND:
            return False
        raise
    except (TypeError, ValueError, KeyError, AttributeError):
        return False
