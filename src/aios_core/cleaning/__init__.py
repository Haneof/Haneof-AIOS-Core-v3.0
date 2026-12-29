"""Fail-closed two-pass cleaning and auditable cognition retraction.

Raw Observation objects remain immutable. A Claim may be retracted only through
a pinned, same-subject confirmation EvidenceSet validated against the exact
first-pass candidate manifest and second-pass decision set.
"""
from .pipeline import (
    GarbageRetractionService,
    current_claim_ref,
    validate_first_pass_decisions,
    validate_second_pass_decisions,
)

__all__ = [
    "GarbageRetractionService",
    "current_claim_ref",
    "validate_first_pass_decisions",
    "validate_second_pass_decisions",
]
