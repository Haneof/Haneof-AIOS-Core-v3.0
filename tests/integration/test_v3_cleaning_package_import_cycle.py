"""M4 regression: cleaning package exports must not create import cycles."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest


_IMPORT_ORDERS = (
    """
    from aios_core.events.service import EventDimensionService
    from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
    from aios_core.cleaning.admission import GarbageSourceAdmission
    from aios_core.cleaning import GarbageReviewService, GarbageRetractionService, current_claim_ref
    """,
    """
    from aios_core.cleaning.admission import GarbageSourceAdmission
    from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
    from aios_core.events.service import EventDimensionService
    from aios_core.cleaning import GarbageReviewService, GarbageRetractionService, current_claim_ref
    """,
    """
    from aios_core.cleaning import GarbageSourceAdmission, GarbageReviewService, GarbageRetractionService, current_claim_ref
    from aios_core.events.service import EventDimensionService
    from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
    """,
)


@pytest.mark.parametrize("statements", _IMPORT_ORDERS)
def test_cleaning_public_imports_are_cycle_safe_in_fresh_interpreter(statements):
    script = textwrap.dedent(statements) + textwrap.dedent(
        """
        import aios_core.cleaning as cleaning
        from aios_core.cleaning.admission import GarbageSourceAdmission as AdmissionImpl
        from aios_core.cleaning.pipeline import (
            GarbageReviewService as ReviewImpl,
            GarbageRetractionService as RetractionImpl,
            current_claim_ref as current_claim_ref_impl,
        )

        assert cleaning.GarbageSourceAdmission is AdmissionImpl
        assert cleaning.GarbageReviewService is ReviewImpl
        assert cleaning.GarbageRetractionService is RetractionImpl
        assert cleaning.current_claim_ref is current_claim_ref_impl
        assert set(cleaning.__all__) == {
            "GarbageSourceAdmission",
            "GarbageRetractionService",
            "GarbageReviewService",
            "current_claim_ref",
        }
        assert set(cleaning.__dir__()).issuperset(cleaning.__all__)
        """
    )
    env = os.environ.copy()
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=30,
    )
    assert completed.returncode == 0, (
        f"fresh interpreter import order failed (exit={completed.returncode})\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
