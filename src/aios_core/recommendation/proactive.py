"""Topic-gated proactive memory recommendation for AIOS v3.0.

Authorization provenance: PM-SEARCH-LIST-FIELDS-INDEX-001.

The recommender is a consumer of the public world index. It never owns search
truth and never injects history when the current conversation has no valid topic.
"""


from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field

from aios_core.contracts.enums import ErrorCode, ObjectType
from aios_core.curves.provenance import AI_RAPPORT_DIMENSION, AI_SELF_SUBJECT_ID
from aios_core.ingest.conversation import INTERACTION_DIMENSION
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError

# Index lookup tokens for a memory *act*. Each must be a single discriminative token
# after CJK bi-gram tokenization — "记一下" would decompose into "记一/一下" and pull
# in every sentence containing "一下", so it is only a validator, never a lookup key.
_MEMORY_ACT_LOOKUP_TOKENS = ("记住", "记下", "remember")
# The candidate must itself carry a directive, not merely mention remembering.
_MEMORY_DIRECTIVE_MARKERS = ("记住", "记下", "记一下", "记下来", "remember")
_MEMORY_DIRECTIVE_ANCHOR_LIMIT = 2


class RecommendationSnapshotUnavailable(RuntimeError):
    """The search projection does not cover the requested knowledge cutoff."""


class MemoryCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    object_id: str
    revision: int = Field(ge=1)
    object_type: str
    dimension: str
    excerpt: str
    retrieval_score: int = Field(ge=0)
    match_reason: str = "current_topic_index_overlap"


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
        vector_index: Any | None = None,
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
    ) -> None:
        if default_limit < 1:
            raise ValueError("default_limit must be >= 1")
        self.index = index
        self.store = store
        self.default_limit = default_limit
        self.vector_index = vector_index
        self.source_admission = source_admission

    def _is_admitted(self, hit: Any, payload: dict[str, Any]) -> bool:
        return (
            self.source_admission is None
            or bool(
                self.source_admission(
                    hit.object_id,
                    hit.object_type,
                    payload,
                )
            )
        )

    @staticmethod
    def _require_cutoff_coverage(
        page: Any,
        cutoff_world_revision: int,
        *,
        source: str,
    ) -> int:
        watermark = int(page.index_watermark)
        if watermark < cutoff_world_revision:
            raise RecommendationSnapshotUnavailable(
                f"{source} index watermark {watermark} does not cover "
                f"knowledge cutoff revision {cutoff_world_revision}"
            )
        return watermark

    def _memory_directive_anchors(
        self,
        *,
        subject_id: str | None,
        as_of: datetime | None,
        cutoff_world_revision: int,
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
            self._require_cutoff_coverage(
                page, cutoff_world_revision, source=f"memory directive anchor {token!r}"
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

                if not self._is_admitted(hit, payload):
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
        source_subject_ids: Sequence[str] | None = None,
        exclude_session_id: str | None = None,
        limit: int | None = None,
        history_needed: bool | None = None,
        antecedent_fallback: bool = False,
        memory_directive_reference: bool = False,
        current_utterance: str | None = None,
        as_of: datetime | None = None,
    ) -> RecommendationBundle:
        topic = (current_topic or "").strip()
        # Recommendation identity is pinned to the turn's knowledge cut, not
        # the live global revision. Later-learned writes must not rewrite history
        # or force a historical turn to retry against facts it cannot yet know.
        # Pin one explicit knowledge-cut revision for the entire multi-owner read.
        # SearchPage.world_revision describes the live World, not this historical
        # as-of view, and must never be combined across independently read pages.
        cutoff_world_revision = int(
            self.store.world_revision_at_knowledge_cutoff(as_of)
            if as_of is not None
            else self.store.current_world_revision()
        )
        initial_index_watermark = int(self.index.watermark())
        if initial_index_watermark < cutoff_world_revision:
            raise RecommendationSnapshotUnavailable(
                "search index watermark does not cover recommendation knowledge cutoff"
            )
        observed_index_watermarks = [initial_index_watermark]

        explicit_recall = bool(antecedent_fallback or memory_directive_reference)
        if not topic and not explicit_recall:
            return RecommendationBundle(
                current_topic=None,
                topic_gate_open=False,
                world_revision=cutoff_world_revision,
                index_watermark=initial_index_watermark,
                cards=(),
                reason="no_current_topic",
            )
        if history_needed is False and not explicit_recall:
            return RecommendationBundle(
                current_topic=topic or None,
                topic_gate_open=True,
                world_revision=cutoff_world_revision,
                index_watermark=initial_index_watermark,
                cards=(),
                reason="current_topic_does_not_need_history",
            )


        take = self.default_limit if limit is None else max(1, int(limit))
        if source_subject_ids is None:
            query_subjects: tuple[str | None, ...] = (subject_id,)
        else:
            query_subjects = tuple(dict.fromkeys(
                str(item).strip()
                for item in source_subject_ids
                if str(item).strip()
            ))
            if not query_subjects:
                query_subjects = (subject_id,)

        # Query each authorized World independently. The index applies the
        # subject filter before keyword/vector candidate selection; merging only
        # the bounded result pages prevents cross-subject Top-K starvation.
        pages = []
        if topic:
            for query_subject in query_subjects:
                page = self.index.hybrid_recall(
                    topic,
                    vector_index=self.vector_index,
                    subject=query_subject,
                    as_of=as_of,
                    limit=max(take * 4, take),
                )
                observed_index_watermarks.append(
                    self._require_cutoff_coverage(
                        page,
                        cutoff_world_revision,
                        source=f"owner {query_subject!r} topic recall",
                    )
                )
                pages.append(page)
        merged_hits = [
            (subject_rank, hit)
            for subject_rank, page in enumerate(pages)
            for hit in page.hits
        ]
        merged_hits.sort(
            key=lambda item: (
                -int(item[1].score),
                item[0],
                item[1].subject_id,
                item[1].object_id,
                item[1].revision,
            )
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
                cutoff_world_revision=cutoff_world_revision,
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

        for _subject_rank, hit in merged_hits:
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

            if not self._is_admitted(hit, payload):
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

        antecedent_added = False
        if antecedent_fallback and len(cards) < take:
            # Deictic/elliptical follow-ups can have zero lexical overlap with the
            # antecedent. Expose only a small set of current/recent world candidates;
            # do not choose which one the user means.
            # Use the exact same authorized World set as lexical/vector recall.
            # Fetch bounded pages per owner and interleave them so a high-volume
            # User World cannot crowd AI-Self antecedents out of the candidate set.
            recent_pages = [
                self.index.recent_candidates(
                    subject=query_subject,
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
                for query_subject in query_subjects
            ]
            for query_subject, page in zip(query_subjects, recent_pages):
                observed_index_watermarks.append(
                    self._require_cutoff_coverage(
                        page,
                        cutoff_world_revision,
                        source=f"owner {query_subject!r} antecedent recall",
                    )
                )
            recent_hits: list[tuple[str | None, Any]] = []
            depth = 0
            while True:
                added = False
                for query_subject, page_hits in zip(
                    query_subjects, (page.hits for page in recent_pages)
                ):
                    if depth < len(page_hits):
                        recent_hits.append((query_subject, page_hits[depth]))
                        added = True
                if not added:
                    break
                depth += 1

            external_or_structured: list[MemoryCard] = []
            prior_user_dialogue: list[MemoryCard] = []

            # A recovered Rapport CurvePoint is a durable AI-self continuity
            # anchor. It is not an Observation/Event/Claim antecedent and can be
            # older than the bounded recent-candidate page; fetch it separately.
            if AI_SELF_SUBJECT_ID in query_subjects:
                rapport_page = self.index.search_mind(
                    subject=AI_SELF_SUBJECT_ID,
                    dimension=AI_RAPPORT_DIMENSION,
                    object_types=(ObjectType.DIMENSION_CURVE_POINT.value,),
                    include_annotations=False,
                    as_of=as_of,
                    limit=16,
                )
                observed_index_watermarks.append(
                    self._require_cutoff_coverage(
                        rapport_page,
                        cutoff_world_revision,
                        source="AI Self Rapport recall",
                    )
                )
                for rapport_hit in rapport_page.hits:
                    identity = (rapport_hit.object_id, rapport_hit.revision)
                    if identity in used:
                        continue
                    try:
                        rapport_payload = self.store.get_payload(
                            rapport_hit.object_id,
                            revision=rapport_hit.revision,
                        )
                    except StoreError as exc:
                        if exc.code is not ErrorCode.NOT_FOUND:
                            raise
                        continue
                    if not self._is_admitted(rapport_hit, rapport_payload):
                        continue
                    external_or_structured.append(
                        MemoryCard(
                            object_id=rapport_hit.object_id,
                            revision=rapport_hit.revision,
                            object_type=rapport_hit.object_type,
                            dimension=rapport_hit.dimension,
                            excerpt=rapport_hit.excerpt,
                            retrieval_score=rapport_hit.score,
                            match_reason="ai_self_rapport_antecedent",
                        )
                    )
                    break

            for source_subject, hit in recent_hits:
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

                if (
                    source_subject is not None
                    and str(payload.get("subject_id") or "") != source_subject
                ):
                    continue
                if not self._is_admitted(hit, payload):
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

        return RecommendationBundle(
            current_topic=topic,
            topic_gate_open=True,
            world_revision=cutoff_world_revision,
            index_watermark=min(observed_index_watermarks),
            cards=tuple(cards),
            reason=reason,
        )
