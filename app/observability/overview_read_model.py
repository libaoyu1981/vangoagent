from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from .usage_rollup import RollupState, UsageRollupBucket

OVERVIEW_CONTRACT_VERSION = "cpv2-p21-r0-overview-v1"
GET_INGEST_COUNT = 0
EVENT_SCAN_COUNT = 0


class OverviewKind(StrEnum):
    PROJECT = "project"
    AGENT = "agent"


class OverviewState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNSUPPORTED = "unsupported"
    NO_TELEMETRY = "no_telemetry"
    FORBIDDEN = "forbidden"
    STALE = "stale"
    INTEGRITY_ERROR = "integrity_error"
    SOURCE_TIMEOUT = "source_timeout"


@dataclass(frozen=True)
class OverviewResourceScope:
    tenant_id: str
    project_id: str
    agent_id: str | None = None
    environment_id: str | None = None

    @property
    def key(self) -> tuple[str, str, str | None, str | None]:
        return (self.tenant_id, self.project_id, self.agent_id, self.environment_id)


@dataclass(frozen=True)
class OverviewWindow:
    start: datetime
    end: datetime
    timezone: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (_aware(self.start).isoformat(), _aware(self.end).isoformat(), self.timezone)


@dataclass(frozen=True)
class OverviewMetric:
    name: str
    value: float | None
    unit: str
    state: OverviewState
    as_of: datetime
    coverage: float
    sample_count: int
    denominator: int
    evaluator_version: str
    source: str
    watermark: datetime | None
    drilldown: str
    source_errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state != OverviewState.OK and self.value == 0:
            raise ValueError("missing_or_partial_metric_must_not_be_zero_filled")


@dataclass(frozen=True)
class OverviewSection:
    name: str
    state: OverviewState
    as_of: datetime
    watermark: datetime | None
    source_errors: tuple[str, ...]
    items: tuple[Mapping[str, Any], ...]
    limit: int
    has_more: bool
    drilldown: str


@dataclass(frozen=True)
class OverviewResponse:
    kind: OverviewKind
    resource_scope: OverviewResourceScope
    version_selector: Mapping[str, Any]
    requested_window: OverviewWindow
    generated_at: datetime
    request_id: str
    trace_id: str
    metrics: Mapping[str, OverviewMetric]
    sections: Mapping[str, OverviewSection]
    selector: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = OVERVIEW_CONTRACT_VERSION

    @property
    def cache_material(self) -> Mapping[str, Any]:
        return {
            "kind": self.kind.value,
            "resource_scope": self.resource_scope.key,
            "version_selector": dict(sorted(self.version_selector.items())),
            "requested_window": self.requested_window.key,
            "contract_version": self.contract_version,
            "metrics": {name: metric.state.value for name, metric in sorted(self.metrics.items())},
            "sections": {name: section.state.value for name, section in sorted(self.sections.items())},
        }

    @property
    def etag(self) -> str:
        text = json.dumps(self.cache_material, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


def metric_from_rollups(
    name: str,
    buckets: list[UsageRollupBucket],
    *,
    unit: str,
    as_of: datetime,
    source: str,
    drilldown: str,
) -> OverviewMetric:
    if not buckets:
        return empty_metric(name=name, unit=unit, state=OverviewState.NO_TELEMETRY, as_of=as_of, source=source, drilldown=drilldown)
    states = {bucket.state for bucket in buckets}
    state = OverviewState.OK
    if RollupState.PARTIAL in states:
        state = OverviewState.PARTIAL
    elif RollupState.STALE in states:
        state = OverviewState.STALE
    value = float(sum(bucket.total_tokens for bucket in buckets))
    if state != OverviewState.OK and value == 0:
        value = None
    watermark_values = [bucket.source_watermark for bucket in buckets if bucket.source_watermark]
    # Aggregated watermark is the slowest source (min), never the fastest:
    # a max watermark would overstate how fresh the aggregate really is.
    return OverviewMetric(
        name=name,
        value=value,
        unit=unit,
        state=state,
        as_of=as_of,
        coverage=min((bucket.coverage for bucket in buckets), default=0.0),
        sample_count=sum(bucket.sample_count for bucket in buckets),
        denominator=sum(bucket.denominator for bucket in buckets),
        evaluator_version="p20-rollup-proof",
        source=source,
        watermark=min(watermark_values) if watermark_values else None,
        drilldown=drilldown,
        source_errors=tuple(bucket.partial_reason for bucket in buckets if bucket.partial_reason),
    )


def empty_metric(
    *,
    name: str,
    unit: str,
    state: OverviewState,
    as_of: datetime,
    source: str,
    drilldown: str,
    source_errors: tuple[str, ...] = (),
) -> OverviewMetric:
    return OverviewMetric(
        name=name,
        value=None,
        unit=unit,
        state=state,
        as_of=as_of,
        coverage=0.0,
        sample_count=0,
        denominator=0,
        evaluator_version="p21-r0",
        source=source,
        watermark=None,
        drilldown=drilldown,
        source_errors=source_errors,
    )


def empty_section(
    *,
    name: str,
    state: OverviewState,
    as_of: datetime,
    drilldown: str,
    limit: int = 5,
    source_errors: tuple[str, ...] = (),
) -> OverviewSection:
    """Explicit empty section for sources that are not wired yet.

    Sections without a connected read model must report no_telemetry (or another
    explicit non-ok state) instead of pretending state=ok with zero items.
    """

    return OverviewSection(
        name=name,
        state=state,
        as_of=as_of,
        watermark=None,
        source_errors=source_errors,
        items=(),
        limit=limit,
        has_more=False,
        drilldown=drilldown,
    )


def top_n_section(
    *,
    name: str,
    items: list[Mapping[str, Any]],
    limit: int,
    as_of: datetime,
    watermark: datetime | None,
    drilldown: str,
    source_errors: tuple[str, ...] = (),
) -> OverviewSection:
    bounded = tuple(items[:limit])
    return OverviewSection(
        name=name,
        state=OverviewState.OK if not source_errors else OverviewState.PARTIAL,
        as_of=as_of,
        watermark=watermark,
        source_errors=source_errors,
        items=bounded,
        limit=limit,
        has_more=len(items) > limit,
        drilldown=drilldown,
    )


def assert_scope_match(expected: OverviewResourceScope, actual: OverviewResourceScope) -> None:
    if expected.key != actual.key:
        raise ValueError("overview_scope_integrity_error")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
