"""Fail-closed guard against credential material entering ordinary chat memory.

This is a narrow high-confidence boundary, not a general secret scanner. Credential
enrollment must use a transient trusted capture path; this runtime does not yet
provide that UI, and ordinary chat is never a password-entry interface. No matched text is included in errors or telemetry.
"""

from __future__ import annotations

import re
from collections.abc import Mapping


class SensitiveInputBlocked(Exception):
    """Credential-like content was blocked before chat persistence or inference."""


_CREDENTIAL_ASSIGNMENT = re.compile(
    r"""
    (?:
        \b(?:password|passwd|passphrase|api[\s_-]*key|
        access[\s_-]*token|refresh[\s_-]*token|recovery[\s_-]*code|
        private[\s_-]*key|client[\s_-]*secret|authorization|cookie)\b
        |
        (?:密码|密碼|口令|API密钥|API金鑰|访问令牌|存取權杖|恢复码|私钥)
    )
    \s*(?:is\b|=|:|：|是|为|為)\s*
    (?:
        "[^"\r\n]{4,}"
        |
        '[^'\r\n]{4,}'
        |
        [^\s,;，；"'\x60]{4,}
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)

_CREDENTIAL_PATTERNS = (
    _CREDENTIAL_ASSIGNMENT,
    # URI userinfo embeds credentials before the host (scheme://user:secret@host).
    # This does not match ordinary host:port URLs because they have no userinfo @.
    re.compile(
        r"\b[a-z][a-z0-9+.-]*://[^/\s?#:@]+:[^/\s?#@]+@",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b[A-Z0-9_]*(?:PASSWORD|PASSWD|PASSPHRASE|SECRET|API_KEY|ACCESS_TOKEN|REFRESH_TOKEN|CLIENT_SECRET|AUTH_TOKEN|BEARER_TOKEN|RECOVERY_CODE|PRIVATE_KEY)"
        r"\s*=\s*[^\s,;]{4,}",
        re.IGNORECASE,
    ),
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}", re.IGNORECASE),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    ),
    re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
        r"xox[baprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{30,}|"
        r"AKIA[0-9A-Z]{16}|nvapi-[A-Za-z0-9_-]{16,}|"
        r"sk_(?:live|test)_[A-Za-z0-9]{16,})\b"
    ),
)


def contains_credential_material(text: str) -> bool:
    """Return whether text contains a high-confidence credential representation."""

    if not isinstance(text, str):
        raise TypeError("text must be a string")
    return any(pattern.search(text) is not None for pattern in _CREDENTIAL_PATTERNS)


def reject_credential_material(text: str) -> None:
    """Reject credential-bearing text without retaining or echoing the matched value."""

    if contains_credential_material(text):
        raise SensitiveInputBlocked(
            "Credential-like content cannot enter ordinary AIOS chat. "
            "The trusted local vault capture UI is not available in this build; "
            "do not paste or dictate secrets into chat."
        )

_CREDENTIAL_FIELD_NAMES = {
    "password",
    "passwd",
    "passphrase",
    "api_key",
    "access_token",
    "refresh_token",
    "auth_token",
    "bearer_token",
    "recovery_code",
    "private_key",
    "client_secret",
    "authorization",
    "authorization_header",
    "proxy_authorization",
    "proxy_authorization_header",
    "auth_header",
    "cookie",
    "set_cookie",
    "session_cookie",
    "x_api_key",
    "secret",
    "token",
    "credential",
    "credentials",
}


def _is_credential_field_name(value: str) -> bool:
    """Recognize credential fields across snake_case, kebab-case and camelCase."""

    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value.strip())
    normalized = re.sub(r"[^a-z0-9]+", "_", expanded.casefold()).strip("_")
    if not normalized:
        return False
    if normalized in _CREDENTIAL_FIELD_NAMES:
        return True

    tokens = tuple(token for token in normalized.split("_") if token)
    # Explicit password/token/credential components are sensitive when the name
    # denotes the value itself, not metadata such as token_count or credential_state.
    sensitive_suffixes = (
        "password",
        "password_value",
        "password_bytes",
        "password_text",
        "password_raw",
        "passwd",
        "passphrase",
        "access_token",
        "access_token_value",
        "refresh_token",
        "refresh_token_value",
        "auth_token",
        "bearer_token",
        "session_token",
        "session_token_value",
        "api_token",
        "api_token_value",
        "token",
        "token_value",
        "token_bytes",
        "token_text",
        "recovery_code",
        "private_key",
        "client_secret",
        "authorization",
        "authorization_header",
        "proxy_authorization",
        "proxy_authorization_header",
        "auth_header",
        "cookie",
        "cookie_value",
        "cookie_header",
        "set_cookie",
        "set_cookie_value",
        "session_cookie",
        "session_cookie_value",
        "x_api_key",
        "api_key_header",
        "secret",
        "secret_value",
        "secret_bytes",
        "secret_text",
        "credential",
        "credentials",
    )
    if any(normalized.endswith(suffix) for suffix in sensitive_suffixes):
        return True
    if {"private", "key"}.issubset(tokens):
        return True
    if "password" in tokens and tokens & {"hash", "digest", "bytes", "value", "text", "raw"}:
        return True
    if "token" in tokens and tokens & {"hash", "digest", "bytes", "value", "text", "raw", "material"}:
        return True
    if "secret" in tokens and tokens & {
        "key", "access", "token", "credential", "client", "value",
        "api", "shared", "hash", "digest", "bytes", "text", "raw",
    }:
        return True
    return "api" in tokens and "key" in tokens


def reject_credential_material_in_value(value: object) -> None:
    """Recursively reject credential material without looping on cyclic containers.

    The identity set prevents malformed or adversarial object graphs from exhausting
    the stack. It does not make cyclic payloads persistable: the normal AIOS schema
    and canonical-serialization boundaries still reject those payloads.
    """

    visited: set[int] = set()

    def inspect(item: object) -> None:
        model_dump = getattr(item, "model_dump", None)
        if callable(model_dump):
            identity = id(item)
            if identity in visited:
                return
            visited.add(identity)
            inspect(model_dump(mode="python"))
            return
        if isinstance(item, str):
            reject_credential_material(item)
            return
        if isinstance(item, (bytes, bytearray, memoryview)):
            # Bytes-like values can be serialized as UTF-8 JSON strings by the
            # durable persistence adapter. Scan them before that conversion.
            reject_credential_material(bytes(item).decode("utf-8", errors="replace"))
            return
        if isinstance(item, Mapping):
            identity = id(item)
            if identity in visited:
                return
            visited.add(identity)
            for key, child in item.items():
                if isinstance(key, str) and _is_credential_field_name(key):
                    raise SensitiveInputBlocked(
                        "Credential fields cannot enter ordinary AIOS World ingestion."
                    )
                inspect(key)
                inspect(child)
            return
        if isinstance(item, (list, tuple, set, frozenset)):
            identity = id(item)
            if identity in visited:
                return
            visited.add(identity)
            for child in item:
                inspect(child)

    inspect(value)

