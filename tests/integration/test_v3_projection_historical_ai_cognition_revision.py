"""M6/M7 regression: historical ALL_DIMENSIONS views preserve prior AI cognition revisions."""

from datetime import datetime, timedelta, timezone

from aios_core.ai_world import AIWorldClaimRequest, AIWorldCognitionService, AIWorldDomain
from aios_core.contracts.enums import SourceClass
from aios_core.contracts.models import Observation
from aios_core.contracts.operations import OperationRequest
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore


BASE = datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc)
FIRST_KNOWN_AT = BASE + timedelta(hours=1)
LATE_SOURCE_KNOWN_AT = BASE + timedelta(hours=2)
REVISED_KNOWN_AT = BASE + timedelta(hours=3)
WINDOW_START = BASE - timedelta(minutes=1)
WINDOW_END = BASE + timedelta(days=1)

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


def _observation(object_id: str, *, value: str, learned_at: datetime) -> Observation:
    # The late source deliberately describes an earlier event but is learned later.
    return Observation(
        object_id=object_id,
        subject_id="user_1",
        occurred=TemporalExtent.point(BASE + timedelta(minutes=15)),
        learned_at=learned_at,
        recorded_at=learned_at,
        created_by="synthetic_historical_cognition_projection",
        source_kind="conversation",
        modality="text",
        value=value,
        metadata={"dimension": "dim:user_ai_interaction"},
    )


def _commit_source(store: SQLiteWorldStore, observation: Observation, operation_name: str):
    return store.commit(
        [observation],
        OperationRequest(
            operation_name=operation_name,
            expected_world_revision=store.current_world_revision(),
            reason="seed synthetic evidence for historical cognition projection",
            idempotency_key=operation_name,
            source_class=SourceClass.USER,
        ),
    )


def test_projection_distinguishes_historical_and_current_ai_user_understanding_after_revision(tmp_path):
    db = tmp_path / "historical-ai-cognition-projection.sqlite"
    store = SQLiteWorldStore(db)

    initial_source = _observation(
        "obs_projection_initial_support_001",
        value="[SYNTHETIC] initial support: user prefers concise status updates",
        learned_at=BASE,
    )
    _commit_source(store, initial_source, "test.projection.historical_cognition.initial_source")

    index = WorldSearchIndex(db, store=store)
    index.rebuild()
    cognition = AIWorldCognitionService(store=store, index=index)

    claim = cognition.commit(
        AIWorldClaimRequest(
            domain=AIWorldDomain.USER_UNDERSTANDING,
            statement="[SYNTHETIC] At the time, user appeared to prefer concise status updates.",
            evidence_refs=(ObjectRef(object_id=initial_source.object_id, revision=1),),
            confidence=0.64,
            scope_key="synthetic.communication.preference",
            valid_time=TemporalExtent.point(BASE + timedelta(minutes=15)),
        ),
        learned_at=FIRST_KNOWN_AT,
    )
    claim_id = claim.claim.claim_id
    first_world_revision = store.current_world_revision()
    initial_claim_payload = store.get_payload(claim_id, revision=1)
    assert _support_evidence_refs(store, initial_claim_payload) == [
        {"object_id": initial_source.object_id, "revision": 1}
    ]
    assert initial_claim_payload["counter_evidence_set_refs"] == []

    # The contradictory source refers to the same earlier event window but was
    # not learned until after the first cognition snapshot.
    late_counter_source = _observation(
        "obs_projection_late_counter_001",
        value="[SYNTHETIC] later correction: user explicitly requested detailed evidence and citations",
        learned_at=LATE_SOURCE_KNOWN_AT,
    )
    _commit_source(store, late_counter_source, "test.projection.historical_cognition.late_counter")
    index.catch_up()

    revised = cognition.revise(
        target_ref=ObjectRef(object_id=claim_id, revision=1),
        evidence_refs=(ObjectRef(object_id=initial_source.object_id, revision=1),),
        counter_evidence_refs=(ObjectRef(object_id=late_counter_source.object_id, revision=1),),
        replacement_statement="[SYNTHETIC] Later feedback corrected the earlier interpretation: user expects detailed evidence and citations.",
        reason="A later explicit user request contradicts the initial preference inference.",
        changed_at=REVISED_KNOWN_AT,
        confidence=0.91,
    )
    assert revised.new_revision == 2
    latest_claim_payload = store.get_payload(claim_id, revision=2)
    assert _support_evidence_refs(store, latest_claim_payload) == [
        {"object_id": initial_source.object_id, "revision": 1}
    ]
    assert len(latest_claim_payload["counter_evidence_set_refs"]) == 1
    counter_set_ref = latest_claim_payload["counter_evidence_set_refs"][0]
    counter_set = store.get_payload(
        counter_set_ref["object_id"],
        revision=counter_set_ref["revision"],
    )
    assert counter_set["counter_refs"] == [
        {"object_id": late_counter_source.object_id, "revision": 1}
    ]

    index.catch_up()
    projection_service = AllDimensionsProjectionService(store=store, index=index)
    projection_args = {
        "dimensions": ["dim:user_ai_interaction", "dim:ai_user_understanding"],
        "window_start": WINDOW_START,
        "window_end": WINDOW_END,
        "object_types": ("observation", "claim"),
    }

    historical = projection_service.project(
        **projection_args,
        as_of=FIRST_KNOWN_AT,
    )
    historical_observations = {
        item.object_id
        for item in historical.slices[0].items
        if item.object_type == "observation"
    }
    historical_claims = [
        item
        for item in historical.slices[1].items
        if item.object_id == claim_id
    ]
    assert historical_observations == {initial_source.object_id}
    assert len(historical_claims) == 1
    assert historical_claims[0].revision == 1
    assert historical_claims[0].text == initial_claim_payload["content"]
    assert historical.world_revision == first_world_revision

    current = projection_service.project(
        **projection_args,
        as_of=REVISED_KNOWN_AT,
    )
    current_observations = {
        item.object_id
        for item in current.slices[0].items
        if item.object_type == "observation"
    }
    current_claims = [
        item
        for item in current.slices[1].items
        if item.object_id == claim_id
    ]
    assert current_observations == {
        initial_source.object_id,
        late_counter_source.object_id,
    }
    assert len(current_claims) == 1
    assert current_claims[0].revision == 2
    assert current_claims[0].text == latest_claim_payload["content"]
    assert current.world_revision == store.world_revision_at_knowledge_cutoff(
        REVISED_KNOWN_AT
    )
    assert current.world_revision > historical.world_revision
