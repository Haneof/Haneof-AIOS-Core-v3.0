from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts import (
    Claim,
    ClaimType,
    KnowledgeState,
    ObjectType,
    Observation,
    OperationRequest,
    TemporalExtent,
    new_object_id,
)
from aios_core.storage import SQLiteWorldStore, StoreError
from aios_core.contracts.enums import ErrorCode

NOW = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)


def make_obs(object_id: str, revision: int, text: str, learned_at=NOW):
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        revision=revision,
        occurred=TemporalExtent.point(NOW - timedelta(hours=1)),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="ingest",
        source_kind="chat",
        modality="text",
        value=text,
    )


def op(world_revision: int, key: str) -> OperationRequest:
    return OperationRequest(
        operation_name="test.commit",
        expected_world_revision=world_revision,
        reason="test",
        idempotency_key=key,
    )


def test_append_only_revision_and_world_revision(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    r1 = store.commit([make_obs(oid, 1, "first")], op(0, "k1"))
    assert r1.world_revision == 1
    r2 = store.commit([make_obs(oid, 2, "second")], op(1, "k2"))
    assert r2.world_revision == 2
    assert store.get_payload(oid, revision=1)["value"] == "first"
    assert store.get_payload(oid, revision=2)["value"] == "second"


def test_version_conflict_blocks_write(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    store.commit([make_obs(oid, 1, "first")], op(0, "k1"))
    with pytest.raises(StoreError) as exc:
        store.commit([make_obs(oid, 2, "second")], op(0, "k2"))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


def test_idempotency_replay_does_not_advance_world(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    request = op(0, "same-key")
    first = store.commit([make_obs(oid, 1, "first")], request)
    replay = store.commit([make_obs(oid, 1, "first")], request)
    assert first.world_revision == replay.world_revision == 1
    assert replay.idempotent_replay is True
    assert store.current_world_revision() == 1


def test_historical_world_read(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    store.commit([make_obs(oid, 1, "old")], op(0, "k1"))
    store.commit([make_obs(oid, 2, "new")], op(1, "k2"))
    assert store.get_payload(oid, as_of_world_revision=1)["value"] == "old"
    assert store.get_payload(oid, as_of_world_revision=2)["value"] == "new"


def test_learned_at_cutoff_hides_future_known_revision(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    store.commit([make_obs(oid, 1, "known now", NOW)], op(0, "k1"))
    future = NOW + timedelta(days=1)
    store.commit([make_obs(oid, 2, "learned tomorrow", future)], op(1, "k2"))
    assert store.get_payload(oid, knowledge_cutoff=NOW)["value"] == "known now"


def test_wrong_object_revision_rejected(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    oid = new_object_id(ObjectType.OBSERVATION)
    with pytest.raises(StoreError) as exc:
        store.commit([make_obs(oid, 2, "bad")], op(0, "k1"))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT

def test_world_revision_at_knowledge_cutoff_tracks_learned_revisions(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    first_id = new_object_id(ObjectType.OBSERVATION)
    second_id = new_object_id(ObjectType.OBSERVATION)
    first_receipt = store.commit(
        [make_obs(first_id, 1, "known at baseline", NOW)],
        op(0, "knowledge-cutoff-first"),
    )
    future_time = NOW + timedelta(days=1)
    second_receipt = store.commit(
        [make_obs(second_id, 1, "known tomorrow", future_time)],
        op(first_receipt.world_revision, "knowledge-cutoff-second"),
    )

    assert store.world_revision_at_knowledge_cutoff(
        NOW - timedelta(microseconds=1)
    ) == 0
    assert store.world_revision_at_knowledge_cutoff(NOW) == first_receipt.world_revision
    assert store.world_revision_at_knowledge_cutoff(
        future_time - timedelta(microseconds=1)
    ) == first_receipt.world_revision
    assert store.world_revision_at_knowledge_cutoff(future_time) == second_receipt.world_revision


def test_world_revision_at_knowledge_cutoff_includes_backfilled_known_revision(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    early_id = new_object_id(ObjectType.OBSERVATION)
    later_id = new_object_id(ObjectType.OBSERVATION)
    first_receipt = store.commit(
        [make_obs(early_id, 1, "first known", NOW)],
        op(0, "knowledge-backfill-first"),
    )
    second_time = NOW + timedelta(days=1)
    second_receipt = store.commit(
        [make_obs(later_id, 1, "second known", second_time)],
        op(first_receipt.world_revision, "knowledge-backfill-second"),
    )
    # A backfilled event may be committed later but carry an earlier durable
    # learned_at. The cutoff follows the World knowledge timestamp, not commit order.
    backfilled_id = new_object_id(ObjectType.OBSERVATION)
    backfilled_receipt = store.commit(
        [make_obs(backfilled_id, 1, "late commit, earlier knowledge", NOW)],
        op(second_receipt.world_revision, "knowledge-backfill-third"),
    )

    assert backfilled_receipt.world_revision > second_receipt.world_revision
    assert store.world_revision_at_knowledge_cutoff(NOW) == backfilled_receipt.world_revision
    assert store.world_revision_at_knowledge_cutoff(
        second_time - timedelta(microseconds=1)
    ) == backfilled_receipt.world_revision



def test_private_share_ledger_schema_migrates_and_survives_restart(tmp_path):
    db = tmp_path / "share-ledger.db"
    store = SQLiteWorldStore(db)
    assert store.schema_version() == 2
    with store._connection() as conn:
        names = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {"share_grants", "share_revocations", "share_derivatives", "share_outbox"} <= names
    reopened = SQLiteWorldStore(db)
    assert reopened.schema_version() == 2
    assert reopened.quick_check() == ("ok",)


def test_share_ledger_tables_are_not_world_object_revisions(tmp_path):
    store = SQLiteWorldStore(tmp_path / "share-private.db")
    with store._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM object_revisions"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM share_grants"
        ).fetchone()[0] == 0


def test_share_ledger_migration_failure_rolls_back_schema_version(tmp_path, monkeypatch):
    db = tmp_path / "share-migration-rollback.db"
    store = SQLiteWorldStore(db)
    with store._connection() as conn:
        conn.execute("PRAGMA user_version = 1")
        conn.execute("DROP TABLE share_outbox")
        conn.commit()

    original = sqlite3.Connection.execute

    def fail_outbox(self, sql, *args, **kwargs):
        if "CREATE TABLE IF NOT EXISTS share_outbox" in sql:
            raise sqlite3.OperationalError("synthetic migration failure")
        return original(self, sql, *args, **kwargs)

    monkeypatch.setattr(sqlite3.Connection, "execute", fail_outbox)
    with pytest.raises(StoreError):
        SQLiteWorldStore(db)
    monkeypatch.setattr(sqlite3.Connection, "execute", original)
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='share_outbox'"
        ).fetchone() is None
