"""M7 regression: typed AI-world views retain pinned positive evidence refs."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


NOW = datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc)

def _support_evidence_refs(store, claim_payload):
    """Resolve the Claim's exact pinned support EvidenceSets to source refs."""
    refs = []
    for raw_set_ref in claim_payload.get("support_evidence_set_refs") or []:
        set_ref = ObjectRef.model_validate(raw_set_ref)
        assert set_ref.revision is not None
        evidence_set = store.get_payload(
            set_ref.object_id,
            revision=set_ref.revision,
        )
        refs.extend(evidence_set["support_refs"])
    return refs


def _seed_synthetic_world(tmp_path):
    db = tmp_path / "positive-evidence-view.sqlite"
    store = SQLiteWorldStore(db)
    facts = (
        Observation(
            object_id="obs_positive_evidence_view_one_001",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW),
            learned_at=NOW,
            recorded_at=NOW,
            created_by="synthetic_m7_positive_evidence_view",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] first source supports the initial interpretation",
            metadata={"dimension": "dim:user_ai_interaction"},
        ),
        Observation(
            object_id="obs_positive_evidence_view_two_001",
            subject_id="user_1",
            occurred=TemporalExtent.point(NOW + timedelta(minutes=1)),
            learned_at=NOW,
            recorded_at=NOW,
            created_by="synthetic_m7_positive_evidence_view",
            source_kind="conversation",
            modality="text",
            value="[SYNTHETIC] second source supports the revised interpretation",
            metadata={"dimension": "dim:user_ai_interaction"},
        ),
    )
    store.commit(
        facts,
        OperationRequest(
            operation_name="test.m7_positive_evidence_view.seed",
            expected_world_revision=store.current_world_revision(),
            reason="seed fixed synthetic positive evidence",
            idempotency_key="m7-positive-evidence-view-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, facts


def test_user_understanding_views_expose_exact_positive_evidence_per_revision(tmp_path):
    store, index, facts = _seed_synthetic_world(tmp_path)
    service = AIWorldCognitionService(store=store, index=index)

    first_ref = ObjectRef(object_id=facts[0].object_id, revision=1)
    second_ref = ObjectRef(object_id=facts[1].object_id, revision=1)
    first = service.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="[SYNTHETIC] Initial interpretation based on source one.",
            evidence_refs=(first_ref,),
            counter_evidence_refs=(second_ref,),
            confidence=0.62,
            scope_key="synthetic.typed_positive_evidence",
            tags=("core_context",),
        ),
        learned_at=NOW,
    )
    claim_id = first.claim.claim_id
    revision_one = store.get_payload(claim_id, revision=1)
    assert _support_evidence_refs(store, revision_one) == [
        {"object_id": first_ref.object_id, "revision": 1}
    ]
    world_revision_after_write = store.current_world_revision()

    current_one = service.current(
        domains=[AIWorldDomain.USER_UNDERSTANDING],
        scope_key="synthetic.typed_positive_evidence",
    )
    assert len(current_one) == 1
    assert current_one[0].revision == 1
    assert current_one[0].evidence_refs == (first_ref,)
    assert current_one[0].counter_evidence_summary["counter_refs"] == [
        {"object_id": second_ref.object_id, "revision": 1}
    ]

    context_one = service.core_context(per_domain=10)[
        AIWorldDomain.USER_UNDERSTANDING.value
    ]
    assert len(context_one) == 1
    assert context_one[0]["object_id"] == claim_id
    assert context_one[0]["revision"] == 1
    assert context_one[0]["evidence_refs"] == [
        {"object_id": first_ref.object_id, "revision": 1}
    ]

    snapshot_one = service.snapshot(per_domain=10)[
        AIWorldDomain.USER_UNDERSTANDING.value
    ]
    assert len(snapshot_one) == 1
    assert snapshot_one[0]["evidence_refs"] == [
        {"object_id": first_ref.object_id, "revision": 1}
    ]

    revised = service.revise(
        target_ref=ObjectRef(object_id=claim_id, revision=1),
        evidence_refs=(second_ref,),
        counter_evidence_refs=(first_ref,),
        replacement_statement="[SYNTHETIC] Revised interpretation based on source two.",
        reason="A new synthetic source supersedes the original interpretation.",
        changed_at=NOW + timedelta(seconds=1),
        confidence=0.88,
    )
    assert revised.new_revision == 2
    world_revision_after_revision = store.current_world_revision()

    # Historical Claim@1 keeps its original pinned source.
    assert store.get_payload(claim_id, revision=1) == revision_one
    revision_two = store.get_payload(claim_id, revision=2)
    assert _support_evidence_refs(store, revision_two) == [
        {"object_id": second_ref.object_id, "revision": 1}
    ]

    current_two = service.current(
        domains=[AIWorldDomain.USER_UNDERSTANDING],
        scope_key="synthetic.typed_positive_evidence",
    )
    assert len(current_two) == 1
    assert current_two[0].object_id == claim_id
    assert current_two[0].revision == 2
    assert current_two[0].evidence_refs == (second_ref,)
    assert current_two[0].counter_evidence_summary["counter_refs"] == [
        {"object_id": second_ref.object_id, "revision": 1},
        {"object_id": first_ref.object_id, "revision": 1},
    ]
    assert all(ref.revision is not None for ref in current_two[0].evidence_refs)

    context_two = service.core_context(per_domain=10)[
        AIWorldDomain.USER_UNDERSTANDING.value
    ]
    assert len(context_two) == 1
    assert context_two[0]["object_id"] == claim_id
    assert context_two[0]["revision"] == 2
    assert context_two[0]["evidence_refs"] == [
        {"object_id": second_ref.object_id, "revision": 1}
    ]

    snapshot_two = service.snapshot(per_domain=10)[
        AIWorldDomain.USER_UNDERSTANDING.value
    ]
    assert len(snapshot_two) == 1
    assert snapshot_two[0]["revision"] == 2
    assert snapshot_two[0]["evidence_refs"] == [
        {"object_id": second_ref.object_id, "revision": 1}
    ]

    assert world_revision_after_revision >= world_revision_after_write
    # All current/core/snapshot reads above are read-only.
    assert store.current_world_revision() == world_revision_after_revision
    assert len(
        store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="user_1",
        )
    ) == 1

