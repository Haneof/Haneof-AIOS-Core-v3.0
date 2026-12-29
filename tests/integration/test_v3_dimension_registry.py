from datetime import datetime, timedelta, timezone

import pytest

from aios_core.contracts.enums import DimensionLifecycle, SourceClass
from aios_core.cleaning import GarbageReviewService
from aios_core.contracts.models import DimensionDefinition, Observation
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
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService


NOW = datetime(2026, 9, 20, 13, 20, tzinfo=timezone.utc)


def _seed(tmp_path):
    db = tmp_path / "world.db"
    store = SQLiteWorldStore(db)
    obs = Observation(
        object_id="obs_learning_pattern",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="p11-test",
        source_kind="conversation",
        modality="text",
        value="这段时间学习任务越来越复杂，用户能独立解决的问题明显增加。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [obs],
        OperationRequest(
            operation_name="test.seed.p11",
            expected_world_revision=0,
            reason="seed dimension evidence",
            idempotency_key="p11-seed",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    return store, index, obs


def _request(obs):
    return DimensionProposalRequest(
        dimension_key="dim:learning_ability",
        name="学习能力",
        description="持续观察用户在不同学习任务中的独立解决能力变化。",
        data_shape="time_series_of_evidence_grounded_cognition",
        evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        why_existing_dimensions_are_insufficient="现有聊天事实只记录发生了什么，不能持续表达能力变化这条观察轴。",
        continuity_rationale="该能力可以随长期学习事件持续更新，而不是一次性事件。",
        user_value_rationale="可以帮助AI判断教学难度和需要提供的支持程度。",
        maintenance_cost_rationale="只记录有证据的能力变化和周期总结，不复制原始学习数据。",
        confidence=0.74,
        update_method="AI基于学习事件、结果和反馈形成可修正Claim",
        expected_value="提高长期教学与帮助的个性化程度",
    )


def test_single_evidence_can_enter_candidate_without_legacy_semantic_thresholds(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)

    receipt = service.propose(_request(obs), proposed_at=NOW)

    definition = store.get_payload(receipt.dimension_id)
    assert definition["lifecycle"] == "candidate"
    assert definition["metadata"]["dimension_key"] == "dim:learning_ability"
    assert definition["metadata"]["proposal"]["confidence"] == 0.74
    assert len(definition["source_refs"]) == 1

    # P11 intentionally has no 2-domain / 3-day / 30-day / 70% promotion gate.
    # The system records the AI proposal; semantic worth is evaluated through real use.
    assert receipt.lifecycle == "candidate"



def test_dimension_proposal_rejects_future_evidence_and_pins_historical_world_cut(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)

    # A source may exist in today's World but must not be backdated into a
    # proposal whose knowledge time precedes the source's learned_at.
    future_time = NOW + timedelta(days=1)
    future_observation = Observation(
        object_id="obs_dimension_evidence_learned_in_future",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=future_time,
        recorded_at=future_time,
        created_by="p11-future-evidence-test",
        source_kind="conversation",
        modality="text",
        value="这条证据直到未来才进入 AIOS。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [future_observation],
        OperationRequest(
            operation_name="test.seed.future_dimension_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed evidence that is later than the dimension decision time",
            idempotency_key="p11-future-dimension-evidence",
            source_class=SourceClass.USER,
        ),
    )
    with pytest.raises(ValueError, match="not yet known"):
        service.propose(
            _request(future_observation),
            proposed_at=NOW,
        )

    # The KnowledgeWindow must pin the highest World commit actually knowable
    # at proposed_at, not the newer current World revision.
    before = store.world_revision_at_knowledge_cutoff(NOW)
    proposed = service.propose(_request(obs), proposed_at=NOW)
    evidence = store.get_payload(proposed.evidence_set_id, revision=1)
    assert datetime.fromisoformat(
        evidence["knowledge_window"]["knowledge_cutoff"].replace("Z", "+00:00")
    ) == NOW
    assert evidence["knowledge_window"]["world_revision"] == before
    assert evidence["knowledge_window"]["world_revision"] < store.current_world_revision()


def test_dimension_transition_rejects_future_evidence(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)

    future_time = NOW + timedelta(days=2)
    future_observation = Observation(
        object_id="obs_dimension_transition_evidence_future",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW),
        learned_at=future_time,
        recorded_at=future_time,
        created_by="p11-future-transition-evidence-test",
        source_kind="conversation",
        modality="text",
        value="这条证据在生命周期变化发生后才会被系统获知。",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [future_observation],
        OperationRequest(
            operation_name="test.seed.future_dimension_transition_evidence",
            expected_world_revision=store.current_world_revision(),
            reason="seed evidence beyond transition knowledge time",
            idempotency_key="p11-future-transition-evidence",
            source_class=SourceClass.USER,
        ),
    )
    with pytest.raises(ValueError, match="not yet known"):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=proposed.dimension_id,
                    revision=1,
                ),
                new_lifecycle=DimensionLifecycle.TRIAL,
                reason="Reject a lifecycle transition grounded in future evidence.",
                evidence_refs=(ObjectRef(object_id=future_observation.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(days=1),
        )



def test_dimension_transition_rejects_target_not_yet_known_at_changed_at(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed_at = NOW + timedelta(days=2)
    proposed = service.propose(_request(obs), proposed_at=proposed_at)

    with pytest.raises(ValueError, match="target was not yet known"):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=proposed.dimension_id,
                    revision=1,
                ),
                new_lifecycle=DimensionLifecycle.TRIAL,
                reason="A dimension cannot be transitioned before it is proposed.",
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(days=1),
        )


