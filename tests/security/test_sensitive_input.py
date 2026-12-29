from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

import pytest

from aios_core.ingest.conversation import ConversationIngestor
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.time import TemporalExtent
from aios_core.ingest.reality import (
    MediaDescriptorRecord,
    NumericSample,
    RealityIngestService,
    RealityRecord,
    SourceAdapterSpec,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.security.sensitive_input import (
    SensitiveInputBlocked,
    contains_credential_material,
    reject_credential_material,
    reject_credential_material_in_value,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
PEM_BLOCK_MARKER = "-" * 5 + "BEGIN " + "PRIVATE KEY" + "-" * 5


@pytest.mark.parametrize(
    "text",
    [
        "my password is synthetic-password-0042",
        "密码是synthetic-password-0042",
        "API key: sk-synthetic0123456789abcdef",
        "NVIDIA_API_KEY=nvapi-synthetic0123456789abcdef",
        "AIOS_DB_PASSWORD=synthetic-db-password-0042",
        "Authorization: Bearer synthetic-token-value-0042",
        "Cookie: session=synthetic-session-id-0042",
        "Set-Cookie: session=synthetic-session-id-0042; HttpOnly; Secure",
        PEM_BLOCK_MARKER,
        "-----" + "BEGIN " + "DSA PRIVATE KEY" + "-----",
        "-----" + "BEGIN " + "ENCRYPTED PRIVATE KEY" + "-----",
        "-----" + "BEGIN " + "OPENSSH PRIVATE KEY" + "-----",
        "-----" + "BEGIN " + "PRIVATE KEY" + "-----",
        "ghp_synthetic012345678901234567890123456789",
        "eyJsyntheticHeader.eyJsyntheticPayload.syntheticSignature",
        "https://synthetic-user:synthetic-password-0042@example.invalid/private",
    ],
)

def test_high_confidence_credential_material_is_detected(text):
    assert contains_credential_material(text)
    with pytest.raises(SensitiveInputBlocked):
        reject_credential_material(text)


@pytest.mark.parametrize(
    "text",
    [
        "Can you recommend a password manager?",
        "I forgot my password and need to reset it.",
        "My secret ingredient is cinnamon.",
        "How should I rotate an API key safely?",
        "The browser cookie policy is SameSite=Lax.",
        "请教我如何设置密码管理器。",
        "https://example.invalid:8443/health",
        "https://example.invalid:8443/health",
    ],
)

def test_ordinary_security_discussion_is_not_blocked(text):
    assert not contains_credential_material(text)
    reject_credential_material(text)


def test_conversation_ingestor_rejects_credentials_before_world_commit(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ingestor = ConversationIngestor(store)
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        ingestor.commit_user_input(
            session_id="credential-session",
            turn_index=1,
            user_text="password: synthetic-password-0042",
            occurred_at=NOW,
        )

    assert store.current_world_revision() == before


def test_assistant_credential_echo_is_not_persisted(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ingestor = ConversationIngestor(store)
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        ingestor.commit_assistant_output(
            session_id="credential-session",
            turn_index=1,
            assistant_text="Your password is synthetic-password-0042",
            occurred_at=NOW,
        )

    assert store.current_world_revision() == before


def test_runtime_blocks_credentials_before_turn_claim_or_model_dispatch(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    index = WorldSearchIndex(tmp_path / "index.sqlite", store=store)
    index.rebuild()
    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot.user_input)
        return ModelDirective(response="must not run")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="synthetic-user",
    )
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        runtime.run_turn(
            session_id="credential-session",
            turn_index=1,
            user_input="我的密码是synthetic-password-0042",
            occurred_at=NOW,
        )

    assert model_calls == []
    assert store.current_world_revision() == before
    status = runtime.turn_executions.inspect(
        subject_id="synthetic-user",
        session_id="credential-session",
        turn_index=1,
        user_input="我的密码是synthetic-password-0042",
        occurred_at=NOW.isoformat(),
        assistant_id=runtime.ingestor._turn_identity("credential-session", 1)[2],
    )
    assert status.state == "not_started"


@pytest.mark.parametrize(
    ("context_kwargs", "synthetic_value"),
    [
        pytest.param(
            {"ai_identity": {"nested": {"api_key": "synthetic-api-key-value-0042"}}},
            "synthetic-api-key-value-0042",
            id="nested-ai-identity",
        ),
        pytest.param(
            {"task_context": {"nested": {"message": "password: synthetic-password-0042"}}},
            "synthetic-password-0042",
            id="nested-task-context",
        ),
        pytest.param(
            {"current_topic": "password: synthetic-password-0042"},
            "synthetic-password-0042",
            id="explicit-current-topic",
        ),
    ],
)
def test_runtime_blocks_credentials_in_caller_context_before_turn_claim_or_model_dispatch(
    tmp_path,
    context_kwargs,
    synthetic_value,
):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    index = WorldSearchIndex(tmp_path / "index.sqlite", store=store)
    index.rebuild()
    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot.user_input)
        return ModelDirective(response="must not run")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="synthetic-user",
    )
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked) as captured:
        runtime.run_turn(
            session_id="structured-credential-session",
            turn_index=1,
            user_input="ordinary synthetic user input",
            occurred_at=NOW,
            **context_kwargs,
        )

    assert synthetic_value not in str(captured.value)
    assert model_calls == []
    assert store.current_world_revision() == before
    status = runtime.turn_executions.inspect(
        subject_id="synthetic-user",
        session_id="structured-credential-session",
        turn_index=1,
        user_input="ordinary synthetic user input",
        occurred_at=NOW.isoformat(),
        assistant_id=runtime.ingestor._turn_identity(
            "structured-credential-session",
            1,
        )[2],
    )
    assert status.state == "not_started"


