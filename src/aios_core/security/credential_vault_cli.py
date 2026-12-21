"""Trusted local console flows for enrolling and revealing vault credentials.

This module is intentionally Windows-console-only for password entry. It disables
console echo and returns a mutable UTF-16LE byte buffer directly to the vault. It
never routes password material through AIOS chat, prompts, World storage, or logs.

The CLI is an operator-facing local boundary, not a model tool or a general-purpose
password API. Command arguments contain credential identifiers only; secret bytes
are read from the no-echo console path and handed directly to the vault.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
from typing import Callable, Sequence

from .credential_vault import (
    CredentialMetadata,
    CredentialVault,
    VaultAuthorizationError,
)


def default_vault_path() -> Path:
    """Return a per-user local path outside the AIOS World database."""

    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is required for the Windows credential vault")
    return Path(local_app_data) / "AIOS" / "CredentialVault" / "credentials.sqlite"


def _wipe(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0


def _console_code_unit(buffer: ctypes.Array, index: int) -> int:
    """Read one WCHAR as an integer without materializing a Python string."""

    width = ctypes.sizeof(wintypes.WCHAR)
    if width == 2:
        unit_type = ctypes.c_uint16
    elif width == 4:
        # The 4-byte form keeps fake-console tests portable on non-Windows hosts.
        unit_type = ctypes.c_uint32
    else:
        raise OSError("unsupported Windows console WCHAR width")
    return int(unit_type.from_address(ctypes.addressof(buffer) + index * width).value)


def _write_console(text: str) -> None:
    """Write only to an attached Windows console; never fall back to redirected stdout."""

    if os.name != "nt":
        raise OSError("credential display requires an interactive Windows console")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.WriteConsoleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.WriteConsoleW.restype = wintypes.BOOL

    stdout_handle = kernel32.GetStdHandle(0xFFFFFFF5)  # STD_OUTPUT_HANDLE
    mode = wintypes.DWORD()
    if not stdout_handle or not kernel32.GetConsoleMode(stdout_handle, ctypes.byref(mode)):
        raise OSError("credential display requires an attached Windows console")
    written = wintypes.DWORD()
    if not kernel32.WriteConsoleW(
        stdout_handle, text, len(text), ctypes.byref(written), None
    ) or written.value != len(text):
        raise ctypes.WinError(ctypes.get_last_error())


def read_hidden_secret(prompt: str = "Password: ") -> bytearray:
    """Read a password from a Windows console with echo disabled.

    The returned bytes are UTF-16LE, matching the Windows console's native WCHAR
    representation. The temporary native input buffer is wiped before returning.
    """

    if os.name != "nt":
        raise OSError("hidden credential entry is available only on Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetConsoleMode.restype = wintypes.BOOL
    kernel32.ReadConsoleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadConsoleW.restype = wintypes.BOOL

    stdin_handle = kernel32.GetStdHandle(0xFFFFFFF6)  # STD_INPUT_HANDLE
    if not stdin_handle:
        raise ctypes.WinError(ctypes.get_last_error())

    original_mode = wintypes.DWORD()
    if not kernel32.GetConsoleMode(stdin_handle, ctypes.byref(original_mode)):
        raise OSError("password input requires an interactive Windows console")

    no_echo_mode = original_mode.value & ~0x0004  # ENABLE_ECHO_INPUT
    if not kernel32.SetConsoleMode(stdin_handle, no_echo_mode):
        raise ctypes.WinError(ctypes.get_last_error())

    buffer: ctypes.Array | None = None
    chars_read = wintypes.DWORD()
    secret = bytearray()
    try:
        # Buffer allocation is inside the protected scope: even allocation failure
        # must restore console echo to its exact original mode.
        buffer = ctypes.create_unicode_buffer(2048)
        _write_console(prompt)
        if not kernel32.ReadConsoleW(
            stdin_handle,
            ctypes.cast(buffer, wintypes.LPWSTR),
            len(buffer) - 1,
            ctypes.byref(chars_read),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        char_count = int(chars_read.value)
        if char_count > len(buffer) - 1:
            raise ValueError("Windows console returned an invalid password length")
        while char_count and _console_code_unit(buffer, char_count - 1) in (0x0D, 0x0A):
            char_count -= 1
        if char_count == 0:
            raise ValueError("password must not be empty")
        if char_count >= len(buffer) - 1:
            raise ValueError("password exceeds the hidden console input limit")

        byte_count = char_count * ctypes.sizeof(wintypes.WCHAR)
        secret = bytearray(byte_count)
        destination = (ctypes.c_ubyte * byte_count).from_buffer(secret)
        ctypes.memmove(destination, ctypes.addressof(buffer), byte_count)
        return secret
    except BaseException:
        _wipe(secret)
        raise
    finally:
        try:
            try:
                if buffer is not None:
                    ctypes.memset(ctypes.addressof(buffer), 0, ctypes.sizeof(buffer))
            except BaseException:
                _wipe(secret)
                raise
        finally:
            try:
                if not kernel32.SetConsoleMode(stdin_handle, original_mode.value):
                    raise ctypes.WinError(ctypes.get_last_error())
            except BaseException:
                # Do not return a captured password when restoring terminal echo
                # failed; the pending return value must be wiped before propagating.
                _wipe(secret)
                raise
            finally:
                try:
                    _write_console("\n")
                except BaseException:
                    # A late output failure must not strand a pending return value.
                    _wipe(secret)
                    raise



def enroll_interactive(
    vault: CredentialVault,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = _write_console,
) -> CredentialMetadata:
    """Collect platform/account normally and password only through hidden capture."""

    platform = input_fn("Platform: ").strip()
    account = input_fn("Account: ").strip()
    secret = read_hidden_secret("Password (hidden): ")
    if not isinstance(secret, bytearray) or not secret:
        if isinstance(secret, bytearray):
            _wipe(secret)
        raise TypeError("secret reader must return a non-empty bytearray")
    try:
        metadata = vault.enroll(
            platform=platform,
            account=account,
            secret=secret,
        )
    finally:
        _wipe(secret)
    output_fn(
        f"Credential enrolled: {metadata.platform} / {metadata.account} "
        f"({metadata.credential_id})"
    )
    return metadata


def list_interactive(
    vault: CredentialVault,
    *,
    output_fn: Callable[[str], None] = print,
) -> tuple[CredentialMetadata, ...]:
    """List metadata only; this function has no path to plaintext secrets."""

    items = vault.list_metadata()
    for item in items:
        output_fn(
            f"{item.credential_id} | {item.platform} | {item.account} | "
            f"updated {item.updated_at}"
        )
    return items


def _write_secret_console(secret: memoryview) -> None:
    """Write UTF-16LE secret bytes directly from the mutable vault buffer.

    Do not decode to a Python str or create an immutable bytes copy. The memoryview
    must be writable and is valid only for this synchronous console operation.
    """

    if secret.readonly or len(secret) == 0 or len(secret) % 2:
        raise ValueError("secret must be a non-empty writable UTF-16LE buffer")
    if os.name != "nt":
        raise OSError("credential display requires an interactive Windows console")

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.WriteConsoleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.WriteConsoleW.restype = wintypes.BOOL

    stdout_handle = kernel32.GetStdHandle(0xFFFFFFF5)
    mode = wintypes.DWORD()
    if not stdout_handle or not kernel32.GetConsoleMode(stdout_handle, ctypes.byref(mode)):
        raise OSError("credential display requires an attached Windows console")

    native_buffer = (ctypes.c_ubyte * len(secret)).from_buffer(secret)
    text_pointer = ctypes.cast(native_buffer, wintypes.LPCWSTR)
    written = wintypes.DWORD()
    if not kernel32.WriteConsoleW(
        stdout_handle, text_pointer, len(secret) // 2, ctypes.byref(written), None
    ) or written.value != len(secret) // 2:
        raise ctypes.WinError(ctypes.get_last_error())


def _confirm_console_show() -> bool:
    """Read a fresh no-echo SHOW confirmation from an attached Windows console."""

    if os.name != "nt":
        raise OSError("credential confirmation requires an interactive Windows console")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetConsoleMode.restype = wintypes.BOOL
    kernel32.ReadConsoleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadConsoleW.restype = wintypes.BOOL

    stdin_handle = kernel32.GetStdHandle(0xFFFFFFF6)
    mode = wintypes.DWORD()
    if not stdin_handle or not kernel32.GetConsoleMode(stdin_handle, ctypes.byref(mode)):
        raise OSError("credential confirmation requires an attached Windows console")

    _write_console("Type SHOW to reveal this credential once: ")
    no_echo_mode = mode.value & ~0x0004  # ENABLE_ECHO_INPUT
    if not kernel32.SetConsoleMode(stdin_handle, no_echo_mode):
        raise ctypes.WinError(ctypes.get_last_error())

    buffer: ctypes.Array | None = None
    try:
        buffer = ctypes.create_unicode_buffer(32)
        chars_read = wintypes.DWORD()
        if not kernel32.ReadConsoleW(
            stdin_handle,
            ctypes.cast(buffer, wintypes.LPWSTR),
            len(buffer) - 1,
            ctypes.byref(chars_read),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        char_count = int(chars_read.value)
        if char_count > len(buffer) - 1:
            return False
        while char_count and _console_code_unit(buffer, char_count - 1) in (0x0D, 0x0A):
            char_count -= 1
        # Compare raw WCHAR code units. Even a mistyped password is never turned
        # into a Python string or one-character string objects.
        expected = (0x0053, 0x0048, 0x004F, 0x0057)  # SHOW
        return char_count == len(expected) and all(
            _console_code_unit(buffer, index) == expected[index]
            for index in range(len(expected))
        )
    finally:
        try:
            if buffer is not None:
                ctypes.memset(ctypes.addressof(buffer), 0, ctypes.sizeof(buffer))
        finally:
            try:
                if not kernel32.SetConsoleMode(stdin_handle, mode.value):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _write_console("\\n")


def reveal_interactive(
    vault: CredentialVault,
    credential_id: str,
    *,
    output_fn: Callable[[str], None] = _write_console,
) -> None:
    """Require trusted console confirmation and write directly to that console."""

    def authorize(item: CredentialMetadata) -> bool:
        output_fn(f"Credential: {item.platform} / {item.account}")
        return _confirm_console_show()

    vault.display_to_user(
        credential_id,
        authorize_display=authorize,
        display_secret=_write_secret_console,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local Windows credential-vault console (secrets never enter AIOS chat)."
    )
    parser.add_argument("--db", default=None, help="Vault database path")
    parser.add_argument("--world-db", default=os.environ.get("AIOS_WORLD_DB"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("enroll", help="Enroll a credential using hidden password input")
    commands.add_parser("list", help="List credential metadata only")
    reveal = commands.add_parser("reveal", help="Reveal one credential after explicit confirmation")
    reveal.add_argument("credential_id")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not isinstance(args.world_db, str) or not args.world_db.strip():
        parser.error(
            "AIOS World database path is required; set AIOS_WORLD_DB or pass --world-db"
        )
    db_path = Path(args.db).expanduser() if args.db else default_vault_path()
    vault = CredentialVault(
        db_path,
        world_db_path=args.world_db,
    )
    if args.command == "enroll":
        enroll_interactive(vault)
    elif args.command == "list":
        list_interactive(vault)
    elif args.command == "reveal":
        reveal_interactive(vault, args.credential_id)
    else:
        raise AssertionError("unreachable command")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
