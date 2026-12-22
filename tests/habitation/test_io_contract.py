from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from .harness import HabitationRunner, HabitationScenario, LifeEvent, ResidentEvent
from .io import (
    comparison_manifest,
    load_events_jsonl,
    load_resident_events_jsonl,
    load_scenario_json,
    run_artifact,
    run_artifact_json,
    scenario_public_fingerprint,
)


BASE = datetime(2026, 9, 20, 8, 0, tzinfo=timezone.utc)


class EchoTarget:
    def __init__(self, model: str) -> None:
        self.model = model
        self.isolation_key = f"world:{model}:{id(self)}"
        self.clock: list[datetime] = []
        self.seen: list[str] = []

    def advance_to(self, instant: datetime):
        self.clock.append(instant)
        return {"advanced_to": instant.isoformat()}

    def handle_event(self, event: ResidentEvent):
        self.seen.append(event.event_id)
        return {
            "model": self.model,
            "observed_event": event.event_id,
            "channel": event.channel,
        }

    def audit_snapshot(self):
        return {
            "seen": list(self.seen),
            "clock": [instant.isoformat() for instant in self.clock],
        }


def _scenario(
    *,
    hidden_label: str = "secret-a",
    visible_text: str = "今天开始复习",
    scenario_id: str = "life-io-001",
    scenario_version: str = "3",
    seed: int = 20260920,
    end_at: datetime | None = None,
) -> HabitationScenario:
    return HabitationScenario(
        scenario_id=scenario_id,
        scenario_version=scenario_version,
        seed=seed,
        subject_id="user_1",
        hidden_oracle={"latent_truth": hidden_label},
        end_at=end_at,
        events=(
            LifeEvent(
                event_id="e1",
                occurred_at=BASE,
                channel="conversation",
                payload=visible_text,
                metadata={"session": "morning"},
                hidden_oracle={"meaning": hidden_label},
            ),
            LifeEvent(
                event_id="e2",
                occurred_at=BASE + timedelta(days=1),
                channel="calendar",
                payload={"title": "复习"},
            ),
            LifeEvent(
                event_id="oracle-only",
                occurred_at=BASE + timedelta(days=2),
                channel="oracle",
                payload="evaluator-only",
                hidden_oracle={"secret": hidden_label},
                deliver_to_resident=False,
            ),
        ),
    )


def test_public_fingerprint_is_stable_and_ignores_hidden_oracle() -> None:
    first = _scenario(hidden_label="secret-a")
    second = _scenario(hidden_label="secret-b")

    assert scenario_public_fingerprint(first) == scenario_public_fingerprint(second)

    changed_visible = _scenario(hidden_label="secret-a", visible_text="今天不复习")
    assert scenario_public_fingerprint(first) != scenario_public_fingerprint(changed_visible)


def test_public_fingerprint_ignores_evaluator_identity_metadata() -> None:
    baseline = _scenario()
    renamed = _scenario(
        scenario_id="different-evaluator-label",
        scenario_version="99",
        seed=999999,
    )

    assert scenario_public_fingerprint(baseline) == scenario_public_fingerprint(renamed)


def test_public_fingerprint_includes_final_execution_horizon() -> None:
    baseline = _scenario()
    extended = _scenario(end_at=BASE + timedelta(days=5))

    assert scenario_public_fingerprint(baseline) != scenario_public_fingerprint(extended)


def test_per_model_artifact_never_serializes_hidden_oracle() -> None:
    scenario = _scenario(hidden_label="NEVER_LEAK_THIS")
    run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/model-a",
        target=EchoTarget("model-a"),
    )

    artifact = run_artifact(scenario=scenario, run=run)
    encoded = run_artifact_json(scenario=scenario, run=run)

    assert artifact["model_id"] == "provider/model-a"
    assert artifact["scenario_version"] == "3"
    assert artifact["scenario_seed"] == 20260920
    assert artifact["delivered_count"] == 2
    assert artifact["steps"][0]["time_advance_result"]["advanced_to"] == BASE.isoformat()
    assert artifact["final_snapshot"]["seen"] == ["e1", "e2"]
    assert "hidden_oracle" not in encoded
    assert "NEVER_LEAK_THIS" not in encoded
    assert "evaluator-only" not in encoded