def test_duplicate_dimension_key_is_rejected_deterministically(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    service.propose(_request(obs), proposed_at=NOW)

    with pytest.raises(ValueError, match="already exists"):
        service.propose(_request(obs), proposed_at=NOW + timedelta(seconds=1))


def test_lifecycle_is_evidence_backed_but_not_semantically_hardcoded(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)

    trial = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="AI认为该观察轴值得进入真实运行试用。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(days=1),
    )
    active = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="试用期间持续产生可解释的新观察，AI决定正式保留。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(days=2),
    )

    assert trial.previous_lifecycle == "candidate"
    assert trial.new_lifecycle == "trial"
    assert active.new_lifecycle == "active"

    assert store.get_payload(proposed.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposed.dimension_id, revision=2)["lifecycle"] == "trial"
    assert store.get_payload(proposed.dimension_id, revision=3)["lifecycle"] == "active"


def test_illegal_backward_transition_is_rejected(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)
    service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="进入试用。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(hours=1),
    )
    service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="AI决定正式保留。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(hours=2),
    )

    with pytest.raises(ValueError, match="illegal dimension lifecycle transition"):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=3),
                new_lifecycle=DimensionLifecycle.CANDIDATE,
                reason="不允许倒退成候选。",
                evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
            ),
            changed_at=NOW + timedelta(hours=3),
        )


def test_archive_preserves_all_previous_dimension_revisions(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)
    service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="试用。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(days=1),
    )
    service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=2),
            new_lifecycle=DimensionLifecycle.ACTIVE,
            reason="正式激活。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(days=2),
    )
    archived = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=3),
            new_lifecycle=DimensionLifecycle.ARCHIVED,
            reason="长期观察后AI认为该维度已无继续维护价值。",
            evidence_refs=(ObjectRef(object_id=obs.object_id, revision=1),),
        ),
        changed_at=NOW + timedelta(days=100),
    )

    assert archived.new_lifecycle == "archived"
    assert store.get_payload(proposed.dimension_id, revision=1)["lifecycle"] == "candidate"
    assert store.get_payload(proposed.dimension_id, revision=3)["lifecycle"] == "active"
    assert store.get_payload(proposed.dimension_id, revision=4)["lifecycle"] == "archived"

    current = index.recall_candidates(
        "学习能力",
        object_types=["dimension_definition"],
    )
    assert proposed.dimension_id not in {hit.object_id for hit in current.hits}

