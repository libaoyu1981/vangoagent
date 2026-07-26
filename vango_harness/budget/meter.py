from __future__ import annotations

from collections import defaultdict

from .exceptions import BudgetExceeded
from .policy import BudgetLimits

BUDGET_METER_STATE_KEY = "budget_meter"


class BudgetMeter:
    def __init__(self, limits: BudgetLimits):
        self.limits = limits
        self.counters: dict[str, int | float] = defaultdict(int)

    def consume(self, counter: str, amount: int | float = 1) -> None:
        if amount <= 0:
            return
        self.counters[counter] += amount
        self._check(counter)
        if counter in {"input_tokens", "output_tokens"}:
            self.counters["total_tokens"] = self.counters.get("input_tokens", 0) + self.counters.get("output_tokens", 0)
            self._check("total_tokens")

    def _check(self, counter: str) -> None:
        limit = getattr(self.limits, f"max_{counter}_per_run", None)
        if limit is not None and self.counters.get(counter, 0) > limit:
            raise BudgetExceeded(counter, self.counters[counter], limit)

    def summary(self) -> dict:
        return {"limits": self.limits.to_dict(), "counters": dict(self.counters)}
