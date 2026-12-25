"""Pure conversion to a recipient-owned, structured calibration Observation."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from aios_core.contracts.enums import ObjectType
from aios_core.contracts.models import Observation
from aios_core.contracts.sharing import CalibrationSignal, ShareGrant, ShareTransformAudit
from aios_core.contracts.time import TemporalExtent, require_aware


def transform_calibration_observation(
    grant: ShareGrant,
    signal: CalibrationSignal,
    *,
    actor_subject_id: str,
    now: datetime,
) -> tuple[Observation, ShareTransformAudit]:
    """Return a B-visible derivative and a separate grantor-private audit record.

    The caller must persist the audit only in an A-private boundary. This stage does
    not provide persistence, revocation cascades, or recipient retrieval controls.
    """
    require_aware(now, "now")
    if actor_subject_id != grant.grantor_subject_id:
        raise ValueError("transform actor is not the grantor")
    derivative_id = str(uuid4())
    instant = now.astimezone(timezone.utc)
    observation = Observation(
        object_id=derivative_id,
        object_type=ObjectType.OBSERVATION,
        subject_id=grant.recipient_subject_id,
        revision=1,
        occurred=TemporalExtent.unknown_time(),
        learned_at=instant,
        recorded_at=instant,
        created_by="aios:authorized_share_transform",
        source_kind="authorized_share_transform",
        modality="structured",
        value=signal.model_dump(mode="json"),
        unit=None,
        data_quality={"classification": "structured_allowlist"},
        raw_locator=None,
        source_refs=[],
        metadata={
            "dimension": "dim:ai_calibration",
            "sharing_transform": "calibration_signal_v1",
            "sharing_policy_version": "sharing_policy_v1",
        },
    )
    audit = ShareTransformAudit(
        grant_id=grant.grant_id,
        grant_revision=grant.grant_revision,
        grantor_subject_id=grant.grantor_subject_id,
        recipient_subject_id=grant.recipient_subject_id,
        source_ref=grant.source_ref,
        derivative_object_id=derivative_id,
        transform_profile=grant.transform_profile,
        policy_version=grant.policy_version,
        transformed_at=instant,
        actor_subject_id=actor_subject_id,
    )
    return observation, audit
