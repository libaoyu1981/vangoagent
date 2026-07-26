"""P24 Online Monitor model proof.

Online judge calls and production sampling remain disabled in P24-R0.  This
module models budget/sampling decisions only.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


ONLINE_JUDGE_RUNTIME_ALLOWED = False
PRODUCTION_SAMPLING_ALLOWED = False


class BudgetDecision(StrEnum):
    ALLOW_DRY_RUN = "allow_dry_run"
    DEGRADE = "degrade"
    STOP = "stop"
    KILL = "kill"


@dataclass(frozen=True)
class OnlineMonitorBudget:
    tenant_id: str
    project_id: str
    endpoint_id: str
    revision_id: str
    daily_token_budget: int
    monthly_token_budget: int
    currency_budget: float
    sampling_cap: float
    degrade_threshold: float
    kill_threshold: float

    def decide(
        self,
        *,
        used_tokens: int,
        used_currency: float,
        requested_sampling: float,
        monthly_used_tokens: int = 0,
    ) -> BudgetDecision:
        if requested_sampling > self.sampling_cap:
            return BudgetDecision.DEGRADE
        daily_token_ratio = used_tokens / max(self.daily_token_budget, 1)
        # Monthly budget pressure participates at the same level as daily:
        # exceeding the monthly budget triggers the same STOP/KILL decisions.
        monthly_token_ratio = monthly_used_tokens / max(self.monthly_token_budget, 1)
        currency_ratio = used_currency / max(self.currency_budget, 0.01)
        pressure = max(daily_token_ratio, monthly_token_ratio, currency_ratio)
        if pressure >= self.kill_threshold:
            return BudgetDecision.KILL
        if pressure >= 1.0:
            return BudgetDecision.STOP
        if pressure >= self.degrade_threshold:
            return BudgetDecision.DEGRADE
        return BudgetDecision.ALLOW_DRY_RUN

    def public(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "endpoint_id": self.endpoint_id,
            "revision_id": self.revision_id,
            "daily_token_budget": self.daily_token_budget,
            "monthly_token_budget": self.monthly_token_budget,
            "currency_budget": self.currency_budget,
            "sampling_cap": self.sampling_cap,
            "online_judge_runtime_allowed": ONLINE_JUDGE_RUNTIME_ALLOWED,
            "production_sampling_allowed": PRODUCTION_SAMPLING_ALLOWED,
        }


assert ONLINE_JUDGE_RUNTIME_ALLOWED is False
assert PRODUCTION_SAMPLING_ALLOWED is False
