"""M7 regression: typed AI-world views retain pinned positive evidence refs."""

from datetime import timedelta

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import ObjectType
from aios_core.contracts.refs import ObjectRef


def test_user_understanding_views_expose_exact_positive_evidence_per_revision(tmp_path):
    store, index, facts = _seed(tmp_path)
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
    assert revised.revision == 2

    # Historical Claim@1 keeps its original pinned source.
    assert store.get_payload(claim_id, revision=1) == revision_one
    revision_two = store.get_payload(claim_id, revision=2)
    assert revision_two["evidence_refs"] == [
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
        {"object_id": first_ref.object_id, "revision": 1}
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

    assert store.current_world_revision() == world_revision_after_write + 1
    assert len(
        store.list_payloads(
            object_type=ObjectType.CLAIM,
            subject_id="user_1",
        )
    ) == 1


# Reuse the established synthetic P10 seed, keeping this test independent.
from tests.integration.test_v3_ai_world import NOW, _seed
