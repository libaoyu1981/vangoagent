"""P27 Platform/Tenant Operate contract proof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


PLATFORM_ROUTE_ALLOWED = False
CROSS_TENANT_OPERATE_ALLOWED = False
COST_QUOTA_AUTHORITATIVE = False
R3_R4_PLATFORM_ACTIONS_ALLOWED = False
PROJECT_PAGE_PLATFORM_TOTALS_ALLOWED = False


class OperateScopeLevel(StrEnum):
    PLATFORM = "platform"
    TENANT = "tenant"


class DataState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    STALE = "stale"
    NO_TELEMETRY = "no_telemetry"
    UNSUPPORTED = "unsupported"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class OperateScope:
    scope_level: OperateScopeLevel
    tenant_id: str | None
    project_ids: tuple[str, ...]
    capability: str
    data_classification: str

    def __post_init__(self) -> None:
        if self.scope_level == OperateScopeLevel.PLATFORM and self.capability != "platform.operate.read":
            raise ValueError("platform_operate_requires_platform_capability")
        if self.scope_level == OperateScopeLevel.TENANT and not self.tenant_id:
            raise ValueError("tenant_operate_requires_tenant_id")
        if self.scope_level == OperateScopeLevel.TENANT and len({self.tenant_id}) > 1:
            raise ValueError("tenant_operate_cannot_cross_tenant_boundary")
        if self.scope_level == OperateScopeLevel.TENANT and self.capability.startswith("platform."):
            raise ValueError("tenant_operate_must_not_use_platform_capability")

    def public(self) -> dict[str, Any]:
        return {
            "scope_level": self.scope_level.value,
            "tenant_id": self.tenant_id,
            "project_ids": list(self.project_ids),
            "capability": self.capability,
            "data_classification": self.data_classification,
            "platform_route_allowed": PLATFORM_ROUTE_ALLOWED,
            "cross_tenant_operate_allowed": CROSS_TENANT_OPERATE_ALLOWED,
            "project_page_platform_totals_allowed": PROJECT_PAGE_PLATFORM_TOTALS_ALLOWED,
        }


@dataclass(frozen=True)
class SourceStamp:
    window: str
    as_of: str
    coverage: float
    watermark: str
    source: str
    state: DataState

    def __post_init__(self) -> None:
        if self.state in {DataState.PARTIAL, DataState.STALE, DataState.NO_TELEMETRY, DataState.UNSUPPORTED, DataState.FORBIDDEN} and self.coverage == 0:
            # Explicit non-OK states are allowed, but they must remain explicit.
            return
        if not 0 <= self.coverage <= 1:
            raise ValueError("coverage_must_be_between_0_and_1")

    @property
    def treated_as_zero_or_green(self) -> bool:
        return False

    def public(self) -> dict[str, Any]:
        return {
            "window": self.window,
            "as_of": self.as_of,
            "coverage": self.coverage,
            "watermark": self.watermark,
            "source": self.source,
            "state": self.state.value,
            "treated_as_zero_or_green": self.treated_as_zero_or_green,
        }


assert PLATFORM_ROUTE_ALLOWED is False
assert CROSS_TENANT_OPERATE_ALLOWED is False
assert COST_QUOTA_AUTHORITATIVE is False
assert R3_R4_PLATFORM_ACTIONS_ALLOWED is False
assert PROJECT_PAGE_PLATFORM_TOTALS_ALLOWED is False
