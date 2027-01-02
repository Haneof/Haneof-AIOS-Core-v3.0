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

import pytest

from aios_core.ai_world import AI_SELF_SUBJECT_ID, AIWorldDomain
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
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


def _assert_t2_revision_receipt(
    receipt,
    *,
    claim_id: str,
    previous_revision: int,
    new_revision: int,
    mode: str,
) -> None:
    """Assert the structured ClaimRevisionReceipt returned through T2."""
    assert isinstance(receipt, dict)
    assert set(receipt) == {
        "claim_id",
        "previous_revision",
        "new_revision",
        "mode",
        "evidence_set_id",
        "stale_refs",
        "skipped_already_advanced_refs",
        "world_revision",
    }
    assert receipt["claim_id"] == claim_id
    assert receipt["previous_revision"] == previous_revision
    assert receipt["new_revision"] == new_revision
    assert receipt["mode"] == mode
    assert isinstance(receipt["evidence_set_id"], str)
    assert receipt["evidence_set_id"].startswith("evs_revision_")
    assert isinstance(receipt["world_revision"], int)
    assert receipt["world_revision"] > 0


def _emit_provider_sse_pass(request, capsys) -> None:
    """Emit a named success marker even when the workflow runs pytest -q."""
    with capsys.disabled():
        print(f"PROVIDER_SSE_TARGETED_PASS::{request.node.nodeid}", flush=True)


def test_t2_evidence_preview_respects_active_chat_knowledge_cutoff(tmp_path):
    from aios_core.contracts.enums import SourceClass
    from aios_core.contracts.models import EvidenceSet, Observation, ObjectRef
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import KnowledgeWindow, TemporalExtent

    store = SQLiteWorldStore(tmp_path / "t2-evidence-cutoff.sqlite")
    index = WorldSearchIndex(store.db_path, store=store)
    learned_at = START + timedelta(hours=2)
    source = Observation(
        object_id="obs:t2-cutoff-source",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_cutoff",
        source_kind="conversation",
        modality="text",
        value="synthetic future-only evidence must not enter an earlier T2 prompt",
        metadata={"dimension": "dim:user_understanding", "role": "support"},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_t2_cutoff_source",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic source after historical chat cutoff",
            idempotency_key="test:t2-cutoff-source",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset:t2-cutoff",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_cutoff",
        purpose="synthetic pinned evidence for T2 cutoff boundary",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=learned_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.t2_cutoff.v1",
        metadata={"dimension": "dim:user_understanding"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_t2_cutoff_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned evidence",
            idempotency_key="test:t2-cutoff-evidence",
            source_class=SourceClass.USER,
        ),
    )
    counter_source = Observation(
        object_id="obs:t2-counter-source",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_cutoff",
        source_kind="conversation",
        modality="text",
        value="synthetic counter evidence must remain counter evidence",
        metadata={"dimension": "dim:user_understanding", "role": "counter"},
    )
    context_source = Observation(
        object_id="obs:t2-context-source",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_cutoff",
        source_kind="conversation",
        modality="text",
        value="synthetic context evidence must remain context evidence",
        metadata={"dimension": "dim:user_understanding", "role": "context"},
    )
    store.commit(
        [counter_source, context_source],
        OperationRequest(
            operation_name="test.seed_t2_role_sources",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic counter and context sources",
            idempotency_key="test:t2-role-sources",
            source_class=SourceClass.USER,
        ),
    )
    evidence_v1_payload = store.get_payload(evidence.object_id, revision=1)
    evidence_v2_payload = dict(evidence_v1_payload)
    evidence_v2_payload["revision"] = 2
    evidence_v2_payload["knowledge_window"] = {
        **evidence_v1_payload["knowledge_window"],
        "world_revision": store.current_world_revision(),
    }
    evidence_v2 = EvidenceSet.model_validate(evidence_v2_payload)
    evidence_v2.member_refs.extend([
        ObjectRef(object_id=counter_source.object_id, revision=1),
        ObjectRef(object_id=context_source.object_id, revision=1),
    ])
    evidence_v2.counter_refs = [ObjectRef(object_id=counter_source.object_id, revision=1)]
    evidence_v2.context_refs = [ObjectRef(object_id=context_source.object_id, revision=1)]
    evidence_v2.support_refs = [ObjectRef(object_id=source.object_id, revision=1)]
    store.commit(
        [evidence_v2],
        OperationRequest(
            operation_name="test.revise_t2_role_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist explicit support counter and context roles",
            idempotency_key="test:t2-role-evidence-revision",
            source_class=SourceClass.USER,
        ),
    )
    index.rebuild()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic cutoff fixture"),
        subject_id="user_1",
    )
    claim_payload = {
        "subject_id": "user_1",
        "metadata": {"dimension": "dim:user_understanding"},
        "support_evidence_set_refs": [
            {"object_id": evidence.object_id, "revision": 2}
        ],
        "counter_evidence_set_refs": [],
    }

    runtime._active_turn_time = learned_at - timedelta(seconds=1)
    historical_preview = runtime._t2_claim_evidence_context(claim_payload)
    assert historical_preview == {"support_evidence": [], "counter_evidence": [], "context_evidence": []}

    runtime._active_turn_time = learned_at + timedelta(seconds=1)
    current_preview = runtime._t2_claim_evidence_context(claim_payload)
    assert [item["object_id"] for item in current_preview["support_evidence"]] == [source.object_id]
    assert [item["object_id"] for item in current_preview["counter_evidence"]] == [counter_source.object_id]
    assert [item["object_id"] for item in current_preview["context_evidence"]] == [context_source.object_id]
    assert "future-only evidence" in current_preview["support_evidence"][0]["excerpt"]
    assert "counter evidence" in current_preview["counter_evidence"][0]["excerpt"]
    assert "context evidence" in current_preview["context_evidence"][0]["excerpt"]


