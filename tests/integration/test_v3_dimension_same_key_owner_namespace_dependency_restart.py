"""M4 regression: same-key owner isolation includes provenance/dependency closure."""

from datetime import datetime, timedelta, timezone

from aios_core.contracts.enums import DimensionLifecycle, ObjectType, SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore

NOW = datetime(2026, 9, 20, 13, 20, tzinfo=timezone.utc)
KEY = "dim:synthetic_same_key_owner_dependency_closure"


def _seed(store, owner, object_id):
    observed = NOW - timedelta(days=1)
    item = Observation(
        object_id=object_id,
        subject_id=owner,
        occurred=TemporalExtent.point(observed),
        learned_at=observed,
        recorded_at=observed,
        created_by="synthetic_test_only:m4_owner_dependency_closure",
        source_kind="conversation",
        modality="text",
        value=f"Synthetic source owned by {owner}.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [item],
        OperationRequest(
            operation_name="test.seed.m4.owner_dependency_closure",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic owner-local dimension evidence",
            idempotency_key=f"test:m4:owner-dependency:{owner}",
            source_class=SourceClass.USER,
        ),
    )
    return item


def _proposal(source):
    return DimensionProposalRequest(
        dimension_key=KEY,
        name="Synthetic same-key owner dependency closure",
        description="Owner-local proposal provenance regression.",
        data_shape="text observations",
        evidence_refs=(ObjectRef(object_id=source.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="Synthetic namespace fixture.",
        continuity_rationale="Same key reused independently by two owners.",
        user_value_rationale="No real user value is asserted.",
        maintenance_cost_rationale="Temporary SQLite regression only.",
        confidence=0.5,
        update_method="synthetic test",
        expected_value="verify owner-local provenance closure",
    )


def _ref_dict(ref):
    return {"object_id": ref["object_id"], "revision": ref["revision"]}


def _assert_dependency_closure(store, owner, definition_id, evidence_id, derivation_id, source_id):
    dependencies = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    owned = [item for item in dependencies if item["subject_id"] == owner]
    relevant = [
        item for item in owned
        if item.get("dependent_ref", {}).get("object_id") in {
            definition_id, evidence_id, derivation_id
        }
    ]
    assert all(item["subject_id"] == owner for item in relevant)
    assert any(
        item.get("dependent_ref") == {"object_id": definition_id, "revision": 1}
        and item.get("dependency_ref") == {"object_id": evidence_id, "revision": 1}
        for item in relevant
    )
    assert any(
        item.get("dependent_ref") == {"object_id": derivation_id, "revision": 1}
        and item.get("dependency_ref") == {"object_id": evidence_id, "revision": 1}
        for item in relevant
    )
    assert any(
        item.get("dependent_ref") == {"object_id": evidence_id, "revision": 1}
        and item.get("dependency_ref") == {"object_id": source_id, "revision": 1}
        for item in relevant
    )
    return relevant


def _reopen(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return (
        store,
        DimensionRegistryService(store=store, index=index, subject_id="user_a"),
        DimensionRegistryService(store=store, index=index, subject_id="user_b"),
    )


def test_same_key_owner_provenance_and_dependency_closure_survive_lifecycle_restart(tmp_path):
    db = tmp_path / "same-key-owner-dependency-closure.sqlite"
    store = SQLiteWorldStore(db)
    source_a = _seed(store, "user_a", "obs_same_key_dep_a")
    source_b = _seed(store, "user_b", "obs_same_key_dep_b")
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    a = DimensionRegistryService(store=store, index=index, subject_id="user_a")
    b = DimensionRegistryService(store=store, index=index, subject_id="user_b")

    proposal_a = a.propose(_proposal(source_a), proposed_at=NOW)
    proposal_b = b.propose(_proposal(source_b), proposed_at=NOW)
    assert proposal_a.dimension_key == proposal_b.dimension_key == KEY
    assert len({
        proposal_a.dimension_id, proposal_b.dimension_id,
        proposal_a.evidence_set_id, proposal_b.evidence_set_id,
        proposal_a.derivation_id, proposal_b.derivation_id,
    }) == 6

    for owner, receipt, source in (
        ("user_a", proposal_a, source_a),
        ("user_b", proposal_b, source_b),
    ):
        definition = store.get_payload(receipt.dimension_id)
        evidence = store.get_payload(receipt.evidence_set_id)
        derivation = store.get_payload(receipt.derivation_id)
        assert definition["subject_id"] == owner
        assert evidence["subject_id"] == owner
        assert derivation["subject_id"] == owner
        assert definition["source_refs"] == [{"object_id": source.object_id, "revision": 1, "source_locator": None}]
        assert evidence["member_refs"] == [{"object_id": source.object_id, "revision": 1}]
        assert derivation["input_refs"] == [{"object_id": source.object_id, "revision": 1}]
        closure = _assert_dependency_closure(
            store, owner, receipt.dimension_id, receipt.evidence_set_id,
            receipt.derivation_id, source.object_id,
        )
        assert all(
            source.object_id not in str(item.get("dependency_ref"))
            or item["subject_id"] == owner
            for item in closure
        )

    store, a, b = _reopen(db)
    assert a.find_by_key(KEY).object_id == proposal_a.dimension_id
    assert b.find_by_key(KEY).object_id == proposal_b.dimension_id
    assert [item.object_id for item in a.current_dimensions()] == [proposal_a.dimension_id]
    assert [item.object_id for item in b.current_dimensions()] == [proposal_b.dimension_id]

    transition = a.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposal_a.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="Synthetic test: advance only owner A.",
            evidence_refs=(ObjectRef(object_id=source_a.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=1),
    )
    assert transition.new_revision == 2
    lifecycle_evidence = store.get_payload(transition.evidence_set_id)
    assert lifecycle_evidence["subject_id"] == "user_a"
    assert lifecycle_evidence["member_refs"] == [{"object_id": source_a.object_id, "revision": 1}]

    store, a, b = _reopen(db)
    current_a = a.find_by_key(KEY)
    current_b = b.find_by_key(KEY)
    assert current_a.lifecycle is DimensionLifecycle.TRIAL
    assert current_a.revision == 2
    assert current_b.lifecycle is DimensionLifecycle.CANDIDATE
    assert current_b.revision == 1

    definition_a = store.get_payload(proposal_a.dimension_id)
    definition_b = store.get_payload(proposal_b.dimension_id)
    assert definition_a["metadata"]["lifecycle_history"][-1]["evidence_set_ref"] == {
        "object_id": transition.evidence_set_id, "revision": 1
    }
    assert definition_b.get("metadata", {}).get("lifecycle_history", []) == []
    assert store.get_payload(proposal_a.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposal_b.dimension_id, revision=1)["lifecycle"] == "candidate"

    lifecycle_dependencies = [
        item for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
        if item.get("dependent_ref", {}).get("object_id") == proposal_a.dimension_id
        and item.get("dependent_ref", {}).get("revision") == 2
    ]
    assert len(lifecycle_dependencies) == 1
    assert lifecycle_dependencies[0]["subject_id"] == "user_a"
    assert lifecycle_dependencies[0]["dependency_ref"] == {
        "object_id": transition.evidence_set_id, "revision": 1
    }
    assert not any(
        item["subject_id"] == "user_b"
        and item.get("dependent_ref", {}).get("object_id") == proposal_a.dimension_id
        for item in store.list_payloads(object_type=ObjectType.DEPENDENCY)
    )
    _assert_dependency_closure(
        store, "user_a", proposal_a.dimension_id, proposal_a.evidence_set_id,
        proposal_a.derivation_id, source_a.object_id,
    )
    _assert_dependency_closure(
        store, "user_b", proposal_b.dimension_id, proposal_b.evidence_set_id,
        proposal_b.derivation_id, source_b.object_id,
    )
