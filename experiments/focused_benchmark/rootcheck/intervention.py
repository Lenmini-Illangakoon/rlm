"""The state of the one hold of a run (Step 8, P0 §7, v3.3 §4.1 and §6.6).
Finding a risk, proposing a hold, suppressing the answer and delivering the message are
separate facts. The native adapter of Step 10 owns this record. Nothing here acts.
"""

from dataclasses import dataclass, replace
from enum import StrEnum


class Delivery(StrEnum):
    """What the adapter knows about the message."""

    NOT_ATTEMPTED = "NOT_ATTEMPTED"  # No message was sent.
    PRESENT = "PRESENT"  # The next root request holds the message.
    FAILED = "FAILED"  # The message is known to be missing.
    UNKNOWN = "UNKNOWN"  # Sent, but no request shows whether it arrived.


@dataclass(frozen=True)
class HoldState:
    """Whether the hold of one run is used up. Each step returns a new state."""

    run: str
    suppressed: str | None = None  # the proposal whose answer was really suppressed
    delivery: Delivery = Delivery.NOT_ATTEMPTED

    @property
    def consumed(self) -> bool:
        """Suppression alone uses up the hold, also when the message never arrives."""
        return self.suppressed is not None

    def after_suppression(self, proposal_id: str) -> "HoldState":
        """For the adapter, at the moment it has suppressed the answer."""
        if self.consumed:
            raise ValueError("the one hold of this run is already used")
        return replace(self, suppressed=proposal_id)

    def after_delivery(self, delivery: Delivery) -> "HoldState":
        """For the adapter, once it knows more about the message. The hold stays used."""
        if not self.consumed:
            raise ValueError("no answer was suppressed, so no message can be delivered")
        return replace(self, delivery=delivery)
