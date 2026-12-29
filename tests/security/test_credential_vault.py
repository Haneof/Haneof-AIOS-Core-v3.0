from __future__ import annotations

from datetime import datetime, timezone
import os
import sqlite3

import pytest

from aios_core.security.credential_vault import (
    CredentialVault,
    VaultAuthorizationError,
    VaultError,
)



NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class ReversibleTestProtector:
    """Test-only stand-in; production default is Windows DPAPI."""

    def __init__(self):
        self.last_unprotected = None

    def protect(self, plaintext: bytearray) -> bytes:
        return bytes(reversed(plaintext))

    def unprotect(self, ciphertext: bytes) -> bytearray:
        self.last_unprotected = bytearray(reversed(ciphertext))
        return self.last_unprotected


def _vault(tmp_path):
    return CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=ReversibleTestProtector(),
        world_db_path=_world_database_path(tmp_path),
        clock=lambda: NOW,
    )


def _world_database_path(tmp_path):
    """Create a synthetic World database identity for isolated Vault tests."""

    path = tmp_path / "world.sqlite"
    if not path.exists():
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE synthetic_world_identity (marker TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO synthetic_world_identity(marker) VALUES (?)",
                ("synthetic-test-world",),
            )
    return path


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor pinning only")
def test_sqlite_connect_uses_pinned_inode_if_path_is_swapped_before_open(tmp_path, monkeypatch):
    import aios_core.security.credential_vault as vault_module

    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Synthetic",
        account="inode-race",
        secret=bytearray(b"synthetic-race-secret"),
    )
    original_path = vault.path
    displaced_path = original_path.with_name("credentials.pinned.sqlite")
    replacement_bytes = b"attacker-controlled-replacement"
    observed = {}

    original_uri = vault._sqlite_descriptor_uri

    def replace_path_after_descriptor_open(descriptor):
        original_path.replace(displaced_path)
        original_path.write_bytes(replacement_bytes)
        original_path.chmod(0o600)
        return original_uri(descriptor)

    real_connect = sqlite3.connect

    def observe_sqlite_open(database, *args, **kwargs):
        connection = real_connect(database, *args, **kwargs)
        observed["database_path"] = connection.execute(
            "PRAGMA database_list"
        ).fetchone()[2]
        observed["credential_count"] = connection.execute(
            "SELECT COUNT(*) FROM credentials"
        ).fetchone()[0]
        return connection

    monkeypatch.setattr(vault, "_sqlite_descriptor_uri", replace_path_after_descriptor_open)
    monkeypatch.setattr(vault_module.sqlite3, "connect", observe_sqlite_open)

    with pytest.raises(VaultError, match="path changed"):
        vault.list_metadata()

    assert os.path.samefile(observed["database_path"], displaced_path)
    assert observed["credential_count"] == 1
    assert original_path.read_bytes() == replacement_bytes
    assert metadata.credential_id


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor pinning only")
def test_vault_detects_path_replacement_after_inode_is_pinned(tmp_path):
    vault = _vault(tmp_path)
    descriptor = vault._open_pinned_vault_descriptor()
    original = vault.path
    displaced = original.with_name("credentials.displaced.sqlite")
    try:
        original.replace(displaced)
        original.write_bytes(b"attacker replacement")
        with pytest.raises(VaultError, match="path changed"):
            vault._verify_vault_descriptor(descriptor)
        assert os.fstat(descriptor).st_ino == displaced.stat().st_ino
        assert original.read_bytes() == b"attacker replacement"
    finally:
        os.close(descriptor)


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor pinning only")
def test_vault_rejects_database_replacement_between_connections(tmp_path):
    vault = _vault(tmp_path)
    original = vault.path
    displaced = original.with_name("credentials.original.sqlite")
    original_identity = (original.stat().st_dev, original.stat().st_ino)

    original.replace(displaced)
    original.write_bytes(b"synthetic replacement database")
    original.chmod(0o600)

    with pytest.raises(VaultError, match="inode changed since initialization"):
        vault.list_metadata()

    assert (displaced.stat().st_dev, displaced.stat().st_ino) == original_identity
    assert original.read_bytes() == b"synthetic replacement database"


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor pinning only")
def test_sqlite_descriptor_uri_opens_pinned_database(tmp_path):
    vault = _vault(tmp_path)
    descriptor = vault._open_pinned_vault_descriptor()
    try:
        uri = vault._sqlite_descriptor_uri(descriptor)
        connection = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            connection.execute("CREATE TABLE IF NOT EXISTS descriptor_probe (value TEXT)")
            connection.execute("INSERT INTO descriptor_probe VALUES ('pinned')")
            connection.commit()
        finally:
            connection.close()
        vault._verify_vault_descriptor(descriptor)
    finally:
        os.close(descriptor)