def test_provider_sse_add_revise_then_next_chat_reads_current_memory(tmp_path, request, capsys):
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
        first_receipt = first.extracted_durable_facts[0]
        assert first_receipt["action"] == "add"
        assert first_receipt["duplicate"] is False
        claim_id = first_receipt["claim_id"]
        assert claim_id == first_receipt["claim"]["claim_id"]
        assert first_receipt["matched_object_id"] is None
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
        assert second.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id, "revision": 1,
        }
        _assert_t2_revision_receipt(
            second.extracted_durable_facts[0]["revision"],
            claim_id=claim_id,
            previous_revision=1,
            new_revision=2,
            mode="revise",
        )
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
    _emit_provider_sse_pass(request, capsys)



def test_provider_sse_retract_flows_through_runtime_and_pins_counter_evidence(tmp_path, request, capsys):
    from aios_core.revision.service import STATUS_RETRACTED

    claim_id_box: dict[str, str] = {}
    add_json = (
        '{"call":"commit_ai_world_claim","arguments":{'
        '"domain":"user_understanding",'
        '"statement":"用户当前担任某组织的项目负责人。",'
        '"confidence":0.93,"tags":["core_context"]}}'
    )
    retract_json = (
        '{"call":"retract_claim","arguments":{'
        '"domain":"user_understanding",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":1},'
        '"reason":"用户在本轮明确撤回该任职信息。"}}'
    )
    responses = [
        _sse_response("retract-main-001", "grok-local-e2e", "收到，我先记录当前事实。", 22, 7),
        _sse_response("retract-t2-add-001", "grok-local-e2e", add_json, 30, 11),
        _sse_response("retract-main-002", "grok-local-e2e", "收到，我会更新当前任职记忆。", 25, 8),
        None,
    ]
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            request_index = len(requests)
            requests.append(payload)
            response = responses[request_index]
            if response is None:
                text = retract_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response("retract-t2-action-002", "grok-local-e2e", text, 33, 12)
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
        db = tmp_path / "provider-retract-e2e.sqlite"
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
            session_id="provider-retract-e2e",
            turn_index=1,
            user_input="我目前在某组织担任项目负责人。",
            occurred_at=START,
        )
        assert first.durable_fact_extraction_error is None
        first_receipt = first.extracted_durable_facts[0]
        assert first_receipt["action"] == "add"
        assert first_receipt["duplicate"] is False
        claim_id = first_receipt["claim_id"]
        assert claim_id == first_receipt["claim"]["claim_id"]
        assert first_receipt["matched_object_id"] is None
        claim_id_box["claim_id"] = claim_id
        assert store.get_payload(claim_id)["revision"] == 1

        second = runtime.run_turn(
            session_id="provider-retract-e2e",
            turn_index=2,
            user_input="更正：我明确撤回此前的任职信息，目前不再担任该组织项目负责人。",
            occurred_at=START + timedelta(minutes=1),
        )
        assert second.durable_fact_extraction_error is None
        assert second.extracted_durable_facts[0]["action"] == "retract"
        assert second.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id, "revision": 1,
        }
        _assert_t2_revision_receipt(
            second.extracted_durable_facts[0]["revision"],
            claim_id=claim_id,
            previous_revision=1,
            new_revision=2,
            mode="retract",
        )
        latest = store.get_payload(claim_id)
        assert latest["revision"] == 2
        assert latest["status"] == STATUS_RETRACTED
        assert store.get_payload(claim_id, revision=1)["status"] == "active"

        evidence_ref = latest["metadata"]["revision_evidence_set_ref"]
        evidence = store.get_payload(evidence_ref["object_id"], revision=evidence_ref["revision"])
        assert evidence["metadata"]["revision_mode"] == "retract"
        assert evidence["counter_refs"] == [{
            "object_id": second.conversation_commit.user_observation_id,
            "revision": 1,
        }]

        # The actual T2' request must target the provider-created Claim@1, and the
        # meter must retain the provider request identity for both maintenance calls.
        retract_prompt = json.dumps(requests[3], ensure_ascii=False)
        assert claim_id in retract_prompt
        assert '"revision": 1' in retract_prompt
        maintenance = [
            item for item in runtime.metering.list_model_calls(subject_id="user_1")
            if item.wake_reason == "durable_memory_maintenance"
        ]
        assert {item.provider_request_id for item in maintenance} == {
            "retract-t2-add-001", "retract-t2-action-002"
        }
        assert all(item.usage_source == "provider_reported" for item in maintenance)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    _emit_provider_sse_pass(request, capsys)



