from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.sharing import CalibrationSignal, ShareGrant, ShareRevocation

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


def grant(**overrides):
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


def test_grant_is_strict_and_pins_one_source():
    value = grant()
    assert value.source_ref.revision == 1
    with pytest.raises(ValidationError):
        grant(unapproved_field="no")
    with pytest.raises(ValidationError):
        grant(source_ref=ObjectRef(object_id="synthetic-observation-A"))
    with pytest.raises(ValidationError):
        grant(allow_redelegation=True)


def test_grant_requires_one_distinct_recipient_and_required_expiry():
    with pytest.raises(ValidationError):
        grant(recipient_subject_id="synthetic-user-A")
    with pytest.raises(ValidationError):
        grant(expires_at=None)


def test_grant_rejects_invalid_time_window():
    with pytest.raises(ValidationError):
        grant(valid_from=NOW + timedelta(days=2))
    with pytest.raises(ValidationError):
        grant(expires_at=NOW)


def test_revocation_is_immutable_and_strict():
    revocation = ShareRevocation(
        grant_id=uuid4(), grant_revision=1, revoked_by_subject_id="synthetic-user-A",
        revoked_at=NOW, reason_code="user_withdrew_consent",
    )
    with pytest.raises(ValidationError):
        ShareRevocation(**{**revocation.model_dump(), "extra": "no"})
    with pytest.raises(ValidationError):
        revocation.grant_revision = 2


def test_signal_has_closed_vocabulary_and_no_free_text():
    signal = CalibrationSignal(
        signal_code="calibration_feedback", direction="reinforce", strength_band="medium"
    )
    assert signal.model_dump(mode="json") == {
        "signal_code": "calibration_feedback", "direction": "reinforce",
        "strength_band": "medium",
    }
    with pytest.raises(ValidationError):
        CalibrationSignal(
            signal_code="calibration_feedback", direction="reinforce",
            strength_band="medium", comment="synthetic free text",
        )
    with pytest.raises(ValidationError):
        CalibrationSignal(
            signal_code="calibration_feedback", direction="synthetic narrative",
            strength_band="medium",
        )