def test_vault_requires_existing_regular_world_database(tmp_path):
    vault_path = tmp_path / "private" / "credentials.sqlite"
    with pytest.raises(ValueError, match="existing regular AIOS World database"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=tmp_path / "missing-world.sqlite",
        )
    with pytest.raises(ValueError, match="existing regular AIOS World database"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=tmp_path,
        )
    assert not (tmp_path / "private").exists()


def test_vault_requires_explicit_world_database_identity(tmp_path):
    with pytest.raises(TypeError, match="world_db_path"):
        CredentialVault(
            tmp_path / "private" / "credentials.sqlite",
            protector=ReversibleTestProtector(),
        )
    with pytest.raises(ValueError, match="world_db_path"):
        CredentialVault(
            tmp_path / "private" / "credentials.sqlite",
            protector=ReversibleTestProtector(),
            world_db_path="",
        )
    assert not (tmp_path / "private").exists()


def test_enrollment_wipes_input_and_persists_only_protected_secret(tmp_path):
    vault = _vault(tmp_path)
    secret = bytearray(b"synthetic-secret-0042")

    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=secret,
    )

    assert secret == bytearray(len(secret))
    assert metadata.platform == "Example Service"
    assert metadata.account == "synthetic-user"
    with sqlite3.connect(vault.path) as connection:
        stored = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()[0]
    assert b"synthetic-secret-0042" not in stored
    assert stored == bytes(reversed(b"synthetic-secret-0042"))
    assert not hasattr(vault, "get_secret")
    assert not hasattr(vault, "read_secret")


@pytest.mark.parametrize(
    ("platform", "account"),
    [
        ("password: synthetic-password-0042", "synthetic-user"),
        ("Example Service", "Authorization: Bearer synthetic-token-value-0042"),
        ("Example Service", "https://synthetic-user:synthetic-password@example.invalid/private"),
        ("Bearer synthetic-bearer-token-value-0042", "synthetic-user"),
        ("Example Service", "eyJsyntheticHeader.eyJsyntheticPayload.syntheticSignature"),
        ("Example Service", "ghp_synthetic012345678901234567890123456789"),
        ("Example Service", "xoxb-synthetic-token-value-0042"),
        ("密码是synthetic-password-0042", "synthetic-user"),
        ("Example Service", "我的密码是synthetic-password-0042"),
        ("Example Service", "请不要保存我的口令：synthetic-passphrase-0042"),
        ("API密钥是synthetic-api-key-material-0042", "synthetic-user"),
        ("Example Service", "口令：synthetic-passphrase-0042"),
        ("Example Service", "私钥: synthetic-private-key-material-0042"),
        ("Example Service", "-----" + "BEGIN " + "DSA PRIVATE KEY" + "-----"),
        ("Example Service", "-----" + "BEGIN " + "ENCRYPTED PRIVATE KEY" + "-----"),
        ("Example Service", "-----" + "BEGIN " + "OPENSSH PRIVATE KEY" + "-----"),
        ("Example Service", "-----" + "BEGIN " + "PRIVATE KEY" + "-----"),
    ],
)
def test_enrollment_rejects_credential_material_in_plaintext_metadata(
    tmp_path, platform, account
):
    vault = _vault(tmp_path)
    secret = bytearray(b"synthetic-secret-that-must-be-wiped")

    with pytest.raises(VaultError, match="credential-like material"):
        vault.enroll(platform=platform, account=account, secret=secret)

    assert secret == bytearray(len(secret))
    assert vault.list_metadata() == ()