@pytest.mark.parametrize(
    "mutate_payload,expected_error",
    [
        (lambda payload: payload.pop("support_evidence_set_refs"), "missing support EvidenceSet refs"),
        (lambda payload: payload.__setitem__("support_evidence_set_refs", None), "missing support EvidenceSet refs"),
        (lambda payload: payload.__setitem__("support_evidence_set_refs", []), "missing support EvidenceSet refs"),
        (
            lambda payload: payload.__setitem__(
                "support_evidence_set_refs",
                [{"object_id": "evset_synthetic_unpinned"}],
            ),
            "AI-world Claim support EvidenceSet refs must be pinned",
        ),
    ],
)
def test_typed_view_rejects_missing_empty_or_unpinned_positive_evidence_refs(
    tmp_path,
    monkeypatch,
    mutate_payload,
    expected_error,
):
    store, index, facts = _seed_synthetic_world(tmp_path)
    service = AIWorldCognitionService(store=store, index=index)
    committed = service.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="[SYNTHETIC] Claim for malformed evidence-ref view tests.",
            evidence_refs=(ObjectRef(object_id=facts[0].object_id, revision=1),),
            confidence=0.75,
            scope_key="synthetic.typed_positive_evidence.invalid_refs",
            tags=("core_context",),
        ),
        learned_at=NOW,
    )
    payload = store.get_payload(committed.claim.claim_id, revision=1)
    malformed = dict(payload)
    mutate_payload(malformed)

    # Isolate the typed-view parser from the independent admission policy:
    # this test proves malformed positive refs cannot be emitted by the view.
    monkeypatch.setattr(service.source_admission, "is_admitted", lambda *_args, **_kwargs: True)
    before = store.current_world_revision()
    with pytest.raises(ValueError, match=expected_error):
        service._view_from_payload(
            malformed,
            allowed={AIWorldDomain.USER_UNDERSTANDING},
            clean_scope=None,
            required_tag_set=frozenset(),
        )
    assert store.current_world_revision() == before

