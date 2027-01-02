"""Synthetic-only sharing lifecycle tests; no real identity or source data is used."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import json

import pytest

import aios_core.sharing.identity as identity_module
from aios_core.contracts import Observation, ObjectType, OperationRequest, TemporalExtent
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.sharing import (
    CalibrationSignal,
    ShareGrant,
    ShareRevocation,
)
from aios_core.sharing.identity import (
    AuthenticatedPrincipal,
    SyntheticShareSessionVerifier,
    VerifiedShareIdentityResolver,
)
from aios_core.sharing.ledger import ShareLedger
from aios_core.sharing.service import SharedObservationGrantService
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
A = "synthetic-user-A"
B = "synthetic-user-B"
C = "synthetic-user-C"
SOURCE_ID = "obs_synthetic_A_001"
SYNTHETIC_SIGNAL = {
    "signal_code": "calibration_feedback",
    "direction": "reinforce",
    "strength_band": "medium",
}


def principal(subject: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        issuer="synthetic-auth-issuer",
        subject_id=subject,
        session_id=f"synthetic-session-{subject}",
    )


def resolver() -> VerifiedShareIdentityResolver:
    sessions = {
        f"synthetic-token-{subject}": principal(subject)
        for subject in (A, B, C)
    }
    return VerifiedShareIdentityResolver(SyntheticShareSessionVerifier(sessions))


def grant() -> ShareGrant:
    return ShareGrant(
        grant_id=uuid4(),
        grant_revision=1,
        grantor_subject_id=A,
        recipient_subject_id=B,
        purpose="ai_self_calibration",
        source_ref=ObjectRef(object_id=SOURCE_ID, revision=1),
        transform_profile="calibration_signal_v1",
        issued_at=NOW,
        valid_from=NOW,
        expires_at=NOW + timedelta(days=1),
        allow_redelegation=False,
        policy_version="sharing_policy_v1",
    )


def prepared_service(tmp_path, *, derivative_invalidator=None):
    """Seed one synthetic A-owned source, then create its persisted grant."""
    db = tmp_path / "synthetic-sharing-world.db"
    store = SQLiteWorldStore(db)
    source = Observation(
        object_id=SOURCE_ID,
        object_type=ObjectType.OBSERVATION,
        subject_id=A,
        revision=1,
        occurred=TemporalExtent.unknown_time(),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="synthetic-test-fixture",
        source_kind="synthetic_fixture",
        modality="structured",
        value=dict(SYNTHETIC_SIGNAL),
        unit=None,
        data_quality={"classification": "synthetic_only"},
        raw_locator=None,
        source_refs=[],
        metadata={"synthetic": True, "dimension": "dim:ai_calibration"},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="synthetic.share.source.seed",
            expected_world_revision=0,
            reason="synthetic-only share lifecycle test fixture",
            idempotency_key=f"synthetic-source-{uuid4()}",
        ),
    )
    g = grant()
    identity = resolver()
    service = SharedObservationGrantService(
        owner_store=store,
        identity_resolver=identity,
        derivative_invalidator=derivative_invalidator,
    )
    service.create_grant(g, principal=principal(A))
    return db, store, g, identity, service, source


def make_revocation(g: ShareGrant, *, at: datetime | None = None) -> ShareRevocation:
    return ShareRevocation(
        grant_id=g.grant_id,
        grant_revision=g.grant_revision,
        revoked_by_subject_id=A,
        revoked_at=at or NOW + timedelta(minutes=2),
        reason_code="user_withdrew_consent",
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
    assert not hasattr(identity_module, "BoundShareIdentityResolver")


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
    rev = make_revocation(g, at=NOW + timedelta(minutes=1))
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
    rev = make_revocation(g, at=NOW + timedelta(minutes=2))
    with pytest.raises(ValueError):
        service.revoke(rev, principal=principal(C))
    assert service.revoke(rev, principal=principal(A)) is True
    assert service.revoke(rev, principal=principal(A)) is False


def test_revocation_outbox_is_durable_and_idempotent(tmp_path):
    db = tmp_path / "synthetic-outbox.db"
    g = grant()
    ledger = ShareLedger(SQLiteWorldStore(db))
    ledger.create_grant(g)
    rev = make_revocation(g, at=NOW + timedelta(minutes=3))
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
        "source_ref": {"object_id": SOURCE_ID, "revision": 1},
        "derivative_object_id": "obs_synthetic_B_001",
        "actor_subject_id": A,
    }
    ledger.record_derivative(
        derivative_object_id="obs_synthetic_B_001",
        grant=g,
        derivative_subject_id=B,
        private_audit=audit,
        created_at=NOW,
    )
    reopened = ShareLedger(SQLiteWorldStore(db))
    rows = reopened.list_derivatives(g.grant_id, 1)
    assert len(rows) == 1
    assert rows[0]["derivative_subject_id"] == B
    assert rows[0]["private_audit"]["source_ref"]["object_id"] == SOURCE_ID
    assert reopened._store.get_payload("obs_synthetic_B_001") is None


def test_revoked_grant_cannot_register_a_new_derivative(tmp_path):
    ledger = ShareLedger(SQLiteWorldStore(tmp_path / "synthetic-revoked-derivative.db"))
    g = grant()
    ledger.create_grant(g)
    ledger.revoke(make_revocation(g, at=NOW + timedelta(minutes=1)))
    with pytest.raises(Exception):
        ledger.record_derivative(
            derivative_object_id="obs_synthetic_B_after_revoke",
            grant=g,
            derivative_subject_id=B,
            private_audit={"grant_id": str(g.grant_id)},
            created_at=NOW + timedelta(minutes=2),
        )


def test_b_recipient_can_authorize_without_grantor_principal(tmp_path):
    _, _, g, _, service, _ = prepared_service(tmp_path)
    derivative = service.authorize(
        g.grant_id,
        g.grant_revision,
        recipient_principal=principal(B),
        now=NOW + timedelta(seconds=1),
    )
    assert isinstance(derivative, Observation)
    assert derivative.subject_id == B
    assert derivative.value == SYNTHETIC_SIGNAL
    assert derivative.source_refs == []


def test_third_party_cannot_authorize_recipient_share(tmp_path):
    _, _, g, _, service, _ = prepared_service(tmp_path)
    with pytest.raises(ValueError, match="recipient"):
        service.authorize(
            g.grant_id,
            g.grant_revision,
            recipient_principal=principal(C),
            now=NOW + timedelta(seconds=1),
        )


def test_revocation_immediately_denies_b_recipient_authorization(tmp_path):
    _, _, g, _, service, _ = prepared_service(tmp_path)
    service.authorize(
        g.grant_id,
        g.grant_revision,
        recipient_principal=principal(B),
        now=NOW + timedelta(seconds=1),
    )
    assert service.revoke(
        make_revocation(g),
        principal=principal(A),
    ) is True
    with pytest.raises(ValueError, match="revoked"):
        service.authorize(
            g.grant_id,
            g.grant_revision,
            recipient_principal=principal(B),
            now=NOW + timedelta(minutes=3),
        )


def test_authorize_returns_only_deidentified_derivative_not_source_or_private_audit(tmp_path):
    _, store, g, _, service, source = prepared_service(tmp_path)
    derivative = service.authorize(
        g.grant_id,
        g.grant_revision,
        recipient_principal=principal(B),
        now=NOW + timedelta(seconds=1),
    )
    returned = derivative.model_dump(mode="json")
    serialized = json.dumps(returned, sort_keys=True)
    assert derivative.object_id != source.object_id
    assert derivative.subject_id == B
    assert derivative.source_refs == []
    assert derivative.raw_locator is None
    assert returned["value"] == SYNTHETIC_SIGNAL
    assert g.grant_id.hex not in serialized
    assert str(g.grant_id) not in serialized
    assert SOURCE_ID not in serialized
    assert A not in serialized
    assert "private_audit" not in serialized
    assert "grantor_subject_id" not in serialized
    assert "source_ref" not in serialized
    assert store.get_payload(derivative.object_id) is None
    audit_rows = ShareLedger(store).list_derivatives(g.grant_id, g.grant_revision)
    assert len(audit_rows) == 1
    assert audit_rows[0]["private_audit"]["source_ref"]["object_id"] == SOURCE_ID


def test_forged_and_unbound_principals_are_rejected_and_bindings_are_not_trust_root(tmp_path):
    _, _, g, identity, service, _ = prepared_service(tmp_path)
    forged = AuthenticatedPrincipal(
        issuer="synthetic-auth-issuer",
        subject_id=C,
        session_id=f"synthetic-session-{A}",
    )
    with pytest.raises(ValueError):
        identity.resolve_subject(forged)
    with pytest.raises(ValueError):
        service.authorize(
            g.grant_id,
            g.grant_revision,
            recipient_principal=forged,
            now=NOW + timedelta(seconds=1),
        )
    with pytest.raises(ValueError):
        identity.authenticate("synthetic-token-not-bound")
    with pytest.raises(ValueError):
        identity.resolve_subject("synthetic-user-B")
    assert not hasattr(identity_module, "BoundShareIdentityResolver")


def test_revocation_outbox_retries_after_restart_and_is_idempotent(tmp_path):
    calls = {"count": 0}
    effects = set()

    def flaky_idempotent_invalidator(derivative_id: str, reason: str) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("synthetic transient invalidation failure")
        effects.add((derivative_id, reason))

    db, _, g, _, service, _ = prepared_service(
        tmp_path,
        derivative_invalidator=flaky_idempotent_invalidator,
    )
    service.authorize(
        g.grant_id,
        g.grant_revision,
        recipient_principal=principal(B),
        now=NOW + timedelta(seconds=1),
    )
    service.revoke(make_revocation(g), principal=principal(A))
    with pytest.raises(RuntimeError, match="synthetic transient"):
        service.process_revocation_outbox(now=NOW + timedelta(minutes=3))
    assert len(service.pending_revocation_work()) == 1
    assert effects == set()

    # Simulate process restart: pending work is read from the durable private ledger.
    restarted = SharedObservationGrantService(
        owner_store=SQLiteWorldStore(db),
        identity_resolver=resolver(),
        derivative_invalidator=flaky_idempotent_invalidator,
    )
    assert len(restarted.pending_revocation_work()) == 1
    assert restarted.process_revocation_outbox(now=NOW + timedelta(minutes=4)) == 1
    assert effects == {(ShareLedger(SQLiteWorldStore(db)).list_derivatives(
        g.grant_id, g.grant_revision
    )[0]["derivative_object_id"], "revoked")}
    assert restarted.process_revocation_outbox(now=NOW + timedelta(minutes=5)) == 0
    assert calls["count"] == 2

    # A second restart must not replay already completed work.
    reopened_again = SharedObservationGrantService(
        owner_store=SQLiteWorldStore(db),
        identity_resolver=resolver(),
        derivative_invalidator=flaky_idempotent_invalidator,
    )
    assert reopened_again.process_revocation_outbox(now=NOW + timedelta(minutes=6)) == 0
    assert calls["count"] == 2
    assert reopened_again.pending_revocation_work() == []
