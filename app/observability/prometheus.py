from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from .evidence import event_family
from .usage_ledger import summarize_rows

CONTENT_TYPE_LATEST = "text/plain; version=0.0.4; charset=utf-8"


def build_metrics_text(
    events: Sequence[Mapping[str, Any]],
    *,
    usage_rows: Sequence[Mapping[str, Any]] | None = None,
    readiness_ok: bool | None = None,
) -> str:
    type_counts = Counter(str(row.get("event_type") or "unknown") for row in events)
    family_counts = Counter(event_family(str(row.get("event_type") or "")) for row in events)
    project_counts: dict[tuple[str, str], int] = defaultdict(int)
    for row in events:
        project = _label(row.get("project") or "none")
        family = _label(event_family(str(row.get("event_type") or "")))
        project_counts[(project, family)] += 1

    usage = summarize_rows([dict(row) for row in usage_rows or []])
    lines = [
        "# HELP vango_run_events_total RunTrace events in the metrics window.",
        "# TYPE vango_run_events_total counter",
    ]
    for event_type, count in sorted(type_counts.items()):
        lines.append(f'vango_run_events_total{{event_type="{_label(event_type)}",family="{_label(event_family(event_type))}"}} {count}')
    lines.extend(
        [
            "# HELP vango_run_event_families_total RunTrace event family counts in the metrics window.",
            "# TYPE vango_run_event_families_total counter",
        ]
    )
    for family, count in sorted(family_counts.items()):
        lines.append(f'vango_run_event_families_total{{family="{_label(family)}"}} {count}')
    lines.extend(
        [
            "# HELP vango_project_run_event_families_total Low-cardinality project/family RunTrace counts.",
            "# TYPE vango_project_run_event_families_total counter",
        ]
    )
    for (project, family), count in sorted(project_counts.items()):
        lines.append(f'vango_project_run_event_families_total{{project="{project}",family="{family}"}} {count}')

    gauges = {
        "vango_usage_ledger_rows": usage.get("ledger_row_count", 0),
        "vango_usage_input_tokens_total": usage.get("input_tokens", 0),
        "vango_usage_output_tokens_total": usage.get("output_tokens", 0),
        "vango_usage_total_tokens_total": usage.get("total_tokens", 0),
        "vango_usage_cost_usd_total": usage.get("cost_usd", 0),
        "vango_model_calls_total": usage.get("model_call_count", 0),
        "vango_tool_calls_total": usage.get("tool_call_count", 0),
        "vango_rag_calls_total": usage.get("rag_call_count", 0),
        "vango_approval_events_total": usage.get("approval_event_count", 0),
        "vango_budget_blocked_total": usage.get("budget_blocked_count", 0),
    }
    for name, value in gauges.items():
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {float(value)}")
    if readiness_ok is not None:
        lines.append("# HELP vango_readiness_ok Gateway readiness status, 1 when ready.")
        lines.append("# TYPE vango_readiness_ok gauge")
        lines.append(f"vango_readiness_ok {1 if readiness_ok else 0}")
    lines.append("")
    return "\n".join(lines)


def _label(value: Any) -> str:
    text = str(value or "unknown")
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "_")[:80]
