"""P25 Release/Traffic service proof.

No FastAPI route is registered here.  This module only exposes local proof
helpers and keeps ``control_v2_release`` default off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.gateway.resource_scope import VersionSelector
from app.release.endpoint import (
    CONTROL_V2_RELEASE_ENABLED,
    P26_CANARY_CONSUMPTION_ALLOWED,
    PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
    VersionedTrafficPolicy,
)
from app.release.selector import SessionPin, validate_release_selector
from app.runtime.traffic_policy import rollback_target, select_target


@dataclass(frozen=True)
class ReleaseProofService:
    policy: VersionedTrafficPolicy

    def validate_selector(self, selector: VersionSelector) -> None:
        validate_release_selector(selector=selector, endpoint=self.policy.endpoint, policy=self.policy)

    def preview_select(self, *, session_key: str) -> dict[str, Any]:
        target = select_target(self.policy, session_key=session_key)
        return {
            "target": target.public(),
            "control_v2_release_enabled": CONTROL_V2_RELEASE_ENABLED,
            "production_endpoint_cutover_allowed": PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
            "p26_canary_consumption_allowed": P26_CANARY_CONSUMPTION_ALLOWED,
        }

    def rollback_preview(self) -> dict[str, object]:
        return rollback_target(self.policy)

    def session_pin_public(self, pin: SessionPin) -> dict[str, Any]:
        pin.assert_not_switched(deployment_id=pin.deployment_id, revision_id=pin.revision_id)
        return pin.public()


assert CONTROL_V2_RELEASE_ENABLED is False
assert PRODUCTION_ENDPOINT_CUTOVER_ALLOWED is False
assert P26_CANARY_CONSUMPTION_ALLOWED is False
