"""Evidence-grounded communication experience in the unified AIOS world.

The service records what communication happened and how reality/user feedback reacted.
It never ranks styles or chooses a future speaking style; that judgment remains with the
resident model and, when promoted into an adaptive strategy, the CognitivePolicy layer.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.enums import ObjectType, SourceClass, UserReaction
from aios_core.contracts.models import CommunicationExperience, Dependency
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef, SourceRef
from aios_core.contracts.time import TemporalExtent, as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.idempotency import (
    canonical_json_dumps,
    canonical_request_identity,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore

COMMUNICATION_EXPERIENCE_DIMENSION = "dim:ai_communication_experience"


def _stable_id(prefix: str, *parts: object) -> str:
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


class CommunicationExperienceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario: str = Field(min_length=1)
    style: str = Field(min_length=1)
    tone: str | None = None
    user_reaction: UserReaction
    evidence_refs: tuple[ObjectRef, ...] = Field(min_length=1)
    action_ref: ObjectRef | None = None
    applicable_conditions: dict[str, Any] = Field(default_factory=dict)
    counterexample_refs: tuple[ObjectRef, ...] = ()

    @model_validator(mode="after")
    def validate_request(self) -> "CommunicationExperienceRequest":
        refs = (*self.evidence_refs, *self.counterexample_refs)
        if self.action_ref is not None:
            refs = (*refs, self.action_ref)
        for ref in refs:
            if ref.revision is None:
                raise ValueError("communication experience refs must pin exact revisions")
        return self


@dataclass(frozen=True, slots=True)
class CommunicationExperienceReceipt:
    experience_id: str
    revision: int
    world_revision: int


class CommunicationExperienceService:
    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
    ) -> None:
        self.store = store
        self.index = index
        self.subject_id = subject_id

    def _validate_real_feedback(self, refs: Sequence[ObjectRef]) -> None:
        saw_real_feedback = False
        for ref in refs:
            payload = self.store.get_payload(ref.object_id, revision=ref.revision)
            ref_subject = str(payload.get("subject_id") or "")
            if ref_subject != self.subject_id:
                raise ValueError(
                    "communication feedback crosses the runtime subject scope"
                )
            object_type = str(payload.get("object_type") or "")
            if object_type not in {ObjectType.OBSERVATION.value, ObjectType.OUTCOME.value}:
                continue
            if object_type == ObjectType.OBSERVATION.value:
                metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
                role = str(metadata.get("role") or "").strip().lower()
                created_by = str(payload.get("created_by") or "").strip().lower()
                if role == "assistant" or created_by == "conversation_ingest:assistant":
                    continue
            saw_real_feedback = True
        if not saw_real_feedback:
            raise ValueError(
                "communication experience requires real user/world feedback evidence "
                "(Observation or Outcome); assistant output alone is not feedback"
            )

    @staticmethod
    def _payload_occurred_at(payload: dict[str, Any], label: str) -> datetime:
        occurred = payload.get("occurred")
        raw = occurred.get("start") if isinstance(occurred, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"{label} must carry an exact occurred timestamp")
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{label} has an invalid occurred timestamp") from exc
        return as_utc(parsed, f"{label}.occurred")

    def _validate_followup_attribution(
        self,
        *,
        action_ref: ObjectRef,
        feedback_refs: Sequence[ObjectRef],
        recorded_at: datetime,
    ) -> None:
        """Require feedback to be a later user turn in the same conversation."""
        action = self.store.get_payload(
            action_ref.object_id,
            revision=action_ref.revision,
        )
        if str(action.get("object_type") or "") != ObjectType.OBSERVATION.value:
            raise ValueError("communication action_ref must identify an assistant Observation")
        action_metadata = action.get("metadata") if isinstance(action.get("metadata"), dict) else {}
        if (
            str(action_metadata.get("role") or "").lower() != "assistant"
            or str(action.get("created_by") or "").lower() != "conversation_ingest:assistant"
        ):
            raise ValueError("communication action_ref must identify a persisted assistant output")
        session_id = str(action_metadata.get("session_id") or "").strip()
        try:
            action_turn = int(action_metadata.get("turn_index"))
        except (TypeError, ValueError) as exc:
            raise ValueError("assistant output must carry a valid turn_index") from exc
        if not session_id or action_turn < 1:
            raise ValueError("assistant output must carry session and turn identity")
        action_time = self._payload_occurred_at(action, "assistant output")

        for ref in feedback_refs:
            payload = self.store.get_payload(ref.object_id, revision=ref.revision)
            if str(payload.get("object_type") or "") != ObjectType.OBSERVATION.value:
                raise ValueError("follow-up communication feedback must be a user Observation")
            metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
            if (
                str(metadata.get("role") or "").lower() != "user"
                or str(payload.get("created_by") or "").lower() != "conversation_ingest:user"
            ):
                raise ValueError("follow-up communication feedback must be a persisted user message")
            if str(metadata.get("session_id") or "").strip() != session_id:
                raise ValueError("communication feedback must belong to the assistant output session")
            try:
                feedback_turn = int(metadata.get("turn_index"))
            except (TypeError, ValueError) as exc:
                raise ValueError("user feedback must carry a valid turn_index") from exc
            if feedback_turn <= action_turn:
                raise ValueError("communication feedback must occur in a later turn")
            feedback_time = self._payload_occurred_at(payload, "user feedback")
            if feedback_time <= action_time:
                raise ValueError("communication feedback must occur after the assistant output")
            if feedback_time > recorded_at:
                raise ValueError("communication experience cannot predate its feedback evidence")

    def _ensure_feedback_not_consumed(
        self,
        *,
        feedback_refs: Sequence[ObjectRef],
        experience_id: str,
    ) -> None:
        candidate = {(ref.object_id, int(ref.revision or 0)) for ref in feedback_refs}
        for existing in self.store.list_payloads(
            object_type=ObjectType.COMMUNICATION_EXPERIENCE,
            subject_id=self.subject_id,
        ):
            if str(existing.get("object_id") or "") == experience_id:
                continue
            if not existing.get("action_ref"):
                continue
            metadata = (
                existing.get("metadata")
                if isinstance(existing.get("metadata"), dict)
                else {}
            )
            used = {
                (str(item.get("object_id") or ""), int(item.get("revision") or 0))
                for item in (metadata.get("evidence_refs") or [])
                if isinstance(item, dict)
            }
            if candidate & used:
                raise ValueError("communication feedback evidence has already been consumed")

    def record(
        self,
        request: CommunicationExperienceRequest,
        *,
        recorded_at: datetime,
    ) -> CommunicationExperienceReceipt:
        recorded = as_utc(recorded_at, "recorded_at")
        all_refs = tuple(dict.fromkeys((*request.evidence_refs, *request.counterexample_refs)))
        self._validate_real_feedback(request.evidence_refs)
        if request.action_ref is not None:
            action_payload = self.store.get_payload(
                request.action_ref.object_id,
                revision=request.action_ref.revision,
            )
            if str(action_payload.get("subject_id") or "") != self.subject_id:
                raise ValueError(
                    "communication action_ref crosses the runtime subject scope"
                )
            self._validate_followup_attribution(
                action_ref=request.action_ref,
                feedback_refs=request.evidence_refs,
                recorded_at=recorded,
            )
        for ref in all_refs:
            payload = self.store.get_payload(ref.object_id, revision=ref.revision)
            if str(payload.get("subject_id") or "") != self.subject_id:
                raise ValueError(
                    "communication reference crosses the runtime subject scope"
                )

        experience_id = _stable_id(
            "commexp", self.subject_id, request.scenario.strip(), request.style.strip(),
            request.user_reaction.value,
            tuple((r.object_id, r.revision) for r in request.evidence_refs),
            recorded.isoformat(),
        )
        if request.action_ref is not None:
            self._ensure_feedback_not_consumed(
                feedback_refs=request.evidence_refs,
                experience_id=experience_id,
            )

        experience = CommunicationExperience(
            object_id=experience_id,
            subject_id=self.subject_id,
            revision=1,
            occurred=TemporalExtent.point(recorded),
            learned_at=recorded,
            recorded_at=recorded,
            source_refs=[SourceRef(object_id=r.object_id, revision=r.revision) for r in all_refs],
            created_by="communication_experience:resident_ai",
            scenario=request.scenario.strip(),
            style=request.style.strip(),
            tone=(request.tone.strip() if request.tone is not None and request.tone.strip() else None),
            user_reaction=request.user_reaction,
            action_ref=request.action_ref,
            applicable_conditions=dict(request.applicable_conditions),
            counterexample_refs=list(request.counterexample_refs),
            metadata={
                "dimension": COMMUNICATION_EXPERIENCE_DIMENSION,
                "evidence_refs": [r.model_dump(mode="json") for r in request.evidence_refs],
            },
        )
        exp_ref = ObjectRef(object_id=experience_id, revision=1)
        deps: list[Dependency] = []
        for ref in all_refs:
            deps.append(
                Dependency(
                    object_id=_stable_id("dep", experience_id, 1, ref.object_id, ref.revision),
                    subject_id=self.subject_id,
                    learned_at=recorded,
                    recorded_at=recorded,
                    created_by="communication_experience:dependency",
                    dependent_ref=exp_ref,
                    dependency_ref=ref,
                    dependency_type=(
                        "communication_experience_counterexample"
                        if ref in request.counterexample_refs
                        else "communication_experience_feedback_evidence"
                    ),
                )
            )
        if request.action_ref is not None:
            deps.append(
                Dependency(
                    object_id=_stable_id("dep", experience_id, 1, request.action_ref.object_id, request.action_ref.revision, "action"),
                    subject_id=self.subject_id,
                    learned_at=recorded,
                    recorded_at=recorded,
                    created_by="communication_experience:dependency",
                    dependent_ref=exp_ref,
                    dependency_ref=request.action_ref,
                    dependency_type="communication_experience_follows_action",
                )
            )
        result = self.store.commit_or_replay(
            [experience, *deps],
            OperationRequest(
                operation_name="communication_experience.record",
                arguments={
                    "experience_id": experience_id,
                    "scenario": experience.scenario,
                    "style": experience.style,
                    "user_reaction": experience.user_reaction.value,
                    # experience_id ignores tone, action_ref, applicable_conditions
                    # and counterexample_refs, so the complete canonical request is
                    # what separates an identical recovered replay from a changed
                    # experience recorded under the same key.
                    "canonical_request_sha256": canonical_request_identity(
                        "communication_experience.record",
                        request.model_dump(mode="json"),
                        recorded.isoformat(),
                    ),
                },
                expected_world_revision=int(self.store.current_world_revision()),
                reason="record evidence-grounded communication experience",
                idempotency_key=f"communication-experience:{experience_id}",
                source_class=SourceClass.AI_COGNITION,
            ),
        )
        if self.index is not None:
            self.index.catch_up()
        return CommunicationExperienceReceipt(experience_id, 1, result.world_revision)

    def current(self, *, scenario: str | None = None, limit: int = 100) -> tuple[CommunicationExperience, ...]:
        items = [
            CommunicationExperience.model_validate(payload)
            for payload in self.store.list_payloads(
                object_type=ObjectType.COMMUNICATION_EXPERIENCE,
                subject_id=self.subject_id,
            )
        ]
        if scenario is not None:
            clean = scenario.strip()
            items = [item for item in items if item.scenario == clean]
        items.sort(key=lambda item: (-item.recorded_at.timestamp(), item.object_id))
        return tuple(items[: max(0, int(limit))])
