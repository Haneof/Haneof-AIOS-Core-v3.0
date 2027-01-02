"""Trusted session authentication and identity binding for share lifecycle operations.

The application must inject a verifier backed by its trusted authentication/session
system. A caller-controlled subject or dictionary is never an authentication root.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Verified identity claims returned by the trusted session verifier."""

    issuer: str
    subject_id: str
    session_id: str

    def __post_init__(self) -> None:
        for name, value in (
            ("issuer", self.issuer),
            ("subject_id", self.subject_id),
            ("session_id", self.session_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty authenticated value")


class ShareSessionVerifier(Protocol):
    """Adapter to the application's trusted authentication/session authority."""

    def verify_session(self, session_token: str) -> AuthenticatedPrincipal: ...


class ShareIdentityResolver(Protocol):
    """Resolve only principals proven by the trusted session verifier."""

    def authenticate(self, session_token: str) -> AuthenticatedPrincipal: ...

    def resolve_subject(self, principal: AuthenticatedPrincipal) -> str: ...


class VerifiedShareIdentityResolver:
    """Authenticate opaque session tokens through a trusted verifier adapter."""

    def __init__(self, verifier: ShareSessionVerifier) -> None:
        if verifier is None or not callable(getattr(verifier, "verify_session", None)):
            raise ValueError("a trusted session verifier is required")
        self._verifier = verifier

    def authenticate(self, session_token: str) -> AuthenticatedPrincipal:
        if not isinstance(session_token, str) or not session_token.strip():
            raise ValueError("a non-empty session token is required")
        principal = self._verifier.verify_session(session_token)
        if not isinstance(principal, AuthenticatedPrincipal):
            raise ValueError("session verifier returned an untrusted principal")
        # Re-resolve through the verifier to ensure the principal still belongs to
        # the presented live session rather than accepting caller-built claims.
        verified = self._verifier.verify_session(session_token)
        if verified != principal:
            raise ValueError("session identity changed during verification")
        return principal

    def resolve_subject(self, principal: AuthenticatedPrincipal) -> str:
        if not isinstance(principal, AuthenticatedPrincipal):
            raise ValueError("a verified AuthenticatedPrincipal is required")
        # Principal claims alone are not proof: require verifier confirmation using
        # the exact session identity through the verifier's session lookup contract.
        verifier_lookup = getattr(self._verifier, "verify_principal", None)
        if not callable(verifier_lookup):
            raise ValueError("trusted verifier must support principal revalidation")
        verified = verifier_lookup(principal)
        if verified != principal:
            raise ValueError("principal is not bound to a live authenticated session")
        return verified.subject_id


class SyntheticShareSessionVerifier:
    """Test-only verifier for explicitly synthetic session fixtures."""

    def __init__(self, sessions: dict[str, AuthenticatedPrincipal]) -> None:
        if not sessions or any(not isinstance(v, AuthenticatedPrincipal) for v in sessions.values()):
            raise ValueError("synthetic sessions must map tokens to principals")
        self._sessions = dict(sessions)

    def verify_session(self, session_token: str) -> AuthenticatedPrincipal:
        principal = self._sessions.get(session_token)
        if principal is None:
            raise ValueError("session is unknown or expired")
        return principal

    def verify_principal(self, principal: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
        for candidate in self._sessions.values():
            if candidate == principal:
                return candidate
        raise ValueError("principal is not bound to an authenticated session")
