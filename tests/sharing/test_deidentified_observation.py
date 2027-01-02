from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aios_core.contracts.models import Observation
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.sharing import CalibrationSignal, ShareGrant, ShareRevocation
from aios_core.sharing.deidentified_observation import transform_calibration_observation
from aios_core.sharing.policy import authorize_share

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


def make_grant(**overrides):
    values = dict(
        grant_id=uuid4(), grant_revision=1, grantor_subject_id="synthetic-user-A",
        recipient_subject_id="synthetic-user-B", purpose="ai_self_calibration",
        source_ref=ObjectRef(object_id="synthetic-observation-A", revision=1),
        transform_profile="calibration_signal_v1", issued_at=NOW,
        valid_from=NOW, expires_at=NOW + timedelta(days=1),
        allow_redelegation=False, policy_version="sharing_policy_v1",
    )
    values.update(overrides)
    return ShareGrant(**values)


def test_transform_creates_new_recipient_owned_allowlisted_observation():
    grant = make_grant()
    signal = CalibrationSignal(
        signal_code="calibration_feedback", direction="reinforce", strength_band="medium"
    )
    observation, audit = transform_calibration_observation(
        grant, signal, actor_subject_id="synthetic-user-A", now=NOW
    )
    visible = observation.model_dump(mode="json")
    assert observation.subject_id == "synthetic-user-B"
    assert observation.revision == 1
    assert observation.object_id != grant.source_ref.object_id
    assert observation.source_refs == []
    assert observation.raw_locator is None
    assert visible["value"] == signal.model_dump(mode="json")
    assert visible["metadata"] == {
        "dimension": "dim:ai_calibration",
        "sharing_transform": "calibration_signal_v1",
        "sharing_policy_version": "sharing_policy_v1",
    }
    assert audit.source_ref == grant.source_ref
    assert audit.grant_id == grant.grant_id
    assert grant.source_ref.object_id not in str(visible)
    assert "synthetic-user-A" not in str(visible)
    assert str(grant.grant_id) not in str(visible)


def test_transform_rejects_wrong_actor_and_unknown_signal_fields():
    grant = make_grant()
    signal = CalibrationSignal(
        signal_code="calibration_feedback", direction="neutral", strength_band="low"
    )
    with pytest.raises(ValueError, match="actor"):
        transform_calibration_observation(
            grant, signal, actor_subject_id="synthetic-user-C", now=NOW
        )
    with pytest.raises(ValidationError):
        CalibrationSignal(
            signal_code="calibration_feedback", direction="neutral",
            strength_band="low", text="synthetic-canary",
        )


def test_policy_time_boundaries_and_revocation_are_fail_closed():
    grant = make_grant(valid_from=NOW + timedelta(hours=1))
    with pytest.raises(ValueError, match="not yet valid"):
        authorize_share(
            grant, actor_subject_id="synthetic-user-A",
            recipient_subject_id="synthetic-user-B", purpose=grant.purpose,
            now=NOW, revocations=(), store=None,
        )
    active = make_grant()
    with pytest.raises(ValueError, match="expired"):
        authorize_share(
            active, actor_subject_id="synthetic-user-A",
            recipient_subject_id="synthetic-user-B", purpose=active.purpose,
            now=active.expires_at, revocations=(), store=None,
        )
    revocation = ShareRevocation(
        grant_id=active.grant_id, grant_revision=active.grant_revision,
        revoked_by_subject_id="synthetic-user-A", revoked_at=NOW,
        reason_code="user_withdrew_consent",
    )
    with pytest.raises(ValueError, match="revoked"):
        authorize_share(
            active, actor_subject_id="synthetic-user-A",
            recipient_subject_id="synthetic-user-B", purpose=active.purpose,
            now=NOW, revocations=(revocation,), store=None,
        )


@pytest.mark.parametrize(
    "actor,recipient,purpose",
    [
        ("synthetic-user-C", "synthetic-user-B", "ai_self_calibration"),
        ("synthetic-user-A", "synthetic-user-C", "ai_self_calibration"),
        ("synthetic-user-A", "synthetic-user-B", "other"),
    ],
)
def test_policy_rejects_actor_recipient_and_purpose_mismatch(actor, recipient, purpose):
    grant = make_grant()
    with pytest.raises(ValueError):
        authorize_share(
            grant, actor_subject_id=actor, recipient_subject_id=recipient,
            purpose=purpose, now=NOW, revocations=(), store=None,
        )


def test_recipient_serialization_contains_no_source_canary_or_private_audit():
    grant = make_grant()
    signal = CalibrationSignal(
        signal_code="calibration_feedback", direction="attenuate", strength_band="high"
    )
    observation, audit = transform_calibration_observation(
        grant, signal, actor_subject_id="synthetic-user-A", now=NOW
    )
    encoded = observation.model_dump_json()
    for canary in (
        "synthetic-user-A", grant.source_ref.object_id, str(grant.grant_id),
        "raw_locator", "source_refs",
    ):
        assert canary not in encoded
    assert grant.source_ref.object_id in audit.model_dump_json()
