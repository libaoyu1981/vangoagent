"""P13 Deployment, Endpoint and Traffic Policy identity contract proof."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class DeploymentRegistryError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class DeploymentRecord:
    deployment_id: str
    tenant_id: str
    project_id: str
    environment_id: str
    agent_id: str
    revision_id: str
    manifest_checksum: str

    def __post_init__(self) -> None:
        if not self.deployment_id or not self.environment_id or not self.revision_id:
            raise DeploymentRegistryError("DEPLOYMENT_IDENTITY_REQUIRED", "Deployment = revision_id + environment_id")


@dataclass(frozen=True, slots=True)
class EndpointRecord:
    endpoint_id: str
    tenant_id: str
    project_id: str
    environment_id: str
    auth_policy_ref: str
    region: str

    def __post_init__(self) -> None:
        if not self.endpoint_id or not self.environment_id:
            raise DeploymentRegistryError("ENDPOINT_IDENTITY_REQUIRED", "Endpoint belongs to environment")


@dataclass(frozen=True, slots=True)
class TrafficPolicyRecord:
    traffic_policy_id: str
    endpoint_id: str
    deployment_weights: tuple[tuple[str, int], ...]
    version: int
    execution_enabled: bool = False

    def __post_init__(self) -> None:
        if self.execution_enabled:
            raise DeploymentRegistryError("TRAFFIC_EXECUTION_FORBIDDEN", "P13 only records Traffic Policy identity; execution is P25")
        total = sum(weight for _, weight in self.deployment_weights)
        if total and total != 100:
            raise DeploymentRegistryError("TRAFFIC_WEIGHT_INVALID", "Traffic Policy weights must sum to 100 in identity proof")

    def public(self) -> dict[str, Any]:
        return {
            "traffic_policy_id": self.traffic_policy_id,
            "endpoint_id": self.endpoint_id,
            "deployment_weights": [list(item) for item in self.deployment_weights],
            "version": self.version,
            "execution_enabled": self.execution_enabled,
        }
