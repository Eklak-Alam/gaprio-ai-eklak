"""A request budget: one deadline plus call and byte counters, shared by every step of one request."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.core.errors import BudgetError


@dataclass
class Budget:
    seconds: float
    max_calls: int = 60
    max_bytes: int = 15 * 1024 * 1024
    started: float = field(default_factory=time.monotonic)
    calls: int = 0
    bytes: int = 0

    def remaining(self) -> float:
        """Seconds left; raises when the deadline has passed."""
        left = self.seconds - (time.monotonic() - self.started)
        if left <= 0:
            raise BudgetError("budget_exceeded", "deadline reached")
        return left

    def left_or_zero(self) -> float:
        return max(0.0, self.seconds - (time.monotonic() - self.started))

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def call(self) -> None:
        self.remaining()
        self.calls += 1
        if self.calls > self.max_calls:
            raise BudgetError("budget_exceeded", "too many calls")

    def charge_bytes(self, n: int) -> None:
        self.bytes += max(0, n)
        if self.bytes > self.max_bytes:
            raise BudgetError("budget_exceeded", "too much data")

    def slice(self, fraction: float, floor: float = 0.3) -> float:
        """A timeout for one sub-step: a share of what is left, never below `floor`."""
        return max(floor, self.left_or_zero() * fraction)
