"""Scenario I/O and leak-safe artifact serialization for P16 benchmarks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import re
import urllib.parse as urllib_parse
from pathlib import Path
from typing import Any, Mapping, Sequence

from .provider_runtime import safe_provider_usage, safe_endpoint_for_provenance
from .harness import (
    HabitationRun,
    HabitationScenario,
    HabitationStep,
    LifeEvent,
    ResidentEvent,
)


@dataclass(frozen=True, slots=True)
class FixtureManifest:
    scenario_id: str
    scenario_version: str
    seed: int
    subject_id: str
    resident_stream: str
    evaluator_oracle: str
    end_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class LoadedFixture:
    manifest: FixtureManifest
    scenario: HabitationScenario


@dataclass(frozen=True, slots=True)
class LoadedResidentFixture:
    """Resident-run bundle that never reads evaluator oracle bytes."""

    manifest: FixtureManifest
    scenario: HabitationScenario


@dataclass(frozen=True, slots=True)
class LoadedRunArtifact:
    artifact_schema: str
    scenario_id: str
    scenario_version: str
    scenario_public_fingerprint: str
    model_id: str
    run: HabitationRun
    raw: Mapping[str, Any]


def _safe_fixture_child(root: Path, relative: str, *, expected_dir: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("fixture path must be a non-empty string")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("fixture path must stay under the fixture root")
    if not rel.parts or rel.parts[0] != expected_dir:
        raise ValueError(
            f"fixture path must live under {expected_dir}/"
        )
    root_resolved = root.resolve()
    target = (root_resolved / rel).resolve()
    if root_resolved not in target.parents:
        raise ValueError("fixture path escaped fixture root")
    return target


def load_fixture_manifest(text: str) -> FixtureManifest:
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("fixture manifest must contain one object")
    seed = raw.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("manifest seed must be a non-negative integer")
    end_at_raw = raw.get("end_at")
    if end_at_raw is not None and not isinstance(end_at_raw, str):
        raise ValueError("manifest end_at must be an ISO-8601 string when provided")
    return FixtureManifest(
        scenario_id=_required_string(raw, "scenario_id"),
        scenario_version=_required_string(raw, "scenario_version"),
        seed=seed,
        subject_id=_required_string(raw, "subject_id"),
        resident_stream=_required_string(raw, "resident_stream"),
        evaluator_oracle=_required_string(raw, "evaluator_oracle"),
        end_at=(None if end_at_raw is None else _parse_datetime(end_at_raw)),
    )


def load_resident_fixture(
    root: str | Path,
    manifest_name: str,
) -> LoadedResidentFixture:
    """Load manifest + resident stream only; never open evaluator oracle.

    Evaluator metadata may remain in the manifest for artifact identity, but the
    returned HabitationScenario contains no hidden oracle and target factories still
    receive only ResidentScenarioDescriptor(subject_id).
    """

    root_path = Path(root).resolve()
    if not isinstance(manifest_name, str) or not manifest_name.strip():
        raise ValueError("manifest_name must be a non-empty string")
    rel_manifest = Path(manifest_name)
    if rel_manifest.is_absolute() or ".." in rel_manifest.parts:
        raise ValueError("manifest path must stay under fixture root")
    manifest_path = (root_path / rel_manifest).resolve()
    if manifest_path.parent != root_path:
        raise ValueError("manifest must live directly under fixture root")

    manifest = load_fixture_manifest(manifest_path.read_text(encoding="utf-8"))
    resident_path = _safe_fixture_child(
        root_path,
        manifest.resident_stream,
        expected_dir="resident",
    )
    events = load_resident_events_jsonl(
        resident_path.read_text(encoding="utf-8")
    )
    scenario = HabitationScenario(
        scenario_id=manifest.scenario_id,
        scenario_version=manifest.scenario_version,
        seed=manifest.seed,
        subject_id=manifest.subject_id,
        events=events,
        hidden_oracle={},
        end_at=manifest.end_at,
    )
    return LoadedResidentFixture(manifest=manifest, scenario=scenario)


def load_fixture_bundle(
    root: str | Path,
    manifest_name: str,
) -> LoadedFixture:
    """Load one evaluator-side fixture while keeping resident/oracle files separate."""

    root_path = Path(root).resolve()
    if not isinstance(manifest_name, str) or not manifest_name.strip():
        raise ValueError("manifest_name must be a non-empty string")
    rel_manifest = Path(manifest_name)
    if rel_manifest.is_absolute() or ".." in rel_manifest.parts:
        raise ValueError("manifest path must stay under fixture root")
    manifest_path = (root_path / rel_manifest).resolve()
    if manifest_path.parent != root_path:
        raise ValueError("manifest must live directly under fixture root")

    manifest = load_fixture_manifest(manifest_path.read_text(encoding="utf-8"))
    resident_path = _safe_fixture_child(
        root_path,
        manifest.resident_stream,
        expected_dir="resident",
    )
    oracle_path = _safe_fixture_child(
        root_path,
        manifest.evaluator_oracle,
        expected_dir="oracle",
    )

    events = load_resident_events_jsonl(
        resident_path.read_text(encoding="utf-8")
    )
    oracle_raw = json.loads(oracle_path.read_text(encoding="utf-8"))
    if not isinstance(oracle_raw, dict):
        raise ValueError("oracle fixture must contain one object")
    if oracle_raw.get("scenario_id") != manifest.scenario_id:
        raise ValueError("oracle scenario_id does not match manifest")
    for key, expected in (
        ("scenario_version", manifest.scenario_version),
        ("seed", manifest.seed),
        ("subject_id", manifest.subject_id),
    ):
        if key not in oracle_raw:
            raise ValueError(f"oracle missing {key}")
        if oracle_raw[key] != expected:
            raise ValueError(f"oracle {key} does not match manifest")

    scenario = HabitationScenario(
        scenario_id=manifest.scenario_id,
        scenario_version=manifest.scenario_version,
        seed=manifest.seed,
        subject_id=manifest.subject_id,
        events=events,
        hidden_oracle=oracle_raw,
        end_at=manifest.end_at,
    )
    return LoadedFixture(manifest=manifest, scenario=scenario)


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("occurred_at must be timezone-aware")
    return parsed


def _required_string(raw: Mapping[str, Any], field_name: str) -> str:
    value = raw.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _optional_mapping(raw: Mapping[str, Any], field_name: str) -> dict[str, Any]:
    value = raw.get(field_name)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be an object")
    return dict(value)


def _optional_bool(
    raw: Mapping[str, Any],
    field_name: str,
    *,
    default: bool,
) -> bool:
    value = raw.get(field_name, default)
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return value


def _event_from_mapping(raw: Mapping[str, Any]) -> LifeEvent:
    if not isinstance(raw, Mapping):
        raise ValueError("event must be an object")

    occurred_raw = raw.get("occurred_at")
    if not isinstance(occurred_raw, str):
        raise ValueError("occurred_at must be an ISO-8601 string")

    return LifeEvent(
        event_id=_required_string(raw, "event_id"),
        occurred_at=_parse_datetime(occurred_raw),
        channel=_required_string(raw, "channel"),
        payload=raw.get("payload"),
        metadata=_optional_mapping(raw, "metadata"),
        hidden_oracle=_optional_mapping(raw, "hidden_oracle"),
        deliver_to_resident=_optional_bool(
            raw,
            "deliver_to_resident",
            default=True,
        ),
    )


def load_scenario_json(text: str) -> HabitationScenario:
    """Load one sealed evaluator-side scenario from JSON."""

    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("scenario JSON must contain one object")

    events_raw = raw.get("events")
    if not isinstance(events_raw, list):
        raise ValueError("scenario events must be a list")

    tags_raw = raw.get("tags", ())
    if not isinstance(tags_raw, (list, tuple)):
        raise ValueError("tags must be an array")
    if not all(isinstance(tag, str) and tag.strip() for tag in tags_raw):
        raise ValueError("tags must contain non-empty strings")

    seed_raw = raw.get("seed", 0)
    if not isinstance(seed_raw, int) or isinstance(seed_raw, bool):
        raise ValueError("seed must be an integer")

    version_raw = raw.get("scenario_version", "1")
    if not isinstance(version_raw, str) or not version_raw.strip():
        raise ValueError("scenario_version must be a non-empty string")

    end_at_raw = raw.get("end_at")
    if end_at_raw is not None and not isinstance(end_at_raw, str):
        raise ValueError("end_at must be an ISO-8601 string when provided")

    return HabitationScenario(
        scenario_id=_required_string(raw, "scenario_id"),
        subject_id=_required_string(raw, "subject_id"),
        events=tuple(_event_from_mapping(item) for item in events_raw),
        hidden_oracle=_optional_mapping(raw, "hidden_oracle"),
        tags=tuple(tags_raw),
        scenario_version=version_raw,
        seed=seed_raw,
        end_at=(None if end_at_raw is None else _parse_datetime(end_at_raw)),
    )


def load_events_jsonl(text: str) -> tuple[LifeEvent, ...]:
    """Load and validate a chronological resident/evaluator event stream."""

    events: list[LifeEvent] = []
    seen_ids: set[str] = set()
    previous: datetime | None = None

    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        raw = json.loads(stripped)
        if not isinstance(raw, dict):
            raise ValueError(f"JSONL line {line_number} must contain an object")

        event = _event_from_mapping(raw)
        if event.event_id in seen_ids:
            raise ValueError(
                f"duplicate event_id at JSONL line {line_number}: {event.event_id}"
            )
        if previous is not None and event.occurred_at < previous:
            raise ValueError(
                f"events must be chronological at JSONL line {line_number}"
            )

        seen_ids.add(event.event_id)
        previous = event.occurred_at
        events.append(event)

    return tuple(events)


def load_resident_events_jsonl(text: str) -> tuple[LifeEvent, ...]:
    """Load a model-side event stream and reject any evaluator-only content."""

    events = load_events_jsonl(text)
    for event in events:
        if event.hidden_oracle:
            raise ValueError(
                f"resident event {event.event_id} must not contain hidden_oracle"
            )
        if not event.deliver_to_resident:
            raise ValueError(
                f"resident event {event.event_id} must be deliverable"
            )
    return events


def _resident_event_dict(event: ResidentEvent) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "occurred_at": event.occurred_at.isoformat(),
        "channel": event.channel,
        "payload": event.payload,
        "metadata": dict(event.metadata),
    }


def scenario_public_fingerprint(scenario: HabitationScenario) -> str:
    """Hash exactly the life data visible to resident models.

    Hidden oracle fields and evaluator-only events are excluded. Visible payloads
    must be JSON serializable; silently stringifying arbitrary Python objects would
    make cross-machine reproducibility unreliable.
    """

    payload = {
        "resident_input_schema": "aios.p16.resident-visible-input.v1",
        "subject_id": scenario.subject_id,
        "end_at": (
            None if scenario.end_at is None else scenario.end_at.isoformat()
        ),
        "events": [
            _resident_event_dict(event.resident_view())
            for event in scenario.events
            if event.deliver_to_resident
        ],
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


_SYNTHETIC_REDACTION_MARKER = "[SYNTHETIC_REDACTED]"
_PROVENANCE_SECRET_PATTERNS = (
    re.compile(
        r"(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?|"
        r"password|passwd|secret(?:[_-]?key)?|credential|private[_-]?key|"
        r"signature|jwt)\s*[:=]\s*[^\s,;&]+"
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|sk_[A-Za-z0-9_-]{12,}|"
        r"gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{12,}|"
        r"nvapi-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9_-]{16,}|"
        r"AIza[A-Za-z0-9_-]{30,}|AKIA[0-9A-Z]{16})"
    ),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    ),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE),
)
_PROVENANCE_PATH_PATTERN = re.compile(
    r"(?i)(?:file://|(?:[A-Z]:\\|\\\\[^\\\s]+\\)[^\s]*|"
    r"/(?:home|users|root|tmp|var|etc|mnt|opt|srv|app|code|repo|proc|dev|workspace|workspaces|work|runner|github|build|private)/[^\s]*)"
)
_PROVENANCE_CLASS_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_PROVENANCE_ENV_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
_PROVENANCE_TIMESTAMP_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


def _safe_provenance_text(value: object) -> str:
    """Reject an entire provider-controlled string if it resembles a secret or path."""

    if not isinstance(value, str) or len(value) > 512:
        return _SYNTHETIC_REDACTION_MARKER
    if any(pattern.search(value) for pattern in _PROVENANCE_SECRET_PATTERNS):
        return _SYNTHETIC_REDACTION_MARKER
    if _PROVENANCE_PATH_PATTERN.search(value):
        return _SYNTHETIC_REDACTION_MARKER
    return value


def _safe_provenance_timestamp(value: object) -> str | None:
    if not isinstance(value, str) or not _PROVENANCE_TIMESTAMP_PATTERN.fullmatch(value):
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _safe_provenance_int(value: object, *, minimum: int = 0) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= minimum:
        return value
    return None


def _safe_provenance_number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        finite = math.isfinite(float(value))
    except (OverflowError, ValueError):
        return None
    return value if finite else None


def _safe_provenance_endpoint(value: object) -> str:
    if not isinstance(value, str):
        return _SYNTHETIC_REDACTION_MARKER
    endpoint = safe_endpoint_for_provenance(value)
    if endpoint == "redacted-endpoint":
        return _SYNTHETIC_REDACTION_MARKER
    try:
        parts = urllib_parse.urlsplit(endpoint)
    except ValueError:
        return _SYNTHETIC_REDACTION_MARKER
    # Query parameters with known credential names have already been redacted.
    # Reject token-shaped material in every remaining URL component, including
    # hostnames and values carried under generic parameter names.
    if any(
        pattern.search(parts.hostname or "")
        or pattern.search(parts.path)
        for pattern in _PROVENANCE_SECRET_PATTERNS
    ):
        return _SYNTHETIC_REDACTION_MARKER
    if _PROVENANCE_PATH_PATTERN.search(parts.path):
        return _SYNTHETIC_REDACTION_MARKER
    for query_key, query_value in urllib_parse.parse_qsl(
        parts.query, keep_blank_values=True
    ):
        if any(pattern.search(query_key) for pattern in _PROVENANCE_SECRET_PATTERNS):
            return _SYNTHETIC_REDACTION_MARKER
        if _PROVENANCE_PATH_PATTERN.search(query_key):
            return _SYNTHETIC_REDACTION_MARKER
        if any(pattern.search(query_value) for pattern in _PROVENANCE_SECRET_PATTERNS):
            return _SYNTHETIC_REDACTION_MARKER
        if _PROVENANCE_PATH_PATTERN.search(query_value):
            return _SYNTHETIC_REDACTION_MARKER
    return endpoint


def _safe_provider_provenance(
    snapshot: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Whitelist provider provenance and redact untrusted strings fail-closed."""

    provenance = snapshot.get("provider_provenance")
    if provenance is None:
        return None
    if not isinstance(provenance, Mapping):
        raise ValueError("provider_provenance must be a mapping when present")

    serialized = json.loads(
        json.dumps(
            dict(provenance),
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
    )
    if not isinstance(serialized, dict):
        raise ValueError("provider_provenance must serialize to an object")

    safe: dict[str, Any] = {}
    schema = serialized.get("artifact_schema")
    if schema == "aios.p16.provider-provenance.v1":
        safe["artifact_schema"] = schema

    provider = serialized.get("provider")
    if isinstance(provider, str) and provider.casefold() in {
        "openai", "anthropic", "gemini", "nvidia"
    }:
        safe["provider"] = provider.casefold()

    for key in ("model", "model_id"):
        if key in serialized:
            safe[key] = _safe_provenance_text(serialized[key])

    if "endpoint" in serialized:
        safe["endpoint"] = _safe_provenance_endpoint(serialized["endpoint"])

    if "api_key_env" in serialized:
        env_name = serialized["api_key_env"]
        safe["api_key_env"] = (
            env_name
            if (
                isinstance(env_name, str)
                and _PROVENANCE_ENV_PATTERN.fullmatch(env_name)
                and _safe_provenance_text(env_name) != _SYNTHETIC_REDACTION_MARKER
            )
            else _SYNTHETIC_REDACTION_MARKER
        )

    if "api_version" in serialized:
        api_version = serialized["api_version"]
        if api_version is None:
            safe["api_version"] = None
        else:
            safe["api_version"] = _safe_provenance_text(api_version)

    if "max_output_tokens" in serialized:
        value = _safe_provenance_int(serialized["max_output_tokens"], minimum=1)
        if value is not None:
            safe["max_output_tokens"] = value

    if "timeout_seconds" in serialized:
        value = _safe_provenance_number(serialized["timeout_seconds"])
        if value is not None and value > 0:
            safe["timeout_seconds"] = value

    if "temperature" in serialized:
        value = _safe_provenance_number(serialized["temperature"])
        if value is not None:
            safe["temperature"] = value

    if "store" in serialized and isinstance(serialized["store"], bool):
        safe["store"] = serialized["store"]

    if "reasoning_effort" in serialized:
        effort = serialized["reasoning_effort"]
        if effort is None or (isinstance(effort, str) and effort in {"low", "medium", "high"}):
            safe["reasoning_effort"] = effort
        else:
            safe["reasoning_effort"] = _SYNTHETIC_REDACTION_MARKER

    fingerprint = serialized.get("config_fingerprint")
    if isinstance(fingerprint, str) and re.fullmatch(
        r"sha256:[0-9a-f]{64}", fingerprint
    ):
        safe["config_fingerprint"] = fingerprint

    raw_requests = serialized.get("requests")
    if isinstance(raw_requests, list):
        requests: list[dict[str, Any]] = []
        for raw in raw_requests:
            if not isinstance(raw, Mapping):
                continue
            request: dict[str, Any] = {}
            sequence = _safe_provenance_int(raw.get("sequence"), minimum=1)
            if sequence is not None:
                request["sequence"] = sequence

            if "purpose" in raw:
                request["purpose"] = _safe_provenance_text(raw["purpose"])

            for key in ("requested_at", "completed_at"):
                timestamp = _safe_provenance_timestamp(raw.get(key))
                if timestamp is not None:
                    request[key] = timestamp

            if "response_id" in raw and raw["response_id"] is not None:
                request["response_id"] = _safe_provenance_text(raw["response_id"])

            if "usage" in raw:
                request["usage"] = safe_provider_usage(raw["usage"])

            if "error_type" in raw and raw["error_type"] is not None:
                error_type = raw["error_type"]
                request["error_type"] = (
                    error_type
                    if (
                        isinstance(error_type, str)
                        and _PROVENANCE_CLASS_PATTERN.fullmatch(error_type)
                        and _safe_provenance_text(error_type) != _SYNTHETIC_REDACTION_MARKER
                    )
                    else _SYNTHETIC_REDACTION_MARKER
                )

            status_code = _safe_provenance_int(
                raw.get("status_code"), minimum=100
            )
            if status_code is not None and status_code <= 599:
                request["status_code"] = status_code

            if raw.get("error_message") is not None or raw.get("exception_message") is not None or raw.get("error_detail") is not None:
                request["error_message"] = (
                    "provider HTTP error"
                    if status_code is not None and status_code <= 599
                    else "provider operation failed; diagnostic details omitted"
                )

            requests.append(request)
        safe["requests"] = requests

    # Unknown top-level and per-request fields are intentionally omitted. Provider
    # metadata is untrusted; only the documented provenance schema is retained.
    return safe

def run_artifact(
    *,
    scenario: HabitationScenario,
    run: HabitationRun,
) -> dict[str, Any]:
    """Create a persistable per-model artifact with no scenario oracle fields."""

    if run.scenario_id != scenario.scenario_id:
        raise ValueError("run and scenario do not match")
    if run.subject_id != scenario.subject_id:
        raise ValueError("run subject and scenario subject do not match")

    final_snapshot = dict(run.final_snapshot)
    if "provider_provenance" in final_snapshot:
        sanitized_snapshot_provenance = _safe_provider_provenance(
            {"provider_provenance": final_snapshot["provider_provenance"]}
        )
        final_snapshot["provider_provenance"] = sanitized_snapshot_provenance

    return {
        "artifact_schema": "aios.p16.habitation-run.v1",
        "scenario_id": scenario.scenario_id,
        "scenario_version": scenario.scenario_version,
        "scenario_seed": scenario.seed,
        "scenario_public_fingerprint": scenario_public_fingerprint(scenario),
        "subject_id": run.subject_id,
        "model_id": run.model_id,
        "provider_provenance": _safe_provider_provenance(run.final_snapshot),
        "delivered_count": run.delivered_count,
        "final_time_advance_result": run.final_time_advance_result,
        "steps": [
            {
                "event_id": step.event_id,
                "occurred_at": step.occurred_at.isoformat(),
                "channel": step.channel,
                "delivered": step.delivered,
                "time_advance_result": step.time_advance_result,
                "response": step.response,
            }
            for step in run.steps
        ],
        "final_snapshot": final_snapshot,
    }


def run_artifact_json(
    *,
    scenario: HabitationScenario,
    run: HabitationRun,
) -> str:
    return json.dumps(
        run_artifact(scenario=scenario, run=run),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
    )


def load_run_artifact_json(text: str) -> LoadedRunArtifact:
    """Rehydrate a completed resident artifact for evaluator-only processing."""

    raw = json.loads(text)
    if not isinstance(raw, Mapping):
        raise ValueError("run artifact must contain one JSON object")
    artifact_schema = _required_string(raw, "artifact_schema")
    if artifact_schema != "aios.p16.habitation-run.v1":
        raise ValueError("unsupported P16 run artifact schema")

    scenario_id = _required_string(raw, "scenario_id")
    scenario_version = _required_string(raw, "scenario_version")
    fingerprint = _required_string(raw, "scenario_public_fingerprint")
    subject_id = _required_string(raw, "subject_id")
    model_id = _required_string(raw, "model_id")

    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list):
        raise ValueError("run artifact steps must be an array")
    steps: list[HabitationStep] = []
    seen_event_ids: set[str] = set()
    for index, item in enumerate(steps_raw):
        if not isinstance(item, Mapping):
            raise ValueError(f"run artifact step {index} must be an object")
        event_id = _required_string(item, "event_id")
        if event_id in seen_event_ids:
            raise ValueError(f"duplicate run artifact event_id: {event_id}")
        seen_event_ids.add(event_id)
        occurred_raw = item.get("occurred_at")
        if not isinstance(occurred_raw, str):
            raise ValueError("run artifact occurred_at must be ISO-8601 text")
        delivered = item.get("delivered")
        if not isinstance(delivered, bool):
            raise ValueError("run artifact delivered must be boolean")
        steps.append(
            HabitationStep(
                event_id=event_id,
                occurred_at=_parse_datetime(occurred_raw),
                channel=_required_string(item, "channel"),
                delivered=delivered,
                time_advance_result=item.get("time_advance_result"),
                response=item.get("response"),
            )
        )

    final_snapshot = raw.get("final_snapshot")
    if not isinstance(final_snapshot, Mapping):
        raise ValueError("run artifact final_snapshot must be an object")

    run = HabitationRun(
        scenario_id=scenario_id,
        subject_id=subject_id,
        model_id=model_id,
        steps=tuple(steps),
        final_time_advance_result=raw.get("final_time_advance_result"),
        final_snapshot=dict(final_snapshot),
    )
    return LoadedRunArtifact(
        artifact_schema=artifact_schema,
        scenario_id=scenario_id,
        scenario_version=scenario_version,
        scenario_public_fingerprint=fingerprint,
        model_id=model_id,
        run=run,
        raw=dict(raw),
    )


