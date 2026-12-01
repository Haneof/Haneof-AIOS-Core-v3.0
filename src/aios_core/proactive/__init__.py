"""Proactive contact (optimisation plan §5 step 4).

Step 4 adds the one capability the repo did not have: when a dimension's
data moves outside the user's normal range, the system can proactively
contact the user about it — outside a conversation, not only as a memory
card inside one.

Design (follows the repo's constitution, especially C09):

* The *trigger* is mechanical and deterministic.  A dimension's "normal"
  is its own history in the store: daily counts of new
  DimensionMembership facts over a baseline window.  The threshold is
  learned from that history (mean + k·std, k scaled by per-dimension
  sensitivity) and slides forward as history accumulates — so the
  threshold is *learned from the user's normal chatting and adapts over
  time*, without a model call in the trigger path and without writing
  anything into the store.  The trigger is a derived view, like the
  vector index: rebuildable from the store, never a truth store.
* The trigger only *raises a Wake* (``WakeSource.MECHANICAL_CHANGE``,
  ``rule_id="dimension_change:<dim_key>"``).  Semantic interpretation
  belongs to the resident CognitiveRuntime after dispatch, per C09.
  The Wake's attention class is INTERRUPT, which means "eligible for
  user delivery if the model and the user rules agree" — not "must
  interrupt".  The WakeBus merge/cooldown bounds the volume.
* The *user rules* (master switch, quiet hours, allowed/blocked
  dimensions, per-dimension cooldown) are enforced mechanically at the
  Step-0 gate, scoped to dimension-change Wakes only.  The model never
  has to remember them.
* The *judgment* (contact or not) is the resident model's, given a
  deterministic brief and a typed verdict contract
  (:mod:`aios_core.proactive.judgment`).
* The *delivery channel* is a pluggable interface
  (:mod:`aios_core.proactive.channel`).  The default is a no-op channel:
  nothing leaves the process until a deployment wires a real channel.
  The master switch defaults to OFF for the same reason.
"""

from __future__ import annotations

from aios_core.proactive.channel import (
    InMemoryProactiveChannel,
    NoOpProactiveChannel,
    ProactiveChannel,
    ProactiveDeliveryReceipt,
    ProactiveMessage,
)
from aios_core.proactive.judgment import (
    DimensionContactVerdict,
    build_dimension_change_brief,
    parse_dimension_contact_verdict,
)
from aios_core.proactive.rules import (
    ProactiveUserRules,
    dimension_allowed,
    is_quiet_hour,
    step0_for_dimension,
)
from aios_core.proactive.trigger import (
    DimensionChangeSignal,
    DimensionChangeTriggerService,
    DimensionCheck,
    DimensionTriggerConfig,
    DimensionTriggerEvaluation,
    DimensionTriggerReceipt,
    DimensionTriggerRun,
)

__all__ = [
    "DimensionChangeSignal",
    "DimensionChangeTriggerService",
    "DimensionCheck",
    "DimensionContactVerdict",
    "DimensionTriggerConfig",
    "DimensionTriggerEvaluation",
    "DimensionTriggerReceipt",
    "DimensionTriggerRun",
    "InMemoryProactiveChannel",
    "NoOpProactiveChannel",
    "ProactiveChannel",
    "ProactiveDeliveryReceipt",
    "ProactiveMessage",
    "ProactiveUserRules",
    "build_dimension_change_brief",
    "dimension_allowed",
    "is_quiet_hour",
    "parse_dimension_contact_verdict",
    "step0_for_dimension",
]