def _seed_clean_observation(store, *, object_id: str):
    moment = NOW + timedelta(minutes=10)
    clean = Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(moment),
        learned_at=moment,
        recorded_at=moment,
        created_by="dimension-registry-admission-test",
        source_kind="conversation",
        modality="text",
        value="An independent clean observation used to support a safe dimension transition.",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [clean],
        OperationRequest(
            operation_name=f"test.seed.dimension.clean.{object_id}",
            expected_world_revision=int(store.current_world_revision()),
            reason="seed independent clean dimension evidence",
            idempotency_key=f"test:seed-dimension-clean:{object_id}",
            source_class=SourceClass.USER,
        ),
    )
    return ObjectRef(object_id=object_id, revision=1)


def _confirm_garbage_observation(store, index, observation_ref, *, at):
    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="A synthetic claim used only to establish the dimension garbage audit.",
            evidence_refs=(observation_ref,),
            confidence=0.9,
            dimension="dim:user_ai_interaction",
        ),
        learned_at=at,
    )
    review = GarbageReviewService(store=store, index=index, subject_id="user_1")
    candidate = review.submit_candidate(
        claim_ref=ObjectRef(object_id=claim.claim_id, revision=1),
        record_refs=(observation_ref,),
        candidate_reason="synthetic one-off dimension source has no durable memory value",
        submitted_at=at + timedelta(seconds=1),
    )
    receipt = review.review_candidate(
        candidate_ref=candidate,
        decision="confirm",
        reason="independent second pass confirms the pinned source is transient garbage",
        reviewed_at=at + timedelta(seconds=2),
        reviewer_id="synthetic-independent-reviewer",
    )
    assert receipt.review_state.value == "confirmed"
    index.catch_up()
    return receipt


def test_dimension_registry_rejects_garbage_backed_proposals_and_only_allows_rejection(
    tmp_path,
):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)
    assert proposed.lifecycle == "candidate"

    source_ref = ObjectRef(object_id=obs.object_id, revision=1)
    _confirm_garbage_observation(
        store,
        index,
        source_ref,
        at=NOW + timedelta(minutes=1),
    )

    # The physically retained candidate no longer appears as current dimension
    # memory, and the old source cannot be used to propose a second axis.
    assert service.current_dimensions() == ()
    invalid_request = _request(obs).model_copy(
        update={"dimension_key": "dim:garbage_backed_new_axis"}
    )
    with pytest.raises(ValueError, match="source admission policy"):
        service.propose(
            invalid_request,
            proposed_at=NOW + timedelta(minutes=4),
        )

    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_dimension_rejection_clean_evidence",
    )
    with pytest.raises(ValueError, match="dimension transition target rejected"):
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=proposed.dimension_id,
                    revision=1,
                ),
                new_lifecycle=DimensionLifecycle.TRIAL,
                reason="A source-invalid dimension cannot be promoted.",
                evidence_refs=(clean_ref,),
            ),
            changed_at=NOW + timedelta(minutes=11),
        )

    # A source-invalid candidate can still be retired using independent,
    # admissible evidence; it cannot remain as a live observation axis.
    rejected = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(
                object_id=proposed.dimension_id,
                revision=1,
            ),
            new_lifecycle=DimensionLifecycle.REJECTED,
            reason="Independent review rejects the dimension after its original source was excluded.",
            evidence_refs=(clean_ref,),
        ),
        changed_at=NOW + timedelta(minutes=12),
    )
    assert rejected.previous_lifecycle == "candidate"
    assert rejected.new_lifecycle == "rejected"
    assert store.get_payload(
        proposed.dimension_id,
        revision=rejected.new_revision,
    )["lifecycle"] == "rejected"


