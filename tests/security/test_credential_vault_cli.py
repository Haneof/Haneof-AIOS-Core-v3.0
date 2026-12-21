"""Tests for the Windows local credential-vault console boundary.

All credential values in these tests are synthetic. Tests exercise the trusted
local capture/display flow and must never use real accounts, keys, or passwords.
"""

from __future__ import annotations

from datetime import datetime, timezone
import sqlite3

import pytest

from aios_core.security.credential_vault import (
    CredentialVault,
    VaultAuthorizationError,
)
from aios_core.security.credential_vault_cli import (
    _write_console,
    enroll_interactive,
    list_interactive,
    main,
    read_hidden_secret,
    reveal_interactive,
)


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class ReversibleTestProtector:
    def protect(self, plaintext: bytearray) -> bytes:
        return bytes(reversed(plaintext))

    def unprotect(self, ciphertext: bytes) -> bytearray:
        return bytearray(reversed(ciphertext))


def _world_database_path(tmp_path):
    path = tmp_path / "world.sqlite"
    if not path.exists():
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE synthetic_world_identity (marker TEXT NOT NULL)")
            connection.execute(
                "INSERT INTO synthetic_world_identity(marker) VALUES (?)",
                ("synthetic-cli-world",),
            )
    return path


def _vault(tmp_path):
    return CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=ReversibleTestProtector(),
        world_db_path=_world_database_path(tmp_path),
        clock=lambda: NOW,
    )


def test_interactive_enrollment_uses_hidden_mutable_buffer_and_wipes_it(tmp_path, monkeypatch):
    vault = _vault(tmp_path)
    secret = bytearray("synthetic-password-0042".encode("utf-16-le"))
    answers = iter(["Example Service", "synthetic-user"])
    output = []

    from aios_core.security import credential_vault_cli

    monkeypatch.setattr(
        credential_vault_cli,
        "read_hidden_secret",
        lambda _prompt: secret,
    )
    metadata = enroll_interactive(
        vault,
        input_fn=lambda _prompt: next(answers),
        output_fn=output.append,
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


def test_reveal_requires_explicit_fresh_confirmation_and_displays_locally(tmp_path, monkeypatch):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray("synthetic-password-0042".encode("utf-16-le")),
    )
    denied_output = []
    shown_output = []
    shown_secret = []
    retained_view = []

    from aios_core.security import credential_vault_cli

    confirmations = iter([False, True])
    monkeypatch.setattr(
        credential_vault_cli,
        "_confirm_console_show",
        lambda: next(confirmations),
    )

    def capture_console_buffer(value):
        shown_secret.append((value.readonly, bytes(value)))
        retained_view.append(value)

    monkeypatch.setattr(
        credential_vault_cli,
        "_write_secret_console",
        capture_console_buffer,
    )

    with pytest.raises(VaultAuthorizationError):
        reveal_interactive(
            vault,
            metadata.credential_id,
            output_fn=denied_output.append,
        )
    assert "synthetic-password-0042" not in repr(denied_output)
    assert shown_secret == []

    reveal_interactive(
        vault,
        metadata.credential_id,
        output_fn=shown_output.append,
    )
    assert shown_secret == [
        (False, "synthetic-password-0042".encode("utf-16-le"))
    ]
    assert bytes(retained_view[0]) == bytes(len(retained_view[0]))


@pytest.mark.skipif(__import__("os").name == "nt", reason="non-Windows behavior")
def test_hidden_secret_reader_fails_closed_off_windows():
    with pytest.raises(OSError, match="only on Windows"):
        read_hidden_secret()


@pytest.mark.skipif(__import__("os").name != "nt", reason="requires Windows WCHAR layout")
def test_hidden_secret_reader_disables_echo_and_returns_mutable_utf16(monkeypatch):
    import ctypes
    import os
    from ctypes import wintypes

    from aios_core.security import credential_vault_cli

    mode_calls = []

    class FakeFunction:
        def __init__(self, callback):
            self.callback = callback
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.callback(*args)

    def get_std_handle(value):
        assert value == 0xFFFFFFF6
        return 123

    def get_console_mode(_handle, output):
        ctypes.cast(output, ctypes.POINTER(wintypes.DWORD)).contents.value = 0x0007
        return 1

    def set_console_mode(_handle, mode):
        mode_calls.append(mode)
        return 1

    def read_console(_handle, output, _capacity, chars_read, _control):
        typed = "synthetic-password-0042\r\n"
        source = ctypes.create_unicode_buffer(typed)
        ctypes.memmove(
            ctypes.cast(output, ctypes.c_void_p).value,
            ctypes.addressof(source),
            len(typed) * ctypes.sizeof(wintypes.WCHAR),
        )
        ctypes.cast(
            chars_read,
            ctypes.POINTER(wintypes.DWORD),
        ).contents.value = len(typed)
        return 1

    class FakeKernel32:
        GetStdHandle = FakeFunction(get_std_handle)
        GetConsoleMode = FakeFunction(get_console_mode)
        SetConsoleMode = FakeFunction(set_console_mode)
        ReadConsoleW = FakeFunction(read_console)

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda *_args, **_kwargs: FakeKernel32,
        raising=False,
    )
    console_writes = []
    monkeypatch.setattr(
        credential_vault_cli,
        "_write_console",
        console_writes.append,
    )

    secret = credential_vault_cli.read_hidden_secret("Password: ")

    assert console_writes == ["Password: ", "\n"]
    assert secret == bytearray("synthetic-password-0042".encode("utf-16-le"))
    assert mode_calls == [0x0003, 0x0007]
    for index in range(len(secret)):
        secret[index] = 0