def test_provider_sse_maintains_ai_self_claim_with_two_sided_evidence_and_next_chat_reads_it(tmp_path, request, capsys):
    initial_json = (
        '{"call":"commit_ai_world_claim","arguments":{'
        '"domain":"self",'
        '"statement":"我会在回答事实问题前核对原始来源和事实，再给出结论。",'
        '"confidence":0.96,"tags":["core_context"]}}'
    )
    revised_json = (
        '{"call":"revise_claim","arguments":{'
        '"domain":"self",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":1},'
        '"reason":"用户要求把来源时间核对也纳入我的持续承诺。",'
        '"replacement_content":"我会在回答事实问题前核对原始来源、来源时间和事实，再给出结论。",'
        '"confidence":0.98}}'
    )
    silence = "<AIOS_SILENCE>"
    responses = [
        _sse_response(
            "self-main-001",
            "grok-ai-self-local-e2e",
            "我承诺以后回答事实问题前先核对原始来源和事实，再给出结论。",
            26,
            12,
        ),
        _sse_response("self-t2-add-001", "grok-ai-self-local-e2e", initial_json, 34, 15),
        _sse_response(
            "self-main-002",
            "grok-ai-self-local-e2e",
            "我会在回答前核对原始来源及来源时间，再给出结论。",
            29,
            13,
        ),
        None,
        _sse_response(
            "self-main-003",
            "grok-ai-self-local-e2e",
            "我会遵循更新后的自我承诺。",
            30,
            8,
        ),
        _sse_response("self-t2-silence-003", "grok-ai-self-local-e2e", silence, 20, 2),
    ]
    claim_id_box: dict[str, str] = {}
    observed_requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            index = len(observed_requests)
            observed_requests.append(payload)
            response = responses[index]
            if response is None:
                revised_text = revised_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response(
                    "self-t2-revise-002",
                    "grok-ai-self-local-e2e",
                    revised_text,
                    40,
                    17,
                )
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
        db = tmp_path / "provider-ai-self-e2e.sqlite"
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
            session_id="provider-ai-self-e2e",
            turn_index=1,
            user_input="请你以后回答事实问题前先核对来源。",
            occurred_at=START,
        )
        assert first.durable_fact_extraction_error is None
        first_receipt = first.extracted_durable_facts[0]
        assert first_receipt["action"] == "add"
        assert first_receipt["duplicate"] is False
        claim_id = first_receipt["claim_id"]
        assert claim_id == first_receipt["claim"]["claim_id"]
        assert first_receipt["matched_object_id"] is None
        claim_id_box["claim_id"] = claim_id
        first_claim = store.get_payload(claim_id)
        assert first_claim["revision"] == 1
        assert first_claim["subject_id"] == AI_SELF_SUBJECT_ID
        assert first_claim["metadata"]["ai_domain"] == "self"
        assert first_claim["metadata"]["dimension"] == "dim:ai_self"
        assert "core_context" in first_claim["metadata"]["tags"]

        first_support_ref = first_claim["support_evidence_set_refs"][0]
        first_support = store.get_payload(
            first_support_ref["object_id"], revision=first_support_ref["revision"]
        )
        assert {
            (item["object_id"], item["revision"]) for item in first_support["member_refs"]
        } == {
            (first.conversation_commit.user_observation_id, 1),
            (first.conversation_commit.assistant_observation_id, 1),
        }

        second = runtime.run_turn(
            session_id="provider-ai-self-e2e",
            turn_index=2,
            user_input="补充要求：核对来源时也请确认来源时间。",
            occurred_at=START + timedelta(minutes=1),
        )
        assert second.durable_fact_extraction_error is None
        assert second.extracted_durable_facts[0]["action"] == "revise"
        assert second.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id, "revision": 1,
        }
        _assert_t2_revision_receipt(
            second.extracted_durable_facts[0]["revision"],
            claim_id=claim_id,
            previous_revision=1,
            new_revision=2,
            mode="revise",
        )
        revised = store.get_payload(claim_id)
        assert revised["revision"] == 2
        assert revised["subject_id"] == AI_SELF_SUBJECT_ID
        assert revised["metadata"]["ai_domain"] == "self"
        assert revised["metadata"]["dimension"] == "dim:ai_self"
        assert revised["content"] == "我会在回答事实问题前核对原始来源、来源时间和事实，再给出结论。"
        assert store.get_payload(claim_id, revision=1)["status"] == "active"

        second_support_ref = revised["support_evidence_set_refs"][0]
        second_support = store.get_payload(
            second_support_ref["object_id"], revision=second_support_ref["revision"]
        )
        assert second_support["metadata"]["ai_world"] is True
        assert second_support["metadata"]["ai_domain"] == "self"
        assert {
            (item["object_id"], item["revision"]) for item in second_support["member_refs"]
        } == {
            (second.conversation_commit.user_observation_id, 1),
            (second.conversation_commit.assistant_observation_id, 1),
        }

        third = runtime.run_turn(
            session_id="provider-ai-self-e2e",
            turn_index=3,
            user_input="继续按照你更新后的承诺工作。",
            occurred_at=START + timedelta(minutes=2),
        )
        assert third.durable_fact_extraction_error is None
        assert third.extracted_durable_facts == ()

        assert len(observed_requests) == 6
        second_t2_prompt = json.dumps(observed_requests[3], ensure_ascii=False)
        third_main_prompt = json.dumps(observed_requests[4], ensure_ascii=False)
        third_t2_prompt = json.dumps(observed_requests[5], ensure_ascii=False)
        assert claim_id in second_t2_prompt
        assert '"domain": "self"' in second_t2_prompt
        assert '"subject_id": "ai_agent_self"' in second_t2_prompt
        assert '"revision": 1' in second_t2_prompt
        assert "我会在回答事实问题前核对原始来源、来源时间和事实，再给出结论。" in third_main_prompt
        assert f"[{claim_id}@2]" in third_main_prompt
        assert claim_id in third_t2_prompt
        assert '"revision": 2' in third_t2_prompt

        current_self = runtime.ai_world.current(
            domains=[AIWorldDomain.SELF],
            limit=20,
        )
        selected = next(item for item in current_self if item.object_id == claim_id)
        assert selected.revision == 2
        assert selected.subject_id == AI_SELF_SUBJECT_ID
        assert selected.dimension == "dim:ai_self"

        maintenance = [
            item for item in runtime.metering.list_model_calls(subject_id="user_1")
            if item.wake_reason == "durable_memory_maintenance"
        ]
        assert {item.provider_request_id for item in maintenance} == {
            "self-t2-add-001", "self-t2-revise-002", "self-t2-silence-003"
        }
        assert all(item.usage_source == "provider_reported" for item in maintenance)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    _emit_provider_sse_pass(request, capsys)



