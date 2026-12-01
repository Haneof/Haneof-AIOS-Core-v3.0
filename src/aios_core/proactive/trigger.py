"""Dimension-change trigger (optimisation plan §5 step 4).

What "a dimension's data changed" means here, mechanically: new
facts joined the dimension.  The signal is the arrival count of
current-revision ``DimensionMembership`` objects for one dimension in
a recent window, compared against that dimension's own history.

The threshold is *learned from the user's normal chatting* in the
only sense that is deterministic and auditable: the baseline is the
dimension's own daily arrival counts over the preceding baseline
window, recomputed from the store on every check.  As history
accumulates the baseline — and therefore the threshold — slides
forward, so the threshold adapts over time without anyone hard-coding
a number per dimension.  Per-dimension sensitivity is the tunable
knob: it divides the z-threshold (higher sensitivity = lower bar).

The trigger never writes to the store except through
:func:`WakeBus.emit` (the Wake is a durable object like any other
trigger hit).  It never infers meaning: a signal only says "this
dimension's arrival rate is N standard deviations above its own
baseline".  Whether that is worth contacting the user about is the
resident model's judgment after dispatch (:mod:`aios_core.proactive.judgment`),
gated by the user rules at Step-0
(:func:`aios_core.proactive.rules.step0_for_dimension`).

Cold start: a dimension defined fewer than ``min_baseline_days``
before the recent window has no usable baseline and is skipped (never
triggered).  A single new fact never triggers (``min_recent_count``).
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.enums import (
    AttentionClass,
    ObjectType,
    WakeSource,
)
from aios_core.contracts.models import DimensionMembership
from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import as_utc
from aios_core.dimensions.registry import DimensionRegistryService
from aios_core.proactive.rules import ProactiveUserRules, dimension_allowed
from aios_core.storage.sqlite_store import SQLiteWorldStore
from aios_core.wake.service import WakeBus, WakeSignalReceipt, WakeSignalRequest


class DimensionTriggerConfig(BaseModel):
    """Engineering parameters for the dimension-change trigger.

    All values are defaults the deployment may tune; none of them is a
    per-dimension hard-coded threshold — the threshold itself comes
    from each dimension's own history.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Recent window (days) whose arrivals are compared to the baseline.
    recent_window_days: int = Field(default=1, ge=1)
    # Baseline window (days) immediately before the recent window.
    baseline_window_days: int = Field(default=28, ge=7)
    # Minimum days of dimension history before the recent window;
    # fewer means cold start (skip, never trigger).
    min_baseline_days: int = Field(default=7, ge=1)
    # z-score bar, divided by the dimension's sensitivity.
    z_threshold: float = Field(default=3.0, gt=0.0)
    # A single new fact never disturbs the user.
    min_recent_count: int = Field(default=2, ge=1)
    # Std floor: quiet dimensions would otherwise explode on 2 events.
    min_std: float = Field(default=0.5, ge=0.0)
    # Per-dimension sensitivity multiplier ("dim:health" -> 1.5 means
    # its bar is z_threshold / 1.5). Absent dimensions default to 1.0.
    sensitivity: Mapping[str, float] = Field(default_factory=dict)
    # WakeBus cooldown per dimension between contact attempts.
    cooldown_seconds: int = Field(default=86400, ge=0)
    # Evidence refs carried on the signal (most recent first).
    max_evidence_refs: int = Field(default=20, ge=1)

    @model_validator(mode="after")
    def validate_config(self) -> "DimensionTriggerConfig":
        if self.min_baseline_days > self.baseline_window_days:
            raise ValueError(
                "min_baseline_days must not exceed baseline_window_days"
            )
        for key, value in self.sensitivity.items():
            if not str(key).startswith("dim:") or not str(key).strip():
                raise ValueError("sensitivity keys must be 'dim:' keys")
            if not value > 0:
                raise ValueError("sensitivity values must be > 0")
        return self


