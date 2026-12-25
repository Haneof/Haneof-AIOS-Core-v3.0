from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.sharing import ShareGrant, ShareRevocation
from aios_core.sharing.identity import (\n    AuthenticatedPrincipal, SyntheticShareSessionVerifier, VerifiedShareIdentityResolver,\n)
from aios_core.sharing.ledger import ShareLedger
from aios_core.sharing.service import SharedObservationGrantService
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
A = "synthetic-user-A"
B = "synthetic-user-B"
C = "synthetic-user-C"


def principal(subject: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        issuer="synthetic-auth-issuer",
        subject_id=subject,
        session_id=f"synthetic-session-{subject}",
    )


def resolver():
    sessions = {
        f"synthetic-token-{subject}": principal(subject)
        for subject in (A, B, C)
    }
    return VerifiedShareIdentityResolver(SyntheticShareSessionVerifier(sessions))


def grant():
    return ShareGrant(
        grant_id=uuid4(),
        grant_revision=1,
        grantor_subject_id=A,
        recipient_subject_id=B,
        purpose="ai_self_calibration",
        source_ref=ObjectRef(object_id="obs_synthetic_A_001", revision=1),
        transform_profile="calibration_signal_v1",
        issued_at=NOW,
        valid_from=NOW,
        expires_at=NOW + timedelta(days=1),
        allow_redelegation=False,
        policy_version="sharing_policy_v1",
    )


def test_authenticated_principal_must_match_trusted_session_binding():
    resolver_ = resolver()
    assert resolver_.resolve_subject(principal(A)) == A
    forged = AuthenticatedPrincipal(
        issuer="synthetic-auth-issuer",
        subject_id=C,
        session_id=f"synthetic-session-{A}",
    )
    with pytest.raises(ValueError):
        resolver_.resolve_subject(forged)
    with pytest.raises(ValueError):
        resolver_.resolve_subject("synthetic-user-A")
    with pytest.raises(ValueError):
        resolver_.authenticate("synthetic-token-not-bound")
    with pytest.raises(ValueError):
        VerifiedShareIdentityResolver(None)


def test_grant_persists_across_restart_and_is_private(tmp_path):
    db = tmp_path / "synthetic-share.db"
    g = grant()
    store = SQLiteWorldStore(db)
    ledger = ShareLedger(store)
    ledger.create_grant(g)
    assert ledger.get_grant(g.grant_id, 1) == g
    store = SQLiteWorldStore(db)
    assert ShareLedger(store).get_grant(g.grant_id, 1) == g
    # Private ledger data is not a WorldObject payload.
    assert store.get_payload(str(g.grant_id)) is None


def test_revocation_is_immutable_idempotent_and_survives_restart(tmp_path):
    db = tmp_path / "synthetic-revoke.db"
    g = grant()
    store = SQLiteWorldStore(db)
    ledger = ShareLedger(store)
    ledger.create_grant(g)
    rev = ShareRevocation(
        grant_id=g.grant_id,
        grant_revision=1,
        revoked_by_subject_id=A,
        revoked_at=NOW + timedelta(minutes=1),
        reason_code="user_withdrew_consent",
    )
    assert ledger.revoke(rev) is True
    assert ledger.revoke(rev) is False
    with pytest.raises(Exception):
        ledger.revoke(rev.model_copy(update={"reason_code": "policy_violation"}))
    reopened = ShareLedger(SQLiteWorldStore(db))
    assert reopened.get_revocation(g.grant_id, 1) == rev


def test_service_rejects_actor_impersonation_and_revocation_fails_closed(tmp_path):
    store = SQLiteWorldStore(tmp_path / "synthetic-service.db")
    service = SharedObservationGrantService(owner_store=store, identity_resolver=resolver())
    g = grant()
    with pytest.raises(ValueError):
        service.create_grant(g, principal=principal(C))
    service.create_grant(g, principal=principal(A))
    rev = ShareRevocation(
        grant_id=g.grant_id,
        grant_revision=1,
        revoked_by_subject_id=A,
        revoked_at=NOW + timedelta(minutes=2),
        reason_code="user_withdrew_consent",
    )
    with pytest.raises(ValueError):
        service.revoke(rev, principal=principal(C))
    assert service.revoke(rev, principal=principal(A)) is True
    assert service.revoke(rev, principal=principal(A)) is False


def test_revocation_outbox_is_durable_and_idempotent(tmp_path):
    db = tmp_path / "synthetic-outbox.db"
    g = grant()
    ledger = ShareLedger(SQLiteWorldStore(db))
    ledger.create_grant(g)
    rev = ShareRevocation(
        grant_id=g.grant_id,
        grant_revision=1,
        revoked_by_subject_id=A,
        revoked_at=NOW + timedelta(minutes=3),
        reason_code="user_withdrew_consent",
    )
    ledger.revoke(rev)
    kwargs = dict(
        outbox_id="synthetic-outbox-001",
        grant_id=g.grant_id,
        grant_revision=1,
        derivative_object_id="obs_synthetic_B_001",
        payload={"action": "invalidate", "derivative_object_id": "obs_synthetic_B_001"},
        now=rev.revoked_at,
    )
    assert ledger.enqueue_revocation_work(**kwargs) is True
    assert ledger.enqueue_revocation_work(**kwargs) is False
    reopened = ShareLedger(SQLiteWorldStore(db))
    assert len(reopened.pending_outbox()) == 1
    assert reopened.pending_outbox()[0]["derivative_object_id"] == "obs_synthetic_B_001"


def test_private_derivative_mapping_persists_but_is_not_a_world_object(tmp_path):
    db = tmp_path / "synthetic-derivative.db"
    store = SQLiteWorldStore(db)
    ledger = ShareLedger(store)
    g = grant()
    ledger.create_grant(g)
    audit = {
        "grant_id": str(g.grant_id),
        "grant_revision": 1,
        "grantor_subject_id": A,
        "recipient_subject_id": B,
        "source_ref": {"object_id": "obs_synthetic_A_001", "revision": 1},
        "derivative_object_id": "obs_synthetic_B_001",
        "actor_subject_id": A,
    }
    ledger.record_derivative(
        derivative_object_id="obs_synthetic_B_001", grant=g,
        derivative_subject_id=B, private_audit=audit, created_at=NOW,
    )
    reopened = ShareLedger(SQLiteWorldStore(db))
    rows = reopened.list_derivatives(g.grant_id, 1)
    assert len(rows) == 1
    assert rows[0]["derivative_subject_id"] == B
    assert rows[0]["private_audit"]["source_ref"]["object_id"] == "obs_synthetic_A_001"
    assert reopened._store.get_payload("obs_synthetic_B_001") is None


def test_revoked_grant_cannot_register_a_new_derivative(tmp_path):
    ledger = ShareLedger(SQLiteWorldStore(tmp_path / "synthetic-revoked-derivative.db"))
    g = grant()
    ledger.create_grant(g)
    rev = ShareRevocation(
        grant_id=g.grant_id, grant_revision=1, revoked_by_subject_id=A,
        revoked_at=NOW + timedelta(minutes=1), reason_code="user_withdrew_consent",
    )
    ledger.revoke(rev)
    with pytest.raises(Exception):
        ledger.record_derivative(
            derivative_object_id="obs_synthetic_B_after_revoke", grant=g,
            derivative_subject_id=B,
            private_audit={"grant_id": str(g.grant_id)},
            created_at=NOW + timedelta(minutes=2),
        )
