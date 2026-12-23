"""Raw SSE usage parsing for the ordinary stream_chat provider path."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider


def _run_stream(lines: list[dict[str, Any]]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for item in lines:
                self.wfile.write(b"data: " + json.dumps(item).encode("utf-8") + b"\\n\\n")
            self.wfile.write(b"data: [DONE]\\n\\n")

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


def test_stream_chat_raw_sse_records_reasoning_and_cached_input_tokens():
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


def test_stream_chat_missing_raw_usage_is_explicitly_estimated():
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
