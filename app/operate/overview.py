"""P27 Operate Overview proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.operate.contracts import OperateScope, SourceStamp


@dataclass(frozen=True)
class OperateMetric:
    key: str
    value: float | None
    unit: str
    stamp: SourceStamp

    def public(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "unit": self.unit,
            "state": self.stamp.state.value,
            "source": self.stamp.public(),
            "missing_not_zero": self.value is None,
        }


@dataclass(frozen=True)
class OperateOverview:
    scope: OperateScope
    metrics: tuple[OperateMetric, ...]
    release_summary_state: str

    def __post_init__(self) -> None:
        if self.release_summary_state not in {"available_additive", "unsupported/no_telemetry"}:
            raise ValueError("release_summary_state_must_be_explicit")

    def public(self) -> dict[str, Any]:
        return {
            "scope": self.scope.public(),
            "metrics": [metric.public() for metric in self.metrics],
            "release_summary_state": self.release_summary_state,
            "project page platform totals=0": True,
            "platform_totals_flow_to_project_pages": False,
        }
