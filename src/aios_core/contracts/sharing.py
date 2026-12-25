"""Strict contracts for explicitly authorized, structured AI-Self signal sharing.

Stage one defines the authorization and transformation boundary only. It does not
persist grants/revocations or make recipient-side retrieval safe by itself.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import as_utc, require_aware


class ShareGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    grant_id: UUID
    grant_revision: int = Field(ge=1)
    grantor_subject_id: str = Field(min_length=1)
    recipient_subject_id: str = Field(min_length=1)
    purpose: Literal["ai_self_calibration"]
    source_ref: ObjectRef
    transform_profile: Literal["calibration_signal_v1"]
    issued_at: datetime
    valid_from: datetime
    expires_at: datetime
    allow_redelegation: Literal[False] = False
    policy_version: Literal["sharing_policy_v1"]

    @model_validator(mode="after")
    def validate_grant(self) -> "ShareGrant":
        if self.grantor_subject_id == self.recipient_subject_id:
            raise ValueError("grantor and recipient must be different subjects")
        if self.source_ref.revision is None or self.source_ref.revision < 1:
            raise ValueError("source_ref must pin a positive revision")
        for name in ("issued_at", "valid_from", "expires_at"):
            require_aware(getattr(self, name), name)
        if as_utc(self.valid_from, "valid_from") < as_utc(self.issued_at, "issued_at"):
            raise ValueError("valid_from must not precede issued_at")
        if as_utc(self.expires_at, "expires_at") <= as_utc(self.valid_from, "valid_from"):
            raise ValueError("expires_at must be after valid_from")
        return self


class ShareRevocation(BaseModel):
    """Immutable revocation assertion; any matching assertion blocks the grant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    grant_id: UUID
    grant_revision: int = Field(ge=1)
    revoked_by_subject_id: str = Field(min_length=1)
    revoked_at: datetime
    reason_code: Literal["user_withdrew_consent", "policy_violation", "source_invalidated"]

    @model_validator(mode="after")
    def validate_revocation(self) -> "ShareRevocation":
        require_aware(self.revoked_at, "revoked_at")
        return self


class CalibrationSignal(BaseModel):
    """Closed vocabulary only; deliberately contains no free-text field."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signal_code: Literal["calibration_feedback"]
    direction: Literal["reinforce", "attenuate", "neutral"]
    strength_band: Literal["low", "medium", "high"]


class ShareTransformAudit(BaseModel):
    """Grantor-private mapping; MUST NOT be embedded in a recipient Observation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    grant_id: UUID
    grant_revision: int = Field(ge=1)
    grantor_subject_id: str = Field(min_length=1)
    recipient_subject_id: str = Field(min_length=1)
    source_ref: ObjectRef
    derivative_object_id: str = Field(min_length=1)
    transform_profile: Literal["calibration_signal_v1"]
    policy_version: Literal["sharing_policy_v1"]
    transformed_at: datetime
    actor_subject_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_audit(self) -> "ShareTransformAudit":
        require_aware(self.transformed_at, "transformed_at")
        if self.source_ref.revision is None:
            raise ValueError("private audit source_ref must be pinned")
        return self