@pytest.mark.skipif(__import__("os").name == "nt", reason="non-Windows behavior")
def test_console_output_fails_closed_off_windows():
    with pytest.raises(OSError, match="interactive Windows console"):
        _write_console("synthetic-output")

def test_reveal_defaults_to_console_only_output():
    import inspect

    from aios_core.security.credential_vault_cli import _write_console

    default_output = inspect.signature(reveal_interactive).parameters["output_fn"].default
    assert default_output is _write_console



def test_secret_console_writer_requires_writable_utf16_buffer():
    from aios_core.security.credential_vault_cli import _write_secret_console

    with pytest.raises(ValueError, match="writable UTF-16LE"):
        _write_secret_console(memoryview(b"synthetic"))



@pytest.mark.skipif(__import__("os").name == "nt", reason="non-Windows behavior")
def test_console_confirmation_fails_closed_off_windows():
    from aios_core.security.credential_vault_cli import _confirm_console_show

    with pytest.raises(OSError, match="interactive Windows console"):
        _confirm_console_show()


def test_reveal_does_not_accept_injected_confirmation_or_secret_sink():
    import inspect

    from aios_core.security.credential_vault_cli import reveal_interactive

    parameters = inspect.signature(reveal_interactive).parameters
    assert "input_fn" not in parameters
    assert "secret_output_fn" not in parameters


def test_enrollment_does_not_accept_injected_secret_reader():
    import inspect

    from aios_core.security.credential_vault_cli import enroll_interactive

    parameters = inspect.signature(enroll_interactive).parameters
    assert "secret_reader" not in parameters


@pytest.mark.parametrize(
    ("typed_value", "expected"),
    [
        ("SHOW\r\n", True),
        ("NO\r\n", False),
        ("synthetic-password-0042\r\n", False),
    ],
)
def test_console_confirmation_compares_mutable_buffer_without_string_decode(
    monkeypatch, typed_value, expected
):
    import ctypes
    import os
    from ctypes import wintypes

    from aios_core.security import credential_vault_cli

    native_buffers = []
    mode_calls = []

    class FakeFunction:
        def __init__(self, callback):
            self.callback = callback
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.callback(*args)

    def get_std_handle(_kind):
        return 10

    def get_console_mode(_handle, output):
        ctypes.cast(output, ctypes.POINTER(wintypes.DWORD)).contents.value = 0x0007
        return 1

    def set_console_mode(_handle, mode):
        mode_calls.append(mode)
        return 1

    original_create = ctypes.create_unicode_buffer

    def read_console(_handle, output, _capacity, chars_read, _control):
        source = original_create(typed_value)
        count = len(typed_value)
        ctypes.memmove(
            ctypes.cast(output, ctypes.c_void_p).value,
            ctypes.addressof(source),
            count * ctypes.sizeof(wintypes.WCHAR),
        )
        ctypes.cast(chars_read, ctypes.POINTER(wintypes.DWORD)).contents.value = count
        ctypes.memset(ctypes.addressof(source), 0, ctypes.sizeof(source))
        return 1

    class FakeKernel32:
        GetStdHandle = FakeFunction(get_std_handle)
        GetConsoleMode = FakeFunction(get_console_mode)
        SetConsoleMode = FakeFunction(set_console_mode)
        ReadConsoleW = FakeFunction(read_console)

    original_create = ctypes.create_unicode_buffer

    def capture_buffer(*args, **kwargs):
        buffer = original_create(*args, **kwargs)
        native_buffers.append(buffer)
        return buffer

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: FakeKernel32, raising=False)
    monkeypatch.setattr(ctypes, "create_unicode_buffer", capture_buffer)
    console_writes = []
    monkeypatch.setattr(credential_vault_cli, "_write_console", console_writes.append)

    assert credential_vault_cli._confirm_console_show() is expected
    assert console_writes == ["\n"]
    assert native_buffers
    assert all(item[index] == "\x00" for item in native_buffers for index in range(len(item)))



def test_console_code_unit_reads_numeric_units_without_string_conversion():
    import ctypes

    from aios_core.security.credential_vault_cli import _console_code_unit

    buffer = ctypes.create_unicode_buffer("SHOW\r\n")
    assert [_console_code_unit(buffer, index) for index in range(4)] == [
        0x0053, 0x0048, 0x004F, 0x0057
    ]
    assert _console_code_unit(buffer, 4) == 0x000D
    assert _console_code_unit(buffer, 5) == 0x000A



def test_cli_requires_world_database_path(monkeypatch):
    monkeypatch.delenv("AIOS_WORLD_DB", raising=False)
    with pytest.raises(SystemExit) as error:
        main(["list"])
    assert error.value.code == 2


def test_cli_accepts_explicit_world_database_path(monkeypatch, tmp_path):
    from aios_core.security import credential_vault_cli

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))
    created = []
    class FakeVault:
        def __init__(self, path, *, world_db_path):
            created.append((path, world_db_path))

    monkeypatch.setattr(credential_vault_cli, "CredentialVault", FakeVault)
    monkeypatch.setattr(credential_vault_cli, "list_interactive", lambda _vault: None)
    world_path = tmp_path / "world.sqlite"
    assert main(["--world-db", str(world_path), "list"]) == 0
    assert len(created) == 1
    assert created[0][1] == str(world_path)
