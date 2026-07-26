"""P27 in-memory Operate read model repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.operate.overview import OperateOverview


@dataclass
class InMemoryOperateReadModelRepository:
    overviews: dict[str, OperateOverview] = field(default_factory=dict)

    def put(self, key: str, overview: OperateOverview) -> None:
        self.overviews[key] = overview

    def get(self, key: str) -> OperateOverview:
        return self.overviews[key]
