"""Runtime-level metering contract for provider-generated dimension summaries."""

from datetime import datetime, timedelta, timezone

from aios_core.ingest.conversation import ConversationIngestor, INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelCallProvenance, ModelDirective, ModelUsage, RuntimeSnapshot
from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore

UTC = timezone.utc
DAY = datetime(2026, 9, 20, 0, 0, tzinfo=UTC)
CLOSED = DAY + timedelta(days=1, minutes=1)


def _unused_model_handler(_snapshot: RuntimeSnapshot) -> ModelDirective:
    return ModelDirective(response="unused by the scheduled summary test")


def test_dimension_summary_runtime_records_usage_outside_world_revision(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    ingest = ConversationIngestor(store)
    ingest.commit_turn(
        session_id="summary-meter",
        turn_index=1,
        user_text="索引机制仍在验证阶段。",
        assistant_text="先保留原始证据并等待验证。",
        occurred_at=DAY + timedelta(hours=9),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    usage = ModelUsage(
        input_tokens=32,
        output_tokens=14,
        reasoning_tokens=5,
        cached_input_tokens=7,
        total_tokens=51,
        provider="xai",
        model="summary-meter-test",
        request_id="summary-meter-request-001",
    )
    provenance = ModelCallProvenance(
        provider="xai",
        model="summary-meter-test",
        request_id="summary-meter-request-001",
    )

    def fake_stream_chat(messages, **kwargs):
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        return "索引机制仍处于验证阶段，原始证据应继续保留。", usage, provenance

    provider.stream_chat = fake_stream_chat
    handler = provider.as_model_handler()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=handler,
        dimension_summary_handler=handler.summarize_dimension,
    )
    before = int(store.current_world_revision())

    scheduled = runtime.run_due_dimension_summaries(
        now=CLOSED,
        scales=("day",),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )

    assert scheduled.failed == ()
    assert scheduled.commits
    records = runtime.metering.list_model_calls(subject_id="user_1")
    summary_records = [
        item for item in records if item.wake_reason == "dimension_summary"
    ]
    assert len(summary_records) == 1
    record = summary_records[0]
    assert record.provider == "xai"
    assert record.model == "summary-meter-test"
    assert record.provider_request_id == "summary-meter-request-001"
    assert record.input_tokens == 32
    assert record.output_tokens == 14
    assert record.total_tokens == 51
    assert record.reasoning_tokens == 5
    assert record.cached_input_tokens == 7
    assert record.world_revision == before

    # The metering write itself is non-World. Only the actual Summary commit
    # advances the World revision.
    assert int(store.current_world_revision()) == before + len(scheduled.commits)
    assert not [
        payload
        for payload in store.list_payloads(subject_id="user_1")
        if payload.get("object_type") == "metering_record"
    ]


def test_auxiliary_usage_with_missing_usage_is_not_faked_as_zero(tmp_path):
    from aios_core.runtime.metering import ModelMeteringLedger

    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ledger = ModelMeteringLedger(store)
    before = int(store.current_world_revision())
    provenance = ModelCallProvenance(
        provider="xai",
        model="summary-meter-test",
        request_id="summary-meter-missing-usage",
    )
    record = ledger.record_model_call(
        subject_id="user_1",
        world_revision=before,
        recorded_at=CLOSED,
        execution_class="background",
        wake_reason="dimension_summary",
        model_round_index=0,
        usage=None,
        provenance=provenance,
    )
    assert record.usage_complete is False
    assert record.input_tokens is None
    assert record.output_tokens is None
    assert record.reasoning_tokens is None
    assert record.cached_input_tokens is None
    assert int(store.current_world_revision()) == before