def test_runtime_allows_ordinary_caller_context_through_inference(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    index = WorldSearchIndex(tmp_path / "index.sqlite", store=store)
    index.rebuild()
    model_calls = []

    def model(snapshot):
        model_calls.append(snapshot)
        return ModelDirective(response="synthetic context accepted")

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=model,
        subject_id="synthetic-user",
    )
    result = runtime.run_turn(
        session_id="ordinary-context-session",
        turn_index=1,
        user_input="ordinary synthetic user input",
        current_topic="ordinary synthetic topic",
        ai_identity={
            "display_name": "Synthetic Assistant",
            "credential_state": "not_configured",
        },
        task_context={
            "project": "AIOS",
            "retry_count": 1,
            "safe_note": "ordinary synthetic context",
        },
        occurred_at=NOW,
    )

    assert len(model_calls) == 1
    assert result.runtime.termination_reason == "responded"
    assert result.runtime.response == "synthetic context accepted"


def test_atomic_conversation_commit_rejects_credentials_in_either_message(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ingestor = ConversationIngestor(store)
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        ingestor.commit_turn(
            session_id="credential-session",
            turn_index=1,
            user_text="普通聊天内容",
            assistant_text="Your password is synthetic-password-0042",
            occurred_at=NOW,
        )

    assert store.current_world_revision() == before


def test_proactive_assistant_delivery_rejects_credential_echo_before_commit(tmp_path):
    from aios_core.contracts.refs import ObjectRef

    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    ingestor = ConversationIngestor(store)
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        ingestor.commit_assistant_delivery(
            assistant_text="Your password is synthetic-password-0042",
            occurred_at=NOW,
            origin_wake_ref=ObjectRef(object_id="synthetic-wake", revision=1),
            termination_reason="responded",
            model_rounds=1,
            capability_names=(),
            step0={},
        )

    assert store.current_world_revision() == before

def test_blocked_secret_value_is_not_echoed_in_exception():
    secret = "synthetic-password-never-echo-this-0042"
    with pytest.raises(SensitiveInputBlocked) as captured:
        reject_credential_material(f"password: {secret}")

    assert secret not in str(captured.value)


@pytest.mark.parametrize(
    "field_value",
    [
        {"password": "synthetic-password-0042"},
        {"nested": {"api_key": "nvapi-synthetic0123456789abcdef"}},
        {"note": "my password is synthetic-password-0042"},
    ],
)

def test_structured_reality_record_rejects_credential_values(field_value):
    with pytest.raises(SensitiveInputBlocked):
        RealityRecord(
            external_record_id="synthetic-record",
            occurred_at=NOW,
            value=field_value,
        )


def test_reality_media_descriptor_rejects_credentials_in_object_facts():
    with pytest.raises(SensitiveInputBlocked):
        MediaDescriptorRecord(
            external_record_id="synthetic-media",
            occurred_at=NOW,
            descriptor="A normal desk scene.",
            descriptor_kind="image_caption",
            source_locator="media://synthetic/record",
            object_facts=("password: synthetic-password-0042",),
        )


def test_reality_source_locator_rejects_embedded_bearer_token():
    with pytest.raises(SensitiveInputBlocked):
        RealityRecord(
            external_record_id="synthetic-record",
            occurred_at=NOW,
            value={"kind": "note"},
            source_locator="https://example.invalid/resource?api_key=nvapi-synthetic0123456789abcdef",
        )


def test_reality_mapping_rejects_secret_without_creating_failure_audit(tmp_path):
    db_path = tmp_path / "world.sqlite"
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    spec = SourceAdapterSpec(
        adapter_id="manual.notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        service.ingest_mapping(
            spec,
            {
                "external_record_id": "synthetic-record",
                "occurred_at": NOW,
                "value": {"password": "synthetic-password-0042"},
                "source_locator": "https://example.invalid/?api_key=nvapi-synthetic0123456789abcdef",
            },
            failure_time=NOW,
        )

    assert store.current_world_revision() == before
    assert store.list_payloads() == []

def test_storage_boundary_rejects_secret_even_for_direct_world_commit(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    before = store.current_world_revision()
    observation = Observation(
        object_id="obs_sensitive-direct",
        subject_id="synthetic-user",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="security_test",
        source_kind="test",
        modality="text",
        value="password: synthetic-password-0042",
        raw_locator="test://sensitive-direct",
        metadata={"dimension": "dim:test"},
    )
    operation = OperationRequest(
        operation_id="op_sensitive_direct",
        session_id="synthetic-session",
        operation_name="security.direct_world_commit",
        arguments={},
        expected_world_revision=before,
        reason="verify the final persistence boundary",
        idempotency_key="security-direct-world-commit",
        source_class=SourceClass.USER,
    )

    with pytest.raises(SensitiveInputBlocked):
        store.commit([observation], operation)

    assert store.current_world_revision() == before
    assert store.list_payloads() == []

@pytest.mark.parametrize(
    "sensitive_value",
    [
        b"password: synthetic-password-bytes-0042",
        bytearray(b"Authorization: Bearer synthetic-token-bytes-0042"),
        memoryview(b"api_key: synthetic-api-key-bytes-0042"),
        ("-" * 5 + "BEGIN " + "DSA PRIVATE KEY" + "-" * 5).encode("ascii"),
        bytearray(("-" * 5 + "BEGIN " + "ENCRYPTED PRIVATE KEY" + "-" * 5).encode("ascii")),
    ],
)
def test_storage_boundary_rejects_credentials_inside_bytes_like_values(
    tmp_path, sensitive_value
):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    before = store.current_world_revision()
    observation = Observation(
        object_id="obs_sensitive_bytes",
        subject_id="synthetic-user",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="security_test",
        source_kind="test",
        modality="text",
        value=sensitive_value,
        raw_locator="test://sensitive-bytes",
        metadata={"dimension": "dim:test"},
    )
    operation = OperationRequest(
        operation_id="op_sensitive_bytes",
        session_id="synthetic-session",
        operation_name="security.bytes_world_commit",
        arguments={},
        expected_world_revision=before,
        reason="verify bytes-like credentials are blocked before persistence",
        idempotency_key="security-bytes-world-commit",
        source_class=SourceClass.USER,
    )

    with pytest.raises(SensitiveInputBlocked):
        store.commit([observation], operation)

    assert store.current_world_revision() == before
    assert store.list_payloads() == []


@pytest.mark.parametrize(
    "safe_value",
    [
        b"ordinary synthetic observation bytes",
        bytearray(b"ordinary synthetic metadata bytes"),
        memoryview(b"ordinary synthetic view bytes"),
    ],
)
def test_credential_guard_allows_non_secret_bytes_without_mutation(safe_value):
    before = bytes(safe_value)
    reject_credential_material_in_value(safe_value)
    assert bytes(safe_value) == before


def test_credential_guard_rejects_non_contiguous_byte_views_fail_closed():
    view = memoryview(b"p a s s w o r d")[::2]
    with pytest.raises(SensitiveInputBlocked, match="Non-contiguous"):
        reject_credential_material_in_value(view)


def test_storage_boundary_rejects_secret_in_operation_metadata(tmp_path):
    store = SQLiteWorldStore(tmp_path / "world.sqlite")
    before = store.current_world_revision()
    observation = Observation(
        object_id="obs_safe-direct",
        subject_id="synthetic-user",
        occurred=TemporalExtent.point(NOW),
        learned_at=NOW,
        recorded_at=NOW,
        created_by="security_test",
        source_kind="test",
        modality="text",
        value="ordinary synthetic observation",
        raw_locator="test://safe-direct",
        metadata={"dimension": "dim:test"},
    )
    operation = OperationRequest(
        operation_id="op_sensitive_arguments",
        session_id="synthetic-session",
        operation_name="security.direct_world_commit",
        arguments={"credential": {"api_key": "nvapi-synthetic0123456789abcdef"}},
        expected_world_revision=before,
        reason="verify operation metadata is scanned",
        idempotency_key="security-operation-metadata",
        source_class=SourceClass.USER,
    )

    with pytest.raises(SensitiveInputBlocked):
        store.commit([observation], operation)

    assert store.current_world_revision() == before
    assert store.list_payloads() == []




def test_reality_source_locator_rejects_uri_userinfo_credentials():
    with pytest.raises(SensitiveInputBlocked):
        RealityRecord(
            external_record_id="synthetic-record",
            occurred_at=NOW,
            value={"kind": "note"},
            source_locator=(
                "https://synthetic-user:synthetic-password@example.invalid/private"
            ),
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "AWS_SECRET_ACCESS_KEY",
        "databasePassword",
        "my_api_key_value",
        "clientSecret",
        "refresh-token",
        "api_secret",
        "sharedSecret",
        "sessionTokenValue",
        "privateKeyPem",
        "passwordHash",
        "oauthTokenHash",
        "secretHash",
        "apiSecretDigest",
        "secretBytes",
        "Authorization",
        "AuthorizationHeader",
        "proxy-authorization",
        "Proxy-Authorization-Header",
        "authHeader",
        "Cookie",
        "Set-Cookie",
        "sessionCookie",
        "X-API-Key",
        "myAuthorizationHeader",
        "authorization_payload",
        "authorization_bytes",
        "authorization_text",
        "proxyAuthorizationPayload",
        "auth_data",
        "cookie_payload",
        "cookie_text",
        "SetCookieBytes",
        "session_cookie_payload",
        "secret_blob",
        "credential_content",
        "credential_payload",
        "token_blob",
        "token_content",
        "api_key_payload",
        "x_api_key_bytes",
    ],
)
def test_structured_credential_field_name_variants_are_rejected(field_name):
    with pytest.raises(SensitiveInputBlocked):
        reject_credential_material_in_value({field_name: "synthetic-placeholder"})


@pytest.mark.parametrize(
    "field_name",
    [
        "token_count",
        "token_expiry",
        "credential_state",
        "credential_count",
        "secret_ingredient",
        "secret_rotation_count",
        "cookie_count",
        "authorization_policy",
        "auth_header_count",
    ],
)
def test_non_secret_metadata_field_names_remain_allowed(field_name):
    reject_credential_material_in_value({field_name: "ordinary-metadata"})


def test_reality_numeric_sample_rejects_credentials_in_source_locator():
    with pytest.raises(SensitiveInputBlocked):
        NumericSample(
            external_record_id="synthetic-sample",
            occurred_at=NOW,
            value=1.25,
            source_locator=(
                "https://example.invalid/resource?api_key=nvapi-synthetic0123456789abcdef"
            ),
        )


def test_reality_source_adapter_spec_rejects_credential_material():
    with pytest.raises(SensitiveInputBlocked):
        SourceAdapterSpec(
            adapter_id="password: synthetic-password-0042",
            source_kind="manual",
            dimension="dim:notes",
            source_class=SourceClass.USER,
            default_modality="text",
        )


def test_reality_failure_audit_never_persists_credential_material(tmp_path):
    db_path = tmp_path / "world.sqlite"
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    spec = SourceAdapterSpec(
        adapter_id="manual.notes.v1",
        source_kind="note",
        dimension="dim:notes",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        service.record_failure(
            spec,
            external_record_id="synthetic-record",
            occurred_at=NOW,
            source_locator="ordinary://synthetic",
            error_type="password: synthetic-password-0042",
        )

    assert store.current_world_revision() == before
    assert store.list_payloads() == []


def test_reality_numeric_series_rejects_sensitive_identity_without_audit(tmp_path):
    db_path = tmp_path / "world.sqlite"
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    spec = SourceAdapterSpec(
        adapter_id="sensor.numeric.v1",
        source_kind="sensor",
        dimension="dim:temperature",
        source_class=SourceClass.SENSOR,
        default_modality="numeric",
    )
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        service.ingest_numeric_series(
            spec,
            series_id="api_key: nvapi-synthetic0123456789abcdef",
            samples=[
                {
                    "external_record_id": "sample-1",
                    "occurred_at": NOW,
                    "value": 21.5,
                }
            ],
            policy={"tolerance": 0.1, "change_threshold": 1.0},
        )

    assert store.current_world_revision() == before
    assert store.list_payloads() == []



def test_sensitive_input_import_does_not_require_credential_vault():
    """The ingress guard is importable even when the optional vault module is absent."""
    code = (
        "from aios_core.security.sensitive_input import contains_credential_material\n"
        "assert contains_credential_material('password: synthetic-password-0042')\n"
    )
    project_root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "field_name, field_value",
    [
        ("descriptor", "password: synthetic-password-0042"),
        ("object_facts", ["password: synthetic-password-0042"]),
        ("provenance", {"nested": {"api_key": "nvapi-synthetic0123456789abcdef"}}),
        (
            "source_locator",
            "https://example.invalid/media?api_key=nvapi-synthetic0123456789abcdef",
        ),
    ],
)
def test_reality_media_descriptor_mapping_rejects_credentials_without_failure_audit(
    tmp_path, field_name, field_value
):
    db_path = tmp_path / "world.sqlite"
    store = SQLiteWorldStore(db_path)
    index = WorldSearchIndex(db_path, store=store)
    index.rebuild()
    service = RealityIngestService(store=store, index=index)
    spec = SourceAdapterSpec(
        adapter_id="manual.media.v1",
        source_kind="media",
        dimension="dim:camera_visual",
        source_class=SourceClass.USER,
        default_modality="image",
    )
    payload = {
        "external_record_id": "synthetic-media-record",
        "occurred_at": NOW,
        "descriptor": "A synthetic desk scene with ordinary objects.",
        "descriptor_kind": "image_caption",
        "source_locator": "media://synthetic/record",
    }
    payload[field_name] = field_value
    before = store.current_world_revision()

    with pytest.raises(SensitiveInputBlocked):
        service.ingest_media_descriptor(spec, payload)

    assert store.current_world_revision() == before
    assert store.list_payloads() == []
