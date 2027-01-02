"""M1 regression: RealityRecord source identity is scoped to its World subject."""

from datetime import datetime, timezone

import pytest

from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.ingest import RealityIngestService, RealityRecord, SourceAdapterSpec, SourceIdentityConflict
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
ADAPTER = SourceAdapterSpec(
    adapter_id="synthetic.shared.notes.v1",
    source_kind="note",
    dimension="dim:notes",
    source_class=SourceClass.USER,
    schema_version="1",
    default_modality="text",
)


def _record(owner, *, changed=False):
    return RealityRecord(
        external_record_id="synthetic-shared-external-id-001",
        external_revision="3",
        occurred_at=NOW,
        received_at=NOW,
        value={"text": f"[SYNTHETIC] {owner} " + ("mutated" if changed else "stable")},
        source_locator="synthetic://shared-source/record-001",
        provenance={"fixture": "synthetic-only", "owner_fixture": owner},
    )


def _open(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index


def _service(store, index, owner):
    return RealityIngestService(store=store, index=index, subject_id=owner)


def _owner_observations(store, owner):
    return store.list_payloads(
        subject_id=owner,
        object_type=ObjectType.OBSERVATION,
    )


def test_reality_source_identity_is_owner_scoped_and_replays_after_restart(tmp_path):
    db = tmp_path / "reality-source-owner-scope.sqlite"
    owner_a = "synthetic_reality_owner_a"
    owner_b = "synthetic_reality_owner_b"

    store1, index1 = _open(db)
    service_a = _service(store1, index1, owner_a)
    service_b = _service(store1, index1, owner_b)

    first_a = service_a.ingest_record(ADAPTER, _record(owner_a))
    assert first_a.reused_existing is False
    assert first_a.world_revision == 1
    assert first_a.commit_result is not None
    assert first_a.commit_result.idempotent_replay is False

    first_b = service_b.ingest_record(ADAPTER, _record(owner_b))
    assert first_b.reused_existing is False
    assert first_b.world_revision == 2
    assert first_b.commit_result is not None
    assert first_b.commit_result.idempotent_replay is False
    assert first_a.observation_id != first_b.observation_id

    payload_a = store1.get_payload(first_a.observation_id, revision=1)
    payload_b = store1.get_payload(first_b.observation_id, revision=1)
    assert payload_a["subject_id"] == owner_a
    assert payload_b["subject_id"] == owner_b
    assert payload_a["metadata"]["adapter_id"] == payload_b["metadata"]["adapter_id"]
    assert payload_a["metadata"]["external_record_id"] == payload_b["metadata"]["external_record_id"]
    assert payload_a["metadata"]["external_revision"] == payload_b["metadata"]["external_revision"]
    assert {item["object_id"] for item in _owner_observations(store1, owner_a)} == {
        first_a.observation_id
    }
    assert {item["object_id"] for item in _owner_observations(store1, owner_b)} == {
        first_b.observation_id
    }
    del service_a, service_b, index1, store1

    # Reconstruct the complete storage/index/service boundary.
    store2, index2 = _open(db)
    replay_a = _service(store2, index2, owner_a).ingest_record(ADAPTER, _record(owner_a))
    assert replay_a.reused_existing is True
    assert replay_a.observation_id == first_a.observation_id
    assert replay_a.world_revision == first_a.world_revision == 1
    assert replay_a.operation_id == first_a.operation_id
    assert replay_a.commit_result is not None
    assert replay_a.commit_result == first_a.commit_result
    assert replay_a.commit_result.idempotent_replay is False

    replay_b = _service(store2, index2, owner_b).ingest_record(ADAPTER, _record(owner_b))
    assert replay_b.reused_existing is True
    assert replay_b.observation_id == first_b.observation_id
    assert replay_b.world_revision == first_b.world_revision == 2
    assert replay_b.operation_id == first_b.operation_id
    assert replay_b.commit_result is not None
    assert replay_b.commit_result == first_b.commit_result
    assert replay_b.commit_result.idempotent_replay is False
    assert store2.current_world_revision() == 2

    # A's conflicting replay must not alter B's independent identity or payload.
    with pytest.raises(SourceIdentityConflict, match="source record identity conflict"):
        _service(store2, index2, owner_a).ingest_record(
            ADAPTER, _record(owner_a, changed=True)
        )
    replay_b_again = _service(store2, index2, owner_b).ingest_record(
        ADAPTER, _record(owner_b)
    )
    assert replay_b_again.reused_existing is True
    assert replay_b_again.observation_id == first_b.observation_id
    assert store2.current_world_revision() == 2
    assert store2.get_payload(first_a.observation_id, revision=1) == payload_a
    assert store2.get_payload(first_b.observation_id, revision=1) == payload_b
    assert len(_owner_observations(store2, owner_a)) == 1
    assert len(_owner_observations(store2, owner_b)) == 1
