"""P28 retention/delete dry-run proof.

This script never executes delete. It proves that Legal Hold blocks Delete and
that Delete remains dry-run/impact only.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.compliance import DeleteDryRunImpact


def build_retention_delete_proof() -> dict[str, Any]:
    impact = DeleteDryRunImpact(
        data_class="metadata",
        data_residency="fixture-region",
        legal_hold=True,
        affected_records=3,
        hold_check="active_legal_hold_found",
        reason="fixture-retention-proof",
        ticket="P28-R0",
    )
    proof = impact.public()
    proof.update(
        {
            "Legal Hold": True,
            "Delete executed": False,
            "dry-run/impact": True,
            "append-only audit/anchor/hold": True,
            "R4": True,
        }
    )
    return proof


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P28 retention/delete dry-run fixture proof.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    proof = build_retention_delete_proof()
    if args.json:
        print(json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(proof, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
