"""P25 Deployment and manifest contract proof."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.release.revision import ImmutableRevision, P25_RELEASE_CONTRACT_VERSION


@dataclass(frozen=True)
class EnvironmentBinding:
    environment_id: str
    secret_refs: Mapping[str, str]
    provider_endpoints: Mapping[str, str]
    network_grants: tuple[str, ...]
    knowledge_snapshot: str
    memory_namespace: str
    dependency_versions: Mapping[str, str]

    def validate_complete(self) -> None:
        if not self.secret_refs:
            raise ValueError("SecretRef_missing_fail_close")
        if not self.provider_endpoints:
            raise ValueError("provider_endpoint_missing_fail_close")
        if not self.network_grants:
            raise ValueError("network_grant_missing_fail_close")

    def public(self) -> dict[str, Any]:
        return {
            "environment_id": self.environment_id,
            "secret_refs": dict(sorted(self.secret_refs.items())),
            "provider_endpoints": dict(sorted(self.provider_endpoints.items())),
            "network_grants": list(self.network_grants),
            "knowledge_snapshot": self.knowledge_snapshot,
            "memory_namespace": self.memory_namespace,
            "dependency_versions": dict(sorted(self.dependency_versions.items())),
        }


@dataclass(frozen=True)
class DeploymentManifest:
    manifest_id: str
    revision: ImmutableRevision
    binding: EnvironmentBinding
    generated_at: datetime
    contract_version: str = P25_RELEASE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        self.binding.validate_complete()

    @property
    def checksum(self) -> str:
        payload = {
            "manifest_id": self.manifest_id,
            "revision_checksum": self.revision.checksum,
            "binding": self.binding.public(),
            "contract_version": self.contract_version,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {
            "manifest_id": self.manifest_id,
            "revision_ref": {
                "revision_id": self.revision.revision_id,
                "revision_version": self.revision.revision_version,
                "checksum": self.revision.checksum,
            },
            "binding": self.binding.public(),
            "checksum": self.checksum,
            "generated_at": (self.generated_at if self.generated_at.tzinfo else self.generated_at.replace(tzinfo=UTC)).isoformat(),
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class Deployment:
    deployment_id: str
    deployment_version: str
    scope: ResourceScope
    manifest: DeploymentManifest
    status: str
    created_at: datetime
    bootstrap: bool = False
    contract_version: str = P25_RELEASE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        self.scope.assert_same_authority(self.manifest.revision.scope)

    def public(self) -> dict[str, Any]:
        return {
            "deployment_id": self.deployment_id,
            "deployment_version": self.deployment_version,
            "scope": self.scope.normalized(),
            "revision_id": self.manifest.revision.revision_id,
            "manifest_checksum": self.manifest.checksum,
            "status": self.status,
            "created_at": (self.created_at if self.created_at.tzinfo else self.created_at.replace(tzinfo=UTC)).isoformat(),
            "bootstrap": self.bootstrap,
            "contract_version": self.contract_version,
        }
