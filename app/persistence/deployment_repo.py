"""P25 in-memory Deployment repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.resource_scope import ResourceScope
from app.release.manifest import Deployment


@dataclass
class InMemoryDeploymentRepository:
    deployments: dict[tuple[str, str], Deployment] = field(default_factory=dict)

    def put(self, deployment: Deployment) -> None:
        self.deployments[(deployment.deployment_id, deployment.deployment_version)] = deployment

    def get(self, deployment_id: str, deployment_version: str, *, scope: ResourceScope) -> Deployment:
        deployment = self.deployments[(deployment_id, deployment_version)]
        scope.assert_same_authority(deployment.scope)
        return deployment
