"""First runnable fused AIOS v3.0 turn loop.

Authorization provenance: PM-SEARCH-LIST-FIELDS-INDEX-001.

This module connects proactive recommendation, context assembly, model-driven
capabilities and unified-world conversation writeback. It is intentionally small:
advanced summaries, AI-self writeback and policy learning are layered on after this
vertical slice stays green.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping, Sequence

from aios_core.storage.idempotency import canonical_json_dumps
from aios_core.cleaning import GarbageReviewService
from aios_core.cleaning.admission import GarbageSourceAdmission

from .turn_execution import TurnExecutionStore

from aios_core.ai_world import (
    AI_SELF_SUBJECT_ID,
    AIWorldClaimRequest,
    AIWorldCognitionService,
    AIWorldDomain,
)
from aios_core.context.continuity import (
    ConversationContinuityService,
    RoundSummaryCommit,
    RoundSummaryRequest,
)
from aios_core.context.active_window import ActiveRollingWindow, ActiveTurn
from aios_core.context.budget_policy import resolve_context_budget_policy
from aios_core.context.controller import ContextController, ModelContextBundle
from aios_core.communication import CommunicationExperienceRequest, CommunicationExperienceService
from aios_core.communication.experience_tracker import ExperienceTracker
from aios_core.cognition.ai_self import AISelfMindTracker
from aios_core.curves.dimension_curve import DimensionCurveTracker
from aios_core.curves.provenance import (
    ai_self_memory_is_owned_by_user,
    dimension_curve_point_is_admissible,
)
from aios_core.cleaning.admission import AI_SELF_MAINTENANCE_DIMENSION
from aios_core.narrative.segmenter import NarrativeSegmenter
from aios_core.query.topic_associator import DynamicTopicAssociator
from aios_core.tools.proposal_pipeline import ToolProposalPipeline
from aios_core.dimensions import (
    DimensionProposalRequest,
    DimensionRegistryService,
    DimensionTransitionRequest,
)
from aios_core.events import EventDimensionService, EventTransitionRequest, EventWriteRequest
from aios_core.execution import (
    ActionProposalRequest,
    GoalCreateRequest,
    GoalTaskActionService,
    GoalTransitionRequest,
    TaskCreateRequest,
    TaskTransitionRequest,
)
from aios_core.ingest import RealityIngestService
from aios_core.ingest.conversation import (
    INTERACTION_DIMENSION,
    ConversationCommit,
    ConversationIngestor,
)
from aios_core.policy import (
    CognitionEvidencePolicy,
    CognitivePolicyCreateRequest,
    CognitivePolicyRegistry,
    CognitivePolicyUpdateRequest,
)
from aios_core.projections.all_dimensions import AllDimensionsProjectionService
from aios_core.query.search import PromptCardCheck, WorldSearchIndex, derive_dimension
from aios_core.query.vector_index import WorldVectorIndex
from aios_core.recommendation.proactive import (
    ProactiveMemoryRecommender,
    RecommendationBundle,
    RecommendationSnapshotUnavailable,
)
from aios_core.recommendation.topic_state import TopicState, TopicStateService
from aios_core.revision.service import ClaimRevisionRequest, CognitionRevisionService
from aios_core.review import (
    OperationExperienceRequest,
    PeriodicReviewRequest,
    PeriodicReviewService,
    ReviewSchedulePolicy,
    ReviewWakeReceipt,
)
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError
from aios_core.security.sensitive_input import (
    reject_credential_material,
    reject_credential_material_in_value,
)
from aios_core.summaries import (
    CognitiveDerivationScheduler,
    DimensionSummaryInput,
    MultiScaleSummaryScheduler,
    SummaryScale,
    SummaryScheduleResult,
)
from aios_core.summaries.dimension_summary import summary_window_is_within
from aios_core.writeback.cognition import ClaimWriteRequest, CognitionWritebackService
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import TemporalExtent, as_utc, canonical_utc_iso
from aios_core.contracts.enums import AttentionClass, ErrorCode, ObjectType, PolicyClass, UserReaction, WakeSource
from aios_core.wake import (
    AttentionRouter,
    AttentionSchedulingPolicy,
    AttentionWatchRequest,
    AttentionWatchService,
    NumericPredicate,
    Step0GateInput,
    Step0GateResult,
    WakeBus,
    WakeStateReceipt,
)
from aios_core.world_graph import (
    EntityProposalRequest,
    EntityRelationService,
    EntityRevisionRequest,
    RelationUpsertRequest,
)

from .background_attempt import (
    BackgroundModelAttempt,
    BackgroundModelAttemptStore,
    BackgroundModelExecutionInDoubt,
    BackgroundModelResponseStaging,
)
from .budget_gate import BackgroundBudgetDecision, BackgroundBudgetGate
from .capabilities import (
    CONTINUITY_WRITE_CAPABILITIES,
    CapabilityKind,
    CapabilityRegistry,
    CapabilitySpec,
    required_arguments,
)
from .cognitive_runtime import (
    CognitiveRuntime,
    ModelCallProvenance,
    ModelDirective,
    ModelHandler,
    ModelUsage,
    RecoveredModelResponse,
    RuntimeSnapshot,
    RuntimeTurnResult,
)
from .metering import ModelMeteringLedger
from .late_return import ExternalReturnObserver, LateReturnVerifier


class _ForeignOwnerReadDenied(ValueError):
    """Private denial marker for metadata-only inspection auditing."""


_AUTO_TOPIC = object()

class _KnowledgeCutoffStoreView:
    """Read-only temporal lens over the durable World store.

    Services using this view keep their existing parsing, subject isolation and
    revision semantics while every object lookup is constrained to one knowledge cut.
    """

    def __init__(self, store: SQLiteWorldStore, cutoff: datetime) -> None:
        self._store = store
        self._cutoff = as_utc(cutoff, "knowledge_cutoff")

    def get_payload(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["knowledge_cutoff"] = self._cutoff
        return self._store.get_payload(*args, **kwargs)

    def list_payloads(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        kwargs["knowledge_cutoff"] = self._cutoff
        return self._store.list_payloads(*args, **kwargs)

    def iter_latest_payloads(self, *args: Any, **kwargs: Any):
        kwargs["knowledge_cutoff"] = self._cutoff
        return self._store.iter_latest_payloads(*args, **kwargs)

    def get_payloads_for_ids(self, *args: Any, **kwargs: Any) -> dict[str, dict[str, Any]]:
        kwargs["knowledge_cutoff"] = self._cutoff
        return self._store.get_payloads_for_ids(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


_C14_COGNITIVE_SIDE_EFFECT_ALLOWLIST = frozenset(
    {
        "commit_claim",
        "commit_ai_world_claim",
        "revise_claim",
        "retract_claim",
    }
)
_C14_SEMANTIC_TERMINATIONS = frozenset({"responded", "silence"})

_LOGGER = logging.getLogger(__name__)


# The writes whose silent failure loses continuity. These are the capabilities the
# standing prompt instructions already tell the model to call; if their required
# argument names are not stated, the model has to invent them, and an invented
# argument name fails closed — nothing is persisted and the continuity anchor stays
# empty. Other side-effecting capabilities are left names-only: a wrong call there
# fails loudly inside the same turn and can be retried.
#
# The classification and the argument computation both live in ``capabilities`` so
# that the registry catalog (which the provider renders) and the cockpit copy (which
# only budgets) cannot disagree about them.
_CONTINUITY_WRITE_CAPABILITIES = CONTINUITY_WRITE_CAPABILITIES

# Long structural types are abbreviated only for display. The kernel still
# validates against the full schema; this is the prompt's shorthand, not the contract.
_ARGUMENT_TYPE_SHORTHANDS = {
    "array[{object_id:string,revision:integer}]": "[{object_id,revision}]",
    "{object_id:string,revision:integer}": "{object_id,revision}",
}


# Kept as a module-local alias: call sites and tests in this module predate the move
# to ``capabilities``, and one implementation is enough.
_required_arguments = required_arguments


def _normalize_statement(text: str) -> str:
    """Canonical form for comparing durable claims (T08 content-level dedup).

    Folds case, whitespace and punctuation so that byte-identical — or trivially
    re-punctuated — re-writes of the same fact compare equal. This is intentionally
    NOT semantic equality: it only stops a native-tools model from filling the world
    with duplicate copies of a fact it already persisted. CJK and alphanumeric runs
    survive; everything else is dropped.
    """
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


@dataclass(frozen=True, slots=True)
class FusedTurnResult:
    runtime: RuntimeTurnResult
    recommendation: RecommendationBundle
    context: ModelContextBundle
    conversation_commit: ConversationCommit
    continuity_summary_commits: tuple[RoundSummaryCommit, ...] = ()
    continuity_summary_error: str | None = None
    extracted_durable_facts: tuple[dict[str, Any], ...] = ()
    durable_fact_extraction_error: str | None = None


@dataclass(frozen=True, slots=True)
class TurnExecutionInspection:
    execution_id: str
    state: str
    recovery_disposition: str
    assistant_ref: ObjectRef | None
    model_attempts: tuple[BackgroundModelAttempt, ...] = ()
    retry_authorized: bool = False
    retry_count: int = 0
    reconciliation_evidence: str | None = None


@dataclass(frozen=True, slots=True)
class PeriodicReviewRunResult:
    request: PeriodicReviewRequest
    runtime: RuntimeTurnResult | None
    context: ModelContextBundle | None
    wake: ReviewWakeReceipt
    budget: BackgroundBudgetDecision | None = None


@dataclass(frozen=True, slots=True)
class WakeDispatchRunResult:
    wake_ref: ObjectRef
    runtime: RuntimeTurnResult | None
    context: ModelContextBundle | None
    step0: Step0GateResult
    wake: WakeStateReceipt
    delivery_response: str | None
    delivery_suppressed: bool
    delivery_observation_ref: ObjectRef | None = None


class FusedTurnRuntime:
    """Minimal vertical slice: world -> recall -> model -> world."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex,
        model_handler: ModelHandler,
        vector_index: WorldVectorIndex | None = None,
        subject_id: str = "user_1",
        context_controller: ContextController | None = None,
        recommendation_limit: int = 5,
        max_tool_rounds: int = 4,
        round_summary_handler: Callable[[RoundSummaryRequest], str] | None = None,
        dimension_summary_handler: Callable[[DimensionSummaryInput], str] | None = None,
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
        durable_fact_extractor: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
        recent_turn_limit: int = 8,
        summary_chunk_turns: int = 12,
        max_round_summaries_per_turn: int = 1,
        attention_scheduling_policy: AttentionSchedulingPolicy | None = None,
        late_return_verifier: LateReturnVerifier | None = None,
        external_return_observer: ExternalReturnObserver | None = None,
    ) -> None:
        if recent_turn_limit < 0:
            raise ValueError("recent_turn_limit must be >= 0")
        if summary_chunk_turns < 1:
            raise ValueError("summary_chunk_turns must be >= 1")
        if max_round_summaries_per_turn < 0:
            raise ValueError("max_round_summaries_per_turn must be >= 0")
        self.store = store
        self.index = index
        self.vector_index = vector_index
        self._foreign_owner_inspection_attempt_count = 0
        self._foreign_owner_inspection_audit: list[dict[str, str]] = []
        candidate_reviewer = getattr(model_handler, "review_garbage_candidate", None)
        self.garbage_review_reviewer = (
            candidate_reviewer if callable(candidate_reviewer) else None
        )
        self.subject_id = subject_id.strip()
        self._durable_source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )
        self._external_source_admission = source_admission

        def admit_memory_source_at(
            object_id: str,
            object_type: str,
            payload: dict[str, Any],
            *,
            knowledge_cutoff: datetime | None,
            allow_historical_claim_revision: bool = False,
        ) -> bool:
            if not self._durable_source_admission.is_admitted(
                object_id,
                object_type,
                payload,
                knowledge_cutoff=knowledge_cutoff,
                allow_historical_claim_revision=allow_historical_claim_revision,
            ):
                return False
            if not ai_self_memory_is_owned_by_user(
                self.store,
                object_id,
                object_type,
                payload,
                owner_user_id=self.subject_id,
                knowledge_cutoff=knowledge_cutoff,
            ):
                return False
            return (
                self._external_source_admission is None
                or bool(self._external_source_admission(object_id, object_type, payload))
            )

        def admit_memory_source(
            object_id: str,
            object_type: str,
            payload: dict[str, Any],
        ) -> bool:
            return admit_memory_source_at(
                object_id,
                object_type,
                payload,
                knowledge_cutoff=self._active_turn_time,
            )

        self._admit_memory_source_at = admit_memory_source_at
        self._admit_memory_source = admit_memory_source
        self.ingestor = ConversationIngestor(store, subject_id=self.subject_id)
        self.turn_executions = TurnExecutionStore(store.db_path)
        self.continuity = ConversationContinuityService(
            store=store,
            index=index,
            subject_id=self.subject_id,
        )
        self.round_summary_handler = round_summary_handler
        self.durable_fact_extractor = durable_fact_extractor
        self.recent_turn_limit = int(recent_turn_limit)
        self.summary_chunk_turns = int(summary_chunk_turns)
        self.max_round_summaries_per_turn = int(max_round_summaries_per_turn)
        self.attention_scheduling_policy = (
            attention_scheduling_policy or AttentionSchedulingPolicy()
        )
        if late_return_verifier is not None and not isinstance(
            late_return_verifier, LateReturnVerifier
        ):
            raise TypeError("late_return_verifier must be LateReturnVerifier")
        if external_return_observer is not None and late_return_verifier is None:
            raise ValueError(
                "external_return_observer requires a public late_return_verifier"
            )
        self.late_return_verifier = late_return_verifier
        self.external_return_observer = external_return_observer
        self.recommender = ProactiveMemoryRecommender(
            index=index,
            store=store,
            default_limit=recommendation_limit,
            vector_index=vector_index,
            source_admission=self._admit_memory_source,
        )
        self.topic_state = TopicStateService()
        self.context_controller = context_controller or ContextController()
        self.all_dimensions = AllDimensionsProjectionService(
            store=store,
            index=index,
            subject_id=subject_id,
            source_admission=self._admit_memory_source,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )
        self.evidence_policy = CognitionEvidencePolicy(
            store=store,
            index=index,
            subject_id=self.subject_id,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )
        self.writeback = CognitionWritebackService(
            store=store,
            index=index,
            subject_id=subject_id,
            evidence_policy=self.evidence_policy,
        )
        self.ai_world = AIWorldCognitionService(
            store=store,
            index=index,
            user_id=subject_id,
            evidence_policy=self.evidence_policy,
        )
        self.revision = CognitionRevisionService(
            store=store,
            index=index,
            subject_id=subject_id,
            evidence_subject_ids=(self.subject_id, self.ai_world.ai_subject_id),
            evidence_policy=self.evidence_policy,
        )
        self.world_graph = EntityRelationService(
            store=store,
            index=index,
            subject_id=subject_id,
        )
        self.dimensions = DimensionRegistryService(
            store=store,
            index=index,
            subject_id=subject_id,
            source_admission=self._durable_source_admission,
        )
        self.execution_world = GoalTaskActionService(
            store=store,
            index=index,
            subject_id=subject_id,
        )
        self.events = EventDimensionService(
            store=store,
            index=index,
            subject_id=subject_id,
            propagation_subject_ids=(self.subject_id, self.ai_world.ai_subject_id),
        )
        self.communication_experience = CommunicationExperienceService(
            store=store,
            index=index,
            subject_id=subject_id,
        )
        self.policies = CognitivePolicyRegistry(
            store=store,
            index=index,
            subject_id=subject_id,
        )
        self.dimension_summary_scheduler = (
            None
            if dimension_summary_handler is None
            else MultiScaleSummaryScheduler(
                store=store,
                index=index,
                summary_handler=dimension_summary_handler,
                subject_id=subject_id,
                source_subject_ids=(self.subject_id, self.ai_world.ai_subject_id),
                source_admission=source_admission,
                ai_self_owner_id=self.subject_id,
                # Resolve lazily because AISelfMindTracker is constructed below;
                # scheduler calls this only after runtime initialization.
                source_snapshot_guard=(
                    lambda: self.ai_self_tracker.reconcile_pending_rapport_snapshot()
                ),
            )
        )
        self.periodic_review = PeriodicReviewService(
            store=store,
            index=index,
            subject_id=self.subject_id,
        )
        self.wake_bus = WakeBus(
            store=store,
            index=index,
            subject_id=self.subject_id,
        )
        self.cognitive_derivation = CognitiveDerivationScheduler(
            store=store,
            index=index,
            wake_bus=self.wake_bus,
            subject_id=self.subject_id,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
            evidence_policy=self.evidence_policy,
        )
        self.attention_watches = AttentionWatchService(
            store=store,
            index=index,
            execution_world=self.execution_world,
            wake_bus=self.wake_bus,
            subject_id=self.subject_id,
            source_admission=self._admit_memory_source,
        )
        self.attention_router = AttentionRouter(
            store=store,
            wake_bus=self.wake_bus,
            subject_id=self.subject_id,
        )
        # User and AI Self have distinct private World owners. C14 summaries
        # therefore create owner-scoped Wakes; keep a matching bus/router for
        # each owner rather than trying to read an AI-self Wake through the
        # user-scoped WakeBus.
        self._wake_buses = {self.subject_id: self.wake_bus}
        self._attention_routers = {self.subject_id: self.attention_router}
        if AI_SELF_SUBJECT_ID != self.subject_id:
            ai_self_wake_bus = WakeBus(
                store=store,
                index=index,
                subject_id=AI_SELF_SUBJECT_ID,
            )
            self._wake_buses[AI_SELF_SUBJECT_ID] = ai_self_wake_bus
            self._attention_routers[AI_SELF_SUBJECT_ID] = AttentionRouter(
                store=store,
                wake_bus=ai_self_wake_bus,
                subject_id=AI_SELF_SUBJECT_ID,
            )
        self.background_model_attempts = BackgroundModelAttemptStore(store)
        self.metering = ModelMeteringLedger(store)
        self.background_budget_gate = BackgroundBudgetGate(
            store=store,
            subject_id=self.subject_id,
            metering_ledger=self.metering,
        )
        self._background_budget_gates = {self.subject_id: self.background_budget_gate}
        if AI_SELF_SUBJECT_ID != self.subject_id:
            self._background_budget_gates[AI_SELF_SUBJECT_ID] = BackgroundBudgetGate(
                store=store,
                subject_id=AI_SELF_SUBJECT_ID,
                metering_ledger=self.metering,
            )
        self.reality_ingest = RealityIngestService(
            store=store,
            index=index,
            subject_id=self.subject_id,
            observation_listener=self.attention_watches.evaluate_observation,
        )
        self.narrative_segmenter = NarrativeSegmenter(
            store=store,
            index=index,
            subject_id=self.subject_id,
        )
        self.dimension_curves = DimensionCurveTracker(
            store=store,
            subject_id=self.subject_id,
        )
        self.tool_proposals = ToolProposalPipeline(
            store=store,
            subject_id=self.subject_id,
        )
        self.experience_tracker = ExperienceTracker(
            store=store,
            service=self.communication_experience,
            subject_id=self.subject_id,
        )
        # G-2: failures of the automatic per-turn experience write must leave a
        # trace instead of vanishing in a bare ``except: pass``.
        self.experience_record_failures = 0
        self.topic_associator = DynamicTopicAssociator(
            store=store,
            index=index,
            subject_id=self.subject_id,
        )
        self.ai_self_tracker = AISelfMindTracker(
            store=store,
            ai_subject_id=AI_SELF_SUBJECT_ID,
            user_subject_id=self.subject_id,
        )
        self.active_rolling_windows: dict[str, ActiveRollingWindow] = {}
        self._active_turn_time: datetime | None = None
        self._active_meter_time: datetime | None = None
        self._active_session_id: str | None = None
        self._active_wake_id: str | None = None
        self._active_wake_source: WakeSource | None = None
        self._active_review_request: PeriodicReviewRequest | None = None
        self._active_user_turn_execution_id: str | None = None
        self._durable_extractor_accepts_current_claims = False
        if durable_fact_extractor is not None:
            try:
                params = inspect.signature(durable_fact_extractor).parameters.values()
                self._durable_extractor_accepts_current_claims = any(
                    item.name == "current_claims"
                    or item.kind is inspect.Parameter.VAR_KEYWORD
                    for item in params
                )
            except (TypeError, ValueError):
                self._durable_extractor_accepts_current_claims = False

        # Auxiliary provider passes (dimension summaries and T2') may be supplied
        # independently from the main dialogue handler. Bind every explicit adapter
        # to the same non-World ledger, de-duplicating methods that share one provider.
        bound_recorder_owners: set[int] = set()
        for adapter in (
            model_handler,
            dimension_summary_handler,
            durable_fact_extractor,
        ):
            if adapter is None:
                continue
            recorder_setter = getattr(adapter, "set_model_call_recorder", None)
            if not callable(recorder_setter):
                adapter_owner = getattr(adapter, "__self__", None)
                recorder_setter = getattr(adapter_owner, "set_model_call_recorder", None)
            if not callable(recorder_setter):
                continue
            recorder_owner = getattr(recorder_setter, "__self__", adapter)
            owner_key = id(recorder_owner)
            if owner_key in bound_recorder_owners:
                continue
            recorder_setter(self._record_auxiliary_model_call)
            bound_recorder_owners.add(owner_key)

        registry = CapabilityRegistry()
        registry.register(
            CapabilitySpec(
                name="search_world",
                description="Recall candidate world objects related to a query.",
                kind=CapabilityKind.READ,
                input_schema={"query": "string", "limit": "integer?"},
            ),
            self._search_world,
        )
        registry.register(
            CapabilitySpec(
                name="inspect_world_object",
                description="Read one pinned or latest world object by object id.",
                kind=CapabilityKind.READ,
                input_schema={"object_id": "string", "revision": "integer?"},
            ),
            self._inspect_world_object,
        )
        registry.register(
            CapabilitySpec(
                name="read_periodic_review_anchors",
                description=(
                    "Read a bounded page of the evidence anchors selected for the "
                    "currently active periodic review. Available only during review."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "offset": "integer?",
                    "limit": "integer?",
                },
            ),
            self._read_periodic_review_anchors,
        )
        registry.register(
            CapabilitySpec(
                name="list_conversation_summaries",
                description=(
                    "List same-session continuity summary windows on demand. Use this "
                    "when token budgeting omitted summary content from the cockpit."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "session_id": "string?",
                    "limit": "integer?",
                },
            ),
            self._list_conversation_summaries,
        )
        registry.register(
            CapabilitySpec(
                name="search_conversation_summaries",
                description=(
                    "Search same-session round-summary indexes by topic/text, then "
                    "drill down to exact pinned raw dialogue when precision is needed."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "query": "string",
                    "session_id": "string?",
                    "limit": "integer?",
                },
            ),
            self._search_conversation_summaries,
        )
        registry.register(
            CapabilitySpec(
                name="drill_down_conversation",
                description=(
                    "Read exact pinned raw dialogue behind a same-session round summary, "
                    "or an explicit turn range. Round summaries are indexes, not truth."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "summary_id": "string?",
                    "revision": "integer?",
                    "session_id": "string?",
                    "turn_start": "integer?",
                    "turn_end": "integer?",
                },
            ),
            self._drill_down_conversation,
        )
        registry.register(
            CapabilitySpec(
                name="read_ai_world",
                description=(
                    "Read current evidence-grounded AI cognition across user understanding, "
                    "relationship, self, intent, strategy, boundary, personality and calibration. "
                    "Displays valid_time, unknown_items, and counter_evidence_summary."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "domains": "array[string]?",
                    "scope_key": "string?",
                    "limit": "integer?",
                },
            ),
            self._read_ai_world,
        )
        registry.register(
            CapabilitySpec(
                name="list_dimensions",
                description=(
                    "List current registered dimension definitions so the resident AI "
                    "can check whether an existing observation axis already serves the need."
                ),
                kind=CapabilityKind.READ,
                input_schema={"include_terminal": "boolean?"},
            ),
            self._list_dimensions,
        )
        registry.register(
            CapabilitySpec(
                name="read_world_map",
                description=(
                    "Refresh the compact L0 world-map directory. Returns dimension identity, "
                    "mechanical activity/count metadata and expansion capability names only; "
                    "it does not return dimension payloads or semantic conclusions."
                ),
                kind=CapabilityKind.READ,
                input_schema={},
            ),
            self._read_world_map,
        )
        registry.register(
            CapabilitySpec(
                name="list_attention_watches",
                description=(
                    "List Resident-authored active attention watches. Watches contain only "
                    "mechanical future-match predicates; the Resident interprets meaning after Wake."
                ),
                kind=CapabilityKind.READ,
                input_schema={},
            ),
            self._list_attention_watches,
        )
        registry.register(
            CapabilitySpec(
                name="read_background_budget",
                description=(
                    "Read the current mechanical BACKGROUND_DAY budget and durable usage. "
                    "This reports policy caps, Wake/model-call usage and remaining capacity only; "
                    "it does not decide which future fact is important."
                ),
                kind=CapabilityKind.READ,
                input_schema={},
            ),
            self._read_background_budget,
        )
        registry.register(
            CapabilitySpec(
                name="create_attention_watch",
                description=(
                    "Register future attention as a constrained mechanical Observation watch. "
                    "The Resident chooses the routing class: interrupt wakes cognition immediately "
                    "and may allow user delivery after Resident judgment; background waits for short "
                    "mechanical batching, invokes cognition, and is silent to the user by default; "
                    "review_queue does not invoke the Resident immediately and carries matched evidence "
                    "into Periodic Review. Choose the class from the future-attention intent and current "
                    "runtime facts; Core does not infer urgency for you. Do not encode emotion, intent, "
                    "diagnosis, or other semantic conclusions in the mechanical predicate."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "title": "string",
                    "dimensions": "array[string]",
                    "reason_refs": "array[{object_id:string,revision:integer}]",
                    "goal_ref": "{object_id:string,revision:integer}?",
                    "source_kind": "string?",
                    "modality": "string?",
                    "metadata_equals": "object?",
                    "numeric": "{operator:gt|gte|lt|lte|eq|ne,threshold:number,path:array[string]?}?",
                    "priority": "integer?",
                    "cooldown_seconds": "integer?",
                    "attention_class": "interrupt|background|review_queue?",
                    "mode": "recurring|one_shot?",
                    "expires_at": "ISO-8601 datetime?",
                },
            ),
            self._create_attention_watch,
        )
        registry.register(
            CapabilitySpec(
                name="read_execution_world",
                description=(
                    "Read current Goals, Tasks and proposed/executed Actions from the "
                    "unified world. This is a read-only planning view."
                ),
                kind=CapabilityKind.READ,
                input_schema={},
            ),
            self._read_execution_world,
        )
        registry.register(
            CapabilitySpec(
                name="request_all_dimensions_projection",
                description=(
                    "Observe several parallel dimensions in one time window without "
                    "turning co-occurrence into a causal conclusion."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "dimensions": "array[string]",
                    "window_start": "ISO-8601 datetime",
                    "window_end": "ISO-8601 datetime",
                    "query": "string?",
                },
            ),
            self._request_all_dimensions_projection,
        )
        registry.register(
            CapabilitySpec(
                name="commit_claim",
                description=(
                    "Persist a revisable AI cognition Claim grounded in pinned world evidence. "
                    "This capability cannot create Observation facts."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "content": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "confidence": "number[0,1]",
                    "dimension": "string",
                    "claim_type": "string?",
                    "knowledge_state": "string?",
                    "valid_time": "TemporalExtent object?",
                    "unknown_items": "array[string]?",
                    "counter_evidence_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._commit_claim,
        )
        registry.register(
            CapabilitySpec(
                name="commit_ai_world_claim",
                description=(
                    "Persist a typed AI-world cognition using the unified "
                    "EvidenceSet + Claim + Dependency path."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "domain": "user_understanding|relationship|self|intent|strategy|cognitive_boundary|personality|calibration",
                    "statement": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "confidence": "number[0,1]",
                    "knowledge_state": "string?",
                    "claim_type": "string?",
                    "scope_key": "string?",
                    "tags": "array[string]?",
                    "valid_time": "TemporalExtent object?",
                    "unknown_items": "array[string]?",
                    "counter_evidence_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._commit_ai_world_claim,
        )
        registry.register(
            CapabilitySpec(
                name="submit_garbage_review_candidate",
                description=(
                    "Submit a first-pass semantic garbage hypothesis for a current Claim. "
                    "The operation only creates an evidence-pinned review candidate; it never "
                    "retracts a Claim or deletes an Observation. Every record_ref must already "
                    "support the target Claim. Do not use keyword rules or fixed psychological labels."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "claim_ref": "{object_id:string,revision:integer}",
                    "record_refs": "array[{object_id:string,revision:integer}]",
                    "candidate_reason": "string",
                },
            ),
            self._submit_garbage_review_candidate,
        )
        registry.register(
            CapabilitySpec(
                name="list_pending_garbage_review_candidates",
                description=(
                    "List a bounded set of unresolved evidence-pinned garbage review candidates "
                    "so the Resident can continue a prior review without guessing object ids."
                ),
                kind=CapabilityKind.READ,
                input_schema={"limit": "integer?"},
            ),
            self._list_pending_garbage_review_candidates,
        )
        registry.register(
            CapabilitySpec(
                name="review_garbage_review_candidate",
                description=(
                    "Run an independent second semantic pass over one pending candidate. "
                    "The configured reviewer must explicitly return confirm/reject and a reason. "
                    "Malformed or ambiguous output fails closed. Confirm retracts only the linked "
                    "Claim using its pinned evidence; reject preserves the Claim and all source "
                    "Observations. This is not available to background cognitive-derivation wakes."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "candidate_ref": "{object_id:string,revision:integer}",
                },
            ),
            self._review_garbage_review_candidate,
        )
        registry.register(
            CapabilitySpec(
                name="propose_entity",
                description=(
                    "Create a durable Entity anchor from pinned same-world evidence. "
                    "The resident supplies identity meaning; Core enforces explicit entity_key and provenance."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "entity_key": "string",
                    "entity_kind": "string",
                    "canonical_name": "string?",
                    "aliases": "array[string]?",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "identity_claim_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._propose_entity,
        )
        registry.register(
            CapabilitySpec(
                name="revise_entity",
                description=(
                    "Append a new revision of the current Entity identity anchor using pinned evidence."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "entity_ref": "{object_id:string,revision:integer}",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "canonical_name": "string?",
                    "aliases": "array[string]?",
                    "identity_claim_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._revise_entity,
        )
        registry.register(
            CapabilitySpec(
                name="upsert_relation",
                description=(
                    "Create or forward-revise an evidence-grounded Relation between current Entity revisions."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "left_ref": "{object_id:string,revision:integer}",
                    "relation_type": "string",
                    "right_ref": "{object_id:string,revision:integer}",
                    "valid_time": "TemporalExtent object?",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "confidence": "number[0,1]",
                    "reason": "string",
                },
            ),
            self._upsert_relation,
        )

        registry.register(
            CapabilitySpec(
                name="propose_dimension",
                description=(
                    "Submit an evidence-grounded candidate observation axis. "
                    "The system validates structure; the model supplies semantic rationale."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "dimension_key": "string starting dim:",
                    "name": "string",
                    "description": "string",
                    "data_shape": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "why_existing_dimensions_are_insufficient": "string",
                    "continuity_rationale": "string",
                    "user_value_rationale": "string",
                    "maintenance_cost_rationale": "string",
                    "confidence": "number[0,1]",
                    "update_method": "string?",
                    "expected_value": "string?",
                },
            ),
            self._propose_dimension,
        )
        registry.register(
            CapabilitySpec(
                name="transition_dimension",
                description=(
                    "Move the current dimension revision through a legal lifecycle "
                    "transition using pinned evidence and an AI-supplied reason."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "dimension_ref": "{object_id:string,revision:integer}",
                    "new_lifecycle": "candidate|trial|active|low_activity|dormant|merged|split|revised|rejected|reactivated|archived",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "related_dimension_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._transition_dimension,
        )
        registry.register(
            CapabilitySpec(
                name="propose_goal",
                description=(
                    "Create an evidence-grounded Goal proposal in the unified world. "
                    "A proposal does not grant external-action authorization."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "source_type": "user_explicit|user_inferred|ai_self|app|external",
                    "title": "string",
                    "description": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "confidence": "number[0,1]",
                    "success_criteria": "array[string]?",
                },
            ),
            self._propose_goal,
        )
        registry.register(
            CapabilitySpec(
                name="transition_goal",
                description=(
                    "Move the current Goal revision through a legal evidence-backed state transition."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "goal_ref": "{object_id:string,revision:integer}",
                    "new_status": "proposed|active|paused|achieved|abandoned|unknown",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                },
            ),
            self._transition_goal,
        )
        registry.register(
            CapabilitySpec(
                name="create_task",
                description=(
                    "Create a concrete evidence-grounded Task, optionally under a current Goal."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "title": "string",
                    "task_type": "string",
                    "reason_refs": "array[{object_id:string,revision:integer}]",
                    "goal_ref": "{object_id:string,revision:integer}?",
                    "initial_state": "string?",
                    "priority": "integer?",
                    "next_wake_at": "ISO-8601 datetime?",
                    "deadline": "ISO-8601 datetime?",
                    "timezone_name": "string?",
                    "next_step": "string?",
                    "completion_condition": (
                        "object?; use mode=world_evidence|action_outcome|mixed; "
                        "optional result_object_types=array[string]"
                    ),
                },
            ),
            self._create_task,
        )
        registry.register(
            CapabilitySpec(
                name="transition_task",
                description=(
                    "Move the current Task revision through a legal state transition. "
                    "Terminal transitions obey the Task's explicit completion mode: "
                    "WORLD_EVIDENCE uses pinned durable evidence; ACTION_OUTCOME "
                    "requires a real authorized Action-linked Outcome; MIXED requires both."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "task_ref": "{object_id:string,revision:integer}",
                    "new_state": "string",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "execution_refs": "array[{object_id:string,revision:integer}]?",
                    "outcome_refs": "array[{object_id:string,revision:integer}]?",
                    "next_wake_at": "ISO-8601 datetime?",
                    "next_step": "string?",
                },
            ),
            self._transition_task,
        )
        registry.register(
            CapabilitySpec(
                name="propose_action",
                description=(
                    "Create a PROPOSED external Action for a RUNNING Task. "
                    "This capability never executes the side effect and cannot authorize itself."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "task_ref": "{object_id:string,revision:integer}",
                    "action_type": "string",
                    "payload": "object",
                    "expected_outcome": "string?",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                },
            ),
            self._propose_action,
        )
        registry.register(
            CapabilitySpec(
                name="commit_operation_experience",
                description=(
                    "During an active periodic review, persist a model-authored "
                    "operation experience grounded in pinned real case refs."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "problem_type": "string",
                    "method_path": "array[string]",
                    "result_summary": "string",
                    "positive_case_refs": "array[{object_id:string,revision:integer}]?",
                    "negative_case_refs": "array[{object_id:string,revision:integer}]?",
                    "applicability": "object?",
                    "cost": "object[number]?",
                    "misses": "array[string]?",
                    "experience_state": "string?",
                },
            ),
            self._commit_operation_experience,
        )
        registry.register(
            CapabilitySpec(
                name="revise_claim",
                description=(
                    "Create a forward-only new revision of the current Claim and mark "
                    "dependent cognition review-required."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "target_ref": "{object_id:string,revision:integer}",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "replacement_content": "string",
                    "confidence": "number[0,1]?",
                    "valid_time": "TemporalExtent object?",
                    "unknown_items": "array[string]?",
                    "counter_evidence_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._revise_claim,
        )
        registry.register(
            CapabilitySpec(
                name="retract_claim",
                description=(
                    "Retract the current Claim using pinned contrary/correcting evidence "
                    "and propagate review-required state to dependents."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "target_ref": "{object_id:string,revision:integer}",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                },
            ),
            self._retract_claim,
        )
        registry.register(
            CapabilitySpec(
                name="focus_entity",
                description="Focus retrieval on one known Entity id without semantic reinterpretation.",
                kind=CapabilityKind.READ,
                input_schema={"entity_id": "string", "query": "string?", "limit": "integer?"},
            ),
            self._focus_entity,
        )
        registry.register(
            CapabilitySpec(
                name="search_timeline",
                description="Search the world inside an explicit time window, optionally bounded by dimension/type/query.",
                kind=CapabilityKind.READ,
                input_schema={
                    "window_start": "ISO-8601 datetime",
                    "window_end": "ISO-8601 datetime",
                    "dimension": "string?",
                    "object_types": "array[string]?",
                    "query": "string?",
                    "limit": "integer?",
                },
            ),
            self._search_timeline,
        )
        registry.register(
            CapabilitySpec(
                name="follow_relation",
                description="Follow one-hop explicit Relation objects connected to a world object.",
                kind=CapabilityKind.READ,
                input_schema={"object_id": "string", "limit": "integer?"},
            ),
            self._follow_relation,
        )
        registry.register(
            CapabilitySpec(
                name="compare_claims",
                description="Inspect multiple pinned Claims side by side with their evidence/status; the model decides meaning.",
                kind=CapabilityKind.READ,
                input_schema={"claim_refs": "array[{object_id:string,revision:integer}]"},
            ),
            self._compare_claims,
        )
        registry.register(
            CapabilitySpec(
                name="retrieve_original_observation",
                description="Retrieve an exact Observation fact by id/revision for evidence drill-down.",
                kind=CapabilityKind.READ,
                input_schema={"object_id": "string", "revision": "integer?"},
            ),
            self._retrieve_original_observation,
        )
        registry.register(
            CapabilitySpec(
                name="expand_recall",
                description="Request a broader bounded world recall after the initial recommendation/search was insufficient.",
                kind=CapabilityKind.READ,
                input_schema={
                    "query": "string",
                    "dimension": "string?",
                    "limit": "integer?",
                },
            ),
            self._expand_recall,
        )
        registry.register(
            CapabilitySpec(
                name="inspect_outcome",
                description="Inspect a pinned real Action Outcome and its Action reference.",
                kind=CapabilityKind.READ,
                input_schema={"outcome_ref": "{object_id:string,revision:integer}"},
            ),
            self._inspect_outcome,
        )
        registry.register(
            CapabilitySpec(
                name="read_cognitive_policies",
                description="Read current versioned R6 policy records from the unified world.",
                kind=CapabilityKind.READ,
                input_schema={"policy_id": "string?"},
            ),
            self._read_cognitive_policies,
        )
        registry.register(
            CapabilitySpec(
                name="propose_cognitive_policy",
                description=(
                    "Register a new evidence-grounded AI-mutable cognitive policy. "
                    "Only real user/world result evidence is accepted; hard boundaries "
                    "cannot be created by the resident AI."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "policy_id": "string",
                    "scope": "string",
                    "default_value": "json value",
                    "current_value": "json value",
                    "allowed_range_or_choices": "json value?",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "evaluation_window": "string",
                },
            ),
            self._propose_cognitive_policy,
        )
        registry.register(
            CapabilitySpec(
                name="form_event",
                description=(
                    "Form a revisable Event candidate from pinned world evidence. "
                    "The model supplies the event meaning; code only validates provenance."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "title": "string",
                    "interpretation": "string",
                    "event_time": "TemporalExtent object",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "participant_refs": "array[{object_id:string,revision:integer}]?",
                    "primary_claim_refs": "array[{object_id:string,revision:integer}]?",
                    "confidence": "number[0,1]",
                    "dimension": "string?",
                },
            ),
            self._form_event,
        )
        registry.register(
            CapabilitySpec(
                name="transition_event",
                description="Forward-revise/resolve/reject/merge/split the current Event using pinned evidence.",
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "event_ref": "{object_id:string,revision:integer}",
                    "new_status": "candidate|active|resolved|revised|rejected|merged|split",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "replacement_title": "string?",
                    "replacement_interpretation": "string?",
                    "confidence": "number[0,1]?",
                    "related_event_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._transition_event,
        )
        registry.register(
            CapabilitySpec(
                name="record_communication_experience",
                description=(
                    "Record what communication style was used and the real user/world reaction. "
                    "This records evidence only and does not choose a future style."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "scenario": "string",
                    "style": "string",
                    "tone": "string?",
                    "user_reaction": "accepted|resisted|ignored|unknown",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "action_ref": "{object_id:string,revision:integer}?",
                    "applicable_conditions": "object?",
                    "counterexample_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._record_communication_experience,
        )
        registry.register(
            CapabilitySpec(
                name="update_cognitive_policy",
                description=(
                    "Append an evidence-grounded value revision to an already-registered "
                    "AI-mutable cognitive policy. Cannot create or loosen hard boundaries."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "policy_id": "string",
                    "current_value": "json value",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                    "evaluation_window": "string?",
                },
            ),
            self._update_cognitive_policy,
        )
        registry.register(
            CapabilitySpec(
                name="rollback_cognitive_policy",
                description=(
                    "Forward-append a rollback to an earlier policy version using pinned evidence."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "policy_id": "string",
                    "target_version": "integer",
                    "reason": "string",
                    "evidence_refs": "array[{object_id:string,revision:integer}]",
                },
            ),
            self._rollback_cognitive_policy,
        )
        registry.register(
            CapabilitySpec(
                name="associate_topics",
                description=(
                    "Perform sub-30ms multi-path topological associative recall for unpredictable "
                    "topics across keywords, entities, claims, and temporal relevance."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "query": "string",
                    "max_tokens": "integer?",
                },
            ),
            self._associate_topics,
        )
        registry.register(
            CapabilitySpec(
                name="get_effective_communication_style",
                description=(
                    "Query Bayesian adaptive symbiotic communication style recommendation "
                    "and avoidance blacklist for a scenario."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "scenario": "string",
                },
            ),
            self._get_effective_communication_style,
        )
        registry.register(
            CapabilitySpec(
                name="record_ai_promise",
                description=(
                    "Record an AI promise or commitment to the user as a first-class Claim "
                    "with double-entry liability accounting."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "statement": "string",
                    "reason": "string",
                    "confidence": "number[0,1]?",
                    "tags": "array[string]?",
                },
            ),
            self._record_ai_promise,
        )
        registry.register(
            CapabilitySpec(
                name="reconcile_ai_promise",
                description=(
                    "Reconcile an AI promise upon fulfillment, failure, or red-line cancellation "
                    "with an offsetting credit record (history is byte-level immutable)."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "promise_id": "string",
                    "new_status": "fulfilled|cancelled|violated",
                    "reason": "string",
                },
            ),
            self._reconcile_ai_promise,
        )
        registry.register(
            CapabilitySpec(
                name="inspect_ai_self_mind",
                description=(
                    "Inspect AI self subjectivity state including symbiotic posture, "
                    "rapport score, and outstanding promises."
                ),
                kind=CapabilityKind.READ,
                input_schema={},
            ),
            self._inspect_ai_self_mind,
        )
        registry.register(
            CapabilitySpec(
                name="open_narrative_segment",
                description=(
                    "Open a new life narrative segment for thematic clustering and phase "
                    "transition tracking."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "dimension_key": "string",
                    "title": "string",
                    "start_time": "ISO-8601 datetime",
                    "reason": "string",
                    "event_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._open_narrative_segment,
        )
        registry.register(
            CapabilitySpec(
                name="seal_narrative_segment",
                description=(
                    "Seal an active narrative segment with summary and key claims upon "
                    "phase completion."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "segment_id": "string",
                    "summary": "string",
                    "end_time": "ISO-8601 datetime",
                    "key_claim_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._seal_narrative_segment,
        )
        registry.register(
            CapabilitySpec(
                name="record_dimension_curve_point",
                description=(
                    "Record a point on a cognitive dimension curve and atomically calculate "
                    "velocity and acceleration derivatives. Forbids raw sensors."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "dimension_id": "string",
                    "point_time": "ISO-8601 datetime",
                    "value": "number",
                    "unit": "string?",
                    "evidence_refs": "array[{object_id:string,revision:integer}]?",
                },
            ),
            self._record_dimension_curve_point,
        )
        registry.register(
            CapabilitySpec(
                name="detect_burnout_risk",
                description=(
                    "Detect potential burnout or exhaustion risk across cognitive dimensions "
                    "from consecutive negative derivative trajectories."
                ),
                kind=CapabilityKind.READ,
                input_schema={
                    "dimension_ids": "array[string]?",
                    "min_negative_streak": "integer?",
                },
            ),
            self._detect_burnout_risk,
        )
        registry.register(
            CapabilitySpec(
                name="propose_tool",
                description=(
                    "Propose a dynamic tool or capability gap resolution with structured "
                    "motivation, schema, and expected gain."
                ),
                kind=CapabilityKind.WRITE,
                side_effecting=True,
                input_schema={
                    "tool_name": "string",
                    "capability_gap": "string",
                    "motivation": "string",
                    "proposed_schema": "object",
                    "expected_gain": "string",
                },
            ),
            self._propose_tool,
        )
        self.registry = registry
        self.cognitive_runtime = CognitiveRuntime(
            registry=registry,
            model_handler=model_handler,
            max_tool_rounds=max_tool_rounds,
            side_effect_authorizer=self._authorize_side_effect,
            model_usage_recorder=self._record_model_usage,
            model_attempt_admitter=self._admit_background_model_attempt,
            model_dispatch_recorder=self._mark_background_model_dispatch,
            model_response_recorder=self._record_background_model_response,
            model_failure_recorder=self._record_background_model_failure,
            model_response_recovery=self._recover_exact_model_response,
        )

    def _active_background_attempt_scope(self) -> tuple[str, str] | None:
        if self._active_wake_id is None:
            return None
        return (
            (
                "periodic_review"
                if self._active_review_request is not None
                else "wake"
            ),
            self._active_wake_id,
        )

    def _active_execution_subject_id(self) -> str:
        """Resolve the private World owner for the currently executing model work."""
        if self._active_wake_id is not None:
            payload = self.store.get_payload(self._active_wake_id)
            if str(payload.get("object_type") or "") == ObjectType.WAKE.value:
                owner = str(payload.get("subject_id") or "")
                if owner not in self._wake_buses:
                    raise ValueError(
                        f"active Wake owner is outside runtime scope: {owner!r}"
                    )
                return owner
        return self.subject_id

    def _background_budget_gate_for_subject(self, subject_id: str) -> BackgroundBudgetGate:
        gate = self._background_budget_gates.get(str(subject_id))
        if gate is None:
            raise ValueError(
                f"background budget owner is outside runtime scope: {subject_id!r}"
            )
        return gate

    def _active_model_attempt_scope(self) -> tuple[str, str] | None:
        background = self._active_background_attempt_scope()
        if background is not None:
            return background
        if self._active_user_turn_execution_id is not None:
            return ("user_turn", self._active_user_turn_execution_id)
        return None

    def _background_model_round_offset(
        self,
        *,
        wake_id: str,
        metadata: Mapping[str, Any],
        subject_id: str | None = None,
    ) -> int:
        if not bool(metadata.get("runtime_incomplete")):
            return 0
        raw_next = metadata.get("runtime_incomplete_next_model_round_index")
        if isinstance(raw_next, int) and not isinstance(raw_next, bool) and raw_next >= 1:
            return raw_next

        # Upgrade compatibility for pre-FIX-002 runtime-incomplete Wakes. The old
        # runtime persisted this marker only after a ModelDirective had returned, and
        # C13 metering was already written before requeue. Those durable meter rows
        # prove that the old provider rounds returned; use their count only to choose
        # a fresh post-upgrade round identity. Missing meter evidence fails closed.
        legacy_records = self.metering.list_model_calls(
            subject_id=str(subject_id or self._active_execution_subject_id()),
            wake_id=wake_id,
        )
        if not legacy_records:
            raise RuntimeError(
                "legacy runtime-incomplete work lacks durable metering evidence"
            )
        return len(legacy_records)

    def _protect_legacy_running_background_work(
        self,
        *,
        wake: Any,
        work_kind: str,
        wake_reason: str,
        now: datetime,
        model_round_offset: int,
        subject_id: str | None = None,
    ) -> None:
        if wake.wake_state.value != "running":
            return
        metadata = wake.metadata
        if bool(metadata.get("runtime_incomplete")):
            return
        owner = str(subject_id or wake.subject_id)
        existing = self.background_model_attempts.inspect(
            subject_id=owner,
            work_kind=work_kind,
            work_id=wake.object_id,
            model_round_index=model_round_offset,
        )
        if existing is not None:
            return
        if metadata.get("background_model_attempt_protocol") == "v1":
            # New-code invariant: the Wake/Review became RUNNING before provider
            # admission, and every provider call is preceded by a durable attempt.
            # No attempt row therefore proves dispatch did not start yet.
            return
        adopted = self.background_model_attempts.adopt_legacy_in_doubt(
            subject_id=owner,
            work_kind=work_kind,
            work_id=wake.object_id,
            wake_reason=wake_reason,
            model_round_index=model_round_offset,
            world_revision=int(self.store.current_world_revision()),
            observed_at=now,
        )
        raise BackgroundModelExecutionInDoubt(adopted)

    def _admit_background_model_attempt(
        self,
        snapshot: RuntimeSnapshot,
    ) -> str | None:
        scope = self._active_model_attempt_scope()
        if scope is None:
            return None
        if self._active_meter_time is None:
            raise RuntimeError("background model attempt is missing execution time")
        work_kind, work_id = scope
        attempt = self.background_model_attempts.admit(
            subject_id=self._active_execution_subject_id(),
            work_kind=work_kind,
            work_id=work_id,
            wake_reason=snapshot.wake_reason,
            model_round_index=snapshot.round_index,
            world_revision=int(self.store.current_world_revision()),
            admitted_at=self._active_meter_time,
        )
        return attempt.attempt_id

    def _outbound_request_fingerprint(
        self,
        snapshot: RuntimeSnapshot,
        *,
        work_kind: str,
        work_id: str,
    ) -> str:
        """Canonical fingerprint of the exact request about to cross the provider boundary."""

        payload = {
            "attempt_id": snapshot.model_attempt_id,
            "capability_catalog": [dict(item) for item in snapshot.capability_catalog],
            "capability_history": [
                {
                    "call_id": item.call_id,
                    "data": item.data,
                    "error_code": item.error_code,
                    "error_message": item.error_message,
                    "name": item.name,
                    "ok": bool(item.ok),
                }
                for item in snapshot.capability_history
            ],
            "cockpit": dict(snapshot.cockpit),
            "remaining_tool_rounds": int(snapshot.remaining_tool_rounds),
            "round_index": int(snapshot.round_index),
            "subject_id": self._active_execution_subject_id(),
            "user_input": snapshot.user_input,
            "wake_reason": snapshot.wake_reason,
            "work_id": work_id,
            "work_kind": work_kind,
        }
        raw = canonical_json_dumps(payload).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _mark_background_model_dispatch(self, snapshot: RuntimeSnapshot) -> None:
        if snapshot.model_attempt_id is None:
            return
        if self._active_meter_time is None:
            raise RuntimeError("background model dispatch is missing execution time")
        scope = self._active_model_attempt_scope()
        if scope is None:
            raise RuntimeError("background model dispatch is missing work scope")
        work_kind, work_id = scope
        fingerprint = self._outbound_request_fingerprint(
            snapshot, work_kind=work_kind, work_id=work_id
        )
        self.background_model_attempts.mark_dispatching(
            snapshot.model_attempt_id,
            dispatched_at=self._active_meter_time,
            outbound_request_fingerprint=fingerprint,
            late_return_verifier=self.late_return_verifier,
        )
        binding = self.background_model_attempts.outbound_request_binding(
            snapshot.model_attempt_id
        )
        if binding is None:
            raise RuntimeError(
                "originating request binding was not durable before provider dispatch"
            )
        object.__setattr__(snapshot, "_outbound_relay_id", binding.relay_id)
        if self.external_return_observer is not None:
            context = self.background_model_attempts.late_return_signing_context(
                snapshot.model_attempt_id
            )
            if context is None:
                raise RuntimeError(
                    "late-return verifier context was not durable before provider dispatch"
                )
            # Only public request scope leaves Core.  The external side already
            # owns the private key and signs after observing a genuine return.
            self.external_return_observer.accept_return_context(snapshot, context)

    def _record_background_model_response(
        self,
        snapshot: RuntimeSnapshot,
        directive: ModelDirective,
    ) -> None:
        if snapshot.model_attempt_id is None:
            return
        if self._active_meter_time is None:
            raise RuntimeError("background model response is missing execution time")
        self.background_model_attempts.record_response(
            snapshot.model_attempt_id,
            returned_at=self._active_meter_time,
            directive=directive,
        )

    def _record_background_model_failure(
        self,
        snapshot: RuntimeSnapshot,
        error: BaseException,
        definitely_not_submitted: bool,
    ) -> None:
        if snapshot.model_attempt_id is None:
            return
        if self._active_meter_time is None:
            raise RuntimeError("background model failure is missing execution time")
        self.background_model_attempts.mark_failure(
            snapshot.model_attempt_id,
            failed_at=self._active_meter_time,
            definitely_not_submitted=definitely_not_submitted,
            error=error,
        )

    def stage_exact_background_response(
        self,
        *,
        work_kind: str,
        work_id: str,
        model_round_index: int,
        provider: str,
        model: str,
        provider_request_id: str,
        response_fingerprint: str,
        directive_payload: str,
        staged_at: datetime,
        evidence: str,
        authenticity_proof: str | None = None,
    ) -> BackgroundModelResponseStaging:
        """Durably bind one exact externally preserved provider reply to an attempt.

        This is the only Core entry point allowed to carry a provider reply from an
        external durable journal back into a background attempt/round. The exact
        directive, its response fingerprint and the exact provider/model/request_id
        are verified against the durable attempt before anything is staged; missing
        or mismatched identity stays fail-closed.
        """

        if work_kind == "wake":
            work_payload = self.store.get_payload(work_id)
            if str(work_payload.get("object_type") or "") != ObjectType.WAKE.value:
                raise ValueError("wake work_id must identify a durable Wake")
            owner = str(work_payload.get("subject_id") or "")
            self._wake_bus_for_subject(owner)
        else:
            # PERIODIC_REVIEW and USER_TURN remain in the user-owned runtime scope.
            owner = self.subject_id
        attempt = self.background_model_attempts.inspect(
            subject_id=owner,
            work_kind=work_kind,
            work_id=work_id,
            model_round_index=model_round_index,
        )
        if attempt is None:
            raise KeyError(
                "no durable background model attempt exists for the requested "
                "work identity and round"
            )
        return self.background_model_attempts.stage_exact_response(
            attempt.attempt_id,
            staged_at=staged_at,
            provider=provider,
            model=model,
            provider_request_id=provider_request_id,
            response_fingerprint=response_fingerprint,
            directive_payload=directive_payload,
            authenticity_proof=authenticity_proof,
            evidence=evidence,
        )

    def _pending_exact_response(
        self,
        *,
        work_kind: str,
        work_id: str,
        subject_id: str | None = None,
    ) -> tuple[BackgroundModelAttempt, BackgroundModelResponseStaging] | None:
        return self.background_model_attempts.recover_trusted_handoff(
            subject_id=str(subject_id or self._active_execution_subject_id()),
            work_kind=work_kind,
            work_id=work_id,
        )

    def _recover_exact_model_response(
        self,
        snapshot: RuntimeSnapshot,
    ) -> RecoveredModelResponse | None:
        """Serve a durable exact provider reply for the current attempt/round.

        The model handler is never invoked for a recovered round. Returned None for
        every other round keeps the ordinary provider path untouched, and any
        unresolved attempt without exact durable bytes keeps failing closed through
        the existing admission guards.
        """

        scope = self._active_model_attempt_scope()
        if scope is None:
            return None
        work_kind, work_id = scope
        pending = self._pending_exact_response(
            work_kind=work_kind,
            work_id=work_id,
        )
        if pending is None:
            return None
        attempt, _staged = pending
        if attempt.model_round_index != snapshot.round_index:
            return None
        directive = self.background_model_attempts.exact_response_directive(
            attempt.attempt_id
        )
        return RecoveredModelResponse(
            attempt_id=attempt.attempt_id,
            directive=directive,
        )

    def _record_model_usage(
        self,
        snapshot: RuntimeSnapshot,
        directive: ModelDirective,
    ) -> None:
        if self._active_meter_time is None:
            raise RuntimeError(
                "FusedTurnRuntime model invocation is missing active metering time"
            )

        wake_reason = snapshot.wake_reason
        if wake_reason == WakeSource.USER_INTERACTION.value:
            execution_class = "user_interaction"
        elif wake_reason == WakeSource.PERIODIC_REVIEW.value:
            execution_class = "periodic_review"
        elif wake_reason == WakeSource.SAFETY.value:
            execution_class = "safety"
        elif self._active_wake_id is not None:
            execution_class = "background"
        else:
            execution_class = "other"

        self.metering.record_model_call(
            subject_id=self._active_execution_subject_id(),
            world_revision=int(self.store.current_world_revision()),
            recorded_at=self._active_meter_time,
            execution_class=execution_class,
            wake_id=self._active_wake_id,
            session_id=self._active_session_id,
            wake_reason=wake_reason,
            model_round_index=snapshot.round_index,
            usage=directive.usage,
            provenance=directive.provenance,
            # Every durable model-attempt round is metered against its exact attempt
            # identity, including user turns. This keeps one uniform reason truth for
            # "provider response returned, round applied" and makes metering replay
            # idempotent per attempt/round instead of inventing a new record.
            background_attempt_id=snapshot.model_attempt_id,
        )

    def _cockpit_capability_catalog(self) -> tuple[dict[str, Any], ...]:
        """Compact capability awareness for context budgeting.

        The cockpit deliberately does not repeat the full tool schema: that wastes
        budget and can evict memory/continuity. It carries enough for the prompt to
        name every ability, plus the required arguments of the small set of writes
        whose silent failure loses continuity.

        That second part is not decoration. A capability the model is *instructed*
        to call, but whose argument names are never stated, is a capability the
        model has to guess at. Guessing produces a failed write, the failed write
        produces no claim, and the missing claim produces an empty continuity
        anchor — a live local model reproduced exactly that chain: it emitted
        ``commit_ai_world_claim`` with ``claim_text``/``evidence`` and no
        ``confidence``, the call was rejected, and nothing durable existed by the
        end of the conversation.
        """

        catalog: list[dict[str, Any]] = []
        for item in self.registry.catalog():
            entry: dict[str, Any] = {
                "name": item["name"],
                "kind": item["kind"],
                "side_effecting": bool(item.get("side_effecting", False)),
            }
            if item["name"] in _CONTINUITY_WRITE_CAPABILITIES:
                entry["required_args"] = _required_arguments(item.get("input_schema"))
            catalog.append(entry)
        return tuple(catalog)

    @staticmethod
    def _admission_candidate_limit(take: int) -> int:
        """First bounded candidate window for admission-aware retrieval."""
        return min(1000, max(100, int(take) * 8))

    def _admitted_ranked_memory_hits(
        self,
        *,
        take: int,
        fetch_pages: Callable[[int], Sequence[Any]],
    ) -> list[Any]:
        """Filter each bounded candidate window before applying the final Top-K.

        If rejected entries fill the current candidate window, progressively widen
        it up to a hard cap. This prevents a burst of confirmed garbage from starving
        valid lower-ranked sources without allowing unbounded index scans.
        """
        candidate_limit = self._admission_candidate_limit(take)
        while True:
            pages = tuple(fetch_pages(candidate_limit))
            merged = [
                (rank, hit)
                for rank, page in enumerate(pages)
                for hit in page.hits
            ]
            merged.sort(
                key=lambda item: (
                    -int(item[1].score),
                    item[0],
                    item[1].subject_id,
                    item[1].object_id,
                    item[1].revision,
                )
            )
            hits: list[Any] = []
            seen: set[tuple[str, int]] = set()
            for _rank, hit in merged:
                if not self._search_hit_is_admitted(hit):
                    continue
                identity = (hit.object_id, hit.revision)
                if identity in seen:
                    continue
                seen.add(identity)
                hits.append(hit)
                if len(hits) >= take:
                    return hits
            if candidate_limit >= 1000 or not any(
                len(page.hits) >= candidate_limit for page in pages
            ):
                return hits
            candidate_limit = min(1000, candidate_limit * 2)

    def _hybrid_memory_hits(
        self,
        query: str,
        *,
        dimension: str | None = None,
        limit: int,
    ) -> list[Any]:
        """Search the current user and AI-self Worlds independently, then merge."""
        take = max(1, min(int(limit), 100))
        subjects = tuple(dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)))
        return self._admitted_ranked_memory_hits(
            take=take,
            fetch_pages=lambda candidate_limit: tuple(
                self.index.hybrid_recall(
                    str(query),
                    vector_index=self.vector_index,
                    subject=subject,
                    dimension=dimension,
                    as_of=self._active_turn_time,
                    limit=candidate_limit,
                )
                for subject in subjects
            ),
        )

    def _mind_memory_hits(
        self,
        *,
        keywords: Sequence[str] = (),
        dimension: str | None = None,
        object_types: Sequence[str] | None = None,
        time_range: tuple[datetime, datetime] | None = None,
        limit: int,
    ) -> list[Any]:
        """Run keyword/timeline search per authorized World before ranking merge."""
        take = max(1, min(int(limit), 100))
        subjects = tuple(dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)))
        return self._admitted_ranked_memory_hits(
            take=take,
            fetch_pages=lambda candidate_limit: tuple(
                self.index.search_mind(
                    keywords=keywords,
                    subject=subject,
                    dimension=dimension,
                    object_types=object_types,
                    time_range=time_range,
                    as_of=self._active_turn_time,
                    limit=candidate_limit,
                )
                for subject in subjects
            ),
        )

    def _entity_memory_hits(
        self,
        entity_id: str,
        *,
        keywords: Sequence[str] = (),
        limit: int,
    ) -> list[Any]:
        """Search entity-linked memory independently inside each authorized World."""
        take = max(1, min(int(limit), 100))
        subjects = tuple(dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)))
        return self._admitted_ranked_memory_hits(
            take=take,
            fetch_pages=lambda candidate_limit: tuple(
                self.index.search_by_entity(
                    str(entity_id),
                    keywords=keywords,
                    subject=subject,
                    as_of=self._active_turn_time,
                    limit=candidate_limit,
                )
                for subject in subjects
            ),
        )

    def _search_world(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        hits = self._hybrid_memory_hits(
            str(query),
            limit=max(1, min(int(limit), 50)),
        )
        results: list[dict[str, Any]] = []
        for hit in hits:
            if not self._search_hit_is_admitted(hit):
                continue
            result = {
                "object_id": hit.object_id,
                "revision": hit.revision,
                "object_type": hit.object_type,
                "dimension": hit.dimension,
                "excerpt": hit.excerpt,
                "retrieval_score": hit.score,
                "retrieval_source": hit.retrieval_source,
            }
            # Promise status is a state transition, not part of the immutable
            # description text. Surface the current metadata explicitly so a
            # recalled cancelled Promise cannot look like an outstanding one.
            if hit.object_type == ObjectType.CLAIM.value:
                payload = self.store.get_payload(
                    hit.object_id,
                    revision=hit.revision,
                    knowledge_cutoff=self._active_turn_time,
                )
                metadata = payload.get("metadata")
                metadata = metadata if isinstance(metadata, Mapping) else {}
                if metadata.get("dimension") == "dim:ai_promises_ledger":
                    promise_status = metadata.get("promise_status")
                    if promise_status in {"promised", "fulfilled", "cancelled"}:
                        result["promise_status"] = str(promise_status)
                        state_changed_at = (
                            metadata.get("cancelled_at")
                            or metadata.get("fulfilled_at")
                            or payload.get("asserted_at")
                        )
                        if isinstance(state_changed_at, str) and state_changed_at:
                            result["promise_state_changed_at"] = state_changed_at
            results.append(result)
        return results

    def _cutoff_store(
        self,
        cutoff: datetime | None = None,
    ) -> SQLiteWorldStore | _KnowledgeCutoffStoreView:
        effective = self._active_turn_time if cutoff is None else cutoff
        if effective is None:
            return self.store
        return _KnowledgeCutoffStoreView(self.store, effective)

    def _ai_world_reader(
        self,
        cutoff: datetime | None = None,
    ) -> AIWorldCognitionService:
        effective = self._active_turn_time if cutoff is None else cutoff
        if effective is None:
            return self.ai_world
        return AIWorldCognitionService(
            store=self._cutoff_store(effective),
            index=self.index,
            user_id=self.subject_id,
            ai_subject_id=self.ai_world.ai_subject_id,
            evidence_policy=self.evidence_policy,
        )

    def _continuity_reader(
        self,
        cutoff: datetime | None = None,
    ) -> ConversationContinuityService:
        return ConversationContinuityService(
            store=self._cutoff_store(cutoff),
            index=self.index,
            subject_id=self.subject_id,
        )

    def _policy_reader(
        self,
        cutoff: datetime | None = None,
    ) -> CognitivePolicyRegistry:
        effective = self._active_turn_time if cutoff is None else cutoff
        if effective is None:
            return self.policies
        return CognitivePolicyRegistry(
            store=self._cutoff_store(effective),
            index=self.index,
            subject_id=self.subject_id,
        )

    def _derive_c14_lineage_at_cutoff(
        self,
        summary_ref: ObjectRef,
        cutoff: datetime,
    ):
        """Resolve model-visible C14 lineage from World as known at cutoff.

        Reusing the existing cutoff Store view constrains both support Dependency
        enumeration (list_payloads) and pinned leaf traversal (get_payload) without
        introducing a second graph or lineage truth store.
        """

        evidence_reader = CognitionEvidencePolicy(
            store=self._cutoff_store(cutoff),
            index=self.index,
            subject_id=self.subject_id,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )
        return evidence_reader.derive_lineage_for_refs((summary_ref,))

    def _runtime_subject_scope(self) -> frozenset[str]:
        """Subjects that belong to this resident private user/AI world."""

        return frozenset({self.subject_id, self.ai_world.ai_subject_id})

    def _enforce_active_read_cutoff(
        self,
        payload: Mapping[str, Any],
    ) -> None:
        """Fail closed when a model-visible exact read crosses execution knowledge time."""

        cutoff = self._active_turn_time
        if cutoff is None:
            return
        raw_learned_at = payload.get("learned_at")
        if not isinstance(raw_learned_at, str) or not raw_learned_at.strip():
            raise ValueError(
                "world object unavailable at active runtime read cutoff: "
                "missing learned_at"
            )
        try:
            learned_at = as_utc(
                datetime.fromisoformat(raw_learned_at),
                "learned_at",
            )
            active_cutoff = as_utc(cutoff, "active_runtime_read_cutoff")
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "world object unavailable at active runtime read cutoff: "
                "invalid learned_at"
            ) from exc
        if learned_at > active_cutoff:
            raise ValueError(
                "world object unavailable at active runtime read cutoff: "
                f"learned_at {learned_at.isoformat()} is after "
                f"{active_cutoff.isoformat()}"
            )

    def _scoped_payload(
        self,
        object_id: str,
        revision: int | None = None,
    ) -> dict[str, Any]:
        payload = self._cutoff_store().get_payload(
            str(object_id),
            revision=revision,
        )
        payload_subject = str(payload.get("subject_id") or "")
        if payload_subject not in self._runtime_subject_scope():
            raise _ForeignOwnerReadDenied(
                "world object crosses the runtime private-world subject scope"
            )
        self._enforce_active_read_cutoff(payload)
        return payload

    def _inspect_world_object(
        self,
        object_id: str,
        revision: int | None = None,
    ) -> dict[str, Any]:
        try:
            payload = self._scoped_payload(str(object_id), revision=revision)
        except _ForeignOwnerReadDenied:
            try:
                raise
            finally:
                self._foreign_owner_inspection_attempt_count += 1
                self._foreign_owner_inspection_audit.append(
                    {"capability": "inspect_world_object", "outcome": "denied_foreign_owner"}
                )
        if not self._admit_memory_source(
            str(object_id),
            str(payload.get("object_type") or ""),
            payload,
        ):
            raise ValueError("world object rejected by source admission policy")
        return payload

    @property
    def foreign_owner_inspection_attempt_count(self) -> int:
        return self._foreign_owner_inspection_attempt_count

    @property
    def foreign_owner_inspection_audit(self) -> tuple[dict[str, str], ...]:
        return tuple(dict(item) for item in self._foreign_owner_inspection_audit)

    def _read_periodic_review_anchors(
        self,
        offset: int = 0,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        request = self._active_review_request
        if request is None:
            raise RuntimeError(
                "read_periodic_review_anchors is only available during periodic review"
            )

        # A resumed review keeps its original model-write timestamp for idempotent
        # replay, but its model-facing reads must use the CURRENT admission state.
        # Otherwise a garbage audit completed after the review began could remain
        # visible merely because the review is replaying at an older write cutoff.
        admitted: list[dict[str, Any]] = []
        for anchor in request.anchors:
            try:
                payload = self.store.get_payload(
                    anchor.object_ref.object_id,
                    revision=anchor.object_ref.revision,
                )
            except StoreError as exc:
                if exc.code is not ErrorCode.NOT_FOUND:
                    raise
                continue
            if not self._admit_memory_source_at(
                anchor.object_ref.object_id,
                str(payload.get("object_type") or ""),
                payload,
                knowledge_cutoff=None,
            ):
                continue
            admitted.append(anchor.model_dump(mode="json"))

        start = max(0, int(offset))
        take = max(1, min(int(limit), 50))
        return admitted[start : start + take]

    def _list_conversation_summaries(
        self,
        session_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        active_session = (
            str(session_id).strip()
            if session_id is not None and str(session_id).strip()
            else self._active_session_id
        )
        if active_session is None:
            raise ValueError(
                "session_id is required outside an active turn"
            )
        bounded = max(1, min(int(limit), 200))
        summaries = self._continuity_reader().round_summaries(
            session_id=active_session,
        )
        return [dict(item) for item in summaries[-bounded:]]

    def _search_conversation_summaries(
        self,
        query: str,
        session_id: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        active_session = (
            str(session_id).strip()
            if session_id is not None and str(session_id).strip()
            else self._active_session_id
        )
        if active_session is None:
            raise ValueError(
                "session_id is required outside an active turn"
            )
        return [
            dict(item)
            for item in self._continuity_reader().search_round_summaries(
                session_id=active_session,
                query=str(query),
                limit=max(1, min(int(limit), 20)),
                as_of=self._active_turn_time,
            )
        ]

    def _drill_down_conversation(
        self,
        summary_id: str | None = None,
        revision: int | None = None,
        session_id: str | None = None,
        turn_start: int | None = None,
        turn_end: int | None = None,
    ) -> list[dict[str, Any]]:
        if summary_id is not None:
            return [
                dict(item)
                for item in self._continuity_reader().drill_down_summary(
                    str(summary_id),
                    revision=(None if revision is None else int(revision)),
                )
            ]

        active_session = (
            str(session_id).strip()
            if session_id is not None and str(session_id).strip()
            else self._active_session_id
        )
        if active_session is None:
            raise ValueError(
                "session_id is required outside an active turn when summary_id is absent"
            )
        if turn_start is None or turn_end is None:
            raise ValueError(
                "turn_start and turn_end are required when summary_id is absent"
            )
        return [
            dict(item)
            for item in self._continuity_reader().drill_down_range(
                session_id=active_session,
                turn_start=int(turn_start),
                turn_end=int(turn_end),
            )
        ]

    def _read_ai_world(
        self,
        domains: Sequence[str] | None = None,
        scope_key: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        parsed = (
            None
            if domains is None
            else [AIWorldDomain(str(domain)) for domain in domains]
        )
        return [
            item.model_dump(mode="json")
            for item in self._ai_world_reader().current(
                domains=parsed,
                scope_key=scope_key,
                limit=max(1, min(int(limit), 200)),
            )
        ]

    def _ai_world_core_context(
        self,
        as_of: datetime,
        *,
        per_domain: int = 3,
    ) -> dict[str, Any]:
        return self._ai_world_reader(as_of).core_context(per_domain=per_domain)

    def _ai_world_snapshot(
        self,
        as_of: datetime,
        *,
        per_domain: int = 3,
    ) -> dict[str, list[dict[str, Any]]]:
        return self._ai_world_reader(as_of).snapshot(per_domain=per_domain)

    def _world_map_context(self, as_of: datetime) -> dict[str, Any]:
        """Build the always-visible L0 world directory without injecting payload semantics."""

        directory = self.index.dimension_directory(
            subject=self.subject_id,
            as_of=as_of,
            include_inactive=False,
            limit=24,
        )
        rows_by_key = {
            str(item["dimension"]): dict(item)
            for item in directory["dimensions"]
        }

        terminal_lifecycles = {"merged", "split", "rejected", "archived"}
        for definition in self.store.list_payloads(
            object_type=ObjectType.DIMENSION_DEFINITION,
            subject_id=self.subject_id,
            knowledge_cutoff=as_of,
        ):
            if not self._admit_memory_source_at(
                str(definition.get("object_id") or ""),
                ObjectType.DIMENSION_DEFINITION.value,
                definition,
                knowledge_cutoff=as_of,
            ):
                continue
            metadata = definition.get("metadata")
            if not isinstance(metadata, Mapping):
                metadata = {}
            key = str(metadata.get("dimension_key") or "").strip()
            lifecycle = str(definition.get("lifecycle") or "")
            if not key or lifecycle in terminal_lifecycles:
                continue
            row = rows_by_key.setdefault(
                key,
                {
                    "dimension": key,
                    "current_object_count": 0,
                    "recent_24h_count": 0,
                    "recent_7d_count": 0,
                    "latest_activity_at": None,
                    "object_types": [],
                },
            )
            row.update(
                {
                    "registered": True,
                    "name": definition.get("name"),
                    "lifecycle": lifecycle,
                    "definition_ref": {
                        "object_id": str(definition["object_id"]),
                        "revision": int(definition.get("revision", 1)),
                    },
                }
            )

        dimensions: list[dict[str, Any]] = []
        for key, row in rows_by_key.items():
            normalized = dict(row)
            normalized.setdefault("registered", False)
            normalized.setdefault("name", None)
            normalized.setdefault("lifecycle", None)
            normalized.setdefault("definition_ref", None)
            normalized["object_types"] = list(normalized.get("object_types") or [])[:8]
            dimensions.append(normalized)

        dimensions.sort(
            key=lambda item: (
                -int(item.get("recent_24h_count") or 0),
                -int(item.get("recent_7d_count") or 0),
                str(item.get("dimension") or ""),
            )
        )

        return {
            "schema": "aios.world-map.l0.v1",
            "directory_only": True,
            "semantic_conclusions": False,
            "world_revision": int(directory["world_revision"]),
            "index_watermark": int(directory["index_watermark"]),
            "index_lag": int(directory["lag"]),
            "as_of": directory["as_of"],
            "dimension_count": len(dimensions),
            "dimensions": dimensions,
            "truncated": bool(directory["truncated"]),
            "expand_capabilities": {
                "multi_dimension_window": "request_all_dimensions_projection",
                "single_dimension_timeline": "search_timeline",
                "semantic_recall": "search_world",
                "broader_recall": "expand_recall",
                "exact_object": "inspect_world_object",
                "dimension_definitions": "list_dimensions",
                "refresh_directory": "read_world_map",
            },
        }

    def _read_world_map(self) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("read_world_map is only available during an active AIOS turn")
        return self._world_map_context(self._active_turn_time)

    def _list_attention_watches(self) -> list[dict[str, Any]]:
        watches: list[dict[str, Any]] = []
        for payload in self._cutoff_store().list_payloads(
            object_type=ObjectType.TASK,
            subject_id=self.subject_id,
        ):
            if not self._admit_memory_source(
                str(payload.get("object_id") or ""),
                ObjectType.TASK.value,
                payload,
            ):
                continue
            if str(payload.get("task_type") or "") != "observation":
                continue
            if str(payload.get("task_state") or "") != "waiting_evidence":
                continue
            condition = payload.get("completion_condition")
            if not isinstance(condition, Mapping):
                continue
            if condition.get("kind") != AttentionWatchService.CONDITION_KIND:
                continue
            watches.append(payload)
        watches.sort(
            key=lambda item: (
                -int(item.get("priority") or 0),
                str(item.get("object_id") or ""),
            )
        )
        return watches

    def _read_background_budget(self) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "read_background_budget is only available during an active AIOS turn"
            )
        return self._background_budget_gate_for_subject(
            self._active_execution_subject_id()
        ).status(now=self._active_turn_time)

    def _create_attention_watch(
        self,
        title: str,
        dimensions: Sequence[str],
        reason_refs: Sequence[Mapping[str, Any]],
        goal_ref: Mapping[str, Any] | None = None,
        source_kind: str | None = None,
        modality: str | None = None,
        metadata_equals: Mapping[str, Any] | None = None,
        numeric: Mapping[str, Any] | None = None,
        priority: int = 50,
        cooldown_seconds: int = 0,
        attention_class: str = "background",
        mode: str = "recurring",
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "create_attention_watch is only available during an active AIOS turn"
            )
        parsed_goal = (
            None
            if goal_ref is None
            else ObjectRef(
                object_id=str(goal_ref["object_id"]),
                revision=int(goal_ref["revision"]),
            )
        )
        parsed_numeric = (
            None
            if numeric is None
            else NumericPredicate.model_validate(dict(numeric))
        )
        receipt = self.attention_watches.create(
            AttentionWatchRequest(
                title=str(title),
                dimensions=tuple(str(item) for item in dimensions),
                reason_refs=self._coerce_refs(reason_refs),
                goal_ref=parsed_goal,
                source_kind=source_kind,
                modality=modality,
                metadata_equals=dict(metadata_equals or {}),
                numeric=parsed_numeric,
                priority=int(priority),
                cooldown_seconds=int(cooldown_seconds),
                attention_class=AttentionClass(str(attention_class)),
                mode=str(mode),
                expires_at=(
                    None
                    if expires_at is None
                    else datetime.fromisoformat(
                        str(expires_at).replace("Z", "+00:00")
                    )
                ),
            ),
            created_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _list_dimensions(
        self,
        include_terminal: bool = False,
    ) -> list[dict[str, Any]]:
        terminal_lifecycles = {"merged", "split", "rejected", "archived"}
        return [
            payload
            for payload in self._cutoff_store().list_payloads(
                object_type=ObjectType.DIMENSION_DEFINITION,
                subject_id=self.subject_id,
            )
            if self._admit_memory_source(
                str(payload.get("object_id") or ""),
                ObjectType.DIMENSION_DEFINITION.value,
                payload,
            )
            and (
                bool(include_terminal)
                or str(payload.get("lifecycle") or "") not in terminal_lifecycles
            )
        ]

    def _read_execution_world(self) -> dict[str, Any]:
        reader = self._cutoff_store()

        def admitted(object_type: ObjectType) -> list[dict[str, Any]]:
            return [
                payload
                for payload in reader.list_payloads(
                    object_type=object_type,
                    subject_id=self.subject_id,
                )
                if self._admit_memory_source(
                    str(payload.get("object_id") or ""),
                    object_type.value,
                    payload,
                )
            ]

        return {
            "goals": admitted(ObjectType.GOAL),
            "tasks": admitted(ObjectType.TASK),
            "actions": admitted(ObjectType.ACTION),
        }

    @staticmethod
    def _optional_datetime(value: str | None) -> datetime | None:
        if value is None:
            return None
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    def _propose_goal(
        self,
        source_type: str,
        title: str,
        description: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        confidence: float,
        success_criteria: Sequence[str] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("propose_goal is only available during an active AIOS turn")
        receipt = self.execution_world.create_goal(
            GoalCreateRequest(
                source_type=source_type,
                title=title,
                description=description,
                evidence_refs=self._coerce_refs(evidence_refs),
                confidence=float(confidence),
                success_criteria=tuple(success_criteria),
            ),
            created_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _transition_goal(
        self,
        goal_ref: Mapping[str, Any],
        new_status: str,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("transition_goal is only available during an active AIOS turn")
        receipt = self.execution_world.transition_goal(
            GoalTransitionRequest(
                goal_ref=ObjectRef(
                    object_id=str(goal_ref["object_id"]),
                    revision=int(goal_ref["revision"]),
                ),
                new_status=new_status,
                reason=reason,
                evidence_refs=self._coerce_refs(evidence_refs),
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _create_task(
        self,
        title: str,
        task_type: str,
        reason_refs: Sequence[Mapping[str, Any]],
        goal_ref: Mapping[str, Any] | None = None,
        initial_state: str = "draft",
        priority: int = 50,
        next_wake_at: str | None = None,
        deadline: str | None = None,
        timezone_name: str | None = None,
        next_step: str | None = None,
        completion_condition: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("create_task is only available during an active AIOS turn")
        parsed_goal = (
            None
            if goal_ref is None
            else ObjectRef(
                object_id=str(goal_ref["object_id"]),
                revision=int(goal_ref["revision"]),
            )
        )
        receipt = self.execution_world.create_task(
            TaskCreateRequest(
                title=title,
                task_type=task_type,
                reason_refs=self._coerce_refs(reason_refs),
                goal_ref=parsed_goal,
                initial_state=initial_state,
                priority=int(priority),
                next_wake_at=self._optional_datetime(next_wake_at),
                deadline=self._optional_datetime(deadline),
                timezone_name=timezone_name,
                next_step=next_step,
                completion_condition=dict(completion_condition or {}),
            ),
            created_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _transition_task(
        self,
        task_ref: Mapping[str, Any],
        new_state: str,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        execution_refs: Sequence[Mapping[str, Any]] = (),
        outcome_refs: Sequence[Mapping[str, Any]] = (),
        next_wake_at: str | None = None,
        next_step: str | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("transition_task is only available during an active AIOS turn")
        receipt = self.execution_world.transition_task(
            TaskTransitionRequest(
                task_ref=ObjectRef(
                    object_id=str(task_ref["object_id"]),
                    revision=int(task_ref["revision"]),
                ),
                new_state=new_state,
                reason=reason,
                evidence_refs=self._coerce_refs(evidence_refs),
                execution_refs=self._coerce_refs(execution_refs),
                outcome_refs=self._coerce_refs(outcome_refs),
                next_wake_at=self._optional_datetime(next_wake_at),
                next_step=next_step,
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _propose_action(
        self,
        task_ref: Mapping[str, Any],
        action_type: str,
        payload: Mapping[str, Any],
        evidence_refs: Sequence[Mapping[str, Any]],
        expected_outcome: str | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("propose_action is only available during an active AIOS turn")
        receipt = self.execution_world.propose_action(
            ActionProposalRequest(
                task_ref=ObjectRef(
                    object_id=str(task_ref["object_id"]),
                    revision=int(task_ref["revision"]),
                ),
                action_type=action_type,
                payload=dict(payload),
                expected_outcome=expected_outcome,
                evidence_refs=self._coerce_refs(evidence_refs),
            ),
            proposed_at=self._active_turn_time,
        )
        return asdict(receipt)


    def _propose_entity(
        self,
        entity_key: str,
        entity_kind: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        canonical_name: str | None = None,
        aliases: Sequence[str] = (),
        identity_claim_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("propose_entity is only available during an active AIOS turn")
        receipt = self.world_graph.propose_entity(
            EntityProposalRequest(
                entity_key=str(entity_key),
                entity_kind=str(entity_kind),
                canonical_name=canonical_name,
                aliases=tuple(str(item) for item in aliases),
                evidence_refs=self._coerce_refs(evidence_refs),
                identity_claim_refs=self._coerce_refs(identity_claim_refs),
            ),
            proposed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _revise_entity(
        self,
        entity_ref: Mapping[str, Any],
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        canonical_name: str | None = None,
        aliases: Sequence[str] | None = None,
        identity_claim_refs: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("revise_entity is only available during an active AIOS turn")
        receipt = self.world_graph.revise_entity(
            EntityRevisionRequest(
                entity_ref=ObjectRef(
                    object_id=str(entity_ref["object_id"]),
                    revision=int(entity_ref["revision"]),
                ),
                reason=str(reason),
                evidence_refs=self._coerce_refs(evidence_refs),
                canonical_name=canonical_name,
                aliases=(
                    None
                    if aliases is None
                    else tuple(str(item) for item in aliases)
                ),
                identity_claim_refs=(
                    None
                    if identity_claim_refs is None
                    else self._coerce_refs(identity_claim_refs)
                ),
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _upsert_relation(
        self,
        left_ref: Mapping[str, Any],
        relation_type: str,
        right_ref: Mapping[str, Any],
        evidence_refs: Sequence[Mapping[str, Any]],
        confidence: float,
        reason: str,
        valid_time: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("upsert_relation is only available during an active AIOS turn")
        receipt = self.world_graph.upsert_relation(
            RelationUpsertRequest(
                left_ref=ObjectRef(
                    object_id=str(left_ref["object_id"]),
                    revision=int(left_ref["revision"]),
                ),
                relation_type=str(relation_type),
                right_ref=ObjectRef(
                    object_id=str(right_ref["object_id"]),
                    revision=int(right_ref["revision"]),
                ),
                valid_time=(
                    TemporalExtent.unknown_time()
                    if valid_time is None
                    else TemporalExtent.model_validate(valid_time)
                ),
                evidence_refs=self._coerce_refs(evidence_refs),
                confidence=float(confidence),
                reason=str(reason),
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _propose_dimension(
        self,
        dimension_key: str,
        name: str,
        description: str,
        data_shape: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        why_existing_dimensions_are_insufficient: str,
        continuity_rationale: str,
        user_value_rationale: str,
        maintenance_cost_rationale: str,
        confidence: float,
        update_method: str | None = None,
        expected_value: str | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("propose_dimension is only available during an active AIOS turn")
        receipt = self.dimensions.propose(
            DimensionProposalRequest(
                dimension_key=dimension_key,
                name=name,
                description=description,
                data_shape=data_shape,
                evidence_refs=self._coerce_refs(evidence_refs),
                why_existing_dimensions_are_insufficient=why_existing_dimensions_are_insufficient,
                continuity_rationale=continuity_rationale,
                user_value_rationale=user_value_rationale,
                maintenance_cost_rationale=maintenance_cost_rationale,
                confidence=float(confidence),
                update_method=update_method,
                expected_value=expected_value,
            ),
            proposed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _transition_dimension(
        self,
        dimension_ref: Mapping[str, Any],
        new_lifecycle: str,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        related_dimension_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "transition_dimension is only available during an active AIOS turn"
            )
        receipt = self.dimensions.transition(
            DimensionTransitionRequest(
                dimension_ref=ObjectRef(
                    object_id=str(dimension_ref["object_id"]),
                    revision=int(dimension_ref["revision"]),
                ),
                new_lifecycle=new_lifecycle,
                reason=reason,
                evidence_refs=self._coerce_refs(evidence_refs),
                related_dimension_refs=self._coerce_refs(related_dimension_refs),
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)


    def _request_all_dimensions_projection(
        self,
        dimensions: Sequence[str],
        window_start: str,
        window_end: str,
        query: str | None = None,
    ) -> dict[str, Any]:
        start = datetime.fromisoformat(str(window_start).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(window_end).replace("Z", "+00:00"))
        # A single pre-read barrier is insufficient: a peer may advance the
        # owner-local Promise ledger while the index is being queried. Discard
        # that projection and retry until both sides of selection share a token.
        projection_reader = AllDimensionsProjectionService(
            store=self._cutoff_store(),
            index=self.index,
            subject_id=self.subject_id,
            max_items_per_dimension=self.all_dimensions.max_items_per_dimension,
            source_admission=self._admit_memory_source,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )
        for _attempt in range(3):
            before = self.ai_self_tracker.reconcile_pending_rapport_snapshot()
            projection = projection_reader.project(
                dimensions=dimensions,
                window_start=start,
                window_end=end,
                query=query,
                as_of=self._active_turn_time,
            )
            after = self.ai_self_tracker.reconcile_pending_rapport_snapshot()
            if before == after:
                return projection.model_dump(mode="json")
        raise RuntimeError(
            "AI-self Promise ledger kept changing during ALL_DIMENSIONS projection"
        )

    def _recommendation_source_is_admitted(
        self,
        object_id: str,
        object_type: str,
        payload: Mapping[str, Any],
        *,
        knowledge_cutoff: datetime,
    ) -> bool:
        """Apply durable, owner and pinned-CurvePoint gates to every recall path."""
        if not self._admit_memory_source_at(
            object_id,
            object_type,
            dict(payload),
            knowledge_cutoff=knowledge_cutoff,
        ):
            return False
        if object_type == ObjectType.DIMENSION_CURVE_POINT.value:
            metadata = payload.get("metadata")
            dimension = (
                str(metadata.get("dimension") or "").strip()
                if isinstance(metadata, Mapping)
                else ""
            )
            if not dimension:
                return False
            return dimension_curve_point_is_admissible(
                self.store,
                dict(payload),
                expected_dimension=dimension,
                knowledge_cutoff=knowledge_cutoff,
                expected_owner_id=self.subject_id,
            )
        return True

    def _summary_source_snapshot_is_fresh(
        self,
        summary_payload: Mapping[str, Any],
        *,
        as_of: datetime,
        ancestry: tuple[str, ...] = (),
    ) -> bool:
        """Fail closed when a CURRENT Summary no longer matches its source window.

        This is a read-side counterpart to Summary publication validation. It
        compares the complete admitted source identity set at the same knowledge
        cutoff used for the chat turn, so a newly learned CurvePoint, source
        revision, retraction, stale child Summary, or index lag cannot leave an
        old CURRENT Summary readable until the scheduler's next maintenance tick.
        """
        summary_id = str(summary_payload.get("object_id") or "")
        if (
            not summary_id
            or summary_id in ancestry
            or len(ancestry) >= 12
        ):
            return False
        metadata = summary_payload.get("metadata")
        if not isinstance(metadata, Mapping):
            return False
        dimension = derive_dimension(
            dict(summary_payload),
            ObjectType.SUMMARY.value,
        ).strip()
        if not dimension or dimension == "dim_unclassified":
            return False
        summary_time = summary_payload.get("summary_time")
        if not isinstance(summary_time, Mapping):
            return False
        raw_start, raw_end = summary_time.get("start"), summary_time.get("end")
        if not isinstance(raw_start, str) or not isinstance(raw_end, str):
            return False
        try:
            window_start = as_utc(
                datetime.fromisoformat(raw_start.replace("Z", "+00:00")),
                "summary_time.start",
            )
            window_end = as_utc(
                datetime.fromisoformat(raw_end.replace("Z", "+00:00")),
                "summary_time.end",
            )
        except (TypeError, ValueError):
            return False
        if window_end < window_start:
            return False

        granularity = str(summary_payload.get("granularity") or "")
        scale_rank = {
            "day": 0,
            "week": 1,
            "month": 2,
            "quarter": 3,
            "half_year": 4,
            "year": 5,
            "multi_year": 6,
            "multi_year_3y": 6,
            "multi_year_5y": 7,
            "decade": 8,
        }
        target_rank = scale_rank.get(granularity)
        if target_rank is None:
            return False
        include_summary_sources = target_rank > scale_rank["day"]

        coverage = summary_payload.get("coverage")
        coverage = coverage if isinstance(coverage, Mapping) else {}
        try:
            source_cap = int(coverage.get("max_source_objects") or 500)
        except (TypeError, ValueError):
            return False
        if source_cap < 1:
            return False
        scan_limit = max(source_cap + 1, min(10_000, source_cap * 8 + 64))

        subject_id = str(summary_payload.get("subject_id") or "").strip()
        if not subject_id:
            return False
        source_subjects = (
            (AI_SELF_SUBJECT_ID,)
            if subject_id == AI_SELF_SUBJECT_ID
            or dimension == AI_SELF_MAINTENANCE_DIMENSION
            else (subject_id,)
        )

        source_refs = summary_payload.get("source_refs")
        if not isinstance(source_refs, list) or not source_refs:
            return False
        expected_refs: set[tuple[str, int]] = set()
        for ref in source_refs:
            if not isinstance(ref, Mapping):
                return False
            source_id = ref.get("object_id")
            source_revision = ref.get("revision")
            if (
                not isinstance(source_id, str)
                or not source_id.strip()
                or isinstance(source_revision, bool)
                or not isinstance(source_revision, int)
                or source_revision < 1
            ):
                return False
            identity = (source_id, source_revision)
            if identity in expected_refs:
                return False
            expected_refs.add(identity)

        is_cross_dimension_digest = (
            metadata.get("summary_kind") == "cross_dimension_daily_digest"
            or dimension == "dim:daily_digest"
        )
        if is_cross_dimension_digest:
            # GarbageSourceAdmission has one deliberately narrow cross-owner
            # exception: a User-owned daily digest may aggregate only admitted
            # day Summaries from that User and the shared AI-Self World. Its
            # source dimensions differ by design, so the ordinary same-axis
            # index scan below would incorrectly reject every valid digest.
            if (
                dimension != "dim:daily_digest"
                or granularity != "day"
                or subject_id != self.subject_id
            ):
                return False
            self._catch_up_memory_index()
            cutoff_store = self._cutoff_store(as_of)
            eligible_digest_refs: set[tuple[str, int]] = set()
            digest_ancestry = (*ancestry, summary_id)
            for source_subject in (self.subject_id, AI_SELF_SUBJECT_ID):
                for child_payload in cutoff_store.iter_latest_payloads(
                    object_type=ObjectType.SUMMARY,
                    subject_id=source_subject,
                ):
                    child_id = str(child_payload.get("object_id") or "")
                    child_revision = int(child_payload.get("revision") or 0)
                    child_dimension = derive_dimension(
                        dict(child_payload),
                        ObjectType.SUMMARY.value,
                    ).strip()
                    if (
                        not child_id
                        or child_revision < 1
                        or child_id == summary_id
                        or child_payload.get("subject_id") != source_subject
                        or child_payload.get("summary_status") != "current"
                        or child_payload.get("status", "active") != "active"
                        or child_payload.get("stale")
                        or str(child_payload.get("granularity") or "") != "day"
                        or not child_dimension
                        or child_dimension in {"dim_unclassified", "dim:daily_digest"}
                    ):
                        continue
                    if not summary_window_is_within(
                        child_payload,
                        window_start=window_start,
                        window_end=window_end,
                    ):
                        continue
                    if not self._summary_source_snapshot_is_fresh(
                        child_payload,
                        as_of=as_of,
                        ancestry=digest_ancestry,
                    ):
                        continue
                    if not self._recommendation_source_is_admitted(
                        child_id,
                        ObjectType.SUMMARY.value,
                        child_payload,
                        knowledge_cutoff=as_of,
                    ):
                        continue
                    eligible_digest_refs.add((child_id, child_revision))
                    if len(eligible_digest_refs) > source_cap:
                        return False
            return eligible_digest_refs == expected_refs

        self._catch_up_memory_index()
        cutoff_store = self._cutoff_store(as_of)
        eligible_refs: set[tuple[str, int]] = set()
        next_ancestry = (*ancestry, summary_id)
        for source_subject in source_subjects:
            page = self.index.search_mind(
                subject=source_subject,
                dimension=dimension,
                time_range=(window_start, window_end),
                include_annotations=False,
                as_of=as_of,
                limit=scan_limit,
            )
            if page.lag > 0 or len(page.hits) >= scan_limit:
                return False
            for hit in page.hits:
                if hit.object_id == summary_id:
                    continue
                try:
                    source_payload = cutoff_store.get_payload(
                        hit.object_id,
                        revision=hit.revision,
                    )
                except StoreError as exc:
                    if exc.code is ErrorCode.NOT_FOUND:
                        continue
                    raise
                source_type = str(source_payload.get("object_type") or "")
                if (
                    source_payload.get("subject_id") != source_subject
                    or source_type != hit.object_type
                ):
                    continue
                if source_type == ObjectType.SUMMARY.value:
                    if not include_summary_sources:
                        continue
                    child_rank = scale_rank.get(
                        str(source_payload.get("granularity") or "")
                    )
                    if (
                        child_rank is None
                        or child_rank >= target_rank
                        or not summary_window_is_within(
                            source_payload,
                            window_start=window_start,
                            window_end=window_end,
                        )
                    ):
                        continue
                    if not self._summary_source_snapshot_is_fresh(
                        source_payload,
                        as_of=as_of,
                        ancestry=next_ancestry,
                    ):
                        continue
                if source_type == ObjectType.DIMENSION_CURVE_POINT.value:
                    if not dimension_curve_point_is_admissible(
                        self.store,
                        source_payload,
                        expected_dimension=dimension,
                        knowledge_cutoff=as_of,
                        expected_owner_id=str(
                            summary_payload.get("metadata", {}).get("ai_self_owner_id")
                            or self.subject_id
                        ),
                    ):
                        continue
                if not self._recommendation_source_is_admitted(
                    hit.object_id,
                    source_type,
                    source_payload,
                    knowledge_cutoff=as_of,
                ):
                    continue
                eligible_refs.add((hit.object_id, hit.revision))
                if len(eligible_refs) > source_cap:
                    return False

        # Match DimensionSummaryService.prepare()'s bottom-up repair: lower-scale
        # summaries can be durable while omitted from a partial/rebuilt index. Use
        # the same cutoff store, so later STALE revisions cannot erase historical
        # child summaries that were still CURRENT at this turn's knowledge cut.
        if include_summary_sources:
            for source_subject in source_subjects:
                for source_payload in cutoff_store.iter_latest_payloads(
                    object_type=ObjectType.SUMMARY,
                    subject_id=source_subject,
                ):
                    source_id = str(source_payload.get("object_id") or "")
                    source_revision = int(source_payload.get("revision") or 0)
                    identity = (source_id, source_revision)
                    source_metadata = source_payload.get("metadata")
                    source_metadata = (
                        source_metadata if isinstance(source_metadata, Mapping) else {}
                    )
                    if (
                        not source_id
                        or source_revision < 1
                        or identity in eligible_refs
                        or source_id == summary_id
                        or source_payload.get("summary_status") != "current"
                        or source_payload.get("status", "active") != "active"
                        or derive_dimension(
                            dict(source_payload),
                            ObjectType.SUMMARY.value,
                        ) != dimension
                    ):
                        continue
                    child_rank = scale_rank.get(
                        str(source_payload.get("granularity") or "")
                    )
                    if child_rank is None or child_rank >= target_rank:
                        continue
                    if not summary_window_is_within(
                        source_payload,
                        window_start=window_start,
                        window_end=window_end,
                    ):
                        continue
                    if not self._summary_source_snapshot_is_fresh(
                        source_payload,
                        as_of=as_of,
                        ancestry=next_ancestry,
                    ):
                        continue
                    if not self._recommendation_source_is_admitted(
                        source_id,
                        ObjectType.SUMMARY.value,
                        source_payload,
                        knowledge_cutoff=as_of,
                    ):
                        continue
                    eligible_refs.add(identity)
                    if len(eligible_refs) > source_cap:
                        return False
        return eligible_refs == expected_refs

    def _recommendation_delivery_guard(
        self,
        card: Any,
        *,
        as_of: datetime,
    ) -> PromptCardCheck:
        """Re-run the exact source admission policy at the model delivery boundary."""
        check = self.index.check_prompt_card(
            card.object_id,
            card.revision,
            card.object_type,
            allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
            as_of=as_of,
        )
        if not check.ok:
            return check

        # Projection-only reinterpretations inherit the trust boundary of their
        # target. Ordinary World cards are reloaded at the turn's exact cutoff.
        if card.object_type == "reinterpretation":
            target = self.index.get_annotation_target_payload(
                card.object_id,
                as_of=as_of,
            )
            if target is None:
                return PromptCardCheck(ok=False, reason="annotation_target_not_found")
            source_id, source_type, payload = target
        else:
            try:
                payload = self._cutoff_store(as_of).get_payload(
                    card.object_id,
                    revision=card.revision,
                )
            except StoreError as exc:
                if exc.code is ErrorCode.NOT_FOUND:
                    return PromptCardCheck(ok=False, reason="not_found")
                raise
            source_id = card.object_id
            source_type = card.object_type

        if not self._recommendation_source_is_admitted(
            source_id,
            source_type,
            payload,
            knowledge_cutoff=as_of,
        ):
            return PromptCardCheck(
                ok=False,
                reason="source_admission_rejected",
            )
        if source_type == ObjectType.SUMMARY.value:
            if not self._summary_source_snapshot_is_fresh(
                payload,
                as_of=as_of,
            ):
                return PromptCardCheck(
                    ok=False,
                    reason="summary_source_snapshot_stale",
                )
        return check

    def _search_hit_is_admitted(self, hit: Any) -> bool:
        """Apply one World-backed admission boundary to World and projection hits."""
        if hit.object_type == "reinterpretation":
            guard = self.index.check_prompt_card(
                hit.object_id,
                hit.revision,
                hit.object_type,
                allowed_subject_ids=(
                    self.subject_id,
                    self.ai_world.ai_subject_id,
                ),
                as_of=self._active_turn_time,
            )
            if not guard.ok:
                return False
            target = self.index.get_annotation_target_payload(
                hit.object_id,
                as_of=self._active_turn_time,
            )
            if target is None:
                return False
            target_id, target_type, target_payload = target
            return self._admit_memory_source(
                target_id,
                target_type,
                target_payload,
            )

        # World hits and projection-only annotations share the same final
        # prompt-time trust boundary. Candidate generation is rebuildable and may
        # race a new revision, retraction, tombstone, or invalidating annotation.
        guard = self.index.check_prompt_card(
            hit.object_id,
            hit.revision,
            hit.object_type,
            allowed_subject_ids=(
                self.subject_id,
                self.ai_world.ai_subject_id,
            ),
            as_of=self._active_turn_time,
        )
        if not guard.ok:
            return False
        payload = self.store.get_payload(
            hit.object_id,
            revision=hit.revision,
            knowledge_cutoff=self._active_turn_time,
        )
        return self._admit_memory_source(
            hit.object_id,
            hit.object_type,
            payload,
        )

    @staticmethod
    def _search_hit_payload(hit) -> dict[str, Any]:
        return {
            "object_id": hit.object_id,
            "revision": hit.revision,
            "object_type": hit.object_type,
            "dimension": hit.dimension,
            "excerpt": hit.excerpt,
            "retrieval_score": hit.score,
            "retrieval_source": hit.retrieval_source,
        }

    def _focus_entity(
        self,
        entity_id: str,
        query: str | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        hits = self._entity_memory_hits(
            str(entity_id),
            keywords=(() if query is None or not str(query).strip() else (str(query),)),
            limit=max(1, min(int(limit), 50)),
        )
        return [
            self._search_hit_payload(hit)
            for hit in hits
            if self._search_hit_is_admitted(hit)
        ]

    def _search_timeline(
        self,
        window_start: str,
        window_end: str,
        dimension: str | None = None,
        object_types: Sequence[str] | None = None,
        query: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        start = datetime.fromisoformat(str(window_start).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(window_end).replace("Z", "+00:00"))
        hits = self._mind_memory_hits(
            keywords=(() if query is None or not str(query).strip() else (str(query),)),
            dimension=(None if dimension is None else str(dimension)),
            object_types=(None if object_types is None else tuple(str(x) for x in object_types)),
            time_range=(start, end),
            limit=max(1, min(int(limit), 100)),
        )
        return [
            self._search_hit_payload(hit)
            for hit in hits
            if self._search_hit_is_admitted(hit)
        ]

    def _follow_relation(
        self,
        object_id: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        target = str(object_id)
        matched: list[dict[str, Any]] = []
        for subject in dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)):
            for payload in self._cutoff_store().list_payloads(
                object_type=ObjectType.RELATION,
                subject_id=subject,
            ):
                left = payload.get("left") or {}
                right = payload.get("right") or {}
                if str(left.get("object_id") or "") != target and str(right.get("object_id") or "") != target:
                    continue
                if not self._admit_memory_source(
                    str(payload.get("object_id") or ""),
                    ObjectType.RELATION.value,
                    payload,
                ):
                    continue
                matched.append(payload)
                if len(matched) >= max(1, min(int(limit), 100)):
                    return matched
        return matched

    def _compare_claims(
        self,
        claim_refs: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for ref in self._coerce_refs(claim_refs):
            payload = self._scoped_payload(
                ref.object_id,
                revision=ref.revision,
            )
            if payload.get("object_type") != ObjectType.CLAIM.value:
                raise ValueError("compare_claims accepts only Claim references")
            if not self._admit_memory_source_at(
                ref.object_id,
                ObjectType.CLAIM.value,
                payload,
                knowledge_cutoff=self._active_turn_time,
                allow_historical_claim_revision=True,
            ):
                raise ValueError("Claim rejected by source admission policy")
            result.append(
                {
                    "claim": payload,
                    "support_evidence_sets": [
                        self._scoped_payload(
                            str(item["object_id"]),
                            revision=int(item["revision"]),
                        )
                        for item in payload.get("support_evidence_set_refs") or []
                    ],
                    "counter_evidence_sets": [
                        self._scoped_payload(
                            str(item["object_id"]),
                            revision=int(item["revision"]),
                        )
                        for item in payload.get("counter_evidence_set_refs") or []
                    ],
                }
            )
        return result

    def _retrieve_original_observation(
        self,
        object_id: str,
        revision: int | None = None,
    ) -> dict[str, Any]:
        payload = self._scoped_payload(str(object_id), revision=revision)
        if payload.get("object_type") != ObjectType.OBSERVATION.value:
            raise ValueError("requested object is not an Observation")
        if not self._admit_memory_source(
            str(object_id),
            ObjectType.OBSERVATION.value,
            payload,
        ):
            raise ValueError("Observation rejected by source admission policy")
        return payload

    def _expand_recall(
        self,
        query: str,
        dimension: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        hits = self._hybrid_memory_hits(
            str(query),
            dimension=(None if dimension is None else str(dimension)),
            limit=max(1, min(int(limit), 100)),
        )
        return [
            self._search_hit_payload(hit)
            for hit in hits
            if self._search_hit_is_admitted(hit)
        ]

    def _inspect_outcome(
        self,
        outcome_ref: Mapping[str, Any],
    ) -> dict[str, Any]:
        ref = ObjectRef(
            object_id=str(outcome_ref["object_id"]),
            revision=int(outcome_ref["revision"]),
        )
        payload = self._scoped_payload(
            ref.object_id,
            revision=ref.revision,
        )
        if payload.get("object_type") != ObjectType.OUTCOME.value:
            raise ValueError("outcome_ref must point to an Outcome")
        if not self._admit_memory_source(
            ref.object_id,
            ObjectType.OUTCOME.value,
            payload,
        ):
            raise ValueError("Outcome rejected by source admission policy")
        action_ref = payload.get("action_ref") or {}
        action = self._scoped_payload(
            str(action_ref["object_id"]),
            revision=int(action_ref["revision"]),
        )
        if not self._admit_memory_source(
            str(action_ref["object_id"]),
            ObjectType.ACTION.value,
            action,
        ):
            raise ValueError("Action rejected by source admission policy")
        return {"outcome": payload, "action": action}

    def _read_cognitive_policies(
        self,
        policy_id: str | None = None,
    ) -> list[dict[str, Any]]:
        reader = self._policy_reader()
        if policy_id is not None and str(policy_id).strip():
            item = reader.latest(str(policy_id))
            if item is None:
                return []
            payload = item.model_dump(mode="json")
            return (
                [payload]
                if self._admit_memory_source(
                    item.object_id,
                    ObjectType.COGNITIVE_POLICY.value,
                    payload,
                )
                else []
            )
        result = []
        for item in reader.list_current():
            payload = item.model_dump(mode="json")
            if self._admit_memory_source(
                item.object_id,
                ObjectType.COGNITIVE_POLICY.value,
                payload,
            ):
                result.append(payload)
        return result

    def _propose_cognitive_policy(
        self,
        policy_id: str,
        scope: str,
        default_value: Any,
        current_value: Any,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        evaluation_window: str,
        allowed_range_or_choices: Any = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "propose_cognitive_policy is only available during an active AIOS turn"
            )
        receipt = self.policies.register(
            CognitivePolicyCreateRequest(
                policy_id=str(policy_id),
                scope=str(scope),
                policy_class=PolicyClass.COGNITIVE_POLICY,
                default_value=default_value,
                current_value=current_value,
                allowed_range_or_choices=allowed_range_or_choices,
                mutable_by_ai=True,
                reason=str(reason),
                evidence_refs=self._coerce_refs(evidence_refs),
                changed_by="resident_ai",
                evaluation_window=str(evaluation_window),
            ),
            changed_at=self._active_turn_time,
            actor_is_ai=True,
        )
        return asdict(receipt)


    def _form_event(
        self,
        title: str,
        interpretation: str,
        event_time: Mapping[str, Any],
        evidence_refs: Sequence[Mapping[str, Any]],
        confidence: float,
        participant_refs: Sequence[Mapping[str, Any]] = (),
        primary_claim_refs: Sequence[Mapping[str, Any]] = (),
        dimension: str = "dim:events",
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("form_event is only available during an active AIOS turn")
        receipt = self.events.form_event(
            EventWriteRequest(
                title=title,
                interpretation=interpretation,
                event_time=dict(event_time),
                evidence_refs=self._coerce_refs(evidence_refs),
                participant_refs=self._coerce_refs(participant_refs),
                primary_claim_refs=self._coerce_refs(primary_claim_refs),
                confidence=float(confidence),
                dimension=dimension,
            ),
            learned_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _transition_event(
        self,
        event_ref: Mapping[str, Any],
        new_status: str,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        replacement_title: str | None = None,
        replacement_interpretation: str | None = None,
        confidence: float | None = None,
        related_event_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("transition_event is only available during an active AIOS turn")
        receipt = self.events.transition(
            EventTransitionRequest(
                event_ref=ObjectRef(
                    object_id=str(event_ref["object_id"]),
                    revision=int(event_ref["revision"]),
                ),
                new_status=new_status,
                reason=reason,
                evidence_refs=self._coerce_refs(evidence_refs),
                replacement_title=replacement_title,
                replacement_interpretation=replacement_interpretation,
                confidence=confidence,
                related_event_refs=self._coerce_refs(related_event_refs),
            ),
            changed_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _record_communication_experience(
        self,
        scenario: str,
        style: str,
        user_reaction: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        tone: str | None = None,
        action_ref: Mapping[str, Any] | None = None,
        applicable_conditions: Mapping[str, Any] | None = None,
        counterexample_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "record_communication_experience is only available during an active AIOS turn"
            )
        parsed_action = (
            None
            if action_ref is None
            else ObjectRef(
                object_id=str(action_ref["object_id"]),
                revision=int(action_ref["revision"]),
            )
        )
        receipt = self.communication_experience.record(
            CommunicationExperienceRequest(
                scenario=scenario,
                style=style,
                tone=tone,
                user_reaction=user_reaction,
                evidence_refs=self._coerce_refs(evidence_refs),
                action_ref=parsed_action,
                applicable_conditions=dict(applicable_conditions or {}),
                counterexample_refs=self._coerce_refs(counterexample_refs),
            ),
            recorded_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _update_cognitive_policy(
        self,
        policy_id: str,
        current_value: Any,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        evaluation_window: str | None = None,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "update_cognitive_policy is only available during an active AIOS turn"
            )
        receipt = self.policies.update(
            CognitivePolicyUpdateRequest(
                policy_id=policy_id,
                current_value=current_value,
                reason=reason,
                evidence_refs=self._coerce_refs(evidence_refs),
                changed_by="resident_ai",
                evaluation_window=evaluation_window,
            ),
            changed_at=self._active_turn_time,
            actor_is_ai=True,
        )
        return asdict(receipt)

    def _rollback_cognitive_policy(
        self,
        policy_id: str,
        target_version: int,
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "rollback_cognitive_policy is only available during an active AIOS turn"
            )
        receipt = self.policies.rollback(
            policy_id,
            int(target_version),
            reason=reason,
            evidence_refs=self._coerce_refs(evidence_refs),
            changed_by="resident_ai",
            changed_at=self._active_turn_time,
            actor_is_ai=True,
        )
        return asdict(receipt)

    def _associate_topics(
        self,
        query: str,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        # Omitted / non-positive -> policy (also honours AIOS_BUDGET_* overrides);
        # an explicit argument still wins.
        narrative_tokens = resolve_context_budget_policy(
            narrative_context_tokens=max_tokens
        ).narrative_context_tokens
        card = self.topic_associator.associate_topic(
            query=str(query),
            max_tokens=narrative_tokens,
        )
        return card.as_context_card()

    def _get_effective_communication_style(
        self,
        scenario: str,
    ) -> dict[str, Any]:
        rec = self.experience_tracker.get_effective_style(str(scenario))
        avoidance = self.experience_tracker.get_avoidance_list(str(scenario))
        return {
            "scenario": rec.scenario,
            "recommended_style": rec.recommended_style,
            "recommended_tone": rec.recommended_tone,
            "posterior_score": rec.posterior_score,
            "confidence": rec.confidence,
            "sample_count": rec.sample_count,
            "avoidance_blacklist": [
                {
                    "style": rule.style,
                    "tone": rule.tone,
                    "resistance_rate": rule.resistance_rate,
                    "reason": rule.reason,
                }
                for rule in avoidance
            ],
        }

    def _record_turn_experience(
        self,
        *,
        user_input: str,
        assistant_text: str,
        user_obs_ref: ObjectRef,
        occurred_at: datetime,
    ) -> None:
        """Close the Bayesian communication adaptation loop (DEF-002 Remediation).

        Evaluates explicit and implicit user sentiment/reaction signals:
        - If user resists (e.g. '太啰嗦', '别废话', '说重点', '烦', '闭嘴', '不需要大道理'):
          records UserReaction.RESISTED against the current style, penalizing it in future turns.
        - If user ignores or gives empty/dismissive response:
          records UserReaction.IGNORED.
        - Otherwise (default cooperation / acceptance):
          records UserReaction.ACCEPTED, reinforcing successful symbiotic rapport.
        """
        user_lower = user_input.lower().strip()
        resisted_cues = ("太长", "太啰嗦", "废话", "别废话", "说重点", "烦", "闭嘴", "不需要你教", "大道理", "少废话")
        accepted_cues = ("好的", "对", "明白", "可以", "谢谢", "收到", "赞", "同意", "不错", "挺好")

        reaction = UserReaction.ACCEPTED
        if any(cue in user_lower for cue in resisted_cues):
            reaction = UserReaction.RESISTED
        elif not user_lower:
            reaction = UserReaction.IGNORED

        style = "concise" if len(assistant_text) <= 60 else "detailed"
        if "抱歉" in assistant_text or "对不起" in assistant_text:
            style = "supportive"

        try:
            self.experience_tracker.record_interaction_experience(
                scenario="daily_chat",
                style=style,
                user_reaction=reaction,
                evidence_refs=[user_obs_ref],
                recorded_at=occurred_at,
            )
        except Exception:
            # G-2: never swallow this silently — the turn's feedback would be
            # lost with no signal. The turn itself still completes; the failure
            # is observable via the counter and the warning log.
            self.experience_record_failures += 1
            _LOGGER.warning(
                "failed to record turn experience (style=%s, reaction=%s)",
                style,
                reaction,
                exc_info=True,
            )

    def _record_ai_promise(
        self,
        statement: str,
        reason: str,
        confidence: float = 1.0,
        tags: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        receipt = self.ai_self_tracker.record_promise(
            description=str(statement),
            committed_at=now,
        )
        return {
            "promise_id": receipt.promise_id,
            "revision": receipt.revision,
            "statement": receipt.description,
            "status": receipt.status.value,
            "double_entry_effect": "DEBIT_LIABILITY",
            "world_revision": receipt.world_revision,
        }

    def _reconcile_ai_promise(
        self,
        promise_id: str,
        new_status: str,
        reason: str,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        norm_status = str(new_status).lower()
        if norm_status == "fulfilled":
            receipt = self.ai_self_tracker.fulfill_promise(
                promise_id=str(promise_id),
                fulfilment_note=str(reason),
                fulfilled_at=now,
            )
        else:
            receipt = self.ai_self_tracker.cancel_promise(
                promise_id=str(promise_id),
                cancellation_reason=str(reason),
                cancelled_at=now,
            )
        return {
            "promise_id": receipt.promise_id,
            "revision": receipt.revision,
            "status": receipt.status.value,
            "double_entry_effect": "CREDIT_RED_LINE_OFFSET",
            "world_revision": receipt.world_revision,
        }

    def _inspect_ai_self_mind(self) -> dict[str, Any]:
        return self.ai_self_tracker.get_mind_summary(
            as_of=self._active_turn_time,
        )

    def _open_narrative_segment(
        self,
        dimension_key: str,
        title: str,
        start_time: str,
        reason: str,
        event_refs: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        st = datetime.fromisoformat(str(start_time).replace("Z", "+00:00"))
        refs = self._coerce_refs(event_refs or ())
        dim_refs: list[ObjectRef] = []
        if dimension_key:
            try:
                payload = self.store.get_payload(str(dimension_key))
                dim_refs.append(ObjectRef(object_id=str(dimension_key), revision=int(payload.get("revision", 1))))
            except Exception:
                pass
        receipt = self.narrative_segmenter.open_segment(
            title=str(title),
            description=str(reason),
            segment_time=TemporalExtent(start=st, end=None),
            dimension_refs=dim_refs,
            key_event_refs=refs,
            created_at=now,
        )
        return {
            "segment_id": receipt.segment_id,
            "revision": receipt.revision,
            "status": receipt.status.value,
            "world_revision": receipt.world_revision,
        }

    def _seal_narrative_segment(
        self,
        segment_id: str,
        summary: str,
        end_time: str,
        key_claim_refs: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        payload = self.store.get_payload(str(segment_id))
        seg_ref = ObjectRef(object_id=str(segment_id), revision=int(payload.get("revision", 1)))
        receipt = self.narrative_segmenter.seal_segment(
            segment_ref=seg_ref,
            reason=str(summary),
            sealed_at=now,
        )
        return {
            "segment_id": receipt.segment_id,
            "revision": receipt.revision,
            "status": receipt.status.value,
            "world_revision": receipt.world_revision,
        }

    def _record_dimension_curve_point(
        self,
        dimension_id: str,
        point_time: str,
        value: float,
        unit: str | None = None,
        evidence_refs: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        pt = datetime.fromisoformat(str(point_time).replace("Z", "+00:00"))
        refs = self._coerce_refs(evidence_refs or ())
        dim_payload = self.store.get_payload(str(dimension_id))
        dim_ref = ObjectRef(object_id=str(dimension_id), revision=int(dim_payload.get("revision", 1)))
        receipt = self.dimension_curves.record_point(
            dimension_ref=dim_ref,
            point_time=pt,
            value=float(value),
            recorded_at=now,
        )
        return {
            "point_id": receipt.point_id,
            "revision": receipt.revision,
            "dimension_id": receipt.dimension_id,
            "value": receipt.value,
            "velocity": receipt.velocity,
            "acceleration": receipt.acceleration,
            "anomaly_flag": receipt.anomaly_flag,
            "world_revision": receipt.world_revision,
        }

    def _detect_burnout_risk(
        self,
        dimension_ids: Sequence[str] | None = None,
        min_negative_streak: int = 3,
    ) -> list[dict[str, Any]]:
        warnings = self.dimension_curves.detect_burnout_risk(
            dimension_ids=list(dimension_ids) if dimension_ids else None,
            min_negative_streak=int(min_negative_streak),
        )
        return [
            {
                "dimension_id": w["dimension_id"],
                "negative_streak": w["negative_streak"],
                "current_velocity": w["current_velocity"],
                "burnout_risk": w["burnout_risk"],
                "message": w["message"],
            }
            for w in warnings
        ]

    def _propose_tool(
        self,
        tool_name: str,
        capability_gap: str,
        motivation: str,
        proposed_schema: Mapping[str, Any],
        expected_gain: str,
    ) -> dict[str, Any]:
        now = self._active_turn_time or datetime.now(timezone.utc)
        receipt = self.tool_proposals.draft_proposal(
            capability_gap=str(capability_gap),
            use_cases=[str(motivation)],
            current_limitations=[f"Missing tool: {tool_name}"],
            proposed_interface=dict(proposed_schema),
            expected_benefit=str(expected_gain),
            validation_plan="Benchmark latency and correctness against test suite",
            created_at=now,
            custom_metadata={"tool_name": str(tool_name)},
        )
        return {
            "proposal_id": receipt.proposal_id,
            "revision": receipt.revision,
            "status": receipt.status.value,
            "capability_gap": receipt.capability_gap,
            "world_revision": receipt.world_revision,
        }

    def _cognitive_policy_context(
        self,
        *,
        limit: int = 32,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        """Compact current policy view for every resident semantic entry point.

        Policies learned from direct evidence must become available to later cognition
        without requiring the model to guess a policy id first. Scope/class metadata is
        kept beside the convenience value map so a local policy is not silently treated
        as global. The full ledger remains available through read_cognitive_policies when
        this bounded context is truncated.
        """

        if limit < 1:
            raise ValueError("policy context limit must be >= 1")
        reader = self._policy_reader(as_of)
        items = [
            item
            for item in reader.list_current()
            if reader.is_effective(item)
        ]
        values: dict[str, Any] = {}
        records: list[dict[str, Any]] = []
        for item in items[:limit]:
            values[item.policy_id] = item.current_value
            records.append(
                {
                    "policy_id": item.policy_id,
                    "scope": item.scope,
                    "policy_class": item.policy_class.value,
                    "default_value": item.default_value,
                    "current_value": item.current_value,
                    "allowed_range_or_choices": item.allowed_range_or_choices,
                    "mutable_by_ai": item.mutable_by_ai,
                    "evaluation_window": item.evaluation_window,
                    "version": item.revision,
                    "previous_version": item.previous_version,
                    "rollback_pointer": item.rollback_pointer,
                }
            )
        values["_policy_records"] = records
        values["_meta"] = {
            "total": len(items),
            "included": min(len(items), limit),
            "truncated": len(items) > limit,
            "reader": "read_cognitive_policies",
        }
        return values

    def _execution_context_for_topic(
        self,
        topic: str | None,
        *,
        limit: int = 6,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        clean = "" if topic is None else str(topic).strip()
        if not clean:
            return {"related_execution_anchors": []}
        page = self.index.recall_candidates(
            clean,
            subject=self.subject_id,
            object_types=(
                ObjectType.GOAL.value,
                ObjectType.TASK.value,
                ObjectType.ACTION.value,
                ObjectType.OUTCOME.value,
            ),
            as_of=as_of,
            limit=max(1, min(int(limit), 20)),
        )
        return {
            "related_execution_anchors": [
                self._search_hit_payload(hit)
                for hit in page.hits
            ]
        }

    def _authorize_side_effect(self, spec, call, snapshot) -> bool:
        # Reads never need side-effect authorization. CognitiveRuntime calls this
        # authorizer only for side-effecting specs, but keeping the boundary explicit
        # makes the C14 rule safe to inspect/test directly as the catalog evolves.
        if not spec.side_effecting:
            return True

        # Candidate submission and a potentially irreversible confirm/retract
        # require an explicit user-interaction turn. They are never authorized by
        # Periodic Review, scheduled wakes, or background cognitive derivation.
        if spec.name in {
            "submit_garbage_review_candidate",
            "review_garbage_review_candidate",
        }:
            return snapshot.wake_reason == WakeSource.USER_INTERACTION.value

        # C14 is a bounded background cognition-derivation wake. It may persist only
        # cognition create/revise/retract operations; every other present or future
        # side-effecting capability is denied by default. The four allowed handlers
        # still pass through _validate_cognition_evidence().
        if snapshot.wake_reason == WakeSource.COGNITIVE_DERIVATION.value:
            return spec.name in _C14_COGNITIVE_SIDE_EFFECT_ALLOWLIST

        # Preserve existing authorization semantics for user turns, Periodic Review,
        # and other Wake sources.
        return spec.name in {
            "commit_claim",
            "commit_ai_world_claim",
            "submit_garbage_review_candidate",
            "review_garbage_review_candidate",
            "propose_entity",
            "revise_entity",
            "upsert_relation",
            "propose_dimension",
            "transition_dimension",
            "propose_goal",
            "transition_goal",
            "create_task",
            "transition_task",
            "create_attention_watch",
            "propose_action",
            "commit_operation_experience",
            "revise_claim",
            "retract_claim",
            "form_event",
            "transition_event",
            "record_communication_experience",
            "propose_cognitive_policy",
            "update_cognitive_policy",
            "rollback_cognitive_policy",
            "record_ai_promise",
            "reconcile_ai_promise",
            "open_narrative_segment",
            "seal_narrative_segment",
            "record_dimension_curve_point",
            "propose_tool",
        }

    def _commit_operation_experience(
        self,
        problem_type: str,
        method_path: Sequence[str],
        result_summary: str,
        positive_case_refs: Sequence[Mapping[str, Any]] = (),
        negative_case_refs: Sequence[Mapping[str, Any]] = (),
        applicability: Mapping[str, Any] | None = None,
        cost: Mapping[str, float] | None = None,
        misses: Sequence[str] = (),
        experience_state: str = "candidate",
    ) -> dict[str, Any]:
        if self._active_turn_time is None or self._active_review_request is None:
            raise RuntimeError(
                "commit_operation_experience is only available during active periodic review"
            )
        receipt = self.periodic_review.commit_operation_experience(
            OperationExperienceRequest(
                problem_type=problem_type,
                method_path=tuple(method_path),
                result_summary=result_summary,
                positive_case_refs=self._coerce_refs(positive_case_refs),
                negative_case_refs=self._coerce_refs(negative_case_refs),
                applicability=dict(applicability or {}),
                cost=dict(cost or {}),
                misses=tuple(misses),
                experience_state=experience_state,
            ),
            learned_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _validate_cognition_evidence(
        self,
        refs: Sequence[ObjectRef],
        *,
        operation: str,
    ) -> None:
        """Enforce unified evidence support closure across all wake sources.

        Ordinary user turns, Periodic Review, and Cognitive Derivation all pass
        the same mechanical resolver in CognitionEvidencePolicy. No Claim prose,
        keywords, occurrence counts, confidence score or expected answer participates.
        Every durable Claim create/revise/retract route requires leaf-grounded reality support.
        """
        self.evidence_policy.validate(refs, operation=operation)

    def _t2_claim_evidence_context(
        self,
        claim_payload: Mapping[str, Any],
        *,
        store: Any | None = None,
        max_sources: int = 3,
    ) -> dict[str, list[dict[str, Any]]]:
        """Render a small, pinned evidence preview for T2' semantic maintenance.

        The Claim and EvidenceSet graph remains authoritative. This is only a
        bounded read-only prompt projection; it never changes evidence or chooses
        a maintenance action. All referenced subjects are checked before text is
        exposed to the model.
        """
        metadata = claim_payload.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        expected_dimension = str(metadata.get("dimension") or "")
        claim_subject_id = str(claim_payload.get("subject_id") or "")
        allowed_subjects = {self.subject_id, AI_SELF_SUBJECT_ID}
        source_store = self.store if store is None else store
        knowledge_cutoff = self._active_turn_time
        if claim_subject_id not in allowed_subjects:
            raise ValueError("T2' Claim owner is outside the configured subject scope")

        def collect(
            field_name: str,
            *,
            default_role: str,
        ) -> dict[str, list[dict[str, Any]]]:
            rendered: dict[str, list[dict[str, Any]]] = {
                "support": [],
                "counter": [],
                "context": [],
            }
            for raw_set_ref in claim_payload.get(field_name) or ():
                if not isinstance(raw_set_ref, Mapping):
                    raise ValueError(f"T2' {field_name} contains an invalid EvidenceSet ref")
                set_ref = ObjectRef.model_validate(raw_set_ref)
                if set_ref.revision is None:
                    raise ValueError(f"T2' {field_name} must pin EvidenceSet revisions")
                evidence_set = source_store.get_payload(
                    set_ref.object_id,
                    revision=set_ref.revision,
                )
                if evidence_set.get("object_type") != ObjectType.EVIDENCE_SET.value:
                    raise ValueError(f"T2' {field_name} ref is not an EvidenceSet")
                evidence_set_subject = str(evidence_set.get("subject_id") or "")
                if evidence_set_subject != claim_subject_id:
                    raise ValueError(
                        f"T2' {field_name} EvidenceSet owner does not match its Claim owner"
                    )
                evidence_metadata = evidence_set.get("metadata")
                evidence_metadata = evidence_metadata if isinstance(evidence_metadata, Mapping) else {}
                if expected_dimension and evidence_metadata.get("dimension") != expected_dimension:
                    raise ValueError(f"T2' {field_name} EvidenceSet dimension mismatch")
                evidence_set_type = str(evidence_set.get("object_type") or "")
                evidence_set_check = self.index.check_prompt_card(
                    set_ref.object_id,
                    set_ref.revision,
                    evidence_set_type,
                    expected_subject_id=claim_subject_id,
                    as_of=knowledge_cutoff,
                )
                if (
                    not evidence_set_check.ok
                    or not self._admit_memory_source_at(
                        set_ref.object_id,
                        evidence_set_type,
                        evidence_set,
                        knowledge_cutoff=knowledge_cutoff,
                    )
                ):
                    continue

                # Explicit role fields are authoritative. member_refs is the
                # membership closure and commonly duplicates support_refs or
                # counter_refs; treating every member as support would relabel
                # counter evidence and can hide context provenance.
                source_roles: dict[tuple[str, int], list[str]] = {}
                source_refs: dict[tuple[str, int], ObjectRef] = {}
                for ref_field, evidence_role in (
                    ("support_refs", "support"),
                    ("counter_refs", "counter"),
                    ("context_refs", "context"),
                ):
                    for raw_member in evidence_set.get(ref_field) or ():
                        if not isinstance(raw_member, Mapping):
                            raise ValueError(f"T2' {field_name} contains an invalid source ref")
                        member = ObjectRef.model_validate(raw_member)
                        if member.revision is None:
                            raise ValueError(f"T2' {field_name} source refs must pin revisions")
                        key = (member.object_id, member.revision)
                        source_refs[key] = member
                        roles = source_roles.setdefault(key, [])
                        if evidence_role not in roles:
                            roles.append(evidence_role)

                for raw_member in evidence_set.get("member_refs") or ():
                    if not isinstance(raw_member, Mapping):
                        raise ValueError(f"T2' {field_name} contains an invalid member ref")
                    member = ObjectRef.model_validate(raw_member)
                    if member.revision is None:
                        raise ValueError(f"T2' {field_name} member refs must pin revisions")
                    key = (member.object_id, member.revision)
                    source_refs[key] = member
                    if key not in source_roles:
                        source_roles[key] = [default_role]

                for key, roles in source_roles.items():
                    member = source_refs[key]
                    try:
                        source = source_store.get_payload(
                            member.object_id,
                            revision=member.revision,
                        )
                    except StoreError as exc:
                        if exc.code is not ErrorCode.NOT_FOUND:
                            raise
                        # A missing pinned source is not prompt material. The
                        # durable ref remains in the audit graph.
                        continue
                    source_subject = str(source.get("subject_id") or "")
                    if source_subject not in allowed_subjects:
                        raise ValueError(f"T2' {field_name} source crosses allowed subjects")
                    source_type = str(source.get("object_type") or "")
                    source_check = self.index.check_prompt_card(
                        member.object_id,
                        member.revision,
                        source_type,
                        expected_subject_id=source_subject,
                        as_of=knowledge_cutoff,
                    )
                    if (
                        not source_check.ok
                        or not self._admit_memory_source_at(
                            member.object_id,
                            source_type,
                            source,
                            knowledge_cutoff=knowledge_cutoff,
                        )
                    ):
                        continue
                    raw_text = (
                        source.get("value")
                        if source.get("value") is not None
                        else source.get("content")
                        if source.get("content") is not None
                        else source.get("text")
                    )
                    if raw_text is None:
                        continue
                    excerpt = (
                        raw_text
                        if isinstance(raw_text, str)
                        else json.dumps(raw_text, ensure_ascii=False, sort_keys=True, default=str)
                    ).strip()
                    if not excerpt:
                        continue
                    for evidence_role in roles:
                        if len(rendered[evidence_role]) >= max_sources:
                            continue
                        rendered[evidence_role].append({
                            "object_id": member.object_id,
                            "revision": member.revision,
                            "object_type": source_type,
                            "subject_id": source_subject,
                            "source_kind": str(source.get("source_kind") or ""),
                            "dimension": str(
                                (source.get("metadata") or {}).get("dimension") or ""
                            ) if isinstance(source.get("metadata"), Mapping) else "",
                            "role": evidence_role,
                            "evidence_role": evidence_role,
                            "excerpt": excerpt[:320],
                        })
            return rendered

        support = collect("support_evidence_set_refs", default_role="support")
        counter = collect("counter_evidence_set_refs", default_role="counter")
        return {
            "support_evidence": support["support"] + counter["support"],
            "counter_evidence": support["counter"] + counter["counter"],
            "context_evidence": support["context"] + counter["context"],
        }

    def _commit_ai_world_claim(
        self,
        domain: str,
        statement: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        confidence: float,
        knowledge_state: str = "inferred",
        claim_type: str = "inference",
        scope_key: str | None = None,
        tags: Sequence[str] = (),
        valid_time: Mapping[str, Any] | None = None,
        unknown_items: Sequence[str] = (),
        counter_evidence_refs: Sequence[Mapping[str, Any]] = (),
        dedupe: bool = False,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "commit_ai_world_claim is only available during an active AIOS turn"
            )
        refs = self._coerce_refs(evidence_refs)
        self._validate_cognition_evidence(
            refs,
            operation="commit_ai_world_claim",
        )
        counter_refs = self._coerce_refs(counter_evidence_refs)
        if counter_refs:
            self._validate_cognition_evidence(
                counter_refs,
                operation="commit_ai_world_claim:counter_evidence",
            )
        parsed_valid_time = (
            TemporalExtent.unknown_time()
            if valid_time is None
            else TemporalExtent.model_validate(valid_time)
        )

        # Content-level dedup, opted into by the extraction pass only.
        #
        # It cannot live on the capability path: a capability call is a request
        # with its own identity, and the replay contract says a request whose
        # arguments changed must never be conflated with the original — even when
        # the statement text is the same (e.g. only `confidence` moved). Swallowing
        # that as "duplicate" broke
        # test_changed_arguments_under_the_same_call_id_are_never_applied_as_the_original.
        #
        # The extraction pass is different: it re-reads the same turn and can
        # legitimately re-derive a fact already in the anchor, so it asks for the
        # comparison explicitly.
        normalized_statement = _normalize_statement(statement)
        if dedupe and normalized_statement:
            for existing in self.ai_world.current(
                domains=(AIWorldDomain(domain),), limit=1000
            ):
                if _normalize_statement(existing.statement) == normalized_statement:
                    return {
                        "domain": existing.domain.value,
                        "dimension": existing.dimension,
                        "subject_id": existing.subject_id,
                        "claim": None,
                        "duplicate": True,
                        "matched_object_id": existing.object_id,
                    }

        receipt = self.ai_world.commit(
            AIWorldClaimRequest(
                domain=AIWorldDomain(domain),
                statement=statement,
                evidence_refs=refs,
                confidence=float(confidence),
                knowledge_state=knowledge_state,
                claim_type=claim_type,
                scope_key=scope_key,
                tags=tuple(tags),
                valid_time=parsed_valid_time,
                unknown_items=tuple(unknown_items),
                counter_evidence_refs=counter_refs,
            ),
            learned_at=self._active_turn_time,
        )
        return {
            "domain": receipt.domain.value,
            "dimension": receipt.dimension,
            "subject_id": receipt.subject_id,
            "claim": asdict(receipt.claim),
            "duplicate": False,
        }

    def _garbage_review_service(
        self,
        *,
        subject_id: str | None = None,
    ) -> GarbageReviewService:
        target_subject = self.subject_id if subject_id is None else str(subject_id).strip()
        allowed_target_subjects = {self.subject_id, AI_SELF_SUBJECT_ID}
        if target_subject not in allowed_target_subjects:
            raise ValueError("garbage review target Claim is outside user/AI-Self subject scope")
        return GarbageReviewService(
            store=self.store,
            index=self.index,
            subject_id=target_subject,
            evidence_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
        )

    def _submit_garbage_review_candidate(
        self,
        claim_ref: Mapping[str, Any],
        record_refs: Sequence[Mapping[str, Any]],
        candidate_reason: str,
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "submit_garbage_review_candidate is only available during an active AIOS turn"
            )
        target = ObjectRef(
            object_id=str(claim_ref["object_id"]),
            revision=int(claim_ref["revision"]),
        )
        target_claim = self.store.get_payload(
            target.object_id,
            revision=target.revision,
        )
        target_subject = str(target_claim.get("subject_id") or "")
        candidate = self._garbage_review_service(subject_id=target_subject).submit_candidate(
            claim_ref=target,
            record_refs=self._coerce_refs(record_refs),
            candidate_reason=candidate_reason,
            submitted_at=self._active_turn_time,
        )
        return {
            "candidate_ref": candidate.model_dump(mode="json"),
            "review_state": "pending",
            "next_capability": "review_garbage_review_candidate",
        }

    def _list_pending_garbage_review_candidates(
        self,
        limit: int = 10,
    ) -> dict[str, Any]:
        candidates = (
            *self._garbage_review_service().list_pending_candidates(),
            *self._garbage_review_service(
                subject_id=AI_SELF_SUBJECT_ID
            ).list_pending_candidates(),
        )
        unique = {item.object_id: item for item in candidates}
        ordered = sorted(
            unique.values(),
            key=lambda item: (-item.learned_at.timestamp(), item.object_id),
        )
        bounded = ordered[: max(1, min(int(limit), 50))]
        return {
            "candidates": [
                {
                    "candidate_ref": {
                        "object_id": item.object_id,
                        "revision": item.revision,
                    },
                    "subject_id": item.subject_id,
                    "target_claim_ref": item.target_claim_ref.model_dump(mode="json"),
                    "record_refs": [
                        ref.model_dump(mode="json") for ref in item.record_refs
                    ],
                    "candidate_reason": item.candidate_reason,
                    "review_state": item.review_state.value,
                    "review_reason": item.review_reason,
                }
                for item in bounded
            ],
            "total_pending": len(candidates),
        }

    def _review_garbage_review_candidate(
        self,
        candidate_ref: Mapping[str, Any],
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError(
                "review_garbage_review_candidate is only available during an active AIOS turn"
            )
        if self.garbage_review_reviewer is None:
            raise RuntimeError(
                "configured model handler does not expose the independent garbage reviewer"
            )
        target = ObjectRef(
            object_id=str(candidate_ref["object_id"]),
            revision=int(candidate_ref["revision"]),
        )
        candidate_payload = self.store.get_payload(
            target.object_id,
            revision=target.revision,
        )
        candidate_subject = str(candidate_payload.get("subject_id") or "")
        service = self._garbage_review_service(subject_id=candidate_subject)
        candidate = service.get_candidate(target)
        reviewed = service.review_candidate_with_model(
            candidate_ref=target,
            reviewer=self.garbage_review_reviewer,
            reviewed_at=self._active_turn_time,
            reviewer_id="resident_ai:independent_second_pass",
        )
        return reviewed.model_dump(mode="json")

    def _commit_claim(
        self,
        content: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        confidence: float,
        dimension: str,
        claim_type: str = "inference",
        knowledge_state: str = "inferred",
        valid_time: Mapping[str, Any] | None = None,
        unknown_items: Sequence[str] = (),
        counter_evidence_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("commit_claim is only available during an active AIOS turn")
        refs = self._coerce_refs(evidence_refs)
        self._validate_cognition_evidence(
            refs,
            operation="commit_claim",
        )
        counter_refs = self._coerce_refs(counter_evidence_refs)
        if counter_refs:
            self._validate_cognition_evidence(
                counter_refs,
                operation="commit_claim:counter_evidence",
            )
        parsed_valid_time = (
            TemporalExtent.unknown_time()
            if valid_time is None
            else TemporalExtent.model_validate(valid_time)
        )
        receipt = self.writeback.commit_claim(
            ClaimWriteRequest(
                content=content,
                evidence_refs=refs,
                confidence=float(confidence),
                dimension=dimension,
                claim_type=claim_type,
                knowledge_state=knowledge_state,
                valid_time=parsed_valid_time,
                unknown_items=tuple(unknown_items),
                counter_evidence_refs=counter_refs,
            ),
            learned_at=self._active_turn_time,
        )
        return asdict(receipt)

    def _coerce_refs(
        self,
        refs: Sequence[Mapping[str, Any]],
    ) -> tuple[ObjectRef, ...]:
        return tuple(
            ObjectRef(
                object_id=str(item["object_id"]),
                revision=int(item["revision"]),
            )
            for item in refs
        )

    def _revise_claim(
        self,
        target_ref: Mapping[str, Any],
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
        replacement_content: str,
        confidence: float | None = None,
        valid_time: Mapping[str, Any] | None = None,
        unknown_items: Sequence[str] | None = None,
        counter_evidence_refs: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("revise_claim is only available during an active AIOS turn")
        refs = self._coerce_refs(evidence_refs)
        self._validate_cognition_evidence(
            refs,
            operation="revise_claim",
        )
        counter_refs = self._coerce_refs(counter_evidence_refs)
        if counter_refs:
            self._validate_cognition_evidence(
                counter_refs,
                operation="revise_claim:counter_evidence",
            )
        target = ObjectRef(
            object_id=str(target_ref["object_id"]),
            revision=int(target_ref["revision"]),
        )
        payload = self.store.get_payload(
            target.object_id,
            revision=target.revision,
        )
        metadata = payload.get("metadata")
        is_ai_world_target = isinstance(metadata, dict) and (
            metadata.get("ai_world") is True or "ai_domain" in metadata
        )
        parsed_valid_time = (
            None
            if valid_time is None
            else TemporalExtent.model_validate(valid_time)
        )
        parsed_unknown_items = (
            None
            if unknown_items is None
            else tuple(unknown_items)
        )
        if is_ai_world_target:
            receipt = self.ai_world.revise(
                target_ref=target,
                evidence_refs=refs,
                replacement_statement=replacement_content,
                reason=reason,
                changed_at=self._active_turn_time,
                confidence=confidence,
                valid_time=parsed_valid_time,
                unknown_items=parsed_unknown_items,
                counter_evidence_refs=counter_refs,
            )
        else:
            receipt = self.revision.apply(
                ClaimRevisionRequest(
                    target_ref=target,
                    mode="revise",
                    reason=reason,
                    evidence_refs=refs,
                    replacement_content=replacement_content,
                    confidence=confidence,
                    valid_time=parsed_valid_time,
                    unknown_items=parsed_unknown_items,
                    counter_evidence_refs=counter_refs,
                ),
                changed_at=self._active_turn_time,
            )
        return asdict(receipt)

    def _retract_claim(
        self,
        target_ref: Mapping[str, Any],
        reason: str,
        evidence_refs: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        if self._active_turn_time is None:
            raise RuntimeError("retract_claim is only available during an active AIOS turn")
        refs = self._coerce_refs(evidence_refs)
        self._validate_cognition_evidence(
            refs,
            operation="retract_claim",
        )
        target = ObjectRef(
            object_id=str(target_ref["object_id"]),
            revision=int(target_ref["revision"]),
        )
        payload = self.store.get_payload(
            target.object_id,
            revision=target.revision,
        )
        metadata = payload.get("metadata")
        is_ai_world_target = isinstance(metadata, dict) and (
            metadata.get("ai_world") is True or "ai_domain" in metadata
        )
        if is_ai_world_target:
            receipt = self.ai_world.retract(
                target_ref=target,
                evidence_refs=refs,
                reason=reason,
                changed_at=self._active_turn_time,
            )
        else:
            receipt = self.revision.apply(
                ClaimRevisionRequest(
                    target_ref=target,
                    mode="retract",
                    reason=reason,
                    evidence_refs=refs,
                ),
                changed_at=self._active_turn_time,
            )
        return asdict(receipt)

    def run_due_dimension_summaries(
        self,
        *,
        now: datetime,
        scales: Sequence[str | SummaryScale] = tuple(SummaryScale),
        max_jobs: int = 64,
        dimensions: Sequence[str] | None = None,
    ) -> SummaryScheduleResult:
        """Run semantic summaries and meter their auxiliary provider invocation."""
        if self.dimension_summary_scheduler is None:
            raise RuntimeError(
                "dimension_summary_handler is required for semantic dimension summaries"
            )
        # Summary preparation consumes durable curve points directly; reconcile
        # same-process interrupted AI-self writes before selecting its sources.
        self.ai_self_tracker.reconcile_pending_rapport_snapshot()
        previous_meter_time = self._active_meter_time
        self._active_meter_time = now
        try:
            parsed = tuple(SummaryScale(item) for item in scales)
            return self.dimension_summary_scheduler.run_due(
                now=now,
                scales=parsed,
                max_jobs=max_jobs,
                dimensions=dimensions,
            )
        finally:
            self._active_meter_time = previous_meter_time

    def _record_auxiliary_model_call(
        self,
        call_kind: str,
        usage: ModelUsage | None,
        provenance: ModelCallProvenance | None,
        *,
        subject_id: str | None = None,
    ) -> None:
        """Record non-turn provider calls without writing provenance into World."""
        # A provider call remains an auditable call even when it reports neither
        # token usage nor request provenance. Persist it as unavailable with null
        # token fields rather than silently losing the invocation.
        recorded_at = self._active_meter_time or self._active_turn_time
        if recorded_at is None:
            raise RuntimeError(
                f"auxiliary model call {call_kind!r} has no active metering timestamp"
            )
        active_wake = self._active_wake_id is not None
        owner = str(subject_id or self._active_execution_subject_id())
        if owner not in self._wake_buses:
            raise ValueError(
                f"auxiliary model-call owner is outside runtime scope: {owner!r}"
            )
        self.metering.record_model_call(
            subject_id=owner,
            world_revision=int(self.store.current_world_revision()),
            recorded_at=recorded_at,
            execution_class=(
                "background"
                if active_wake
                else (
                    "user_interaction"
                    if call_kind in {"durable_memory_maintenance", "garbage_review"}
                    else "background"
                )
            ),
            wake_id=self._active_wake_id,
            session_id=self._active_session_id,
            wake_reason=call_kind,
            model_round_index=0,
            usage=usage,
            provenance=provenance,
            background_attempt_id=None,
        )

    def _structured_topic_history_signal(
        self,
        user_input: str,
    ) -> tuple[bool, str | None]:
        """Return mechanical current-world anchor signals without semantic guessing.

        Exact named anchors remain the strongest signal. When the user does not repeat
        an object's full title/name, Core may still open the history gate if the
        current utterance has at least two lexical-token overlaps with a *current*
        durable world anchor. This is candidate retrieval only: it decides whether
        historical context may help; it does not decide what the evidence means.

        Conversation Observations are deliberately excluded from this fallback so a
        long chat history cannot silently reopen proactive recall. Non-conversation
        Observations (calendar/sensor/platform/etc.) may act as factual world anchors.
        """

        current = " ".join(str(user_input).strip().split()).casefold()
        if not current:
            return False, None

        def mentioned(value: object) -> bool:
            text = " ".join(str(value or "").strip().split())
            # Single-character labels are too ambiguous for proactive injection.
            return len(text) >= 2 and text.casefold() in current

        for entity in self.world_graph.current_entities():
            labels = [entity.canonical_name, *entity.aliases]
            if any(mentioned(label) for label in labels if label):
                return True, "explicit_entity_anchor"

        for payload in self.store.list_payloads(
            object_type=ObjectType.EVENT,
            subject_id=self.subject_id,
        ):
            if mentioned(payload.get("title")):
                return True, "explicit_event_anchor"

        for goal in self.execution_world.current_goals():
            if mentioned(goal.title):
                return True, "explicit_goal_anchor"

        for task in self.execution_world.current_tasks():
            if mentioned(task.title):
                return True, "explicit_task_anchor"

        # P16 habitation exposed a false negative where a planning question depended
        # on a revised current Claim but did not repeat the later schedule/event title.
        # Use the same public lexical index as recommendation, restricted to current
        # visible structured anchors. A score >= 2 means at least two independent
        # index tokens overlap; Core still does not infer relevance or causality.
        structured_types = (
            ObjectType.CLAIM.value,
            ObjectType.EVENT.value,
            ObjectType.GOAL.value,
            ObjectType.TASK.value,
            ObjectType.ENTITY.value,
            ObjectType.RELATION.value,
            ObjectType.DIMENSION_CURVE_POINT.value,
        )
        for subject in dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)):
            structured_page = self.index.recall_candidates(
                current,
                subject=subject,
                object_types=structured_types,
                as_of=self._active_turn_time,
                limit=8,
            )
            for hit in structured_page.hits:
                if hit.score < 2:
                    continue
                payload = self.store.get_payload(
                    hit.object_id,
                    revision=hit.revision,
                    knowledge_cutoff=self._active_turn_time,
                )
                if self._admit_memory_source(hit.object_id, hit.object_type, payload):
                    return True, "indexed_current_world_anchor"


        # External factual observations may also carry current state (for example a
        # calendar entry). Old conversation turns are intentionally not eligible here;
        # those remain available through explicit history cues or model deep search.
        for subject in dict.fromkeys((self.subject_id, self.ai_world.ai_subject_id)):
            observation_page = self.index.recall_candidates(
                current,
                subject=subject,
                object_types=(ObjectType.OBSERVATION.value,),
                as_of=self._active_turn_time,
                limit=16,
            )
            for hit in observation_page.hits:
                if hit.score < 2:
                    continue
                payload = self.store.get_payload(
                    hit.object_id,
                    revision=hit.revision,
                    knowledge_cutoff=self._active_turn_time,
                )
                if not self._admit_memory_source(hit.object_id, hit.object_type, payload):
                    continue
                source_kind = str(payload.get("source_kind") or "").strip().casefold()
                metadata = payload.get("metadata")
                if not isinstance(metadata, Mapping):
                    metadata = {}
                dimension = str(metadata.get("dimension") or "").strip()
                # Conversation Observations never open the history gate; non-dialogue
                # facts in either authorized World can.
                if (
                    source_kind in {"conversation", "user_ai_interaction"}
                    or dimension == INTERACTION_DIMENSION
                ):
                    continue
                return True, "indexed_external_observation_anchor"

        return False, None

    def _turn_recovery_identity(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
    ) -> tuple[str, str, str]:
        session = session_id.strip()
        if not session:
            raise ValueError("session_id must not be blank")
        if type(turn_index) is not int or turn_index < 1:
            raise ValueError("turn_index must be a positive integer")
        if not isinstance(user_input, str):
            raise ValueError("user_input must be text")
        reject_credential_material(user_input)
        occurred_iso = canonical_utc_iso(occurred_at, "occurred_at")
        _, _, assistant_id = self.ingestor._turn_identity(session, turn_index)
        return session, occurred_iso, assistant_id

    def inspect_turn_execution(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
    ) -> TurnExecutionInspection:
        session, occurred_iso, assistant_id = self._turn_recovery_identity(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )
        status = self.turn_executions.inspect(
            subject_id=self.subject_id,
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_iso,
            assistant_id=assistant_id,
        )
        attempts = self.background_model_attempts.list_for_work(
            subject_id=self.subject_id,
            work_kind="user_turn",
            work_id=status.execution_id,
        )
        return TurnExecutionInspection(
            execution_id=status.execution_id,
            state=status.state,
            recovery_disposition=status.recovery_disposition,
            assistant_ref=status.assistant_ref,
            model_attempts=attempts,
            retry_authorized=status.retry_authorized,
            retry_count=status.retry_count,
            reconciliation_evidence=status.reconciliation_evidence,
        )

    def authorize_turn_retry(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
        evidence: str,
    ) -> TurnExecutionInspection:
        session, occurred_iso, assistant_id = self._turn_recovery_identity(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )
        self.turn_executions.authorize_retry(
            subject_id=self.subject_id,
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_iso,
            assistant_id=assistant_id,
            evidence=evidence,
        )
        return self.inspect_turn_execution(
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )

    def reconcile_turn_model_not_submitted(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
        model_round_index: int,
        reconciled_at: datetime,
        evidence: str,
    ) -> TurnExecutionInspection:
        inspected = self.inspect_turn_execution(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )
        attempt = self.background_model_attempts.inspect(
            subject_id=self.subject_id,
            work_kind="user_turn",
            work_id=inspected.execution_id,
            model_round_index=model_round_index,
        )
        if attempt is None:
            raise KeyError(
                "user-turn model attempt does not exist for the requested round"
            )
        self.background_model_attempts.reconcile_not_submitted(
            attempt.attempt_id,
            reconciled_at=reconciled_at,
            evidence=evidence,
        )
        return self.inspect_turn_execution(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )

    def recover_turn_completion(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
        evidence: str,
    ) -> TurnExecutionInspection:
        session, occurred_iso, assistant_id = self._turn_recovery_identity(
            session_id=session_id,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )
        self.turn_executions.reconcile_completed(
            subject_id=self.subject_id,
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_iso,
            assistant_id=assistant_id,
            evidence=evidence,
        )
        return self.inspect_turn_execution(
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_at,
        )

    def _catch_up_memory_index(self) -> None:
        """Do not begin ordinary-turn recall until the durable World is fully indexed."""
        for _attempt in range(128):
            if self.index.lag() == 0:
                return
            applied = self.index.catch_up()
            remaining = self.index.lag()
            if remaining == 0:
                return
            if applied <= 0:
                raise RuntimeError(
                    "search index has durable World lag but catch_up made no progress"
                )
        raise RuntimeError(
            "search index did not reach the current World revision before memory recall"
        )

    def run_turn(
        self,
        *,
        session_id: str,
        turn_index: int,
        user_input: str,
        occurred_at: datetime,
        current_topic: str | None | object = _AUTO_TOPIC,
        recent_turns: Sequence[Mapping[str, Any]] = (),
        ai_identity: Mapping[str, Any] | None = None,
        task_context: Mapping[str, Any] | None = None,
        token_budget: int | None = None,
    ) -> FusedTurnResult:
        session = session_id.strip()
        if not session:
            raise ValueError("session_id must not be blank")
        if recent_turns:
            raise ValueError(
                "P14 derives recent_turns from WorldStore; callers must not inject "
                "an externally maintained conversation history"
            )

        if type(turn_index) is not int or turn_index < 1:
            raise ValueError("turn_index must be a positive integer")
        if not isinstance(user_input, str):
            raise ValueError("user_input must be text")
        if not user_input.strip():
            raise ValueError("user_input must be non-blank text")
        reject_credential_material(user_input)
        # Caller-supplied context is part of the inference boundary too. Inspect it
        # before claiming the turn or persisting the current user observation.
        if ai_identity is not None:
            reject_credential_material_in_value(ai_identity)
        if task_context is not None:
            reject_credential_material_in_value(task_context)
        if current_topic is not _AUTO_TOPIC and current_topic is not None:
            reject_credential_material_in_value(current_topic)
        occurred_iso = canonical_utc_iso(occurred_at, "occurred_at")
        _, _, assistant_id = self.ingestor._turn_identity(session, turn_index)
        execution_id = self.turn_executions.execution_id_for(
            subject_id=self.subject_id,
            session_id=session,
            turn_index=turn_index,
        )
        # A durable assistant output is the terminal application receipt. Finish
        # the existing claim's mechanical ACK before considering any handoff:
        # never stage or reapply a metered directive after output was committed.
        status = self.turn_executions.inspect(
            subject_id=self.subject_id, session_id=session, turn_index=turn_index,
            user_input=user_input, occurred_at=occurred_iso, assistant_id=assistant_id,
        )
        if status.assistant_ref is not None or status.state == "completed":
            self.turn_executions.claim(
                subject_id=self.subject_id, session_id=session, turn_index=turn_index,
                user_input=user_input, occurred_at=occurred_iso, assistant_id=assistant_id,
            )
        exact_response = self._pending_exact_response(
            work_kind="user_turn",
            work_id=execution_id,
        )
        model_round_offset = 0
        if exact_response is None:
            self.turn_executions.claim(
                subject_id=self.subject_id, session_id=session, turn_index=turn_index,
                user_input=user_input, occurred_at=occurred_iso, assistant_id=assistant_id,
            )
            # Establish the same durable provider-attempt boundary used by FIX-002
            # before any user-turn pre-model work. If execution stops before
            # mark_dispatching(), the admitted state is durable proof that provider
            # submission did not begin; retry still requires explicit authorization.
            self.background_model_attempts.admit(
                subject_id=self.subject_id,
                work_kind="user_turn",
                work_id=execution_id,
                wake_reason=WakeSource.USER_INTERACTION.value,
                model_round_index=0,
                world_revision=int(self.store.current_world_revision()),
                admitted_at=occurred_at,
            )
        else:
            # Durable exact provider bytes exist for this turn's attempt/round, so the
            # ordinary entrypoint may resume that same attempt without any provider
            # call. This is mechanically authorized by the exact-response journal, not
            # by an operator semantic decision, and it never authorizes a retry.
            model_round_offset = exact_response[0].model_round_index
            self.turn_executions.authorize_exact_response_recovery(
                subject_id=self.subject_id,
                session_id=session,
                turn_index=turn_index,
                user_input=user_input,
                occurred_at=occurred_iso,
                assistant_id=assistant_id,
                evidence=(
                    "exact provider response durably staged for attempt "
                    f"{exact_response[0].attempt_id} round "
                    f"{exact_response[0].model_round_index} with fingerprint "
                    f"{exact_response[1].response_fingerprint}"
                ),
            )
        # Corrective-001: only after deterministic round-0 attempt admission is
        # durable do we promote the turn out of the explicit pre-attempt protocol.
        # A crash before this line is therefore mechanically recoverable; a crash
        # after it delegates disposition to the shared attempt ledger.
        self.turn_executions.mark_initial_attempt_admitted(
            subject_id=self.subject_id,
            session_id=session,
            turn_index=turn_index,
            user_input=user_input,
            occurred_at=occurred_iso,
            assistant_id=assistant_id,
        )

        # Repair pending AI-self projections before capturing this turn's
        # knowledge-cutoff reads, recall cards, and ALL_DIMENSIONS snapshots.
        self.ai_self_tracker.reconcile_pending_rapport_snapshot()
        self.attention_watches.expire_due(now=occurred_at)

        # The current user utterance enters the world before model inference. The
        # continuity view deliberately excludes this incomplete current turn and
        # rebuilds prior dialogue from canonical observations.
        user_commit = self.ingestor.commit_user_input(
            session_id=session,
            turn_index=turn_index,
            user_text=user_input,
            occurred_at=occurred_at,
        )
        # A single catch_up call applies at most 50,000 revisions. A restarted
        # or rebuilt projection can be further behind; never select memory from
        # a partial index on the first ordinary turn.
        self._catch_up_memory_index()

        effective_token_budget = (
            self.context_controller.default_token_budget
            if token_budget is None
            else int(token_budget)
        )
        summary_trigger_tokens = max(
            128,
            int(effective_token_budget * 0.65),
        )
        continuity_snapshot = self._continuity_reader(occurred_at).snapshot(
            session_id=session,
            before_turn=turn_index,
            recent_turn_limit=self.recent_turn_limit,
            summary_chunk_turns=self.summary_chunk_turns,
            summary_trigger_tokens=summary_trigger_tokens,
        )

        structured_history_signal, structured_signal_reason = (
            self._structured_topic_history_signal(user_input)
        )

        if current_topic is _AUTO_TOPIC:
            topic_state = self.topic_state.resolve(
                user_input=user_input,
                recent_turns=continuity_snapshot.recent_turns,
                explicit_topic=None,
                structured_history_signal=structured_history_signal,
                structured_signal_reason=structured_signal_reason,
            )
        elif current_topic is None:
            # Compatibility and explicit control: callers that deliberately pass
            # current_topic=None are closing the proactive-memory topic gate for
            # this turn. Callers that omit current_topic get Core-owned topic state.
            topic_state = TopicState(
                topic=None,
                gate_open=False,
                history_may_help=False,
                reason="explicit_no_topic_override",
            )
        else:
            topic_state = self.topic_state.resolve(
                user_input=user_input,
                recent_turns=continuity_snapshot.recent_turns,
                explicit_topic=str(current_topic),
                structured_history_signal=structured_history_signal,
                structured_signal_reason=structured_signal_reason,
            )
        policy_reader = self._policy_reader(occurred_at)
        raw_recommendation_limit = policy_reader.effective_value(
            "memory.recommendation_limit",
            self.recommender.default_limit,
        )
        try:
            effective_recommendation_limit = max(
                1,
                min(int(raw_recommendation_limit), 20),
            )
        except (TypeError, ValueError):
            effective_recommendation_limit = self.recommender.default_limit

        recommender = ProactiveMemoryRecommender(
            index=self.index,
            store=self._cutoff_store(occurred_at),
            default_limit=self.recommender.default_limit,
            vector_index=self.vector_index,
            source_admission=(
                lambda object_id, object_type, payload: self._recommendation_source_is_admitted(
                    object_id,
                    object_type,
                    payload,
                    knowledge_cutoff=occurred_at,
                )
            ),
        )
        recommendation: RecommendationBundle

        def _build_continuity_context():
            current_identity = (
                dict(ai_identity)
                if ai_identity is not None
                else self._ai_world_core_context(occurred_at, per_domain=3)
            )
            current_mind_summary = self.ai_self_tracker.get_mind_summary(
                as_of=occurred_at
            )
            current_identity.setdefault(
                "symbiotic_posture", current_mind_summary["posture"]
            )
            current_identity.setdefault(
                "rapport_score", current_mind_summary["rapport_score"]
            )
            current_identity.setdefault(
                "rapport_tier", current_mind_summary["rapport_tier"]
            )
            current_identity.setdefault(
                "rapport_history", list(current_mind_summary["rapport_history"])
            )
            current_identity.setdefault(
                "active_promise_count",
                len(current_mind_summary["outstanding_promises"]),
            )
            # Open promises and invariant constraints are part of the identity
            # anchor, not bookkeeping.
            current_identity.setdefault(
                "outstanding_promises",
                list(current_mind_summary["outstanding_promises"]),
            )
            current_identity.setdefault(
                "ethical_invariants",
                list(current_mind_summary["ethical_invariants"]),
            )
            return current_identity

        continuity_context = _build_continuity_context()

        current_task_context = dict(task_context or {})
        current_task_context["topic_state"] = topic_state.model_dump(mode="json")
        current_task_context["cognitive_policy_context"] = (
            self._cognitive_policy_context(as_of=occurred_at)
        )
        current_task_context["cognitive_policy_context"][
            "memory.recommendation_limit"
        ] = effective_recommendation_limit
        current_task_context["cognitive_policy_context"].setdefault(
            "communication.detail_level",
            policy_reader.effective_value(
                "communication.detail_level",
                None,
            ),
        )
        automatic_execution_context = self._execution_context_for_topic(
            topic_state.topic,
            as_of=occurred_at,
        )
        current_task_context.setdefault(
            "related_execution_anchors",
            automatic_execution_context["related_execution_anchors"],
        )
        current_task_context["current_user_observation_ref"] = {
            "object_id": user_commit.observation_id,
            "revision": 1,
        }
        current_task_context["conversation_continuity"] = {
            "session_id": session,
            "recent_turn_count": len(continuity_snapshot.recent_turns),
            "round_summary_count": len(continuity_snapshot.round_summaries),
            "summary_index_capability": "list_conversation_summaries",
            "summary_search_capability": "search_conversation_summaries",
            "raw_drill_down_capability": "drill_down_conversation",
            "pending_round_summary": (
                None
                if continuity_snapshot.pending_summary is None
                else {
                    "turn_start": continuity_snapshot.pending_summary.turn_start,
                    "turn_end": continuity_snapshot.pending_summary.turn_end,
                    "source_count": len(
                        continuity_snapshot.pending_summary.sources
                    ),
                }
            ),
        }

        def _prompt_card_guard(card: Any) -> Any:
            return self._recommendation_delivery_guard(
                card,
                as_of=occurred_at,
            )

        def _assemble_prompt_context():
            return self.context_controller.assemble(
                user_input=user_input,
                current_topic=topic_state.topic,
                recommendation=recommendation,
                recent_turns=continuity_snapshot.recent_turns,
                conversation_summaries=continuity_snapshot.round_summaries,
                ai_identity=continuity_context,
                world_map=self._world_map_context(occurred_at),
                task_context=current_task_context,
                capability_catalog=self._cockpit_capability_catalog(),
                token_budget=token_budget,
                card_guard=_prompt_card_guard,
            )

        self._active_turn_time = occurred_at
        self._active_meter_time = occurred_at
        self._active_session_id = session
        self._active_wake_id = None
        self._active_user_turn_execution_id = execution_id
        extracted_facts: tuple[dict[str, Any], ...] = ()
        extraction_error: str | None = None
        try:
            # Pin the same historical revision around every owner read and the
            # complete context assembly. A peer write can land between User and
            # AI-Self pages, so any changed cutoff, watermark gap, or Promise/Rapport
            # fingerprint invalidates the entire bundle and both derived contexts.
            for _attempt in range(3):
                fingerprint_before = (
                    self.ai_self_tracker.reconcile_pending_rapport_snapshot()
                )
                world_revision_before = int(
                    self.store.world_revision_at_knowledge_cutoff(occurred_at)
                )
                index_watermark_before = int(self.index.watermark())
                if index_watermark_before < world_revision_before:
                    self._catch_up_memory_index()
                    continue

                try:
                    recommendation = recommender.recommend(
                        current_topic=topic_state.topic,
                        subject_id=self.subject_id,
                        source_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
                        exclude_session_id=session,
                        limit=effective_recommendation_limit,
                        history_needed=topic_state.history_may_help,
                        antecedent_fallback=topic_state.antecedent_recall_needed,
                        memory_directive_reference=topic_state.memory_directive_reference,
                        current_utterance=user_input,
                        as_of=occurred_at,
                    )
                except RecommendationSnapshotUnavailable:
                    self._catch_up_memory_index()
                    continue

                continuity_context = _build_continuity_context()
                context = _assemble_prompt_context()

                fingerprint_after = (
                    self.ai_self_tracker.reconcile_pending_rapport_snapshot()
                )
                index_watermark_after = int(self.index.watermark())
                world_revision_after = int(
                    self.store.world_revision_at_knowledge_cutoff(occurred_at)
                )
                # Re-sample after the index read as well: an in-cutoff write can land
                # after the preceding cutoff query but before the watermark sample.
                fingerprint_final = (
                    self.ai_self_tracker.reconcile_pending_rapport_snapshot()
                )
                index_watermark_final = int(self.index.watermark())
                world_revision_final = int(
                    self.store.world_revision_at_knowledge_cutoff(occurred_at)
                )

                stable_world_snapshot = (
                    world_revision_before
                    == world_revision_after
                    == world_revision_final
                    == recommendation.world_revision
                    and index_watermark_before >= world_revision_final
                    and index_watermark_after >= world_revision_final
                    and index_watermark_final >= world_revision_final
                    and recommendation.index_watermark >= world_revision_final
                )
                stable_rapport_snapshot = (
                    fingerprint_before == fingerprint_after == fingerprint_final
                )
                if stable_rapport_snapshot and stable_world_snapshot:
                    break
                self._catch_up_memory_index()
            else:
                raise RuntimeError(
                    "memory source World revision kept changing before ordinary-turn model delivery"
                )
            runtime_result = self.cognitive_runtime.run_turn(
                user_input,
                wake_reason="user_interaction",
                cockpit=context.as_cockpit(),
                model_round_offset=model_round_offset,
            )
        finally:
            self._active_turn_time = None
            self._active_meter_time = None
            self._active_session_id = None
            self._active_wake_id = None
            self._active_user_turn_execution_id = None

        assistant_text = runtime_result.response or ""
        assistant_commit = None
        if not runtime_result.silenced and assistant_text.strip():
            assistant_commit = self.ingestor.commit_assistant_output(
                session_id=session,
                turn_index=turn_index,
                assistant_text=assistant_text,
                occurred_at=occurred_at,
            )

        # T2' receives current claim cards for semantic maintenance. Core binds
        # evidence to this turn and validates exact target revision/domain/owner.
        if self.durable_fact_extractor is not None and assistant_commit is not None:
            self._active_turn_time = occurred_at
            self._active_meter_time = occurred_at
            self._active_session_id = session
            try:
                self.index.catch_up()
                current_claims = []
                cutoff_store = self._cutoff_store(occurred_at)
                for claim_index, item in enumerate(self._ai_world_reader(occurred_at).current(
                    domains=(AIWorldDomain.USER_UNDERSTANDING,
                             AIWorldDomain.RELATIONSHIP, AIWorldDomain.SELF),
                    limit=200,
                )):
                    claim_payload = cutoff_store.get_payload(
                        item.object_id,
                        revision=item.revision,
                    )
                    evidence_context = (
                        self._t2_claim_evidence_context(
                            claim_payload,
                            store=cutoff_store,
                        )
                        if claim_index < 24
                        else {"support_evidence": [], "counter_evidence": [], "context_evidence": []}
                    )
                    current_claims.append({
                        "object_id": item.object_id,
                        "revision": item.revision,
                        "domain": item.domain.value,
                        "subject_id": item.subject_id,
                        "dimension": item.dimension,
                        "statement": item.statement,
                        "scope_key": item.scope_key,
                        "confidence": item.confidence,
                        "tags": list(item.tags),
                        "knowledge_state": item.knowledge_state.value,
                        "claim_type": item.claim_type.value,
                        "valid_time": item.valid_time.model_dump(mode="json"),
                        "unknown_items": list(item.unknown_items),
                        **evidence_context,
                    })
                if self._durable_extractor_accepts_current_claims:
                    raw_facts = self.durable_fact_extractor(
                        user_input, assistant_text, current_claims=current_claims
                    )
                else:
                    raw_facts = self.durable_fact_extractor(user_input, assistant_text)
                current_by_ref = {
                    (item["object_id"], item["revision"]): item for item in current_claims
                }
                # Validate the entire proposal before applying any writes. This
                # prevents a valid first action being persisted when a malformed or
                # stale later action would otherwise fail halfway through the batch.
                seen_targets: set[tuple[str, int]] = set()
                allowed_actions = {"add", "keep", "revise", "retract", "uncertain"}
                for proposed in raw_facts:
                    if not isinstance(proposed, Mapping):
                        raise ValueError("T2' action must be a mapping")
                    proposed_domain = str(proposed.get("domain") or "").strip()
                    if proposed_domain not in {
                        AIWorldDomain.USER_UNDERSTANDING.value,
                        AIWorldDomain.RELATIONSHIP.value,
                        AIWorldDomain.SELF.value,
                    }:
                        raise ValueError("T2' action has an unsupported memory domain")
                    proposed_action = str(proposed.get("action") or "add").strip().lower()
                    if proposed_action not in allowed_actions:
                        raise ValueError(f"unsupported T2' action {proposed_action!r}")
                    if proposed_action == "add":
                        if not str(proposed.get("statement") or "").strip():
                            raise ValueError("T2' add action requires a non-blank statement")
                        try:
                            confidence = float(proposed.get("confidence", 0.9))
                        except (TypeError, ValueError) as exc:
                            raise ValueError("T2' add confidence must be numeric") from exc
                        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                            raise ValueError("T2' add confidence must be between 0 and 1")
                        tags = proposed.get("tags") or ["core_context"]
                        if (
                            not isinstance(tags, Sequence)
                            or isinstance(tags, (str, bytes))
                            or any(not isinstance(tag, str) or not tag.strip() for tag in tags)
                        ):
                            raise ValueError("T2' add tags must be a sequence of non-blank strings")
                        continue
                    if proposed_action == "uncertain":
                        if not str(proposed.get("reason") or "").strip():
                            raise ValueError("T2' uncertain action requires a reason")
                        continue

                    proposed_ref = proposed.get("target_ref")
                    if not isinstance(proposed_ref, Mapping):
                        raise ValueError("T2' maintenance action lacks exact target_ref")
                    proposed_id = str(proposed_ref.get("object_id") or "")
                    proposed_revision = proposed_ref.get("revision")
                    if (
                        not proposed_id
                        or not isinstance(proposed_revision, int)
                        or isinstance(proposed_revision, bool)
                        or proposed_revision < 1
                    ):
                        raise ValueError("T2' target_ref is invalid")
                    target_key = (proposed_id, proposed_revision)
                    if target_key in seen_targets:
                        raise ValueError(
                            "T2' emitted multiple maintenance actions for one Claim revision"
                        )
                    seen_targets.add(target_key)

                    candidate = current_by_ref.get(target_key)
                    if candidate is None or candidate["domain"] != proposed_domain:
                        raise ValueError(
                            "T2' target is not a supplied current claim in this domain"
                        )
                    latest = self.store.get_payload(proposed_id)
                    metadata = latest.get("metadata")
                    if (
                        int(latest.get("revision") or 0) != proposed_revision
                        or not isinstance(metadata, Mapping)
                        or metadata.get("ai_world") is not True
                        or metadata.get("ai_domain") != proposed_domain
                        or latest.get("subject_id") != candidate["subject_id"]
                    ):
                        raise ValueError(
                            "T2' target revision/owner/domain changed before write"
                        )
                    if not str(proposed.get("reason") or "").strip():
                        raise ValueError("T2' maintenance action requires reason")
                    if proposed_action == "revise":
                        if not str(proposed.get("replacement_statement") or "").strip():
                            raise ValueError("T2' revise requires replacement_statement")
                        try:
                            confidence = float(proposed.get("confidence", candidate["confidence"]))
                        except (TypeError, ValueError) as exc:
                            raise ValueError("T2' revise confidence must be numeric") from exc
                        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                            raise ValueError("T2' revise confidence must be between 0 and 1")
                persisted: list[dict[str, Any]] = []
                for fact in raw_facts:
                    if not isinstance(fact, Mapping):
                        continue
                    domain = str(fact.get("domain") or "").strip()
                    if domain not in {
                        AIWorldDomain.USER_UNDERSTANDING.value,
                        AIWorldDomain.RELATIONSHIP.value, AIWorldDomain.SELF.value,
                    }:
                        continue
                    action = str(fact.get("action") or "add").strip().lower()
                    evidence_refs = [{"object_id": user_commit.observation_id, "revision": 1}]
                    if domain in {AIWorldDomain.RELATIONSHIP.value, AIWorldDomain.SELF.value}:
                        evidence_refs.append({
                            "object_id": assistant_commit.observation_id, "revision": 1
                        })
                    if action == "add":
                        receipt = self._commit_ai_world_claim(
                            domain=domain, statement=str(fact.get("statement") or ""),
                            evidence_refs=evidence_refs,
                            confidence=float(fact.get("confidence", 0.9)),
                            tags=tuple(fact.get("tags") or ["core_context"]), dedupe=True,
                        )
                        claim = receipt.get("claim")
                        claim_id = (
                            claim.get("claim_id")
                            if isinstance(claim, Mapping)
                            else receipt.get("matched_object_id")
                        )
                        persisted.append({
                            **receipt,
                            "action": "add",
                            "claim_id": claim_id,
                            "matched_object_id": receipt.get("matched_object_id"),
                        })
                        continue
                    if action in {"keep", "revise", "retract"}:
                        target_ref = fact.get("target_ref")
                        if not isinstance(target_ref, Mapping):
                            raise ValueError("T2' action lacks exact target_ref")
                        target_id = str(target_ref.get("object_id") or "")
                        target_revision = target_ref.get("revision")
                        if (not target_id or not isinstance(target_revision, int)
                                or isinstance(target_revision, bool)):
                            raise ValueError("T2' target_ref is invalid")
                        candidate = current_by_ref.get((target_id, target_revision))
                        if candidate is None or candidate["domain"] != domain:
                            raise ValueError("T2' target is not a supplied current claim in this domain")
                        latest = self.store.get_payload(target_id)
                        metadata = latest.get("metadata")
                        if (int(latest.get("revision") or 0) != target_revision
                                or not isinstance(metadata, Mapping)
                                or metadata.get("ai_world") is not True
                                or metadata.get("ai_domain") != domain
                                or latest.get("subject_id") != candidate["subject_id"]):
                            raise ValueError("T2' target revision/owner/domain changed before write")
                        reason = str(fact.get("reason") or "").strip()
                        if not reason:
                            raise ValueError("T2' action requires reason")
                        exact = {"object_id": target_id, "revision": target_revision}
                        if action == "keep":
                            persisted.append({"action": "keep", "domain": domain,
                                              "target_ref": exact, "duplicate": True,
                                              "reason": reason})
                        elif action == "revise":
                            replacement = str(fact.get("replacement_statement") or "").strip()
                            if not replacement:
                                raise ValueError("T2' revise requires replacement_statement")
                            persisted.append({"action": "revise", "domain": domain,
                                "target_ref": exact, "duplicate": False,
                                "revision": self._revise_claim(
                                    target_ref=exact, reason=reason, evidence_refs=evidence_refs,
                                    replacement_content=replacement,
                                    confidence=float(fact.get("confidence", candidate["confidence"])),
                                )})
                        else:
                            persisted.append({"action": "retract", "domain": domain,
                                "target_ref": exact, "duplicate": False,
                                "revision": self._retract_claim(
                                    target_ref=exact, reason=reason, evidence_refs=evidence_refs
                                )})
                        continue
                    if action == "uncertain":
                        persisted.append({"action": "uncertain", "domain": domain,
                                          "reason": str(fact.get("reason") or "insufficient evidence")})
                        continue
                    raise ValueError(f"unsupported T2' action {action!r}")
                extracted_facts = tuple(persisted)
            except Exception as exc:  # noqa: BLE001
                extraction_error = f"{type(exc).__name__}: {exc}"
            finally:
                self._active_turn_time = None
                self._active_meter_time = None
                self._active_session_id = None

        commit = ConversationCommit(
            world_revision=(
                assistant_commit.world_revision
                if assistant_commit is not None
                else user_commit.world_revision
            ),
            user_observation_id=user_commit.observation_id,
            assistant_observation_id=(
                assistant_commit.observation_id
                if assistant_commit is not None
                else None
            ),
            idempotent_replay=(
                user_commit.idempotent_replay
                and (
                    assistant_commit.idempotent_replay
                    if assistant_commit is not None
                    else True
                )
            ),
            user_world_revision=user_commit.world_revision,
            assistant_world_revision=(
                assistant_commit.world_revision
                if assistant_commit is not None
                else None
            ),
        )
        self.index.catch_up()
        rolling_window = self.active_rolling_windows.setdefault(
            session,
            # max_active_turns / max_token_budget omitted: ActiveRollingWindow
            # resolves them from the shared policy (AIOS_BUDGET_* honoured).
            ActiveRollingWindow(
                session_id=session,
                subject_id=self.subject_id,
                store=self.store,
            ),
        )
        rolling_window.record_turn(
            turn_index=turn_index,
            user_text=user_input,
            assistant_text=assistant_text if assistant_commit is not None else None,
            user_observation_ref=ObjectRef(object_id=user_commit.observation_id, revision=1),
            assistant_observation_ref=(
                ObjectRef(object_id=assistant_commit.observation_id, revision=1)
                if assistant_commit is not None
                else None
            ),
            occurred_at=occurred_at,
        )

        # DEF-002: Close Bayesian communication adaptation loop automatically
        if assistant_commit is not None:
            self._record_turn_experience(
                user_input=user_input,
                assistant_text=assistant_text,
                user_obs_ref=ObjectRef(object_id=user_commit.observation_id, revision=1),
                occurred_at=occurred_at,
            )

        # Summarization is maintenance after the user-visible turn. Deterministic
        # code decides when a closed range needs summarization; an injected real
        # model handler supplies only the descriptive text. Failure never rewrites
        # or deletes raw dialogue, and is surfaced to the caller for audit/repair.
        summary_commits: list[RoundSummaryCommit] = []
        summary_error: str | None = None
        if (
            self.round_summary_handler is not None
            and self.max_round_summaries_per_turn > 0
        ):
            try:
                for _ in range(self.max_round_summaries_per_turn):
                    request = self.continuity.prepare_next_round_summary(
                        session_id=session,
                        before_turn=turn_index + 1,
                        recent_turn_limit=self.recent_turn_limit,
                        summary_chunk_turns=self.summary_chunk_turns,
                        summary_trigger_tokens=summary_trigger_tokens,
                    )
                    if request is None:
                        break
                    content = self.round_summary_handler(request)
                    summary_commits.append(
                        self.continuity.commit_round_summary(
                            request,
                            content=content,
                            generated_at=occurred_at,
                        )
                    )
            except Exception as exc:
                summary_error = f"{type(exc).__name__}: {exc}"

        self.index.catch_up()
        self.turn_executions.complete(
            subject_id=self.subject_id, session_id=session, turn_index=turn_index,
        )
        return FusedTurnResult(
            runtime=runtime_result,
            recommendation=recommendation,
            context=context,
            conversation_commit=commit,
            continuity_summary_commits=tuple(summary_commits),
            continuity_summary_error=summary_error,
            extracted_durable_facts=extracted_facts,
            durable_fact_extraction_error=extraction_error,
        )



    def _c14_wake_summaries_are_operational(self, wake: Any) -> bool:
        """Check every pinned Summary before dispatching a queued C14 Wake.

        Direct C14 Wakes carry one summary_ref. C14 AttentionBundles carry the
        same pointer on each member. Historical summaries remain readable; this
        gate only stops stale queued work from invoking the Resident after its
        registered dimension has left an operational lifecycle.
        """
        if wake.wake_source is WakeSource.COGNITIVE_DERIVATION:
            raw_refs = [wake.metadata.get("summary_ref")]
        elif wake.wake_source is WakeSource.ATTENTION_BUNDLE:
            bundle = wake.metadata.get("attention_bundle")
            if not isinstance(bundle, Mapping):
                return True
            if bundle.get("execution_contract") != AttentionRouter.C14_EXECUTION_CONTRACT:
                return True
            members = bundle.get("members")
            if not isinstance(members, list) or not members:
                return False
            raw_refs = []
            for member in members:
                if not isinstance(member, Mapping):
                    return False
                if member.get("wake_source") != WakeSource.COGNITIVE_DERIVATION.value:
                    return False
                raw_refs.append(member.get("summary_ref"))
        else:
            return True

        for raw_ref in raw_refs:
            if not isinstance(raw_ref, Mapping):
                return False
            try:
                summary_ref = ObjectRef.model_validate(raw_ref)
                if summary_ref.revision is None:
                    return False
                summary_payload = self.store.get_payload(
                    summary_ref.object_id,
                    revision=summary_ref.revision,
                )
            except (StoreError, TypeError, ValueError):
                return False
            if (
                summary_payload.get("object_type") != ObjectType.SUMMARY.value
                or str(summary_payload.get("subject_id") or "") != str(wake.subject_id)
            ):
                return False

            owner_scheduler = CognitiveDerivationScheduler(
                store=self.store,
                index=self.index,
                wake_bus=self._wake_bus_for_subject(str(wake.subject_id)),
                subject_id=str(wake.subject_id),
                allowed_subject_ids=(self.subject_id, AI_SELF_SUBJECT_ID),
                evidence_policy=self.evidence_policy,
            )
            summary, _reason = owner_scheduler._current_eligible_summary(summary_ref)
            if summary is None:
                return False
        return True

    def _wake_bus_for_subject(self, subject_id: str) -> WakeBus:
        bus = self._wake_buses.get(str(subject_id))
        if bus is None:
            raise ValueError(
                f"Wake owner is outside the runtime's private World scope: {subject_id!r}"
            )
        return bus

    def _attention_router_for_subject(self, subject_id: str) -> AttentionRouter:
        router = self._attention_routers.get(str(subject_id))
        if router is None:
            raise ValueError(
                f"Wake owner is outside the runtime's private World scope: {subject_id!r}"
            )
        return router

    def dispatch_next_pending_wake(
        self,
        *,
        now: datetime,
        step0: Step0GateInput | None = None,
        token_budget: int | None = None,
    ) -> WakeDispatchRunResult | None:
        """Advance due work and dispatch the highest-priority owner-scoped Wake."""
        self.attention_watches.expire_due(now=now)
        self.execution_world.wake_due_tasks(now=now)

        candidates = [
            wake
            for router in self._attention_routers.values()
            if (wake := router.next_dispatchable(
                now=now,
                background_batch_window_seconds=(
                    self.attention_scheduling_policy.background_batch_window_seconds
                ),
            )) is not None
        ]
        if not candidates:
            return None
        # Compare candidates across owners without merging their private Wakes.
        # run_wake will apply batching only within the selected owner's router.
        wake = min(
            candidates,
            key=lambda item: (
                -item.priority,
                as_utc(item.first_hit_at, "first_hit_at"),
                item.object_id,
            ),
        )
        return self.run_wake(
            wake_ref=ObjectRef(
                object_id=wake.object_id,
                revision=wake.revision,
            ),
            now=now,
            step0=step0,
            token_budget=token_budget,
        )


    def run_wake(
        self,
        *,
        wake_ref: ObjectRef | Mapping[str, Any],
        now: datetime,
        step0: Step0GateInput | None = None,
        token_budget: int | None = None,
    ) -> WakeDispatchRunResult:
        """Dispatch one durable non-conversation Wake through the resident runtime.

        This is the constitutional C09 bridge between deterministic Wake creation
        and semantic model judgment. It does not create a synthetic user
        Conversation Observation and it never interprets the trigger in code.
        """

        ref = (
            wake_ref
            if isinstance(wake_ref, ObjectRef)
            else ObjectRef(
                object_id=str(wake_ref["object_id"]),
                revision=int(wake_ref["revision"]),
            )
        )
        if ref.revision is None:
            raise ValueError("wake_ref must pin an exact revision")

        exact_payload = self.store.get_payload(
            ref.object_id,
            revision=ref.revision,
        )
        if exact_payload.get("object_type") != "wake":
            raise ValueError("wake_ref must point to a Wake object")
        wake_owner = str(exact_payload.get("subject_id") or "")
        wake_bus = self._wake_bus_for_subject(wake_owner)
        attention_router = self._attention_router_for_subject(wake_owner)

        initial_wake = wake_bus.current_wake(ref.object_id)
        initial_attention_class = wake_bus.attention_class_for_wake(
            initial_wake
        )
        bundle_excluded_sources = {
            WakeSource.SAFETY,
            WakeSource.PERIODIC_REVIEW,
            WakeSource.USER_INTERACTION,
            WakeSource.ATTENTION_BUNDLE,
        }
        if (
            initial_wake.wake_state.value in {"new", "queued"}
            and initial_wake.wake_source not in bundle_excluded_sources
            and initial_attention_class is AttentionClass.BACKGROUND
        ):
            bundle = attention_router.bundle_pending(
                now=now,
                window_seconds=(
                    self.attention_scheduling_policy.background_batch_window_seconds
                ),
                max_wakes=self.attention_scheduling_policy.background_bundle_max_wakes,
                anchor_wake_id=initial_wake.object_id,
            )
            if (
                bundle is not None
                and initial_wake.object_id in bundle.member_wake_ids
            ):
                ref = ObjectRef(
                    object_id=bundle.wake_id,
                    revision=bundle.revision,
                )

        wake = wake_bus.current_wake(ref.object_id)
        if wake.wake_source is WakeSource.PERIODIC_REVIEW:
            raise ValueError(
                "PERIODIC_REVIEW Wake must use run_periodic_review so review anchors remain intact"
            )
        if wake.wake_source is WakeSource.USER_INTERACTION:
            raise ValueError(
                "USER_INTERACTION must use run_turn so the user utterance enters the world"
            )

        # A delivery fact may already exist if the process failed after persisting
        # the user-facing assistant output but before making the Wake terminal.
        # Recover from that durable boundary without invoking the model again.
        # Assistant delivery observations belong to the user's interaction World.
        # An AI-self-owned Wake must not be read through the user-scoped ingestor.
        persisted_delivery = (
            self.ingestor.assistant_delivery_payload(wake.object_id)
            if wake_owner == self.subject_id
            else None
        )
        if persisted_delivery is not None:
            metadata = persisted_delivery.get("metadata")
            if not isinstance(metadata, Mapping):
                raise ValueError("persisted Wake delivery metadata is invalid")
            runtime_metadata = metadata.get("delivery_runtime")
            if not isinstance(runtime_metadata, Mapping):
                raise ValueError("persisted Wake delivery runtime metadata is invalid")
            stored_step0_raw = runtime_metadata.get("step0")
            if not isinstance(stored_step0_raw, Mapping):
                raise ValueError("persisted Wake delivery Step0 metadata is invalid")
            stored_step0 = Step0GateResult.model_validate(stored_step0_raw)
            if not stored_step0.delivery_allowed:
                raise ValueError(
                    "persisted Wake delivery cannot carry a denied Step0 result"
                )
            delivery_text = persisted_delivery.get("value")
            if not isinstance(delivery_text, str):
                raise ValueError("persisted Wake delivery text is invalid")
            raw_capability_names = runtime_metadata.get("capability_names")
            if not isinstance(raw_capability_names, list) or not all(
                isinstance(item, str) for item in raw_capability_names
            ):
                raise ValueError(
                    "persisted Wake delivery capability metadata is invalid"
                )
            termination_reason = runtime_metadata.get("termination_reason")
            model_rounds = runtime_metadata.get("model_rounds")
            if not isinstance(termination_reason, str) or not termination_reason:
                raise ValueError(
                    "persisted Wake delivery termination metadata is invalid"
                )
            if (
                not isinstance(model_rounds, int)
                or isinstance(model_rounds, bool)
                or model_rounds < 0
            ):
                raise ValueError(
                    "persisted Wake delivery model-round metadata is invalid"
                )

            if wake.wake_state.value == "running":
                recovered_wake = wake_bus.complete(
                    wake.object_id,
                    completed_at=now,
                    termination_reason=termination_reason,
                    model_rounds=model_rounds,
                    capability_names=tuple(raw_capability_names),
                    delivery_allowed=True,
                    step0_state=stored_step0.state,
                )
            elif wake.wake_state.value == "completed":
                recovered_wake = WakeStateReceipt(
                    wake_id=wake.object_id,
                    revision=wake.revision,
                    state=wake.wake_state.value,
                    world_revision=int(self.store.current_world_revision()),
                )
            else:
                raise ValueError(
                    "persisted Wake delivery requires RUNNING or COMPLETED Wake state"
                )

            delivery_observation_ref = ObjectRef(
                object_id=str(persisted_delivery["object_id"]),
                revision=int(persisted_delivery["revision"]),
            )
            self.index.catch_up()
            return WakeDispatchRunResult(
                wake_ref=ObjectRef(
                    object_id=recovered_wake.wake_id,
                    revision=recovered_wake.revision,
                ),
                runtime=None,
                context=None,
                step0=stored_step0,
                wake=recovered_wake,
                delivery_response=delivery_text,
                delivery_suppressed=False,
                delivery_observation_ref=delivery_observation_ref,
            )

        # Revalidate all not-yet-delivered C14 work, including RUNNING wakes
        # resumed after a crash. A persisted assistant delivery was recovered above;
        # an unfinished wake must not execute from a Summary whose source admission
        # changed while the process was down.
        if (
            wake.wake_state.value in {"new", "queued", "running"}
            and not self._c14_wake_summaries_are_operational(wake)
        ):
            lifecycle_gate = wake_bus.evaluate_step0(
                wake,
                Step0GateInput(
                    cognition_allowed=False,
                    reasons=("c14_summary_dimension_not_operational",),
                ),
            )
            suppressed = wake_bus.suppress(
                wake.object_id,
                suppressed_at=now,
                step0=lifecycle_gate,
            )
            return WakeDispatchRunResult(
                wake_ref=ObjectRef(
                    object_id=suppressed.wake_id,
                    revision=suppressed.revision,
                ),
                runtime=None,
                context=None,
                step0=lifecycle_gate,
                wake=suppressed,
                delivery_response=None,
                delivery_suppressed=True,
            )

        budget_decision = self._background_budget_gate_for_subject(wake_owner).evaluate(
            wake,
            now=now,
            max_model_rounds=self.cognitive_runtime.max_tool_rounds + 1,
        )
        effective_step0 = step0 or Step0GateInput()
        if budget_decision.applies:
            effective_step0 = effective_step0.model_copy(
                update={
                    "budget_available": (
                        effective_step0.budget_available
                        and budget_decision.available
                    ),
                    "reasons": tuple(
                        dict.fromkeys(
                            [
                                *effective_step0.reasons,
                                *budget_decision.reasons,
                            ]
                        )
                    ),
                }
            )

        gate_result = wake_bus.evaluate_step0(wake, effective_step0)
        if not gate_result.model_allowed:
            if wake.wake_state.value == "running" and not budget_decision.hard_deny:
                terminal = WakeStateReceipt(
                    wake_id=wake.object_id,
                    revision=wake.revision,
                    state=wake.wake_state.value,
                    world_revision=int(self.store.current_world_revision()),
                )
            else:
                terminal = (
                    wake_bus.suppress(
                        wake.object_id,
                        suppressed_at=now,
                        step0=gate_result,
                    )
                    if budget_decision.hard_deny
                    else wake_bus.defer(
                        wake.object_id,
                        deferred_at=now,
                        step0=gate_result,
                    )
                )
            return WakeDispatchRunResult(
                wake_ref=ObjectRef(
                    object_id=terminal.wake_id,
                    revision=terminal.revision,
                ),
                runtime=None,
                context=None,
                step0=gate_result,
                wake=terminal,
                delivery_response=None,
                delivery_suppressed=True,
            )

        model_round_offset = self._background_model_round_offset(
            wake_id=wake.object_id,
            metadata=wake.metadata,
            subject_id=wake_owner,
        )
        exact_response = self._pending_exact_response(
            work_kind="wake",
            work_id=wake.object_id,
            subject_id=wake_owner,
        )
        recovered_attempt: BackgroundModelAttempt | None = None
        if exact_response is not None:
            # An externally durable exact reply exists for the round where execution
            # stopped. Resume that exact attempt/round instead of dispatching the
            # provider again; rounds whose provider reply was never durably preserved
            # keep failing closed through the ordinary admission guards.
            recovered_attempt = exact_response[0]
            model_round_offset = max(
                model_round_offset, recovered_attempt.model_round_index
            )
        self._protect_legacy_running_background_work(
            wake=wake,
            work_kind="wake",
            wake_reason=wake.wake_source.value,
            now=now,
            model_round_offset=model_round_offset,
            subject_id=wake_owner,
        )
        claim_metadata = budget_decision.reservation_metadata()
        if wake.metadata.get("background_model_attempt_protocol") != "v1":
            claim_metadata = {
                **claim_metadata,
                "background_model_attempt_protocol": "v1",
            }
        claimed = wake_bus.claim(
            wake.object_id,
            started_at=now,
            expected_world_revision=(
                budget_decision.world_revision
                if budget_decision.requires_reservation
                else None
            ),
            metadata_update=claim_metadata,
        )
        running = wake_bus.current_wake(claimed.wake_id)
        running_ref = ObjectRef(
            object_id=running.object_id,
            revision=running.revision,
        )

        raw_attention_bundle = (
            running.metadata.get("attention_bundle")
            if running.wake_source is WakeSource.ATTENTION_BUNDLE
            else None
        )
        c14_bundle = False
        bundle_member_records: list[tuple[ObjectRef, Mapping[str, Any]]] = []
        if isinstance(raw_attention_bundle, Mapping):
            raw_members = raw_attention_bundle.get("members")
            if not isinstance(raw_members, list) or not raw_members:
                if (
                    raw_attention_bundle.get("execution_contract")
                    == AttentionRouter.C14_EXECUTION_CONTRACT
                ):
                    raise ValueError("C14 AttentionBundle requires pinned member Wakes")
            else:
                member_sources: set[str] = set()
                for raw_member in raw_members:
                    if not isinstance(raw_member, Mapping):
                        raise ValueError("AttentionBundle member must be a mapping")
                    raw_member_ref = raw_member.get("wake_ref")
                    if not isinstance(raw_member_ref, Mapping):
                        raise ValueError("AttentionBundle member requires exact wake_ref")
                    member_ref = ObjectRef.model_validate(raw_member_ref)
                    if member_ref.revision is None:
                        raise ValueError("AttentionBundle member wake_ref must be pinned")
                    member_payload = self.store.get_payload(
                        member_ref.object_id,
                        revision=member_ref.revision,
                    )
                    if member_payload.get("object_type") != ObjectType.WAKE.value:
                        raise ValueError("AttentionBundle member must point to a Wake")
                    member_sources.add(str(member_payload.get("wake_source") or ""))
                    if not any(
                        item.object_id == member_ref.object_id
                        and item.revision == member_ref.revision
                        for item in running.evidence_refs
                    ):
                        raise ValueError("AttentionBundle must pin each exact member Wake")
                    bundle_member_records.append((member_ref, member_payload))
                contains_c14 = (
                    WakeSource.COGNITIVE_DERIVATION.value in member_sources
                )
                declared_contract = raw_attention_bundle.get("execution_contract")
                if contains_c14:
                    if member_sources != {WakeSource.COGNITIVE_DERIVATION.value}:
                        raise ValueError(
                            "COGNITIVE_DERIVATION cannot share a broader AttentionBundle"
                        )
                    if (
                        declared_contract
                        != AttentionRouter.C14_EXECUTION_CONTRACT
                    ):
                        raise ValueError(
                            "C14 AttentionBundle must preserve its execution contract"
                        )
                    if raw_attention_bundle.get("member_count") != len(
                        bundle_member_records
                    ):
                        raise ValueError("C14 AttentionBundle member_count mismatch")
                    c14_bundle = True
                elif (
                    declared_contract
                    == AttentionRouter.C14_EXECUTION_CONTRACT
                ):
                    raise ValueError(
                        "C14 execution contract requires only C14 member Wakes"
                    )

        effective_wake_source = (
            WakeSource.COGNITIVE_DERIVATION
            if (
                running.wake_source is WakeSource.COGNITIVE_DERIVATION
                or c14_bundle
            )
            else running.wake_source
        )

        active_write_time = now
        if recovered_attempt is not None:
            # The recovered round re-applies the exact directive that already ran, so
            # its capability writebacks must keep the original execution write time.
            # Durable object identity for cognition, task and writeback commits is
            # derived from that time; a fresh `now` would create a second side effect
            # instead of replaying the same durable operation idempotently.
            active_write_time = recovered_attempt.admitted_at
        if effective_wake_source is WakeSource.COGNITIVE_DERIVATION:
            raw_first_started_at = (
                running.metadata.get("runtime_first_started_at")
                or running.metadata.get("started_at")
            )
            if raw_first_started_at is not None:
                active_write_time = datetime.fromisoformat(
                    str(raw_first_started_at).replace("Z", "+00:00")
                )

        empty_recommendation = RecommendationBundle(
            current_topic=None,
            topic_gate_open=False,
            world_revision=int(self.store.current_world_revision()),
            index_watermark=self.index.watermark(),
            cards=(),
            reason="wake_dispatch_uses_wake_reason_as_first_pointer",
        )
        continuity_context = self._ai_world_core_context(
            active_write_time,
            per_domain=3,
        )
        wake_context = {
            "wake_ref": running_ref.model_dump(mode="json"),
            "wake_source": running.wake_source.value,
            "effective_wake_source": effective_wake_source.value,
            "rule_id": running.rule_id,
            "priority": running.priority,
            "attention_class": wake_bus.attention_class_for_wake(
                running
            ).value,
            "dedupe_key": running.dedupe_key,
            "first_hit_at": running.first_hit_at.isoformat(),
            "last_hit_at": running.last_hit_at.isoformat(),
            "hit_count": running.hit_count,
            "evidence_refs": [
                item.model_dump(mode="json")
                for item in running.evidence_refs
            ],
            "step0": gate_result.model_dump(mode="json"),
            "budget": budget_decision.context_payload(),
            "evidence_reader": "inspect_world_object",
            "attention_bundle": (
                running.metadata.get("attention_bundle")
                if running.wake_source is WakeSource.ATTENTION_BUNDLE
                else None
            ),
        }
        task_context: dict[str, Any] = {
            "wake": wake_context,
            "cognitive_policy_context": self._cognitive_policy_context(
                as_of=active_write_time,
            ),
        }
        wake_input = (
            "System Wake. Start from the supplied Wake Reason and pinned evidence. "
            "Decide what, if anything, it means now. Search or inspect more world "
            "state when needed. You may respond, act through authorized capabilities, "
            "or remain silent. The trigger itself is not a semantic conclusion."
        )

        if running.wake_source is WakeSource.COGNITIVE_DERIVATION:
            raw_summary_ref = running.metadata.get("summary_ref")
            if not isinstance(raw_summary_ref, Mapping):
                raise ValueError(
                    "COGNITIVE_DERIVATION Wake requires exact summary_ref metadata"
                )
            summary_ref = ObjectRef.model_validate(raw_summary_ref)
            if summary_ref.revision is None:
                raise ValueError(
                    "COGNITIVE_DERIVATION summary_ref must pin an exact revision"
                )
            if not any(
                item.object_id == summary_ref.object_id
                and item.revision == summary_ref.revision
                for item in running.evidence_refs
            ):
                raise ValueError(
                    "COGNITIVE_DERIVATION summary_ref must be pinned by the Wake"
                )
            summary_payload = self.store.get_payload(
                summary_ref.object_id,
                revision=summary_ref.revision,
            )
            if summary_payload.get("object_type") != ObjectType.SUMMARY.value:
                raise ValueError(
                    "COGNITIVE_DERIVATION summary_ref must point to a Summary"
                )
            runtime_lineage = self._derive_c14_lineage_at_cutoff(
                summary_ref,
                active_write_time,
            )
            scheduler_lineage = running.metadata.get("derived_lineage")
            if not isinstance(scheduler_lineage, Mapping):
                scheduler_lineage = {}
            summary_metadata = summary_payload.get("metadata")
            if not isinstance(summary_metadata, Mapping):
                summary_metadata = {}
            summary_coverage = summary_payload.get("coverage")
            if not isinstance(summary_coverage, Mapping):
                summary_coverage = {}
            summary_dimension = (
                summary_metadata.get("dimension")
                or summary_coverage.get("dimension")
            )

            task_context["cognitive_derivation"] = {
                "wake_ref": running_ref.model_dump(mode="json"),
                "summary_ref": summary_ref.model_dump(mode="json"),
                "summary_revision": summary_ref.revision,
                "summary_dimension": summary_dimension,
                "granularity": summary_payload.get("granularity"),
                "summary_window": summary_payload.get("summary_time"),
                "scheduler_derived_lineage": dict(scheduler_lineage),
                "runtime_derived_lineage": runtime_lineage.audit_payload(),
                "current_ai_world": self._ai_world_snapshot(
                    active_write_time,
                    per_domain=3,
                ),
                "capability_names": [
                    item["name"] for item in self.registry.catalog()
                ],
                "step0": gate_result.model_dump(mode="json"),
                "budget": budget_decision.context_payload(),
                "summary_is_temporal_navigation_anchor": True,
                "summary_is_semantic_conclusion": False,
                "summary_is_sufficient_evidence_by_itself": False,
                "silence_is_valid_success": True,
            }
            wake_input = (
                "Cognitive derivation wake. The exact pinned Summary is only a "
                "temporal/navigation anchor: it is not a Claim, a semantic conclusion, "
                "or sufficient evidence by itself. Inspect its real leaf evidence, "
                "existing cognition, counter-evidence, and any cross-dimensional world "
                "state you judge relevant. Normal search, inspect, timeline, compare, "
                "recall, ALL_DIMENSIONS and Outcome inspection remain available. Only "
                "form, revise, or retract durable cognition when pinned support closes "
                "to qualifying non-Summary reality/case evidence. If evidence is "
                "insufficient or understanding should not change, silence is a correct "
                "successful result. The Wake contains no expected Claim."
            )
        elif c14_bundle:
            members: list[dict[str, Any]] = []
            for member_ref, member_payload in bundle_member_records:
                member_metadata = member_payload.get("metadata")
                if not isinstance(member_metadata, Mapping):
                    raise ValueError("C14 member Wake requires metadata")
                raw_summary_ref = member_metadata.get("summary_ref")
                if not isinstance(raw_summary_ref, Mapping):
                    raise ValueError(
                        "C14 member Wake requires exact summary_ref metadata"
                    )
                summary_ref = ObjectRef.model_validate(raw_summary_ref)
                if summary_ref.revision is None:
                    raise ValueError("C14 member summary_ref must be pinned")
                raw_member_evidence = member_payload.get("evidence_refs")
                if not isinstance(raw_member_evidence, list):
                    raw_member_evidence = []
                member_evidence = [
                    ObjectRef.model_validate(item)
                    for item in raw_member_evidence
                    if isinstance(item, Mapping)
                ]
                if not any(
                    item.object_id == summary_ref.object_id
                    and item.revision == summary_ref.revision
                    for item in member_evidence
                ):
                    raise ValueError("C14 member Wake must pin its Summary")
                summary_payload = self.store.get_payload(
                    summary_ref.object_id,
                    revision=summary_ref.revision,
                )
                if summary_payload.get("object_type") != ObjectType.SUMMARY.value:
                    raise ValueError("C14 member summary_ref must point to a Summary")
                runtime_lineage = self._derive_c14_lineage_at_cutoff(
                    summary_ref,
                    active_write_time,
                )
                scheduler_lineage = member_metadata.get("derived_lineage")
                if not isinstance(scheduler_lineage, Mapping):
                    scheduler_lineage = {}
                summary_metadata = summary_payload.get("metadata")
                if not isinstance(summary_metadata, Mapping):
                    summary_metadata = {}
                summary_coverage = summary_payload.get("coverage")
                if not isinstance(summary_coverage, Mapping):
                    summary_coverage = {}
                lineage_payload = runtime_lineage.audit_payload()
                members.append(
                    {
                        "wake_ref": member_ref.model_dump(mode="json"),
                        "summary_ref": summary_ref.model_dump(mode="json"),
                        "summary_revision": summary_ref.revision,
                        "summary_dimension": (
                            summary_metadata.get("dimension")
                            or summary_coverage.get("dimension")
                        ),
                        "granularity": summary_payload.get("granularity"),
                        "summary_window": summary_payload.get("summary_time"),
                        "scheduler_derived_lineage": dict(scheduler_lineage),
                        "runtime_derived_lineage": lineage_payload,
                        "grounding_leaf_refs": lineage_payload.get(
                            "grounding_leaf_refs",
                            [],
                        ),
                    }
                )
            task_context["cognitive_derivation_bundle"] = {
                "bundle_wake_ref": running_ref.model_dump(mode="json"),
                "member_count": len(members),
                "members": members,
                "current_ai_world": self._ai_world_snapshot(
                    active_write_time,
                    per_domain=3,
                ),
                "capability_names": [
                    item["name"] for item in self.registry.catalog()
                ],
                "step0": gate_result.model_dump(mode="json"),
                "budget": budget_decision.context_payload(),
                "grouping_policy": "homogeneous_execution_contract",
                "summary_is_temporal_navigation_anchor": True,
                "summary_is_semantic_conclusion": False,
                "summary_is_sufficient_evidence_by_itself": False,
                "silence_is_valid_success": True,
            }
            wake_input = (
                "Cognitive derivation bundle wake. The listed pinned Summaries are "
                "independent temporal/navigation anchors, not Claims or conclusions. "
                "Inspect whichever member leaves, existing cognition, counter-evidence, "
                "and cross-dimensional world state you judge relevant. Only form, revise, "
                "or retract durable cognition when pinned support closes to qualifying "
                "non-Summary reality/case evidence. Silence is a valid successful result. "
                "Mechanical bundling makes no semantic claim about the members."
            )

        context = self.context_controller.assemble(
            user_input=wake_input,
            current_topic=None,
            recommendation=empty_recommendation,
            recent_turns=(),
            conversation_summaries=(),
            ai_identity=continuity_context,
            world_map=self._world_map_context(active_write_time),
            task_context=task_context,
            capability_catalog=self.registry.catalog(),
            token_budget=token_budget,
        )

        self._active_turn_time = active_write_time
        self._active_meter_time = now
        self._active_session_id = None
        self._active_wake_id = running.object_id
        self._active_wake_source = effective_wake_source
        self._active_review_request = None
        try:
            runtime_result = self.cognitive_runtime.run_turn(
                wake_input,
                wake_reason=effective_wake_source.value,
                cockpit=context.as_cockpit(),
                max_model_rounds=budget_decision.model_round_limit,
                model_round_offset=model_round_offset,
            )
        finally:
            self._active_turn_time = None
            self._active_meter_time = None
            self._active_session_id = None
            self._active_wake_id = None
            self._active_wake_source = None
            self._active_review_request = None

        delivery_allowed = (
            gate_result.delivery_allowed
            and wake_owner == self.subject_id
            and effective_wake_source is not WakeSource.COGNITIVE_DERIVATION
        )
        delivery_response = (
            runtime_result.response
            if delivery_allowed
            else None
        )
        runtime_incomplete = (
            effective_wake_source is WakeSource.COGNITIVE_DERIVATION
            and runtime_result.termination_reason not in _C14_SEMANTIC_TERMINATIONS
        )

        # A real proactive assistant->user delivery is itself interaction-world
        # truth. Persist it after the delivery gate has allowed the exact model
        # response, but before Wake completion. This ordering prevents a terminal
        # Wake from becoming durable without its delivered interaction fact.
        #
        # If the process dies after this commit and before Wake completion, the
        # Wake remains RUNNING. Recovery detects the durable delivery by logical
        # Wake identity, does not invoke the model again, and completes the Wake.
        # Direct exact replay of the persistence operation remains idempotent and
        # changed text under the same delivery identity fails closed.
        delivery_observation_ref: ObjectRef | None = None
        if not runtime_incomplete and delivery_response is not None:
            delivery_commit = self.ingestor.commit_assistant_delivery(
                assistant_text=delivery_response,
                occurred_at=now,
                origin_wake_ref=running_ref,
                termination_reason=runtime_result.termination_reason,
                model_rounds=runtime_result.model_rounds,
                capability_names=tuple(
                    item.name for item in runtime_result.capability_history
                ),
                step0=gate_result.model_dump(mode="json"),
            )
            delivery_observation_ref = ObjectRef(
                object_id=delivery_commit.observation_id,
                revision=1,
            )
            self.index.catch_up()

        if runtime_incomplete:
            completed = wake_bus.requeue_runtime_incomplete(
                running.object_id,
                requeued_at=now,
                termination_reason=runtime_result.termination_reason,
                model_rounds=runtime_result.model_rounds,
                next_model_round_index=(
                    model_round_offset + runtime_result.model_rounds
                ),
                capability_names=tuple(
                    item.name for item in runtime_result.capability_history
                ),
                step0_state=gate_result.state,
            )
        else:
            completed = wake_bus.complete(
                running.object_id,
                completed_at=now,
                termination_reason=runtime_result.termination_reason,
                model_rounds=runtime_result.model_rounds,
                capability_names=tuple(
                    item.name for item in runtime_result.capability_history
                ),
                delivery_allowed=delivery_allowed,
                step0_state=gate_result.state,
            )
        return WakeDispatchRunResult(
            wake_ref=ObjectRef(
                object_id=completed.wake_id,
                revision=completed.revision,
            ),
            runtime=runtime_result,
            context=context,
            step0=gate_result,
            wake=completed,
            delivery_response=delivery_response,
            delivery_suppressed=(
                runtime_result.response is not None
                and not delivery_allowed
            ),
            delivery_observation_ref=delivery_observation_ref,
        )


    def run_periodic_review(
        self,
        *,
        now: datetime,
        policy: ReviewSchedulePolicy | None = None,
        token_budget: int | None = None,
    ) -> PeriodicReviewRunResult | None:
        """Run one due evidence-grounded background review through the resident model.

        This path does not create a synthetic Conversation Observation. The Wake and
        any cognition/experience written by model capabilities are the durable audit.
        """
        self.attention_watches.expire_due(now=now)
        policy = policy or ReviewSchedulePolicy()
        request = self.periodic_review.prepare_due_review(
            now=now,
            policy=policy,
        )
        if request is None:
            return None

        review_wake = self.wake_bus.current_wake(request.wake_ref.object_id)

        # FIX-PERIODIC-REVIEW-RESUME-BOUND: a runtime-incomplete review keeps its Wake
        # RUNNING and is resumed by the next due cycle. The continuation index only
        # ever grows, so a review whose model never converges would be resumed
        # indefinitely -- burning a full model+capability budget per cycle and never
        # reaching a terminal state. Bound the number of resumptions and terminate
        # the review as SUPPRESSED (the missing summary is visible, not silent).
        resume_attempts = int(review_wake.metadata.get("runtime_incomplete_attempts") or 0)
        if (
            review_wake.metadata.get("runtime_incomplete")
            and resume_attempts >= policy.max_runtime_incomplete_attempts
        ):
            exhausted_wake = self.periodic_review.suppress_review(
                request,
                suppressed_at=now,
                reasons=(
                    "periodic review did not converge within "
                    f"{policy.max_runtime_incomplete_attempts} resumptions "
                    f"(last termination: "
                    f"{review_wake.metadata.get('runtime_incomplete_reason')})",
                ),
            )
            self.index.catch_up()
            return PeriodicReviewRunResult(
                request=request,
                runtime=None,
                context=None,
                wake=exhausted_wake,
                budget=self.background_budget_gate.evaluate(
                    review_wake,
                    now=now,
                    max_model_rounds=self.cognitive_runtime.max_tool_rounds + 1,
                    require_full_model_round_budget=True,
                ),
            )

        budget_decision = self.background_budget_gate.evaluate(
            review_wake,
            now=now,
            max_model_rounds=self.cognitive_runtime.max_tool_rounds + 1,
            require_full_model_round_budget=True,
        )
        if not budget_decision.available:
            if budget_decision.hard_deny:
                budget_wake = self.periodic_review.suppress_review(
                    request,
                    suppressed_at=now,
                    reasons=budget_decision.reasons,
                )
            elif review_wake.wake_state.value == "running":
                budget_wake = ReviewWakeReceipt(
                    wake_id=review_wake.object_id,
                    revision=review_wake.revision,
                    state=review_wake.wake_state.value,
                    world_revision=int(self.store.current_world_revision()),
                )
            else:
                budget_wake = self.periodic_review.defer_review(
                    request,
                    deferred_at=now,
                    reasons=budget_decision.reasons,
                )
            self.index.catch_up()
            return PeriodicReviewRunResult(
                request=request,
                runtime=None,
                context=None,
                wake=budget_wake,
                budget=budget_decision,
            )

        review_queue_wakes = self.attention_router.pending_review_queue()
        anchor_keys = {
            (
                item.object_ref.object_id,
                int(item.object_ref.revision or 0),
            )
            for item in request.anchors
        }
        review_queue_consumed_ids = tuple(
            wake.object_id
            for wake in review_queue_wakes
            if wake.evidence_refs
            and all(
                (ref.object_id, int(ref.revision or 0)) in anchor_keys
                for ref in wake.evidence_refs
            )
        )

        model_round_offset = self._background_model_round_offset(
            wake_id=review_wake.object_id,
            metadata=review_wake.metadata,
        )
        exact_response = self._pending_exact_response(
            work_kind="periodic_review",
            work_id=review_wake.object_id,
        )
        recovered_attempt: BackgroundModelAttempt | None = None
        if exact_response is not None:
            recovered_attempt = exact_response[0]
            model_round_offset = max(
                model_round_offset, recovered_attempt.model_round_index
            )
        self._protect_legacy_running_background_work(
            wake=review_wake,
            work_kind="periodic_review",
            wake_reason=WakeSource.PERIODIC_REVIEW.value,
            now=now,
            model_round_offset=model_round_offset,
        )
        review_metadata = budget_decision.reservation_metadata()
        if review_wake.metadata.get("background_model_attempt_protocol") != "v1":
            review_metadata = {
                **review_metadata,
                "background_model_attempt_protocol": "v1",
            }
        request = self.periodic_review.begin_review(
            request,
            started_at=now,
            expected_world_revision=(
                budget_decision.world_revision
                if budget_decision.requires_reservation
                else None
            ),
            metadata_update=review_metadata,
        )
        self.index.catch_up()

        running_payload = self.store.get_payload(
            request.wake_ref.object_id,
            revision=request.wake_ref.revision,
        )
        running_metadata = running_payload.get("metadata")
        raw_started_at = (
            running_metadata.get("started_at")
            if isinstance(running_metadata, Mapping)
            else None
        )
        review_write_time = (
            datetime.fromisoformat(str(raw_started_at).replace("Z", "+00:00"))
            if raw_started_at is not None
            else now
        )
        if recovered_attempt is not None:
            # Same rule as the Wake path: a recovered round must reproduce the
            # original execution write time so replayed capability writebacks stay
            # idempotent instead of becoming a second side effect.
            review_write_time = recovered_attempt.admitted_at

        empty_recommendation = RecommendationBundle(
            current_topic=None,
            topic_gate_open=False,
            world_revision=int(self.store.current_world_revision()),
            index_watermark=self.index.watermark(),
            cards=(),
            reason="periodic_review_does_not_use_proactive_memory_injection",
        )
        continuity_context = self._ai_world_core_context(
            review_write_time,
            per_domain=3,
        )
        review_context = {
            "review_id": request.review_id,
            "wake_ref": request.wake_ref.model_dump(mode="json"),
            "window_start": request.window_start.isoformat(),
            "window_end": request.window_end.isoformat(),
            "anchor_count": len(request.anchors),
            "review_queue_wake_count": len(review_queue_consumed_ids),
            "budget": budget_decision.context_payload(),
            "anchor_reader": "read_periodic_review_anchors",
            "instruction": request.instruction,
        }
        review_input = (
            "Periodic review wake. Inspect the selected world anchors, then decide "
            "whether any evidence-grounded cognition or operation experience should "
            "be revised, created, or left unchanged."
        )
        context = self.context_controller.assemble(
            user_input=review_input,
            current_topic=None,
            recommendation=empty_recommendation,
            recent_turns=(),
            conversation_summaries=(),
            ai_identity=continuity_context,
            world_map=self._world_map_context(review_write_time),
            task_context={
                "periodic_review": review_context,
                "cognitive_policy_context": self._cognitive_policy_context(
                    as_of=review_write_time,
                ),
            },
            capability_catalog=self.registry.catalog(),
            token_budget=token_budget,
        )

        # A resumed RUNNING review keeps its original write time. This makes
        # model-authored writebacks deterministic across crash/budget retries instead
        # of creating a second "same lesson" merely because the worker restarted later.
        self._active_turn_time = review_write_time
        self._active_meter_time = now
        self._active_session_id = None
        self._active_wake_id = request.wake_ref.object_id
        self._active_review_request = request
        try:
            runtime_result = self.cognitive_runtime.run_turn(
                review_input,
                wake_reason="periodic_review",
                cockpit=context.as_cockpit(),
                max_model_rounds=budget_decision.model_round_limit,
                model_round_offset=model_round_offset,
            )
        finally:
            self._active_review_request = None
            self._active_turn_time = None
            self._active_meter_time = None
            self._active_session_id = None
            self._active_wake_id = None

        # Tool/capability budget exhaustion is not a completed semantic review.
        # Keep the durable Wake RUNNING so a later worker can resume the exact review.
        if runtime_result.termination_reason not in {"responded", "silence"}:
            request = self.periodic_review.mark_runtime_incomplete(
                request,
                marked_at=now,
                termination_reason=runtime_result.termination_reason,
                model_rounds=runtime_result.model_rounds,
                next_model_round_index=(
                    model_round_offset + runtime_result.model_rounds
                ),
                capability_names=[
                    result.name for result in runtime_result.capability_history
                ],
            )
            self.index.catch_up()
            return PeriodicReviewRunResult(
                request=request,
                runtime=runtime_result,
                context=context,
                wake=ReviewWakeReceipt(
                    wake_id=request.wake_ref.object_id,
                    revision=int(request.wake_ref.revision or 0),
                    state="running",
                    world_revision=int(self.store.current_world_revision()),
                ),
                budget=budget_decision,
            )

        wake = self.periodic_review.complete_review(
            request,
            completed_at=now,
            termination_reason=runtime_result.termination_reason,
            model_rounds=runtime_result.model_rounds,
            capability_names=[
                result.name for result in runtime_result.capability_history
            ],
        )
        self.attention_router.complete_review_queue(
            review_queue_consumed_ids,
            completed_at=now,
        )
        self.index.catch_up()
        return PeriodicReviewRunResult(
            request=request,
            runtime=runtime_result,
            context=context,
            wake=wake,
            budget=budget_decision,
        )
