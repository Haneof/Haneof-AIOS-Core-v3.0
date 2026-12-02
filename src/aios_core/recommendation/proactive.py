"""Topic-gated proactive memory recommendation for AIOS v3.0.

The recommender is a consumer of the public world index. It never owns search
truth and never injects history when the current conversation has no valid topic.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from aios_core.contracts.enums import ErrorCode, ObjectType
from aios_core.ingest.conversation import INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex, diffusion_seeds_from_hits
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError

if TYPE_CHECKING:  # pragma: no cover - optional dependency guard only
    from ..query.hyperlink_traverser import EntityHyperlinkGraphTraverser
    from ..query.vector_index import WorldVectorIndex

# Step-2 diffusion enrichment (optimisation plan §5 steps 2–3): how many
# recall seeds diffusion may start from, and how many diffused memories a
# single recommendation may add. Enrichment only fills slots the direct
# recall left free — it never displaces a direct recall hit.
_DIFFUSION_SEED_LIMIT = 5
_DIFFUSION_MAX_RESULTS = 20
# Excerpt length for diffused cards: same cap the search index applies to
# its own excerpts (search._EXCERPT_LIMIT), so a diffused card's text is
# the same verbatim slice recall would have produced.
_DIFFUSION_EXCERPT_LIMIT = 200

# Index lookup tokens for a memory *act*. Each must be a single discriminative token
# after CJK bi-gram tokenization — "记一下" would decompose into "记一/一下" and pull
# in every sentence containing "一下", so it is only a validator, never a lookup key.
_MEMORY_ACT_LOOKUP_TOKENS = ("记住", "记下", "remember")
# The candidate must itself carry a directive, not merely mention remembering.
_MEMORY_DIRECTIVE_MARKERS = ("记住", "记下", "记一下", "记下来", "remember")
_MEMORY_DIRECTIVE_ANCHOR_LIMIT = 2


class MemoryCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    object_id: str
    revision: int = Field(ge=1)
    object_type: str
    dimension: str
    excerpt: str
    retrieval_score: int = Field(ge=0)
    match_reason: str = "current_topic_index_overlap"
    # Step-2 diffusion provenance (step 3 wiring): only set on cards that
    # arrived by activation diffusion. ``diffusion_score`` is the
    # activation score in (0, 1]; ``diffusion_seed_id`` is the recall seed
    # the path started from; ``diffusion_path`` is the full auditable
    # path, one human-readable step per hop
    # ("<from> -<edge_kind>-> <to>"). Seed/recall cards leave all three
    # at their defaults, so existing construction is unchanged.
    diffusion_score: float | None = None
    diffusion_seed_id: str | None = None
    diffusion_path: tuple[str, ...] = ()


class RecommendationBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    current_topic: str | None = None
    topic_gate_open: bool = False
    world_revision: int = Field(ge=0)
    index_watermark: int = Field(ge=0)
    cards: tuple[MemoryCard, ...] = ()
    reason: str


class ProactiveMemoryRecommender:
    """Prepare historical memory cards without treating assistant raw prose as user fact."""

    def __init__(
        self,
        *,
        index: WorldSearchIndex,
        store: SQLiteWorldStore,
        default_limit: int = 5,
    ) -> None:
        if default_limit < 1:
            raise ValueError("default_limit must be >= 1")
        self.index = index
        self.store = store
        self.default_limit = default_limit

    def _memory_directive_anchors(
        self,
        *,
        subject_id: str | None,
        as_of: datetime | None,
        limit: int,
        current_utterance: str | None = None,
    ) -> tuple[MemoryCard, ...]:
        """Resolve "the sentence I asked you to remember" to the directive turn.

        The referring sentence and the remembered sentence usually share no
        vocabulary, so topic matching cannot find the anchor. What the reference does
        name is the memory *act*. Look that act up as an index marker over durable user
        dialogue and return the most recent bounded candidates. Core exposes, the
        resident model still decides.
        """

        # The current user turn is already durable when recommendation runs, and it
        # itself contains the memory-act words. It is never its own antecedent.
        excluded_text = " ".join(str(current_utterance or "").split())

        found: list[tuple[str, MemoryCard]] = []
        seen: set[tuple[str, int]] = set()
        for token in _MEMORY_ACT_LOOKUP_TOKENS:
            page = self.index.recall_candidates(
                token,
                subject=subject_id,
                object_types=(ObjectType.OBSERVATION.value,),
                as_of=as_of,
                limit=40,
            )
            for hit in page.hits:
                ref = (hit.object_id, hit.revision)
                if ref in seen:
                    continue
                try:
                    payload = self.store.get_payload(
                        hit.object_id, revision=hit.revision
                    )
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise
                    continue

                metadata = payload.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                dimension = str(metadata.get("dimension") or "")
                source_kind = str(payload.get("source_kind") or "").strip().casefold()
                is_dialogue = (
                    dimension == INTERACTION_DIMENSION
                    or source_kind in {"conversation", "user_ai_interaction"}
                )
                # Only a user turn can carry a memory directive; assistant echoes and
                # external observations are never the antecedent of "I asked you".
                if not is_dialogue or str(metadata.get("role") or "") != "user":
                    continue
                text = str(payload.get("value") or "").casefold()
                if not any(marker in text for marker in _MEMORY_DIRECTIVE_MARKERS):
                    continue
                if excluded_text and " ".join(str(payload.get("value") or "").split()) == excluded_text:
                    continue

                seen.add(ref)
                occurred = payload.get("occurred")
                started = ""
                if isinstance(occurred, dict):
                    started = str(occurred.get("start") or "")
                found.append(
                    (
                        started,
                        MemoryCard(
                            object_id=hit.object_id,
                            revision=hit.revision,
                            object_type=hit.object_type,
                            dimension=hit.dimension,
                            excerpt=hit.excerpt,
                            retrieval_score=hit.score,
                            match_reason="explicit_memory_directive_anchor",
                        ),
                    )
                )

        # "刚才/上次" implies recency: most recent directive first, then stable id.
        found.sort(key=lambda item: (item[0], item[1].object_id), reverse=True)
        return tuple(card for _, card in found[:limit])

    def recommend(
        self,
        *,
        current_topic: str | None,
        subject_id: str | None = None,
        exclude_session_id: str | None = None,
        limit: int | None = None,
        history_needed: bool | None = None,
        antecedent_fallback: bool = False,
        memory_directive_reference: bool = False,
        current_utterance: str | None = None,
        as_of: datetime | None = None,
        vector_index: "WorldVectorIndex | None" = None,
        traverser: "EntityHyperlinkGraphTraverser | None" = None,
    ) -> RecommendationBundle:
        topic = (current_topic or "").strip()
        current_world_revision = int(self.store.current_world_revision())

        if not topic:
            return RecommendationBundle(
                current_topic=None,
                topic_gate_open=False,
                world_revision=current_world_revision,
                index_watermark=self.index.watermark(),
                cards=(),
                reason="no_current_topic",
            )
        if history_needed is False:
            return RecommendationBundle(
                current_topic=topic,
                topic_gate_open=True,
                world_revision=current_world_revision,
                index_watermark=self.index.watermark(),
                cards=(),
                reason="current_topic_does_not_need_history",
            )


        take = self.default_limit if limit is None else max(1, int(limit))
        if vector_index is not None and as_of is None:
            # Step 1 hybrid recall: keyword + semantic vector, RRF-fused.
            # Historical views stay keyword-only (the vector view is
            # current-only); hybrid_recall itself enforces the same rule.
            page = self.index.hybrid_recall(
                topic,
                vector_index=vector_index,
                subject=subject_id,
                limit=max(take * 4, take),
            )
        else:
            page = self.index.recall_candidates(
                topic,
                subject=subject_id,
                as_of=as_of,
                limit=max(take * 4, take),
            )

        cards: list[MemoryCard] = []
        used: set[tuple[str, int]] = set()
        directive_resolved = False
        if memory_directive_reference:
            # Reference resolution, not content retrieval: the current sentence and the
            # anchor share no vocabulary, but the anchor is the only durable turn that
            # carries a memory directive. Expose those first, bounded and auditable.
            for card in self._memory_directive_anchors(
                subject_id=subject_id,
                as_of=as_of,
                limit=_MEMORY_DIRECTIVE_ANCHOR_LIMIT,
                current_utterance=current_utterance,
            ):
                ref = (card.object_id, card.revision)
                if ref in used:
                    continue
                cards.append(card)
                used.add(ref)
                directive_resolved = True
                if len(cards) >= take:
                    break

        for hit in page.hits:
            if len(cards) >= take:
                break
            ref = (hit.object_id, hit.revision)
            if ref in used:
                continue
            try:
                payload = self.store.get_payload(hit.object_id, revision=hit.revision)
            except StoreError as exc:
                if exc.code is not ErrorCode.NOT_FOUND:
                    raise
                # A rebuildable projection can briefly retain a stale locator. Missing
                # projected objects are skipped; durable storage failures are not hidden.
                continue

            metadata = payload.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}

            if exclude_session_id is not None and metadata.get("session_id") == exclude_session_id:
                continue

            if hit.object_type == ObjectType.OBSERVATION.value:
                dimension = str(metadata.get("dimension") or "")
                source_kind = str(
                    payload.get("source_kind") or ""
                ).strip().casefold()
                is_dialogue = (
                    dimension == INTERACTION_DIMENSION
                    or source_kind in {"conversation", "user_ai_interaction"}
                )
                if is_dialogue and str(metadata.get("role") or "") == "assistant":
                    # Raw assistant dialogue remains a durable conversation fact and
                    # stays searchable/available to continuity, but it is not an
                    # independent proactive user/world memory candidate.
                    continue

            match_reason = {
                "vector": "vector_semantic_match",
                "hybrid": "hybrid_keyword_vector",
            }.get(hit.retrieval_source, "current_topic_index_overlap")
            cards.append(
                MemoryCard(
                    object_id=hit.object_id,
                    revision=hit.revision,
                    object_type=hit.object_type,
                    dimension=hit.dimension,
                    excerpt=hit.excerpt,
                    retrieval_score=hit.score,
                    match_reason=match_reason,
                )
            )
            used.add(ref)
            if len(cards) >= take:
                break

        diffusion_added = 0
        if traverser is not None and as_of is None and len(cards) < take:
            # Step 2/3: diffusion enrichment over the hybrid-recall seeds.
            # Live views only — the traverser is a current-view projection
            # like the vector index, so historical views stay exactly as
            # before. Diffusion fills only slots the direct recall left
            # free; it never displaces a direct recall hit. Any diffusion
            # failure (stale traverser, empty graph, unexpected error)
            # degrades to pure hybrid recall: enrichment must never fail
            # the turn. Diffused cards get the same payload checks as
            # recall cards (session exclusion, assistant-dialogue
            # exclusion); the prompt guard re-verifies them again at
            # assembly time because they never passed recall's filter.
            try:
                seeds = diffusion_seeds_from_hits(
                    page.hits, traverser, _DIFFUSION_SEED_LIMIT
                )
                diffused = traverser.diffuse(
                    seeds, max_results=_DIFFUSION_MAX_RESULTS
                )
            except Exception:
                diffused = None
            if diffused is not None:
                used_ids = {oid for (oid, _rev) in used}
                for mem in diffused.memories:
                    if len(cards) >= take:
                        break
                    if mem.observation_id in used_ids:
                        continue
                    try:
                        payload = self.store.get_payload(mem.observation_id)
                    except StoreError as exc:
                        if exc.code is not ErrorCode.NOT_FOUND:
                            raise
                        continue
                    revision = payload.get("revision")
                    if not isinstance(revision, int) or revision < 1:
                        continue
                    metadata = payload.get("metadata")
                    if not isinstance(metadata, dict):
                        metadata = {}
                    if (
                        exclude_session_id is not None
                        and metadata.get("session_id") == exclude_session_id
                    ):
                        continue
                    dimension = str(metadata.get("dimension") or "")
                    source_kind = str(
                        payload.get("source_kind") or ""
                    ).strip().casefold()
                    is_dialogue = (
                        dimension == INTERACTION_DIMENSION
                        or source_kind
                        in {"conversation", "user_ai_interaction"}
                    )
                    if is_dialogue and str(metadata.get("role") or "") == "assistant":
                        # Raw assistant dialogue is not an independent
                        # proactive memory candidate (same rule as recall).
                        continue
                    excerpt = str(payload.get("value") or "").strip()
                    if not excerpt:
                        excerpt = (mem.content or "").strip()
                    if not excerpt:
                        continue
                    cards.append(
                        MemoryCard(
                            object_id=mem.observation_id,
                            revision=revision,
                            object_type=ObjectType.OBSERVATION.value,
                            dimension=dimension or "dim_unclassified",
                            excerpt=excerpt[:_DIFFUSION_EXCERPT_LIMIT],
                            retrieval_score=int(mem.score * 1_000_000),
                            match_reason="diffusion_related_memory",
                            diffusion_score=float(mem.score),
                            diffusion_seed_id=mem.seed_object_id,
                            diffusion_path=tuple(
                                f"{step.from_node_id} -{step.edge_kind}-> "
                                f"{step.to_node_id}"
                                for step in mem.path
                            ),
                        )
                    )
                    used.add((mem.observation_id, revision))
                    used_ids.add(mem.observation_id)
                    diffusion_added += 1

        antecedent_added = False
        if antecedent_fallback and len(cards) < take:
            # Deictic/elliptical follow-ups can have zero lexical overlap with the
            # antecedent. Expose only a small set of current/recent world candidates;
            # do not choose which one the user means.
            recent = self.index.recent_candidates(
                subject=subject_id,
                as_of=as_of,
                object_types=(
                    ObjectType.OBSERVATION.value,
                    ObjectType.EVENT.value,
                    ObjectType.GOAL.value,
                    ObjectType.TASK.value,
                    ObjectType.CLAIM.value,
                    ObjectType.ENTITY.value,
                    ObjectType.RELATION.value,
                ),
                limit=max(take * 8, 24),
            )
            external_or_structured: list[MemoryCard] = []
            prior_user_dialogue: list[MemoryCard] = []
            for hit in recent.hits:
                ref = (hit.object_id, hit.revision)
                if ref in used:
                    continue
                try:
                    payload = self.store.get_payload(
                        hit.object_id,
                        revision=hit.revision,
                    )
                except StoreError as exc:
                    if exc.code is not ErrorCode.NOT_FOUND:
                        raise
                    continue

                metadata = payload.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                session_id = metadata.get("session_id")
                if (
                    exclude_session_id is not None
                    and session_id == exclude_session_id
                ):
                    continue

                match_reason = "cross_session_antecedent_candidate"
                if hit.object_type == ObjectType.OBSERVATION.value:
                    dimension = str(metadata.get("dimension") or "")
                    source_kind = str(
                        payload.get("source_kind") or ""
                    ).strip().casefold()
                    is_dialogue = (
                        dimension == INTERACTION_DIMENSION
                        or source_kind in {"conversation", "user_ai_interaction"}
                    )
                    if is_dialogue:
                        # Assistant echoes are not independent antecedent evidence.
                        if str(metadata.get("role") or "") != "user":
                            continue
                        if not session_id:
                            continue
                        card = MemoryCard(
                            object_id=hit.object_id,
                            revision=hit.revision,
                            object_type=hit.object_type,
                            dimension=hit.dimension,
                            excerpt=hit.excerpt,
                            retrieval_score=0,
                            match_reason=match_reason,
                        )
                        prior_user_dialogue.append(card)
                        continue

                external_or_structured.append(
                    MemoryCard(
                        object_id=hit.object_id,
                        revision=hit.revision,
                        object_type=hit.object_type,
                        dimension=hit.dimension,
                        excerpt=hit.excerpt,
                        retrieval_score=0,
                        match_reason=match_reason,
                    )
                )

            # Favor current structured/external facts, then at most two prior user
            # utterances. The list stays small and ambiguity remains visible.
            for card in [
                *external_or_structured[: max(1, take - 2)],
                *prior_user_dialogue[:2],
                *external_or_structured[max(1, take - 2) :],
            ]:
                ref = (card.object_id, card.revision)
                if ref in used:
                    continue
                cards.append(card)
                used.add(ref)
                antecedent_added = True
                if len(cards) >= take:
                    break

        if directive_resolved:
            reason = (
                "memory_directive_reference_resolved_with_antecedent_candidates"
                if antecedent_added
                else "memory_directive_reference_resolved"
            )
        elif antecedent_added:
            reason = (
                "topic_matched_history_with_antecedent_candidates"
                if any(card.retrieval_score > 0 for card in cards)
                else "cross_session_antecedent_candidates"
            )
        else:
            reason = "topic_matched_history" if cards else "topic_has_no_matching_history"

        if diffusion_added:
            reason += "_with_diffusion"

        return RecommendationBundle(
            current_topic=topic,
            topic_gate_open=True,
            world_revision=page.world_revision,
            index_watermark=page.index_watermark,
            cards=tuple(cards),
            reason=reason,
        )
