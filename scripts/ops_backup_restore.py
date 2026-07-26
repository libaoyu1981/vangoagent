from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ops.backup import backup_status, create_backup, restore_sqlite_backup
from vango_harness.config import load_config


def main() -> int:
    parser = argparse.ArgumentParser(description="P1H-2 backup/restore evidence utility")
    parser.add_argument("--mode", choices=["backup", "restore-dry-run", "status"], default="status")
    parser.add_argument("--backup-file")
    parser.add_argument("--target-file")
    parser.add_argument("--output", default="data/p1h2-backup-restore-report.json")
    args = parser.parse_args()

    cfg = load_config(required=["security.audit_db", "sessions.db"])
    if args.mode == "backup":
        report = create_backup(cfg)
    elif args.mode == "restore-dry-run":
        if not args.backup_file or not args.target_file:
            parser.error("--backup-file and --target-file are required for restore-dry-run")
        report = restore_sqlite_backup(args.backup_file, args.target_file, dry_run=True)
    else:
        report = backup_status(cfg)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.get("ok", True) or args.mode == "status" else 1


if __name__ == "__main__":
    raise SystemExit(main())