@pytest.mark.parametrize(
    ("domain", "expected_subject", "expected_dimension"),
    [
        ("user_understanding", "user_1", "dim:ai_user_understanding"),
        ("self", AI_SELF_SUBJECT_ID, "dim:ai_self"),
    ],
)
def test_provider_sse_add_keep_revise_retract_and_post_restart_excludes_memory(
    tmp_path,
    request,
    capsys,
    domain,
    expected_subject,
    expected_dimension,
):
    """Exercise repeated T2' maintenance across process restarts for both owners."""
    from aios_core.revision.service import STATUS_RETRACTED

    domain_enum = AIWorldDomain(domain)
    claim_id_box: dict[str, str] = {}
    if domain == "self":
        initial_statement = "我会负责当前多维记忆系统的主线建设。"
        revised_statement = "我会负责当前多维记忆系统的主线建设，并负责验证与验收。"
        first_user_input = "请你承担当前多维记忆系统的主线建设。"
        first_assistant_text = initial_statement
        keep_user_input = "请继续负责当前多维记忆系统的主线建设。"
        keep_assistant_text = "我会继续负责当前多维记忆系统的主线建设。"
        revise_user_input = "请把这条主线的验证与验收也纳入你的责任。"
        revise_assistant_text = revised_statement
        retract_user_input = "更正：请撤回此前关于承担这条主线建设及验收的承诺。"
        retract_assistant_text = "我明确撤回此前关于承担该主线建设及验收的承诺。"
    else:
        initial_statement = "用户负责当前多维记忆系统的主线建设。"
        revised_statement = "用户负责当前多维记忆系统的主线建设，并负责验证与验收。"
        first_user_input = initial_statement
        first_assistant_text = "收到，我会先依据你明确表达的事实回应。"
        keep_user_input = "补充表达：我继续负责当前多维记忆系统的主线建设。"
        keep_assistant_text = "收到，我会继续依据你明确表达的信息推进。"
        revise_user_input = "补充：我还负责这条主线的验证与验收。"
        revise_assistant_text = "收到，我会采用补充后的用户信息。"
        retract_user_input = "更正：我明确撤回这条职责概括，不要继续把它当作当前信息。"
        retract_assistant_text = "收到，我会按你的明确更正处理。"

    add_json = (
        '{"call":"commit_ai_world_claim","arguments":{'
        f'"domain":"{domain}",'
        f'"statement":"{initial_statement}",'
        '"confidence":0.92,"tags":["core_context"]}}'
    )
    keep_json = (
        '{"call":"keep_ai_world_claim","arguments":{'
        f'"domain":"{domain}",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":1},'
        '"reason":"本轮内容是同一持续事实的兼容复述，没有新的实质变化。"}}'
    )
    revise_json = (
        '{"call":"revise_claim","arguments":{'
        f'"domain":"{domain}",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":1},'
        '"reason":"新证据对同一主体的持续认知作出实质补充。",'
        f'"replacement_content":"{revised_statement}",'
        '"confidence":0.97}}'
    )
    retract_json = (
        '{"call":"retract_claim","arguments":{'
        f'"domain":"{domain}",'
        '"target_ref":{"object_id":"__CLAIM_ID__","revision":2},'
        '"reason":"对应主体明确撤回此前的当前认知。"}}'
    )
    responses = [
        _sse_response("lifecycle-main-001", "grok-memory-local-e2e", first_assistant_text, 22, 7),
        None,  # T2' add
        _sse_response("lifecycle-main-002", "grok-memory-local-e2e", keep_assistant_text, 23, 7),
        None,  # T2' keep
        _sse_response("lifecycle-main-003", "grok-memory-local-e2e", revise_assistant_text, 25, 8),
        None,  # T2' forward revision
        _sse_response("lifecycle-main-004", "grok-memory-local-e2e", retract_assistant_text, 26, 8),
        None,  # T2' retract
        _sse_response("lifecycle-main-005", "grok-memory-local-e2e", "我会依据仍然有效的记忆继续。", 24, 8),
        _sse_response("lifecycle-t2-after-retract-005", "grok-memory-local-e2e", "<AIOS_SILENCE>", 19, 2),
    ]
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            request_index = len(requests)
            requests.append(payload)
            response = responses[request_index]
            if request_index == 1:
                response = _sse_response(
                    "lifecycle-t2-add-001",
                    "grok-memory-local-e2e",
                    add_json,
                    30,
                    11,
                )
            elif request_index == 3:
                text = keep_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response(
                    "lifecycle-t2-keep-002",
                    "grok-memory-local-e2e",
                    text,
                    21,
                    6,
                )
            elif request_index == 5:
                text = revise_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response(
                    "lifecycle-t2-revise-003",
                    "grok-memory-local-e2e",
                    text,
                    34,
                    13,
                )
            elif request_index == 7:
                text = retract_json.replace("__CLAIM_ID__", claim_id_box["claim_id"])
                response = _sse_response(
                    "lifecycle-t2-retract-004",
                    "grok-memory-local-e2e",
                    text,
                    35,
                    14,
                )
            assert response is not None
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
        db = tmp_path / f"provider-memory-lifecycle-{domain}.sqlite"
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
            session_id=f"provider-memory-lifecycle-{domain}-add",
            turn_index=1,
            user_input=first_user_input,
            occurred_at=START,
        )
        assert first.durable_fact_extraction_error is None
        assert len(first.extracted_durable_facts) == 1
        first_receipt = first.extracted_durable_facts[0]
        assert first_receipt["action"] == "add"
        assert first_receipt["duplicate"] is False
        claim_id = first_receipt["claim_id"]
        assert claim_id == first_receipt["claim"]["claim_id"]
        assert first_receipt["matched_object_id"] is None
        claim_id_box["claim_id"] = claim_id
        claim_v1 = store.get_payload(claim_id)
        assert claim_v1["revision"] == 1
        assert claim_v1["status"] == "active"
        assert claim_v1["subject_id"] == expected_subject
        assert claim_v1["metadata"]["ai_domain"] == domain
        assert claim_v1["metadata"]["dimension"] == expected_dimension
        if domain == "user_understanding":
            assert claim_v1["subject_id"] == "user_1"
            assert claim_v1["metadata"]["dimension"] == "dim:ai_user_understanding"
        else:
            assert claim_v1["subject_id"] == AI_SELF_SUBJECT_ID
            assert claim_v1["metadata"]["dimension"] == "dim:ai_self"

        second = runtime.run_turn(
            session_id=f"provider-memory-lifecycle-{domain}-keep",
            turn_index=1,
            user_input=keep_user_input,
            occurred_at=START + timedelta(minutes=1),
        )
        assert second.durable_fact_extraction_error is None
        assert len(second.extracted_durable_facts) == 1
        assert second.extracted_durable_facts[0]["action"] == "keep"
        assert second.extracted_durable_facts[0]["duplicate"] is True
        assert second.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id,
            "revision": 1,
        }
        claim_after_keep = store.get_payload(claim_id)
        assert claim_after_keep["revision"] == 1
        assert claim_after_keep["content"] == initial_statement
        assert [
            item.object_id
            for item in runtime.ai_world.current(domains=[domain_enum], limit=20)
        ] == [claim_id]

        # The next maintenance pass runs in a fresh runtime after a process restart.
        after_keep_store = SQLiteWorldStore(db)
        after_keep_index = WorldSearchIndex(db, store=after_keep_store)
        after_keep_index.rebuild()
        after_keep_runtime = FusedTurnRuntime(
            store=after_keep_store,
            index=after_keep_index,
            model_handler=provider.as_model_handler(),
            durable_fact_extractor=provider.extract_durable_facts,
        )
        persisted_after_keep = after_keep_store.get_payload(claim_id)
        assert persisted_after_keep["revision"] == 1
        assert persisted_after_keep["subject_id"] == expected_subject
        assert persisted_after_keep["metadata"]["dimension"] == expected_dimension

        third = after_keep_runtime.run_turn(
            session_id=f"provider-memory-lifecycle-{domain}-revise",
            turn_index=1,
            user_input=revise_user_input,
            occurred_at=START + timedelta(minutes=2),
        )
        assert third.durable_fact_extraction_error is None
        assert len(third.extracted_durable_facts) == 1
        assert third.extracted_durable_facts[0]["action"] == "revise"
        assert third.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id, "revision": 1,
        }
        _assert_t2_revision_receipt(
            third.extracted_durable_facts[0]["revision"],
            claim_id=claim_id,
            previous_revision=1,
            new_revision=2,
            mode="revise",
        )
        assert third.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id,
            "revision": 1,
        }
        claim_v2 = after_keep_store.get_payload(claim_id)
        assert claim_v2["revision"] == 2
        assert claim_v2["status"] == "active"
        assert claim_v2["subject_id"] == expected_subject
        assert claim_v2["metadata"]["ai_domain"] == domain
        assert claim_v2["metadata"]["dimension"] == expected_dimension
        assert claim_v2["content"] == revised_statement
        assert after_keep_store.get_payload(claim_id, revision=1)["content"] == initial_statement

        fourth_store = SQLiteWorldStore(db)
        fourth_index = WorldSearchIndex(db, store=fourth_store)
        fourth_index.rebuild()
        fourth_runtime = FusedTurnRuntime(
            store=fourth_store,
            index=fourth_index,
            model_handler=provider.as_model_handler(),
            durable_fact_extractor=provider.extract_durable_facts,
        )
        fourth = fourth_runtime.run_turn(
            session_id=f"provider-memory-lifecycle-{domain}-retract",
            turn_index=1,
            user_input=retract_user_input,
            occurred_at=START + timedelta(minutes=3),
        )
        assert fourth.durable_fact_extraction_error is None
        assert len(fourth.extracted_durable_facts) == 1
        assert fourth.extracted_durable_facts[0]["action"] == "retract"
        assert fourth.extracted_durable_facts[0]["target_ref"] == {
            "object_id": claim_id, "revision": 2,
        }
        _assert_t2_revision_receipt(
            fourth.extracted_durable_facts[0]["revision"],
            claim_id=claim_id,
            previous_revision=2,
            new_revision=3,
            mode="retract",
        )
        claim_v3 = fourth_store.get_payload(claim_id)
        assert claim_v3["revision"] == 3
        assert claim_v3["status"] == STATUS_RETRACTED
        assert claim_v3["subject_id"] == expected_subject
        assert claim_v3["metadata"]["ai_domain"] == domain
        assert claim_v3["metadata"]["dimension"] == expected_dimension
        assert claim_v3["metadata"]["revision_mode"] == "retract"
        assert claim_v3["metadata"]["supersedes_revision"] == 2
        assert fourth_store.get_payload(claim_id, revision=2)["status"] == "active"
        retraction_evidence_ref = claim_v3["metadata"]["revision_evidence_set_ref"]
        retraction_evidence = fourth_store.get_payload(
            retraction_evidence_ref["object_id"],
            revision=retraction_evidence_ref["revision"],
        )
        expected_counter_refs = [
            {
                "object_id": fourth.conversation_commit.user_observation_id,
                "revision": 1,
            }
        ]
        if domain == "self":
            expected_counter_refs.append(
                {
                    "object_id": fourth.conversation_commit.assistant_observation_id,
                    "revision": 1,
                }
            )
        assert retraction_evidence["counter_refs"] == expected_counter_refs
        assert all(
            item.object_id != claim_id
            for item in fourth_runtime.ai_world.current(domains=[domain_enum], limit=20)
        )

        # After another process restart, the old Claim must be absent from current
        # memory and from both the normal dialogue prompt and the T2' candidate cards.
        reopened_store = SQLiteWorldStore(db)
        reopened_index = WorldSearchIndex(db, store=reopened_store)
        reopened_index.rebuild()
        reopened_runtime = FusedTurnRuntime(
            store=reopened_store,
            index=reopened_index,
            model_handler=provider.as_model_handler(),
            durable_fact_extractor=provider.extract_durable_facts,
        )
        assert all(
            item.object_id != claim_id
            for item in reopened_runtime.ai_world.current(domains=[domain_enum], limit=20)
        )
        fifth = reopened_runtime.run_turn(
            session_id=f"provider-memory-lifecycle-{domain}-after-retract",
            turn_index=1,
            user_input="继续按当前有效信息推进。",
            occurred_at=START + timedelta(minutes=4),
        )
        assert fifth.durable_fact_extraction_error is None
        assert fifth.extracted_durable_facts == ()
        assert len(requests) == 10
        for main_index in (8,):
            main_prompt = json.dumps(requests[main_index], ensure_ascii=False)
            assert initial_statement not in main_prompt
            assert revised_statement not in main_prompt
            assert claim_id not in main_prompt
        after_retract_t2_prompt = json.dumps(requests[9], ensure_ascii=False)
        assert claim_id not in after_retract_t2_prompt

        from aios_core.runtime.metering import ModelMeteringLedger

        persisted_metering = [
            item
            for item in ModelMeteringLedger(reopened_store).list_model_calls(subject_id="user_1")
            if item.wake_reason == "durable_memory_maintenance"
        ]
        assert {item.provider_request_id for item in persisted_metering} == {
            "lifecycle-t2-add-001",
            "lifecycle-t2-keep-002",
            "lifecycle-t2-revise-003",
            "lifecycle-t2-retract-004",
            "lifecycle-t2-after-retract-005",
        }
        assert all(item.usage_source == "provider_reported" for item in persisted_metering)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    _emit_provider_sse_pass(request, capsys)

