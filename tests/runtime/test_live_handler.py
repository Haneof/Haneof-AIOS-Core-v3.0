"""The live handler is the seam between the kernel and any real endpoint.

These tests cover the part that must never be wrong: which endpoint a process is
allowed to talk to, and with what credential. They do not call the network — the
provider's own behaviour is covered elsewhere.
"""

from __future__ import annotations

import pytest

from aios_core.headless.core import HeadlessConfigurationError, load_model_handler
from aios_core.runtime import live_handler
from aios_core.runtime.live_handler import (
    LiveHandlerConfigurationError,
    build_handler,
    build_provider,
    reset_handler_cache,
)

_ENV_KEYS = (
    "AIOS_LIVE_BASE_URL",
    "AIOS_LIVE_MODEL",
    "AIOS_LIVE_API_KEY",
    "AIOS_LIVE_TIMEOUT_SECONDS",
    "AIOS_LIVE_MAX_OUTPUT_TOKENS",
    "AIOS_LIVE_TEMPERATURE",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    reset_handler_cache()


def test_loopback_endpoint_runs_without_a_key() -> None:
    """llama-server and Ollama do not authenticate; a missing key must not block them."""

    built = build_handler(base_url="http://127.0.0.1:8081/v1", model="local-model")
    assert callable(built)


def test_localhost_and_ipv6_loopback_are_also_keyless() -> None:
    for base in ("http://localhost:11434/v1", "http://[::1]:8081/v1"):
        assert callable(build_handler(base_url=base, model="local-model"))


def test_remote_endpoint_without_a_key_is_refused() -> None:
    """The failure mode we refuse is sending an unauthenticated request to a remote host."""

    with pytest.raises(LiveHandlerConfigurationError, match="AIOS_LIVE_API_KEY"):
        build_handler(base_url="https://api.example.com/v1", model="gpt-x")


def test_remote_endpoint_with_a_key_is_allowed() -> None:
    assert callable(
        build_handler(base_url="https://api.example.com/v1", model="gpt-x", api_key="sk-test")
    )


def test_environment_configures_endpoint_and_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIOS_LIVE_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("AIOS_LIVE_MODEL", "qwen-test")
    monkeypatch.setenv("AIOS_LIVE_TIMEOUT_SECONDS", "42")
    monkeypatch.setenv("AIOS_LIVE_MAX_OUTPUT_TOKENS", "128")

    config = build_provider().config
    assert config.base_url == "http://127.0.0.1:9999/v1"
    assert config.default_model == "qwen-test"
    assert config.timeout_seconds == 42.0
    assert config.max_output_tokens == 128


def test_bad_numeric_environment_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIOS_LIVE_BASE_URL", "http://127.0.0.1:8081/v1")
    monkeypatch.setenv("AIOS_LIVE_TIMEOUT_SECONDS", "not-a-number")

    with pytest.raises(LiveHandlerConfigurationError, match="AIOS_LIVE_TIMEOUT_SECONDS"):
        build_handler()


def test_headless_can_load_the_handler_by_reference() -> None:
    """The CLI contract is module:attribute; this is the attribute it will load."""

    loaded = load_model_handler("aios_core.runtime.live_handler:handler")
    assert callable(loaded)


def test_handler_import_does_not_require_a_configured_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Import and load must stay side-effect free, so config can arrive later."""

    monkeypatch.setenv("AIOS_LIVE_BASE_URL", "https://api.example.com/v1")
    reset_handler_cache()
    assert callable(live_handler.handler)  # no request, no exception


def test_handler_cache_can_be_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIOS_LIVE_BASE_URL", "http://127.0.0.1:8081/v1")
    monkeypatch.setenv("AIOS_LIVE_MODEL", "first")
    live_handler.reset_handler_cache()

    # Build through the module-level entry point without invoking a turn.
    first = build_provider()
    monkeypatch.setenv("AIOS_LIVE_MODEL", "second")
    second = build_provider()

    assert first.config.default_model == "first"
    assert second.config.default_model == "second"


def test_missing_attribute_is_reported_by_the_loader() -> None:
    with pytest.raises(HeadlessConfigurationError, match="not found"):
        load_model_handler("aios_core.runtime.live_handler:does_not_exist")

def test_cli_handler_exposes_provider_durable_fact_extractor(monkeypatch: pytest.MonkeyPatch) -> None:
    """HeadlessCore must discover the T2' extractor through the module wrapper."""
    calls: list[tuple[str, str]] = []

    def extractor(user_input: str, assistant_text: str) -> list[dict[str, object]]:
        calls.append((user_input, assistant_text))
        return [{"domain": "user_understanding", "statement": "用户长期维护 AIOS。"}]

    def provider_handler(_snapshot):
        return None

    provider_handler.extract_durable_facts = extractor  # type: ignore[attr-defined]
    monkeypatch.setattr(live_handler, "_cached", provider_handler)

    exposed = getattr(live_handler.handler, "extract_durable_facts", None)
    assert callable(exposed)
    assert exposed("我长期维护 AIOS。", "我会持续协助维护。") == [
        {"domain": "user_understanding", "statement": "用户长期维护 AIOS。"}
    ]
    assert calls == [("我长期维护 AIOS。", "我会持续协助维护。")]


def test_cli_handler_forwards_current_claims_to_capable_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, tuple[dict[str, object], ...]]] = []
    current_claims = ({"claim_id": "synthetic-claim-001", "content": "synthetic durable claim"},)

    def extractor(
        user_input: str,
        assistant_text: str,
        *,
        current_claims: tuple[dict[str, object], ...],
    ) -> list[dict[str, object]]:
        calls.append((user_input, assistant_text, tuple(current_claims)))
        return [{"domain": "user_understanding", "statement": "synthetic updated claim"}]

    def provider_handler(_snapshot):
        return None

    provider_handler.extract_durable_facts = extractor  # type: ignore[attr-defined]
    monkeypatch.setattr(live_handler, "_cached", provider_handler)

    result = live_handler.handler.extract_durable_facts(
        "synthetic current input",
        "synthetic assistant response",
        current_claims=current_claims,
    )
    assert result == [
        {"domain": "user_understanding", "statement": "synthetic updated claim"}
    ]
    assert calls == [
        ("synthetic current input", "synthetic assistant response", current_claims)
    ]