class DimensionChangeSignal(BaseModel):
    """One dimension whose arrival rate is outside its own baseline."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_key: str
    dimension_name: str
    dimension_ref: ObjectRef
    observed_count: int
    baseline_mean: float
    baseline_std: float
    z_score: float
    # observed / baseline_mean; None when the baseline mean is 0.
    ratio: float | None
    sensitivity: float
    threshold_z: float
    recent_window_days: int
    baseline_window_days: int
    baseline_days: int
    recent_window_start: datetime
    recent_window_end: datetime
    evidence_refs: tuple[ObjectRef, ...] = ()

    @model_validator(mode="after")
    def validate_signal(self) -> "DimensionChangeSignal":
        as_utc(self.recent_window_start, "recent_window_start")
        as_utc(self.recent_window_end, "recent_window_end")
        if self.dimension_ref.revision is None:
            raise ValueError("dimension_ref must pin an exact revision")
        for ref in self.evidence_refs:
            if ref.revision is None:
                raise ValueError("evidence_refs must pin exact revisions")
        return self

    def to_metadata(self) -> dict[str, object]:
        """JSON-safe copy for Wake metadata (no inf, no datetimes)."""
        return {
            "dimension_key": self.dimension_key,
            "dimension_name": self.dimension_name,
            "observed_count": self.observed_count,
            "baseline_mean": self.baseline_mean,
            "baseline_std": self.baseline_std,
            "z_score": self.z_score,
            "ratio": self.ratio,
            "sensitivity": self.sensitivity,
            "threshold_z": self.threshold_z,
            "recent_window_days": self.recent_window_days,
            "baseline_window_days": self.baseline_window_days,
            "baseline_days": self.baseline_days,
            "recent_window_start": as_utc(
                self.recent_window_start, "recent_window_start"
            ).isoformat(),
            "recent_window_end": as_utc(
                self.recent_window_end, "recent_window_end"
            ).isoformat(),
            "evidence_count": len(self.evidence_refs),
        }


class DimensionCheck(BaseModel):
    """One dimension's evaluation row (triggered or not, with reason)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_key: str
    dimension_name: str
    observed_count: int
    baseline_mean: float
    baseline_std: float
    z_score: float
    threshold_z: float
    triggered: bool
    # "" when triggered; otherwise one of: insufficient_baseline,
    # below_min_count, below_threshold, blocked_by_user_rules.
    reason: str = ""


class DimensionTriggerEvaluation(BaseModel):
    """Full result of one trigger evaluation pass."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    checked_at: datetime
    signals: tuple[DimensionChangeSignal, ...] = ()
    checked: tuple[DimensionCheck, ...] = ()


class DimensionTriggerReceipt(BaseModel):
    """JSON-safe summary of one WakeBus emit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    wake_id: str
    revision: int
    state: str
    world_revision: int
    merged: bool = False
    suppressed: bool = False


