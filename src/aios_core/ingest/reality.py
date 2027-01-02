"""Reality-source adapters and mechanical cleaning for AIOS v3.0.

This module is intentionally cognition-free. It standardizes source identity,
timestamps, provenance and objectively configured numeric compression. It never
infers personality, emotion, intent, relationships or higher-level user meaning.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, fields as dataclass_fields, is_dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    ValidationError,
    field_validator,
    model_validator,
)

from aios_core.contracts.enums import ErrorCode, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import CommitResult, OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent, TimePrecision, as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.revision.propagation import plan_invalidation
from aios_core.storage.idempotency import canonical_json_dumps, canonical_json_value
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError
from aios_core.security.sensitive_input import reject_credential_material_in_value


AUDIT_DIMENSION = "dim:system_ingest_audit"
AI_SELF_SUBJECT_ID = "ai_agent_self"
LEGACY_AI_SELF_OWNER_ID = "user_1"


def _stable_id(prefix: str, *parts: object) -> str:
    """Hash a structured identity without delimiter-boundary ambiguity."""
    raw = canonical_json_dumps(list(parts))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def _is_valid_utf8_text(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _validate_durable_json_field(value: Any, field_name: str) -> None:
    """Check the exact serializer contract before an Observation is committed."""
    try:
        canonical_json_value(value)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError(
            f"{field_name} is not a valid durable structured value: {exc}"
        ) from exc


def _contains_binary(
    value: Any,
    *,
    _active: set[int] | None = None,
) -> bool:
    """Detect raw binary recursively without crashing on cyclic containers."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if value is None or isinstance(value, (str, int, float, bool)):
        return False

    if _active is None:
        _active = set()
    marker = id(value)
    if marker in _active:
        return False

    if isinstance(value, BaseModel):
        _active.add(marker)
        try:
            return any(
                _contains_binary(
                    getattr(value, field_name),
                    _active=_active,
                )
                for field_name in type(value).model_fields
            )
        finally:
            _active.remove(marker)

    if is_dataclass(value) and not isinstance(value, type):
        _active.add(marker)
        try:
            return any(
                _contains_binary(
                    getattr(value, field.name),
                    _active=_active,
                )
                for field in dataclass_fields(value)
            )
        finally:
            _active.remove(marker)

    if isinstance(value, Mapping):
        _active.add(marker)
        try:
            return any(
                _contains_binary(key, _active=_active)
                or _contains_binary(item, _active=_active)
                for key, item in value.items()
            )
        finally:
            _active.remove(marker)

    if isinstance(value, (list, tuple, set, frozenset)):
        _active.add(marker)
        try:
            return any(
                _contains_binary(item, _active=_active)
                for item in value
            )
        finally:
            _active.remove(marker)

    return False


def _contains_non_finite_float(
    value: Any,
    *,
    _active: set[int] | None = None,
) -> bool:
    """Reject NaN/Infinity anywhere in untrusted structured reality metadata."""
    if isinstance(value, float):
        return not math.isfinite(value)
    if value is None or isinstance(value, (str, int, bool)):
        return False

    if _active is None:
        _active = set()
    marker = id(value)
    if marker in _active:
        return False

    if isinstance(value, BaseModel):
        _active.add(marker)
        try:
            return any(
                _contains_non_finite_float(
                    getattr(value, field_name),
                    _active=_active,
                )
                for field_name in type(value).model_fields
            )
        finally:
            _active.remove(marker)

    if is_dataclass(value) and not isinstance(value, type):
        _active.add(marker)
        try:
            return any(
                _contains_non_finite_float(
                    getattr(value, field.name),
                    _active=_active,
                )
                for field in dataclass_fields(value)
            )
        finally:
            _active.remove(marker)

    if isinstance(value, Mapping):
        _active.add(marker)
        try:
            return any(
                _contains_non_finite_float(key, _active=_active)
                or _contains_non_finite_float(item, _active=_active)
                for key, item in value.items()
            )
        finally:
            _active.remove(marker)

    if isinstance(value, (list, tuple, set, frozenset)):
        _active.add(marker)
        try:
            return any(
                _contains_non_finite_float(item, _active=_active)
                for item in value
            )
        finally:
            _active.remove(marker)

    return False