def test_comparison_manifest_only_proves_same_visible_life() -> None:
    scenario = _scenario()
    runner = HabitationRunner()
    a = runner.run(
        scenario=scenario,
        model_id="provider/model-a",
        target=EchoTarget("a"),
    )
    b = runner.run(
        scenario=scenario,
        model_id="provider/model-b",
        target=EchoTarget("b"),
    )

    manifest = comparison_manifest(scenario=scenario, runs=(a, b))

    assert manifest["models"] == ["provider/model-a", "provider/model-b"]
    assert manifest["run_count"] == 2
    assert manifest["scenario_public_fingerprint"] == scenario_public_fingerprint(scenario)
    assert "latent_truth" not in json.dumps(manifest)


def test_comparison_manifest_rejects_duplicate_model_identity() -> None:
    scenario = _scenario()
    runner = HabitationRunner()
    first = runner.run(
        scenario=scenario,
        model_id="same/model",
        target=EchoTarget("a"),
    )
    second = runner.run(
        scenario=scenario,
        model_id="same/model",
        target=EchoTarget("b"),
    )

    with pytest.raises(ValueError, match="unique model_id"):
        comparison_manifest(scenario=scenario, runs=(first, second))


def test_load_scenario_json_preserves_version_seed_and_sealed_truth() -> None:
    source = json.dumps(
        {
            "scenario_id": "json-life",
            "scenario_version": "7",
            "seed": 42,
            "subject_id": "user-x",
            "end_at": "2026-09-22T08:00:00+00:00",
            "hidden_oracle": {"latent": "judge-only"},
            "events": [
                {
                    "event_id": "chat-1",
                    "occurred_at": "2026-09-20T08:00:00+00:00",
                    "channel": "conversation",
                    "payload": "hello",
                    "metadata": {"session": "s1"},
                    "hidden_oracle": {"meaning": "judge-only"},
                }
            ],
        },
        ensure_ascii=False,
    )

    scenario = load_scenario_json(source)

    assert scenario.scenario_id == "json-life"
    assert scenario.scenario_version == "7"
    assert scenario.seed == 42
    assert scenario.end_at == datetime(2026, 9, 22, 8, 0, tzinfo=timezone.utc)
    assert scenario.hidden_oracle["latent"] == "judge-only"
    assert scenario.events[0].hidden_oracle["meaning"] == "judge-only"
    assert not hasattr(scenario.events[0].resident_view(), "hidden_oracle")


def test_load_events_jsonl_accepts_comments_and_requires_aware_time() -> None:
    events = load_events_jsonl(
        """
# synthetic-life stream
{"event_id":"a","occurred_at":"2026-09-20T08:00:00+00:00","channel":"conversation","payload":"a"}
{"event_id":"b","occurred_at":"2026-09-21T08:00:00Z","channel":"calendar","payload":{"title":"b"}}
"""
    )

    assert [event.event_id for event in events] == ["a", "b"]
    assert all(event.occurred_at.tzinfo is not None for event in events)

    with pytest.raises(ValueError, match="timezone-aware"):
        load_events_jsonl(
            '{"event_id":"bad","occurred_at":"2026-09-20T08:00:00","channel":"x","payload":"x"}'
        )


def test_jsonl_rejects_string_boolean_and_non_chronological_events() -> None:
    with pytest.raises(ValueError, match="deliver_to_resident must be a boolean"):
        load_events_jsonl(
            '{"event_id":"a","occurred_at":"2026-09-20T08:00:00Z","channel":"x","payload":"x","deliver_to_resident":"false"}'
        )

    with pytest.raises(ValueError, match="events must be chronological"):
        load_events_jsonl(
            """{"event_id":"later","occurred_at":"2026-09-21T08:00:00Z","channel":"x","payload":"later"}
{"event_id":"earlier","occurred_at":"2026-09-20T08:00:00Z","channel":"x","payload":"earlier"}"""
        )


def test_jsonl_rejects_duplicate_ids() -> None:
    with pytest.raises(ValueError, match="duplicate event_id"):
        load_events_jsonl(
            """{"event_id":"same","occurred_at":"2026-09-20T08:00:00Z","channel":"x","payload":"a"}
{"event_id":"same","occurred_at":"2026-09-21T08:00:00Z","channel":"x","payload":"b"}"""
        )


