"""M1 regression: ordinary source records replay idempotently after SQLite restart."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.ingest import (
    RealityIngestService,
    RealityRecord,
    SourceAdapterSpec,
    SourceIdentityConflict,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 20, 15, 0, tzinfo=timezone.utc)


def test_ordinary_reality_record_exact_replay_survives_sqlite_restart(tmp_path):
    db = tmp_path / "ordinary-reality-restart.sqlite"
    spec = SourceAdapterSpec(
        adapter_id="synthetic.notes.restart.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        schema_version="1",
        default_modality="text",
    )
    record = RealityRecord(
        external_record_id="synthetic-note-001",
        external_revision="7",
        occurred_at=NOW,
        received_at=NOW,
        value={"text": "synthetic restart replay fact"},
        source_locator="synthetic://notes/001",
        provenance={"fixture": "synthetic-only"},
    )

    first_store = SQLiteWorldStore(db)
    first_index = WorldSearchIndex(db, store=first_store)
    first_index.rebuild()
    first_service = RealityIngestService(store=first_store, index=first_index)
    first_receipt = first_service.ingest_record(spec, record)
    first_payload = first_store.get_payload(first_receipt.observation_id, revision=1)
    first_world_revision = first_store.current_world_revision()

    # Advance the authoritative World independently so replay cannot pass merely
    # because the database has not changed since the first ingest.
    unrelated = RealityRecord(
        external_record_id="synthetic-note-002",
        external_revision="1",
        occurred_at=NOW,
        received_at=NOW,
        value={"text": "unrelated synthetic world advance"},
        source_locator="synthetic://notes/002",
    )
    first_service.ingest_record(spec, unrelated)
    advanced_world_revision = first_store.current_world_revision()
    assert advanced_world_revision > first_world_revision

    # Drop every object and reconstruct the storage/index/service boundary.
    del first_service, first_index, first_store
    second_store = SQLiteWorldStore(db)
    second_index = WorldSearchIndex(db, store=second_store)
    second_index.rebuild()
    second_service = RealityIngestService(store=second_store, index=second_index)

    replay = second_service.ingest_record(spec, record)
    assert replay.observation_id == first_receipt.observation_id
    assert replay.reused_existing is True
    assert second_store.current_world_revision() == advanced_world_revision
    assert second_store.get_payload(replay.observation_id, revision=1) == first_payload

    matching = [
        payload
        for payload in second_store.list_payloads(
            subject_id="user_1",
            object_type=ObjectType.OBSERVATION,
        )
        if payload.get("metadata", {}).get("adapter_id") == spec.adapter_id
        and payload.get("metadata", {}).get("external_record_id")
        == record.external_record_id
        and payload.get("metadata", {}).get("external_revision")
        == record.external_revision
    ]
    assert len(matching) == 1
    assert matching[0]["object_id"] == first_receipt.observation_id

    # Same source identity with altered fact content must remain a hard conflict
    # after restart and must not advance the authoritative World revision.
    with pytest.raises(SourceIdentityConflict, match="source record identity conflict"):
        second_service.ingest_record(
            spec,
            record.model_copy(update={"value": {"text": "mutated synthetic fact"}}),
        )
    assert second_store.current_world_revision() == advanced_world_revision
    assert second_store.get_payload(replay.observation_id, revision=1) == first_payload
