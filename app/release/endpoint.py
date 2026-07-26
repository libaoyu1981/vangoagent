"""P25 Stable Endpoint and Versioned Traffic Policy proof."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.release.manifest import Deployment
from app.release.revision import P25_RELEASE_CONTRACT_VERSION


CONTROL_V2_RELEASE_ENABLED = False
PRODUCTION_ENDPOINT_CUTOVER_ALLOWED = False
P26_CANARY_CONSUMPTION_ALLOWED = False


@dataclass(frozen=True)
class StableEndpoint:
    endpoint_id: str
    endpoint_version: str
    scope: ResourceScope
    environment_id: str
    authentication: str
    region: str
    rate_quota: Mapping[str, int]
    schema_contract: str
    sdk_contract: str
    contract_version: str = P25_RELEASE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not self.environment_id:
            raise ValueError("endpoint_environment_required")
        if not self.schema_contract or not self.sdk_contract:
            raise ValueError("endpoint_schema_sdk_contract_required")

    def public(self) -> dict[str, Any]:
        return {
            "endpoint_id": self.endpoint_id,
            "endpoint_version": self.endpoint_version,
            "scope": self.scope.normalized(),
            "environment_id": self.environment_id,
            "authentication": self.authentication,
            "region": self.region,
            "rate_quota": dict(self.rate_quota),
            "schema_contract": self.schema_contract,
            "sdk_contract": self.sdk_contract,
            "bound_to_single_revision": False,
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class TrafficTarget:
    deployment: Deployment
    weight: int

    def public(self) -> dict[str, Any]:
        return {
            "deployment_id": self.deployment.deployment_id,
            "deployment_version": self.deployment.deployment_version,
            "revision_id": self.deployment.manifest.revision.revision_id,
            "weight": self.weight,
        }


@dataclass(frozen=True)
class VersionedTrafficPolicy:
    policy_id: str
    policy_version: str
    endpoint: StableEndpoint
    targets: tuple[TrafficTarget, ...]
    rollback_target_policy_id: str
    fencing_token: str
    if_match: str
    idempotency_key: str
    operation_ref: str
    effect_ref: str
    audit_ref: str
    created_at: datetime
    contract_version: str = P25_RELEASE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not self.targets:
            raise ValueError("traffic_policy_requires_deployments_with_weights")
        if sum(target.weight for target in self.targets) != 100:
            raise ValueError("traffic_policy_weights_must_sum_to_100")
        for target in self.targets:
            self.endpoint.scope.assert_same_authority(target.deployment.scope)
        if not all((self.fencing_token, self.if_match, self.idempotency_key, self.operation_ref, self.effect_ref, self.audit_ref)):
            raise ValueError("traffic_policy_requires_fencing_if_match_idempotency_operation_effect_audit")

    def public(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "endpoint": self.endpoint.public(),
            "targets": [target.public() for target in self.targets],
            "rollback_target_policy_id": self.rollback_target_policy_id,
            "fencing_token": self.fencing_token,
            "if_match": self.if_match,
            "idempotency_key": self.idempotency_key,
            "operation_ref": self.operation_ref,
            "effect_ref": self.effect_ref,
            "audit_ref": self.audit_ref,
            "created_at": (self.created_at if self.created_at.tzinfo else self.created_at.replace(tzinfo=UTC)).isoformat(),
            "control_v2_release_enabled": CONTROL_V2_RELEASE_ENABLED,
            "production_endpoint_cutover_allowed": PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
            "p26_canary_consumption_allowed": P26_CANARY_CONSUMPTION_ALLOWED,
            "does_not_undo_external_effects": True,
            "contract_version": self.contract_version,
        }


assert CONTROL_V2_RELEASE_ENABLED is False
assert PRODUCTION_ENDPOINT_CUTOVER_ALLOWED is False
assert P26_CANARY_CONSUMPTION_ALLOWED is False
