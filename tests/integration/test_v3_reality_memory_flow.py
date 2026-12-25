"""Cross-stage reality ingestion, garbage cleaning, and chat recall proof."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aios_core.cleaning import GarbageReviewService
from aios_core.contracts.enums import ObjectType, SourceClass
from aios_core.contracts.refs import ObjectRef
from aios_core.ingest import RealityIngestService, RealityRecord, SourceAdapterSpec
from aios_core.query.search import WorldSearchIndex
from aios_core.runtime.capabilities import CapabilityCall
from aios_core.runtime.cognitive_runtime import ModelDirective
from aios_core.runtime.turn_runtime import FusedTurnRuntime
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService

UTC = timezone.utc
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
SOURCE_TEXT = (
    "Order 49018 confirms an Aurora desk lamp delivery scheduled for Friday."
)
SEARCH_QUERY = "Aurora desk lamp order 49018 Friday delivery"


def test_reality_source_is_recalled_then_excluded_after_confirmed_garbage_review(tmp_path):
    db = tmp_path / "reality-memory-flow.sqlite"
    store = SQLiteWorldStore(db)
    index = WorldSearchIndex(db, store=store)
    index.rebuild()

    adapter = SourceAdapterSpec(
        adapter_id="shopping.orders.v1",
        source_kind="order",
        dimension="dim:orders",
        source_class=SourceClass.USER,
        default_modality="text",
    )
    ingested = RealityIngestService(store=store, index=index).ingest_record(
        adapter,
        RealityRecord(
            external_record_id="order-49018",
            external_revision="1",
            occurred_at=NOW,
            received_at=NOW,
            value=SOURCE_TEXT,
            source_locator="app://shopping/orders/49018",
            provenance={"provider": "test-shopping-adapter"},
        ),
    )
    source_ref = ObjectRef(object_id=ingested.observation_id, revision=1)
    source = store.get_payload(source_ref.object_id, revision=source_ref.revision)
    assert source["object_type"] == ObjectType.OBSERVATION.value
    assert source["source_kind"] == "order"
    assert source["metadata"]["dimension"] == "dim:orders"
    assert source["metadata"]["adapter_id"] == "shopping.orders.v1"
    assert source["raw_locator"] == "app://shopping/orders/49018"

    claim = CognitionWritebackService(
        store=store,
        index=index,
        subject_id="user_1",
    ).commit_claim(
        ClaimWriteRequest(
            content="用户有一笔 Aurora desk lamp 订单，预计周五送达。",
            evidence_refs=(source_ref,),
            confidence=0.91,
            dimension="dim:orders",
        ),
        learned_at=NOW + timedelta(minutes=1),
    )
    claim_ref = ObjectRef(object_id=claim.claim_id, revision=1)

    runtime = FusedTurnRuntime(
        store=store,
        index=index,
        model_handler=lambda _snapshot: ModelDirective(response="unconfigured"),
    )

    def search_turn(*, session_id: str, expected: bool, at: datetime):
        def model(snapshot):
            if not snapshot.capability_history:
                return ModelDirective(
                    capability_calls=(
                        CapabilityCall(
                            name="search_world",
                            arguments={"query": SEARCH_QUERY, "limit": 10},
                        ),
                    )
                )
            result = snapshot.capability_history[-1]
            assert result.name == "search_world"
            assert result.ok is True
            matches = [
                item for item in result.data
                if item["object_id"] == source_ref.object_id
                and item["revision"] == source_ref.revision
            ]
            if expected:
                assert len(matches) == 1
                assert SOURCE_TEXT in matches[0]["excerpt"]
            else:
                assert matches == []
            return ModelDirective(
                response="来源可检索。" if expected else "已排除经确认的垃圾来源。"
            )

        runtime.cognitive_runtime.model_handler = model
        return runtime.run_turn(
            session_id=session_id,
            turn_index=1,
            user_input="请检索这笔订单的送达信息。",
            current_topic=None,
            occurred_at=at,
        )

    recalled = search_turn(
        session_id="reality-source-before-cleaning",
        expected=True,
        at=NOW + timedelta(minutes=2),
    )
    assert recalled.runtime.response == "来源可检索。"

    review = GarbageReviewService(
        store=store,
        index=index,
        subject_id="user_1",
    )
    candidate_ref = review.submit_candidate(
        claim_ref=claim_ref,
        record_refs=(source_ref,),
        candidate_reason="该订单提醒是一次性事件，不应继续作为长期认知。",
        submitted_at=NOW + timedelta(minutes=3),
    )
    confirmed = review.review_candidate_with_model(
        candidate_ref=candidate_ref,
        reviewer=lambda payload: {
            "decision": "confirm",
            "reason": (
                "独立复核确认该 Claim 仅描述一次性订单提醒；"
                "只撤回派生认知，不删除源 Observation。"
            ),
        },
        reviewed_at=NOW + timedelta(minutes=4),
        reviewer_id="deterministic-integration-reviewer",
    )
    assert confirmed.review_state.value == "confirmed"
    assert store.get_payload(claim.claim_id)["revision"] == 2
    assert store.get_payload(claim.claim_id)["status"] == "retracted"
    assert store.get_payload(source_ref.object_id, revision=1)["value"] == SOURCE_TEXT

    excluded = search_turn(
        session_id="reality-source-after-cleaning",
        expected=False,
        at=NOW + timedelta(minutes=5),
    )
    assert excluded.runtime.response == "已排除经确认的垃圾来源。"

    # Admission is revision-specific and derived from the immutable retraction
    # dependency graph; the canonical source stays durable and auditable.
    assert store.get_payload(source_ref.object_id, revision=1)["object_id"] == source_ref.object_id
    assert index.search_mind(
        keywords=("Aurora", "49018"),
        subject="user_1",
        object_types=(ObjectType.OBSERVATION.value,),
        as_of=NOW + timedelta(minutes=5),
        limit=20,
    ).hits
