"""Runtime-level metering contract for provider-generated dimension summaries."""

from datetime import datetime, timedelta, timezone
from typing import Any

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


def _instrument_metering_world_revision(runtime: FusedTurnRuntime, store: SQLiteWorldStore) -> list[tuple[str | None, int, int, int]]:
    """Assert each auxiliary metering write leaves the World revision untouched."""
    checks: list[tuple[str | None, int, int, int]] = []
    original_record_model_call = runtime.metering.record_model_call

    def checked_record_model_call(*args: Any, **kwargs: Any):
        before_revision = int(store.current_world_revision())
        record = original_record_model_call(*args, **kwargs)
        after_revision = int(store.current_world_revision())
        checks.append((record.provider_request_id, before_revision, after_revision, record.world_revision))
        assert after_revision == before_revision, (
            "record_model_call() must not advance the World revision: "
            f"{before_revision} -> {after_revision}"
        )
        return record

    runtime.metering.record_model_call = checked_record_model_call
    return checks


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
    metering_world_revision_checks = _instrument_metering_world_revision(runtime, store)
    before = int(store.current_world_revision())

    scheduled = runtime.run_due_dimension_summaries(
        now=CLOSED,
        scales=("day",),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )

    assert scheduled.failed == ()
    assert len(metering_world_revision_checks) == 1
    assert all(before_revision == after_revision for _, before_revision, after_revision, _ in metering_world_revision_checks)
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

    # The metering write itself is non-World. Summary and C14 Wake effects
    # are separate World commits, each with its own revision advance.
    assert not [
        payload
        for payload in store.list_payloads(subject_id="user_1")
        if payload.get("object_type") == "metering_record"
    ]