def test_enrollment_allows_non_secret_plaintext_metadata(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-credential-0042"),
    )
    assert metadata.platform == "Example Service"
    assert metadata.account == "synthetic-user"
    assert len(vault.list_metadata()) == 1


def test_enrollment_rejects_immutable_or_string_secrets(tmp_path):
    vault = _vault(tmp_path)
    with pytest.raises(TypeError, match="mutable bytearray"):
        vault.enroll(platform="Example", account="user", secret="plain-text")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="mutable bytearray"):
        vault.enroll(platform="Example", account="user", secret=b"plain-text")  # type: ignore[arg-type]


def test_display_requires_fresh_authorization_and_never_returns_secret(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )
    displayed = []
    authorization_calls = []

    def authorize(item):
        authorization_calls.append(item.credential_id)
        return True

    retained_views = []

    def display(buffer):
        assert not buffer.readonly
        displayed.append(bytes(buffer))
        retained_views.append(buffer)

    result = vault.display_to_user(
        metadata.credential_id,
        authorize_display=authorize,
        display_secret=display,
    )

    assert result is None
    assert displayed == [b"synthetic-secret-0042"]
    assert bytes(retained_views[0]) == bytes(len(retained_views[0]))
    assert authorization_calls == [metadata.credential_id]
    # The mutable buffer passed to the synchronous sink is wiped on return.
    assert vault._protector.last_unprotected == bytearray(len(b"synthetic-secret-0042"))
    assert [item[1] for item in vault.audit_metadata()] == [
        "enrolled",
        "display_authorized",
        "display_completed",
    ]


def test_denied_display_does_not_call_display_sink(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )
    displayed = []

    with pytest.raises(VaultAuthorizationError):
        vault.display_to_user(
            metadata.credential_id,
            authorize_display=lambda _item: False,
            display_secret=lambda value: displayed.append(bytes(value)),
        )

    assert displayed == []
    assert vault.audit_metadata()[-1][1] == "display_denied"


def test_each_display_invocation_requires_a_new_authorization(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )
    calls = []
    for _ in range(2):
        vault.display_to_user(
            metadata.credential_id,
            authorize_display=lambda item: calls.append(item.credential_id) or True,
            display_secret=lambda _value: None,
        )
    assert calls == [metadata.credential_id, metadata.credential_id]


def test_vault_rejects_hard_link_alias_to_world_database(tmp_path):
    world_path = tmp_path / "world.sqlite"
    world_path.write_bytes(b"synthetic-world-database")
    vault_directory = tmp_path / "private"
    vault_directory.mkdir(mode=0o700)
    vault_directory.chmod(0o700)
    vault_path = vault_directory / "vault.sqlite"
    try:
        os.link(world_path, vault_path)
    except OSError as exc:
        pytest.skip(f"hard links are unavailable on this filesystem: {exc}")

    original_world = world_path.read_bytes()
    original_mode = vault_path.stat().st_mode & 0o777
    with pytest.raises(ValueError, match="must not share"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=world_path,
        )

    assert world_path.read_bytes() == original_world
    assert vault_path.read_bytes() == original_world
    assert vault_path.stat().st_mode & 0o777 == original_mode



def test_vault_rejects_symlink_alias_to_world_database_without_modifying_target(tmp_path):
    world_path = tmp_path / "world.sqlite"
    world_path.write_bytes(b"synthetic-world-database")
    vault_directory = tmp_path / "private"
    vault_directory.mkdir(mode=0o700)
    vault_directory.chmod(0o700)
    vault_path = vault_directory / "vault.sqlite"
    try:
        vault_path.symlink_to(world_path)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable on this filesystem: {exc}")

    original_world = world_path.read_bytes()
    with pytest.raises(ValueError, match="must not share"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=world_path,
        )

    assert vault_path.is_symlink()
    assert world_path.read_bytes() == original_world
    assert vault_path.read_bytes() == original_world