def test_cli_handler_extraction_fails_loudly_when_provider_has_no_extractor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def provider_handler(_snapshot):
        return None

    monkeypatch.setattr(live_handler, "_cached", provider_handler)
    with pytest.raises(RuntimeError, match="does not expose extract_durable_facts"):
        live_handler.handler.extract_durable_facts("普通聊天", "答复")


def test_cli_handler_exposes_provider_dimension_summarizer(monkeypatch: pytest.MonkeyPatch) -> None:
    """HeadlessCore must reach the live provider's default summary capability."""
    prepared = object()
    calls: list[object] = []

    def summarizer(value: object) -> str:
        calls.append(value)
        return "维度总结完成。"

    def provider_handler(_snapshot):
        return None

    provider_handler.summarize_dimension = summarizer  # type: ignore[attr-defined]
    monkeypatch.setattr(live_handler, "_cached", provider_handler)

    exposed = getattr(live_handler.handler, "summarize_dimension", None)
    assert callable(exposed)
    assert exposed(prepared) == "维度总结完成。"
    assert calls == [prepared]


def test_cli_handler_summarizer_fails_loudly_when_provider_has_no_summarizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def provider_handler(_snapshot):
        return None

    monkeypatch.setattr(live_handler, "_cached", provider_handler)
    with pytest.raises(RuntimeError, match="does not expose summarize_dimension"):
        live_handler.handler.summarize_dimension(object())


