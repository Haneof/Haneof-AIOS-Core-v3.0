"""Stage-2a shared-observation authorization, transformation and revocation."""
from __future__ import annotations

from datetime import datetime
from typing import Callable
from uuid import UUID, uuid5, NAMESPACE_URL

from aios_core.contracts.models import Observation
from aios_core.contracts.sharing import (
    CalibrationSignal, ShareGrant, ShareRevocation, ShareTransformAudit,
)
from aios_core.sharing.deidentified_observation import transform_calibration_observation
from aios_core.sharing.identity import AuthenticatedPrincipal, ShareIdentityResolver
from aios_core.sharing.ledger import ShareLedger
from aios_core.sharing.policy import authorize_share
from aios_core.storage.sqlite_store import SQLiteWorldStore


class SharedObservationGrantService:
    """Private grantor ledger facade; recipient reads only transformed signals.

    The supplied derivative_invalidator is an application-owned idempotent callback
    for processing the private revocation outbox. B-side storage remains outside
    this stage's authorized file scope.
    """

    def __init__(
        self, *, owner_store: SQLiteWorldStore, identity_resolver: ShareIdentityResolver,
        derivative_invalidator: Callable[[str, str], None] | None = None,
    ) -> None:
        self._store = owner_store
        self._ledger = ShareLedger(owner_store)
        self._identity = identity_resolver
        self._derivative_invalidator = derivative_invalidator

    def create_grant(self, grant: ShareGrant, *, principal: AuthenticatedPrincipal) -> None:
        actor = self._identity.resolve_subject(principal)
        if actor != grant.grantor_subject_id:
            raise ValueError("only the authenticated grantor may create this grant")
        self._ledger.create_grant(grant)

    def authorize(
        self, grant_id: UUID, grant_revision: int, *,
        recipient_principal: AuthenticatedPrincipal, now: datetime,
    ) -> Observation:
        grant, source = authorize_share(
            grant_id, grant_revision, recipient_principal=recipient_principal,
            identity_resolver=self._identity, ledger=self._ledger, now=now, store=self._store,
        )
        # The only accepted source payload is the closed CalibrationSignal contract.
        try:
            signal = CalibrationSignal.model_validate(source.value)
        except Exception as exc:
            raise ValueError("pinned source is not an allowlisted calibration signal") from exc
        derivative, audit = transform_calibration_observation(
            grant, signal, actor_subject_id=grant.grantor_subject_id, now=now,
        )
        # Persist only the grantor-private mapping. Never return the source or audit.
        self._ledger.record_derivative(
            derivative_object_id=derivative.object_id, grant=grant,
            derivative_subject_id=derivative.subject_id,
            private_audit=audit.model_dump(mode="json"), created_at=now,
        )
        # A concurrent revoke after registration is caught by a second fail-closed check.
        if self._ledger.get_revocation(grant_id, grant_revision) is not None:
            raise ValueError("grant was revoked during authorization")
        return derivative

    def record_derivative(
        self, *, grant: ShareGrant, derivative: Observation,
        audit: ShareTransformAudit, principal: AuthenticatedPrincipal,
    ) -> None:
        actor = self._identity.resolve_subject(principal)
        if actor != grant.grantor_subject_id:
            raise ValueError("only the authenticated grantor may record a derivative")
        if derivative.subject_id != grant.recipient_subject_id:
            raise ValueError("derivative must belong to the grant recipient")
        if audit.grant_id != grant.grant_id or audit.grant_revision != grant.grant_revision:
            raise ValueError("private audit does not match the persisted grant")
        if audit.derivative_object_id != derivative.object_id or audit.actor_subject_id != actor:
            raise ValueError("private audit does not match derivative actor")
        if audit.source_ref != grant.source_ref:
            raise ValueError("private audit source does not match pinned grant source")
        if self._ledger.get_revocation(grant.grant_id, grant.grant_revision) is not None:
            raise ValueError("grant is revoked; refusing derivative registration")
        self._ledger.record_derivative(
            derivative_object_id=derivative.object_id, grant=grant,
            derivative_subject_id=derivative.subject_id,
            private_audit=audit.model_dump(mode="json"), created_at=audit.transformed_at,
        )

    def revoke(self, revocation: ShareRevocation, *, principal: AuthenticatedPrincipal) -> bool:
        actor = self._identity.resolve_subject(principal)
        if actor != revocation.revoked_by_subject_id:
            raise ValueError("revocation actor does not match authenticated principal")
        grant = self._ledger.get_grant(revocation.grant_id, revocation.grant_revision)
        if grant is None or actor != grant.grantor_subject_id:
            raise ValueError("only the grantor of an existing grant may revoke")
        inserted = self._ledger.revoke(revocation)
        for item in self._ledger.list_derivatives(revocation.grant_id, revocation.grant_revision):
            derivative_id = item["derivative_object_id"]
            stable = uuid5(NAMESPACE_URL, f"aios-share-revoke:{revocation.grant_id}:{revocation.grant_revision}:{derivative_id}")
            self._ledger.enqueue_revocation_work(
                outbox_id=str(stable), grant_id=revocation.grant_id,
                grant_revision=revocation.grant_revision, derivative_object_id=derivative_id,
                payload={"derivative_object_id": derivative_id, "action": "invalidate"},
                now=revocation.revoked_at,
            )
        return inserted

    def process_revocation_outbox(self, *, now: datetime, limit: int = 100) -> int:
        if self._derivative_invalidator is None:
            raise ValueError("a derivative invalidator is required to consume revocation work")
        processed = 0
        for item in self._ledger.pending_outbox(limit=limit):
            outbox_id = item["outbox_id"]
            derivative_id = item.get("derivative_object_id")
            try:
                # Every consumer action is idempotent; a failure leaves the row pending.
                if derivative_id:
                    self._derivative_invalidator(derivative_id, "revoked")
                self._ledger.set_outbox_status(outbox_id, "completed", now=now)
                processed += 1
            except Exception:
                self._ledger.set_outbox_status(outbox_id, "pending", now=now)
                raise
        return processed

    def pending_revocation_work(self, *, limit: int = 100) -> list[dict]:
        return self._ledger.pending_outbox(limit=limit)
