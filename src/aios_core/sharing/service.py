"""Stage-2a persisted grant lifecycle orchestration.

This service persists authority and private derivative mapping. Recipient-side
retrieval and asynchronous derivative tombstoning remain deferred to stage 2b.
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid5, NAMESPACE_URL

from aios_core.contracts.models import Observation
from aios_core.contracts.sharing import ShareGrant, ShareRevocation, ShareTransformAudit
from aios_core.sharing.identity import AuthenticatedPrincipal, ShareIdentityResolver
from aios_core.sharing.ledger import ShareLedger
from aios_core.sharing.policy import authorize_share
from aios_core.storage.sqlite_store import SQLiteWorldStore


class SharedObservationGrantService:
    def __init__(
        self, *, owner_store: SQLiteWorldStore, identity_resolver: ShareIdentityResolver
    ) -> None:
        self._store = owner_store
        self._ledger = ShareLedger(owner_store)
        self._identity = identity_resolver

    def create_grant(
        self, grant: ShareGrant, *, principal: AuthenticatedPrincipal
    ) -> None:
        actor = self._identity.resolve_subject(principal)
        if actor != grant.grantor_subject_id:
            raise ValueError("only the authenticated grantor may create this grant")
        self._ledger.create_grant(grant)

    def authorize(
        self, grant_id: UUID, grant_revision: int, *,
        grantor_principal: AuthenticatedPrincipal,
        recipient_principal: AuthenticatedPrincipal,
        now: datetime,
    ) -> Observation:
        return authorize_share(
            grant_id,
            grant_revision=grant_revision,
            principal=grantor_principal,
            recipient_principal=recipient_principal,
            identity_resolver=self._identity,
            ledger=self._ledger,
            now=now,
            store=self._store,
        )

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
        if audit.derivative_object_id != derivative.object_id:
            raise ValueError("private audit does not match derivative")
        if audit.actor_subject_id != actor:
            raise ValueError("private audit actor does not match authenticated principal")
        if audit.grantor_subject_id != grant.grantor_subject_id:
            raise ValueError("private audit grantor does not match grant")
        if audit.recipient_subject_id != grant.recipient_subject_id:
            raise ValueError("private audit recipient does not match grant")
        if audit.source_ref != grant.source_ref:
            raise ValueError("private audit source does not match pinned grant source")
        if self._ledger.get_revocation(grant.grant_id, grant.grant_revision) is not None:
            raise ValueError("grant is revoked; refusing derivative registration")
        self._ledger.record_derivative(
            derivative_object_id=derivative.object_id,
            grant=grant,
            derivative_subject_id=derivative.subject_id,
            private_audit=audit.model_dump(mode="json"),
            created_at=audit.transformed_at,
        )

    def revoke(
        self, revocation: ShareRevocation, *, principal: AuthenticatedPrincipal
    ) -> bool:
        actor = self._identity.resolve_subject(principal)
        if actor != revocation.revoked_by_subject_id:
            raise ValueError("revocation actor does not match authenticated principal")
        grant = self._ledger.get_grant(revocation.grant_id, revocation.grant_revision)
        if grant is None:
            raise ValueError("grant missing; refusing unbound revocation")
        if actor != grant.grantor_subject_id:
            raise ValueError("only the grantor may revoke this grant")
        # Durable revocation is committed before enqueue. Authorization checks the
        # revocation row directly, so an outbox delay can never restore visibility.
        inserted = self._ledger.revoke(revocation)
        for item in self._ledger.list_derivatives(revocation.grant_id, revocation.grant_revision):
            derivative_id = item["derivative_object_id"]
            stable = uuid5(
                NAMESPACE_URL,
                f"aios-share-revoke:{revocation.grant_id}:{revocation.grant_revision}:{derivative_id}",
            )
            self._ledger.enqueue_revocation_work(
                outbox_id=str(stable),
                grant_id=revocation.grant_id,
                grant_revision=revocation.grant_revision,
                derivative_object_id=derivative_id,
                payload={"derivative_object_id": derivative_id, "action": "invalidate"},
                now=revocation.revoked_at,
            )
        return inserted

    def pending_revocation_work(self, *, limit: int = 100) -> list[dict]:
        return self._ledger.pending_outbox(limit=limit)