def test_provider_dimension_summary_is_fakeable_and_preserves_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timezone

    from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider
    from aios_core.summaries.dimension_summary import DimensionSummaryInput

    prepared = DimensionSummaryInput(
        subject_id="user_1",
        dimension="dim:work",
        granularity="day",
        window_start=datetime(2026, 12, 20, tzinfo=timezone.utc),
        window_end=datetime(2026, 12, 20, 23, 59, 59, tzinfo=timezone.utc),
        source_world_revision=7,
        sources=({
            "object_id": "obs_work_1",
            "revision": 2,
            "object_type": "observation",
            "text": "用户完成了项目验收。",
            "metadata": {"dimension": "dim:work"},
        },),
    )
    provider = GrokStreamingProvider(GrokProviderConfig(api_key="", default_model="fake-model"))
    calls: list[object] = []

    def fake_stream(messages, *, model=None, temperature=None):
        calls.append((messages, model, temperature))
        return "用户完成了项目验收。", object(), object()

    monkeypatch.setattr(provider, "stream_chat", fake_stream)
    assert provider.summarize_dimension(prepared) == "用户完成了项目验收。"
    messages, model, temperature = calls[0]
    assert model == "fake-model"
    assert temperature == 0.2
    assert "dim:work" in messages[1]["content"]
    assert "obs_work_1" in messages[1]["content"]
    assert "revision" in messages[1]["content"]
    assert "exactly one AIOS dimension" in messages[0]["content"]

    truncated = prepared.model_copy(update={"truncated": True})
    with pytest.raises(ValueError, match="truncated"):
        provider.summarize_dimension(truncated)


def test_cli_warning_recognizes_dimension_summarizer_discovered_from_model_handler(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from aios_core.headless.cli import _warn_on_missing_summary_handlers

    def provider_handler(_snapshot):
        return None

    provider_handler.summarize_dimension = lambda _prepared: "summary"  # type: ignore[attr-defined]
    _warn_on_missing_summary_handlers(
        None,
        getattr(provider_handler, "summarize_dimension", None),
    )
    warning = capsys.readouterr().err
    assert "--round-summary-handler" in warning
    assert "--dimension-summary-handler" not in warning


def test_provider_garbage_review_uses_fake_model_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from aios_core.runtime.grok_provider import GrokProviderConfig, GrokStreamingProvider

    provider = GrokStreamingProvider(
        GrokProviderConfig(api_key="", default_model="fake-review-model")
    )
    calls = []
    candidate = {
        "candidate_reason": "first-pass hypothesis",
        "target_claim": {"content": "user received a notification"},
        "source_records": [{"ref": {"object_id": "obs_1", "revision": 1}, "value": "..." }],
    }

    def fake_stream(messages, *, model=None, temperature=None):
        calls.append((messages, model, temperature))
        return (
            json.dumps({"decision": "reject", "reason": "source context may be useful"}),
            object(),
            object(),
        )

    monkeypatch.setattr(provider, "stream_chat", fake_stream)
    result = provider.review_garbage_candidate(candidate)
    assert result == {"decision": "reject", "reason": "source context may be useful"}
    messages, model, temperature = calls[0]
    assert model == "fake-review-model"
    assert temperature == 0.0
    assert "first-pass reason is only a hypothesis" in messages[0]["content"]
    assert "obs_1" in messages[1]["content"]

    def invalid_stream(messages, *, model=None, temperature=None):
        return "not-json", object(), object()

    monkeypatch.setattr(provider, "stream_chat", invalid_stream)
    with pytest.raises(RuntimeError, match="candidate remains pending"):
        provider.review_garbage_candidate(candidate)


def test_live_handler_forwards_garbage_review_to_cached_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = {"decision": "confirm", "reason": "two-pass review found only irrelevant noise"}
    seen = []

    def provider_handler(_snapshot):
        return None

    def reviewer(candidate):
        seen.append(candidate)
        return expected

    provider_handler.review_garbage_candidate = reviewer  # type: ignore[attr-defined]
    monkeypatch.setattr(live_handler, "_cached", provider_handler)
    candidate = {"candidate_reason": "test"}
    assert live_handler.handler.review_garbage_candidate(candidate) == expected
    assert seen == [candidate]
