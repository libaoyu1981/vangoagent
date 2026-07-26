"""P27 Cost/Quota/showback proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.operate.contracts import COST_QUOTA_AUTHORITATIVE, OperateScope, SourceStamp


@dataclass(frozen=True)
class ShowbackRecord:
    scope: OperateScope
    tenant_id: str
    project_id: str
    agent_id: str
    revision_id: str
    endpoint_id: str
    model: str
    price_catalog: str
    price_version: str
    currency: str
    exchange_date: str
    budget: float
    forecast: float | None
    anomaly: str
    concurrency: int
    rate_quota: str
    stamp: SourceStamp

    def public(self) -> dict[str, Any]:
        return {
            "scope": self.scope.public(),
            "tenant": self.tenant_id,
            "project": self.project_id,
            "agent": self.agent_id,
            "revision": self.revision_id,
            "endpoint": self.endpoint_id,
            "model": self.model,
            "price_catalog": self.price_catalog,
            "price version": self.price_version,
            "currency": self.currency,
            "exchange date": self.exchange_date,
            "budget": self.budget,
            "forecast": self.forecast,
            "anomaly": self.anomaly,
            "concurrency": self.concurrency,
            "rate_quota": self.rate_quota,
            "source": self.stamp.public(),
            "non-authoritative": not COST_QUOTA_AUTHORITATIVE,
            "cost_quota_authoritative": COST_QUOTA_AUTHORITATIVE,
            "missing_attribution_is_partial": self.forecast is None,
        }


@dataclass(frozen=True)
class DrilldownLink:
    from_kind: str
    to_kind: str
    target_ref: str
    membership_authorization_required: bool = True

    def __post_init__(self) -> None:
        allowed = {("fleet", "project"), ("project", "agent"), ("agent", "trace")}
        if (self.from_kind, self.to_kind) not in allowed:
            raise ValueError("unsupported_drilldown_path")

    def public(self) -> dict[str, Any]:
        return {
            "path": f"{self.from_kind} -> {self.to_kind}",
            "target_ref": self.target_ref,
            "second membership authorization": self.membership_authorization_required,
            "fleet -> project -> agent -> trace": True,
        }
