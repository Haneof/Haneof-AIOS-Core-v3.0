"""Local credential-vault primitives with an OS-backed encryption boundary."""

from .credential_vault import (
    CredentialMetadata,
    CredentialVault,
    VaultAuthorizationError,
    VaultError,
    WindowsDPAPIProtector,
)

__all__ = [
    "CredentialMetadata",
    "CredentialVault",
    "VaultAuthorizationError",
    "VaultError",
    "WindowsDPAPIProtector",
]
