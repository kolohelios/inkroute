"""Offline validation of a single-writer, append-only personal broker journal."""

from dataclasses import dataclass, field
import re

from .protocol import MAX_COST, require


BUDGET = 10_000_000_000  # USD 10, including external historical commitments


@dataclass
class Ledger:
    charged: int = 0
    seen: set = field(default_factory=set)
    pending: str | None = None
    expected: int | None = None

    def apply(self, record):
        """Check the next transition before a durable write, including on replay.

        The sender must hold its exclusive lock through reconciliation. No
        timeout, transport failure or invalid reading releases a reservation.
        """
        event = record["event"]
        binding = record["binding"]
        cost = record["nanousd"]
        require(set(record) == {"event", "binding", "nanousd"})
        require(re.fullmatch("[0-9a-f]{64}", binding) and type(cost) is int)
        if event == "reserve":
            require(not self.pending and binding not in self.seen and cost == MAX_COST)
            self.seen.add(binding)
            self.pending = binding
        elif event == "observed":
            require(binding == self.pending and self.expected is None and 0 < cost <= MAX_COST)
            self.expected = cost
        elif event == "billed":
            require(binding == self.pending and cost == self.expected)
            self.charged += cost
            self.pending = self.expected = None
        else:
            raise ValueError("unknown ledger event")

    def committed(self, prior):
        require(type(prior) is int and prior >= 0)
        return prior + self.charged + (MAX_COST if self.pending else 0)

    def reserve(self, binding, prior):
        require(self.committed(prior) + MAX_COST <= BUDGET)
        record = dict(event="reserve", binding=binding, nanousd=MAX_COST)
        self.apply(record)
        return record
