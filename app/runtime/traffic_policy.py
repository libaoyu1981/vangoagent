"""P25 local Traffic Policy selection proof.

This is not production traffic execution.  It provides deterministic fixture
selection and rollback target modeling while keeping control_v2_release,
production cutover and P26 canary consumption closed.
"""

from __future__ import annotations

import hashlib

from app.release.endpoint import (
    CONTROL_V2_RELEASE_ENABLED,
    P26_CANARY_CONSUMPTION_ALLOWED,
    PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
    TrafficTarget,
    VersionedTrafficPolicy,
)


def select_target(policy: VersionedTrafficPolicy, *, session_key: str) -> TrafficTarget:
    bucket = int(hashlib.sha256(session_key.encode("utf-8")).hexdigest()[:8], 16) % 100
    cumulative = 0
    for target in policy.targets:
        cumulative += target.weight
        if bucket < cumulative:
            return target
    return policy.targets[-1]


def rollback_target(policy: VersionedTrafficPolicy) -> dict[str, object]:
    return {
        "rollback_target_policy_id": policy.rollback_target_policy_id,
        "does_not_undo_external_effects": True,
        "control_v2_release_enabled": CONTROL_V2_RELEASE_ENABLED,
        "production_endpoint_cutover_allowed": PRODUCTION_ENDPOINT_CUTOVER_ALLOWED,
        "p26_canary_consumption_allowed": P26_CANARY_CONSUMPTION_ALLOWED,
    }


assert CONTROL_V2_RELEASE_ENABLED is False
assert PRODUCTION_ENDPOINT_CUTOVER_ALLOWED is False
assert P26_CANARY_CONSUMPTION_ALLOWED is False
