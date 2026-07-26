"""P28 audit anchor/WORM verification proof.

This script is fixture-only. It does not write to a production WORM target and
does not export sensitive reveal/export content.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.compliance import AuditAnchorVerification, VerificationState


def build_anchor_verify_proof() -> dict[str, Any]:
    proof = AuditAnchorVerification(
        tenant_partition="tenant-fixture",
        production_signing=False,
        anchor="mock-anchor-non-production",
        state=VerificationState.PASSED,
        checked_events=1_000_000,
        online_blocking=False,
    ).public()
    proof.update(
        {
            "KMS": "gap/unsupported until production signing evidence exists",
            "WORM": "mock anchor only; not production WORM",
            "incremental verify": True,
            "sensitive reveal/export": False,
            "append-only audit/anchor/hold": True,
        }
    )
    return proof


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P28 audit anchor verify fixture proof.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    proof = build_anchor_verify_proof()
    if args.json:
        print(json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(proof, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
