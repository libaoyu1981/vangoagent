"""P22 local legacy trace mapping reconciliation helper.

The script is read-only. It accepts optional JSON records on stdin and returns
the reconciliation status. It does not write ID maps or modify legacy data.
"""

from __future__ import annotations

import json
import sys

from app.persistence.trace_query_repo import LegacyTraceEventRecord, reconcile_legacy_trace_mapping


def _default_records() -> list[dict[str, object]]:
    return [
        {
            "event_id": "event-1",
            "thread_id": "thread-1",
            "run_id": "run-1",
            "trace_id": "trace-1",
            "tenant_id": "tenant-1",
            "project_id": "project-1",
        }
    ]


def main() -> int:
    text = sys.stdin.read().strip()
    raw_records = json.loads(text) if text else _default_records()
    records = [LegacyTraceEventRecord(**item) for item in raw_records]
    result = reconcile_legacy_trace_mapping(records)
    print(json.dumps(result.public(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