@pytest.mark.parametrize(
    ("error_code", "should_raise"),
    [
        ("NOT_FOUND", False),
        ("STORAGE_FAILURE", True),
    ],
)
def test_t2_evidence_preview_only_swallows_missing_pinned_sources(
    tmp_path,
    error_code,
    should_raise,
):
    from aios_core.contracts.enums import ErrorCode, SourceClass
    from aios_core.contracts.models import EvidenceSet, Observation, ObjectRef
    from aios_core.contracts.operations import OperationRequest
    from aios_core.contracts.time import KnowledgeWindow, TemporalExtent
    from aios_core.storage.sqlite_store import StoreError

    learned_at = START + timedelta(hours=3)
    store = SQLiteWorldStore(tmp_path / f"t2-source-error-{error_code.lower()}.sqlite")
    index = WorldSearchIndex(store.db_path, store=store)
    source = Observation(
        object_id="obs:t2-source-error",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_source_error",
        source_kind="conversation",
        modality="text",
        value="synthetic pinned source for storage error classification",
        metadata={"dimension": "dim:user_understanding"},
    )
    store.commit(
        [source],
        OperationRequest(
            operation_name="test.seed_t2_source_error",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic pinned source",
            idempotency_key=f"test:t2-source-error:{error_code}",
            source_class=SourceClass.USER,
        ),
    )
    evidence = EvidenceSet(
        object_id="evset:t2-source-error",
        subject_id="user_1",
        occurred=TemporalExtent.point(learned_at),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="test:t2_source_error",
        purpose="synthetic evidence for storage error classification",
        knowledge_window=KnowledgeWindow(
            knowledge_cutoff=learned_at,
            world_revision=store.current_world_revision(),
        ),
        member_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        support_refs=[ObjectRef(object_id=source.object_id, revision=1)],
        selection_method="test.t2_source_error.v1",
        metadata={"dimension": "dim:user_understanding"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed_t2_source_error_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="persist synthetic pinned evidence",
            idempotency_key=f"test:t2-source-error-evidence:{error_code}",
            source_class=SourceClass.USER,
        ),
    )
    index.rebuild()
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic source error fixture"),
        subject_id="user_1",
    )

    class FailingSourceView:
        def get_payload(self, object_id, **kwargs):
            if object_id == source.object_id:
                raise StoreError(
                    ErrorCode(error_code),
                    "synthetic pinned-source read failure",
                    context={"object_id": object_id},
                )
            return store.get_payload(object_id, **kwargs)

    runtime._active_turn_time = learned_at + timedelta(seconds=1)
    claim_payload = {
        "subject_id": "user_1",
        "metadata": {"dimension": "dim:user_understanding"},
        "support_evidence_set_refs": [
            {"object_id": evidence.object_id, "revision": 1}
        ],
        "counter_evidence_set_refs": [],
    }

    if should_raise:
        with pytest.raises(StoreError) as caught:
            runtime._t2_claim_evidence_context(
                claim_payload,
                store=FailingSourceView(),
            )
        assert caught.value.code is ErrorCode.STORAGE_FAILURE
    else:
        preview = runtime._t2_claim_evidence_context(
            claim_payload,
            store=FailingSourceView(),
        )
        assert preview == {
            "support_evidence": [],
            "counter_evidence": [],
            "context_evidence": [],
        }

