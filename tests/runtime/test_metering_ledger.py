from datetime import datetime, timedelta, timezone

import pytest

from aios_core.runtime.cognitive_runtime import ModelCallProvenance, ModelUsage
from aios_core.runtime.metering import ModelMeteringLedger
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 9, 21, 12, 0, tzinfo=timezone.utc)


def test_metering_write_does_not_advance_world_revision_or_create_world_object(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    ledger = ModelMeteringLedger(store)
    before = int(store.current_world_revision())

    record = ledger.record_model_call(
        subject_id="user_1",
        world_revision=before,
        recorded_at=NOW,
        execution_class="user_interaction",
        session_id="session_1",
        wake_reason="user_interaction",
        model_round_index=0,
        usage=ModelUsage(
            input_tokens=11,
            output_tokens=4,
            total_tokens=17,
            reasoning_tokens=2,
            cached_input_tokens=3,
            provider="openai",
            model="test-model",
            request_id="resp_meter_1",
        ),
    )

    assert int(store.current_world_revision()) == before
    assert store.list_payloads(subject_id="user_1") == []
    assert record.total_tokens == 17
    assert record.reasoning_tokens == 2
    assert record.cached_input_tokens == 3
    assert record.usage_source == "provider_reported"

    rows = ledger.list_model_calls(subject_id="user_1")
    assert rows == (record,)


def test_provider_request_id_makes_metering_replay_idempotent(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    ledger = ModelMeteringLedger(store)
    usage = ModelUsage(
        input_tokens=7,
        output_tokens=3,
        total_tokens=10,
        provider="anthropic",
        model="test-claude",
        request_id="msg_meter_same_response",
    )

    first = ledger.record_model_call(
        subject_id="user_1",
        world_revision=0,
        recorded_at=NOW,
        execution_class="background",
        wake_id="wake_1",
        wake_reason="watch_match",
        model_round_index=0,
        usage=usage,
    )
    second = ledger.record_model_call(
        subject_id="user_1",
        world_revision=0,
        recorded_at=NOW,
        execution_class="background",
        wake_id="wake_1",
        wake_reason="watch_match",
        model_round_index=0,
        usage=usage,
    )

    assert first.record_id == second.record_id
    assert len(ledger.list_model_calls(subject_id="user_1")) == 1


def test_missing_provider_usage_records_unknown_call_without_fake_zero_tokens(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    ledger = ModelMeteringLedger(store)
    provenance = ModelCallProvenance(
        provider="openai",
        model="test-model",
        request_id="resp_unknown_usage",
    )

    first = ledger.record_model_call(
        subject_id="user_1",
        world_revision=0,
        recorded_at=NOW,
        execution_class="background",
        wake_id="wake_unknown_usage",
        wake_reason="watch_match",
        model_round_index=0,
        usage=None,
        provenance=provenance,
    )
    second = ledger.record_model_call(
        subject_id="user_1",
        world_revision=9,
        recorded_at=NOW + timedelta(minutes=5),
        execution_class="background",
        wake_id="wake_unknown_usage",
        wake_reason="watch_match",
        model_round_index=0,
        usage=None,
        provenance=provenance,
    )

    assert first.record_id == second.record_id
    assert second.recorded_at == NOW
    assert first.provider == "openai"
    assert first.model == "test-model"
    assert first.provider_request_id == "resp_unknown_usage"
    assert first.usage_complete is False
    assert first.usage_source == "unavailable"
    assert first.input_tokens is None
    assert first.output_tokens is None
    assert first.total_tokens is None
    assert len(ledger.list_model_calls(subject_id="user_1")) == 1


def test_same_provider_response_id_replay_conflict_fails_closed(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    ledger = ModelMeteringLedger(store)
    usage = ModelUsage(
        input_tokens=7,
        output_tokens=3,
        total_tokens=10,
        provider="anthropic",
        model="test-claude",
        request_id="msg_conflict",
    )
    ledger.record_model_call(
        subject_id="user_1",
        world_revision=0,
        recorded_at=NOW,
        execution_class="background",
        wake_id="wake_1",
        wake_reason="watch_match",
        model_round_index=0,
        usage=usage,
    )

    with pytest.raises(RuntimeError, match="metering replay conflicts"):
        ledger.record_model_call(
            subject_id="user_1",
            world_revision=1,
            recorded_at=NOW + timedelta(minutes=1),
            execution_class="periodic_review",
            wake_id="wake_other",
            wake_reason="periodic_review",
            model_round_index=0,
            usage=usage,
        )


def test_metering_schema_additively_upgrades_background_attempt_link(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    with store._connection() as conn:
        conn.execute(
            """
            CREATE TABLE metering_records (
                record_id TEXT PRIMARY KEY,
                subject_id TEXT NOT NULL,
                world_revision INTEGER NOT NULL,
                recorded_at TEXT NOT NULL,
                execution_class TEXT NOT NULL,
                wake_id TEXT,
                session_id TEXT,
                wake_reason TEXT NOT NULL,
                model_round_index INTEGER NOT NULL,
                provider TEXT,
                model TEXT,
                provider_request_id TEXT,
                usage_complete INTEGER NOT NULL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                total_tokens INTEGER
            )
            """
        )
        conn.execute(
            """
            INSERT INTO metering_records(
                record_id, subject_id, world_revision, recorded_at,
                execution_class, wake_id, session_id, wake_reason,
                model_round_index, provider, model, provider_request_id,
                usage_complete, input_tokens, output_tokens, total_tokens
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "meter_legacy_existing", "user_1", 0, NOW.isoformat(),
                "background", None, None, "dimension_summary", 0,
                "legacy-provider", "legacy-model", "legacy-response-001",
                1, 8, 3, 11,
            ),
        )
        conn.commit()

    before = int(store.current_world_revision())
    ModelMeteringLedger(store)

    with store._connection() as conn:
        columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(metering_records)").fetchall()
        }
        indexes = {
            str(row["name"])
            for row in conn.execute("PRAGMA index_list(metering_records)").fetchall()
        }

    assert "background_attempt_id" in columns
    assert "reasoning_tokens" in columns
    assert "cached_input_tokens" in columns
    assert "usage_source" in columns
    assert "idx_meter_background_attempt" in indexes
    migrated_ledger = ModelMeteringLedger(store)
    legacy_records = migrated_ledger.list_model_calls(subject_id="user_1")
    legacy_record = next(item for item in legacy_records if item.record_id == "meter_legacy_existing")
    assert legacy_record.usage_complete is True
    assert legacy_record.usage_source == "legacy_unknown"
    assert legacy_record.total_tokens == 11

    migrated_record = migrated_ledger.record_model_call(
        subject_id="user_1",
        world_revision=before,
        recorded_at=NOW,
        execution_class="background",
        wake_reason="dimension_summary",
        model_round_index=0,
        usage=ModelUsage(
            input_tokens=9,
            output_tokens=4,
            reasoning_tokens=2,
            cached_input_tokens=3,
            total_tokens=15,
            provider="xai",
            model="migrated-schema-test",
            request_id="migrated-schema-request-001",
        ),
    )
    assert migrated_record.reasoning_tokens == 2
    assert migrated_record.cached_input_tokens == 3
    assert migrated_record.usage_source == "provider_reported"
    migrated_records = migrated_ledger.list_model_calls(subject_id="user_1")
    assert len(migrated_records) == 2
    assert legacy_record in migrated_records
    assert migrated_record in migrated_records
    assert int(store.current_world_revision()) == before



def test_estimated_provider_fallback_is_persisted_as_estimated_not_exact(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.db")
    ledger = ModelMeteringLedger(store)
    usage = ModelUsage(
        input_tokens=14,
        output_tokens=6,
        total_tokens=20,
        provider="grok",
        model="estimated-model",
        request_id="estimated-response-001",
        usage_source="estimated",
    )

    record = ledger.record_model_call(
        subject_id="user_1",
        world_revision=0,
        recorded_at=NOW,
        execution_class="user_interaction",
        wake_reason="user_interaction",
        model_round_index=0,
        usage=usage,
        provenance=ModelCallProvenance(
            provider="grok",
            model="estimated-model",
            request_id="estimated-response-001",
        ),
    )

    assert record.usage_complete is True
    assert record.usage_source == "estimated"
    assert (record.input_tokens, record.output_tokens, record.total_tokens) == (14, 6, 20)
    assert ledger.list_model_calls(subject_id="user_1") == (record,)

def test_metering_records_survive_sqlite_store_reopen(tmp_path):
    db = tmp_path / "metering-restart.sqlite"
    store = SQLiteWorldStore(db)
    ledger = ModelMeteringLedger(store)
    world_revision = int(store.current_world_revision())
    usage = ModelUsage(
        input_tokens=23,
        output_tokens=9,
        reasoning_tokens=4,
        cached_input_tokens=5,
        total_tokens=32,
        provider="synthetic-provider",
        model="synthetic-memory-maintenance",
        request_id="synthetic-metering-restart-001",
    )

    first = ledger.record_model_call(
        subject_id="synthetic_user_restart",
        world_revision=world_revision,
        recorded_at=NOW,
        execution_class="background",
        wake_id="synthetic-wake-restart",
        wake_reason="dimension_summary",
        model_round_index=0,
        usage=usage,
    )

    # A new store/ledger instance models a process restart against the same DB.
    reopened_store = SQLiteWorldStore(db)
    reopened_ledger = ModelMeteringLedger(reopened_store)
    assert int(reopened_store.current_world_revision()) == world_revision
    assert reopened_ledger.list_model_calls(
        subject_id="synthetic_user_restart"
    ) == (first,)

    # The provider response identity remains durable and replay-safe after restart.
    replay = reopened_ledger.record_model_call(
        subject_id="synthetic_user_restart",
        world_revision=world_revision,
        recorded_at=NOW,
        execution_class="background",
        wake_id="synthetic-wake-restart",
        wake_reason="dimension_summary",
        model_round_index=0,
        usage=usage,
    )
    assert replay == first
    assert reopened_ledger.list_model_calls(
        subject_id="synthetic_user_restart"
    ) == (first,)
    assert int(reopened_store.current_world_revision()) == world_revision
