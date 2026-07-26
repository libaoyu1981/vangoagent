from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.persistence.pg_migrations import apply_p1_close_pg_migration, p1_close_pg_migration_report, report_json
from vango_harness.config import load_config


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify or apply P1-Close PostgreSQL migrations.")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--apply", action="store_true", help="Apply to configured persistence.pg_dsn.")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    cfg = load_config(args.config)
    dsn = ((cfg.get("persistence") or {}).get("pg_dsn") or "").strip()
    report = apply_p1_close_pg_migration(dsn) if args.apply else p1_close_pg_migration_report(dsn_present=bool(dsn))
    text = report_json(report)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report.get("dry_run_verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