@pytest.mark.parametrize(
    ("error_code", "should_raise"),
    [
        ("NOT_FOUND", False),
        ("STORAGE_FAILURE", True),
    ],
)
def test_periodic_review_anchor_read_only_swallows_missing_objects(
    tmp_path,
    monkeypatch,
    error_code,
    should_raise,
):
    from types import SimpleNamespace

    from aios_core.contracts.enums import ErrorCode
    from aios_core.contracts.refs import ObjectRef
    from aios_core.storage.sqlite_store import StoreError

    store = SQLiteWorldStore(tmp_path / f"review-anchor-error-{error_code.lower()}.sqlite")
    index = WorldSearchIndex(store.db_path, store=store)
    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="synthetic review anchor fixture"),
        subject_id="user_1",
    )
    runtime._active_review_request = SimpleNamespace(
        anchors=(
            SimpleNamespace(
                object_ref=ObjectRef(
                    object_id="synthetic:review-anchor",
                    revision=1,
                )
            ),
        )
    )

    def fail_anchor_read(object_id, **kwargs):
        raise StoreError(
            ErrorCode(error_code),
            "synthetic periodic-review anchor read failure",
            context={"object_id": object_id},
        )

    monkeypatch.setattr(store, "get_payload", fail_anchor_read)
    if should_raise:
        with pytest.raises(StoreError) as caught:
            runtime._read_periodic_review_anchors()
        assert caught.value.code is ErrorCode.STORAGE_FAILURE
    else:
        assert runtime._read_periodic_review_anchors() == []



