from __future__ import annotations

from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider


def _provider(monkeypatch, response: str):
    provider = GrokStreamingProvider(
        GrokProviderConfig(
            api_key="synthetic-test-key",
            base_url="http://127.0.0.1:1/v1",
        )
    )
    captured: dict[str, object] = {}

    def fake_stream_chat(messages, *, model=None, temperature=None, **kwargs):
        captured["messages"] = messages
        captured["temperature"] = temperature
        return response, None, None

    monkeypatch.setattr(provider, "stream_chat", fake_stream_chat)
    return provider, captured


def test_extractor_adds_explicit_object_location_and_exposes_natural_life_rules(monkeypatch):
    response = (
        '{"action":"add","domain":"user_understanding",'
        '"statement":"备用钥匙目前放在书房桌上的蓝色铁盒里。",'
        '"confidence":0.96,"tags":["core_context"]}'
    )
    provider, captured = _provider(monkeypatch, response)

    facts = provider.extract_durable_facts(
        "备用钥匙我现在放在书房桌上的蓝色铁盒里。",
        "好的。",
    )

    assert facts == [
        {
            "action": "add",
            "domain": "user_understanding",
            "statement": "备用钥匙目前放在书房桌上的蓝色铁盒里。",
            "confidence": 0.96,
            "tags": ["core_context"],
        }
    ]
    messages = captured["messages"]
    system = messages[0]["content"]
    assert "where the user keeps an item" in system
    assert "recurring routines or habits" in system
    assert "one-off" in system
    assert captured["temperature"] == 0.0


def test_extractor_emits_exact_target_revision_for_explicit_relocation(monkeypatch):
    response = (
        '{"action":"revise","domain":"user_understanding",'
        '"target_ref":{"object_id":"claim-key-location","revision":3},'
        '"replacement_statement":"备用钥匙目前放在书房桌上的蓝色铁盒里。",'
        '"confidence":0.98,"reason":"用户明确表示已搬动备用钥匙并给出新位置。"}'
    )
    provider, captured = _provider(monkeypatch, response)
    current_claims = [
        {
            "object_id": "claim-key-location",
            "revision": 3,
            "domain": "user_understanding",
            "statement": "备用钥匙之前放在玄关最上层抽屉里。",
            "confidence": 0.9,
        }
    ]

    facts = provider.extract_durable_facts(
        "备用钥匙我已经挪位置了，现在放在书房桌上的蓝色铁盒里。",
        "明白。",
        current_claims=current_claims,
    )

    assert facts == [
        {
            "action": "revise",
            "domain": "user_understanding",
            "target_ref": {"object_id": "claim-key-location", "revision": 3},
            "replacement_statement": "备用钥匙目前放在书房桌上的蓝色铁盒里。",
            "confidence": 0.98,
            "reason": "用户明确表示已搬动备用钥匙并给出新位置。",
        }
    ]
    prompt = captured["messages"][1]["content"]
    assert "claim-key-location" in prompt
    assert "玄关最上层抽屉" in prompt


def test_extractor_does_not_send_credential_like_old_claims_to_model(monkeypatch):
    provider, captured = _provider(monkeypatch, "<AIOS_SILENCE>")

    provider.extract_durable_facts(
        "今天整理了一下抽屉。",
        "好的。",
        current_claims=[
            {
                "object_id": "claim-safe",
                "revision": 1,
                "domain": "user_understanding",
                "statement": "用户通常把钥匙放在玄关抽屉。",
                "confidence": 0.9,
            },
            {
                "object_id": "claim-old-secret",
                "revision": 2,
                "domain": "user_understanding",
                "statement": "password is synthetic-secret-value-12345",
                "confidence": 0.9,
            },
        ],
    )

    prompt = captured["messages"][1]["content"]
    assert "claim-safe" in prompt
    assert "claim-old-secret" not in prompt
    assert "synthetic-secret-value-12345" not in prompt


def test_extractor_keeps_legacy_wrapped_add_compatible(monkeypatch):
    provider, _captured = _provider(
        monkeypatch,
        '{"call":"commit_ai_world_claim","arguments":'
        '{"domain":"user_understanding","statement":"用户从事长期项目。",'
        '"confidence":0.9,"tags":["core_context"]}}',
    )

    facts = provider.extract_durable_facts("我长期做这个项目。", "记下了。")

    assert facts == [
        {
            "action": "add",
            "domain": "user_understanding",
            "statement": "用户从事长期项目。",
            "confidence": 0.9,
            "tags": ["core_context"],
        }
    ]


def test_extractor_silence_creates_no_claim(monkeypatch):
    provider, _captured = _provider(monkeypatch, "<AIOS_SILENCE>")

    assert provider.extract_durable_facts("我偶尔喝了一次燕麦奶。", "好的。") == []


def test_extractor_uses_topic_relevant_observations_for_habit_calibration(monkeypatch):
    provider, captured = _provider(monkeypatch, "<AIOS_SILENCE>")

    provider.extract_durable_facts(
        "我工作日早上通常会喝无糖豆浆。",
        "好的。",
        recent_evidence=[
            {
                "object_id": "observation-1",
                "revision": 1,
                "occurred_at": "2026-01-06T07:40:00+00:00",
                "value": "我工作日早上通常会喝一杯无糖豆浆。",
            },
            {
                "object_id": "observation-secret",
                "revision": 1,
                "occurred_at": "2026-01-07T07:40:00+00:00",
                "value": "password is synthetic-secret-value-12345",
            },
        ],
    )

    prompt = captured["messages"][1]["content"]
    assert "observation-1" in prompt
    assert "无糖豆浆" in prompt
    assert "observation-secret" not in prompt
    assert "synthetic-secret-value-12345" not in prompt
    assert "explicit user generalization" in captured["messages"][0]["content"]
    assert "multiple distinct, consistent observations" in captured["messages"][0]["content"]