def test_vault_rejects_symlink_to_non_world_file_without_touching_target(tmp_path):
    target = tmp_path / "ordinary.sqlite"
    target.write_bytes(b"synthetic-unrelated-database")
    original_mode = target.stat().st_mode & 0o777
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    alias = private / "vault.sqlite"
    try:
        alias.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable on this filesystem: {exc}")

    with pytest.raises(VaultError, match="regular non-symlink"):
        CredentialVault(
            alias,
            protector=ReversibleTestProtector(),
            world_db_path=_world_database_path(tmp_path),
        )

    assert alias.is_symlink()
    assert target.read_bytes() == b"synthetic-unrelated-database"
    assert target.stat().st_mode & 0o777 == original_mode

def test_vault_refuses_to_use_the_world_database_path_before_creating_files(tmp_path):
    world_path = tmp_path / "world.sqlite"
    with pytest.raises(ValueError, match="must not share"):
        CredentialVault(
            world_path,
            protector=ReversibleTestProtector(),
            world_db_path=world_path,
        )

    assert not world_path.exists()


def test_vault_audit_never_contains_secret_material(tmp_path):
    vault = _vault(tmp_path)
    vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )
    audit = repr(vault.audit_metadata())
    assert "synthetic-secret-0042" not in audit



@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI integration test")
def test_windows_dpapi_round_trip_uses_current_user_protection():
    from aios_core.security.credential_vault import WindowsDPAPIProtector

    protector = WindowsDPAPIProtector()
    plaintext = bytearray(b"synthetic-dpapi-secret")
    ciphertext = protector.protect(plaintext)
    assert plaintext == bytearray(len(plaintext))
    assert b"synthetic-dpapi-secret" not in ciphertext

    recovered = protector.unprotect(ciphertext)
    try:
        assert recovered == bytearray(b"synthetic-dpapi-secret")
    finally:
        for index in range(len(recovered)):
            recovered[index] = 0


def test_deletion_during_authorization_prompt_cancels_display(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )
    displayed = []

    def authorize(item):
        vault.delete(item.credential_id)
        return True

    with pytest.raises(KeyError, match="credential not found"):
        vault.display_to_user(
            metadata.credential_id,
            authorize_display=authorize,
            display_secret=lambda value: displayed.append(bytes(value)),
        )

    assert displayed == []
    assert vault.audit_metadata()[-1][1] == "deleted"


def test_deleted_credential_ciphertext_is_removed_from_database_pages(tmp_path):
    vault = _vault(tmp_path)
    # Large synthetic value forces SQLite to use overflow pages as well as the
    # table leaf page; checking only a short inline BLOB would miss residue there.
    secret_value = b"synthetic-delete-residue-marker-" + bytes(range(256)) * 64
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-delete-residue-check",
        secret=bytearray(secret_value),
    )

    with sqlite3.connect(vault.path) as connection:
        ciphertext = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]

    # Probe BLOB ranges beyond the first page so the assertion covers overflow data.
    probes = tuple(
        ciphertext[offset:offset + 128]
        for offset in (page_size, page_size * 2, page_size * 3)
        if offset + 128 <= len(ciphertext)
    )
    assert len(probes) == 3
    database_before_delete = vault.path.read_bytes()
    assert all(probe in database_before_delete for probe in probes)

    vault.delete(metadata.credential_id)

    # secure_delete=ON and DELETE journaling must remove old inline and overflow
    # record bytes from the committed DB, not merely make the row unreachable.
    database_after_delete = vault.path.read_bytes()
    assert all(probe not in database_after_delete for probe in probes)
    assert not os.path.exists(f"{vault.path}-wal")
    assert not os.path.exists(f"{vault.path}-shm")
    assert not os.path.exists(f"{vault.path}-journal")
    if os.name == "posix":
        assert vault.path.stat().st_mode & 0o777 == 0o600


def test_display_buffer_is_wiped_when_trusted_sink_raises(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-secret-0042"),
    )

    def broken_display(_value):
        raise RuntimeError("synthetic display failure")

    with pytest.raises(RuntimeError, match="synthetic display failure"):
        vault.display_to_user(
            metadata.credential_id,
            authorize_display=lambda _item: True,
            display_secret=broken_display,
        )

    assert vault._protector.last_unprotected == bytearray(len(b"synthetic-secret-0042"))
    assert vault.audit_metadata()[-1][1] == "display_failed"