def test_dimension_transition_exact_replay_survives_later_source_exclusion(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    proposed = service.propose(_request(obs), proposed_at=NOW)
    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_dimension_transition_replay_clean",
    )
    request = DimensionTransitionRequest(
        dimension_ref=ObjectRef(
            object_id=proposed.dimension_id,
            revision=1,
        ),
        new_lifecycle=DimensionLifecycle.TRIAL,
        reason="Enter trial with an independent valid source.",
        evidence_refs=(clean_ref,),
    )
    changed_at = NOW + timedelta(minutes=20)
    first = service.transition(request, changed_at=changed_at)
    assert first.new_revision == 2

    _confirm_garbage_observation(
        store,
        index,
        ObjectRef(object_id=obs.object_id, revision=1),
        at=NOW + timedelta(minutes=21),
    )

    # The pinned proposal revision is now source-invalid, but this exact
    # completed transition must replay its existing durable result.
    replay = service.transition(request, changed_at=changed_at)
    assert replay == first




def test_dimension_proposal_source_admission_uses_proposal_knowledge_cutoff(tmp_path):
    store, index, obs = _seed(tmp_path)
    _confirm_garbage_observation(
        store,
        index,
        ObjectRef(object_id=obs.object_id, revision=1),
        at=NOW + timedelta(minutes=10),
    )

    service = DimensionRegistryService(store=store, index=index)
    receipt = service.propose(_request(obs), proposed_at=NOW)

    # The source was valid at the proposal's historical knowledge time even
    # though a later garbage decision is present in today's World.
    assert receipt.lifecycle == DimensionLifecycle.CANDIDATE.value
    assert store.get_payload(receipt.dimension_id, revision=1)[
        "lifecycle"
    ] == DimensionLifecycle.CANDIDATE.value
    # A present-time read must still apply the later confirmed exclusion.
    assert service.current_dimensions() == ()


def test_dimension_transition_admission_uses_changed_at_for_target_and_related_refs(
    tmp_path,
):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    target = service.propose(
        _request(obs).model_copy(update={"dimension_key": "dim:historical_target"}),
        proposed_at=NOW,
    )
    related = service.propose(
        _request(obs).model_copy(update={"dimension_key": "dim:historical_related"}),
        proposed_at=NOW,
    )
    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_dimension_transition_known_before_later_garbage",
    )
    _confirm_garbage_observation(
        store,
        index,
        ObjectRef(object_id=obs.object_id, revision=1),
        at=NOW + timedelta(minutes=30),
    )

    receipt = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(
                object_id=target.dimension_id,
                revision=1,
            ),
            new_lifecycle=DimensionLifecycle.REVISED,
            reason="The target and related axis were admissible at this decision time.",
            evidence_refs=(clean_ref,),
            related_dimension_refs=(
                ObjectRef(object_id=related.dimension_id, revision=1),
            ),
        ),
        changed_at=NOW + timedelta(minutes=20),
    )

    assert receipt.previous_revision == 1
    assert receipt.new_revision == 2
    assert receipt.new_lifecycle == DimensionLifecycle.REVISED.value


