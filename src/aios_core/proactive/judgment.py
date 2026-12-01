"""Model judgment for proactive contact (optimisation plan §5 step 4).

After the mechanical trigger raises a dimension-change Wake, the
resident model decides whether to actually contact the user — and it
must be able to decide *not* to.  This module is the contract for
that judgment; it never calls a model itself.

* :func:`build_dimension_change_brief` renders the trigger signal as
  deterministic text the model can judge from: the dimension, what
  changed, how far outside its own history that is, the evidence
  (pinned object refs), and the user rules in effect.  Nothing in the
  brief is model-generated, so the numbers are auditable.
* :class:`DimensionContactVerdict` is the typed answer the model
  returns.  ``contact=True`` requires a draft message; the draft must
  only use the evidence listed (the refs are carried so the delivery
  path can check them).  When in doubt the model answers
  ``contact=False`` — a missed report hurts less than a false
  disturbance.

The verdict is consumed by the wake-run delivery path (the model's
own output, gated by Step-0) or by a future external dispatcher that
hands an approved verdict to a :class:`ProactiveChannel`.  Either way,
the verdict is the only thing that authorises contact.
"""

from __future__ import annotations

from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.refs import ObjectRef
from aios_core.proactive.rules import ProactiveUserRules
from aios_core.proactive.trigger import DimensionChangeSignal


def build_dimension_change_brief(
    signal: DimensionChangeSignal,
    *,
    rules: ProactiveUserRules | None = None,
) -> str:
    """Render a trigger signal as deterministic model-readable text."""
    lines = [
        "Dimension change detected (mechanical trigger, numbers from the store):",
        f"- dimension: {signal.dimension_key} ({signal.dimension_name})",
        (
            f"- observed: {signal.observed_count} new facts in the last "
            f"{signal.recent_window_days} day(s)"
        ),
        (
            f"- baseline: mean {signal.baseline_mean:.2f} per day, "
            f"std {signal.baseline_std:.2f} over "
            f"{signal.baseline_days} days"
        ),
        (
            f"- z-score: {signal.z_score:.2f} "
            f"(threshold {signal.threshold_z:.2f}, "
            f"sensitivity {signal.sensitivity:.2f})"
        ),
        (
            f"- ratio vs baseline mean: "
            f"{signal.ratio if signal.ratio != float('inf') else 'inf (baseline mean 0)'}"
        ),
        f"- window: {signal.recent_window_start} .. {signal.recent_window_end}",
    ]
    if signal.evidence_refs:
        refs = ", ".join(
            f"{ref.object_id}@{ref.revision}" for ref in signal.evidence_refs
        )
        lines.append(f"- evidence: {refs}")
    else:
        lines.append("- evidence: (none recorded)")
    if rules is not None:
        lines.append(
            "User rules in effect: "
            f"quiet hours {rules.quiet_hours_label()}; "
            f"blocked dimensions: "
            f"{', '.join(rules.blocked_dimensions) or '(none)'}; "
            f"min interval between contacts for this dimension: "
            f"{rules.min_interval_seconds}s."
        )
    lines.append(
        "Decide whether to proactively contact the user about this "
        "change. Answer with a DimensionContactVerdict: contact=true "
        "only if the change is worth interrupting the user for, with a "
        "draft message that uses only the evidence listed above. "
        "When in doubt, answer contact=false — a missed report hurts "
        "less than a false disturbance."
    )
    return "\n".join(lines)


class DimensionContactVerdict(BaseModel):
    """The resident model's answer: contact the user or not."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contact: bool
    reason: str = Field(min_length=1)
    draft_message: str | None = None
    evidence_refs: tuple[ObjectRef, ...] = ()

    @model_validator(mode="after")
    def validate_verdict(self) -> "DimensionContactVerdict":
        if not self.reason.strip():
            raise ValueError("reason must not be blank")
        if self.contact and (
            self.draft_message is None or not self.draft_message.strip()
        ):
            raise ValueError("contact=true requires a non-blank draft_message")
        for ref in self.evidence_refs:
            if ref.revision is None:
                raise ValueError("evidence_refs must pin exact revisions")
        return self


def parse_dimension_contact_verdict(
    payload: Mapping[str, Any],
) -> DimensionContactVerdict:
    """Parse and validate a model-produced verdict payload."""
    if not isinstance(payload, Mapping):
        raise ValueError("verdict payload must be a mapping")
    return DimensionContactVerdict.model_validate(dict(payload))
