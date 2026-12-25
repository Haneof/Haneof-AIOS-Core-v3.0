"""ALL_DIMENSIONS world projection for AIOS v3.0.

This module builds a transient cross-dimension observation view over one time
window. It preserves each source object's type and provenance. It never writes a
parent dimension, never fabricates a causal narrative, and never changes world truth.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.cleaning.admission import GarbageSourceAdmission
from aios_core.contracts.enums import ErrorCode
from aios_core.curves.provenance import (
    ai_self_memory_is_owned_by_user,
    dimension_curve_point_is_admissible,
)
from aios_core.contracts.time import as_utc
from aios_core.query.search import WorldSearchIndex
from aios_core.storage.sqlite_store import SQLiteWorldStore, StoreError


class ProjectionItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    object_id: str
    revision: int = Field(ge=1)
    subject_id: str = Field(min_length=1)
    object_type: str
    dimension: str
    occurred_at: datetime | None = None
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_time(self) -> "ProjectionItem":
        if self.occurred_at is not None:
            as_utc(self.occurred_at, "occurred_at")
        return self


class DimensionProjectionSlice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension: str = Field(min_length=1)
    items: tuple[ProjectionItem, ...] = ()
    truncated: bool = False


class AllDimensionsProjection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    window_start: datetime
    window_end: datetime
    world_revision: int = Field(ge=0)
    index_watermark: int = Field(ge=0)
    slices: tuple[DimensionProjectionSlice, ...]
    query: str | None = None

    @model_validator(mode="after")
    def validate_window(self) -> "AllDimensionsProjection":
        start = as_utc(self.window_start, "window_start")
        end = as_utc(self.window_end, "window_end")
        if end < start:
            raise ValueError("window_end must not be before window_start")
        return self

    def as_model_context(self) -> dict[str, Any]:
        """Return a model-facing view that contains observations, not conclusions."""
        return self.model_dump(mode="python")


def _text(payload: dict[str, Any]) -> str:
    object_type = str(payload.get("object_type") or "")
    if object_type == "summary":
        return str(payload.get("content") or "")
    if object_type == "event":
        parts = [
            str(payload.get("title") or "").strip(),
            str(payload.get("interpretation") or "").strip(),
        ]
        return " | ".join(part for part in parts if part)
    if object_type == "claim":
        return str(payload.get("content") or "")
    if object_type == "observation":
        value = payload.get("value")
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    if object_type == "relation":
        return str(payload.get("relation_type") or "")
    if object_type == "dimension_curve_point":
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        parts: list[str] = []
        dimension = metadata.get("dimension")
        if isinstance(dimension, str) and dimension.strip():
            parts.append(dimension.strip())
        value = payload.get("value")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parts.append(f"value={float(value):.6g}")
        tier = metadata.get("rapport_tier")
        if isinstance(tier, str) and tier.strip():
            parts.append(f"rapport_tier={tier.strip()}")
        for key in ("active_promises", "fulfilled_promises", "fulfilment_rate"):
            selected = metadata.get(key)
            if isinstance(selected, (int, float)) and not isinstance(selected, bool):
                parts.append(f"{key}={float(selected):.6g}")
        granularity = payload.get("granularity")
        if isinstance(granularity, str) and granularity.strip():
            parts.append(f"granularity={granularity.strip()}")
        return " | ".join(parts)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)[:2000]


def _occurred(payload: dict[str, Any]) -> datetime | None:
    for key in ("summary_time", "event_time", "valid_time", "occurred"):
        extent = payload.get(key)
        if isinstance(extent, dict):
            raw = extent.get("start")
            if isinstance(raw, str):
                try:
                    return as_utc(datetime.fromisoformat(raw), f"{key}.start")
                except ValueError:
                    pass
    raw = payload.get("recorded_at")
    if isinstance(raw, str):
        try:
            return as_utc(datetime.fromisoformat(raw), "recorded_at")
        except ValueError:
            pass
    return None


class AllDimensionsProjectionService:
    """Build a cross-dimension observation window without producing cognition."""

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        index: WorldSearchIndex,
        subject_id: str = "user_1",
        max_items_per_dimension: int = 12,
        ai_self_owner_id: str | None = None,
        source_admission: Callable[[str, str, dict[str, Any]], bool] | None = None,
        allowed_subject_ids: Sequence[str] | None = None,
    ) -> None:
        if max_items_per_dimension < 1:
            raise ValueError("max_items_per_dimension must be >= 1")
        self.store = store
        self.index = index
        self.subject_id = subject_id
        self.ai_self_owner_id = str(ai_self_owner_id or subject_id).strip()
        if not self.ai_self_owner_id:
            raise ValueError("ai_self_owner_id must not be blank")
        self.max_items_per_dimension = max_items_per_dimension
        self.source_admission = source_admission
        self.allowed_subject_ids = tuple(dict.fromkeys(
            (subject_id, *(allowed_subject_ids or ()))
        ))
        if any(not item.strip() for item in self.allowed_subject_ids):
            raise ValueError("allowed_subject_ids must not contain blank values")
        self._durable_source_admission = GarbageSourceAdmission(
            store=store,
            subject_ids=self.allowed_subject_ids,
        )

    def _is_admitted(
        self,
        *,
        object_id: str,
        object_type: str,
        payload: dict[str, Any],
        knowledge_cutoff: datetime | None,
    ) -> bool:
        metadata = payload.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        projection_only_annotation = metadata.get("_projection_only_annotation") is True
        # Only explicit NOT_FOUND annotation fallbacks are outside WorldStore.
        if not projection_only_annotation and not self._durable_source_admission.is_admitted(
            object_id,
            object_type,
            payload,
            knowledge_cutoff=knowledge_cutoff,
        ):
            return False
        if not ai_self_memory_is_owned_by_user(
            self.store,
            object_id,
            object_type,
            payload,
            owner_user_id=self.ai_self_owner_id,
            knowledge_cutoff=knowledge_cutoff,
        ):
            return False
        return (
            self.source_admission is None
            or bool(self.source_admission(object_id, object_type, payload))
        )

    def project(
        self,
        *,
        dimensions: Sequence[str],
        window_start: datetime,
        window_end: datetime,
        query: str | None = None,
        object_types: Sequence[str] = (
            "summary",
            "event",
            "claim",
            "observation",
            "dimension_curve_point",
        ),
        as_of: datetime | None = None,
    ) -> AllDimensionsProjection:
        start = as_utc(window_start, "window_start")
        end = as_utc(window_end, "window_end")
        if end < start:
            raise ValueError("window_end must not be before window_start")

        clean_dimensions = tuple(dict.fromkeys(d.strip() for d in dimensions if d.strip()))
        if not clean_dimensions:
            raise ValueError("ALL_DIMENSIONS projection requires at least one explicit dimension")

        slices: list[DimensionProjectionSlice] = []
        max_watermark = self.index.watermark()
        # Report the World version visible at the requested knowledge cut, not
        # today's head. Search pages expose their current projection revision;
        # that must not overwrite historical provenance metadata.
        world_revision = (
            int(self.store.current_world_revision())
            if as_of is None
            else int(self.store.world_revision_at_knowledge_cutoff(as_of))
        )

        for dimension in clean_dimensions:
            # Each authorized private World is queried independently so a
            # high-volume user's Top-K cannot starve AI-self (or vice versa).
            # Items preserve subject_id; a cross-dimension view is not a merge
            # of private ownership.
            latest_by_id: dict[tuple[str, str], Any] = {}
            for source_subject in self.allowed_subject_ids:
                if query and query.strip():
                    page = self.index.recall_candidates(
                        query.strip(),
                        subject=source_subject,
                        dimension=dimension,
                        object_types=object_types,
                        time_range=(start, end),
                        as_of=as_of,
                        limit=self.max_items_per_dimension * 4,
                    )
                else:
                    page = self.index.search_mind(
                        subject=source_subject,
                        dimension=dimension,
                        object_types=object_types,
                        time_range=(start, end),
                        include_annotations=True,
                        as_of=as_of,
                        limit=self.max_items_per_dimension * 4,
                    )
                max_watermark = max(max_watermark, page.index_watermark)
                if as_of is None:
                    world_revision = max(world_revision, page.world_revision)

                for hit in page.hits:
                    try:
                        payload = self.store.get_payload(
                            hit.object_id,
                            revision=hit.revision,
                            knowledge_cutoff=as_of,
                        )
                    except StoreError as exc:
                        if (
                            not hit.is_annotation
                            or exc.code is not ErrorCode.NOT_FOUND
                        ):
                            raise
                        payload = {
                            "object_type": hit.object_type,
                            "subject_id": hit.subject_id,
                            "revision": hit.revision,
                            "metadata": {"_projection_only_annotation": True},
                            "recorded_at": None,
                        }
                    if str(payload.get("subject_id") or hit.subject_id) != source_subject:
                        continue
                    if not self._is_admitted(
                        object_id=hit.object_id,
                        object_type=hit.object_type,
                        payload=payload,
                        knowledge_cutoff=as_of,
                    ):
                        continue
                    if (
                        hit.object_type == "dimension_curve_point"
                        and not dimension_curve_point_is_admissible(
                            self.store,
                            payload,
                            expected_dimension=dimension,
                            knowledge_cutoff=as_of,
                            expected_owner_id=self.ai_self_owner_id,
                        )
                    ):
                        continue
                    identity = (source_subject, hit.object_id)
                    current = latest_by_id.get(identity)
                    if current is None or hit.revision > current.revision:
                        latest_by_id[identity] = hit

            candidates = list(latest_by_id.values())
            # Prefer coarse summaries when they exist, then events/claims, while
            # retaining observations for drill-down and evidence.
            type_rank = {"summary": 0, "event": 1, "claim": 2, "reinterpretation": 2, "observation": 3}
            owner_order = tuple(sorted(self.allowed_subject_ids))
            owner_candidates: dict[str, list[Any]] = {
                owner: sorted(
                    (hit for hit in candidates if hit.subject_id == owner),
                    key=lambda hit: (
                        type_rank.get(hit.object_type, 4),
                        -hit.revision,
                        hit.object_id,
                    ),
                )
                for owner in owner_order
            }
            # Round-robin subjects before applying the per-dimension cap. Each
            # owner keeps its own type priority, but a high-volume World cannot
            # consume every slot and starve another authorized World.
            fair_candidates: list[Any] = []
            depth = 0
            while len(fair_candidates) < len(candidates):
                added = False
                for owner in owner_order:
                    owner_items = owner_candidates[owner]
                    if depth < len(owner_items):
                        fair_candidates.append(owner_items[depth])
                        added = True
                if not added:
                    break
                depth += 1

            truncated = len(candidates) > self.max_items_per_dimension
            items: list[ProjectionItem] = []
            for hit in fair_candidates[: self.max_items_per_dimension]:
                try:
                    payload = self.store.get_payload(
                        hit.object_id,
                        revision=hit.revision,
                        knowledge_cutoff=as_of,
                    )
                except StoreError as exc:
                    if (
                        not hit.is_annotation
                        or exc.code is not ErrorCode.NOT_FOUND
                    ):
                        raise
                    # Projection-only retrospective annotations intentionally live
                    # outside object_revisions; only that exact case may fall back.
                    payload = {
                        "object_type": hit.object_type,
                        "subject_id": hit.subject_id,
                        "metadata": {"_projection_only_annotation": True},
                        "recorded_at": None,
                    }
                metadata = payload.get("metadata")
                items.append(
                    ProjectionItem(
                        object_id=hit.object_id,
                        revision=hit.revision,
                        subject_id=hit.subject_id,
                        object_type=hit.object_type,
                        dimension=dimension,
                        occurred_at=_occurred(payload),
                        text=_text(payload) or hit.excerpt,
                        metadata=dict(metadata) if isinstance(metadata, dict) else {},
                    )
                )

            slices.append(
                DimensionProjectionSlice(
                    dimension=dimension,
                    items=tuple(items),
                    truncated=truncated,
                )
            )

        return AllDimensionsProjection(
            window_start=start,
            window_end=end,
            world_revision=world_revision,
            index_watermark=max_watermark,
            slices=tuple(slices),
            query=(query or "").strip() or None,
        )
