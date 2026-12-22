from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3

import pytest

from aios_core.contracts import (
    ObjectType,
    Observation,
    OperationRequest,
    TemporalExtent,
    new_object_id,
)
from aios_core.headless.core import HeadlessConfig
from aios_core.headless.recovery import RecoveryError, backup_world, restore_world
from aios_core.security.credential_vault import CredentialVault
from aios_core.storage.sqlite_store import SQLiteWorldStore


UTC = timezone.utc
NOW = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
SYNTHETIC_SECRET = b"synthetic-vault-only-secret-2026"


class SyntheticProtector:
    """Reversible test-only transform; never use as production cryptography."""

    def protect(self, plaintext: bytearray) -> bytes:
        return bytes(value ^ 0xA5 for value in plaintext)

    def unprotect(self, ciphertext: bytes) -> bytearray:
        return bytearray(value ^ 0xA5 for value in ciphertext)


def _sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path):
    data_dir = tmp_path / "user-data"
    data_dir.mkdir()
    world_path = data_dir / "world.sqlite"
    store = SQLiteWorldStore(world_path)
    observation_id = new_object_id(ObjectType.OBSERVATION)
    observation = Observation(
        object_id=observation_id,
        subject_id="user_1",
        revision=1,
        occurred=TemporalExtent.point(NOW - timedelta(minutes=5)),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="vault-backup-isolation-test",
        source_kind="chat",
        modality="text",
        value="synthetic ordinary World evidence",
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="p16.vault_backup_isolation.seed",
            expected_world_revision=0,
            reason="seed synthetic World row for backup isolation",
            idempotency_key="p16-vault-backup-isolation-seed",
        ),
    )
    config = HeadlessConfig(world_path=world_path)
    vault_path = data_dir / "private" / "credentials.sqlite"
    vault = CredentialVault(
        vault_path,
        protector=SyntheticProtector(),
        world_db_path=world_path,
        clock=lambda: NOW,
    )
    metadata = vault.enroll(
        platform="Synthetic service",
        account="synthetic-account",
        secret=bytearray(SYNTHETIC_SECRET),
    )
    with sqlite3.connect(vault.path) as connection:
        row = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()
    assert row is not None
    return {
        "config": config,
        "vault": vault,
        "metadata": metadata,
        "vault_ciphertext": bytes(row[0]),
        "world_revision": store.current_world_revision(),
    }


def _assert_no_vault_schema(path):
    with sqlite3.connect(path) as connection:
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "credentials" not in tables
    assert "audit_events" not in tables


def test_world_backup_and_restore_exclude_colocated_vault_and_preserve_it(tmp_path):
    state = _fixture(tmp_path)
    vault = state["vault"]
    vault_hash_before = _sha256(vault.path)
    backup = tmp_path / "snapshots" / "world.sqlite"

    receipt = backup_world(state["config"], backup)

    assert receipt["status"] == "backup_completed"
    assert receipt["world_revision"] == state["world_revision"]
    backup_bytes = backup.read_bytes()
    assert SYNTHETIC_SECRET not in backup_bytes
    assert state["vault_ciphertext"] not in backup_bytes
    _assert_no_vault_schema(backup)

    restored_config = HeadlessConfig(world_path=tmp_path / "restored" / "world.sqlite")
    restored = restore_world(restored_config, backup)
    assert restored["world_revision"] == state["world_revision"]
    assert _sha256(vault.path) == vault_hash_before
    assert vault.list_metadata() == (state["metadata"],)

    displayed = bytearray()
    vault.display_to_user(
        state["metadata"].credential_id,
        authorize_display=lambda _item: True,
        display_secret=lambda value: displayed.extend(value),
    )
    assert bytes(displayed) == SYNTHETIC_SECRET
    _assert_no_vault_schema(restored_config.world_path)


def test_world_backup_refuses_existing_vault_as_destination_without_modifying_it(tmp_path):
    state = _fixture(tmp_path)
    vault = state["vault"]
    before = _sha256(vault.path)

    with pytest.raises(RecoveryError, match="already exists"):
        backup_world(state["config"], vault.path)

    assert _sha256(vault.path) == before
    assert vault.list_metadata() == (state["metadata"],)


