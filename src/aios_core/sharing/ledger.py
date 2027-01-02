"""Typed facade over SQLiteWorldStore's private share lifecycle tables."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from aios_core.contracts.sharing import ShareGrant, ShareRevocation
from aios_core.storage.sqlite_store import SQLiteWorldStore


def _stamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


class ShareLedger:
    """The sole typed API for private share grants, revocations and derivatives."""

    def __init__(self, store: SQLiteWorldStore) -> None:
        self._store = store

    def create_grant(self, grant: ShareGrant) -> None:
        self._store.share_ledger_create_grant(
            grant.model_dump(mode="json"),
            created_at=_stamp(grant.issued_at),
        )

    def get_grant(self, grant_id: UUID, grant_revision: int) -> ShareGrant | None:
        payload = self._store.share_ledger_get_grant(str(grant_id), grant_revision)
        if payload is None:
            return None
        try:
            return ShareGrant.model_validate(payload)
        except (ValidationError, TypeError, ValueError) as exc:
            raise ValueError("persisted share grant is corrupt; denying access") from exc

    def revoke(self, revocation: ShareRevocation) -> bool:
        return self._store.share_ledger_record_revocation(
            str(revocation.grant_id),
            revocation.grant_revision,
            revocation.model_dump(mode="json"),
            revoked_at=_stamp(revocation.revoked_at),
        )

    def get_revocation(self, grant_id: UUID, grant_revision: int) -> ShareRevocation | None:
        payload = self._store.share_ledger_get_revocation(str(grant_id), grant_revision)
        if payload is None:
            return None
        try:
            return ShareRevocation.model_validate(payload)
        except (ValidationError, TypeError, ValueError) as exc:
            raise ValueError("persisted share revocation is corrupt; denying access") from exc

    def record_derivative(
        self, *, derivative_object_id: str, grant: ShareGrant,
        derivative_subject_id: str, private_audit: dict[str, Any], created_at: datetime,
    ) -> None:
        if derivative_subject_id != grant.recipient_subject_id:
            raise ValueError("derivative must be owned by the grant recipient")
        if private_audit.get("grant_id") != str(grant.grant_id):
            raise ValueError("private audit does not match grant")
        self._store.share_ledger_record_derivative(
            derivative_object_id=derivative_object_id,
            grant_id=str(grant.grant_id),
            grant_revision=grant.grant_revision,
            derivative_subject_id=derivative_subject_id,
            private_audit=private_audit,
            created_at=_stamp(created_at),
        )

    def list_derivatives(self, grant_id: UUID, grant_revision: int) -> list[dict[str, Any]]:
        return self._store.share_ledger_list_derivatives(str(grant_id), grant_revision)

    def enqueue_revocation_work(
        self, *, outbox_id: str, grant_id: UUID, grant_revision: int,
        derivative_object_id: str | None, payload: dict[str, Any], now: datetime,
    ) -> bool:
        return self._store.share_ledger_enqueue_outbox(
            outbox_id=outbox_id,
            grant_id=str(grant_id),
            grant_revision=grant_revision,
            derivative_object_id=derivative_object_id,
            event_type="revoke_shared_derivative",
            payload=payload,
            now=_stamp(now),
        )

    def pending_outbox(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return self._store.share_ledger_list_outbox(status="pending", limit=limit)

    def set_outbox_status(self, outbox_id: str, status: str, *, now: datetime) -> None:
        if status not in {"pending", "processing", "done", "failed"}:
            raise ValueError("invalid revocation outbox status")
        self._store.share_ledger_set_outbox_status(outbox_id, status, updated_at=_stamp(now))