def load_run_artifact(path: str | Path) -> LoadedRunArtifact:
    return load_run_artifact_json(
        Path(path).read_text(encoding="utf-8")
    )


def write_run_artifact(
    path: str | Path,
    *,
    scenario: HabitationScenario,
    run: HabitationRun,
) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        run_artifact_json(scenario=scenario, run=run) + "\n",
        encoding="utf-8",
    )
    return destination


def comparison_manifest(
    *,
    scenario: HabitationScenario,
    runs: Sequence[HabitationRun],
) -> dict[str, Any]:
    """Build a model-comparison manifest without ranking or evaluator truth."""

    if not runs:
        raise ValueError("at least one run is required")

    model_ids = [run.model_id for run in runs]
    if len(model_ids) != len(set(model_ids)):
        raise ValueError("comparison runs must have unique model_id values")

    for run in runs:
        if run.scenario_id != scenario.scenario_id:
            raise ValueError("all runs must use the same scenario")
        if run.subject_id != scenario.subject_id:
            raise ValueError("all runs must use the same subject")

    return {
        "artifact_schema": "aios.p16.comparison-manifest.v1",
        "scenario_id": scenario.scenario_id,
        "scenario_version": scenario.scenario_version,
        "scenario_seed": scenario.seed,
        "scenario_public_fingerprint": scenario_public_fingerprint(scenario),
        "models": sorted(model_ids),
        "run_count": len(runs),
    }
