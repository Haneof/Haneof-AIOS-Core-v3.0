"""Shared provenance validation for dimension curve points.

AI-self rapport curves are durable memory only when their exact source revisions
are pinned to an EvidenceSet whose knowledge window could see those revisions.
Both summary generation and ALL_DIMENSIONS projection use this gate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aios_core.contracts.enums import ClaimType
from aios_core.contracts.models import (
    Claim,
    DimensionCurvePoint,
    DimensionDefinition,
    EvidenceSet,
)
from aios_core.contracts.time import as_utc
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


AI_RAPPORT_DIMENSION = "dim:ai_rapport_depth"
AI_PROMISES_DIMENSION = "dim:ai_promises_ledger"
AI_RAPPORT_SELECTION_METHOD = "ai_self.promise_ledger.snapshot.v1"


def dimension_curve_point_is_admissible(
    store: SQLiteWorldStore,
    payload: dict[str, Any],
    *,
    expected_dimension: str,
    knowledge_cutoff: datetime | None = None,
) -> bool:
    """Validate the exact dimension/evidence/claim lineage for one curve point."""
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

        evidence_ref = point.source_evidence_set_ref
        if evidence_ref is None or evidence_ref.revision is None:
            return False
        evidence = EvidenceSet.model_validate(
            store.get_payload(
                evidence_ref.object_id,
                revision=evidence_ref.revision,
                knowledge_cutoff=knowledge_cutoff,
            )
        )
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
        )
    except (StoreError, TypeError, ValueError, KeyError, AttributeError):
        return False