def _has_meaningful_fact_value(
    value: Any,
    *,
    _active: set[int] | None = None,
) -> bool:
    """Reject empty facts without treating valid zero/False values as empty."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())

    if _active is None:
        _active = set()
    marker = id(value)
    if marker in _active:
        return False

    if isinstance(value, BaseModel):
        _active.add(marker)
        try:
            return any(
                _has_meaningful_fact_value(
                    getattr(value, field_name),
                    _active=_active,
                )
                for field_name in type(value).model_fields
            )
        finally:
            _active.remove(marker)

    if is_dataclass(value) and not isinstance(value, type):
        _active.add(marker)
        try:
            return any(
                _has_meaningful_fact_value(
                    getattr(value, field.name),
                    _active=_active,
                )
                for field in dataclass_fields(value)
            )
        finally:
            _active.remove(marker)

    if isinstance(value, Mapping):
        _active.add(marker)
        try:
            return any(
                _has_meaningful_fact_value(item, _active=_active)
                for item in value.values()
            )
        finally:
            _active.remove(marker)

    if isinstance(value, (list, tuple, set, frozenset)):
        _active.add(marker)
        try:
            return any(
                _has_meaningful_fact_value(item, _active=_active)
                for item in value
            )
        finally:
            _active.remove(marker)

    # Numeric zero and False are meaningful facts, not empty sentinels.
    return True


def _digest_payload(value: Any) -> str:
    return hashlib.sha256(
        canonical_json_dumps(value).encode("utf-8")
    ).hexdigest()


def _failure_identity_digest(value: Any) -> str:
    """Hash a JSON-safe representation of rejected input; never persist raw content."""
    active: set[int] = set()

    def normalize(item: Any, depth: int = 0) -> Any:
        if depth > 16:
            return {"type": type(item).__name__, "truncated": True}
        if item is None or isinstance(item, (bool, int)):
            return item
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeError:
                raw_text = item.encode("utf-8", "surrogatepass")
                return {
                    "invalid_utf8_sha256": hashlib.sha256(raw_text).hexdigest(),
                    "codepoint_count": len(item),
                }
            return item
        if isinstance(item, float):
            if not math.isfinite(item):
                return {"non_finite": repr(item)}
            return item
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, (bytes, bytearray, memoryview)):
            raw = bytes(item)
            return {
                "binary_sha256": hashlib.sha256(raw).hexdigest(),
                "binary_length": len(raw),
            }
        if isinstance(item, BaseModel):
            try:
                item = item.model_dump(mode="python", round_trip=True)
            except Exception:
                return {"type": type(item).__name__}
        if is_dataclass(item) and not isinstance(item, type):
            item = {
                field.name: getattr(item, field.name)
                for field in dataclass_fields(item)
            }
        if isinstance(item, Mapping):
            marker = id(item)
            if marker in active:
                return {"type": "mapping", "cycle": True}
            active.add(marker)
            try:
                entries = [
                    (normalize(key, depth + 1), normalize(child, depth + 1))
                    for key, child in item.items()
                ]
                if all(isinstance(key, str) for key, _child in entries):
                    entries.sort(key=lambda entry: entry[0])
                    return {key: child for key, child in entries}
                # Preserve key types in the digest: int 1 and str "1" are not
                # interchangeable source payloads, even though str(key) collides.
                entries.sort(key=canonical_json_dumps)
                return {"$mapping_entries": entries}
            finally:
                active.remove(marker)
        if isinstance(item, (list, tuple)):
            marker = id(item)
            if marker in active:
                return {"type": type(item).__name__, "cycle": True}
            active.add(marker)
            try:
                return [normalize(child, depth + 1) for child in item]
            finally:
                active.remove(marker)
        if isinstance(item, (set, frozenset)):
            normalized = [normalize(child, depth + 1) for child in item]
            return sorted(normalized, key=canonical_json_dumps)
        return {"type": f"{type(item).__module__}.{type(item).__qualname__}"}

    return _digest_payload(normalize(value))


class SourceAdapterSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter_id: str = Field(min_length=1)
    source_kind: str = Field(min_length=1)
    dimension: str = Field(min_length=1)
    source_class: SourceClass
    schema_version: str = Field(default="1", min_length=1)
    default_modality: str = Field(min_length=1)

    @field_validator(
        "adapter_id",
        "source_kind",
        "dimension",
        "schema_version",
        "default_modality",
        mode="before",
    )
    @classmethod
    def normalize_identity_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_spec(self) -> "SourceAdapterSpec":
        reject_credential_material_in_value(self.model_dump(mode="python"))
        for name in (
            "adapter_id",
            "source_kind",
            "dimension",
            "schema_version",
            "default_modality",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} must not be blank")
        if not self.dimension.startswith("dim:"):
            raise ValueError("dimension must be explicit and start with 'dim:'")
        if self.source_class not in {SourceClass.USER, SourceClass.SENSOR}:
            raise ValueError(
                "reality adapters may only write USER or SENSOR source classes"
            )
        return self


class RealityRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    external_record_id: str = Field(min_length=1)
    occurred_at: datetime
    occurred_end_at: datetime | None = None
    value: Any
    modality: str | None = None
    unit: str | None = None
    source_locator: str | None = None
    received_at: datetime | None = None
    external_revision: str = "1"
    # The adapter must identify the exact active revision being replaced.
    supersedes_external_revision: str | None = None
    data_quality: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "external_record_id", "external_revision", "supersedes_external_revision",
        mode="before",
    )
    @classmethod
    def normalize_identity_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("modality", "unit", "source_locator", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: Any) -> Any:
        if value is None:
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_record(self) -> "RealityRecord":
        reject_credential_material_in_value(self.model_dump(mode="python"))
        if not self.external_record_id:
            raise ValueError("external_record_id must not be blank")
        if self.modality is not None and not self.modality:
            raise ValueError("modality must not be blank")
        if self.unit is not None and not self.unit:
            raise ValueError("unit must not be blank")
        if self.source_locator is not None and not self.source_locator:
            raise ValueError("source_locator must not be blank")
        if not self.external_revision:
            raise ValueError("external_revision must not be blank")
        if self.supersedes_external_revision is not None:
            if not self.supersedes_external_revision:
                raise ValueError("supersedes_external_revision must not be blank")
            if self.supersedes_external_revision == self.external_revision:
                raise ValueError("a source revision cannot supersede itself")
        for name in (
            "external_record_id", "external_revision", "supersedes_external_revision",
            "modality", "unit", "source_locator",
        ):
            value = getattr(self, name)
            if value is not None and not _is_valid_utf8_text(value):
                raise ValueError(f"{name} must be valid UTF-8 text")
        occurred = as_utc(self.occurred_at, "occurred_at")
        if self.occurred_end_at is not None:
            occurred_end = as_utc(self.occurred_end_at, "occurred_end_at")
            if occurred_end < occurred:
                raise ValueError("occurred_end_at must not be before occurred_at")
        if self.received_at is not None:
            as_utc(self.received_at, "received_at")
        if _contains_binary(self.value):
            raise ValueError(
                "raw binary payloads are not valid long-term AIOS reality facts"
            )
        if not _has_meaningful_fact_value(self.value):
            raise ValueError(
                "reality record value must contain at least one non-empty fact"
            )
        if _contains_binary(self.provenance) or _contains_binary(self.data_quality):
            raise ValueError("binary provenance/data_quality is not allowed")
        if any(
            _contains_non_finite_float(item)
            for item in (self.value, self.provenance, self.data_quality)
        ):
            raise ValueError(
                "non-finite numbers are not allowed in reality value/provenance/data_quality"
            )
        for name, item in (
            ("value", self.value),
            ("provenance", self.provenance),
            ("data_quality", self.data_quality),
        ):
            _validate_durable_json_field(item, name)
        return self


class MediaDescriptorRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    external_record_id: str = Field(min_length=1)
    occurred_at: datetime
    occurred_end_at: datetime | None = None
    descriptor: str = Field(min_length=1)
    descriptor_kind: str = Field(min_length=1)
    source_locator: str = Field(min_length=1)
    received_at: datetime | None = None
    external_revision: str = "1"
    data_quality: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    object_facts: tuple[str, ...] = ()

    @field_validator(
        "external_record_id",
        "descriptor",
        "descriptor_kind",
        "source_locator",
        "external_revision",
        mode="before",
    )
    @classmethod
    def normalize_text_fields(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("object_facts", mode="before")
    @classmethod
    def normalize_object_facts(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return tuple(
                item.strip() if isinstance(item, str) else item
                for item in value
            )
        return value

    @field_validator("object_facts")
    @classmethod
    def reject_empty_object_facts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item for item in value):
            raise ValueError("object_facts must not contain blank values")
        return value

    @model_validator(mode="after")
    def validate_record(self) -> "MediaDescriptorRecord":
        reject_credential_material_in_value(self.model_dump(mode="python"))
        for name in (
            "external_record_id",
            "descriptor",
            "descriptor_kind",
            "source_locator",
            "external_revision",
        ):
            if not str(getattr(self, name)):
                raise ValueError(f"{name} must not be blank")
        occurred = as_utc(self.occurred_at, "occurred_at")
        if self.occurred_end_at is not None:
            occurred_end = as_utc(self.occurred_end_at, "occurred_end_at")
            if occurred_end < occurred:
                raise ValueError("occurred_end_at must not be before occurred_at")
        if self.received_at is not None:
            as_utc(self.received_at, "received_at")
        if _contains_binary(self.provenance) or _contains_binary(self.data_quality):
            raise ValueError("binary provenance/data_quality is not allowed")
        if any(
            _contains_non_finite_float(item)
            for item in (self.provenance, self.data_quality, self.object_facts)
        ):
            raise ValueError(
                "non-finite numbers are not allowed in media provenance/data_quality/object_facts"
            )
        for name in ("external_record_id", "descriptor", "descriptor_kind", "source_locator", "external_revision"):
            value = getattr(self, name)
            if not _is_valid_utf8_text(value):
                raise ValueError(f"{name} must be valid UTF-8 text")
        for name, item in (
            ("provenance", self.provenance),
            ("data_quality", self.data_quality),
            ("object_facts", self.object_facts),
        ):
            _validate_durable_json_field(item, name)
        return self


class NumericSample(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    external_record_id: str = Field(min_length=1)
    occurred_at: datetime
    value: FiniteFloat
    source_locator: str | None = None

    @field_validator("external_record_id", "source_locator", mode="before")
    @classmethod
    def normalize_text_fields(cls, value: Any) -> Any:
        if value is None:
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_sample(self) -> "NumericSample":
        reject_credential_material_in_value(self.model_dump(mode="python"))
        if not self.external_record_id:
            raise ValueError("external_record_id must not be blank")
        if self.source_locator is not None and not self.source_locator:
            raise ValueError("source_locator must not be blank")
        as_utc(self.occurred_at, "occurred_at")
        return self


class MechanicalSeriesPolicy(BaseModel):
    """Explicit engineering policy; it carries no semantic/psychological meaning."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tolerance: FiniteFloat = Field(ge=0.0)
    change_threshold: FiniteFloat = Field(gt=0.0)
    max_gap_seconds: FiniteFloat = Field(default=300.0, gt=0.0)


class SourceIdentityConflict(ValueError):
    """An existing source identity was replayed with changed canonical content."""


@dataclass(frozen=True, slots=True)
class IngestReceipt:
    observation_id: str
    world_revision: int
    reused_existing: bool
    operation_id: str | None = None
    commit_result: CommitResult | None = None
    superseded_ref: ObjectRef | None = None
    stale_refs: tuple[tuple[str, int], ...] = ()



def _stable_commit_result(result: CommitResult) -> CommitResult:
    """Keep the durable operation receipt stable across first commit and replay.

    ``CommitResult.idempotent_replay`` describes this invocation, not the
    committed operation. ``IngestReceipt.reused_existing`` carries the
    invocation-local reuse signal; the embedded CommitResult is the original
    durable outcome and therefore always retains the first-commit value.
    """
    if result.idempotent_replay:
        return result.model_copy(update={"idempotent_replay": False})
    return result


@dataclass(frozen=True, slots=True)
class IngestFailureReceipt:
    audit_observation_id: str
    world_revision: int
    error_type: str


@dataclass(frozen=True, slots=True)
class MechanicalSeriesReceipt:
    series_id: str
    segment_observation_ids: tuple[str, ...]
    change_observation_ids: tuple[str, ...]
    input_sample_count: int
    world_revision: int
    reused_existing_count: int


