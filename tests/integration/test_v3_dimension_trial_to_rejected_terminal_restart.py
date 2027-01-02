"""M4: the constitutional Trial -> Rejected edge survives a full restart."""

from datetime import datetime, timedelta, timezone

import pytest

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
from aios_core.summaries import MultiScaleSummaryScheduler, SummaryScale

NOW = datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc)
OWNER = "synthetic_trial_rejected_owner"
KEY = "dim:synthetic_trial_to_rejected_restart"


def _open(db):
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, DimensionRegistryService(store=store, index=index, subject_id=OWNER)


def _seed(store, object_id, minute, value):
    at = NOW + timedelta(minutes=minute)
    observation = Observation(
        object_id=object_id,
        subject_id=OWNER,
        occurred=TemporalExtent.point(at),
        learned_at=at,
        recorded_at=at,
        created_by="synthetic_test_only:m4_trial_to_rejected",
        source_kind="conversation",
        modality="text",
        value=value,
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [observation],
        OperationRequest(
            operation_name=f"test.m4.trial_rejected.seed.{object_id}",
            expected_world_revision=store.current_world_revision(),
            reason="seed independent synthetic evidence",
            idempotency_key=f"test:m4:trial-rejected:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return observation


def _transition(service, dimension_id, revision, target, evidence, minute, reason):
    return service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=dimension_id, revision=revision),
            new_lifecycle=target,
            reason=reason,
            evidence_refs=(ObjectRef(object_id=evidence.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(minutes=minute),
    )


def test_trial_to_rejected_is_evidence_backed_terminal_and_restart_durable(tmp_path):
    db = tmp_path / "trial-to-rejected-restart.sqlite"
    store, index, service = _open(db)
    trial_evidence = _seed(store, "obs_trial_rejected_trial", 1, "Synthetic Trial evidence.")
    rejection_evidence = _seed(store, "obs_trial_rejected_review", 2, "Independent synthetic rejection evidence.")
    proposal = service.propose(
        DimensionProposalRequest(
            dimension_key=KEY,
            name="Synthetic Trial rejection restart",
            description="Test-only lifecycle dimension.",
            data_shape="synthetic time-indexed observations",
            evidence_refs=(ObjectRef(object_id=trial_evidence.object_id, revision=1),),
            why_existing_dimensions_are_insufficient="Isolated synthetic lifecycle axis.",
            continuity_rationale="Test only.",
            user_value_rationale="No user value is asserted.",
            maintenance_cost_rationale="Temporary SQLite only.",
            confidence=0.5,
            update_method="synthetic",
            expected_value="exercise Trial -> Rejected after restart",
        ),
        proposed_at=NOW + timedelta(minutes=3),
    )
    dimension_id = proposal.dimension_id
    trial = _transition(
        service, dimension_id, 1, DimensionLifecycle.TRIAL,
        trial_evidence, 4, "Synthetic: enter Trial.",
    )
    assert trial.new_revision == 2

    del service, index, store
    store, index, service = _open(db)
    current = service.find_by_key(KEY)
    assert current.object_id == dimension_id
    assert current.revision == 2
    assert current.lifecycle is DimensionLifecycle.TRIAL

    rejected = _transition(
        service, dimension_id, 2, DimensionLifecycle.REJECTED,
        rejection_evidence, 5, "Synthetic: independent review rejects Trial dimension.",
    )
    assert rejected.new_revision == 3
    assert rejected.new_lifecycle == DimensionLifecycle.REJECTED.value

    del service, index, store
    store, index, service = _open(db)
    assert [
        store.get_payload(dimension_id, revision=i)["lifecycle"]
        for i in (1, 2, 3)
    ] == ["candidate", "trial", "rejected"]

    definition = store.get_payload(dimension_id)
    history = definition["metadata"]["lifecycle_history"]
    assert [(item["from"], item["to"]) for item in history] == [
        ("candidate", "trial"),
        ("trial", "rejected"),
    ]
    assert history[1]["reason"] == "Synthetic: independent review rejects Trial dimension."
    assert history[1]["changed_at"] == (NOW + timedelta(minutes=5)).isoformat()
    assert history[1]["evidence_set_ref"] == {
        "object_id": rejected.evidence_set_id,
        "revision": 1,
    }
    assert history[1]["related_dimension_refs"] == []

    for evidence_id, source in (
        (trial.evidence_set_id, trial_evidence),
        (rejected.evidence_set_id, rejection_evidence),
    ):
        evidence = store.get_payload(evidence_id)
        assert evidence["subject_id"] == OWNER
        assert evidence["member_refs"] == [
            {"object_id": source.object_id, "revision": 1}
        ]
        edges = [
            row for row in store.list_payloads(object_type=ObjectType.DEPENDENCY)
            if row.get("dependency_ref") == {"object_id": evidence_id, "revision": 1}
            and row.get("dependent_ref") in (
                {"object_id": dimension_id, "revision": 2},
                {"object_id": dimension_id, "revision": 3},
            )
        ]
        assert len(edges) == 1
        assert edges[0]["subject_id"] == OWNER

    visible = service.current_dimensions(include_terminal=True)
    assert [(item.object_id, item.revision, item.lifecycle) for item in visible] == [
        (dimension_id, 3, DimensionLifecycle.REJECTED)
    ]
    assert service.current_dimensions(include_terminal=False) == ()
    found = service.find_by_key(KEY)
    assert found.revision == 3
    assert found.lifecycle is DimensionLifecycle.REJECTED

    world_before = store.current_world_revision()
    evidence_before = store.list_payloads(object_type=ObjectType.EVIDENCE_SET)
    dependencies_before = store.list_payloads(object_type=ObjectType.DEPENDENCY)
    for target in (DimensionLifecycle.TRIAL, DimensionLifecycle.ACTIVE):
        with pytest.raises(ValueError, match="illegal dimension lifecycle transition"):
            service.transition(
                DimensionTransitionRequest(
                    dimension_ref=ObjectRef(object_id=dimension_id, revision=3),
                    new_lifecycle=target,
                    reason="Synthetic forbidden reopening after rejection.",
                    evidence_refs=(ObjectRef(object_id=rejection_evidence.object_id, revision=1),),
                ),
                changed_at=NOW + timedelta(minutes=6),
            )
        assert store.current_world_revision() == world_before
        assert store.list_payloads(object_type=ObjectType.EVIDENCE_SET) == evidence_before
        assert store.list_payloads(object_type=ObjectType.DEPENDENCY) == dependencies_before

    handler_calls = []

    def forbidden_handler(prepared):
        handler_calls.append(prepared)
        raise AssertionError("Rejected dimension must not reach Summary generation")

    scheduler = MultiScaleSummaryScheduler(
        store=store,
        index=index,
        summary_handler=forbidden_handler,
        subject_id=OWNER,
    )
    assert KEY not in scheduler.active_dimensions()
    result = scheduler.run_due(
        now=NOW + timedelta(days=2),
        scales=(SummaryScale.DAY,),
        max_jobs=8,
        dimensions=(KEY,),
    )
    assert result.attempted_jobs == ()
    assert result.commits == ()
    assert handler_calls == []