@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI integration test")
def test_windows_vault_round_trip_keeps_plaintext_out_of_sqlite(tmp_path):
    from aios_core.security.credential_vault import WindowsDPAPIProtector

    secret_value = b"synthetic-vault-persistence-secret"
    secret = bytearray(secret_value)
    vault = CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=WindowsDPAPIProtector(),
        world_db_path=_world_database_path(tmp_path),
        clock=lambda: NOW,
    )

    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=secret,
    )

    assert secret == bytearray(len(secret_value))
    with sqlite3.connect(vault.path) as connection:
        stored = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()[0]
    assert secret_value not in stored
    assert secret_value not in vault.path.read_bytes()

    displayed = []
    vault.display_to_user(
        metadata.credential_id,
        authorize_display=lambda item: item.credential_id == metadata.credential_id,
        display_secret=lambda value: displayed.append(bytes(value)),
    )
    assert displayed == [secret_value]
    assert secret_value not in vault.path.read_bytes()

def test_dpapi_protect_returns_intact_ciphertext_and_wipes_input(monkeypatch):
    import ctypes

    from aios_core.security import credential_vault

    protector = object.__new__(credential_vault.WindowsDPAPIProtector)
    ciphertext = b"synthetic-dpapi-ciphertext"
    native = ctypes.create_string_buffer(ciphertext)
    freed = []

    class Crypt32:
        @staticmethod
        def CryptProtectData(_input, _description, *_args):
            output_pointer = _args[-1]
            output = ctypes.cast(
                output_pointer,
                ctypes.POINTER(credential_vault._DataBlob),
            ).contents
            output.cbData = len(ciphertext)
            output.pbData = ctypes.cast(
                native,
                ctypes.POINTER(ctypes.c_ubyte),
            )
            return 1

    class Kernel32:
        @staticmethod
        def LocalFree(pointer):
            freed.append(pointer.value)
            return 0

    protector._crypt32 = Crypt32()
    protector._kernel32 = Kernel32()
    plaintext = bytearray(b"synthetic-dpapi-plaintext")

    protected = protector.protect(plaintext)

    assert protected == ciphertext
    assert plaintext == bytearray(len(plaintext))
    assert len(freed) == 1
    # The simulated DPAPI-owned ciphertext buffer must not be zeroed before it
    # has been copied to the returned immutable ciphertext value.
    assert native.raw[: len(ciphertext)] == ciphertext


def test_dpapi_output_allocation_failure_wipes_native_plaintext(monkeypatch):
    import ctypes

    from aios_core.security import credential_vault

    protector = object.__new__(credential_vault.WindowsDPAPIProtector)
    native = ctypes.create_string_buffer(b"synthetic-dpapi-output")
    output = credential_vault._DataBlob(
        len(b"synthetic-dpapi-output"),
        ctypes.cast(native, ctypes.POINTER(ctypes.c_ubyte)),
    )
    freed = []

    class Kernel32:
        @staticmethod
        def LocalFree(pointer):
            freed.append(pointer.value)

    protector._kernel32 = Kernel32()

    def fail_allocation(_size):
        raise MemoryError("synthetic DPAPI output allocation failure")

    monkeypatch.setattr(credential_vault, "bytearray", fail_allocation, raising=False)
    with pytest.raises(MemoryError, match="synthetic DPAPI output allocation failure"):
        protector._output_bytes(output, wipe=True)

    assert ctypes.string_at(native, len(b"synthetic-dpapi-output")) == bytes(
        len(b"synthetic-dpapi-output")
    )
    assert len(freed) == 1
    assert not output.pbData
    assert output.cbData == 0


