"""Evidence-grounded semantic cleaning and garbage review.

The package exports are lazy so importing the lightweight admission module does
not eagerly import the review pipeline and its revision-service dependency.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "GarbageSourceAdmission",
    "GarbageRetractionService",
    "GarbageReviewService",
    "current_claim_ref",
]

_ADMISSION_EXPORTS = frozenset({"GarbageSourceAdmission"})
_PIPELINE_EXPORTS = frozenset({
    "GarbageRetractionService",
    "GarbageReviewService",
    "current_claim_ref",
})


def __getattr__(name: str) -> Any:
    if name in _ADMISSION_EXPORTS:
        module = import_module(".admission", __name__)
    elif name in _PIPELINE_EXPORTS:
        module = import_module(".pipeline", __name__)
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
