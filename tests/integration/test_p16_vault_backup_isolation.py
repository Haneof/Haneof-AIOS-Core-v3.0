from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from aios_core.headless.core import HeadlessConfig
from aios_core.headless.recovery import backup_world, rebuild_index, restore_world
from aios_core.storage.sqlite_store import SQLiteWorldStore


SYNTHETIC_PROTECTED_SECRET = b"synthetic-protected-vault-ciphertext-2026"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_synthetic_vault_file(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE credentials (
                credential_id TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                account_label TEXT NOT NULL,
                created_at TEXT NOT NULL,
                protected_secret BLOB NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO credentials VALUES (?, ?, ?, ?, ?)",
            (
                "synthetic-credential-id",
                "synthetic.example",
                "Synthetic account label",
                "2026-12-22T00:00:00Z",
                SYNTHETIC_PROTECTED_SECRET,
            ),
        )
        connection.commit()
    return _sha256(path)


def _write_sidecar_sentinels(staged_path: Path) -> tuple[Path, Path, bytes, bytes]:
    wal = Path(str(staged_path) + "-wal")
    shm = Path(str(staged_path) + "-shm")
    wal.write_bytes(b"unrelated-vault-wal-sentinel")
    shm.write_bytes(b"unrelated-vault-shm-sentinel")
    return wal, shm, wal.read_bytes(), shm.read_bytes()


def _assert_unrelated_vault_files_unchanged(
    vault_path: Path,
    expected_hash: str,
    wal: Path,
    shm: Path,
    expected_wal: bytes,
    expected_shm: bytes,
) -> None:
    assert vault_path.exists()
    assert _sha256(vault_path) == expected_hash
    # immutable=1 prevents the verification query from opening or
    # rewriting the deliberately invalid WAL/SHM sentinels beside this file.
    readonly_uri = vault_path.resolve().as_uri() + "?mode=ro&immutable=1"
    with sqlite3.connect(readonly_uri, uri=True) as connection:
        row = connection.execute(
            """
            SELECT platform, account_label, created_at, protected_secret
            FROM credentials
            WHERE credential_id = ?
            """,
            ("synthetic-credential-id",),
        ).fetchone()
    assert row == (
        "synthetic.example",
        "Synthetic account label",
        "2026-12-22T00:00:00Z",
        SYNTHETIC_PROTECTED_SECRET,
    )
    assert wal.read_bytes() == expected_wal
    assert shm.read_bytes() == expected_shm


def test_backup_never_deletes_existing_files_at_legacy_stage_or_sidecar_paths(tmp_path):
    config = HeadlessConfig(world_path=tmp_path / "user-data" / "world.sqlite")
    config.world_path.parent.mkdir(parents=True, exist_ok=True)
    SQLiteWorldStore(config.world_path)

    destination = tmp_path / "snapshots" / "world.sqlite"
    destination.parent.mkdir(parents=True)
    # Before unique staging allocation, backup_world used destination + ".tmp".
    legacy_stage = Path(str(destination) + ".tmp")
    expected_hash = _create_synthetic_vault_file(legacy_stage)
    wal, shm, expected_wal, expected_shm = _write_sidecar_sentinels(legacy_stage)

    receipt = backup_world(config, destination)

    assert receipt["status"] == "backup_completed"
    assert destination.exists()
    _assert_unrelated_vault_files_unchanged(
        legacy_stage, expected_hash, wal, shm, expected_wal, expected_shm
    )


def test_restore_never_deletes_existing_files_at_legacy_stage_or_sidecar_paths(tmp_path):
    source_config = HeadlessConfig(world_path=tmp_path / "source" / "world.sqlite")
    source_config.world_path.parent.mkdir(parents=True, exist_ok=True)
    SQLiteWorldStore(source_config.world_path)
    backup = tmp_path / "snapshots" / "world.sqlite"
    backup.parent.mkdir(parents=True)
    backup_world(source_config, backup)

    target = tmp_path / "restored" / "world.sqlite"
    target.parent.mkdir(parents=True)
    # Before unique staging allocation, restore_world used target + ".restore.tmp".
    legacy_stage = Path(str(target) + ".restore.tmp")
    expected_hash = _create_synthetic_vault_file(legacy_stage)
    wal, shm, expected_wal, expected_shm = _write_sidecar_sentinels(legacy_stage)

    restored = restore_world(HeadlessConfig(world_path=target), backup)

    assert restored["status"] == "restore_completed"
    assert target.exists()
    assert restored["world_revision"] == SQLiteWorldStore(target).current_world_revision()
    _assert_unrelated_vault_files_unchanged(
        legacy_stage, expected_hash, wal, shm, expected_wal, expected_shm
    )



def test_rebuild_index_never_deletes_files_at_legacy_stage_or_sidecar_paths(tmp_path):
    world = tmp_path / "user-data" / "world.sqlite"
    config = HeadlessConfig(
        world_path=world,
        index_path=tmp_path / "indexes" / "search.sqlite",
    )
    world.parent.mkdir(parents=True, exist_ok=True)
    SQLiteWorldStore(world)

    config.index_path.parent.mkdir(parents=True, exist_ok=True)
    # Before unique staging allocation, rebuild_index used index_path + ".rebuild.tmp".
    legacy_stage = Path(str(config.index_path) + ".rebuild.tmp")
    expected_hash = _create_synthetic_vault_file(legacy_stage)
    wal, shm, expected_wal, expected_shm = _write_sidecar_sentinels(legacy_stage)

    receipt = rebuild_index(config)

    assert receipt["status"] == "index_rebuilt"
    assert config.index_path.exists()
    assert receipt["index_watermark"] == SQLiteWorldStore(world).current_world_revision()
    _assert_unrelated_vault_files_unchanged(
        legacy_stage, expected_hash, wal, shm, expected_wal, expected_shm
    )