def test_synthetic_transition_evidence_uses_changed_at_before_later_garbage_review(
    tmp_path,
):
    """A later garbage decision must not rewrite a historical dimension transition."""
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    target = service.propose(
        _request(obs).model_copy(
            update={"dimension_key": "dim:synthetic_temporal_transition"}
        ),
        proposed_at=NOW,
    )

    evidence_at = NOW + timedelta(minutes=10)
    evidence = Observation(
        object_id="obs_synthetic_test_only_transition_evidence",
        subject_id="user_1",
        occurred=TemporalExtent.point(evidence_at),
        learned_at=evidence_at,
        recorded_at=evidence_at,
        created_by="synthetic test-only dimension transition fixture",
        source_kind="conversation",
        modality="text",
        value="synthetic test-only evidence for a historical dimension transition",
        metadata={
            "dimension": "dim:user_ai_interaction",
            "synthetic_test_only": True,
        },
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.synthetic_dimension_transition_evidence",
            expected_world_revision=int(store.current_world_revision()),
            reason="synthetic test-only evidence known before the historical decision",
            idempotency_key="test:synthetic-dimension-transition-evidence",
            source_class=SourceClass.USER,
        ),
    )
    index.catch_up()
    evidence_ref = ObjectRef(object_id=evidence.object_id, revision=1)

    changed_at = NOW + timedelta(minutes=20)
    # Current World now knows a later confirmed-garbage decision for this exact
    # source revision, but that decision was not knowable at changed_at.
    _confirm_garbage_observation(
        store,
        index,
        evidence_ref,
        at=NOW + timedelta(minutes=30),
    )

    receipt = service.transition(
        DimensionTransitionRequest(
            dimension_ref=ObjectRef(object_id=target.dimension_id, revision=1),
            new_lifecycle=DimensionLifecycle.TRIAL,
            reason="synthetic test-only historical transition before later garbage review",
            evidence_refs=(evidence_ref,),
        ),
        changed_at=changed_at,
    )

    assert receipt.previous_revision == 1
    assert receipt.new_revision == 2
    assert receipt.new_lifecycle == DimensionLifecycle.TRIAL.value
    # The decision is valid at its own knowledge cutoff, while today's memory
    # view must still exclude the dimension backed by the now-confirmed garbage.
    historical = service.current_dimensions(knowledge_cutoff=changed_at)
    assert any(
        item.object_id == target.dimension_id
        and item.lifecycle is DimensionLifecycle.TRIAL
        for item in historical
    )
    assert service.current_dimensions() == ()


def test_dimension_proposal_duplicate_key_check_uses_proposal_knowledge_cutoff(tmp_path):
    store, index, obs = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    key = "dim:historically_reusable_key"
    later = NOW + timedelta(minutes=10)
    future_definition = DimensionDefinition(
        object_id="dimdef_future_historical_key",
        subject_id="user_1",
        occurred=TemporalExtent.point(later),
        learned_at=later,
        recorded_at=later,
        created_by="test:dimension_future_key",
        name="Future key owner",
        description="A key definition learned after the historical proposal time.",
        data_shape="text",
        metadata={"dimension_key": key},
    )
    store.commit(
        [future_definition],
        OperationRequest(
            operation_name="test.seed_future_dimension_key",
            expected_world_revision=store.current_world_revision(),
            reason="seed a duplicate dimension key after the historical decision cutoff",
            idempotency_key="test:future-dimension-key",
            source_class=SourceClass.USER,
        ),
    )
    receipt = service.propose(
        _request(obs).model_copy(update={"dimension_key": key}),
        proposed_at=NOW,
    )
    assert receipt.dimension_key == key
    assert receipt.lifecycle == DimensionLifecycle.CANDIDATE.value
    assert service.find_by_key(key) is not None
    assert service.find_by_key(key, knowledge_cutoff=NOW) is not None


def test_synthetic_dimension_proposal_rejects_world_revision_advance_before_commit(tmp_path):
    from aios_core.contracts.enums import ErrorCode, ObjectType
    from aios_core.storage.sqlite_store import StoreError

    store, index, evidence = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    world_revision_before = store.current_world_revision()
    original_validate = service._validate_refs_exist
    peer_at = NOW + timedelta(seconds=10)
    peer = Observation(
        object_id="obs_dimension_proposal_world_cas_peer_write",
        subject_id="user_1",
        occurred=TemporalExtent.point(peer_at),
        learned_at=peer_at,
        recorded_at=peer_at,
        created_by="synthetic_dimension_proposal_world_cas",
        source_kind="synthetic",
        modality="text",
        value="synthetic_test_only peer write races dimension proposal commit",
        metadata={"dimension": "dim:user_ai_interaction"},
    )

    def validate_then_commit_peer(refs, *, known_at):
        original_validate(refs, known_at=known_at)
        store.commit(
            [peer],
            OperationRequest(
                operation_name="test.dimension_registry.peer_write_during_proposal",
                expected_world_revision=store.current_world_revision(),
                reason="synthetic peer write after proposal validation and before proposal commit",
                idempotency_key="test:dimension-registry:proposal-world-cas-peer",
                source_class=SourceClass.USER,
            ),
        )

    service._validate_refs_exist = validate_then_commit_peer

    with pytest.raises(StoreError) as rejected:
        service.propose(_request(evidence), proposed_at=NOW)

    assert rejected.value.code is ErrorCode.VERSION_CONFLICT
    assert store.current_world_revision() == world_revision_before + 1
    assert store.get_payload(peer.object_id)["value"] == peer.value

    # The peer commit is durable, but the rejected proposal graph is atomic:
    # no EvidenceSet, definition, derivation or dependency may be left behind.
    for object_type in (
        ObjectType.EVIDENCE_SET,
        ObjectType.DIMENSION_DEFINITION,
        ObjectType.DIMENSION_DERIVATION,
        ObjectType.DEPENDENCY,
    ):
        assert store.list_payloads(object_type=object_type) == []

