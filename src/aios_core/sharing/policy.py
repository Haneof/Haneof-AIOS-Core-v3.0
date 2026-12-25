"""Fail-closed authorization for one persisted, pinned Observation share."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import ObjectType
from aios_core.contracts.models import Observation
from aios_core.contracts.sharing import ShareGrant
from aios_core.contracts.time import as_utc, require_aware
from aios_core.sharing.identity import AuthenticatedPrincipal, ShareIdentityResolver
from aios_core.sharing.ledger import ShareLedger
from aios_core.storage.sqlite_store import SQLiteWorldStore


def authorize_share(
    grant_id: UUID,
    *,
    principal: AuthenticatedPrincipal,
    recipient_principal: AuthenticatedPrincipal,
    identity_resolver: ShareIdentityResolver,
    ledger: ShareLedger,
    now: datetime,
    store: SQLiteWorldStore,
) -> Observation:
    """Resolve trusted actors and return the pinned source only to internal service code.

    A caller-provided actor_subject_id is deliberately not accepted. Returning the
    source does not itself authorize exposing it; the service must transform it.
    """
    require_aware(now, "now")
    instant = as_utc(now, "now")
    actor = identity_resolver.resolve_subject(principal)
    recipient = identity_resolver.resolve_subject(recipient_principal)
    if actor == recipient:
        raise ValueError("grantor and recipient must be distinct")
    grants = []
    # A UUID may have multiple immutable revisions. The service addresses the
    # current grant revision through the ledger's latest-grant lookup.
    grant = ledger.get_latest_grant(grant_id)
    if grant is None:
        raise ValueError("share grant is missing; denying access")
    grants.append(grant)
    if actor != grant.grantor_subject_id:
        raise ValueError("authenticated actor is not the grantor")
    if recipient != grant.recipient_subject_id:
        raise ValueError("authenticated recipient does not match grant")
    if grant.purpose != "ai_self_calibration":
        raise ValueError("share purpose is not authorized")
    if grant.allow_redelegation is not False:
        raise ValueError("redelegation is forbidden")
    if instant < as_utc(grant.issued_at, "issued_at"):
        raise ValueError("grant has not been issued")
    if instant < as_utc(grant.valid_from, "valid_from"):
        raise ValueError("grant is not yet valid")
    if instant >= as_utc(grant.expires_at, "expires_at"):
        raise ValueError("grant has expired")
    # Durable revocation is authoritative; missing/corrupt ledger state fails closed.
    revocation = ledger.get_revocation(grant.grant_id, grant.grant_revision)
    if revocation is not None:
        if revocation.revoked_by_subject_id != grant.grantor_subject_id:
            raise ValueError("revocation actor does not match grantor")
        raise ValueError("grant has been revoked")

    try:
        payload = store.get_payload(grant.source_ref.object_id, revision=grant.source_ref.revision)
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
    admission = GarbageSourceAdmission(store=store, subject_ids=(grant.grantor_subject_id,))
    if not admission.is_admitted(source.object_id, ObjectType.OBSERVATION.value, payload):
        raise ValueError("source Observation is excluded by garbage/admission policy")
    return source
