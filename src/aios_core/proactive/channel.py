"""Pluggable outbound channel for proactive contact (optimisation plan
§5 step 4).

A "channel" is the transport that carries the resident model's
contact verdict to the user *outside* a conversation.  Which transport
to use in production (push, email, chat message, …) is a deployment
decision, deliberately not made here: this module only defines the
interface and two test doubles.

* :class:`NoOpProactiveChannel` is the default.  It delivers nothing
  and records nothing.  With the master switch defaulting to OFF and
  the no-op channel as default, nothing can reach the user by accident.
* :class:`InMemoryProactiveChannel` captures messages in a list for
  tests and for a deployment to inspect before wiring a real channel.

A future real channel implements :class:`ProactiveChannel` (``name``
plus ``send``) and is injected by the deployment.  The channel never
decides *whether* to contact the user — that decision is the model's
verdict, gated by the user rules at Step-0.  The channel only carries
an already-approved message, and its receipt is the durable proof of
what was sent.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aios_core.contracts.refs import ObjectRef
from aios_core.contracts.time import as_utc
from aios_core.storage.idempotency import canonical_json_dumps


class ProactiveMessage(BaseModel):
    """An approved proactive message, ready for a channel to carry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_key: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    verdict_reason: str = Field(min_length=1)
    evidence_refs: tuple[ObjectRef, ...] = ()
    triggered_at: datetime

    @model_validator(mode="after")
    def validate_message(self) -> "ProactiveMessage":
        as_utc(self.triggered_at, "triggered_at")
        if not self.dimension_key.startswith("dim:"):
            raise ValueError("dimension_key must start with 'dim:'")
        for ref in self.evidence_refs:
            if ref.revision is None:
                raise ValueError("evidence_refs must pin exact revisions")
        return self

    def stable_id(self) -> str:
        raw = canonical_json_dumps(
            {
                "dimension_key": self.dimension_key,
                "subject": self.subject,
                "body": self.body,
                "evidence_refs": [
                    {"object_id": r.object_id, "revision": r.revision}
                    for r in self.evidence_refs
                ],
                "triggered_at": as_utc(
                    self.triggered_at, "triggered_at"
                ).isoformat(),
            }
        )
        return (
            "proactive_msg_"
            + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
        )


class ProactiveDeliveryReceipt(BaseModel):
    """Durable proof of what a channel did with a message."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str = Field(min_length=1)
    channel: str = Field(min_length=1)
    status: str = Field(min_length=1)  # delivered | captured | dropped_noop
    delivered_at: datetime

    @model_validator(mode="after")
    def validate_receipt(self) -> "ProactiveDeliveryReceipt":
        as_utc(self.delivered_at, "delivered_at")
        return self


class ProactiveChannel(Protocol):
    """Transport for approved proactive messages."""

    @property
    def name(self) -> str: ...

    def send(self, message: ProactiveMessage) -> ProactiveDeliveryReceipt: ...


class NoOpProactiveChannel:
    """Default channel: delivers nothing, records nothing."""

    @property
    def name(self) -> str:
        return "noop"

    def send(self, message: ProactiveMessage) -> ProactiveDeliveryReceipt:
        return ProactiveDeliveryReceipt(
            message_id=message.stable_id(),
            channel=self.name,
            status="dropped_noop",
            delivered_at=as_utc(message.triggered_at, "triggered_at"),
        )


class InMemoryProactiveChannel:
    """Test double: captures messages in a list, delivers nothing."""

    def __init__(self) -> None:
        self.sent: list[ProactiveMessage] = []

    @property
    def name(self) -> str:
        return "in_memory"

    def send(self, message: ProactiveMessage) -> ProactiveDeliveryReceipt:
        self.sent.append(message)
        return ProactiveDeliveryReceipt(
            message_id=message.stable_id(),
            channel=self.name,
            status="captured",
            delivered_at=as_utc(message.triggered_at, "triggered_at"),
        )