def test_dpapi_output_copy_failure_wipes_native_plaintext(monkeypatch):
    import ctypes

    from aios_core.security import credential_vault

    protector = object.__new__(credential_vault.WindowsDPAPIProtector)
    native = ctypes.create_string_buffer(b"synthetic-dpapi-output")
    output = credential_vault._DataBlob(
        len(b"synthetic-dpapi-output"),
        ctypes.cast(native, ctypes.POINTER(ctypes.c_ubyte)),
    )
    freed = []

    class Kernel32:
        @staticmethod
        def LocalFree(pointer):
            freed.append(pointer.value)

    protector._kernel32 = Kernel32()

    def fail_copy(*_args):
        raise MemoryError("synthetic DPAPI output copy failure")

    monkeypatch.setattr(credential_vault.ctypes, "memmove", fail_copy)
    with pytest.raises(MemoryError, match="synthetic DPAPI output copy failure"):
        protector._output_bytes(output, wipe=True)

    assert ctypes.string_at(native, len(b"synthetic-dpapi-output")) == bytes(
        len(b"synthetic-dpapi-output")
    )
    assert len(freed) == 1
    assert not output.pbData
    assert output.cbData == 0


def test_dpapi_output_release_failure_wipes_python_plaintext_copy(monkeypatch):
    import ctypes

    from aios_core.security import credential_vault

    protector = object.__new__(credential_vault.WindowsDPAPIProtector)
    native = ctypes.create_string_buffer(b"synthetic-dpapi-output")
    output = credential_vault._DataBlob(
        len(b"synthetic-dpapi-output"),
        ctypes.cast(native, ctypes.POINTER(ctypes.c_ubyte)),
    )
    wiped = []
    original_wipe = credential_vault._wipe_bytearray

    def capture_wipe(value):
        original_wipe(value)
        wiped.append(bytes(value))

    def fail_release(_pointer):
        raise OSError("synthetic LocalFree failure")

    monkeypatch.setattr(credential_vault, "_wipe_bytearray", capture_wipe)
    monkeypatch.setattr(protector, "_local_free", fail_release)

    with pytest.raises(OSError, match="synthetic LocalFree failure"):
        protector._output_bytes(output, wipe=True)

    assert wiped == [bytes(len(b"synthetic-dpapi-output"))]
    assert ctypes.string_at(native, len(b"synthetic-dpapi-output")) == bytes(
        len(b"synthetic-dpapi-output")
    )
    assert not output.pbData
    assert output.cbData == 0


def test_dpapi_protect_wipes_plaintext_when_input_staging_fails(monkeypatch):
    from aios_core.security.credential_vault import WindowsDPAPIProtector

    protector = object.__new__(WindowsDPAPIProtector)

    def fail_input(_value):
        raise MemoryError("synthetic staging allocation failure")

    monkeypatch.setattr(protector, "_input_blob", fail_input)
    plaintext = bytearray(b"synthetic-dpapi-staging-failure")

    with pytest.raises(MemoryError, match="synthetic staging allocation failure"):
        protector.protect(plaintext)

    assert plaintext == bytearray(len(plaintext))


def test_dpapi_unprotect_failure_wipes_native_output_and_input(monkeypatch):
    import ctypes

    from aios_core.security import credential_vault

    protector = object.__new__(credential_vault.WindowsDPAPIProtector)
    ciphertext = b"synthetic-protected-payload"
    native_plaintext = ctypes.create_string_buffer(
        b"synthetic-dpapi-failed-plaintext"
    )
    native_size = len(b"synthetic-dpapi-failed-plaintext")
    freed = []
    captured = {}

    original_input_blob = protector._input_blob

    def capture_input(value):
        blob, buffer = original_input_blob(value)
        captured["buffer"] = buffer
        captured["size"] = ctypes.sizeof(buffer)
        return blob, buffer

    class Crypt32:
        @staticmethod
        def CryptUnprotectData(
            _input, _description, _entropy, _reserved, _prompt, _flags, output_pointer
        ):
            output = ctypes.cast(
                output_pointer,
                ctypes.POINTER(credential_vault._DataBlob),
            ).contents
            output.cbData = native_size
            output.pbData = ctypes.cast(
                native_plaintext,
                ctypes.POINTER(ctypes.c_ubyte),
            )
            # Simulate DPAPI returning failure after partially populating output.
            return 0

    class Kernel32:
        @staticmethod
        def LocalFree(pointer):
            freed.append(pointer.value)
            return 0

    protector._crypt32 = Crypt32()
    protector._kernel32 = Kernel32()
    monkeypatch.setattr(
        credential_vault.ctypes,
        "WinError",
        lambda *_args: OSError("synthetic DPAPI unprotect failure"),
        raising=False,
    )
    monkeypatch.setattr(protector, "_input_blob", capture_input)

    with pytest.raises(OSError, match="synthetic DPAPI unprotect failure"):
        protector.unprotect(ciphertext)

    assert ctypes.string_at(native_plaintext, native_size) == bytes(native_size)
    assert len(freed) == 1
    assert freed[0] == ctypes.addressof(native_plaintext)
    assert ctypes.string_at(
        captured["buffer"], captured["size"]
    ) == bytes(captured["size"])