def test_dimension_summary_call_without_usage_or_provenance_is_persisted_unavailable(tmp_path):
    """A real summary call with no provider metadata must not vanish from the ledger."""
    from aios_core.runtime.metering import ModelMeteringLedger

    db = tmp_path / "summary-no-usage-no-provenance.sqlite"
    store = SQLiteWorldStore(db)
    ConversationIngestor(store).commit_turn(
        session_id="summary-no-provider-metadata",
        turn_index=1,
        user_text="合成测试：这条记录用于验证无 usage/provenance 的摘要调用。",
        assistant_text="合成测试：摘要仍应写入，但调用计量必须标记 unavailable。",
        occurred_at=DAY + timedelta(hours=9),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))

    def fake_stream_chat(messages, **kwargs):
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        return "合成摘要：原始来源保留，调用 token usage 与 request provenance 未由 provider 提供。", None, None

    # No network request is made; the fake adapter is explicitly test-only.
    provider.stream_chat = fake_stream_chat
    handler = provider.as_model_handler()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=handler,
        dimension_summary_handler=handler.summarize_dimension,
    )
    metering_world_revision_checks = _instrument_metering_world_revision(runtime, store)
    before = int(store.current_world_revision())

    scheduled = runtime.run_due_dimension_summaries(
        now=CLOSED,
        scales=("day",),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert len(metering_world_revision_checks) == 1
    assert all(before_revision == after_revision for _, before_revision, after_revision, _ in metering_world_revision_checks)
    assert len(scheduled.commits) == 1

    records = [
        item
        for item in runtime.metering.list_model_calls(subject_id="user_1")
        if item.wake_reason == "dimension_summary"
    ]
    assert len(records) == 1
    record = records[0]
    assert record.provider is None
    assert record.model is None
    assert record.provider_request_id is None
    assert record.usage_complete is False
    assert record.usage_source == "unavailable"
    assert record.input_tokens is None
    assert record.output_tokens is None
    assert record.total_tokens is None
    assert record.reasoning_tokens is None
    assert record.cached_input_tokens is None
    assert record.world_revision == before

    # Unavailable usage and absent provenance remain explicit after a process restart.
    reopened = SQLiteWorldStore(db)
    persisted = [
        item
        for item in ModelMeteringLedger(reopened).list_model_calls(subject_id="user_1")
        if item.wake_reason == "dimension_summary"
    ]
    assert len(persisted) == 1
    assert persisted[0].record_id == record.record_id
    assert persisted[0].usage_source == "unavailable"
    assert persisted[0].usage_complete is False
    assert persisted[0].provider_request_id is None
    assert persisted[0].total_tokens is None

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


def test_t2_provider_call_is_metered_by_runtime_without_becoming_world_memory(tmp_path):
    from aios_core.runtime.grok_provider import TurnCompletion

    db = tmp_path / "t2-meter-world.db"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))

    main_usage = ModelUsage(
        input_tokens=18, output_tokens=8, total_tokens=26,
        provider="xai", model="main-test", request_id="main-turn-request",
    )
    main_provenance = ModelCallProvenance(
        provider="xai", model="main-test", request_id="main-turn-request",
    )
    t2_usage = ModelUsage(
        input_tokens=27, output_tokens=11, reasoning_tokens=3,
        cached_input_tokens=6, total_tokens=41,
        provider="xai", model="t2-test", request_id="t2-memory-request",
    )
    t2_provenance = ModelCallProvenance(
        provider="xai", model="t2-test", request_id="t2-memory-request",
    )

    def fake_stream_chat_with_tools(messages, *, model=None, tools=None, **kwargs):
        return TurnCompletion(
            text="我会按本轮明确证据回应。",
            usage=main_usage,
            provenance=main_provenance,
            tool_calls=(),
        )

    def fake_stream_chat(messages, *, model=None, **kwargs):
        return (
            '{"call":"commit_ai_world_claim","arguments":{'
            '"domain":"user_understanding",'
            '"statement":"用户长期维护 AIOS 多维记忆主线。",'
            '"confidence":0.94,"tags":["core_context"]}}',
            t2_usage,
            t2_provenance,
        )

    provider.stream_chat_with_tools = fake_stream_chat_with_tools
    provider.stream_chat = fake_stream_chat
    handler = provider.as_model_handler()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=handler,
        durable_fact_extractor=handler.extract_durable_facts,
    )
    start = DAY + timedelta(hours=12)
    result = runtime.run_turn(
        session_id="t2-metered",
        turn_index=1,
        user_input="我长期维护 AIOS 多维记忆主线。",
        occurred_at=start,
    )
    assert result.durable_fact_extraction_error is None
    assert len(result.extracted_durable_facts) == 1

    records = runtime.metering.list_model_calls(subject_id="user_1")
    t2_records = [
        item for item in records
        if item.wake_reason == "durable_memory_maintenance"
    ]
    assert len(t2_records) == 1
    record = t2_records[0]
    assert record.provider_request_id == "t2-memory-request"
    assert record.model == "t2-test"
    assert record.input_tokens == 27
    assert record.output_tokens == 11
    assert record.reasoning_tokens == 3
    assert record.cached_input_tokens == 6
    assert record.total_tokens == 41
    assert record.session_id == "t2-metered"
    # The ledger record is written after source observations and before the
    # derived Claim; it must not itself advance or become a WorldObject.
    claim_id = result.extracted_durable_facts[0]["claim"]["claim_id"]
    claim = store.get_payload(claim_id)
    assert record.world_revision < int(store.current_world_revision())
    assert all(
        item.get("object_id") != record.record_id
        for item in store.list_payloads(subject_id="user_1")
    )