class DimensionTriggerRun(BaseModel):
    """Evaluation plus the Wake receipts it produced."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evaluation: DimensionTriggerEvaluation
    receipts: tuple[DimensionTriggerReceipt, ...] = ()

    def status_dict(self) -> dict[str, object]:
        return {
            "checked_at": as_utc(
                self.evaluation.checked_at, "checked_at"
            ).isoformat(),
            "signals": [s.dimension_key for s in self.evaluation.signals],
            "checked": [
                {
                    "dimension_key": c.dimension_key,
                    "observed_count": c.observed_count,
                    "baseline_mean": c.baseline_mean,
                    "z_score": c.z_score,
                    "triggered": c.triggered,
                    "reason": c.reason,
                }
                for c in self.evaluation.checked
            ],
            "receipts": [r.model_dump(mode="json") for r in self.receipts],
        }


class DimensionChangeTriggerService:
    """Mechanical per-dimension arrival-rate trigger, emitting Wakes."""

    RULE_ID_PREFIX = "dimension_change:"
    TRIGGER_KIND = "dimension_change"

    def __init__(
        self,
        *,
        store: SQLiteWorldStore,
        wake_bus: WakeBus,
        index=None,
        subject_id: str = "user_1",
    ) -> None:
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("subject_id must not be blank")
        self.store = store
        self.wake_bus = wake_bus
        self.index = index
        self.subject_id = subject_id.strip()

    def evaluate(
        self,
        *,
        now: datetime,
        config: DimensionTriggerConfig | None = None,
        rules: ProactiveUserRules | None = None,
    ) -> DimensionTriggerEvaluation:
        """Compute the signal for every live dimension. No writes."""
        cfg = config or DimensionTriggerConfig()
        moment = as_utc(now, "now")
        recent_start = moment - timedelta(days=cfg.recent_window_days)
        registry = DimensionRegistryService(
            store=self.store,
            index=self.index,
            subject_id=self.subject_id,
        )
        definitions = registry.current_dimensions(include_terminal=False)

        # Current-revision memberships, grouped by dimension object id.
        stamps: dict[str, list[datetime]] = defaultdict(list)
        members: dict[str, list[DimensionMembership]] = defaultdict(list)
        for payload in self.store.list_payloads(
            object_type=ObjectType.DIMENSION_MEMBERSHIP,
            subject_id=self.subject_id,
        ):
            membership = DimensionMembership.model_validate(payload)
            dim_id = membership.dimension_ref.object_id
            stamps[dim_id].append(
                as_utc(membership.recorded_at, "recorded_at")
            )
            members[dim_id].append(membership)

        checks: list[DimensionCheck] = []
        signals: list[DimensionChangeSignal] = []
        for definition in definitions:
            key = str(definition.metadata.get("dimension_key") or "").strip()
            if not key:
                continue
            name = str(definition.name or key)
            dim_id = definition.object_id
            birth = as_utc(definition.recorded_at, "recorded_at")
            dim_stamps = sorted(stamps.get(dim_id, []))
            # Baseline covers only days since the dimension was defined.
            baseline_days = min(
                cfg.baseline_window_days,
                (recent_start.date() - birth.date()).days,
            )
            recent_count = sum(
                1 for t in dim_stamps if recent_start <= t <= moment
            )
            if baseline_days < cfg.min_baseline_days:
                checks.append(
                    DimensionCheck(
                        dimension_key=key,
                        dimension_name=name,
                        observed_count=recent_count,
                        baseline_mean=0.0,
                        baseline_std=0.0,
                        z_score=0.0,
                        threshold_z=cfg.z_threshold,
                        triggered=False,
                        reason="insufficient_baseline",
                    )
                )
                continue
            baseline_end = recent_start
            baseline_start = baseline_end - timedelta(days=baseline_days)
            day_counts = Counter(
                t.date()
                for t in dim_stamps
                if baseline_start <= t < baseline_end
            )
            counts = [
                day_counts.get(
                    (baseline_start + timedelta(days=d)).date(), 0
                )
                for d in range(baseline_days)
            ]
            mean = statistics.fmean(counts)
            std = max(statistics.pstdev(counts), cfg.min_std)
            z_score = (recent_count - mean) / std
            sensitivity = float(cfg.sensitivity.get(key, 1.0))
            threshold_z = cfg.z_threshold / sensitivity
            if rules is not None and not dimension_allowed(rules, key):
                checks.append(
                    DimensionCheck(
                        dimension_key=key,
                        dimension_name=name,
                        observed_count=recent_count,
                        baseline_mean=mean,
                        baseline_std=std,
                        z_score=z_score,
                        threshold_z=threshold_z,
                        triggered=False,
                        reason="blocked_by_user_rules",
                    )
                )
                continue
            if recent_count < cfg.min_recent_count:
                reason = "below_min_count"
                triggered = False
            elif z_score < threshold_z:
                reason = "below_threshold"
                triggered = False
            else:
                reason = ""
                triggered = True
            checks.append(
                DimensionCheck(
                    dimension_key=key,
                    dimension_name=name,
                    observed_count=recent_count,
                    baseline_mean=mean,
                    baseline_std=std,
                    z_score=z_score,
                    threshold_z=threshold_z,
                    triggered=triggered,
                    reason=reason,
                )
            )
            if not triggered:
                continue
            recent_members = sorted(
                (
                    m
                    for m in members.get(dim_id, [])
                    if recent_start
                    <= as_utc(m.recorded_at, "recorded_at")
                    <= moment
                ),
                key=lambda m: as_utc(m.recorded_at, "recorded_at"),
                reverse=True,
            )[: cfg.max_evidence_refs]
            signals.append(
                DimensionChangeSignal(
                    dimension_key=key,
                    dimension_name=name,
                    dimension_ref=ObjectRef(
                        object_id=dim_id,
                        revision=definition.revision,
                    ),
                    observed_count=recent_count,
                    baseline_mean=mean,
                    baseline_std=std,
                    z_score=z_score,
                    ratio=(recent_count / mean) if mean > 0 else None,
                    sensitivity=sensitivity,
                    threshold_z=threshold_z,
                    recent_window_days=cfg.recent_window_days,
                    baseline_window_days=cfg.baseline_window_days,
                    baseline_days=baseline_days,
                    recent_window_start=recent_start,
                    recent_window_end=moment,
                    evidence_refs=tuple(
                        ObjectRef(
                            object_id=m.object_id,
                            revision=m.revision,
                        )
                        for m in recent_members
                    ),
                )
            )
        return DimensionTriggerEvaluation(
            checked_at=moment,
            signals=tuple(signals),
            checked=tuple(checks),
        )

    def emit(
        self,
        signal: DimensionChangeSignal,
        *,
        now: datetime,
        config: DimensionTriggerConfig | None = None,
    ) -> WakeSignalReceipt:
        """Raise one Wake for a signal. The WakeBus merges/cools down."""
        cfg = config or DimensionTriggerConfig()
        moment = as_utc(now, "now")
        priority = int(
            min(95, max(50, 50 + 10 * (signal.z_score - signal.threshold_z)))
        )
        return self.wake_bus.emit(
            WakeSignalRequest(
                wake_source=WakeSource.MECHANICAL_CHANGE,
                rule_id=f"{self.RULE_ID_PREFIX}{signal.dimension_key}",
                observed_at=moment,
                evidence_refs=(
                    signal.dimension_ref,
                    *signal.evidence_refs,
                ),
                priority=priority,
                dedupe_key=(
                    f"{self.RULE_ID_PREFIX}{signal.dimension_key}:"
                    f"{moment.date().isoformat()}"
                ),
                cooldown_seconds=cfg.cooldown_seconds,
                attention_class=AttentionClass.INTERRUPT,
                metadata={
                    "trigger_kind": self.TRIGGER_KIND,
                    "dimension_change": signal.to_metadata(),
                },
            )
        )

    def check_and_emit(
        self,
        *,
        now: datetime,
        config: DimensionTriggerConfig | None = None,
        rules: ProactiveUserRules | None = None,
    ) -> DimensionTriggerRun:
        """Evaluate every live dimension and raise a Wake per signal."""
        cfg = config or DimensionTriggerConfig()
        evaluation = self.evaluate(now=now, config=cfg, rules=rules)
        receipts: list[DimensionTriggerReceipt] = []
        for signal in evaluation.signals:
            receipt = self.emit(signal, now=now, config=cfg)
            receipts.append(
                DimensionTriggerReceipt(
                    wake_id=receipt.wake_id,
                    revision=receipt.revision,
                    state=receipt.state,
                    world_revision=receipt.world_revision,
                    merged=receipt.merged,
                    suppressed=receipt.suppressed,
                )
            )
        return DimensionTriggerRun(
            evaluation=evaluation,
            receipts=tuple(receipts),
        )
