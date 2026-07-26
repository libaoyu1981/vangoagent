"""P30 90-day timer proof.

This helper intentionally does not start a timer. It only emits the guard
conditions for the 90 consecutive days rule:
timer_started=false and ga_timer_start_allowed=false.
"""

from __future__ import annotations

import json

from app.enterprise_rollout import LegacyTrafficObservationRule


def build_ga_timer_proof() -> dict[str, object]:
    rule = LegacyTrafficObservationRule(
        timezone="Asia/Shanghai",
        start_point="not started; GA cohort coverage not signed",
        planned_exception="signed planned exception list required",
        reset="unapproved legacy exclusive traffic, rollback, observation gap or owner/query change resets",
        telemetry_integrity_failure="reset and owner re-signoff required",
    )
    return rule.public()


if __name__ == "__main__":
    print(json.dumps(build_ga_timer_proof(), ensure_ascii=False, indent=2, sort_keys=True))
