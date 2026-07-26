"""Read-only P23 dry-run notification/DLQ helper.

This helper never sends real notification.  It demonstrates that notification
failure preserves Alert state and enters DLQ instead of being swallowed.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.observability.alert_rules import AlertState
from app.observability.incident_store import AlertRecord
from app.observability.notification_worker import DryRunNotificationWorker


def build_probe_result(*, simulate_failure: bool) -> dict[str, object]:
    scope = ResourceScope(scope_level=ScopeLevel.PROJECT, tenant_id="tenant-1", project_id="project-1")
    now = datetime.now(UTC)
    alert = AlertRecord(
        alert_id="alert-1",
        rule_id="rule-error-rate",
        rule_version="v1",
        state=AlertState.DRY_RUN,
        dedup_grouping_key="dedup-key",
        scope=scope,
        first_seen=now,
        last_seen=now,
        coverage=1.0,
        source_errors=(),
        reason="fixture",
    )
    worker = DryRunNotificationWorker()
    attempt = worker.dispatch(alert, route_id="dry-run-route", owner="sre", simulate_failure=simulate_failure)
    return {
        "attempt": attempt.public(),
        "dlq_count": len(worker.dlq),
        "real_notification_sent": False,
        "content_included": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe P23 dry-run notification and DLQ behavior.")
    parser.add_argument("--simulate-failure", action="store_true", help="force a DLQ entry")
    args = parser.parse_args()
    print(json.dumps(build_probe_result(simulate_failure=args.simulate_failure), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
