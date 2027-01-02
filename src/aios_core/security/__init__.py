"""Security package exports without coupling ingress guards to the optional credential vault.

The vault API remains available lazily when its implementation is installed.
Importing the independent sensitive-input guard must not require CredentialVault.
"""

from importlib import import_module
from typing import Any

_VAULT_EXPORTS = frozenset(
    {
        "CredentialMetadata",
        "CredentialVault",
        "VaultAuthorizationError",
        "VaultError",
        "WindowsDPAPIProtector",
    }
)

__all__ = sorted(_VAULT_EXPORTS)


def __getattr__(name: str) -> Any:
    if name not in _VAULT_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    try:
        vault = import_module(".credential_vault", __name__)
    except ModuleNotFoundError as exc:
        if exc.name != f"{__name__}.credential_vault":
            raise
        raise AttributeError(
            f"optional credential-vault export {name!r} is unavailable"
        ) from exc

    try:
        value = getattr(vault, name)
    except AttributeError:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        ) from None

    globals()[name] = value
    return value