def test_enrollment_wipes_input_when_protector_raises(tmp_path):
    class FailingProtector:
        def protect(self, plaintext):
            raise RuntimeError("synthetic protector failure")

        def unprotect(self, ciphertext):
            raise AssertionError("unprotect must not be called")

    vault = CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=FailingProtector(),
        world_db_path=_world_database_path(tmp_path),
        clock=lambda: NOW,
    )
    secret = bytearray(b"synthetic-secret-that-must-be-wiped")

    with pytest.raises(RuntimeError, match="synthetic protector failure"):
        vault.enroll(
            platform="Example Service",
            account="synthetic-user",
            secret=secret,
        )

    assert secret == bytearray(len(secret))
    assert vault.list_metadata() == ()



@pytest.mark.skipif(os.name == "nt", reason="POSIX permission semantics")
def test_vault_restricts_parent_directory_and_database_permissions(tmp_path):
    vault = _vault(tmp_path)
    assert vault.path.parent.stat().st_mode & 0o777 == 0o700
    assert vault.path.stat().st_mode & 0o777 == 0o600
    vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-permission-check"),
    )
    assert vault.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission semantics")
def test_new_vault_database_is_created_with_private_mode(tmp_path):
    vault = _vault(tmp_path)
    assert vault.path.exists()
    assert vault.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission semantics")
