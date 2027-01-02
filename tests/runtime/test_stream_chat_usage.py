"""Raw SSE usage parsing for the ordinary stream_chat provider path."""

from __future__ import annotations

import json
import threading

import pytest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider
from aios_core.runtime.metering import ModelMeteringLedger
from aios_core.storage.sqlite_store import SQLiteWorldStore


def _run_stream(lines: list[dict[str, Any]]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for item in lines:
                self.wfile.write(b"data: " + json.dumps(item).encode("utf-8") + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        provider = GrokStreamingProvider(
            GrokProviderConfig(
                base_url=f"http://127.0.0.1:{port}",
                api_key="test-only",
                timeout_seconds=5.0,
            )
        )
        return provider.stream_chat([{"role": "user", "content": "请做一次计量解析测试。"}])
    finally:
        server.shutdown()
        server.server_close()


def test_stream_chat_raw_sse_records_reasoning_and_cached_input_tokens(tmp_path):
    request_id = "ordinary-stream-usage-001"
    model = "grok-raw-sse-test"
    text, usage, provenance = _run_stream([
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {"content": "解析成功。"}}],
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
                "prompt_tokens": 120,
                "completion_tokens": 10,
                "total_tokens": 137,
                "completion_tokens_details": {"reasoning_tokens": 7},
                "prompt_tokens_details": {"cached_tokens": 96},
            },
        },
    ])

    assert text == "解析成功。"
    assert usage.usage_source == "provider_reported"
    assert usage.input_tokens == 120
    assert usage.output_tokens == 10
    assert usage.reasoning_tokens == 7
    assert usage.cached_input_tokens == 96
    assert usage.total_tokens == 137
    assert provenance.request_id == request_id
    assert provenance.model == model

    # Close the real provider-parser -> usage object -> durable ledger path.
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ledger = ModelMeteringLedger(store)
    record = ledger.record_model_call(
        subject_id="user_1",
        world_revision=int(store.current_world_revision()),
        recorded_at=datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc),
        execution_class="user_interaction",
        wake_reason="user_interaction",
        model_round_index=0,
        usage=usage,
        provenance=provenance,
    )
    assert record.usage_source == "provider_reported"
    assert record.reasoning_tokens == 7
    assert record.cached_input_tokens == 96
    assert record.total_tokens == 137


def test_stream_chat_missing_raw_usage_is_explicitly_estimated(tmp_path):
    _, usage, provenance = _run_stream([
        {
            "id": "ordinary-stream-no-usage-001",
            "model": "grok-no-usage-test",
            "choices": [
                {"delta": {"content": "缺少 provider usage 时只产生估算值。"}},
                {"delta": {}, "finish_reason": "stop"},
            ],
        },
    ])

    assert provenance.request_id == "ordinary-stream-no-usage-001"
    assert usage.usage_source == "estimated"
    assert usage.input_tokens is not None and usage.input_tokens > 0
    assert usage.output_tokens is not None and usage.output_tokens > 0
    assert usage.total_tokens == usage.input_tokens + usage.output_tokens
    assert usage.reasoning_tokens is None
    assert usage.cached_input_tokens is None

    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ledger = ModelMeteringLedger(store)
    record = ledger.record_model_call(
        subject_id="user_1",
        world_revision=int(store.current_world_revision()),
        recorded_at=datetime(2026, 10, 26, 12, 1, tzinfo=timezone.utc),
        execution_class="user_interaction",
        wake_reason="user_interaction",
        model_round_index=0,
        usage=usage,
        provenance=provenance,
    )
    assert record.usage_source == "estimated"
    assert record.usage_complete is True
    assert record.total_tokens == usage.total_tokens

def test_stream_chat_partial_provider_usage_is_not_reported_as_exact(tmp_path):
    request_id = "ordinary-stream-partial-usage-001"
    _, usage, provenance = _run_stream([
        {
            "id": request_id,
            "model": "grok-partial-usage-test",
            "choices": [{"delta": {"content": "部分 usage 不能伪装成精确计量。"}}],
        },
        {
            "id": request_id,
            "model": "grok-partial-usage-test",
            "choices": [{"delta": {}, "finish_reason": "stop"}],
        },
        {
            "id": request_id,
            "model": "grok-partial-usage-test",
            "usage": {
                "prompt_tokens": 120,
                "total_tokens": 130,
                # completion_tokens is intentionally absent.
            },
        },
    ])

    assert provenance.request_id == request_id
    assert usage.usage_source == "estimated"
    assert usage.input_tokens is not None and usage.input_tokens > 0
    assert usage.output_tokens is not None and usage.output_tokens > 0
    assert usage.total_tokens == usage.input_tokens + usage.output_tokens
    assert usage.reasoning_tokens is None
    assert usage.cached_input_tokens is None

    store = SQLiteWorldStore(tmp_path / "partial-usage.sqlite")
    record = ModelMeteringLedger(store).record_model_call(
        subject_id="user_1",
        world_revision=int(store.current_world_revision()),
        recorded_at=datetime(2026, 10, 26, 12, 2, tzinfo=timezone.utc),
        execution_class="user_interaction",
        wake_reason="user_interaction",
        model_round_index=0,
        usage=usage,
        provenance=provenance,
    )
    assert record.usage_source == "estimated"
    assert record.usage_complete is True
    assert record.input_tokens == usage.input_tokens
    assert record.output_tokens == usage.output_tokens



@pytest.mark.parametrize(
    ("usage_payload", "expected_usage_source", "expected_cached_tokens"),
    [
        pytest.param(None, "estimated", None, id="no-raw-usage"),
        pytest.param(
            {"prompt_tokens": 13, "completion_tokens": 7, "total_tokens": 20},
            "provider_reported",
            None,
            id="cache-field-missing",
        ),
        pytest.param(
            {
                "prompt_tokens": 13,
                "completion_tokens": 7,
                "total_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": -1},
            },
            "provider_reported",
            None,
            id="cache-field-negative",
        ),
        pytest.param(
            {
                "prompt_tokens": 13,
                "completion_tokens": 7,
                "total_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": "synthetic_invalid"},
            },
            "provider_reported",
            None,
            id="cache-field-invalid-type",
        ),
        pytest.param(
            {
                "prompt_tokens": 13,
                "completion_tokens": 7,
                "total_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": 5},
            },
            "provider_reported",
            5,
            id="cache-field-positive",
        ),
    ],
)
def test_stream_chat_cached_input_tokens_remain_optional(
    usage_payload, expected_usage_source, expected_cached_tokens
):
    request_id = "synthetic-stream-cached-token-optional-001"
    model = "synthetic-grok-cached-token-test"
    lines = [
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {"content": "synthetic_test_only usage response"}}],
        },
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {}, "finish_reason": "stop"}],
        },
    ]
    if usage_payload is not None:
        lines.append({"id": request_id, "model": model, "usage": usage_payload})

    text, usage, provenance = _run_stream(lines)

    assert text == "synthetic_test_only usage response"
    assert usage.usage_source == expected_usage_source
    assert usage.cached_input_tokens == expected_cached_tokens
    assert usage.input_tokens is not None and usage.input_tokens > 0
    assert usage.output_tokens is not None and usage.output_tokens > 0
    assert usage.total_tokens >= usage.input_tokens + usage.output_tokens
    assert provenance.request_id == request_id
    assert provenance.model == model
    assert usage.model == provenance.model