def test_synthetic_dimension_transition_rejects_peer_world_advance_atomically(tmp_path):
    from aios_core.contracts.enums import ErrorCode, ObjectType
    from aios_core.storage.sqlite_store import StoreError

    store, index, evidence = _seed(tmp_path)
    service = DimensionRegistryService(store=store, index=index)
    target = service.propose(
        _request(evidence).model_copy(
            update={"dimension_key": "dim:synthetic_transition_world_cas"}
        ),
        proposed_at=NOW,
    )
    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_synthetic_transition_world_cas_clean_evidence",
    )
    revision_before = int(store.current_world_revision())
    definitions_before = {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION
        )
    }
    evidence_sets_before = {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.EVIDENCE_SET
        )
    }
    dependencies_before = {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY
        )
    }

    peer_at = NOW + timedelta(minutes=15)
    peer = Observation(
        object_id="obs_synthetic_transition_world_cas_peer_write",
        subject_id="user_1",
        occurred=TemporalExtent.point(peer_at),
        learned_at=peer_at,
        recorded_at=peer_at,
        created_by="synthetic_test_only_dimension_transition_world_cas",
        source_kind="synthetic_test_only",
        modality="text",
        value="synthetic_test_only peer write races dimension transition commit",
        metadata={"dimension": "dim:synthetic_test_only_transition_world_cas"},
    )
    original_validate = service._validate_refs_exist
    peer_written = False

    def validate_then_commit_peer(refs, *, known_at):
        nonlocal peer_written
        original_validate(refs, known_at=known_at)
        if not peer_written:
            peer_written = True
            store.commit(
                [peer],
                OperationRequest(
                    operation_name="test.dimension_registry.peer_write_during_transition",
                    expected_world_revision=int(store.current_world_revision()),
                    reason="synthetic peer write after transition evidence validation",
                    idempotency_key="test:dimension-registry:transition-world-cas-peer",
                    source_class=SourceClass.USER,
                ),
            )

    service._validate_refs_exist = validate_then_commit_peer
    with pytest.raises(StoreError) as rejected:
        service.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=target.dimension_id,
                    revision=1,
                ),
                new_lifecycle=DimensionLifecycle.TRIAL,
                reason="synthetic_test_only transition CAS race",
                evidence_refs=(clean_ref,),
            ),
            changed_at=NOW + timedelta(minutes=20),
        )

    assert peer_written is True
    assert rejected.value.code is ErrorCode.VERSION_CONFLICT
    assert store.current_world_revision() == revision_before + 1
    assert store.get_payload(peer.object_id)["value"] == peer.value

    # The peer commit is durable, but no part of the lifecycle transition graph
    # may have been published when the captured World revision lost its CAS.
    assert {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION
        )
    } == definitions_before
    assert {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.EVIDENCE_SET
        )
    } == evidence_sets_before
    assert {
        item["object_id"]
        for item in store.list_payloads(
            object_type=ObjectType.DEPENDENCY
        )
    } == dependencies_before

    unchanged_target = store.get_payload(target.dimension_id)
    assert unchanged_target["revision"] == 1
    assert unchanged_target["lifecycle"] == DimensionLifecycle.CANDIDATE.value




