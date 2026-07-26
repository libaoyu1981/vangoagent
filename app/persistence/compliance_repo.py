"""P28 in-memory Compliance repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.compliance import CompliancePosture, PolicyRecord


@dataclass
class InMemoryComplianceRepository:
    postures: dict[str, CompliancePosture] = field(default_factory=dict)
    policies: dict[str, PolicyRecord] = field(default_factory=dict)

    def put_posture(self, control: str, posture: CompliancePosture) -> None:
        self.postures[control] = posture

    def get_posture(self, control: str) -> CompliancePosture:
        return self.postures[control]

    def put_policy(self, policy: PolicyRecord) -> None:
        self.policies[f"{policy.policy_id}:{policy.version}"] = policy

    def get_policy(self, policy_id: str, version: str) -> PolicyRecord:
        return self.policies[f"{policy_id}:{version}"]