def test_world_restore_refuses_existing_vault_as_destination_without_modifying_it(tmp_path):
    state = _fixture(tmp_path)
    vault = state["vault"]
    backup = tmp_path / "world-backup.sqlite"
    backup_world(state["config"], backup)
    before = _sha256(vault.path)

    destination = HeadlessConfig(world_path=vault.path)
    with pytest.raises(RecoveryError, match="never overwritten"):
        restore_world(destination, backup)

    assert _sha256(vault.path) == before
    assert vault.list_metadata() == (state["metadata"],)


def _vault_at(path, world_path):
    """Create a synthetic-only Vault at an exact filesystem path."""
    vault = CredentialVault(
        path,
        protector=SyntheticProtector(),
        world_db_path=world_path,
        clock=lambda: NOW,
    )
    metadata = vault.enroll(
        platform="Synthetic service",
        account="staging-collision-account",
        secret=bytearray(SYNTHETIC_SECRET),
    )
    with sqlite3.connect(vault.path) as connection:
        row = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()
    assert row is not None
    return vault, metadata, bytes(row[0])


def _write_legacy_stage_sidecars(staged: Path):
    wal = Path(str(staged) + "-wal")
    shm = Path(str(staged) + "-shm")
    wal.parent.mkdir(parents=True, exist_ok=True)
    wal.write_bytes(b"unrelated-wal-sentinel")
    shm.write_bytes(b"unrelated-shm-sentinel")
    return wal, shm


def _assert_vault_unchanged(vault, metadata, protected_ciphertext, before_hash):
    assert _sha256(vault.path) == before_hash
    assert vault.list_metadata() == (metadata,)
    with sqlite3.connect(vault.path) as connection:
        row = connection.execute(
            "SELECT protected_secret FROM credentials WHERE credential_id = ?",
            (metadata.credential_id,),
        ).fetchone()
    assert row is not None
    assert bytes(row[0]) == protected_ciphertext


def test_backup_does_not_delete_vault_at_legacy_staging_path_or_its_sidecars(tmp_path):
    state = _fixture(tmp_path)
    world_path = state["config"].world_path

    # Legacy backup staging was destination + ".tmp".  Put a real synthetic
    # Vault exactly there, and sentinel files at the legacy SQLite sidecars.
    destination = state["vault"].path.with_name("world-backup")
    legacy_stage = Path(str(destination) + ".tmp")
    vault, metadata, ciphertext = _vault_at(legacy_stage, world_path)
    wal, shm = _write_legacy_stage_sidecars(legacy_stage)
    before_hash = _sha256(vault.path)
    before_wal = wal.read_bytes()
    before_shm = shm.read_bytes()

    receipt = backup_world(state["config"], destination)

    assert receipt["status"] == "backup_completed"
    _assert_vault_unchanged(vault, metadata, ciphertext, before_hash)
    assert wal.read_bytes() == before_wal
    assert shm.read_bytes() == before_shm
    assert SYNTHETIC_SECRET not in destination.read_bytes()
    _assert_no_vault_schema(destination)


def test_restore_does_not_delete_vault_at_legacy_staging_path_or_its_sidecars(tmp_path):
    state = _fixture(tmp_path)
    backup = tmp_path / "source-world-backup.sqlite"
    backup_world(state["config"], backup)

    target = tmp_path / "restored-world" / "world.sqlite"
    legacy_stage = Path(str(target) + ".restore.tmp")
    vault, metadata, ciphertext = _vault_at(legacy_stage, state["config"].world_path)
    wal, shm = _write_legacy_stage_sidecars(legacy_stage)
    before_hash = _sha256(vault.path)
    before_wal = wal.read_bytes()
    before_shm = shm.read_bytes()

    restored = restore_world(HeadlessConfig(world_path=target), backup)

    assert restored["status"] == "restore_completed"
    _assert_vault_unchanged(vault, metadata, ciphertext, before_hash)
    assert wal.read_bytes() == before_wal
    assert shm.read_bytes() == before_shm
    _assert_no_vault_schema(target)
\n\n# Authorized-Task: PM-P16-RECOVERY-STAGING-PATH-COLLISION-001\n