def test_vault_rejects_shared_parent_without_changing_its_permissions(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    vault_path = shared / "credentials.sqlite"

    with pytest.raises(VaultError, match="accessible by group or other"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=_world_database_path(tmp_path),
            clock=lambda: NOW,
        )

    assert shared.stat().st_mode & 0o777 == 0o755
    assert not vault_path.exists()



@pytest.mark.skipif(os.name == "nt", reason="POSIX permission semantics")
def test_vault_leaves_no_sqlite_sidecars_after_committed_operations(tmp_path):
    vault = _vault(tmp_path)
    metadata = vault.enroll(
        platform="Example Service",
        account="synthetic-user",
        secret=bytearray(b"synthetic-sidecar-check"),
    )
    vault.list_metadata()
    vault.display_to_user(
        metadata.credential_id,
        authorize_display=lambda _item: True,
        display_secret=lambda _value: None,
    )

    assert not os.path.exists(f"{vault.path}-wal")
    assert not os.path.exists(f"{vault.path}-shm")
    assert not os.path.exists(f"{vault.path}-journal")
    assert vault.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership and permission semantics")
def test_vault_rejects_database_permissions_relaxed_after_initialization(tmp_path):
    vault = _vault(tmp_path)
    vault.path.chmod(0o644)

    with pytest.raises(VaultError, match="permissions must remain 0600"):
        vault.list_metadata()

    # The pinned Vault inode is re-restricted during descriptor cleanup.
    assert vault.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership and permission semantics")
def test_vault_rejects_parent_permissions_relaxed_after_initialization(tmp_path):
    vault = _vault(tmp_path)
    parent = vault.path.parent
    parent.chmod(0o755)

    with pytest.raises(VaultError, match="directory must remain owned and private"):
        vault.list_metadata()

    # Never silently chmod a directory that may have become shared.
    assert parent.stat().st_mode & 0o777 == 0o755


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership semantics")
def test_vault_rejects_foreign_owned_database_before_chmod(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import aios_core.security.credential_vault as vault_module

    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    parent.chmod(0o700)
    vault_path = parent / "credentials.sqlite"
    vault_path.write_bytes(b"synthetic-existing-vault")
    vault_path.chmod(0o644)
    original_mode = vault_path.stat().st_mode & 0o777
    real_fstat = os.fstat

    def foreign_owned_fstat(descriptor):
        info = real_fstat(descriptor)
        return SimpleNamespace(
            st_mode=info.st_mode,
            st_ino=info.st_ino,
            st_dev=info.st_dev,
            st_nlink=info.st_nlink,
            st_uid=info.st_uid + 1,
        )

    monkeypatch.setattr(vault_module.os, "fstat", foreign_owned_fstat)
    with pytest.raises(VaultError, match="database must be owned by the current user"):
        CredentialVault(
            vault_path,
            protector=ReversibleTestProtector(),
            world_db_path=_world_database_path(tmp_path),
            clock=lambda: NOW,
        )

    assert vault_path.stat().st_mode & 0o777 == original_mode


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership semantics")
def test_vault_rejects_foreign_owned_parent_before_creating_database(tmp_path, monkeypatch):
    import aios_core.security.credential_vault as vault_module

    parent = tmp_path / "foreign-vault"
    parent.mkdir(mode=0o700)
    parent.chmod(0o700)
    path = parent / "vault.sqlite3"
    real_geteuid = os.geteuid
    monkeypatch.setattr(vault_module.os, "geteuid", lambda: real_geteuid() + 1)

    with pytest.raises(VaultError, match="directory must be owned by the current user"):
        CredentialVault(
            path=path,
            protector=ReversibleTestProtector(),
            world_db_path=_world_database_path(tmp_path),
            clock=lambda: NOW,
        )

    assert parent.stat().st_mode & 0o777 == 0o700
    assert not path.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX inode identity semantics")
def test_vault_rejects_world_database_replacement_after_initialization(tmp_path):
    world_path = _world_database_path(tmp_path)
    vault = CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=ReversibleTestProtector(),
        world_db_path=world_path,
        clock=lambda: NOW,
    )
    original_identity = (world_path.stat().st_dev, world_path.stat().st_ino)
    displaced = world_path.with_suffix(".original")
    world_path.replace(displaced)
    world_path.write_bytes(b"synthetic replacement World database")

    with pytest.raises(VaultError, match="World database identity changed"):
        vault.list_metadata()

    assert (displaced.stat().st_dev, displaced.stat().st_ino) == original_identity
    assert world_path.read_bytes() == b"synthetic replacement World database"


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL and native handle integration test")
def test_windows_vault_uses_private_acl_and_blocks_path_replacement(tmp_path):
    vault = CredentialVault(
        tmp_path / "private" / "credentials.sqlite",
        protector=ReversibleTestProtector(),
        world_db_path=_world_database_path(tmp_path),
        clock=lambda: NOW,
    )
    assert vault._windows_vault_identity
    with vault._connect():
        replacement = vault.path.with_name("credentials.replacement.sqlite")
        with pytest.raises(OSError):
            vault.path.replace(replacement)
        assert vault.path.exists()
        assert not replacement.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL integration test")
def test_windows_vault_rejects_reparse_point_database_path(tmp_path):
    import aios_core.security.credential_vault as vault_module

    world = _world_database_path(tmp_path)
    private = tmp_path / "private"
    private.mkdir()
    target = tmp_path / "unrelated.sqlite"
    target.write_bytes(b"synthetic unrelated database")
    alias = private / "credentials.sqlite"
    try:
        alias.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"Windows symlink creation unavailable: {exc}")

    with pytest.raises(VaultError, match="regular non-symlink"):
        CredentialVault(
            alias,
            protector=ReversibleTestProtector(),
            world_db_path=world,
            clock=lambda: NOW,
        )
    assert target.read_bytes() == b"synthetic unrelated database"
