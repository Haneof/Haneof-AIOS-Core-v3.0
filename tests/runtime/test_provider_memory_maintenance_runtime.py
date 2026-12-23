"""Provider-to-runtime end-to-end tests for durable memory maintenance.

The provider is exercised over a loopback OpenAI-compatible SSE endpoint. No
credentials or paid API are used; the real parser, FusedTurnRuntime, cognition
writer, current-claim reader, and metering ledger remain in the path.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from aios_core.ai_world import AIWorldDomain
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore

UTC = timezone.utc
START = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)


def _sse_response(request_id: str, model: str, text: str, prompt_tokens: int, completion_tokens: int):
    return [
        {
            "id": request_id,
            "model": model,
            "choices": [{"delta": {"content": text}}],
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
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "completion_tokens_details": {"reasoning_tokens": 0},
                "prompt_tokens_details": {"cached_tokens": 0},
            },
        },
    ]


def test_provider_sse_add_revise_then_next_chat_reads_current_memory(tmp_path):
    claim_id_box: dict[str, str] = {}
    add_json = (
        '{"call":"commit_ai_world_claim","arguments":{'
        '"domain":"user_understanding",'
        '"statement":"用户长期维护 AIOS 多维记忆主线。",'
        '"confidence":0.94,"tags":["core_context"]}}'
    )
    revise_json = (
        '{"call":"revise_claim","arguments":{'
        '"domain":"user_understanding",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":1},'
        '"reason":"用户明确补充了主线验收职责。",'
        '"replacement_content":"用户长期维护 AIOS 多维记忆主线，并负责验证与验收。",'
        '"confidence":0.97}}'
    )
    silence = "<AIOS_SILENCE>"
    responses = [
        _sse_response("main-turn-001", "grok-local-e2e", "收到，我会按本轮内容回应。", 24, 8),
        _sse_response("t2-add-001", "grok-local-e2e", add_json, 32, 12),
        _sse_response("main-turn-002", "grok-local-e2e", "我会沿用已存储的主线事实。", 29, 9),
        # The placeholder is replaced after turn 1 has produced its real Claim ID.
        None,
        _sse_response("main-turn-003", "grok-local-e2e", "我会基于修订后的当前记忆继续。", 31, 9),
        _sse_response("t2-silence-003", "grok-local-e2e", silence, 20, 2),
    ]
    observed_requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            index = len(observed_requests)
            observed_requests.append(payload)
            response = responses[index]
            if response is None:
                assert claim_id_box["claim_id"]
                text = revise_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response("t2-revise-002", "grok-local-e2e", text, 38, 15)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for item in response:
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
        db = tmp_path / "provider-memory-e2e.sqlite"
        store = SQLiteWorldStore(db)
        index = WorldSearchIndex(db, store=store)
        index.rebuild()
        provider = GrokStreamingProvider(
            GrokProviderConfig(
                base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                api_key="test-only-local-token",
                timeout_seconds=3.0,
            )
        )
        runtime = FusedTurnRuntime(
            store=store,
            index=index,
            model_handler=provider.as_model_handler(),
            durable_fact_extractor=provider.extract_durable_facts,
        )

        first = runtime.run_turn(
            session_id="provider-memory-e2e",
            turn_index=1,
            user_input="我长期维护 AIOS 多维记忆主线。",
            occurred_at=START,
        )
        assert first.durable_fact_extraction_error is None
        assert len(first.extracted_durable_facts) == 1
        assert first.extracted_durable_facts[0]["action"] == "add"
        claim_id = first.extracted_durable_facts[0]["claim"]["claim_id"]
        claim_id_box["claim_id"] = claim_id
        first_claim = store.get_payload(claim_id)
        assert first_claim["revision"] == 1
        assert first_claim["status"] == "active"
        assert first_claim["metadata"]["ai_domain"] == "user_understanding"
        assert first_claim["subject_id"] == "user_1"

        second = runtime.run_turn(
            session_id="provider-memory-e2e",
            turn_index=2,
            user_input="补充：我还负责多维记忆主线的验证与验收。",
            occurred_at=START + timedelta(minutes=1),
        )
        assert second.durable_fact_extraction_error is None
        assert len(second.extracted_durable_facts) == 1
        assert second.extracted_durable_facts[0]["action"] == "revise"
        revised_claim = store.get_payload(claim_id)
        assert revised_claim["revision"] == 2
        assert revised_claim["status"] == "active"
        assert revised_claim["content"] == "用户长期维护 AIOS 多维记忆主线，并负责验证与验收。"
        assert store.get_payload(claim_id, revision=1)["content"] == "用户长期维护 AIOS 多维记忆主线。"

        # The following ordinary user turn uses the provider's real prompt builder.
        # Its main-chat request must include the exact latest claim revision.
        third = runtime.run_turn(
            session_id="provider-memory-e2e",
            turn_index=3,
            user_input="我们继续按当前记忆主线推进。",
            occurred_at=START + timedelta(minutes=2),
        )
        assert third.durable_fact_extraction_error is None
        assert third.extracted_durable_facts == ()

        assert len(observed_requests) == 6
        second_main_prompt = json.dumps(observed_requests[2], ensure_ascii=False)
        second_t2_prompt = json.dumps(observed_requests[3], ensure_ascii=False)
        third_main_prompt = json.dumps(observed_requests[4], ensure_ascii=False)
        third_t2_prompt = json.dumps(observed_requests[5], ensure_ascii=False)
        assert "用户长期维护 AIOS 多维记忆主线。" in second_main_prompt
        assert claim_id in second_t2_prompt
        assert '"revision": 1' in second_t2_prompt
        assert "用户长期维护 AIOS 多维记忆主线，并负责验证与验收。" in third_main_prompt
        assert f"[{claim_id}@2]" in third_main_prompt
        assert claim_id in third_t2_prompt
        assert '"revision": 2' in third_t2_prompt

        current = runtime.ai_world.current(
            domains=[AIWorldDomain.USER_UNDERSTANDING],
            limit=20,
        )
        selected = next(item for item in current if item.object_id == claim_id)
        assert selected.revision == 2
        assert selected.statement == "用户长期维护 AIOS 多维记忆主线，并负责验证与验收。"

        records = runtime.metering.list_model_calls(subject_id="user_1")
        maintenance = [
            item for item in records
            if item.wake_reason == "durable_memory_maintenance"
        ]
        assert len(maintenance) == 3
        assert {item.provider_request_id for item in maintenance} == {
            "t2-add-001", "t2-revise-002", "t2-silence-003"
        }
        assert all(item.usage_source == "provider_reported" for item in maintenance)
        assert all(item.reasoning_tokens == 0 for item in maintenance)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
