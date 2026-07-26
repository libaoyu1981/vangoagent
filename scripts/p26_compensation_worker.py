"""Fixture-only P26 compensation/recovery proof.

No compensation worker is started and no manual action is executed.
"""

from __future__ import annotations

import argparse
import json

from app.release.effect_recovery import EffectDisposition, EffectJournalEntry, RecoveryVerification


def build_compensation_preview() -> dict[str, object]:
    pending = EffectJournalEntry(
        effect_id="effect-1",
        effect_owner="release-owner",
        remote_effect_id="remote-1",
        idempotency_key="idem-effect-1",
        side_effect_class="external_message",
        reversible_until="2026-07-13T00:00:00Z",
        compensation_handler="handler://fixture-compensate",
        manual_runbook=None,
        irreversible_reason=None,
        ticket="REL-26",
        verification_state="verification=pending",
        disposition=EffectDisposition.COMPENSATION_PENDING,
    )
    manual = EffectJournalEntry(
        effect_id="effect-2",
        effect_owner="release-owner",
        remote_effect_id="remote-2",
        idempotency_key="idem-effect-2",
        side_effect_class="manual_provider_change",
        reversible_until=None,
        compensation_handler=None,
        manual_runbook="runbook://manual-provider-rollback",
        irreversible_reason=None,
        ticket="REL-26",
        verification_state="verification=pending",
        disposition=EffectDisposition.MANUAL_ACTION_REQUIRED,
    )
    verification = RecoveryVerification(
        verification_id="verification-1",
        alert_ref="alert://p26",
        trace_ref="trace://p26",
        eval_ref="eval://p26",
        release_ref="release://p26",
        audit_ref="audit://p26",
        evidence_ref="evidence://p26",
        runbook_ref="runbook://p26-recovery",
        verification_state="verification=pending",
    )
    return {
        "effects": [pending.public(), manual.public()],
        "recovery": verification.public((pending, manual)),
        "worker_started": False,
        "manual_action_executed": False,
        "irreversible_action_general_approval": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build fixture-only P26 compensation/recovery preview.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.parse_args()
    print(json.dumps(build_compensation_preview(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
