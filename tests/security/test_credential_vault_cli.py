from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aios_core.security.credential_vault import (
    CredentialVault,
    VaultAuthorizationError,
)
from aios_core.security.credential_vault_cli import (
    enroll_interactive,
    list_interactive,
    read_hidden_secret,
    reveal_interactive,
)


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class ReversibleTestProtector:
    def protect(self, plaintext: bytearray) -> bytes:
        return bytes(reversed(plaintext))

    def unprotect(self, ciphertext: bytes) -> bytearray:
        return bytearray(reversed(ciphertext))


def _vault(tmp_path):
    return CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=ReversibleTestProtector(),
        world_db_path=tmp_path / "world.sqlite",
        clock=lambda: NOW,
    )


def test_interactive_enrollment_uses_hidden_mutable_buffer_and_wipes_it(tmp_path):
    vault = _vault(tmp_path)
    secret = bytearray("synthetic-password-0042".encode("utf-16-le"))
    answers = iter(["Example Service", "synthetic-user"])
    output = []

    metadata = enroll_interactive(
        vault,
        input_fn=lambda _prompt: next(answers),
        output_fn=output.append,
        secret_reader=lambda _prompt: secret,
    )

    assert secret == bytearray(len(secret))
    assert metadata.platform == "Example Service"
    assert metadata.account == "synthetic-user"
    assert len(vault.list_metadata()) == 1
    assert "synthetic-password-0042" not in repr(output)


def test_list_interactive_discloses_metadata_but_not_secret(tmp_path):
    vault = _vault(tmp_path)
    vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray("synthetic-password-0042".encode("utf-16-le")),
    )
    output = []

    items = list_interactive(vault, output_fn=output.append)

    assert len(items) == 1
    assert "Example Service" in output[0]
    assert "synthetic-user" in output[0]
    assert "synthetic-password-0042" not in repr(output)


def test_reveal_requires_explicit_fresh_confirmation_and_displays_locally(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray("synthetic-password-0042".encode("utf-16-le")),
    )
    denied_output = []

    with pytest.raises(VaultAuthorizationError):
        reveal_interactive(
            vault,
            metadata.credential_id,
            input_fn=lambda _prompt: "NO",
            output_fn=denied_output.append,
        )
    assert "synthetic-password-0042" not in repr(denied_output)

    shown_output = []
    reveal_interactive(
        vault,
        metadata.credential_id,
        input_fn=lambda _prompt: "SHOW",
        output_fn=shown_output.append,
    )
    assert shown_output[-1] == "synthetic-password-0042"


@pytest.mark.skipif(__import__("os").name == "nt", reason="non-Windows behavior")
def test_hidden_secret_reader_fails_closed_off_windows():
    with pytest.raises(OSError, match="only on Windows"):
        read_hidden_secret()
