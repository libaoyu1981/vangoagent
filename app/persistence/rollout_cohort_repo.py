"""In-memory P30 rollout cohort proof repository."""

from __future__ import annotations

from app.enterprise_rollout import CohortLayer


class InMemoryRolloutCohortRepository:
    """Stores cohort sequence proof rows without enabling a cohort flag."""

    def __init__(self) -> None:
        self._items: dict[str, CohortLayer] = {}

    def put(self, layer: CohortLayer) -> None:
        if layer.enabled:
            raise ValueError("p30_r0_must_not_enable_cohort")
        self._items[layer.layer] = layer

    def get(self, layer: str) -> CohortLayer:
        return self._items[layer]

    def list_all(self) -> list[CohortLayer]:
        return [self._items[key] for key in sorted(self._items)]
