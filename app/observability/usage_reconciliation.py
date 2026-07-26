from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

from .usage_fact import UsageFact


@dataclass(frozen=True)
class ReconciliationRow:
    key: tuple[str, str, str, str, str]
    old_total_tokens: int
    new_total_tokens: int
    old_cost_minor_units: int
    new_cost_minor_units: int
    old_count: int
    new_count: int

    @property
    def diff_total_tokens(self) -> int:
        return self.new_total_tokens - self.old_total_tokens

    @property
    def diff_count(self) -> int:
        return self.new_count - self.old_count


def reconcile_usage_by_scope_day_model(
    old_rows: Iterable[Mapping[str, Any]],
    new_facts: Iterable[UsageFact],
) -> list[ReconciliationRow]:
    old = defaultdict(lambda: {"tokens": 0, "cost_minor": 0, "count": 0})
    new = defaultdict(lambda: {"tokens": 0, "cost_minor": 0, "count": 0})
    for row in old_rows:
        key = (
            str(row.get("tenant_id") or ""),
            str(row.get("project") or row.get("project_id") or ""),
            _day(row.get("created_at") or row.get("source_event_time")),
            str(row.get("model") or "unknown"),
            str(row.get("price_version") or "legacy"),
        )
        old[key]["tokens"] += int(row.get("total_tokens") or 0)
        old[key]["cost_minor"] += _cost_minor(row)
        old[key]["count"] += 1
    for fact in new_facts:
        key = (
            fact.tenant_id,
            fact.project_id,
            fact.source_event_time.date().isoformat(),
            fact.model or "unknown",
            fact.price_version,
        )
        new[key]["tokens"] += fact.total_tokens
        new[key]["cost_minor"] += 0
        new[key]["count"] += 1
    rows: list[ReconciliationRow] = []
    for key in sorted(set(old) | set(new)):
        rows.append(
            ReconciliationRow(
                key=key,
                old_total_tokens=old[key]["tokens"],
                new_total_tokens=new[key]["tokens"],
                old_cost_minor_units=old[key]["cost_minor"],
                new_cost_minor_units=new[key]["cost_minor"],
                old_count=old[key]["count"],
                new_count=new[key]["count"],
            )
        )
    return rows


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = str(value or "")
    return text[:10] if len(text) >= 10 else "unknown"


def _cost_minor(row: Mapping[str, Any]) -> int:
    if row.get("cost_minor_units") is not None:
        return int(row.get("cost_minor_units") or 0)
    if row.get("cost_usd") is not None:
        return int(round(float(row.get("cost_usd") or 0) * 100))
    return 0
