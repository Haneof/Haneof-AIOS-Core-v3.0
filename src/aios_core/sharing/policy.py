"""Fail-closed authorization for a single pinned Observation share."""
from __future__ import annotations

from datetime import datetime
from typing import Iterable

from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import ObjectType
from aios_core.contracts.models import Observation
from aios_core.contracts.sharing import ShareGrant, ShareRevocation
from aios_core.contracts.time import as_utc, require_aware
from aios_core.storage.sqlite_store import SQLiteWorldStore


def authorize_share(
    grant: ShareGrant,
    *,
    actor_subject_id: str,
    recipient_subject_id: str,
    purpose: str,
    now: datetime,
    revocations: Iterable[ShareRevocation],
    store: SQLiteWorldStore,
) -> Observation:
    """Validate the exact grant and return its pinned source Observation.

    This function is read-only. The caller must keep grant/revocation state private
    and must not interpret a returned source object as permission to expose it.
    """
    require_aware(now, "now")
    instant = as_utc(now, "now")
    if actor_subject_id != grant.grantor_subject_id:
        raise ValueError("actor is not the grantor")
    if recipient_subject_id != grant.recipient_subject_id:
        raise ValueError("recipient does not match grant")
    if purpose != grant.purpose or purpose != "ai_self_calibration":
        raise ValueError("share purpose is not authorized")
    if grant.allow_redelegation is not False:
        raise ValueError("redelegation is forbidden")
    if instant < as_utc(grant.issued_at, "issued_at"):
        raise ValueError("grant has not been issued")
    if instant < as_utc(grant.valid_from, "valid_from"):
        raise ValueError("grant is not yet valid")
    if instant >= as_utc(grant.expires_at, "expires_at"):
        raise ValueError("grant has expired")
    for revocation in revocations:
        if (
            revocation.grant_id == grant.grant_id
            and revocation.grant_revision == grant.grant_revision
        ):
            if revocation.revoked_by_subject_id != grant.grantor_subject_id:
                raise ValueError("revocation actor is not the grantor")
            raise ValueError("grant has been revoked")

    try:
        payload = store.get_payload(
            grant.source_ref.object_id,
            revision=grant.source_ref.revision,
        )
    except Exception as exc:
        raise ValueError("pinned source is unavailable") from exc

    if payload.get("object_type") != ObjectType.OBSERVATION.value:
        raise ValueError("only Observation sources may be shared")
    if payload.get("subject_id") != grant.grantor_subject_id:
        raise ValueError("source is not owned by the grantor")
    if int(payload.get("revision") or 0) != grant.source_ref.revision:
        raise ValueError("source revision does not match pinned revision")
    if payload.get("source_refs"):
        raise ValueError("source Observation must not contain nested source refs")
    if str(payload.get("status") or "active").strip().lower() != "active":
        raise ValueError("source is not active")
    try:
        source = Observation.model_validate(payload)
    except Exception as exc:
        raise ValueError("source Observation failed contract validation") from exc

    admission = GarbageSourceAdmission(
        store=store,
        subject_ids=(grant.grantor_subject_id,),
    )
    if not admission.is_admitted(
        source.object_id,
        ObjectType.OBSERVATION.value,
        payload,
    ):
        raise ValueError("source Observation is excluded by garbage/admission policy")
    return source