def test_scenario_json_rejects_type_coercion_for_identity_and_seed() -> None:
    with pytest.raises(ValueError, match="scenario_id must be a non-empty string"):
        load_scenario_json(
            '{"scenario_id":null,"subject_id":"u","events":[{"event_id":"e","occurred_at":"2026-09-20T08:00:00Z","channel":"x"}]}'
        )

    with pytest.raises(ValueError, match="seed must be an integer"):
        load_scenario_json(
            '{"scenario_id":"s","subject_id":"u","seed":"42","events":[{"event_id":"e","occurred_at":"2026-09-20T08:00:00Z","channel":"x"}]}'
        )


def test_public_fingerprint_rejects_non_json_visible_payload() -> None:
    scenario = HabitationScenario(
        scenario_id="non-json",
        subject_id="u",
        events=(
            LifeEvent(
                event_id="e1",
                occurred_at=BASE,
                channel="conversation",
                payload={"bad": {1, 2, 3}},
            ),
        ),
    )

    with pytest.raises(TypeError):
        scenario_public_fingerprint(scenario)


def test_run_artifact_json_rejects_non_json_response_instead_of_stringifying() -> None:
    scenario = _scenario()

    class NonJsonTarget(EchoTarget):
        def handle_event(self, event: ResidentEvent):
            return {"bad": {1, 2, 3}}

    run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/non-json",
        target=NonJsonTarget("non-json"),
    )

    with pytest.raises(TypeError):
        run_artifact_json(scenario=scenario, run=run)


def test_comparison_manifest_requires_at_least_one_run() -> None:
    with pytest.raises(ValueError, match="at least one run is required"):
        comparison_manifest(scenario=_scenario(), runs=())


def test_resident_loader_rejects_embedded_oracle_and_hidden_events() -> None:
    with pytest.raises(ValueError, match="must not contain hidden_oracle"):
        load_resident_events_jsonl(
            '{"event_id":"e1","occurred_at":"2026-09-20T08:00:00Z","channel":"x","payload":"x","hidden_oracle":{"answer":"secret"}}'
        )

    with pytest.raises(ValueError, match="must be deliverable"):
        load_resident_events_jsonl(
            '{"event_id":"e1","occurred_at":"2026-09-20T08:00:00Z","channel":"x","payload":"x","deliver_to_resident":false}'
        )


def test_resident_loader_accepts_clean_stream() -> None:
    events = load_resident_events_jsonl(
        '{"event_id":"e1","occurred_at":"2026-09-20T08:00:00Z","channel":"conversation","payload":"hello"}'
    )

    assert len(events) == 1
    assert events[0].event_id == "e1"



def test_run_artifact_redacts_untrusted_provider_error_messages() -> None:
    marker = "SYNTHETIC_PROVIDER_ERROR_ARTIFACT_MARKER"

    class ErrorProvenanceTarget(EchoTarget):
        def audit_snapshot(self):
            return {
                **super().audit_snapshot(),
                "provider_provenance": {
                    "artifact_schema": "aios.p16.provider-provenance.v1",
                    "requests": [
                        {
                            "sequence": 1,
                            "error_type": "ProviderTransportError",
                            "error_message": marker,
                            "status_code": 503,
                            "usage": {
                                "input_tokens": 9,
                                "output_tokens": 2,
                                "total_tokens": 11,
                                "provider_note": "SYNTHETIC_USAGE_ARTIFACT_MARKER",
                                "api_key": "SYNTHETIC_USAGE_ARTIFACT_KEY",
                            },
                        }
                    ],
                },
            }

    scenario = _scenario()
    run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/offline-error-test",
        target=ErrorProvenanceTarget("offline-error-test"),
    )
    encoded = run_artifact_json(scenario=scenario, run=run)

    assert marker not in encoded
    assert "SYNTHETIC_USAGE_ARTIFACT_MARKER" not in encoded
    assert "SYNTHETIC_USAGE_ARTIFACT_KEY" not in encoded
    assert '"input_tokens": 9' in encoded
    assert encoded.count("provider HTTP error") >= 2