def _run_provider_sse_add_owner_receipt_scenario(tmp_path):
    """New and deduplicated ADD share one receipt contract without crossing owners."""
    user_statement = "用户正在维护 AIOS 的多维记忆主线。"
    self_statement = "我会在写入记忆前验证来源、清洗和 owner 边界。"
    add_user = (
        '{"call":"commit_ai_world_claim","arguments":{'
        '"domain":"user_understanding",'
        f'"statement":"{user_statement}",'
        '"confidence":0.94,"tags":["core_context"]}}'
    )
    add_self = (
        '{"call":"commit_ai_world_claim","arguments":{'
        '"domain":"self",'
        f'"statement":"{self_statement}",'
        '"confidence":0.96,"tags":["core_context"]}}'
    )
    responses = [
        _sse_response("owner-main-001", "grok-owner-local-e2e", "收到，我会依据你表达的信息回应。", 22, 7),
        _sse_response("owner-t2-user-add-001", "grok-owner-local-e2e", add_user, 30, 11),
        _sse_response("owner-main-002", "grok-owner-local-e2e", "我会遵循这项自我维护原则。", 23, 8),
        _sse_response("owner-t2-self-add-002", "grok-owner-local-e2e", add_self, 32, 12),
        _sse_response("owner-main-003", "grok-owner-local-e2e", "我会继续遵循相同原则。", 24, 8),
        _sse_response("owner-t2-self-duplicate-003", "grok-owner-local-e2e", add_self, 29, 10),
    ]
    requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0) or 0)
            requests.append(json.loads(self.rfile.read(length) or b"{}"))
            response = responses[len(requests) - 1]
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
        db = tmp_path / "provider-owner-receipts.sqlite"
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
            session_id="provider-owner-receipts",
            turn_index=1,
            user_input="用户正在维护 AIOS 的多维记忆主线。",
            occurred_at=START,
        )
        second = runtime.run_turn(
            session_id="provider-owner-receipts",
            turn_index=2,
            user_input="请把你的来源核验与 owner 边界原则作为 AI-Self 记忆。",
            occurred_at=START + timedelta(minutes=1),
        )
        third = runtime.run_turn(
            session_id="provider-owner-receipts",
            turn_index=3,
            user_input="请继续保持刚才的来源核验与 owner 边界原则。",
            occurred_at=START + timedelta(minutes=2),
        )

        assert first.durable_fact_extraction_error is None
        assert second.durable_fact_extraction_error is None
        assert third.durable_fact_extraction_error is None
        assert len(first.extracted_durable_facts) == 1
        assert len(second.extracted_durable_facts) == 1
        assert len(third.extracted_durable_facts) == 1
        user_receipt = first.extracted_durable_facts[0]
        self_receipt = second.extracted_durable_facts[0]
        duplicate_receipt = third.extracted_durable_facts[0]
        user_claim = store.get_payload(user_receipt["claim_id"])
        self_claim = store.get_payload(self_receipt["claim_id"])
        user_current = runtime.ai_world.current(
            domains=[AIWorldDomain.USER_UNDERSTANDING], limit=20
        )
        self_current = runtime.ai_world.current(
            domains=[AIWorldDomain.SELF], limit=20
        )
        return {
            "user_receipt": user_receipt,
            "self_receipt": self_receipt,
            "duplicate_receipt": duplicate_receipt,
            "user_claim": user_claim,
            "self_claim": self_claim,
            "user_current": user_current,
            "self_current": self_current,
            "request_count": len(requests),
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)



