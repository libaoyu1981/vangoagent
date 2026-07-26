"""P25 VersionSelector and Session stickiness proof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.gateway.resource_scope import ScopeContractError, VersionSelector
from app.release.endpoint import StableEndpoint, VersionedTrafficPolicy


class DrainPolicy(StrEnum):
    DRAIN = "drain"
    OLD_VERSION_COMPLETE = "old-version-complete"
    AUDITED_TERMINATE = "audited terminate"


def validate_release_selector(
    *,
    selector: VersionSelector,
    endpoint: StableEndpoint,
    policy: VersionedTrafficPolicy,
) -> None:
    deployment_ids = {target.deployment.deployment_id for target in policy.targets}
    revision_ids = {target.deployment.manifest.revision.revision_id for target in policy.targets}
    if selector.endpoint_id and selector.endpoint_id != endpoint.endpoint_id:
        raise ScopeContractError("VERSION_SELECTOR_CONFLICT", "endpoint selector mismatch", status_code=409)
    if selector.traffic_policy_id and selector.traffic_policy_id != policy.policy_id:
        raise ScopeContractError("VERSION_SELECTOR_CONFLICT", "traffic policy selector mismatch", status_code=409)
    if selector.deployment_id and selector.deployment_id not in deployment_ids:
        raise ScopeContractError("VERSION_SELECTOR_CONFLICT", "deployment selector mismatch", status_code=409)
    if selector.revision_id and selector.revision_id not in revision_ids:
        raise ScopeContractError("VERSION_SELECTOR_CONFLICT", "revision selector mismatch", status_code=409)


@dataclass(frozen=True)
class SessionPin:
    session_id: str
    endpoint_id: str
    deployment_id: str
    revision_id: str
    traffic_policy_id: str
    drain_policy: DrainPolicy

    def assert_not_switched(self, *, deployment_id: str, revision_id: str) -> None:
        if self.deployment_id != deployment_id or self.revision_id != revision_id:
            raise ValueError("in_flight_session_must_not_switch_revision_or_deployment")

    def public(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "endpoint_id": self.endpoint_id,
            "deployment_id": self.deployment_id,
            "revision_id": self.revision_id,
            "traffic_policy_id": self.traffic_policy_id,
            "drain_policy": self.drain_policy.value,
        }


def pin_session(*, session_id: str, policy: VersionedTrafficPolicy, drain_policy: DrainPolicy = DrainPolicy.DRAIN) -> SessionPin:
    selected = policy.targets[0]
    return SessionPin(
        session_id=session_id,
        endpoint_id=policy.endpoint.endpoint_id,
        deployment_id=selected.deployment.deployment_id,
        revision_id=selected.deployment.manifest.revision.revision_id,
        traffic_policy_id=policy.policy_id,
        drain_policy=drain_policy,
    )
