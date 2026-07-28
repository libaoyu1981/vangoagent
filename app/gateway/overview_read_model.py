from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from app.observability.overview_read_model import (
    GET_INGEST_COUNT,  # noqa: F401 - re-exported gateway contract
    EVENT_SCAN_COUNT,  # noqa: F401 - re-exported gateway contract
    OVERVIEW_CONTRACT_VERSION,  # noqa: F401 - re-exported gateway contract
    OverviewKind,
    OverviewMetric,
    OverviewResourceScope,
    OverviewResponse,
    OverviewSection,
    OverviewState,
    OverviewWindow,
    assert_scope_match,
    empty_metric,
    empty_section,
    metric_from_rollups,
)
from app.observability.usage_rollup import UsageRollupBucket

CONTROL_V2_OVERVIEW_READ_MODEL_DEFAULT_ENABLED = False
PRODUCTION_READ_MODEL_SWITCH_ALLOWED = False
PRODUCTION_SHADOW_TRAFFIC_ALLOWED = False


class ShadowStatus(StrEnum):
    MATCHED = "matched"
    DIFF = "diff"
    AUTO_STOP = "auto_stop"


@dataclass(frozen=True)
class SelectorInfo:
    active_set: tuple[str, ...] = ()
    traffic_weights: Mapping[str, float] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "active_set": list(self.active_set),
            "traffic_weights": dict(self.traffic_weights or {}),
        }


@dataclass(frozen=True)
class ShadowDiffResult:
    status: ShadowStatus
    differences: tuple[str, ...]
    auto_stop: bool


def build_project_overview_response(
    *,
    scope: OverviewResourceScope,
    requested_window: OverviewWindow,
    rollup_buckets: list[UsageRollupBucket],
    request_id: str,
    trace_id: str,
    generated_at: datetime | None = None,
) -> OverviewResponse:
    if scope.agent_id is not None:
        raise ValueError("project_overview_must_not_implicitly_select_agent")
    _assert_bucket_scope(scope, rollup_buckets, require_agent_match=False)
    as_of = generated_at or datetime.now(UTC)
    token_metric = metric_from_rollups(
        "usage_tokens",
        rollup_buckets,
        unit="tokens",
        as_of=as_of,
        source="p20_rollup",
        drilldown="/drilldown/usage",
    )
    return OverviewResponse(
        kind=OverviewKind.PROJECT,
        resource_scope=scope,
        version_selector={},
        requested_window=requested_window,
        generated_at=as_of,
        request_id=request_id,
        trace_id=trace_id,
        metrics={"usage_tokens": token_metric},
        sections=_default_sections(as_of),
    )


def build_agent_overview_response(
    *,
    scope: OverviewResourceScope,
    requested_window: OverviewWindow,
    rollup_buckets: list[UsageRollupBucket],
    selector: SelectorInfo,
    request_id: str,
    trace_id: str,
    generated_at: datetime | None = None,
) -> OverviewResponse:
    if scope.agent_id is None:
        raise ValueError("agent_overview_requires_agent_scope")
    _assert_bucket_scope(scope, rollup_buckets, require_agent_match=True)
    as_of = generated_at or datetime.now(UTC)
    return OverviewResponse(
        kind=OverviewKind.AGENT,
        resource_scope=scope,
        version_selector={"agent_id": scope.agent_id},
        requested_window=requested_window,
        generated_at=as_of,
        request_id=request_id,
        trace_id=trace_id,
        metrics={
            "usage_tokens": metric_from_rollups(
                "usage_tokens",
                rollup_buckets,
                unit="tokens",
                as_of=as_of,
                source="p20_rollup",
                drilldown="/drilldown/usage",
            )
        },
        sections=_default_sections(as_of),
        selector=selector.as_dict(),
    )


def source_timeout_metric(*, name: str, as_of: datetime) -> OverviewMetric:
    return empty_metric(
        name=name,
        unit="count",
        state=OverviewState.SOURCE_TIMEOUT,
        as_of=as_of,
        source="timeout_source",
        drilldown="/drilldown/source-timeout",
        source_errors=("source_timeout",),
    )


def compare_shadow(
    *,
    compat: OverviewResponse,
    read_model: OverviewResponse,
    numeric_tolerance: float = 0.0,
) -> ShadowDiffResult:
    differences: list[str] = []
    try:
        assert_scope_match(compat.resource_scope, read_model.resource_scope)
    except ValueError:
        differences.append("cross_scope_diff")
    if compat.kind != read_model.kind:
        differences.append("kind_diff")
    if compat.requested_window.key != read_model.requested_window.key:
        differences.append("window_diff")
    for name, read_metric in read_model.metrics.items():
        compat_metric = compat.metrics.get(name)
        if compat_metric is None:
            differences.append(f"missing_metric:{name}")
            continue
        if compat_metric.value == 0 and read_metric.value is None:
            differences.append(f"missing_vs_zero:{name}")
        # Guard both directions: the read model rendering "no data" as 0 is the
        # exact truth-before-beauty regression shadow compare exists to stop.
        if compat_metric.value is None and read_metric.value == 0:
            differences.append(f"zero_vs_missing:{name}")
        if compat_metric.value is not None and read_metric.value is not None:
            if abs(compat_metric.value - read_metric.value) > numeric_tolerance:
                differences.append(f"value_diff:{name}")
        if compat_metric.state != read_metric.state:
            differences.append(f"state_diff:{name}")
    auto_stop = any(
        item.startswith(("cross_scope_diff", "missing_vs_zero", "zero_vs_missing", "value_diff"))
        for item in differences
    )
    if auto_stop:
        return ShadowDiffResult(ShadowStatus.AUTO_STOP, tuple(differences), True)
    if differences:
        return ShadowDiffResult(ShadowStatus.DIFF, tuple(differences), False)
    return ShadowDiffResult(ShadowStatus.MATCHED, tuple(), False)


def _assert_bucket_scope(
    scope: OverviewResourceScope,
    rollup_buckets: list[UsageRollupBucket],
    *,
    require_agent_match: bool,
) -> None:
    """Reject rollup buckets from another tenant/project/agent scope.

    Cross-scope buckets must never be silently aggregated into a response;
    this mirrors assert_scope_match's typed integrity error semantics.
    """

    for bucket in rollup_buckets:
        key = bucket.key
        if key.tenant_id != scope.tenant_id or key.project_id != scope.project_id:
            raise ValueError("rollup_bucket_scope_integrity_error")
        if require_agent_match and key.agent_id != scope.agent_id:
            raise ValueError("rollup_bucket_scope_integrity_error")


def _default_sections(as_of: datetime) -> dict[str, OverviewSection]:
    # These sections are not wired to a read model source yet.  They must
    # report explicit no_telemetry instead of ok + empty items (truth before
    # beauty: unknown is never rendered as a healthy zero).
    return {
        "risks": empty_section(name="risks", state=OverviewState.NO_TELEMETRY, as_of=as_of, drilldown="/drilldown/risks"),
        "todos": empty_section(name="todos", state=OverviewState.NO_TELEMETRY, as_of=as_of, drilldown="/drilldown/todos"),
        "incidents": empty_section(
            name="incidents",
            state=OverviewState.NO_TELEMETRY,
            as_of=as_of,
            drilldown="/drilldown/incidents",
        ),
        "dependency_health": empty_section(
            name="dependency_health",
            state=OverviewState.NO_TELEMETRY,
            as_of=as_of,
            drilldown="/drilldown/dependencies",
        ),
    }
