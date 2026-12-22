"""二次 AI 审核门禁的删除执行层。

只有与本次送审候选集合严格绑定、并被持久化为 pinned EvidenceSet 的 confirm
决定，才能触发认知层 Claim retract。原始 Observation 永远保留。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Dependency, EvidenceCoverage, EvidenceSet
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import KnowledgeWindow, TemporalExtent, as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
from aios_core.storage.sqlite_store import SQLiteWorldStore


_CONFIRMATION_SCHEMA_VERSION = 1
_CONFIRMATION_SELECTION_METHOD = "validated_second_pass_confirmation_v1"
_MAX_DECISION_REASON_CHARS = 200
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_first_pass_decisions(
    records: Sequence[Mapping[str, Any]],
    decisions: Any,
) -> dict[str, Any]:
    """Validate complete first-pass coverage and construct the exact DROP allowlist.

    The first-pass prompts have two supported, explicit schemas: the original
    three-field decision and the tagging schema with one additional relevance
    field. Each source record must be classified exactly once.
    """
    if isinstance(records, (str, bytes)) or not isinstance(records, Sequence):
        raise ValueError("first-pass records must be a sequence")

    record_by_id: dict[str, Mapping[str, Any]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise ValueError("first-pass source record must be an object")
        record_id = record.get("id")
        source = record.get("dim")
        value = record.get("text")
        if (
            not isinstance(record_id, str)
            or not record_id.strip()
            or record_id != record_id.strip()
        ):
            raise ValueError("source record id must be a normalized nonblank string")
        if record_id in record_by_id:
            raise ValueError(f"duplicate source record id: {record_id}")
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"source record dimension must be nonblank: {record_id}")
        if not isinstance(value, str):
            raise ValueError(f"source record text must be a string: {record_id}")
        record_by_id[record_id] = record

    if not isinstance(decisions, list):
        raise ValueError("first-pass decisions must be a JSON array")
    if len(decisions) != len(record_by_id):
        raise ValueError(
            "first-pass decision count must exactly match source records"
        )

    normalized: dict[str, dict[str, str]] = {}
    for decision in decisions:
        if not isinstance(decision, Mapping):
            raise ValueError("first-pass decision must be an object")
        keys = set(decision)
        if keys not in (
            {"id", "decision", "reason"},
            {"id", "decision", "relevance", "reason"},
        ):
            raise ValueError("first-pass decision has an unsupported schema")

        record_id = decision.get("id")
        action = decision.get("decision")
        reason = decision.get("reason")
        if (
            not isinstance(record_id, str)
            or not record_id.strip()
            or record_id != record_id.strip()
        ):
            raise ValueError(
                "first-pass decision id must be a normalized nonblank string"
            )
        if record_id not in record_by_id:
            raise ValueError(f"unknown first-pass record id: {record_id}")
        if record_id in normalized:
            raise ValueError(f"duplicate first-pass record id: {record_id}")
        if not isinstance(action, str) or action not in {"keep", "drop"}:
            raise ValueError(f"invalid first-pass action for {record_id}")
        if record_by_id[record_id].get("kind") == "numeric" and action != "keep":
            raise ValueError(
                f"compressed numeric-series sentinel must be kept: {record_id}"
            )
        if (
            not isinstance(reason, str)
            or not reason.strip()
            or len(reason) > _MAX_DECISION_REASON_CHARS
        ):
            raise ValueError(
                f"first-pass reason must contain 1..{_MAX_DECISION_REASON_CHARS} characters: {record_id}"
            )

        row = {
            "id": record_id,
            "decision": action,
            "reason": reason.strip(),
        }
        if "relevance" in decision:
            relevance = decision.get("relevance")
            if (
                not isinstance(relevance, str)
                or relevance not in {"user", "other", "media", "unknown"}
            ):
                raise ValueError(f"invalid first-pass relevance for {record_id}")
            row["relevance"] = relevance
        normalized[record_id] = row

    missing = set(record_by_id) - set(normalized)
    extra = set(normalized) - set(record_by_id)
    if missing or extra:
        raise ValueError(
            f"first-pass decision set mismatch; missing={sorted(missing)!r}, extra={sorted(extra)!r}"
        )

    ordered_decisions = [normalized[key] for key in record_by_id]
    drop_candidates = [
        {
            "id": decision["id"],
            "source": str(record_by_id[decision["id"]]["dim"]),
            "content": str(record_by_id[decision["id"]]["text"])[:60],
            "first_reason": decision["reason"],
        }
        for decision in ordered_decisions
        if decision["decision"] == "drop"
    ]
    return {
        "validated": True,
        "decisions": ordered_decisions,
        "candidate_ids": [candidate["id"] for candidate in drop_candidates],
        "drop_candidates": drop_candidates,
    }


def validate_second_pass_decisions(
    candidates: Sequence[Mapping[str, Any]],
    decisions: Any,
) -> dict[str, Any]:
    """Fail closed unless every submitted candidate has exactly one safe decision.

    The canonical manifest includes every prompt-visible candidate field,
    including the first-pass rationale, so later edits cannot be replayed as
    the originally reviewed candidate set.
    """
    if isinstance(candidates, (str, bytes)) or not isinstance(candidates, Sequence):
        raise ValueError("second-pass candidates must be a sequence")

    candidate_rows: list[dict[str, str]] = []
    seen_candidates: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise ValueError("second-pass candidate must be an object")
        if set(candidate) != {"id", "source", "content", "first_reason"}:
            raise ValueError(
                "second-pass candidate must contain exactly id, source, content, and first_reason"
            )
        candidate_id = candidate.get("id")
        source = candidate.get("source")
        presented_content = candidate.get("content")
        first_reason = candidate.get("first_reason")
        if (
            not isinstance(candidate_id, str)
            or not candidate_id.strip()
            or candidate_id != candidate_id.strip()
        ):
            raise ValueError("second-pass candidate id must be a normalized nonblank string")
        if candidate_id in seen_candidates:
            raise ValueError(f"duplicate second-pass candidate id: {candidate_id}")
        if not isinstance(source, str) or not source.strip() or source != source.strip():
            raise ValueError(f"candidate source must be a normalized nonblank string: {candidate_id}")
        if not isinstance(presented_content, str):
            raise ValueError(f"candidate content must be a string: {candidate_id}")
        if (
            not isinstance(first_reason, str)
            or len(first_reason) > _MAX_DECISION_REASON_CHARS
        ):
            raise ValueError(
                f"candidate first_reason must be a string of at most {_MAX_DECISION_REASON_CHARS} characters: {candidate_id}"
            )
        seen_candidates.add(candidate_id)
        candidate_rows.append({
            "id": candidate_id,
            "source": source,
            "content": presented_content,
            "first_reason": first_reason,
        })

    if not isinstance(decisions, list):
        raise ValueError("second-pass decisions must be a JSON array")
    if len(decisions) != len(candidate_rows):
        raise ValueError(
            "second-pass decision count must exactly match submitted candidates"
        )

    candidate_ids = [row["id"] for row in candidate_rows]
    candidate_id_set = set(candidate_ids)
    by_id: dict[str, dict[str, str]] = {}
    for decision in decisions:
        if not isinstance(decision, Mapping):
            raise ValueError("second-pass decision must be an object")
        if set(decision) != {"id", "action", "reason"}:
            raise ValueError(
                "second-pass decision must contain exactly id, action, and reason"
            )
        decision_id = decision.get("id")
        action = decision.get("action")
        reason = decision.get("reason")
        if (
            not isinstance(decision_id, str)
            or not decision_id.strip()
            or decision_id != decision_id.strip()
        ):
            raise ValueError("second-pass decision id must be a normalized nonblank string")
        if decision_id not in candidate_id_set:
            raise ValueError(f"unknown second-pass decision id: {decision_id}")
        if decision_id in by_id:
            raise ValueError(f"duplicate second-pass decision id: {decision_id}")
        if not isinstance(action, str) or action not in {"confirm", "cancel"}:
            raise ValueError(f"invalid second-pass action for {decision_id}")
        if not isinstance(reason, str):
            raise ValueError(f"second-pass reason must be a string: {decision_id}")
        normalized_reason = reason.strip()
        if not normalized_reason or len(normalized_reason) > _MAX_DECISION_REASON_CHARS:
            raise ValueError(
                f"second-pass reason must contain 1..{_MAX_DECISION_REASON_CHARS} characters: {decision_id}"
            )
        by_id[decision_id] = {
            "id": decision_id,
            "action": action,
            "reason": normalized_reason,
        }

    missing = candidate_id_set - set(by_id)
    extra = set(by_id) - candidate_id_set
    if missing or extra:
        raise ValueError(
            f"second-pass decision set mismatch; missing={sorted(missing)!r}, extra={sorted(extra)!r}"
        )

    normalized_decisions = [by_id[candidate_id] for candidate_id in candidate_ids]
    candidate_manifest_sha256 = _canonical_sha256(
        sorted(candidate_rows, key=lambda row: row["id"])
    )
    decision_set_sha256 = _canonical_sha256(
        sorted(normalized_decisions, key=lambda row: row["id"])
    )
    return {
        "candidate_ids": candidate_ids,
        "decisions": normalized_decisions,
        "candidate_manifest_sha256": candidate_manifest_sha256,
        "decision_set_sha256": decision_set_sha256,
        "candidate_manifest": sorted(candidate_rows, key=lambda row: row["id"]),
        "validated": True,
    }


class GarbageRetractionService:
    """只有已持久化的二次门禁 confirm 证据可以授权 Claim retract。"""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
    ) -> None:
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("subject_id must not be blank")
        self.store = store
        self.subject_id = subject_id.strip()
        self._revision = CognitionRevisionService(
            store=store, index=index, subject_id=self.subject_id
        )

    @staticmethod
    def _pinned_ref(ref: ObjectRef, label: str) -> dict[str, Any]:
        if ref.revision is None or ref.revision < 1:
            raise ValueError(f"{label} must pin an exact revision")
        return {"object_id": ref.object_id, "revision": int(ref.revision)}

    def record_confirmation(
        self,
        *,
        candidate_id: str,
        candidates: Sequence[Mapping[str, Any]],
        decisions: Any,
        record_ref: ObjectRef,
        claim_ref: ObjectRef,
        changed_at: datetime,
    ) -> ObjectRef:
        """Revalidate and persist one exact confirm as a pinned EvidenceSet."""
        candidate_id = candidate_id.strip() if isinstance(candidate_id, str) else ""
        if not candidate_id:
            raise ValueError("candidate_id must be nonblank")
        validation = validate_second_pass_decisions(candidates, decisions)
        if candidate_id not in validation["candidate_ids"]:
            raise ValueError("confirmation candidate is outside the submitted manifest")
        decision = next(
            item for item in validation["decisions"] if item["id"] == candidate_id
        )
        if decision["action"] != "confirm":
            raise ValueError("only a confirm decision can authorize retraction")
        reason = decision["reason"]
        candidate_manifest_sha256 = validation["candidate_manifest_sha256"]
        decision_set_sha256 = validation["decision_set_sha256"]

        record_ref_data = self._pinned_ref(record_ref, "record_ref")
        claim_ref_data = self._pinned_ref(claim_ref, "claim_ref")
        record_payload = self.store.get_payload(
            record_ref.object_id,
            revision=record_ref.revision,
        )
        claim_payload = self.store.get_payload(
            claim_ref.object_id,
            revision=claim_ref.revision,
        )
        latest_claim = self.store.get_payload(claim_ref.object_id)

        if record_payload.get("object_type") != ObjectType.OBSERVATION.value:
            raise ValueError("record_ref must reference an Observation")
        if claim_payload.get("object_type") != ObjectType.CLAIM.value:
            raise ValueError("claim_ref must reference a Claim")
        if str(record_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("record_ref crosses runtime subject scope")
        if str(claim_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("claim_ref crosses runtime subject scope")
        if int(latest_claim.get("revision") or 0) != int(claim_ref.revision):
            raise ValueError("claim_ref must pin the current Claim revision")
        latest_record = self.store.get_payload(record_ref.object_id)
        if int(latest_record.get("revision") or 0) != int(record_ref.revision):
            raise ValueError("record_ref must pin the current Observation revision")

        candidate = next(
            row for row in candidates if row["id"] == candidate_id
        )
        record_metadata = record_payload.get("metadata") or {}
        if str(record_metadata.get("external_record_id") or "") != candidate_id:
            raise ValueError("candidate id does not match the pinned Observation")
        if str(record_metadata.get("dimension") or "") != candidate["source"]:
            raise ValueError("candidate source does not match the pinned Observation")
        observed_value = record_payload.get("value")
        if not isinstance(observed_value, str) or observed_value[:60] != candidate["content"]:
            raise ValueError("candidate content does not match the pinned Observation")

        # The Claim must already be grounded by an existing support EvidenceSet
        # that contains this exact Observation revision; the confirmation must
        # not manufacture a new, unrelated Claim/Observation association.
        support_refs = claim_payload.get("support_evidence_set_refs") or []
        grounded = False
        for support_ref in support_refs:
            if not isinstance(support_ref, dict):
                continue
            support_id = str(support_ref.get("object_id") or "")
            support_revision = support_ref.get("revision")
            if not support_id or support_revision is None:
                continue
            support_payload = self.store.get_payload(
                support_id, revision=int(support_revision)
            )
            if (
                support_payload.get("object_type") == ObjectType.EVIDENCE_SET.value
                and str(support_payload.get("subject_id") or "") == self.subject_id
            ):
                members = support_payload.get("member_refs") or []
                if any(
                    isinstance(member, dict)
                    and member.get("object_id") == record_ref.object_id
                    and int(member.get("revision") or 0) == int(record_ref.revision)
                    for member in members
                ):
                    grounded = True
                    break
        if not grounded:
            raise ValueError("Claim support lineage does not contain this Observation")

        changed = as_utc(changed_at, "changed_at")
        world_revision = int(self.store.current_world_revision())
        confirmation = {
            "schema_version": _CONFIRMATION_SCHEMA_VERSION,
            "decision": "confirm",
            "candidate_id": candidate_id,
            "candidate_manifest_sha256": candidate_manifest_sha256,
            "decision_set_sha256": decision_set_sha256,
            "candidate_manifest": validation["candidate_manifest"],
            "decisions": validation["decisions"],
            "record_ref": record_ref_data,
            "claim_ref": claim_ref_data,
            "reason": reason,
        }
        identity = {
            "subject_id": self.subject_id,
            "confirmation": confirmation,
            "changed_at": changed.isoformat(),
        }
        suffix = _canonical_sha256(identity)[:24]
        evidence_id = f"evs_cleaning_confirm_{suffix}"
        evidence = EvidenceSet(
            object_id=evidence_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(changed),
            learned_at=changed,
            recorded_at=changed,
            created_by="cleaning.second_pass_confirmation",
            purpose=f"second-pass confirmation for candidate {candidate_id}",
            knowledge_window=KnowledgeWindow(
                knowledge_cutoff=changed,
                world_revision=world_revision,
            ),
            member_refs=[record_ref],
            selection_method=_CONFIRMATION_SELECTION_METHOD,
            coverage=EvidenceCoverage(
                expected_count=1,
                observed_count=1,
                coverage_ratio=1.0,
            ),
            metadata={"cleaning_confirmation": confirmation},
        )
        dependency = Dependency(
            object_id=f"dep_cleaning_confirm_{suffix}",
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(changed),
            learned_at=changed,
            recorded_at=changed,
            created_by="cleaning.second_pass_confirmation:dependency",
            dependent_ref=ObjectRef(object_id=evidence_id, revision=1),
            dependency_ref=record_ref,
            dependency_type="evidence_set_contains_source",
        )
        operation = OperationRequest(
            operation_id=f"op_cleaning_confirm_{suffix}",
            operation_name="cleaning.record_second_pass_confirmation",
            arguments={
                "candidate_id": candidate_id,
                "candidate_manifest_sha256": candidate_manifest_sha256,
                "decision_set_sha256": decision_set_sha256,
                "record_ref": record_ref_data,
                "claim_ref": claim_ref_data,
            },
            expected_world_revision=world_revision,
            reason="persist validated second-pass cleaning confirmation",
            idempotency_key=f"cleaning-second-pass-confirmation:{suffix}",
            source_class=SourceClass.AI_COGNITION,
        )
        self.store.commit([evidence, dependency], operation)
        return ObjectRef(object_id=evidence_id, revision=1)

    def _load_confirmation(
        self,
        *,
        confirmation_ref: ObjectRef,
        claim_ref: ObjectRef,
        record_ref: ObjectRef,
    ) -> tuple[dict[str, Any], str]:
        self._pinned_ref(confirmation_ref, "confirmation_ref")
        payload = self.store.get_payload(
            confirmation_ref.object_id,
            revision=confirmation_ref.revision,
        )
        if payload.get("object_type") != ObjectType.EVIDENCE_SET.value:
            raise ValueError("confirmation_ref must reference an EvidenceSet")
        if str(payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("confirmation_ref crosses runtime subject scope")
        if str(payload.get("status") or "active") != "active":
            raise ValueError("confirmation EvidenceSet must be active")
        latest_confirmation = self.store.get_payload(confirmation_ref.object_id)
        if int(latest_confirmation.get("revision") or 0) != int(confirmation_ref.revision):
            raise ValueError("confirmation_ref must pin the current EvidenceSet revision")
        if bool(payload.get("stale")):
            raise ValueError("confirmation EvidenceSet must not be stale")
        if payload.get("selection_method") != _CONFIRMATION_SELECTION_METHOD:
            raise ValueError("EvidenceSet is not a second-pass confirmation")
        evidence = EvidenceSet.model_validate(payload)
        marker = evidence.metadata.get("cleaning_confirmation")
        if not isinstance(marker, dict):
            raise ValueError("confirmation EvidenceSet metadata is missing")
        if marker.get("schema_version") != _CONFIRMATION_SCHEMA_VERSION:
            raise ValueError("unsupported second-pass confirmation version")
        if marker.get("decision") != "confirm":
            raise ValueError("only a confirmed second-pass decision may retract")
        if not isinstance(marker.get("candidate_id"), str) or not marker["candidate_id"].strip():
            raise ValueError("confirmation candidate id is missing")
        for field_name in ("candidate_manifest_sha256", "decision_set_sha256"):
            if not _SHA256_RE.fullmatch(str(marker.get(field_name) or "")):
                raise ValueError(f"confirmation {field_name} is invalid")
        validation = validate_second_pass_decisions(
            marker.get("candidate_manifest"),
            marker.get("decisions"),
        )
        if (
            validation["candidate_manifest_sha256"] != marker.get("candidate_manifest_sha256")
            or validation["decision_set_sha256"] != marker.get("decision_set_sha256")
        ):
            raise ValueError("persisted confirmation decision hashes do not match its manifest")
        candidate_id = marker.get("candidate_id")
        if candidate_id not in validation["candidate_ids"]:
            raise ValueError("persisted confirmation candidate is absent from its manifest")
        selected_decision = next(
            decision for decision in validation["decisions"]
            if decision["id"] == candidate_id
        )
        if selected_decision["action"] != "confirm":
            raise ValueError("persisted candidate decision is not confirm")
        if selected_decision["reason"] != marker.get("reason"):
            raise ValueError("persisted confirmation reason does not match its decision")
        expected_claim = self._pinned_ref(claim_ref, "claim_ref")
        expected_record = self._pinned_ref(record_ref, "record_ref")
        if marker.get("claim_ref") != expected_claim:
            raise ValueError("confirmation does not bind this exact Claim revision")
        if marker.get("record_ref") != expected_record:
            raise ValueError("confirmation does not bind this exact Observation revision")
        members = [ref.model_dump(mode="json") for ref in evidence.member_refs]
        if expected_record not in members:
            raise ValueError("confirmation EvidenceSet is missing its Observation member")

        record_payload = self.store.get_payload(
            record_ref.object_id,
            revision=record_ref.revision,
        )
        latest_record = self.store.get_payload(record_ref.object_id)
        claim_payload = self.store.get_payload(
            claim_ref.object_id,
            revision=claim_ref.revision,
        )
        latest_claim = self.store.get_payload(claim_ref.object_id)
        if record_payload.get("object_type") != ObjectType.OBSERVATION.value:
            raise ValueError("record_ref must reference an Observation")
        if claim_payload.get("object_type") != ObjectType.CLAIM.value:
            raise ValueError("claim_ref must reference a Claim")
        if str(record_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("record_ref crosses runtime subject scope")
        if str(claim_payload.get("subject_id") or "") != self.subject_id:
            raise ValueError("claim_ref crosses runtime subject scope")
        selected_candidate = next(
            row for row in validation["candidate_manifest"] if row["id"] == candidate_id
        )
        record_metadata = record_payload.get("metadata") or {}
        if str(record_metadata.get("external_record_id") or "") != candidate_id:
            raise ValueError("confirmation candidate id no longer matches its Observation")
        if str(record_metadata.get("dimension") or "") != selected_candidate["source"]:
            raise ValueError("confirmation candidate source no longer matches its Observation")
        observed_value = record_payload.get("value")
        if not isinstance(observed_value, str) or observed_value[:60] != selected_candidate["content"]:
            raise ValueError("confirmation candidate content no longer matches its Observation")
        if int(latest_record.get("revision") or 0) != int(record_ref.revision):
            raise ValueError("record_ref is no longer the current Observation revision")
        if int(latest_claim.get("revision") or 0) != int(claim_ref.revision):
            raise ValueError("claim_ref is no longer the current Claim revision")
        reason = str(marker.get("reason") or "").strip()
        if not reason or len(reason) > _MAX_DECISION_REASON_CHARS:
            raise ValueError("confirmation reason is invalid")
        return marker, reason

    def retract(
        self,
        *,
        claim_ref: ObjectRef,
        record_ref: ObjectRef,
        confirmation_ref: ObjectRef,
        changed_at: datetime,
    ) -> Any:
        """Retract only when the pinned confirmation binds these exact refs."""
        _marker, reason = self._load_confirmation(
            confirmation_ref=confirmation_ref,
            claim_ref=claim_ref,
            record_ref=record_ref,
        )
        request = ClaimRevisionRequest(
            target_ref=claim_ref,
            mode="retract",
            reason=reason,
            # The confirmation EvidenceSet is the policy-approved proof root;
            # its pinned dependency/member closure reaches the exact Observation.
            # Passing the raw Observation directly would bypass the EvidenceSet
            # boundary expected by cognition revision policy.
            evidence_refs=(confirmation_ref,),
        )
        return self._revision.apply(request, changed_at=changed_at)


def current_claim_ref(store: SQLiteWorldStore, claim_id: str) -> ObjectRef:
    """返回某 Claim 的当前 revision 引用（retract 必须 pin 当前 revision）。"""
    payload = store.get_payload(claim_id)
    return ObjectRef(object_id=claim_id, revision=int(payload.get("revision") or 1))
