"""Trusted identity binding for shared-observation lifecycle operations.

A subject identifier supplied by an arbitrary caller is not authentication.
The application authentication boundary must construct AuthenticatedPrincipal
after validating its session/token and bind that principal to this resolver.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Opaque authenticated actor identity issued by the trusted auth boundary."""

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


class ShareIdentityResolver(Protocol):
    """Resolve the subject bound to a trusted principal, never a raw actor string."""

    def resolve_subject(self, principal: AuthenticatedPrincipal) -> str: ...


class BoundShareIdentityResolver:
    """Small explicit binding adapter for an already-authenticated application.

    The binding map must be populated by the trusted authentication/session layer.
    It is intentionally not inferred from principal.subject_id alone.
    """

    def __init__(self, bindings: dict[tuple[str, str], str]) -> None:
        normalized: dict[tuple[str, str], str] = {}
        for (issuer, session_id), subject_id in bindings.items():
            if not all(isinstance(v, str) and v.strip() for v in (issuer, session_id, subject_id)):
                raise ValueError("identity bindings must contain non-empty strings")
            normalized[(issuer, session_id)] = subject_id
        self._bindings = normalized

    def resolve_subject(self, principal: AuthenticatedPrincipal) -> str:
        if not isinstance(principal, AuthenticatedPrincipal):
            raise ValueError("a trusted AuthenticatedPrincipal is required")
        subject = self._bindings.get((principal.issuer, principal.session_id))
        if subject is None or subject != principal.subject_id:
            raise ValueError("principal is not bound to an authenticated share subject")
        return subject
