"""P30 legacy traffic observability proof.

Only metadata fields are modeled: subject/client/version/tenant/project,
dashboard/query/owner and traffic class. No sensitive body is captured.
"""

from __future__ import annotations

import json

from app.enterprise_rollout import LegacyTrafficRecord


def build_legacy_traffic_report() -> dict[str, object]:
    records = (
        LegacyTrafficRecord(
            traffic_class="legacy redirect",
            subject="subject-redacted",
            client="web",
            version="v2-proof",
            tenant="tenant-redacted",
            project="project-redacted",
            dashboard_query_owner="SRE: legacy exclusive traffic dashboard/query/owner",
            synthetic_redirect_probe=True,
        ),
        LegacyTrafficRecord(
            traffic_class="compatibility adapter",
            subject="subject-redacted",
            client="sdk",
            version="v1-adapter",
            tenant="tenant-redacted",
            project="project-redacted",
            dashboard_query_owner="Backend: compatibility adapter dashboard/query/owner",
        ),
    )
    return {
        "legacy traffic classes": [item.public() for item in records],
        "legacy API exclusive traffic": "classification only; 90-day timer not started",
        "subject/client/version/tenant/project": "metadata-only; no sensitive body",
        "dashboard/query/owner": "required before timer start",
        "telemetry integrity failure": "reset",
    }


if __name__ == "__main__":
    print(json.dumps(build_legacy_traffic_report(), ensure_ascii=False, indent=2, sort_keys=True))