def test_dimension_summary_scheduler_uses_raw_provider_sse_and_persists_usage(tmp_path):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    requests = []
    request_id = "dimension-summary-raw-sse-001"
    model = "grok-summary-local-e2e"
    events = [
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {"content": "本轮对话记录了用户正在验证多维记忆主线。"}}],
        },
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {}, "finish_reason": "stop"}],
        },
        {
            "id": request_id,
            "model": model,
            "usage": {
                "prompt_tokens": 64,
                "completion_tokens": 18,
                "total_tokens": 86,
                "completion_tokens_details": {"reasoning_tokens": 4},
                "prompt_tokens_details": {"cached_tokens": 20},
            },
        },
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            requests.append(payload)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for item in events:
                self.wfile.write(
                    b"data: " + json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n\n"
                )
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        db = tmp_path / "summary-provider-e2e.sqlite"
        store = SQLiteWorldStore(db)
        ConversationIngestor(store).commit_turn(
            session_id="summary-provider-e2e",
            turn_index=1,
            user_text="我正在验证多维记忆主线。",
            assistant_text="先保留本轮原始证据，再生成单维度总结。",
            occurred_at=DAY + timedelta(hours=9),
        )
        index = WorldSearchIndex(db, store=store)
        index.rebuild()
        provider = GrokStreamingProvider(
            GrokProviderConfig(
                base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                api_key="test-only-local-token",
                timeout_seconds=3.0,
            )
        )
        handler = provider.as_model_handler()
        runtime = FusedTurnRuntime(
            store=store,
            index=index,
            model_handler=handler,
            dimension_summary_handler=handler.summarize_dimension,
        )
        metering_world_revision_checks = _instrument_metering_world_revision(runtime, store)
        before = int(store.current_world_revision())

        scheduled = runtime.run_due_dimension_summaries(
            now=CLOSED,
            scales=("day",),
            dimensions=(INTERACTION_DIMENSION,),
            max_jobs=8,
        )

        assert scheduled.failed == ()
        assert len(metering_world_revision_checks) == 1
        assert all(before_revision == after_revision for _, before_revision, after_revision, _ in metering_world_revision_checks)
        assert len(scheduled.commits) == 1
        assert len(requests) == 1
        request_body = json.dumps(requests[0], ensure_ascii=False)
        assert INTERACTION_DIMENSION in request_body
        assert "我正在验证多维记忆主线。" in request_body
        summaries = [
            item for item in store.list_payloads(subject_id="user_1")
            if item.get("object_type") == "summary"
        ]
        assert summaries
        assert any("多维记忆主线" in item.get("content", "") for item in summaries)

        records = runtime.metering.list_model_calls(subject_id="user_1")
        summary_records = [
            item for item in records if item.wake_reason == "dimension_summary"
        ]
        assert len(summary_records) == 1
        record = summary_records[0]
        assert record.provider_request_id == request_id
        assert record.model == model
        assert record.usage_source == "provider_reported"
        assert record.input_tokens == 64
        assert record.output_tokens == 18
        assert record.reasoning_tokens == 4
        assert record.cached_input_tokens == 20
        assert record.total_tokens == 86
        assert record.world_revision == before

        # The auxiliary ledger is durable across a process/store restart. Reopen
        # the same SQLite database and recover exact provider provenance and usage.
        from aios_core.runtime.metering import ModelMeteringLedger

        reopened_store = SQLiteWorldStore(db)
        reopened_ledger = ModelMeteringLedger(reopened_store)
        persisted = [
            item
            for item in reopened_ledger.list_model_calls(subject_id="user_1")
            if item.wake_reason == "dimension_summary"
        ]
        assert len(persisted) == 1
        recovered = persisted[0]
        assert recovered.provider == "grok"
        assert recovered.model == model
        assert recovered.provider_request_id == request_id
        assert recovered.usage_source == "provider_reported"
        assert recovered.input_tokens == 64
        assert recovered.output_tokens == 18
        assert recovered.reasoning_tokens == 4
        assert recovered.cached_input_tokens == 20
        assert recovered.total_tokens == 86
        assert recovered.world_revision == before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)



