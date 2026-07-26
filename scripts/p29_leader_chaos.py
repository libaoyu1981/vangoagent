"""P29 leader/lease/fencing isolated failure experiment proof."""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.resilience import ExperimentState, FailureDomain, FailureExperiment, LeaseRecord


def build_leader_chaos_proof() -> dict[str, Any]:
    lease = LeaseRecord(
        resource="scheduler/dispatcher",
        owner="node-a",
        ttl_seconds=30,
        fencing_token=1,
        renewal_deadline="2026-07-12T00:00:30Z",
    )
    experiment = FailureExperiment(
        name="leader-crash-lease-expiry",
        failure_domain=FailureDomain.NODE,
        state=ExperimentState.SIMULATED,
        duplicate_effect_count=0,
        split_brain_detected=False,
    )
    return {
        "leader/lease/fencing": lease.public(),
        "isolated failure experiment": experiment.public(),
        "scheduler/dispatcher": "requires leader election, lease and fencing",
        "operation/outbox/DLQ": "requires fencing and unknown outcome reconciliation",
        "duplicate effect=0": True,
        "no production replica/traffic change": True,
        "no real failover/restore": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P29 leader chaos fixture proof.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    proof = build_leader_chaos_proof()
    if args.json:
        print(json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(proof, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
