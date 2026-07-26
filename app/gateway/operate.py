"""P27 Operate/Fleet/Cost service proof.

No FastAPI route is registered here. Platform route enablement remains closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.operate.contracts import (
    COST_QUOTA_AUTHORITATIVE,
    CROSS_TENANT_OPERATE_ALLOWED,
    PLATFORM_ROUTE_ALLOWED,
    R3_R4_PLATFORM_ACTIONS_ALLOWED,
)
from app.operate.fleet import FleetInventory
from app.operate.overview import OperateOverview
from app.operate.showback import DrilldownLink, ShowbackRecord


@dataclass(frozen=True)
class OperateProofService:
    overview: OperateOverview
    fleet: FleetInventory
    showback: tuple[ShowbackRecord, ...]

    def overview_public(self) -> dict[str, Any]:
        payload = self.overview.public()
        payload.update(
            {
                "platform_route_allowed": PLATFORM_ROUTE_ALLOWED,
                "cross_tenant_operate_allowed": CROSS_TENANT_OPERATE_ALLOWED,
                "r3_r4_platform_actions_allowed": R3_R4_PLATFORM_ACTIONS_ALLOWED,
            }
        )
        return payload

    def fleet_public(self) -> dict[str, Any]:
        return self.fleet.public()

    def showback_public(self) -> dict[str, Any]:
        return {
            "items": [item.public() for item in self.showback],
            "cost_quota_authoritative": COST_QUOTA_AUTHORITATIVE,
            "non-authoritative": not COST_QUOTA_AUTHORITATIVE,
        }

    def drilldown_public(self) -> dict[str, Any]:
        links = (
            DrilldownLink("fleet", "project", "project://project-1"),
            DrilldownLink("project", "agent", "agent://agent-1"),
            DrilldownLink("agent", "trace", "trace://trace-1"),
        )
        return {"links": [link.public() for link in links]}


assert PLATFORM_ROUTE_ALLOWED is False
assert CROSS_TENANT_OPERATE_ALLOWED is False
assert COST_QUOTA_AUTHORITATIVE is False
assert R3_R4_PLATFORM_ACTIONS_ALLOWED is False
