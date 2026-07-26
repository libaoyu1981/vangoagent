"""In-memory P30 GA Action Support Matrix proof repository."""

from __future__ import annotations

from app.enterprise_rollout import GaActionMatrixRow


class InMemoryGaActionMatrixRepository:
    """Stores supported/formally-cut action matrix rows only."""

    def __init__(self) -> None:
        self._rows: dict[str, GaActionMatrixRow] = {}

    def put(self, row: GaActionMatrixRow) -> None:
        self._rows[row.action_code] = row

    def get(self, action_code: str) -> GaActionMatrixRow:
        return self._rows[action_code]

    def list_all(self) -> list[GaActionMatrixRow]:
        return [self._rows[key] for key in sorted(self._rows)]
