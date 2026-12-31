"""M4 regression: cleaning and query package exports must be cycle-safe."""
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
    """
    from aios_core.cleaning.admission import GarbageSourceAdmission
    import sys
    assert "aios_core.query.topic_associator" not in sys.modules
    from aios_core.query import AdHocTopicCard, DynamicTopicAssociator
    """,
    """
    from aios_core.query import AdHocTopicCard, DynamicTopicAssociator
    from aios_core.context import ConversationContinuityService
    from aios_core.cleaning.admission import GarbageSourceAdmission
    """,
    """
    from aios_core.context import ConversationContinuityService
    from aios_core.cleaning.admission import GarbageSourceAdmission
    from aios_core.query import AdHocTopicCard, DynamicTopicAssociator
    """,
)


@pytest.mark.parametrize("statements", _IMPORT_ORDERS)
def test_cleaning_and_query_public_imports_are_cycle_safe_in_fresh_interpreter(statements):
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

        import aios_core.query as query
        from aios_core.query import AdHocTopicCard, DynamicTopicAssociator
        from aios_core.query.search import (
            MindSearchHit,
            MindSearchPage,
            SearchHit,
            SearchPage,
            WorldSearchIndex,
            derive_dimension,
            normalize_alias,
            tokens_for,
        )
        from aios_core.query.topic_associator import (
            AdHocTopicCard as AdHocTopicCardImpl,
            DynamicTopicAssociator as DynamicTopicAssociatorImpl,
        )

        assert AdHocTopicCard is AdHocTopicCardImpl
        assert DynamicTopicAssociator is DynamicTopicAssociatorImpl
        assert query.AdHocTopicCard is AdHocTopicCardImpl
        assert query.DynamicTopicAssociator is DynamicTopicAssociatorImpl
        assert query.MindSearchHit is MindSearchHit
        assert query.MindSearchPage is MindSearchPage
        assert query.SearchHit is SearchHit
        assert query.SearchPage is SearchPage
        assert query.WorldSearchIndex is WorldSearchIndex
        assert query.derive_dimension is derive_dimension
        assert query.normalize_alias is normalize_alias
        assert query.tokens_for is tokens_for
        assert query.__all__ == [
            "AdHocTopicCard",
            "DynamicTopicAssociator",
            "MindSearchHit",
            "MindSearchPage",
            "SearchHit",
            "SearchPage",
            "WorldSearchIndex",
            "derive_dimension",
            "normalize_alias",
            "tokens_for",
        ]
        assert set(query.__dir__()).issuperset(query.__all__)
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
