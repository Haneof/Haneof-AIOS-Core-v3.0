from datetime import datetime, timedelta, timezone

from aios_core.cleaning import GarbageSourceAdmission
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.refs import ObjectRef
from aios_core.ingest import RealityIngestService, RealityRecord, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale


UTC = timezone.utc
DAY = datetime(2026, 9, 20, 0, 0, tzinfo=UTC)
WINDOW_END = DAY + timedelta(days=1) - timedelta(microseconds=1)
OWNER = "synthetic_test_only_owner"
DIMENSION = "dim:synthetic_test_only_withdrawal_recovery"


def test_withdrawn_source_stales_summary_and_restart_rebuild_uses_remaining_source(tmp_path):
    db = tmp_path / "withdrawn-source-summary-recovery.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index, subject_id=OWNER)
    adapter = SourceAdapterSpec(
        adapter_id="synthetic_test_only.withdrawal_summary.v1",
        source_kind="synthetic_test_only_reality",
        dimension=DIMENSION,
        source_class=SourceClass.USER,
        default_modality="text",
    )
    first = service.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="synthetic_test_only_withdrawal_a",
            external_revision="1",
            occurred_at=DAY + timedelta(hours=8),
            received_at=DAY + timedelta(hours=8),
            value="synthetic_test_only source A remains valid until withdrawn",
            provenance={"fixture": "synthetic_test_only"},
        ),
    )
    second = service.ingest_record(
        adapter,
        RealityRecord(
            external_record_id="synthetic_test_only_withdrawal_b",
            external_revision="1",
            occurred_at=DAY + timedelta(hours=9),
            received_at=DAY + timedelta(hours=9),
            value="synthetic_test_only source B remains valid",
            provenance={"fixture": "synthetic_test_only"},
        ),
    )
    index.catch_up()

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"synthetic_test_only {prepared.dimension} "
            f"{len(prepared.sources)} admitted sources"
        ),
        subject_id=OWNER,
        enable_daily_digest=False,
    )
    initial = scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert initial.failed == ()
    assert len(initial.commits) == 1
    original = initial.commits[0]
    original_payload = store.get_payload(original.object_id)
    assert original_payload["summary_status"] == "current"
    original_refs = {
        (item["object_id"], item["revision"])
        for item in original_payload["source_refs"]
    }
    assert original_refs == {
        (first.observation_id, 1),
        (second.observation_id, 1),
    }

    withdrawn_at = DAY + timedelta(days=2, minutes=1)
    withdrawal_reason = "synthetic_test_only upstream source withdrawal"
    withdrawal = service.withdraw_record(
        adapter,
        external_record_id="synthetic_test_only_withdrawal_a",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=withdrawal_reason,
    )
    retired = store.get_payload(first.observation_id)
    assert retired["revision"] == 2
    assert retired["status"] == "retracted"
    assert retired["metadata"]["source_lifecycle"]["action"] == "withdrawn"

    stale = store.get_payload(original.object_id)
    assert stale["revision"] == original.revision + 1
    assert stale["summary_status"] == "stale"
    assert stale["source_refs"] == original_payload["source_refs"]
    stale_edges = [
        item for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY,
            subject_id=OWNER,
        )
        if item.get("dependency_type") == "stale_summary_preserves_source"
        and item.get("dependent_ref") == {
            "object_id": original.object_id,
            "revision": original.revision + 1,
        }
    ]
    assert {
        (item["dependency_ref"]["object_id"], item["dependency_ref"]["revision"])
        for item in stale_edges
    } == original_refs

    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    reopened_admission = GarbageSourceAdmission(
        store=reopened,
        subject_ids=(OWNER,),
    )
    stale_payload = reopened.get_payload(original.object_id)
    assert not reopened_admission.is_admitted(
        original.object_id,
        ObjectType.SUMMARY.value,
        stale_payload,
    )
    stale_hits = reopened_index.search_mind(
        subject=OWNER,
        dimension=DIMENSION,
        object_types=(ObjectType.SUMMARY.value,),
        time_range=(DAY - timedelta(days=1), DAY + timedelta(days=3)),
        limit=20,
    )
    assert all(hit.object_id != original.object_id for hit in stale_hits.hits)

    recovery_scheduler = MultiScaleSummaryScheduler(
        store=reopened,
        index=reopened_index,
        summary_handler=lambda prepared: (
            f"synthetic_test_only recovered {prepared.dimension} "
            f"{len(prepared.sources)} admitted sources"
        ),
        subject_id=OWNER,
        enable_daily_digest=False,
    )
    recovered = recovery_scheduler.run_due(
        now=DAY + timedelta(days=2, minutes=5),
        scales=(SummaryScale.DAY,),
        dimensions=(DIMENSION,),
        max_jobs=8,
    )
    assert recovered.failed == ()
    assert len(recovered.commits) == 1
    current = recovered.commits[0]
    assert current.object_id == original.object_id
    assert current.revision == original.revision + 2
    current_payload = reopened.get_payload(current.object_id)
    assert current_payload["summary_status"] == "current"
    assert {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    } == {(second.observation_id, 1)}
    assert (first.observation_id, 1) not in {
        (item["object_id"], item["revision"])
        for item in current_payload["source_refs"]
    }

    # The exact lifecycle operation remains replayable after restart without
    # another World revision or a duplicate notification.
    before_replay = reopened.current_world_revision()
    notifications = []
    replay_service = RealityIngestService(
        store=reopened,
        index=reopened_index,
        subject_id=OWNER,
    )
    replay_service.observation_listener = notifications.append
    replay = replay_service.withdraw_record(
        adapter,
        external_record_id="synthetic_test_only_withdrawal_a",
        external_revision="1",
        withdrawn_at=withdrawn_at,
        reason=withdrawal_reason,
    )
    assert replay.idempotent_replay is True
    assert replay.operation_id == withdrawal.operation_id
    assert reopened.current_world_revision() == before_replay
    assert notifications == []
