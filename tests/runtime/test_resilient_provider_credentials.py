from __future__ import annotations

import pytest

from aios_core.runtime import resilient_handler as rh


def test_provider_api_keys_are_environment_only(monkeypatch):
    monkeypatch.delenv("AIOS_PRIMARY_API_KEY", raising=False)
    monkeypatch.delenv("AIOS_SECONDARY_API_KEY", raising=False)

    assert rh._provider_api_key("AIOS_PRIMARY_API_KEY") == ""
    assert rh._provider_api_key("AIOS_SECONDARY_API_KEY") == ""


def test_secondary_provider_key_never_inherits_primary(monkeypatch):
    monkeypatch.setenv("AIOS_PRIMARY_API_KEY", "synthetic-primary-only")
    monkeypatch.delenv("AIOS_SECONDARY_API_KEY", raising=False)

    assert rh._provider_api_key("AIOS_PRIMARY_API_KEY") == "synthetic-primary-only"
    assert rh._provider_api_key("AIOS_SECONDARY_API_KEY") == ""


def test_provider_key_values_are_trimmed_and_read_independently(monkeypatch):
    monkeypatch.setenv("AIOS_PRIMARY_API_KEY", "  synthetic-primary  ")
    monkeypatch.setenv("AIOS_SECONDARY_API_KEY", "  synthetic-secondary  ")

    assert rh._provider_api_key("AIOS_PRIMARY_API_KEY") == "synthetic-primary"
    assert rh._provider_api_key("AIOS_SECONDARY_API_KEY") == "synthetic-secondary"


def test_missing_primary_key_fails_closed_before_any_request(monkeypatch):
    monkeypatch.setattr(rh, "PRIMARY_API_KEY", "")

    with pytest.raises(RuntimeError, match="model API key is not configured"):
        rh._build(rh.PRIMARY_BASE_URL, rh.PRIMARY_API_KEY, rh.PRIMARY_MODEL)