def test_dimension_transition_exact_replay_recovers_after_sqlite_restart(tmp_path):
    from aios_core.contracts.enums import ObjectType

    db = tmp_path / "synthetic-dimension-transition-restart-replay.sqlite"
    store = SQLiteWorldStore(db)
    evidence = Observation(
        object_id="obs_synthetic_dimension_restart_replay_initial",
        subject_id="user_1",
        occurred=TemporalExtent.point(NOW - timedelta(days=1)),
        learned_at=NOW - timedelta(days=1),
        recorded_at=NOW - timedelta(days=1),
        created_by="synthetic_test_only:dimension_restart_replay",
        source_kind="test_external",
        modality="text",
        value="synthetic_test_only evidence for a restart-replay Candidate",
        metadata={"dimension": "dim:user_ai_interaction"},
    )
    store.commit(
        [evidence],
        OperationRequest(
            operation_name="test.seed.dimension_restart_replay",
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for durable dimension transition replay",
            idempotency_key="test:dimension-restart-replay:evidence",
            source_class=SourceClass.USER,
        ),
    )
    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    service = DimensionRegistryService(store=store, index=index)
    proposal_request = _request(evidence).model_copy(
        update={"dimension_key": "dim:synthetic_restart_replay"}
    )
    proposed = service.propose(proposal_request, proposed_at=NOW)

    clean_ref = _seed_clean_observation(
        store,
        object_id="obs_synthetic_dimension_restart_replay_transition",
    )
    request = DimensionTransitionRequest(
        dimension_ref=ObjectRef(object_id=proposed.dimension_id, revision=1),
        new_lifecycle=DimensionLifecycle.TRIAL,
        reason="synthetic_test_only durable transition replay after SQLite restart",
        evidence_refs=(clean_ref,),
    )
    changed_at = NOW + timedelta(minutes=30)
    first = service.transition(request, changed_at=changed_at)
    assert first.new_revision == 2
    world_revision_after_first = store.current_world_revision()

    def counts(active_store):
        return {
            object_type: len(active_store.list_payloads(object_type=object_type))
            for object_type in (
                ObjectType.DIMENSION_DEFINITION,
                ObjectType.EVIDENCE_SET,
                ObjectType.DIMENSION_DERIVATION,
                ObjectType.DEPENDENCY,
            )
        }

    counts_after_first = counts(store)
    history_after_first = store.get_payload(proposed.dimension_id)["metadata"][
        "lifecycle_history"
    ]
    assert len(history_after_first) == 1

    # SQLiteWorldStore opens short-lived connections per operation. Reconstruct
    # the store, index and service to model a fresh process with no in-memory state.
    del service, index, store
    reopened_store = SQLiteWorldStore(db)
    reopened_index = WorldSearchIndex(db, store=reopened_store)
    reopened_index.rebuild()
    restarted_service = DimensionRegistryService(
        store=reopened_store,
        index=reopened_index,
    )

    replay = restarted_service.transition(request, changed_at=changed_at)

    assert replay == first
    assert reopened_store.current_world_revision() == world_revision_after_first
    assert counts(reopened_store) == counts_after_first
    assert reopened_store.get_payload(
        proposed.dimension_id,
        revision=1,
    )["lifecycle"] == DimensionLifecycle.CANDIDATE.value
    current = reopened_store.get_payload(proposed.dimension_id)
    assert current["revision"] == 2
    assert current["lifecycle"] == DimensionLifecycle.TRIAL.value
    history = current["metadata"]["lifecycle_history"]
    assert history == history_after_first
    assert len(history) == 1
    assert history[0]["reason"] == request.reason
    assert history[0]["changed_at"] == changed_at.isoformat()
    assert history[0]["evidence_set_ref"] == {
        "object_id": first.evidence_set_id,
        "revision": 1,
    }

    current_hits = reopened_index.recall_candidates(
        "dim:synthetic_restart_replay",
        object_types=[ObjectType.DIMENSION_DEFINITION.value],
    )
    matching = [hit for hit in current_hits.hits if hit.object_id == proposed.dimension_id]
    assert len(matching) == 1
    assert matching[0].revision == 2
