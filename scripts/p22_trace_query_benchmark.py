"""P22 local synthetic trace query benchmark.

Read-only helper: builds synthetic public span DTOs, exercises segmented loading
and prints a small JSON summary. It does not connect to production systems.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta

from app.observability.telemetry_schema import SpanKind
from app.observability.trace_query import (
    TraceRelation,
    TraceRelationKind,
    TraceSegmentKind,
    TraceSegmentRequest,
    SpanDto,
    build_trace_dag,
    segment_trace,
)


def _spans(count: int) -> list[SpanDto]:
    base = datetime(2026, 7, 12, tzinfo=UTC)
    return [
        SpanDto(
            span_id=f"span-{index:04d}",
            trace_id="trace-benchmark",
            span_kind=SpanKind.MODEL if index % 2 else SpanKind.TOOL,
            name=f"public-span-{index}",
            started_at=base + timedelta(milliseconds=index),
            ended_at=base + timedelta(milliseconds=index + 1),
            status="ok",
            public_summary="redacted public summary",
            parent_span_id=f"span-{index - 1:04d}" if index else None,
        )
        for index in range(count)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run P22 synthetic trace query segmentation proof.")
    parser.add_argument("--spans", type=int, default=1000)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()

    spans = _spans(args.spans)
    dag = build_trace_dag(
        ["trace-benchmark", "trace-retry"],
        [TraceRelation("trace-benchmark", "trace-retry", TraceRelationKind.RETRY)],
    )
    page = segment_trace(
        spans=spans,
        dag_nodes=dag,
        request=TraceSegmentRequest(
            trace_id="trace-benchmark",
            segment=TraceSegmentKind.SPAN_PAGE,
            limit=args.limit,
        ),
    )
    print(
        json.dumps(
            {
                "span_count": args.spans,
                "returned": len(page.items),
                "has_more": page.has_more,
                "content_included": page.content_included,
                "segment": page.segment.value,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
