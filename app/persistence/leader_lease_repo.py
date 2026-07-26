"""P29 in-memory leader/lease/fencing repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.resilience import LeaseRecord


@dataclass
class InMemoryLeaderLeaseRepository:
    leases: dict[str, LeaseRecord] = field(default_factory=dict)

    def acquire(self, lease: LeaseRecord) -> None:
        current = self.leases.get(lease.resource)
        if current and not current.expired and current.fencing_token >= lease.fencing_token:
            raise ValueError("stale_fencing_token_rejected")
        self.leases[lease.resource] = lease

    def get(self, resource: str) -> LeaseRecord:
        return self.leases[resource]

    def verify_fencing(self, resource: str, token: int) -> bool:
        return self.leases[resource].accepts(token)
