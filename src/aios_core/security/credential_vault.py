"""Local-only credential vault; secrets never enter the AIOS World or model APIs.

The vault stores only DPAPI-protected secret bytes. Its public API deliberately has
no method that returns a decrypted credential: display is a callback-only operation
which requires a fresh trusted-UI authorization decision on every invocation.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
import re
from pathlib import Path
import sqlite3
import stat
from typing import Callable, Protocol
from uuid import uuid4



class VaultError(RuntimeError):
    """Credential vault storage or cryptographic operation failed."""




_CREDENTIAL_METADATA_PATTERNS = (
    re.compile(
        r"\b(?:password|passwd|passphrase|api[\s_-]*key|access[\s_-]*token|"
        r"refresh[\s_-]*token|recovery[\s_-]*code|private[\s_-]*key|"
        r"client[\s_-]*secret|authorization|cookie|secret|credential|密码|密碼|口令|API密钥|API金鑰|访问令牌|存取權杖|恢复码|私钥)\b"
        r"\s*(?:is\b|=|:|：|是|为|為)\s*"
        r"(?:\"[^\"\r\n]{4,}\"|'[^'\r\n]{4,}'|[^\s,;，；\"']{4,})",
        re.IGNORECASE,
    ),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s?#:@]+:[^/\s?#@]+@", re.IGNORECASE),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.IGNORECASE),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
        r"xox[baprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{30,}|"
        r"AKIA[0-9A-Z]{16}|nvapi-[A-Za-z0-9_-]{16,}|"
        r"sk_(?:live|test)_[A-Za-z0-9]{16,})\b"
    ),
)


def _reject_credential_metadata(value: str) -> None:
    """Reject high-confidence credential strings before plaintext metadata storage."""

    if any(pattern.search(value) is not None for pattern in _CREDENTIAL_METADATA_PATTERNS):
        raise VaultError("credential-like material cannot be stored as Vault metadata")


class VaultAuthorizationError(VaultError):
    """The trusted local UI did not authorize a credential display."""


class SecretProtector(Protocol):
    def protect(self, plaintext: bytearray) -> bytes: ...
    def unprotect(self, ciphertext: bytes) -> bytearray: ...


@dataclass(frozen=True, slots=True)
class CredentialMetadata:
    credential_id: str
    platform: str
    account: str
    created_at: str
    updated_at: str


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _wipe_bytearray(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0


class WindowsDPAPIProtector:
    """Current-Windows-user DPAPI protection; no adjacent plaintext key file."""

    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Windows DPAPI is available only on Windows")
        self._crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob), wintypes.LPCWSTR,
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptProtectData.restype = wintypes.BOOL
        self._crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        self._crypt32.CryptUnprotectData.restype = wintypes.BOOL
        self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self._kernel32.LocalFree.restype = ctypes.c_void_p

    def _local_free(self, pointer: object) -> None:
        """Release a LocalAlloc buffer and fail closed if LocalFree reports failure."""

        remaining = self._kernel32.LocalFree(ctypes.cast(pointer, ctypes.c_void_p))
        if remaining:
            raise ctypes.WinError(ctypes.get_last_error())

    @staticmethod
    def _input_blob(value: bytes | bytearray) -> tuple[_DataBlob, ctypes.Array]:
        if not value:
            raise ValueError("secret payload must not be empty")
        buffer = ctypes.create_string_buffer(len(value))
        try:
            if isinstance(value, bytearray):
                source = (ctypes.c_ubyte * len(value)).from_buffer(value)
                ctypes.memmove(buffer, source, len(value))
            else:
                ctypes.memmove(buffer, value, len(value))
            blob = _DataBlob(
                len(value),
                ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)),
            )
            return blob, buffer
        except BaseException:
            # The native staging copy may already contain plaintext if copying
            # fails; clear it before releasing the Python-owned buffer.
            ctypes.memset(buffer, 0, ctypes.sizeof(buffer))
            raise

    def _output_bytes(self, output: _DataBlob, *, wipe: bool) -> bytearray:
        if not output.pbData or output.cbData < 1:
            raise VaultError("Windows DPAPI returned an empty payload")
        result: bytearray | None = None
        completed = False
        try:
            # Allocation and copy are both inside the cleanup scope. If either
            # fails, the DPAPI-owned output is still wiped/freed in the finally.
            result = bytearray(output.cbData)
            ctypes.memmove(
                (ctypes.c_ubyte * len(result)).from_buffer(result),
                output.pbData,
                len(result),
            )
            pointer = output.pbData
            size = int(output.cbData)
            # Detach before LocalFree: never attempt a second free after an error.
            output.pbData = ctypes.POINTER(ctypes.c_ubyte)()
            output.cbData = 0
            try:
                if wipe:
                    ctypes.memset(pointer, 0, size)
            finally:
                self._local_free(pointer)
            completed = True
            return result
        finally:
            try:
                if wipe and not completed and result is not None:
                    _wipe_bytearray(result)
            finally:
                if output.pbData:
                    pointer = output.pbData
                    size = int(output.cbData)
                    output.pbData = ctypes.POINTER(ctypes.c_ubyte)()
                    output.cbData = 0
                    try:
                        if wipe:
                            ctypes.memset(pointer, 0, size)
                    finally:
                        self._local_free(pointer)

    def protect(self, plaintext: bytearray) -> bytes:
        input_buffer: ctypes.Array | None = None
        output = _DataBlob()
        try:
            # Include input preparation in the wipe scope. Even a failed native
            # allocation/copy consumes and clears the caller's plaintext buffer.
            input_blob, input_buffer = self._input_blob(plaintext)
            ok = self._crypt32.CryptProtectData(
                ctypes.byref(input_blob),
                "AIOS Local Credential Vault",
                None, None, None,
                self._CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(output),
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            protected = self._output_bytes(output, wipe=False)
            try:
                return bytes(protected)
            finally:
                _wipe_bytearray(protected)
        finally:
            try:
                _wipe_bytearray(plaintext)
            finally:
                try:
                    if input_buffer is not None:
                        ctypes.memset(input_buffer, 0, ctypes.sizeof(input_buffer))
                finally:
                    if output.pbData:
                        pointer = output.pbData
                        size = int(output.cbData)
                        output.pbData = ctypes.POINTER(ctypes.c_ubyte)()
                        output.cbData = 0
                        try:
                            if size > 0:
                                ctypes.memset(pointer, 0, size)
                        finally:
                            self._local_free(pointer)

    def unprotect(self, ciphertext: bytes) -> bytearray:
        input_blob, input_buffer = self._input_blob(ciphertext)
        output = _DataBlob()
        description = wintypes.LPWSTR()
        plaintext: bytearray | None = None
        try:
            try:
                ok = self._crypt32.CryptUnprotectData(
                    ctypes.byref(input_blob),
                    ctypes.byref(description),
                    None, None, None,
                    self._CRYPTPROTECT_UI_FORBIDDEN,
                    ctypes.byref(output),
                )
                if not ok:
                    raise ctypes.WinError(ctypes.get_last_error())
                plaintext = self._output_bytes(output, wipe=True)
            finally:
                try:
                    ctypes.memset(input_buffer, 0, ctypes.sizeof(input_buffer))
                finally:
                    try:
                        if output.pbData:
                            pointer = output.pbData
                            size = int(output.cbData)
                            output.pbData = ctypes.POINTER(ctypes.c_ubyte)()
                            output.cbData = 0
                            try:
                                ctypes.memset(pointer, 0, size)
                            finally:
                                self._local_free(pointer)
                    finally:
                        if description:
                            self._local_free(description)
            return plaintext
        except BaseException:
            # If any cleanup fails after a successful decrypt, don't let a pending
            # return value escape while the Python-owned plaintext remains intact.
            if plaintext is not None:
                _wipe_bytearray(plaintext)
            raise


class CredentialVault:
    """Encrypted local vault with no model-facing secret retrieval method.

    `authorize_display` and `display_secret` must be supplied by a trusted local UI,
    never by a model tool, prompt callback, or remote API. The secret is exposed only
    as a temporary memoryview during that synchronous display callback and is wiped
    immediately afterwards. The callback must not persist, log, or forward it.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        protector: SecretProtector | None = None,
        world_db_path: str | Path,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        requested_path = Path(path).expanduser()
        # Resolve the parent but preserve the final path component so lstat/O_NOFOLLOW
        # can reject a symlink instead of silently operating on its target.
        self.path = requested_path.parent.resolve() / requested_path.name
        if not str(world_db_path).strip():
            raise ValueError("world_db_path must identify the AIOS World database")
        requested_world_path = Path(world_db_path).expanduser()
        # Compare names before strict resolution so passing the same not-yet-created
        # path for Vault and World is rejected without creating either file.
        self._world_db_path = requested_world_path.resolve()
        if self.path == self._world_db_path:
            raise ValueError("credential vault must not share the AIOS World database")
        try:
            world_info = requested_world_path.stat()
        except OSError as exc:
            raise ValueError(
                "world_db_path must identify an existing regular AIOS World database file"
            ) from exc
        if not stat.S_ISREG(world_info.st_mode):
            raise ValueError(
                "world_db_path must identify an existing regular AIOS World database file"
            )
        self._world_db_path = requested_world_path.resolve(strict=True)
        try:
            pinned_world_info = self._world_db_path.stat()
        except OSError as exc:
            raise ValueError("world_db_path must remain an existing regular AIOS World database file") from exc
        if not stat.S_ISREG(pinned_world_info.st_mode):
            raise ValueError("world_db_path must identify an existing regular AIOS World database file")
        self._world_db_identity = (
            int(pinned_world_info.st_dev),
            int(pinned_world_info.st_ino),
        )
        self._assert_vault_file_identity()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._harden_local_permissions()
        self._vault_file_identity: tuple[int, int] | None = None
        if os.name == "posix":
            identity_fd = self._open_vault_identity_descriptor()
            try:
                identity_info = os.fstat(identity_fd)
                self._verify_vault_descriptor(identity_fd)
                self._vault_file_identity = (
                    int(identity_info.st_dev),
                    int(identity_info.st_ino),
                )
            finally:
                os.close(identity_fd)
        self._protector = protector if protector is not None else WindowsDPAPIProtector()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS credentials (
                    credential_id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    account TEXT NOT NULL,
                    protected_secret BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    credential_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                )
                """
            )

    def _assert_vault_file_identity(self) -> None:
        """Reject World aliases, symlinks, non-regular files and multiply-linked files."""

        try:
            world_info = self._world_db_path.stat()
            expected_world_identity = getattr(self, "_world_db_identity", None)
            if expected_world_identity is not None and (
                int(world_info.st_dev), int(world_info.st_ino)
            ) != expected_world_identity:
                raise VaultError("AIOS World database identity changed since Vault initialization")
            if self.path == self._world_db_path:
                raise ValueError("credential vault must not share the AIOS World database")
            path_exists = os.path.lexists(self.path)
            if (
                path_exists
                and self._world_db_path.exists()
                and os.path.samefile(self.path, self._world_db_path)
            ):
                raise ValueError("credential vault must not share the AIOS World database")
            if path_exists:
                info = self.path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise VaultError("credential-vault path must be a regular non-symlink file")
                if info.st_nlink != 1:
                    raise VaultError("credential-vault database must not have hard-link aliases")
        except OSError as exc:
            raise VaultError(
                "could not verify credential-vault file identity and link count"
            ) from exc

    def _harden_local_permissions(self) -> None:
        """Restrict Vault files without following a replaceable final path component."""

        self._assert_vault_file_identity()
        if os.name == "nt":
            return
        descriptor: int | None = None
        try:
            owner_uid = os.geteuid()
            parent_info = self.path.parent.stat()
            if parent_info.st_uid != owner_uid or stat.S_IMODE(parent_info.st_mode) != 0o700:
                raise VaultError(
                    "credential-vault directory must be owned by the current user at mode 0700"
                )
            if not os.path.lexists(self.path):
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                flags |= getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(self.path, flags, 0o600)
                os.close(descriptor)
                descriptor = None

            # Open the existing inode itself without following a symlink, verify
            # its identity/link count from the descriptor, and chmod that inode.
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_CLOEXEC", 0)
            descriptor = os.open(self.path, flags)
            opened = os.fstat(descriptor)
            named = self.path.lstat()
            if opened.st_uid != owner_uid:
                raise VaultError("credential-vault database must be owned by the current user")
            if not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(named.st_mode):
                raise VaultError("credential-vault path must be a regular non-symlink file")
            if opened.st_nlink != 1 or named.st_nlink != 1:
                raise VaultError("credential-vault database must not have hard-link aliases")
            if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
                raise VaultError("credential-vault path changed during permission verification")
            os.fchmod(descriptor, 0o600)
        except OSError as exc:
            raise VaultError("could not restrict local credential-vault permissions") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _open_vault_identity_descriptor(self) -> int:
        """Open the initialized Vault inode without following a final symlink."""

        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_CLOEXEC", 0)
        try:
            return os.open(self.path, flags)
        except OSError as exc:
            raise VaultError("could not capture credential-vault database identity") from exc

    def _verify_vault_descriptor(self, descriptor: int) -> None:
        """Verify SQLite's pinned inode still matches the sole Vault pathname."""

        try:
            opened = os.fstat(descriptor)
            named = self.path.lstat()
            parent = self.path.parent.stat()
            world = self._world_db_path.stat()
            owner_uid = os.geteuid()
        except OSError as exc:
            raise VaultError("could not verify pinned credential-vault file identity and permissions") from exc

        expected_world_identity = getattr(self, "_world_db_identity", None)
        if expected_world_identity is not None and (
            int(world.st_dev), int(world.st_ino)
        ) != expected_world_identity:
            raise VaultError("AIOS World database identity changed since Vault initialization")
        if opened.st_uid != owner_uid or named.st_uid != owner_uid:
            raise VaultError("credential-vault database must be owned by the current user")
        if stat.S_IMODE(opened.st_mode) != 0o600 or stat.S_IMODE(named.st_mode) != 0o600:
            raise VaultError("credential-vault database permissions must remain 0600")
        if parent.st_uid != owner_uid or stat.S_IMODE(parent.st_mode) != 0o700:
            raise VaultError("credential-vault directory must remain owned and private at mode 0700")
        if not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(named.st_mode):
            raise VaultError("credential-vault path must remain a regular non-symlink file")
        if opened.st_nlink != 1 or named.st_nlink != 1:
            raise VaultError("credential-vault database must not have hard-link aliases")
        if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
            raise VaultError("credential-vault path changed while SQLite connection was active")
        expected_identity = getattr(self, "_vault_file_identity", None)
        if expected_identity is not None and (opened.st_dev, opened.st_ino) != expected_identity:
            raise VaultError("credential-vault database inode changed since initialization")
        if (opened.st_dev, opened.st_ino) == (world.st_dev, world.st_ino):
            raise VaultError("credential vault must not share the AIOS World database")

    def _open_pinned_vault_descriptor(self) -> int:
        """Open the Vault inode without following a replaceable path component."""

        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(self.path, flags)
        except OSError as exc:
            raise VaultError("could not pin credential-vault database inode") from exc
        try:
            self._verify_vault_descriptor(descriptor)
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _sqlite_descriptor_uri(descriptor: int) -> str:
        """Return a stable SQLite URI for the already-open descriptor."""

        for root in ("/proc/self/fd", "/dev/fd"):
            if os.path.isdir(root):
                return f"file:{root}/{descriptor}?mode=rw"
        raise VaultError(
            "this POSIX platform has no supported stable descriptor path for SQLite"
        )

    @contextmanager
    def _connect(self):
        descriptor: int | None = None
        connection: sqlite3.Connection | None = None
        try:
            if os.name == "posix":
                descriptor = self._open_pinned_vault_descriptor()
                database_uri = self._sqlite_descriptor_uri(descriptor)
                connection = sqlite3.connect(
                    database_uri,
                    uri=True,
                    timeout=10.0,
                )
                # SQLite is attached to the descriptor's inode, not the mutable
                # pathname. Verify that the canonical path has not been swapped.
                self._verify_vault_descriptor(descriptor)
            else:
                connection = sqlite3.connect(self.path, timeout=10.0)
                # Windows still needs a native SQLite VFS/handle binding to
                # provide equivalent descriptor pinning; keep fail-closed path
                # and link checks around the normal SQLite open for now.
                self._assert_vault_file_identity()

            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA secure_delete=ON")
            with connection:
                yield connection
        finally:
            try:
                if connection is not None:
                    connection.close()
            finally:
                if descriptor is not None:
                    try:
                        # Restrict the inode that was actually opened, even if
                        # its pathname was concurrently replaced.
                        os.fchmod(descriptor, 0o600)
                        self._verify_vault_descriptor(descriptor)
                    finally:
                        os.close(descriptor)
                # A failed POSIX descriptor open must remain fail-closed; do not
                # repair or chmod a path after identity verification has failed.

    def _now(self) -> str:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("vault clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _metadata(row: tuple[object, ...]) -> CredentialMetadata:
        return CredentialMetadata(
            credential_id=str(row[0]),
            platform=str(row[1]),
            account=str(row[2]),
            created_at=str(row[3]),
            updated_at=str(row[4]),
        )

    def _audit(self, connection: sqlite3.Connection, credential_id: str, action: str) -> None:
        connection.execute(
            "INSERT INTO audit_events (credential_id, action, occurred_at) VALUES (?, ?, ?)",
            (credential_id, action, self._now()),
        )

    def enroll(self, *, platform: str, account: str, secret: bytearray) -> CredentialMetadata:
        if not isinstance(secret, bytearray) or not secret:
            raise TypeError("secret must be a non-empty mutable bytearray")
        try:
            if not isinstance(platform, str) or not platform.strip():
                raise ValueError("platform must not be blank")
            if not isinstance(account, str) or not account.strip():
                raise ValueError("account must not be blank")
            # Platform and account are intentionally plaintext metadata. Apply the
            # same high-confidence credential guard before either value is stored.
            _reject_credential_metadata(platform)
            _reject_credential_metadata(account)
            credential_id = str(uuid4())
            now = self._now()
            protected = self._protector.protect(secret)
            if not isinstance(protected, bytes) or not protected:
                raise VaultError("secret protector returned an invalid ciphertext")
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO credentials
                    (credential_id, platform, account, protected_secret, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (credential_id, platform.strip(), account.strip(), protected, now, now),
                )
                self._audit(connection, credential_id, "enrolled")
        finally:
            # Rejection before DPAPI protection must not leave the caller's
            # mutable secret buffer populated.
            _wipe_bytearray(secret)
        return CredentialMetadata(credential_id, platform.strip(), account.strip(), now, now)

    def list_metadata(self) -> tuple[CredentialMetadata, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT credential_id, platform, account, created_at, updated_at
                FROM credentials ORDER BY platform COLLATE NOCASE, account COLLATE NOCASE
                """
            ).fetchall()
        return tuple(self._metadata(row) for row in rows)

    def display_to_user(
        self,
        credential_id: str,
        *,
        authorize_display: Callable[[CredentialMetadata], bool],
        display_secret: Callable[[memoryview], None],
    ) -> None:
        """Require fresh local authorization and display without returning plaintext."""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT credential_id, platform, account, created_at, updated_at
                FROM credentials WHERE credential_id = ?
                """,
                (credential_id,),
            ).fetchone()
        if row is None:
            raise KeyError("credential not found")
        metadata = self._metadata(row)
        if authorize_display(metadata) is not True:
            with self._connect() as connection:
                self._audit(connection, credential_id, "display_denied")
            raise VaultAuthorizationError("credential display was not authorized")

        # Re-read after the UI prompt: deletion while the prompt was open cancels reveal.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT protected_secret FROM credentials WHERE credential_id = ?",
                (credential_id,),
            ).fetchone()
            if row is None:
                raise KeyError("credential not found")
            ciphertext = bytes(row[0])
            self._audit(connection, credential_id, "display_authorized")

        try:
            secret = self._protector.unprotect(ciphertext)
            if not isinstance(secret, bytearray) or not secret:
                raise VaultError("secret protector returned an invalid plaintext buffer")
        except Exception:
            with self._connect() as connection:
                self._audit(connection, credential_id, "display_failed")
            raise
        try:
            display_secret(memoryview(secret))
            with self._connect() as connection:
                self._audit(connection, credential_id, "display_completed")
        except Exception:
            with self._connect() as connection:
                self._audit(connection, credential_id, "display_failed")
            raise
        finally:
            _wipe_bytearray(secret)

    def delete(self, credential_id: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM credentials WHERE credential_id = ?",
                (credential_id,),
            )
            if cursor.rowcount != 1:
                raise KeyError("credential not found")
            self._audit(connection, credential_id, "deleted")

    def audit_metadata(self) -> tuple[tuple[str, str, str], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT credential_id, action, occurred_at FROM audit_events ORDER BY audit_id"
            ).fetchall()
        return tuple((str(row[0]), str(row[1]), str(row[2])) for row in rows)
