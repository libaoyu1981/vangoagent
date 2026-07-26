"""P29 full control-plane restore drill proof.

This is fixture-only and restores to an isolated new target. It does not execute
production restore or in-place restore.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.resilience import RestorePlan


def build_restore_drill_proof() -> dict[str, Any]:
    # scope reconciliation and Effect Journal verification are required before cutover.
    restore = RestorePlan(
        restore_id="restore-fixture",
        restore_order=(
            "Registry",
            "Approval",
            "Operation/Outbox/Effect",
            "Audit/Anchor",
            "Usage/Telemetry",
            "Content Ref",
            "Memory/Knowledge binding",
            "configuration",
            "credential reference",
        ),
        isolated_new_target="isolated-new-target",
        scope_reconciliation="required",
        audit_chain="verify before cutover",
        effect_journal="reconcile before cutover",
        secret_ref="secretref://restore/fixture",
        data_residency="fixture-region",
        kms="KMS recovery runbook required",
        worm="WORM anchor recovery runbook required",
        anchor="anchor gap check required",
    ).public()
    restore.update(
        {
            "backup/restore": "fixture-only",
            "restore to isolated new target": True,
            "scope reconciliation": "required",
            "Effect Journal": "reconcile before cutover",
            "production_restore_allowed": False,
            "restore_in_place_allowed": False,
            "no tenant/PII/secrets/internal paths": True,
        }
    )
    return restore


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P29 restore drill fixture proof.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    proof = build_restore_drill_proof()
    if args.json:
        print(json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(proof, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