class RealityIngestService:
    """Cognition-free ingestion into the unified WorldStore."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex | None = None,
        subject_id: str = "user_1",
        observation_listener: Callable[[ObjectRef], Any] | None = None,
    ) -> None:
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("subject_id must not be blank")
        self.store = store
        self.index = index
        self.subject_id = subject_id.strip()
        self.observation_listener = observation_listener

    @staticmethod
    def _validated_spec(spec: SourceAdapterSpec) -> SourceAdapterSpec:
        # Pydantic model_copy(update=...) does not validate updates. Public ingest
        # boundaries therefore revalidate frozen model snapshots before trusting
        # adapter identity or source-class semantics.
        return SourceAdapterSpec.model_validate(
            spec.model_dump(mode="python", round_trip=True)
        )

    @staticmethod
    def _validated_record(record: RealityRecord) -> RealityRecord:
        return RealityRecord.model_validate(
            record.model_dump(mode="python", round_trip=True)
        )

    @staticmethod
    def _validated_media_record(
        record: MediaDescriptorRecord | Mapping[str, Any],
    ) -> MediaDescriptorRecord:
        raw = (
            record.model_dump(mode="python", round_trip=True)
            if isinstance(record, MediaDescriptorRecord)
            else record
        )
        return MediaDescriptorRecord.model_validate(raw)

    @staticmethod
    def _validated_sample(
        sample: NumericSample | Mapping[str, Any],
    ) -> NumericSample:
        raw = (
            sample.model_dump(mode="python", round_trip=True)
            if isinstance(sample, NumericSample)
            else sample
        )
        return NumericSample.model_validate(raw)

    @staticmethod
    def _validated_policy(
        policy: MechanicalSeriesPolicy | Mapping[str, Any],
    ) -> MechanicalSeriesPolicy:
        raw = (
            policy.model_dump(mode="python", round_trip=True)
            if isinstance(policy, MechanicalSeriesPolicy)
            else policy
        )
        return MechanicalSeriesPolicy.model_validate(raw)

    def _catch_up(self) -> None:
        if self.index is not None:
            self.index.catch_up()

    def _notify_observation(self, object_id: str, revision: int = 1) -> None:
        """Notify the idempotent mechanical observer for a committed Observation.

        The callback may be invoked again by an exact ingest retry after a
        post-commit failure. Implementations must therefore deduplicate their
        durable side effects by the pinned Observation ref; this is retryable
        notification delivery, not an exactly-once callback guarantee.
        """

        if self.observation_listener is None:
            return
        self.observation_listener(
            ObjectRef(object_id=str(object_id), revision=int(revision))
        )

    @staticmethod
    def _adapter_identity(spec: SourceAdapterSpec) -> dict[str, str]:
        return {
            "adapter_id": spec.adapter_id,
            "source_kind": spec.source_kind,
            "dimension": spec.dimension,
            "source_class": spec.source_class.value,
            "schema_version": spec.schema_version,
        }

    def _get_payload_if_exists(self, object_id: str) -> dict[str, Any] | None:
        try:
            return self.store.get_payload(object_id, revision=1)
        except StoreError as exc:
            if exc.code == ErrorCode.NOT_FOUND:
                return None
            raise


    def _get_latest_payload_if_exists(self, object_id: str) -> dict[str, Any] | None:
        try:
            return self.store.get_payload(object_id)
        except StoreError as exc:
            if exc.code is ErrorCode.NOT_FOUND:
                return None
            raise

    def _ai_self_owner_from_metadata(self, metadata: Mapping[str, Any]) -> str | None:
        if self.subject_id != AI_SELF_SUBJECT_ID:
            return None
        raw_owner = metadata.get("ai_self_owner_id")
        if raw_owner is None:
            raw_owner = metadata.get("target_user_id")
        if raw_owner is None:
            return LEGACY_AI_SELF_OWNER_ID
        if not isinstance(raw_owner, str) or not _is_valid_utf8_text(raw_owner):
            raise ValueError("AI-Self owner id must be valid UTF-8 text")
        owner = raw_owner.strip()
        if not owner:
            raise ValueError("AI-Self owner id must not be blank")
        return owner

    def _source_object_id(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        external_revision: str,
        ai_self_owner_id: str | None = None,
    ) -> str:
        identity: tuple[object, ...] = (
            self.subject_id,
            spec.adapter_id,
            external_record_id,
            external_revision,
        )
        owner = ai_self_owner_id or LEGACY_AI_SELF_OWNER_ID
        if self.subject_id == AI_SELF_SUBJECT_ID and owner != LEGACY_AI_SELF_OWNER_ID:
            identity = (
                self.subject_id,
                owner,
                spec.adapter_id,
                external_record_id,
                external_revision,
            )
        return _stable_id("obs_src", *identity)

    def _assert_unique_active_external_identity(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        expected_object_id: str,
        ai_self_owner_id: str | None = None,
    ) -> None:
        active = []
        for payload in self.store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id=self.subject_id,
            metadata_equals={
                "adapter_id": spec.adapter_id,
                "external_record_id": external_record_id,
            },
        ):
            if str(payload.get("status") or "active").strip().lower() != "active":
                continue
            if self.subject_id == AI_SELF_SUBJECT_ID:
                candidate_owner = self._ai_self_owner_from_metadata(
                    payload.get("metadata") or {}
                )
                expected_owner = ai_self_owner_id or LEGACY_AI_SELF_OWNER_ID
                if candidate_owner != expected_owner:
                    continue
            active.append(payload)
        if len(active) != 1 or active[0].get("object_id") != expected_object_id:
            raise ValueError(
                "external source identity must have exactly one active current revision"
            )

    def _active_external_identity_payloads(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        ai_self_owner_id: str | None,
    ) -> tuple[dict[str, Any], ...]:
        active: list[dict[str, Any]] = []
        for payload in self.store.iter_latest_payloads(
            object_type=ObjectType.OBSERVATION,
            subject_id=self.subject_id,
            metadata_equals={
                "adapter_id": spec.adapter_id,
                "external_record_id": external_record_id,
            },
        ):
            if str(payload.get("status") or "active").strip().lower() != "active":
                continue
            if self.subject_id == AI_SELF_SUBJECT_ID:
                candidate_owner = self._ai_self_owner_from_metadata(
                    payload.get("metadata") or {}
                )
                if candidate_owner != (ai_self_owner_id or LEGACY_AI_SELF_OWNER_ID):
                    continue
            active.append(payload)
        return tuple(active)

    def _assert_no_active_external_identity(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        ai_self_owner_id: str | None,
    ) -> None:
        active = self._active_external_identity_payloads(
            spec,
            external_record_id=external_record_id,
            ai_self_owner_id=ai_self_owner_id,
        )
        if active:
            raise ValueError(
                "an active external revision already exists; set "
                "supersedes_external_revision to retire it atomically"
            )

    def _commit_source_lifecycle_change(
        self,
        spec: SourceAdapterSpec,
        source_payload: dict[str, Any],
        *,
        changed_at: datetime,
        transition: str,
        reason: str,
        replacement: Observation | None = None,
    ):
        """Atomically retire one exact source revision and invalidate its consumers."""
        source = Observation.model_validate(source_payload)
        if transition not in {"supersede", "withdraw"}:
            raise ValueError("unsupported source lifecycle transition")
        if source.status != "active":
            raise ValueError("only an active current source may be superseded or withdrawn")
        changed = as_utc(changed_at, "changed_at")
        if changed < as_utc(source.learned_at, "source.learned_at"):
            raise ValueError("source lifecycle change cannot predate the current source revision")
        cleaned_reason = reason.strip()
        if not cleaned_reason or not _is_valid_utf8_text(cleaned_reason):
            raise ValueError("source lifecycle reason must be non-blank valid UTF-8 text")

        source_ref = ObjectRef(object_id=source.object_id, revision=source.revision)
        replacement_ref = (
            ObjectRef(object_id=replacement.object_id, revision=replacement.revision)
            if replacement is not None
            else None
        )
        ai_self_owner_id = self._ai_self_owner_from_metadata(source.metadata)
        invalidation_subject_ids = (
            (self.subject_id, ai_self_owner_id)
            if ai_self_owner_id is not None
            else (self.subject_id,)
        )
        invalidation = plan_invalidation(
            self.store,
            changed_ref=source_ref,
            changed_at=changed,
            reason=f"source {transition}: {cleaned_reason}",
            subject_ids=invalidation_subject_ids,
            stale_dependency_type="stale_due_to_source_lifecycle",
            ai_self_owner_id=ai_self_owner_id,
        )

        lifecycle_event = {
            "action": "superseded" if transition == "supersede" else "withdrawn",
            "changed_at": changed.isoformat(),
            "reason": cleaned_reason,
        }
        if replacement_ref is not None:
            lifecycle_event["superseded_by_ref"] = replacement_ref.model_dump(mode="json")
        prior_lifecycle = source.metadata.get("source_lifecycle")
        prior_lifecycle = (
            dict(prior_lifecycle) if isinstance(prior_lifecycle, dict) else {}
        )
        lifecycle_history = list(prior_lifecycle.get("events") or [])
        prior_event = {
            key: value for key, value in prior_lifecycle.items() if key != "events"
        }
        if prior_event and prior_event not in lifecycle_history:
            lifecycle_history.append(prior_event)
        lifecycle_history.append(dict(lifecycle_event))
        current_lifecycle = dict(lifecycle_event)
        current_lifecycle["events"] = lifecycle_history
        retired = Observation.model_validate(
            {
                **source.model_dump(mode="python", round_trip=True),
                "revision": source.revision + 1,
                "status": "superseded" if transition == "supersede" else "retracted",
                "learned_at": changed,
                "recorded_at": changed,
                "metadata": {
                    **dict(source.metadata),
                    "source_lifecycle": current_lifecycle,
                },
            }
        )

        objects = []
        if replacement is not None:
            objects.append(replacement)
        objects.append(retired)
        objects.extend(invalidation.objects)
        operation_id = _stable_id(
            "op_reality_source_lifecycle",
            self.subject_id,
            source.object_id,
            source.revision,
            transition,
            replacement.object_id if replacement is not None else None,
            changed.isoformat(),
            cleaned_reason,
        )
        operation = OperationRequest(
            operation_id=operation_id,
            operation_name=f"ingest.reality.{transition}",
            arguments={
                "subject_id": self.subject_id,
                "ai_self_owner_id": ai_self_owner_id,
                "source_ref": source_ref.model_dump(mode="json"),
                "replacement_ref": (
                    replacement_ref.model_dump(mode="json")
                    if replacement_ref is not None
                    else None
                ),
                "reason": cleaned_reason,
            },
            expected_world_revision=self._expected_revision_for_retry(operation_id),
            reason=f"retire exact Reality source revision via {transition}",
            idempotency_key=f"reality-lifecycle:{operation_id}",
            source_class=spec.source_class,
        )
        replay = self.store.replay_exact_operation(operation)
        if replay is not None:
            if (
                not replay.idempotent_replay
                or len(replay.object_refs) != len(objects)
                or tuple(ref for ref, _revision in replay.object_refs)
                != tuple(obj.object_id for obj in objects)
            ):
                raise SourceIdentityConflict(
                    "exact source lifecycle retry did not replay its committed object set"
                )
            self._catch_up()
            return replay, invalidation

        result = self.store.commit(objects, operation)
        self._catch_up()
        if replacement is not None:
            self._notify_observation(replacement.object_id, replacement.revision)
        return result, invalidation

    def withdraw_record(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        external_revision: str,
        withdrawn_at: datetime,
        reason: str,
        ai_self_owner_id: str | None = None,
    ):
        """Withdraw an exact external source identity without deleting its history."""
        spec = self._validated_spec(spec)
        for name, value in (
            ("external_record_id", external_record_id),
            ("external_revision", external_revision),
            ("reason", reason),
        ):
            if not _is_valid_utf8_text(value) or not value.strip():
                raise ValueError(f"{name} must be non-blank valid UTF-8 text")
        if self.subject_id == AI_SELF_SUBJECT_ID:
            owner = ai_self_owner_id or LEGACY_AI_SELF_OWNER_ID
            if not isinstance(owner, str) or not _is_valid_utf8_text(owner) or not owner.strip():
                raise ValueError("AI-Self withdrawal requires a valid owner id")
            ai_self_owner_id = owner.strip()
        elif ai_self_owner_id is not None:
            raise ValueError("ai_self_owner_id is only valid for AI-Self sources")
        source_id = self._source_object_id(
            spec,
            external_record_id=external_record_id.strip(),
            external_revision=external_revision.strip(),
            ai_self_owner_id=ai_self_owner_id,
        )
        source_payload = self._get_latest_payload_if_exists(source_id)
        if source_payload is None:
            raise ValueError("withdrawal target does not exist for the exact external identity")
        source = Observation.model_validate(source_payload)
        if (
            source.subject_id != self.subject_id
            or source.metadata.get("adapter_id") != spec.adapter_id
            or source.metadata.get("external_record_id") != external_record_id.strip()
            or source.metadata.get("external_revision") != external_revision.strip()
            or (
                self.subject_id == AI_SELF_SUBJECT_ID
                and self._ai_self_owner_from_metadata(source.metadata) != ai_self_owner_id
            )
        ):
            raise ValueError("withdrawal target identity does not match the adapter request")
        if source.status == "retracted":
            lifecycle = source.metadata.get("source_lifecycle")
            changed = as_utc(withdrawn_at, "withdrawn_at")
            cleaned_reason = reason.strip()
            if (
                isinstance(lifecycle, dict)
                and lifecycle.get("action") == "withdrawn"
                and lifecycle.get("changed_at") == changed.isoformat()
                and lifecycle.get("reason") == cleaned_reason
            ):
                prior_revision = int(source.revision) - 1
                if prior_revision < 1:
                    raise SourceIdentityConflict(
                        "withdrawal replay has no pinned predecessor revision"
                    )
                source_ref = ObjectRef(
                    object_id=source.object_id,
                    revision=prior_revision,
                )
                operation_id = _stable_id(
                    "op_reality_source_lifecycle",
                    self.subject_id,
                    source.object_id,
                    prior_revision,
                    "withdraw",
                    None,
                    changed.isoformat(),
                    cleaned_reason,
                )
                operation = OperationRequest(
                    operation_id=operation_id,
                    operation_name="ingest.reality.withdraw",
                    arguments={
                        "subject_id": self.subject_id,
                        "ai_self_owner_id": self._ai_self_owner_from_metadata(
                            source.metadata
                        ),
                        "source_ref": source_ref.model_dump(mode="json"),
                        "replacement_ref": None,
                        "reason": cleaned_reason,
                    },
                    expected_world_revision=self._expected_revision_for_retry(
                        operation_id
                    ),
                    reason="retire exact Reality source revision via withdraw",
                    idempotency_key=f"reality-lifecycle:{operation_id}",
                    source_class=spec.source_class,
                )
                replay = self.store.replay_exact_operation(operation)
                if (
                    replay is None
                    or not replay.idempotent_replay
                    or (source.object_id, int(source.revision))
                    not in tuple(replay.object_refs)
                ):
                    raise SourceIdentityConflict(
                        "withdrawal history exists but exact lifecycle operation cannot be replayed"
                    )
                self._catch_up()
                return replay

        self._assert_unique_active_external_identity(
            spec,
            external_record_id=external_record_id.strip(),
            expected_object_id=source_id,
            ai_self_owner_id=ai_self_owner_id,
        )
        result, _invalidation = self._commit_source_lifecycle_change(
            spec,
            source_payload,
            changed_at=withdrawn_at,
            transition="withdraw",
            reason=reason,
        )
        return result

    def _expected_revision_for_retry(self, operation_id: str) -> int:
        expected = int(self.store.current_world_revision())
        try:
            previous = self.store.operation_record(operation_id)
        except StoreError as exc:
            if exc.code == ErrorCode.NOT_FOUND:
                return expected
            raise
        return int(previous["expected_world_revision"])

    @staticmethod
    def _locator(
        spec: SourceAdapterSpec,
        *,
        external_record_id: str,
        source_locator: str | None,
    ) -> str:
        if source_locator is not None and source_locator.strip():
            return source_locator.strip()
        return (
            f"adapter://{spec.adapter_id.strip()}/"
            f"{external_record_id.strip()}"
        )

    def _observation_from_record(
        self,
        spec: SourceAdapterSpec,
        record: RealityRecord,
    ) -> Observation:
        occurred_original = record.occurred_at.isoformat()
        occurred = as_utc(record.occurred_at, "occurred_at")
        occurred_end = (
            as_utc(record.occurred_end_at, "occurred_end_at")
            if record.occurred_end_at is not None
            else None
        )
        occurred_extent = (
            TemporalExtent(
                start=occurred,
                end=occurred_end,
                precision=TimePrecision.SECOND,
                timezone_name="UTC",
            )
            if occurred_end is not None
            else TemporalExtent.point(occurred)
        )
        learned = as_utc(
            record.received_at or datetime.now(timezone.utc),
            "received_at",
        )
        modality = (
            record.modality
            if record.modality is not None
            else spec.default_modality
        )
        locator = self._locator(
            spec,
            external_record_id=record.external_record_id,
            source_locator=record.source_locator,
        )
        adapter_identity = self._adapter_identity(spec)
        source_digest = _digest_payload(
            {
                "subject_id": self.subject_id,
                "adapter": adapter_identity,
                "external_record_id": record.external_record_id,
                "external_revision": record.external_revision,
                "supersedes_external_revision": record.supersedes_external_revision,
                "occurred_at": occurred.isoformat(),
                "occurred_end_at": (
                    occurred_end.isoformat() if occurred_end is not None else None
                ),
                "value": record.value,
                "modality": modality,
                "unit": record.unit,
                "data_quality": record.data_quality,
                "provenance": record.provenance,
                "source_locator": locator,
            }
        )
        ai_self_owner_id = self._ai_self_owner_from_metadata(record.provenance)
        object_id = self._source_object_id(
            spec,
            external_record_id=record.external_record_id,
            external_revision=record.external_revision,
            ai_self_owner_id=ai_self_owner_id,
        )
        metadata = {
            **dict(record.provenance),
            "dimension": spec.dimension,
            "adapter_id": spec.adapter_id,
            "source_schema_version": spec.schema_version,
            "source_class": spec.source_class.value,
            "external_record_id": record.external_record_id,
            "external_revision": record.external_revision,
            "supersedes_external_revision": record.supersedes_external_revision,
            "source_digest": source_digest,
            "occurred_at_original": occurred_original,
            "provenance": dict(record.provenance),
            "mechanical_ingest": True,
        }
        if ai_self_owner_id is not None:
            metadata["ai_self_owner_id"] = ai_self_owner_id
        if record.occurred_end_at is not None:
            metadata["occurred_end_at_original"] = record.occurred_end_at.isoformat()

        return Observation(
            object_id=object_id,
            subject_id=self.subject_id,
            occurred=occurred_extent,
            learned_at=learned,
            recorded_at=learned,
            created_by=f"reality_ingest:{spec.adapter_id}",
            source_kind=spec.source_kind,
            modality=modality,
            value=record.value,
            unit=record.unit,
            data_quality=dict(record.data_quality),
            raw_locator=locator,
            metadata=metadata,
        )

    def ingest_record(
        self,
        spec: SourceAdapterSpec,
        record: RealityRecord,
    ) -> IngestReceipt:
        spec = self._validated_spec(spec)
        record = self._validated_record(record)
        observation = self._observation_from_record(spec, record)

        # Exact retries are resolved before checking the predecessor: it is already
        # retired after the first atomic commit of the replacement.
        existing = self._get_payload_if_exists(observation.object_id)
        if existing is not None:
            existing_digest = (
                existing.get("metadata") or {}
            ).get("source_digest")
            if existing_digest != observation.metadata["source_digest"]:
                raise SourceIdentityConflict(
                    "source record identity conflict: same subject/adapter/external "
                    "id/revision arrived with different fact or adapter semantics"
                )
            superseded_ref = None
            if record.supersedes_external_revision is not None:
                lifecycle = (existing.get("metadata") or {}).get("source_lifecycle")
                raw_ref = lifecycle.get("supersedes_ref") if isinstance(lifecycle, dict) else None
                expected_id = self._source_object_id(
                    spec,
                    external_record_id=record.external_record_id,
                    external_revision=record.supersedes_external_revision,
                    ai_self_owner_id=observation.metadata.get("ai_self_owner_id"),
                )
                if not isinstance(raw_ref, dict) or raw_ref.get("object_id") != expected_id:
                    raise SourceIdentityConflict(
                        "exact retry does not match the committed supersession relation"
                    )
                superseded_ref = ObjectRef.model_validate(raw_ref)
            replayed_supersession = None
            replayed_record = None
            if superseded_ref is not None:
                replacement_payload = self._get_latest_payload_if_exists(
                    observation.object_id
                )
                if replacement_payload is None:
                    raise SourceIdentityConflict(
                        "supersession replay replacement disappeared before receipt recovery"
                    )
                replacement_observation = Observation.model_validate(
                    replacement_payload
                )
                lifecycle = replacement_observation.metadata.get("source_lifecycle")
                if (
                    replacement_observation.status != "active"
                    or not isinstance(lifecycle, dict)
                    or lifecycle.get("action") != "supersedes"
                    or lifecycle.get("supersedes_ref")
                    != superseded_ref.model_dump(mode="json")
                ):
                    raise SourceIdentityConflict(
                        "exact retry does not match the committed supersession lifecycle"
                    )
                predecessor_payload = self._get_latest_payload_if_exists(
                    superseded_ref.object_id
                )
                if predecessor_payload is None:
                    raise SourceIdentityConflict(
                        "supersession replay predecessor disappeared"
                    )
                predecessor = Observation.model_validate(predecessor_payload)
                if (
                    predecessor.status != "superseded"
                    or predecessor.revision != superseded_ref.revision + 1
                ):
                    raise SourceIdentityConflict(
                        "supersession replay predecessor revision is not current"
                    )
                changed_at = as_utc(
                    replacement_observation.learned_at, "replacement.learned_at"
                )
                reason = (
                    f"external revision {record.external_revision} replaces "
                    f"{record.supersedes_external_revision}"
                )
                operation_id = _stable_id(
                    "op_reality_source_lifecycle",
                    self.subject_id,
                    superseded_ref.object_id,
                    superseded_ref.revision,
                    "supersede",
                    replacement_observation.object_id,
                    changed_at.isoformat(),
                    reason,
                )
                operation = OperationRequest(
                    operation_id=operation_id,
                    operation_name="ingest.reality.supersede",
                    arguments={
                        "subject_id": self.subject_id,
                        "ai_self_owner_id": self._ai_self_owner_from_metadata(
                            predecessor.metadata
                        ),
                        "source_ref": superseded_ref.model_dump(mode="json"),
                        "replacement_ref": ObjectRef(
                            object_id=replacement_observation.object_id,
                            revision=replacement_observation.revision,
                        ).model_dump(mode="json"),
                        "reason": reason,
                    },
                    expected_world_revision=self._expected_revision_for_retry(
                        operation_id
                    ),
                    reason="retire exact Reality source revision via supersede",
                    idempotency_key=f"reality-lifecycle:{operation_id}",
                    source_class=spec.source_class,
                )
                replayed_supersession = self.store.replay_exact_operation(operation)
                if (
                    replayed_supersession is None
                    or not replayed_supersession.idempotent_replay
                    or tuple(ref for ref, _revision in replayed_supersession.object_refs)[:2]
                    != (
                        replacement_observation.object_id,
                        predecessor.object_id,
                    )
                ):
                    raise SourceIdentityConflict(
                        "supersession history exists but exact lifecycle operation cannot be replayed"
                    )
            else:
                operation_identity = [self.subject_id, spec.adapter_id, record.external_record_id, record.external_revision]
                if self.subject_id == AI_SELF_SUBJECT_ID:
                    operation_identity.append(observation.metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID)
                record_operation_id = _stable_id("op_reality_record", *operation_identity)
                record_operation = OperationRequest(
                    operation_id=record_operation_id,
                    operation_name="ingest.reality.record",
                    arguments={"subject_id": self.subject_id, "ai_self_owner_id": observation.metadata.get("ai_self_owner_id"), "adapter_id": spec.adapter_id, "external_record_id": record.external_record_id, "external_revision": record.external_revision, "dimension": spec.dimension, "source_class": spec.source_class.value, "schema_version": spec.schema_version},
                    expected_world_revision=self._expected_revision_for_retry(record_operation_id),
                    reason="persist canonical source fact without semantic interpretation",
                    idempotency_key=f"reality:{record_operation_id}", source_class=spec.source_class,
                )
                replayed_record = self.store.replay_exact_operation(record_operation)
                if replayed_record is None or not replayed_record.idempotent_replay or len(replayed_record.object_refs) != 1 or replayed_record.object_refs[0][0] != observation.object_id:
                    raise SourceIdentityConflict("existing Reality source has no matching exact durable operation receipt")
            self._catch_up()
            latest_existing = self._get_latest_payload_if_exists(observation.object_id)
            if latest_existing is not None and str(latest_existing.get("status") or "active") == "active":
                self._notify_observation(
                    observation.object_id,
                    int(latest_existing.get("revision") or 1),
                )
            return IngestReceipt(
                observation_id=observation.object_id,
                world_revision=(
                    replayed_supersession.world_revision
                    if replayed_supersession is not None
                    else replayed_record.world_revision
                ),
                reused_existing=True,
                operation_id=(replayed_supersession or replayed_record).operation_id,
                commit_result=_stable_commit_result(replayed_supersession or replayed_record),
                superseded_ref=superseded_ref,
            )

        if record.supersedes_external_revision is not None:
            predecessor_id = self._source_object_id(
                spec,
                external_record_id=record.external_record_id,
                external_revision=record.supersedes_external_revision,
                ai_self_owner_id=observation.metadata.get("ai_self_owner_id"),
            )
            predecessor = self._get_latest_payload_if_exists(predecessor_id)
            if predecessor is None:
                raise ValueError(
                    "supersedes_external_revision must identify an existing exact source"
                )
            predecessor_observation = Observation.model_validate(predecessor)
            predecessor_metadata = predecessor_observation.metadata
            if (
                predecessor_observation.subject_id != self.subject_id
                or predecessor_metadata.get("adapter_id") != spec.adapter_id
                or predecessor_metadata.get("external_record_id") != record.external_record_id
                or predecessor_metadata.get("external_revision") != record.supersedes_external_revision
            ):
                raise ValueError("superseded source identity does not match the replacement record")
            self._assert_unique_active_external_identity(
                spec,
                external_record_id=record.external_record_id,
                expected_object_id=predecessor_id,
                ai_self_owner_id=observation.metadata.get("ai_self_owner_id"),
            )
            if predecessor_observation.status != "active":
                raise ValueError("superseded source must be the current active external revision")
            if (
                self._ai_self_owner_from_metadata(predecessor_metadata)
                != self._ai_self_owner_from_metadata(observation.metadata)
            ):
                raise ValueError("source supersession cannot cross AI-Self owner boundaries")

            superseded_ref = ObjectRef(
                object_id=predecessor_observation.object_id,
                revision=predecessor_observation.revision,
            )
            observation = Observation.model_validate(
                {
                    **observation.model_dump(mode="python", round_trip=True),
                    "metadata": {
                        **dict(observation.metadata),
                        "source_lifecycle": {
                            "action": "supersedes",
                            "supersedes_ref": superseded_ref.model_dump(mode="json"),
                        },
                    },
                }
            )
            result, invalidation = self._commit_source_lifecycle_change(
                spec,
                predecessor,
                changed_at=observation.learned_at,
                transition="supersede",
                reason=(
                    f"external revision {record.external_revision} replaces "
                    f"{record.supersedes_external_revision}"
                ),
                replacement=observation,
            )
            return IngestReceipt(
                observation_id=observation.object_id,
                world_revision=result.world_revision,
                reused_existing=result.idempotent_replay,
                operation_id=result.operation_id,
                commit_result=_stable_commit_result(result),
                superseded_ref=superseded_ref,
                stale_refs=tuple(invalidation.stale_refs),
            )

        operation_identity = [
            self.subject_id,
            spec.adapter_id,
            record.external_record_id,
            record.external_revision,
        ]
        if self.subject_id == AI_SELF_SUBJECT_ID:
            operation_identity.append(
                observation.metadata.get("ai_self_owner_id") or LEGACY_AI_SELF_OWNER_ID
            )
        operation_id = _stable_id("op_reality_record", *operation_identity)
        operation = OperationRequest(
            operation_id=operation_id,
            operation_name="ingest.reality.record",
            arguments={
                "subject_id": self.subject_id,
                "ai_self_owner_id": observation.metadata.get("ai_self_owner_id"),
                "adapter_id": spec.adapter_id,
                "external_record_id": record.external_record_id,
                "external_revision": record.external_revision,
                "dimension": spec.dimension,
                "source_class": spec.source_class.value,
                "schema_version": spec.schema_version,
            },
            expected_world_revision=self._expected_revision_for_retry(operation_id),
            reason="persist canonical source fact without semantic interpretation",
            idempotency_key=f"reality:{operation_id}",
            source_class=spec.source_class,
        )

        # A lookup miss is not proof that this operation has never committed.
        # Check the durable idempotency record before treating the active external
        # identity as a competing first write.
        replay = self.store.replay_exact_operation(operation)
        if replay is not None:
            if (
                not replay.idempotent_replay
                or len(replay.object_refs) != 1
                or replay.object_refs[0][0] != observation.object_id
            ):
                raise SourceIdentityConflict(
                    "exact Reality retry did not replay its single expected Observation"
                )
            replay_revision = int(replay.object_refs[0][1])
            replayed_payload = self.store.get_payload(
                observation.object_id,
                revision=replay_revision,
            )
            replayed = Observation.model_validate(replayed_payload)
            replayed_metadata = replayed.metadata
            if (
                replayed.subject_id != self.subject_id
                or replayed_metadata.get("adapter_id") != spec.adapter_id
                or replayed_metadata.get("external_record_id") != record.external_record_id
                or replayed_metadata.get("external_revision") != record.external_revision
                or replayed_metadata.get("source_digest") != observation.metadata["source_digest"]
                or self._ai_self_owner_from_metadata(replayed_metadata)
                != self._ai_self_owner_from_metadata(observation.metadata)
            ):
                raise SourceIdentityConflict(
                    "durable exact retry does not match the submitted Reality source identity and digest"
                )
            self._catch_up()
            latest_replayed = self._get_latest_payload_if_exists(observation.object_id)
            if (
                latest_replayed is not None
                and str(latest_replayed.get("status") or "active") == "active"
            ):
                self._notify_observation(observation.object_id, replay_revision)
            return IngestReceipt(
                observation_id=observation.object_id,
                world_revision=replay.world_revision,
                reused_existing=True,
                operation_id=replay.operation_id,
                commit_result=_stable_commit_result(replay),
            )

        self._assert_no_active_external_identity(
            spec,
            external_record_id=record.external_record_id,
            ai_self_owner_id=observation.metadata.get("ai_self_owner_id"),
        )
        result = self.store.commit([observation], operation)
        self._catch_up()
        self._notify_observation(observation.object_id, 1)
        return IngestReceipt(
            observation_id=observation.object_id,
            world_revision=result.world_revision,
            reused_existing=result.idempotent_replay,
            operation_id=result.operation_id,
            commit_result=_stable_commit_result(result),
        )

    def ingest_mapping(
        self,
        spec: SourceAdapterSpec,
        payload: Mapping[str, Any],
        *,
        failure_time: datetime | None = None,
    ) -> IngestReceipt | IngestFailureReceipt:
        reject_credential_material_in_value(payload)
        try:
            record = RealityRecord.model_validate(dict(payload))
        except ValidationError as exc:
            # Only failures while parsing the untrusted adapter payload become
            # mechanical ingest-failure Observations. Once a validated record is
            # handed to ingest_record(), storage commit, index catch-up, and
            # post-ingest listener errors must propagate as operational failures;
            # they must never be misreported as malformed source data.
            errors = [
                {
                    "location": ".".join(str(x) for x in error.get("loc", ())),
                    "type": str(error.get("type") or "validation_error"),
                }
                for error in exc.errors(include_input=False)
            ]
            # Keep distinct malformed payloads auditable without persisting any
            # rejected field values. The same field locations/types can arise
            # from different invalid inputs, so include a one-way identity digest.
            identity_digest = _failure_identity_digest(payload)
            errors.append({
                "location": "$input",
                "type": f"sha256:{identity_digest}",
            })
            raw_external_id = payload.get("external_record_id")
            external_id = (
                raw_external_id.strip()
                if _is_valid_utf8_text(raw_external_id) and raw_external_id.strip()
                else _stable_id(
                    "unknown",
                    spec.adapter_id,
                    identity_digest,
                )
            )
            raw_external_revision = payload.get("external_revision", "1")
            external_revision = (
                raw_external_revision.strip()
                if _is_valid_utf8_text(raw_external_revision)
                and raw_external_revision.strip()
                else "<invalid>"
            )
            return self.record_failure(
                spec,
                external_record_id=external_id,
                external_revision=external_revision,
                occurred_at=failure_time or datetime.now(timezone.utc),
                source_locator=(
                    payload.get("source_locator")
                    if _is_valid_utf8_text(payload.get("source_locator"))
                    else None
                ),
                error_type=type(exc).__name__,
                field_errors=errors,
            )

        # Deliberately outside the validation handler: SourceIdentityConflict,
        # storage failures, optimistic-concurrency errors, index failures and
        # listener failures are not invalid input records.
        return self.ingest_record(spec, record)
    def record_failure(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str | None,
        occurred_at: datetime,
        source_locator: str | None,
        error_type: str,
        external_revision: str = "1",
        field_errors: Sequence[Mapping[str, str]] = (),
        failure_content_digest: str | None = None,
    ) -> IngestFailureReceipt:
        reject_credential_material_in_value(
            (external_record_id, external_revision, source_locator, error_type, field_errors)
        )
        spec = self._validated_spec(spec)
        occurred = as_utc(occurred_at, "occurred_at")
        normalized_external_id = (
            external_record_id.strip()
            if _is_valid_utf8_text(external_record_id) and external_record_id.strip()
            else None
        )
        revision_text = str(external_revision).strip()
        if normalized_external_id is not None and not revision_text:
            raise ValueError("external_revision must not be blank")
        normalized_revision = revision_text if normalized_external_id is not None else None
        if normalized_external_id is None:
            if not _is_valid_utf8_text(source_locator) or not source_locator.strip():
                raise ValueError(
                    "source_locator is required for fallback ingest failure identity"
                )
            locator = source_locator.strip()
        else:
            locator = self._locator(
                spec,
                external_record_id=normalized_external_id,
                source_locator=source_locator,
            )
        adapter_identity = self._adapter_identity(spec)
        normalized_errors = tuple(
            (str(item.get("location", "")), str(item.get("type", "")))
            for item in field_errors
        )
        failure_digest_payload = {
            "subject_id": self.subject_id,
            "adapter": adapter_identity,
            "external_record_id": normalized_external_id,
            "external_revision": normalized_revision,
            "source_locator": locator,
            "error_type": error_type,
            "field_errors": normalized_errors,
        }
        if failure_content_digest is not None:
            failure_digest_payload["content_digest"] = failure_content_digest
        failure_digest = _digest_payload(failure_digest_payload)
        if normalized_external_id is None:
            audit_id = _stable_id(
                "obs_ingest_failure",
                self.subject_id,
                adapter_identity,
                "source_locator",
                locator,
            )
        else:
            audit_id = _stable_id(
                "obs_ingest_failure",
                self.subject_id,
                adapter_identity,
                normalized_external_id,
                normalized_revision,
                locator,
                error_type,
                normalized_errors,
            )
        existing = self._get_payload_if_exists(audit_id)
        if existing is not None:
            existing_digest = (
                existing.get("metadata") or {}
            ).get("failure_digest")
            if existing_digest != failure_digest:
                raise ValueError(
                    "ingest failure identity conflict: same audit identity "
                    "arrived with different adapter/source semantics"
                )
            self._catch_up()
            return IngestFailureReceipt(
                audit_observation_id=audit_id,
                world_revision=int(self.store.current_world_revision()),
                error_type=error_type,
            )

        audit = Observation(
            object_id=audit_id,
            subject_id=self.subject_id,
            occurred=TemporalExtent.point(occurred),
            learned_at=occurred,
            recorded_at=occurred,
            created_by=f"reality_ingest:{spec.adapter_id}:failure",
            source_kind="ingest_audit",
            modality="adapter_failure",
            value={
                "adapter_id": spec.adapter_id,
                "source_kind": spec.source_kind,
                "external_record_id": normalized_external_id,
                "external_revision": normalized_revision,
                "error_type": error_type,
                "field_errors": [
                    {"location": location, "type": error_kind}
                    for location, error_kind in normalized_errors
                ],
            },
            raw_locator=locator,
            metadata={
                "dimension": AUDIT_DIMENSION,
                "adapter_id": spec.adapter_id,
                "source_dimension": spec.dimension,
                "source_class": spec.source_class.value,
                "source_schema_version": spec.schema_version,
                "failure_digest": failure_digest,
                "mechanical_ingest_failure": True,
            },
        )
        operation_id = _stable_id("op_reality_failure", audit_id)
        result = self.store.commit(
            [audit],
            OperationRequest(
                operation_id=operation_id,
                operation_name="ingest.reality.failure",
                arguments={
                    "adapter_id": spec.adapter_id,
                    "external_record_id": normalized_external_id,
                    "external_revision": normalized_revision,
                    "error_type": error_type,
                },
                expected_world_revision=self._expected_revision_for_retry(operation_id),
                reason="audit source-adapter record that could not enter the fact world",
                idempotency_key=f"reality-failure:{audit_id}",
                source_class=spec.source_class,
            ),
        )
        self._catch_up()
        return IngestFailureReceipt(
            audit_observation_id=audit_id,
            world_revision=result.world_revision,
            error_type=error_type,
        )

    @staticmethod
    def _validation_failure_fields(
        error: Exception,
        *,
        fallback_location: str,
    ) -> tuple[dict[str, str], ...]:
        if isinstance(error, ValidationError):
            return tuple(
                {
                    "location": ".".join(str(part) for part in item.get("loc", ())),
                    "type": str(item.get("type") or "validation_error"),
                }
                for item in error.errors(include_input=False)
            )
        # These messages are emitted by this adapter's own mechanical checks,
        # not copied from source values. Preserve a useful field-level audit
        # location without persisting malformed content.
        safe_locations = {
            "samples must not be empty": f"{fallback_location}.samples",
            "duplicate external_record_id inside numeric batch": (
                f"{fallback_location}.samples.external_record_id"
            ),
            "series_id must not be blank": f"{fallback_location}.series_id",
            "unit must not be blank": f"{fallback_location}.unit",
            "numeric stream compression requires SENSOR source_class": (
                f"{fallback_location}.source_class"
            ),
            "external_record_id must not be blank": (
                f"{fallback_location}.external_record_id"
            ),
        }
        safe_message = str(error)
        return ({
            "location": safe_locations.get(safe_message, fallback_location),
            # These are allow-listed messages emitted by internal mechanical
            # validators, never source-provided sample values.
            "type": (
                safe_message
                if safe_message in safe_locations
                else type(error).__name__
            ),
        },)

    def _audit_typed_ingest_failure(
        self,
        spec: SourceAdapterSpec,
        *,
        external_record_id: str | None,
        external_revision: str,
        source_locator: str | None,
        failure_time: datetime,
        error: Exception,
        fallback_location: str,
        identity_digest: str | None = None,
        failure_content_digest: str | None = None,
    ) -> IngestFailureReceipt:
        """Persist a rejected typed-adapter input without creating a fact Observation."""
        field_errors = list(self._validation_failure_fields(
            error,
            fallback_location=fallback_location,
        ))
        if identity_digest is not None:
            field_errors.append({
                "location": "$input",
                "type": f"sha256:{identity_digest}",
            })
        return self.record_failure(
            spec,
            external_record_id=external_record_id,
            external_revision=external_revision,
            occurred_at=failure_time,
            source_locator=source_locator,
            error_type=type(error).__name__,
            field_errors=field_errors,
            failure_content_digest=failure_content_digest,
        )

    def ingest_media_descriptor(
        self,
        spec: SourceAdapterSpec,
        record: MediaDescriptorRecord | Mapping[str, Any],
    ) -> IngestReceipt | IngestFailureReceipt:
        spec = self._validated_spec(spec)
        raw_record = (
            record.model_dump(mode="python", round_trip=True)
            if isinstance(record, MediaDescriptorRecord)
            else record
        )
        try:
            record = self._validated_media_record(raw_record)
        except (ValidationError, TypeError, ValueError) as exc:
            raw_id = (
                raw_record.get("external_record_id")
                if isinstance(raw_record, Mapping)
                else None
            )
            external_id = (
                raw_id.strip()
                if _is_valid_utf8_text(raw_id) and raw_id.strip()
                else None
            )
            failure_digest_input = (
                dict(raw_record) if isinstance(raw_record, Mapping) else {}
            )
            if external_id is None:
                failure_digest_input.pop("external_revision", None)
            failure_content_digest = _failure_identity_digest(failure_digest_input)
            raw_revision = (
                raw_record.get("external_revision", "1")
                if isinstance(raw_record, Mapping)
                else "1"
            )
            external_revision = (
                raw_revision.strip()
                if _is_valid_utf8_text(raw_revision) and raw_revision.strip()
                else "<invalid>"
            )
            raw_locator = (
                raw_record.get("source_locator")
                if isinstance(raw_record, Mapping)
                else None
            )
            source_locator = (
                raw_locator.strip()
                if _is_valid_utf8_text(raw_locator) and raw_locator.strip()
                else None
            )
            raw_received_at = (
                raw_record.get("received_at")
                if isinstance(raw_record, Mapping)
                else None
            )
            try:
                failure_at = (
                    as_utc(raw_received_at, "received_at")
                    if isinstance(raw_received_at, datetime)
                    else datetime.now(timezone.utc)
                )
            except (TypeError, ValueError):
                failure_at = datetime.now(timezone.utc)
            return self._audit_typed_ingest_failure(
                spec,
                external_record_id=external_id,
                external_revision=external_revision,
                source_locator=source_locator,
                failure_time=failure_at,
                error=exc,
                fallback_location="media_descriptor",
                failure_content_digest=failure_content_digest,
            )
        value = record.descriptor.strip()
        if record.object_facts:
            value = value + "\n" + "\n".join(
                f"OBJECT: {item.strip()}" for item in record.object_facts
            )
        return self.ingest_record(
            spec,
            RealityRecord(
                external_record_id=record.external_record_id,
                occurred_at=record.occurred_at,
                occurred_end_at=record.occurred_end_at,
                received_at=record.received_at,
                external_revision=record.external_revision,
                value=value,
                modality=record.descriptor_kind.strip(),
                source_locator=record.source_locator,
                data_quality=record.data_quality,
                provenance={
                    **record.provenance,
                    "media_descriptor": True,
                    "raw_media_retained": False,
                    "object_facts_count": len(record.object_facts),
                },
            ),
        )

    def ingest_numeric_series(
        self,
        spec: SourceAdapterSpec,
        *,
        series_id: str,
        samples: Sequence[NumericSample | Mapping[str, Any]],
        policy: MechanicalSeriesPolicy | Mapping[str, Any],
        unit: str | None = None,
        received_at: datetime | None = None,
    ) -> MechanicalSeriesReceipt | IngestFailureReceipt:
        """Validate a numeric batch and durably audit rejected input before compression."""
        reject_credential_material_in_value((series_id, unit, samples, policy))
        spec = self._validated_spec(spec)
        safe_samples = (
            list(samples)
            if isinstance(samples, Sequence)
            and not isinstance(samples, (str, bytes, bytearray))
            else {"input_type": type(samples).__name__}
        )
        try:
            if not isinstance(samples, Sequence) or isinstance(samples, (str, bytes, bytearray)):
                raise ValueError("samples must be a sequence of numeric records")
            validated_policy = self._validated_policy(policy)
            validated_samples = tuple(
                self._validated_sample(sample) for sample in samples
            )
            if spec.source_class is not SourceClass.SENSOR:
                raise ValueError(
                    "numeric stream compression requires SENSOR source_class"
                )
            if not isinstance(series_id, str) or not series_id.strip():
                raise ValueError("series_id must not be blank")
            canonical_series_id = series_id.strip()
            if unit is not None:
                if not isinstance(unit, str) or not unit.strip():
                    raise ValueError("unit must not be blank")
                unit = unit.strip()
            if not validated_samples:
                raise ValueError("samples must not be empty")
            ordered = sorted(
                validated_samples,
                key=lambda item: (
                    as_utc(item.occurred_at, "occurred_at"),
                    item.external_record_id,
                ),
            )
            seen_ids: set[str] = set()
            for sample in ordered:
                if sample.external_record_id in seen_ids:
                    raise ValueError(
                        "duplicate external_record_id inside numeric batch"
                    )
                seen_ids.add(sample.external_record_id)
        except (ValidationError, ValueError, TypeError) as exc:
            identity_digest = _failure_identity_digest({
                "samples": safe_samples,
                "policy": policy,
                "unit": unit,
                "series_id": series_id,
                "error": str(exc),
            })
            raw_series_id = (
                series_id.strip()
                if isinstance(series_id, str) and series_id.strip()
                else _stable_id(
                    "invalid_numeric_series",
                    spec.adapter_id,
                    identity_digest,
                )
            )
            raw_locator = None
            if isinstance(safe_samples, list):
                for item in safe_samples:
                    candidate = (
                        item.get("source_locator")
                        if isinstance(item, Mapping)
                        else getattr(item, "source_locator", None)
                    )
                    if isinstance(candidate, str) and candidate.strip():
                        raw_locator = candidate.strip()
                        break
            try:
                failure_at = (
                    as_utc(received_at, "received_at")
                    if isinstance(received_at, datetime)
                    else datetime.now(timezone.utc)
                )
            except (TypeError, ValueError):
                failure_at = datetime.now(timezone.utc)
            return self._audit_typed_ingest_failure(
                spec,
                external_record_id=raw_series_id,
                external_revision="1",
                source_locator=raw_locator,
                failure_time=failure_at,
                error=exc,
                fallback_location="numeric_series",
                identity_digest=identity_digest,
            )

        return self._ingest_numeric_series_validated(
            spec,
            series_id=canonical_series_id,
            samples=validated_samples,
            policy=validated_policy,
            unit=unit,
            received_at=received_at,
        )

    def _ingest_numeric_series_validated(
        self,
        spec: SourceAdapterSpec,
        *,
        series_id: str,
        samples: Sequence[NumericSample],
        policy: MechanicalSeriesPolicy,
        unit: str | None = None,
        received_at: datetime | None = None,
    ) -> MechanicalSeriesReceipt:
        """Compress one immutable numeric batch identified by series_id.

        Exact retries may reuse the same series_id. If source samples, policy,
        unit, adapter semantics, or source locators change, callers must use a
        new series_id; reusing the old identity fails closed.
        """
        spec = self._validated_spec(spec)
        policy = self._validated_policy(policy)
        samples = tuple(self._validated_sample(sample) for sample in samples)
        if spec.source_class is not SourceClass.SENSOR:
            raise ValueError("numeric stream compression requires SENSOR source_class")
        if not isinstance(series_id, str) or not series_id.strip():
            raise ValueError("series_id must not be blank")
        series_id = series_id.strip()
        if unit is not None:
            if not isinstance(unit, str) or not unit.strip():
                raise ValueError("unit must not be blank")
            unit = unit.strip()
        if not samples:
            raise ValueError("samples must not be empty")

        ordered = sorted(
            samples,
            key=lambda item: (
                as_utc(item.occurred_at, "occurred_at"),
                item.external_record_id,
            ),
        )
        seen_ids: set[str] = set()
        for sample in ordered:
            if sample.external_record_id in seen_ids:
                raise ValueError("duplicate external_record_id inside numeric batch")
            seen_ids.add(sample.external_record_id)

        segments: list[list[NumericSample]] = []
        current: list[NumericSample] = []
        running_sum = 0.0
        changes: list[tuple[NumericSample, NumericSample]] = []
        previous: NumericSample | None = None

        for sample in ordered:
            at = as_utc(sample.occurred_at, "occurred_at")
            if previous is not None:
                prev_at = as_utc(previous.occurred_at, "occurred_at")
                gap = (at - prev_at).total_seconds()
                # A large observation gap means we did not observe the transition.
                # Preserve two segments, but do not fabricate a point-in-time
                # numeric_change across an unobserved interval.
                if (
                    gap <= policy.max_gap_seconds
                    and abs(sample.value - previous.value) >= policy.change_threshold
                ):
                    changes.append((previous, sample))
            else:
                gap = 0.0

            if not current:
                current = [sample]
                running_sum = float(sample.value)
            else:
                mean = running_sum / len(current)
                if (
                    gap <= policy.max_gap_seconds
                    and abs(sample.value - mean) <= policy.tolerance
                ):
                    current.append(sample)
                    running_sum += float(sample.value)
                else:
                    segments.append(current)
                    current = [sample]
                    running_sum = float(sample.value)
            previous = sample
        if current:
            segments.append(current)

        observations: list[Observation] = []
        segment_ids: list[str] = []
        change_ids: list[str] = []
        learned = as_utc(
            received_at or datetime.now(timezone.utc),
            "received_at",
        )
        policy_payload = policy.model_dump(mode="json")
        adapter_identity = self._adapter_identity(spec)

        def sample_identity(item: NumericSample) -> dict[str, Any]:
            return {
                "external_record_id": item.external_record_id,
                "occurred_at": as_utc(
                    item.occurred_at,
                    "occurred_at",
                ).isoformat(),
                "value": float(item.value),
                "source_locator": item.source_locator,
            }

        for index, segment in enumerate(segments):
            start = as_utc(segment[0].occurred_at, "occurred_at")
            end = as_utc(segment[-1].occurred_at, "occurred_at")
            values = [float(item.value) for item in segment]
            record_ids = [item.external_record_id for item in segment]
            object_id = _stable_id(
                "obs_num_segment",
                self.subject_id,
                spec.adapter_id,
                series_id,
                tuple(record_ids),
            )
            segment_digest = _digest_payload(
                {
                    "kind": "numeric_segment",
                    "subject_id": self.subject_id,
                    "adapter": adapter_identity,
                    "series_id": series_id,
                    "unit": unit,
                    "policy": policy_payload,
                    "samples": [sample_identity(item) for item in segment],
                }
            )
            segment_ids.append(object_id)
            observations.append(
                Observation(
                    object_id=object_id,
                    subject_id=self.subject_id,
                    occurred=TemporalExtent(
                        start=start,
                        end=end,
                        precision=TimePrecision.SECOND,
                        timezone_name="UTC",
                    ),
                    learned_at=learned,
                    recorded_at=learned,
                    created_by=f"reality_ingest:{spec.adapter_id}:numeric",
                    source_kind=spec.source_kind,
                    modality="numeric_segment",
                    value={
                        "mean": sum(values) / len(values),
                        "min": min(values),
                        "max": max(values),
                        "sample_count": len(values),
                    },
                    unit=unit,
                    data_quality={
                        "compression": "mechanical_tolerance_segment",
                        "policy": policy_payload,
                    },
                    raw_locator=(
                        f"adapter://{spec.adapter_id}/series/{series_id}/"
                        f"segment/{index}"
                    ),
                    metadata={
                        "dimension": spec.dimension,
                        "adapter_id": spec.adapter_id,
                        "source_class": spec.source_class.value,
                        "series_id": series_id,
                        "source_digest": segment_digest,
                        "mechanical_ingest": True,
                        "mechanical_compression": True,
                        "source_record_range": {
                            "first": record_ids[0],
                            "last": record_ids[-1],
                            "count": len(record_ids),
                        },
                        "source_record_ids_digest": _digest_payload(record_ids),
                        "source_locator_range": {
                            "first": segment[0].source_locator,
                            "last": segment[-1].source_locator,
                        },
                        "raw_sample_values_retained": False,
                    },
                )
            )

        for before, after in changes:
            at = as_utc(after.occurred_at, "occurred_at")
            object_id = _stable_id(
                "obs_num_change",
                self.subject_id,
                spec.adapter_id,
                series_id,
                before.external_record_id,
                after.external_record_id,
            )
            change_digest = _digest_payload(
                {
                    "kind": "numeric_change",
                    "subject_id": self.subject_id,
                    "adapter": adapter_identity,
                    "series_id": series_id,
                    "unit": unit,
                    "policy": policy_payload,
                    "before": sample_identity(before),
                    "after": sample_identity(after),
                }
            )
            change_ids.append(object_id)
            observations.append(
                Observation(
                    object_id=object_id,
                    subject_id=self.subject_id,
                    occurred=TemporalExtent.point(at),
                    learned_at=learned,
                    recorded_at=learned,
                    created_by=f"reality_ingest:{spec.adapter_id}:numeric",
                    source_kind=spec.source_kind,
                    modality="numeric_change",
                    value={
                        "previous": float(before.value),
                        "current": float(after.value),
                        "delta": float(after.value - before.value),
                        "absolute_delta": float(abs(after.value - before.value)),
                    },
                    unit=unit,
                    data_quality={
                        "change_threshold": float(policy.change_threshold),
                        "policy": policy_payload,
                    },
                    raw_locator=(
                        after.source_locator
                        or f"adapter://{spec.adapter_id}/series/{series_id}/"
                        f"{after.external_record_id}"
                    ),
                    metadata={
                        "dimension": spec.dimension,
                        "adapter_id": spec.adapter_id,
                        "source_class": spec.source_class.value,
                        "series_id": series_id,
                        "source_digest": change_digest,
                        "mechanical_ingest": True,
                        "mechanical_threshold_event": True,
                        "source_record_ids": [
                            before.external_record_id,
                            after.external_record_id,
                        ],
                        "source_locators": [
                            locator
                            for locator in (
                                before.source_locator,
                                after.source_locator,
                            )
                            if locator is not None
                        ],
                    },
                )
            )

        new_objects: list[Observation] = []
        reused = 0
        for observation in observations:
            existing = self._get_payload_if_exists(observation.object_id)
            if existing is None:
                new_objects.append(observation)
                continue
            existing_digest = (existing.get("metadata") or {}).get("source_digest")
            expected_digest = observation.metadata.get("source_digest")
            if existing_digest != expected_digest:
                raise ValueError(
                    "numeric series identity conflict: same subject/adapter/series "
                    "source identity arrived with different samples, policy, unit, "
                    "locator, or adapter semantics"
                )
            reused += 1

        world_revision = int(self.store.current_world_revision())
        batch_digest = _digest_payload(
            {
                "subject_id": self.subject_id,
                "adapter": adapter_identity,
                "series_id": series_id,
                "unit": unit,
                "policy": policy_payload,
                "samples": [sample_identity(item) for item in ordered],
            }
        )
        operation_id = _stable_id(
            "op_numeric_series",
            self.subject_id,
            spec.adapter_id,
            series_id,
        )
        operation = OperationRequest(
            operation_id=operation_id,
            operation_name="ingest.reality.numeric_series",
            arguments={
                "subject_id": self.subject_id,
                "adapter_id": spec.adapter_id,
                "series_id": series_id,
                "batch_digest": batch_digest,
                "input_sample_count": len(ordered),
                "segment_count": len(segment_ids),
                "change_count": len(change_ids),
            },
            expected_world_revision=self._expected_revision_for_retry(
                operation_id
            ),
            reason=(
                "mechanically compress numeric source stream without "
                "semantic interpretation"
            ),
            idempotency_key=f"numeric-series:{operation_id}",
            source_class=spec.source_class,
        )
        replay = self.store.replay_exact_operation(operation)
        if replay is not None:
            # Restore the original durable operation receipt even when every
            # deterministic output object already exists after SQLite restart.
            world_revision = replay.world_revision
        elif new_objects:
            result = self.store.commit(new_objects, operation)
            world_revision = result.world_revision

        self._catch_up()
        for observation in new_objects:
            self._notify_observation(observation.object_id, 1)
        return MechanicalSeriesReceipt(
            series_id=series_id,
            segment_observation_ids=tuple(segment_ids),
            change_observation_ids=tuple(change_ids),
            input_sample_count=len(ordered),
            world_revision=world_revision,
            reused_existing_count=reused,
        )

