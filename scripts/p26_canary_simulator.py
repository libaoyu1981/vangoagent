"""Fixture-only P26 canary/shadow simulator.

No production canary is started and no external send is executed.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from app.gateway.canary import CanaryRecoveryProofService
from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.release.canary import CanaryPlan, InFlightSessionPolicy, TrafficPolicyState
from app.release.shadow_replay import ShadowReplayPlan
from scripts.p25_bootstrap_deployment import build_bootstrap_preview
from scripts.p26_traffic_rollback import build_fixture_policy


def build_canary_simulation() -> dict[str, object]:
    scope = ResourceScope(scope_level=ScopeLevel.AGENT, tenant_id="tenant-1", project_id="project-1", agent_id="agent-1", environment_id="env-1")
    policy = build_fixture_policy()
    plan = CanaryPlan(
        plan_id="canary-fixture",
        scope=scope,
        policy=policy,
        state=TrafficPolicyState.CANARY,
        session_policy=InFlightSessionPolicy.DRAIN,
        stop_thresholds={"error_rate": 0.01, "latency_p95_ms": 1500},
        observation_window="15m",
        memory_overlay="overlay://tenant-1/project-1/env-1/agent-1/canary",
        knowledge_snapshot="knowledge-snapshot-v1",
        side_effect_inventory_ref="inventory://p26-fixture",
        effect_owner="release-owner",
        operation_ref="operation://p26-canary",
        audit_ref="audit://p26-canary",
        fencing_token="fence-p26",
        idempotency_key="idem-p26",
        metadata={"generated_at": datetime.now(UTC).isoformat()},
    )
    shadow = ShadowReplayPlan(
        replay_id="shadow-fixture",
        source_trace_id="trace-1",
        knowledge_snapshot="knowledge-snapshot-v1",
        memory_overlay="overlay://tenant-1/project-1/env-1/agent-1/shadow",
    )
    service = CanaryRecoveryProofService(plan)
    return {
        "bootstrap_policy_id": build_bootstrap_preview()["traffic_policy"]["policy_id"],
        "canary": plan.public(),
        "shadow": service.shadow_preview(shadow),
        "production_canary_allowed": False,
        "external_send_in_shadow_allowed": False,
        "prod_registry_index_changed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run fixture-only P26 canary/shadow simulation.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_canary_simulation(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
