"""P25 in-memory Traffic Policy repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.resource_scope import ResourceScope
from app.release.endpoint import VersionedTrafficPolicy


@dataclass
class InMemoryTrafficPolicyRepository:
    policies: dict[tuple[str, str], VersionedTrafficPolicy] = field(default_factory=dict)

    def put(self, policy: VersionedTrafficPolicy) -> None:
        self.policies[(policy.policy_id, policy.policy_version)] = policy

    def get(self, policy_id: str, policy_version: str, *, scope: ResourceScope) -> VersionedTrafficPolicy:
        policy = self.policies[(policy_id, policy_version)]
        scope.assert_same_authority(policy.endpoint.scope)
        return policy
