from __future__ import annotations


class BudgetExceeded(RuntimeError):
    def __init__(self, limit_name: str, used: int | float, limit: int | float):
        self.limit_name = limit_name
        self.used = used
        self.limit = limit
        super().__init__(f"budget exceeded: {limit_name} used={used} limit={limit}")

    def payload(self) -> dict:
        return {
            "budget_blocked": True,
            "limit_name": self.limit_name,
            "used": self.used,
            "limit": self.limit,
        }