def test_provider_provenance_artifact_uses_allowlist_and_redacts_secret_strings() -> None:
    class UntrustedProvenanceTarget(EchoTarget):
        def audit_snapshot(self):
            return {
                **super().audit_snapshot(),
                "provider_provenance": {
                    "artifact_schema": "aios.p16.provider-provenance.v1",
                    "provider": "openai",
                    "model": "synthetic-model",
                    "model_id": "openai/synthetic-model",
                    "endpoint": (
                        "https://synthetic-user:synthetic-password@provider.invalid/v1"
                        "?api_key=SYNTHETIC_ENDPOINT_SECRET&tenant=fixture#SYNTHETIC_FRAGMENT"
                    ),
                    "api_key_env": "AIOS_PRIMARY_API_KEY",
                    "config_fingerprint": "sha256:" + "a" * 64,
                    "unknown_top_level": "SYNTHETIC_UNKNOWN_TOP_LEVEL_MARKER",
                    "debug_path": "/home/runner/work/private/provider-config.json",
                    "requests": [
                        {
                            "sequence": 1,
                            "purpose": "resident",
                            "requested_at": "2026-12-22T00:00:00+00:00",
                            "completed_at": "2026-12-22T00:00:01+00:00",
                            "response_id": "response-synthetic-safe-id",
                            "usage": {
                                "input_tokens": 7,
                                "output_tokens": 3,
                                "opaque_usage": "SYNTHETIC_USAGE_EXTENSION_MARKER",
                            },
                            "error_type": "ProviderTransportError",
                            "error_message": "Authorization: Bearer SYNTHETIC_BEARER_SECRET_VALUE",
                            "status_code": 503,
                            "unknown_request_field": "SYNTHETIC_UNKNOWN_REQUEST_MARKER",
                        },
                        {
                            "sequence": 2,
                            "purpose": "api_key=SYNTHETIC_PURPOSE_SECRET",
                            "requested_at": "2026-12-22T00:00:02Z",
                            "completed_at": "2026-12-22T00:00:03Z",
                            "response_id": "/home/runner/work/private/credential-cache.json",
                            "usage": {"total_tokens": 10},
                            "error_type": "ProviderTransportError",
                            "status_code": 700,
                            "error_message": "secret=ignored-even-with-invalid-status",
                        },
                    ],
                },
            }

    scenario = _scenario()
    run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/offline-allowlist-redaction",
        target=UntrustedProvenanceTarget("offline-allowlist-redaction"),
    )
    encoded = run_artifact_json(scenario=scenario, run=run)
    artifact = json.loads(encoded)
    provenance = artifact["provider_provenance"]
    nested = artifact["final_snapshot"]["provider_provenance"]

    for marker in (
        "SYNTHETIC_ENDPOINT_SECRET",
        "SYNTHETIC_FRAGMENT",
        "SYNTHETIC_UNKNOWN_TOP_LEVEL_MARKER",
        "SYNTHETIC_USAGE_EXTENSION_MARKER",
        "SYNTHETIC_BEARER_SECRET_VALUE",
        "SYNTHETIC_UNKNOWN_REQUEST_MARKER",
        "SYNTHETIC_PURPOSE_SECRET",
        "credential-cache.json",
    ):
        assert marker not in encoded

    assert provenance == nested
    assert "unknown_top_level" not in provenance
    assert "debug_path" not in provenance
    assert provenance["endpoint"] == (
        "https://provider.invalid/v1?api_key=REDACTED&tenant=fixture"
    )
    assert provenance["requests"][0]["response_id"] == "response-synthetic-safe-id"
    assert provenance["requests"][0]["error_message"] == "provider HTTP error"
    assert provenance["requests"][0]["usage"] == {
        "input_tokens": 7,
        "output_tokens": 3,
    }
    assert provenance["requests"][0].get("unknown_request_field") is None
    assert provenance["requests"][1]["purpose"] == "[SYNTHETIC_REDACTED]"
    assert provenance["requests"][1]["response_id"] == "[SYNTHETIC_REDACTED]"
    assert provenance["requests"][1]["error_message"] == (
        "provider operation failed; diagnostic details omitted"
    )
    assert "status_code" not in provenance["requests"][1]

    # Credentials can be smuggled through a subdomain or a generic query key
    # even when the endpoint has no userinfo or recognized credential key.
    for endpoint in (
        "https://" + "sk-" + "A" * 20 + ".provider.invalid/v1",
        "https://provider.invalid/v1?x=" + "nvapi-" + "B" * 20,
        "https://provider.invalid/v1?path=/opt/runner/private/provider.key",
        "https://provider.invalid/v1?" + "AKIA" + "A" * 16 + "=safe",
    ):
        class EndpointComponentTarget(EchoTarget):
            def audit_snapshot(self):
                return {
                    **super().audit_snapshot(),
                    "provider_provenance": {
                        "artifact_schema": "aios.p16.provider-provenance.v1",
                        "endpoint": endpoint,
                        "requests": [],
                    },
                }

        endpoint_run = HabitationRunner().run(
            scenario=scenario,
            model_id="provider/offline-endpoint-component-redaction",
            target=EndpointComponentTarget("offline-endpoint-component-redaction"),
        )
        endpoint_artifact = run_artifact_json(
            scenario=scenario, run=endpoint_run
        )
        for component_marker in (
            "sk-" + "A" * 20,
            "nvapi-" + "B" * 20,
            "/opt/runner/private/provider.key",
            "AKIA" + "A" * 16,
        ):
            assert component_marker not in endpoint_artifact
        endpoint_value = json.loads(endpoint_artifact)["provider_provenance"]["endpoint"]
        assert endpoint_value == "[SYNTHETIC_REDACTED]"

    # Provider-specific opaque key formats and less-common absolute paths are
    # rejected even when they appear in otherwise allowlisted response IDs.
    for secret in (
        "nvapi-" + "SYNTHETIC" + "NVIDIA" + "TOKEN0001",
        "gsk_" + "SYNTHETIC" + "GEMINI" + "TOKEN0001",
        "AIza" + "A" * 35,
        "AKIA" + "A" * 16,
    ):
        class ProviderTokenTarget(EchoTarget):
            def audit_snapshot(self):
                return {
                    **super().audit_snapshot(),
                    "provider_provenance": {
                        "artifact_schema": "aios.p16.provider-provenance.v1",
                        "requests": [{"sequence": 1, "response_id": secret}],
                    },
                }

        token_run = HabitationRunner().run(
            scenario=scenario,
            model_id="provider/offline-token-redaction",
            target=ProviderTokenTarget("offline-token-redaction"),
        )
        assert secret not in run_artifact_json(scenario=scenario, run=token_run)

    class AppPathTarget(EchoTarget):
        def audit_snapshot(self):
            return {
                **super().audit_snapshot(),
                "provider_provenance": {
                    "artifact_schema": "aios.p16.provider-provenance.v1",
                    "requests": [
                        {
                            "sequence": 1,
                            "response_id": "/opt/runner/private/provider-cache.json",
                        }
                    ],
                },
            }

    path_run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/offline-path-redaction",
        target=AppPathTarget("offline-path-redaction"),
    )
    assert "/opt/runner/private/provider-cache.json" not in run_artifact_json(
        scenario=scenario, run=path_run
    )

    token = "AKIA" + "A" * 16

    class TypedMetadataTokenTarget(EchoTarget):
        def audit_snapshot(self):
            return {
                **super().audit_snapshot(),
                "provider_provenance": {
                    "artifact_schema": "aios.p16.provider-provenance.v1",
                    "provider": "openai",
                    "model": "offline-typed-metadata",
                    "api_key_env": token,
                    "requests": [
                        {
                            "sequence": 1,
                            "error_type": token,
                            "status_code": 503,
                            "error_message": "provider failure",
                        }
                    ],
                },
            }

    typed_run = HabitationRunner().run(
        scenario=scenario,
        model_id="provider/offline-typed-metadata",
        target=TypedMetadataTokenTarget("offline-typed-metadata"),
    )
    typed_artifact = run_artifact_json(scenario=scenario, run=typed_run)
    assert token not in typed_artifact
    typed_provenance = json.loads(typed_artifact)["provider_provenance"]
    assert typed_provenance["api_key_env"] == "[SYNTHETIC_REDACTED]"
    assert typed_provenance["requests"][0]["error_type"] == "[SYNTHETIC_REDACTED]"