def test_week_summary_provider_usage_and_week3_search_survive_restart(tmp_path):
    """One synthetic provider-backed WEEK rebuild joins usage and recall evidence.

    The loopback provider only proves request/provenance plumbing. It is not
    evidence of real-model summary quality or semantic accuracy.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.models import Observation
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent
    from aios_core.runtime.metering import ModelMeteringLedger
    from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

    db = tmp_path / "week-summary-provider-restart.sqlite"
    store = SQLiteWorldStore(db)
    ConversationIngestor(store).commit_turn(
        session_id="week-summary-provider-e2e",
        turn_index=1,
        user_text="本周持续推进多维记忆主线，并保留来源证据。",
        assistant_text="本周先验证总结来源、维度归属与聊天回读。",
        occurred_at=DAY + timedelta(hours=9),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    # First publish WEEK@1 with deterministic fixture content, then add a
    # late-arriving fact. The next run must stale the old revision and rebuild
    # the same weekly identity as WEEK@3.
    initial_scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=lambda prepared: (
            f"fixture {prepared.granularity} summary for {prepared.dimension}"
        ),
        enable_daily_digest=False,
    )
    initial = initial_scheduler.run_due(
        now=DAY + timedelta(days=2),
        scales=(SummaryScale.DAY, SummaryScale.WEEK),
        dimensions=(INTERACTION_DIMENSION,),
        max_jobs=10,
    )
    assert initial.failed == ()
    initial_week = next(
        store.get_payload(item.object_id, revision=item.revision)
        for item in initial.commits
        if store.get_payload(item.object_id, revision=item.revision).get("granularity") == "week"
    )
    assert initial_week["revision"] == 1

    late_at = DAY + timedelta(days=2, minutes=1)
    late = Observation(
        object_id="obs_week_summary_provider_late_fact",
        subject_id="user_1",
        occurred=TemporalExtent.point(DAY + timedelta(hours=8)),
        learned_at=late_at,
        recorded_at=late_at,
        created_by="week-summary-provider-e2e",
        source_kind="test_external",
        modality="text",
        value="补录的历史事实：该周还完成了一次垃圾信息拦截回归。",
        metadata={"dimension": INTERACTION_DIMENSION},
    )
    store.commit(
        [late],
        OperationRequest(
            operation_name="test.week_summary_provider_late_fact",
            expected_world_revision=store.current_world_revision(),
            reason="backfill a historical weekly source before provider rebuild",
            idempotency_key="week-summary-provider-late-fact",
            source_class=SourceClass.USER,
        ),
    )

    requests: list[dict[str, Any]] = []
    day_request_id = "week-summary-day-provider-001"
    week_request_id = "week-summary-week-provider-001"
    model_name = "grok-week-summary-local-e2e"

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            requests.append(payload)
            prompt = "\n".join(
                str(item.get("content") or "")
                for item in payload.get("messages", [])
            )
            is_week = '"granularity": "week"' in prompt
            request_id = week_request_id if is_week else day_request_id
            summary_text = (
                "本周总结：持续推进记忆主线；补录事实显示完成垃圾信息拦截回归。"
                if is_week
                else "当日总结：持续推进多维记忆主线。"
            )
            events = [
                {
                    "id": request_id,
                    "model": model_name,
                    "choices": [{"delta": {"content": summary_text}}],
                },
                {
                    "id": request_id,
                    "model": model_name,
                    "choices": [{"delta": {}, "finish_reason": "stop"}],
                },
                {
                    "id": request_id,
                    "model": model_name,
                    "usage": {
                        "prompt_tokens": 71 if is_week else 41,
                        "completion_tokens": 24 if is_week else 13,
                        "total_tokens": 101 if is_week else 56,
                        "completion_tokens_details": {"reasoning_tokens": 6 if is_week else 2},
                        "prompt_tokens_details": {"cached_tokens": 17 if is_week else 9},
                    },
                },
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for item in events:
                self.wfile.write(
                    b"data: " + json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n\n"
                )
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # The production scheduler is created after a clean process/store restart.
        reopened = SQLiteWorldStore(db)
        reopened_index = WorldSearchIndex(db, store=reopened)
        reopened_index.rebuild()
        provider = GrokStreamingProvider(
            GrokProviderConfig(
                base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                api_key="test-only-local-token",
                timeout_seconds=3.0,
            )
        )
        handler = provider.as_model_handler()
        runtime = FusedTurnRuntime(
            store=reopened,
            index=reopened_index,
            model_handler=handler,
            dimension_summary_handler=handler.summarize_dimension,
        )
        metering_world_revision_checks = _instrument_metering_world_revision(runtime, reopened)
        rebuilt = runtime.run_due_dimension_summaries(
            now=late_at + timedelta(minutes=5),
            scales=("day", "week"),
            dimensions=(INTERACTION_DIMENSION,),
            max_jobs=10,
        )
        assert rebuilt.failed == ()
        assert len(metering_world_revision_checks) == 2
        assert {item[0] for item in metering_world_revision_checks} == {day_request_id, week_request_id}
        assert all(before_revision == after_revision for _, before_revision, after_revision, _ in metering_world_revision_checks)
        assert rebuilt.truncated is False
        assert len(rebuilt.commits) == 2
        assert len(requests) == 2

        current_week = next(
            reopened.get_payload(item.object_id, revision=item.revision)
            for item in rebuilt.commits
            if reopened.get_payload(item.object_id, revision=item.revision).get("granularity") == "week"
        )
        assert current_week["object_id"] == initial_week["object_id"]
        assert current_week["revision"] == 3
        assert current_week["summary_status"] == "current"
        assert "垃圾信息拦截回归" in current_week["content"]
        assert any(
            ref["object_id"] == late.object_id and ref["revision"] == 1
            for ref in current_week["source_refs"]
        )

        week_prompt = next(
            "\n".join(str(item.get("content") or "") for item in request.get("messages", []))
            for request in requests
            if '"granularity": "week"' in "\n".join(
                str(item.get("content") or "") for item in request.get("messages", [])
            )
        )
        assert INTERACTION_DIMENSION in week_prompt
        assert "补录的历史事实" in week_prompt

        # The WEEK model call is metered against the pre-publication World view;
        # the metering record itself is not a World object/revision.
        records = [
            item
            for item in runtime.metering.list_model_calls(subject_id="user_1")
            if item.wake_reason == "dimension_summary"
        ]
        assert len(records) == 2
        week_record = next(item for item in records if item.provider_request_id == week_request_id)
        assert week_record.provider == "grok"
        assert week_record.model == model_name
        assert week_record.usage_source == "provider_reported"
        assert week_record.usage_complete is True
        assert week_record.input_tokens == 71
        assert week_record.output_tokens == 24
        assert week_record.total_tokens == 101
        assert week_record.reasoning_tokens == 6
        assert week_record.cached_input_tokens == 17
        week_metering_revision = next(item for item in metering_world_revision_checks if item[0] == week_request_id)
        assert week_record.world_revision == week_metering_revision[1]
        assert week_metering_revision[2] == week_metering_revision[1]

        # A second clean restart must recover both the exact metering provenance
        # and the exact current weekly Summary revision through search_mind.
        final_store = SQLiteWorldStore(db)
        final_index = WorldSearchIndex(db, store=final_store)
        final_index.rebuild()
        final_ledger = ModelMeteringLedger(final_store)
        persisted_week_records = [
            item
            for item in final_ledger.list_model_calls(subject_id="user_1")
            if item.wake_reason == "dimension_summary"
            and item.provider_request_id == week_request_id
        ]
        assert len(persisted_week_records) == 1
        persisted_week_record = persisted_week_records[0]
        assert persisted_week_record.model == model_name
        assert persisted_week_record.usage_source == "provider_reported"
        assert persisted_week_record.input_tokens == 71
        assert persisted_week_record.output_tokens == 24
        assert persisted_week_record.total_tokens == 101
        assert persisted_week_record.reasoning_tokens == 6
        assert persisted_week_record.cached_input_tokens == 17

        searched = final_index.search_mind(
            subject="user_1",
            dimension=INTERACTION_DIMENSION,
            object_types=("summary",),
            time_range=(DAY - timedelta(days=7), DAY + timedelta(days=7)),
            limit=20,
        )
        assert any(
            item.object_id == current_week["object_id"] and item.revision == 3
            for item in searched.hits
        )
        recovered_week = final_store.get_payload(current_week["object_id"])
        assert recovered_week["revision"] == 3
        assert recovered_week["content"] == current_week["content"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)



def test_ai_self_summary_auxiliary_usage_is_metered_under_self_owner(tmp_path):
    """Provider usage for an AI-self-owned summary must stay in the AI-self ledger."""
    from aios_core.cleaning.admission import (
        AI_SELF_MAINTENANCE_DIMENSION,
        AI_SELF_SUBJECT_ID,
    )
    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.models import Observation
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import TemporalExtent
    from aios_core.runtime.metering import ModelMeteringLedger

    db = tmp_path / "ai-self-summary-owner-metering.sqlite"
    store = SQLiteWorldStore(db)
    occurred_at = DAY + timedelta(hours=9)
    observation = Observation(
        object_id="obs_ai_self_summary_metering_001",
        subject_id=AI_SELF_SUBJECT_ID,
        occurred=TemporalExtent.point(occurred_at),
        learned_at=occurred_at,
        recorded_at=occurred_at,
        created_by="test:ai-self-summary-metering",
        source_kind="sensor",
        modality="text",
        value="我会先逐项核对证据和来源，再给出结论。",
        metadata={"dimension": AI_SELF_MAINTENANCE_DIMENSION},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name="test.ai_self_summary_metering.source",
            expected_world_revision=store.current_world_revision(),
            reason="seed an AI-self-owned maintenance observation",
            idempotency_key="test:ai-self-summary-metering:source",
            source_class=SourceClass.SENSOR,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    provider = GrokStreamingProvider(GrokProviderConfig(api_key="test-only"))
    usage = ModelUsage(
        input_tokens=43,
        output_tokens=17,
        reasoning_tokens=4,
        cached_input_tokens=8,
        total_tokens=64,
        provider="xai",
        model="ai-self-summary-owner-test",
        request_id="ai-self-summary-owner-request-001",
    )
    provenance = ModelCallProvenance(
        provider="xai",
        model="ai-self-summary-owner-test",
        request_id="ai-self-summary-owner-request-001",
    )

    def fake_stream_chat(messages, **kwargs):
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert AI_SELF_MAINTENANCE_DIMENSION in messages[1]["content"]
        return "AI Self 总结：先逐项核对证据和来源，再给出结论。", usage, provenance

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
        dimensions=(AI_SELF_MAINTENANCE_DIMENSION,),
        max_jobs=8,
    )
    assert scheduled.failed == ()
    assert len(scheduled.commits) == 1

    summary = store.get_payload(
        scheduled.commits[0].object_id,
        revision=scheduled.commits[0].revision,
    )
    assert summary["subject_id"] == AI_SELF_SUBJECT_ID
    assert summary["metadata"]["dimension"] == AI_SELF_MAINTENANCE_DIMENSION
    assert summary["summary_status"] == "current"
    assert {
        (item["object_id"], item["revision"])
        for item in summary["source_refs"]
    } == {(observation.object_id, 1)}

    ledger = ModelMeteringLedger(store)
    self_records = [
        item
        for item in ledger.list_model_calls(subject_id=AI_SELF_SUBJECT_ID)
        if item.provider_request_id == "ai-self-summary-owner-request-001"
    ]
    user_records = [
        item
        for item in ledger.list_model_calls(subject_id="user_1")
        if item.provider_request_id == "ai-self-summary-owner-request-001"
    ]
    assert len(self_records) == 1
    assert user_records == ()
    record = self_records[0]
    assert record.subject_id == AI_SELF_SUBJECT_ID
    assert record.provider == "xai"
    assert record.model == "ai-self-summary-owner-test"
    assert record.wake_reason == "dimension_summary"
    assert record.usage_source == "provider_reported"
    assert record.usage_complete is True
    assert record.input_tokens == 43
    assert record.output_tokens == 17
    assert record.total_tokens == 64
    assert record.reasoning_tokens == 4
    assert record.cached_input_tokens == 8
    assert record.world_revision == before

    # A fresh process must recover the owner-attributed usage/provenance and
    # retrieve the exact AI Self Summary from the rebuilt searchable projection.
    reopened = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened)
    reopened_index.rebuild()
    reopened_ledger = ModelMeteringLedger(reopened)
    reopened_self_records = [
        item
        for item in reopened_ledger.list_model_calls(subject_id=AI_SELF_SUBJECT_ID)
        if item.provider_request_id == "ai-self-summary-owner-request-001"
    ]
    reopened_user_records = [
        item
        for item in reopened_ledger.list_model_calls(subject_id="user_1")
        if item.provider_request_id == "ai-self-summary-owner-request-001"
    ]
    assert len(reopened_self_records) == 1
    assert reopened_user_records == ()
    reopened_record = reopened_self_records[0]
    assert reopened_record.subject_id == AI_SELF_SUBJECT_ID
    assert reopened_record.usage_source == "provider_reported"
    assert reopened_record.input_tokens == 43
    assert reopened_record.output_tokens == 17
    assert reopened_record.total_tokens == 64
    assert reopened_record.reasoning_tokens == 4
    assert reopened_record.cached_input_tokens == 8

    self_search = reopened_index.search_mind(
        subject=AI_SELF_SUBJECT_ID,
        dimension=AI_SELF_MAINTENANCE_DIMENSION,
        object_types=("summary",),
        time_range=(DAY - timedelta(days=7), DAY + timedelta(days=7)),
        limit=20,
    )
    assert any(
        item.object_id == summary["object_id"]
        and item.revision == summary["revision"]
        for item in self_search.hits
    )
