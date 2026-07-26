"""P29 Endpoint failover plan proof.

This is a fixture-only plan. It does not execute production failover, failback,
DNS changes, TLS changes, traffic policy changes or endpoint switch.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.resilience import EndpointFailoverPlan, ExperimentState


def build_failover_proof() -> dict[str, Any]:
    # Versioned Traffic Policy is intentionally plan-only in P29-R0.
    plan = EndpointFailoverPlan(
        endpoint_id="endpoint-fixture",
        versioned_traffic_policy="traffic-policy-fixture",
        dns="DNS/certificate evidence required before production",
        tls="TLS SecretRef/certificate rotation evidence required",
        session_stickiness="stickiness preserved in plan",
        in_flight_drain_terminate="in-flight drain/terminate policy required",
        emergency_stop="manual emergency stop only",
        state=ExperimentState.PLANNED,
    ).public()
    plan.update(
        {
            "failover": "plan_only",
            "failback": "plan_only",
            "Versioned Traffic Policy": "plan_only",
            "no production replica/traffic change": True,
            "no real failover/restore": True,
            "production_failover_allowed": False,
            "not Enterprise-ready": True,
        }
    )
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P29 endpoint failover fixture proof.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    proof = build_failover_proof()
    if args.json:
        print(json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(proof, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
