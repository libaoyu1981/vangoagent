"""P28 in-memory Retention/Delete dry-run repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.compliance import DeleteDryRunImpact


@dataclass
class InMemoryRetentionDeleteRepository:
    dry_runs: dict[str, DeleteDryRunImpact] = field(default_factory=dict)

    def put_dry_run(self, dry_run_id: str, impact: DeleteDryRunImpact) -> None:
        self.dry_runs[dry_run_id] = impact

    def get_dry_run(self, dry_run_id: str) -> DeleteDryRunImpact:
        return self.dry_runs[dry_run_id]
