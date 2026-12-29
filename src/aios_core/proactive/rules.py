"""User rules for proactive contact (optimisation plan §5 step 4).

These are the user's own rules, as runtime configuration — not store
truth, not model output.  The user can turn proactive contact off and
tune every knob at any time; the defaults are deliberately conservative
because a false disturbance hurts more than a missed report:

* master switch defaults to OFF — nothing proactively contacts the
  user until they turn it on;
* quiet hours default to 23:00–07:00 (user timezone, changeable);
* no topic is blocked by default, but any dimension can be blocked;
* one contact attempt per dimension per day at most (enforced as the
  WakeBus cooldown on emit).

The rules are enforced mechanically at the Step-0 gate
(:func:`step0_for_dimension`), scoped to dimension-change Wakes only,
so the resident model never has to remember them — and a Wake emitted
just before quiet hours still cannot be delivered inside them.
"""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.time import require_timezone_name
from aios_core.wake.service import Step0GateInput


class ProactiveUserRules(BaseModel):
    """User-configurable rules for proactive contact. All fields tunable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Master switch. False = the system never proactively contacts the
    # user (the trigger still does not emit; see trigger.py).
    enabled: bool = False
    # Quiet hours, in ``quiet_timezone``. The interval may cross
    # midnight (start > end means overnight, e.g. 23:00–07:00).
    quiet_start: time = time(23, 0)
    quiet_end: time = time(7, 0)
    quiet_timezone: str = "Asia/Singapore"
    # Topic allow/block lists are dimension keys ("dim:...").
    # allowed_dimensions=None means every dimension is allowed unless
    # blocked. allowed and blocked must be disjoint.
    allowed_dimensions: tuple[str, ...] | None = None
    blocked_dimensions: tuple[str, ...] = ()
    # Per-dimension contact cooldown in seconds. Enforced as the WakeBus
    # cooldown on emit: at most one contact attempt per dimension per
    # interval. Default one day.
    min_interval_seconds: int = Field(default=86400, ge=0)

    @model_validator(mode="after")
    def validate_rules(self) -> "ProactiveUserRules":
        require_timezone_name(self.quiet_timezone, "quiet_timezone")
        if self.quiet_start == self.quiet_end:
            raise ValueError("quiet_start and quiet_end must differ")
        for key in (
            *(self.allowed_dimensions or ()),
            *self.blocked_dimensions,
        ):
            if not str(key).startswith("dim:") or not str(key).strip():
                raise ValueError(
                    "allowed/blocked dimensions must be 'dim:' keys"
                )
        if self.allowed_dimensions is not None and set(
            self.allowed_dimensions
        ) & set(self.blocked_dimensions):
            raise ValueError("allowed and blocked dimensions must be disjoint")
        return self

    def quiet_hours_label(self) -> str:
        return (
            f"{self.quiet_start.strftime('%H:%M')}"
            f"–{self.quiet_end.strftime('%H:%M')} "
            f"{self.quiet_timezone}"
        )


def is_quiet_hour(rules: ProactiveUserRules, now: datetime) -> bool:
    """True when ``now`` falls inside the user's quiet hours."""
    tz = ZoneInfo(rules.quiet_timezone)
    local = now.astimezone(tz).time()
    start = rules.quiet_start
    end = rules.quiet_end
    if start < end:
        return start <= local < end
    # Overnight interval, e.g. 23:00–07:00.
    return local >= start or local < end


def dimension_allowed(rules: ProactiveUserRules, dimension_key: str) -> bool:
    """True when the user allows proactive contact about this dimension."""
    key = dimension_key.strip()
    if key in rules.blocked_dimensions:
        return False
    if rules.allowed_dimensions is not None and key not in rules.allowed_dimensions:
        return False
    return True


def step0_for_dimension(
    rules: ProactiveUserRules,
    dimension_key: str,
    *,
    now: datetime,
) -> Step0GateInput:
    """Map the user rules to a Step-0 gate for one dimension-change Wake.

    This is the mechanical enforcement point.  It only ever *removes*
    delivery permission; it never grants anything the Step-0 defaults
    would deny.  The caller applies it only to dimension-change Wakes
    (other Wake kinds keep the default gate).
    """
    if not rules.enabled:
        return Step0GateInput(
            user_delivery_allowed=False,
            reasons=("proactive_disabled",),
        )
    if not dimension_allowed(rules, dimension_key):
        return Step0GateInput(
            user_delivery_allowed=False,
            reasons=("dimension_blocked_by_user_rules",),
        )
    if is_quiet_hour(rules, now):
        return Step0GateInput(
            convenience_allowed=False,
            reasons=("quiet_hours",),
        )
    return Step0GateInput(reasons=("proactive_contact_allowed",))