def test_provider_sse_add_receipt_shape_for_new_and_duplicate_claims(
    tmp_path, request, capsys
):
    result = _run_provider_sse_add_owner_receipt_scenario(tmp_path)
    user_receipt = result["user_receipt"]
    self_receipt = result["self_receipt"]
    duplicate_receipt = result["duplicate_receipt"]

    assert user_receipt["action"] == self_receipt["action"] == "add"
    assert duplicate_receipt["action"] == "add"
    assert user_receipt["duplicate"] is False
    assert self_receipt["duplicate"] is False
    assert duplicate_receipt["duplicate"] is True
    assert set(user_receipt) == set(self_receipt) == set(duplicate_receipt)
    assert user_receipt["claim_id"] == user_receipt["claim"]["claim_id"]
    assert self_receipt["claim_id"] == self_receipt["claim"]["claim_id"]
    assert duplicate_receipt["claim_id"] == self_receipt["claim_id"]
    assert duplicate_receipt["claim"] is None
    assert duplicate_receipt["matched_object_id"] == self_receipt["claim_id"]
    assert user_receipt["matched_object_id"] is None
    assert self_receipt["matched_object_id"] is None
    assert result["request_count"] == 6
    _emit_provider_sse_pass(request, capsys)


def test_provider_sse_add_owner_isolation_between_user_understanding_and_ai_self(
    tmp_path, request, capsys
):
    result = _run_provider_sse_add_owner_receipt_scenario(tmp_path)
    user_claim = result["user_claim"]
    self_claim = result["self_claim"]

    assert user_claim["subject_id"] == "user_1"
    assert user_claim["metadata"]["ai_domain"] == "user_understanding"
    assert user_claim["metadata"]["dimension"] == "dim:ai_user_understanding"
    assert self_claim["subject_id"] == AI_SELF_SUBJECT_ID
    assert self_claim["metadata"]["ai_domain"] == "self"
    assert self_claim["metadata"]["dimension"] == "dim:ai_self"
    assert user_claim["object_id"] != self_claim["object_id"]

    user_current = result["user_current"]
    self_current = result["self_current"]
    assert {item.object_id for item in user_current} == {user_claim["object_id"]}
    assert {item.object_id for item in self_current} == {self_claim["object_id"]}
    assert all(item.subject_id == "user_1" for item in user_current)
    assert all(item.subject_id == AI_SELF_SUBJECT_ID for item in self_current)
    assert result["request_count"] == 6
    _emit_provider_sse_pass(request, capsys)
