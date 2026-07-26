"""Read-only P24 Online Monitor budget proof helper.

This helper does not call an online judge, does not write monitor samples and
does not enable production sampling.
"""

from __future__ import annotations

import argparse
import json

from app.evaluation.online_monitor import OnlineMonitorBudget


def build_fixture_decision() -> dict[str, object]:
    budget = OnlineMonitorBudget(
        tenant_id="tenant-1",
        project_id="project-1",
        endpoint_id="endpoint-1",
        revision_id="revision-1",
        daily_token_budget=1000,
        monthly_token_budget=10000,
        currency_budget=25.0,
        sampling_cap=0.1,
        degrade_threshold=0.8,
        kill_threshold=1.5,
    )
    return {
        "budget": budget.public(),
        "decision": budget.decide(used_tokens=900, used_currency=10.0, requested_sampling=0.05).value,
        "online_judge_called": False,
        "production_sampling_enabled": False,
        "content_included": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate P24 online monitor fixture budget.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_fixture_decision(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
