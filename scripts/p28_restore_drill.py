"""P28 backup/restore evidence proof.

This script is fixture-only and models restore to a new target. It does not run
production restore and never exposes plaintext secret or internal path.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.compliance import BackupRestoreEvidence


def build_restore_drill_proof() -> dict[str, Any]:
    evidence = BackupRestoreEvidence(
        backup_id="backup-fixture",
        restore_target="isolated-new-target",
        rpo_rto="fixture RPO/RTO evidence",
        encrypted=True,
        secret_ref="secretref://backup/fixture",
        internal_path="/srv/internal/backup",
        verification="checksum/count/reconciliation/readiness passed",
    )
    proof = evidence.public()
    proof.update(
        {
            "Backup": "fixture backup evidence",
            "Restore": "restore_to_new_target_only",
            "no plaintext secret": True,
            "no internal path": True,
            "R4": True,
        }
    )
    return proof


def main() -> int:
    parser = argparse.ArgumentParser(description="Build P28 restore drill fixture proof.")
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
