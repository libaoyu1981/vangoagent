from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.gateway.overview_read_model import (
    CONTROL_V2_OVERVIEW_READ_MODEL_DEFAULT_ENABLED,
    GET_INGEST_COUNT,
    EVENT_SCAN_COUNT,
    PRODUCTION_READ_MODEL_SWITCH_ALLOWED,
    PRODUCTION_SHADOW_TRAFFIC_ALLOWED,
    SelectorInfo,
    build_agent_overview_response,
    build_project_overview_response,
    compare_shadow,
    source_timeout_metric,
)
from app.observability.overview_read_model import (
    OverviewKind,
    OverviewMetric,
    OverviewResourceScope,
    OverviewResponse,
    OverviewState,
    OverviewWindow,
    empty_metric,
    metric_from_rollups,
    top_n_section,
)
from app.observability.usage_fact import SourceIdentity, UsageFact
from app.observability.usage_rollup import BucketGranularity, build_rollup_buckets
from app.persistence.overview_read_model_repo import CacheLookupStatus, InMemoryOverviewReadModelCache


def _fact(
    event_id: str,
    when: datetime,
    total_tokens: int = 30,
    *,
    tenant_id: str = "tenant-a",
    project_id: str = "project-biao",
    agent_id: str = "agent-a",
) -> UsageFact:
    return UsageFact(
        source_identity=SourceIdentity("p21-test", event_id),
        tenant_id=tenant_id,
        project_id=project_id,
        environment_id="env-dev",
        agent_id=agent_id,
        revision_id="rev-a",
        endpoint_id="endpoint-a",
        model="gpt-test",
        input_tokens=10,
        output_tokens=20,
        total_tokens=total_tokens,
        price_catalog_ref="price:gpt-test:v1",
        source_event_time=when,
        price_version="price-v1",
    )


def _window(now: datetime) -> OverviewWindow:
    return OverviewWindow(start=now - timedelta(hours=1), end=now, timezone="Asia/Shanghai")


def test_project_and_agent_overview_scope_are_separate_and_do_not_implicit_select_agent() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    buckets = build_rollup_buckets([_fact("evt-1", now)], granularity=BucketGranularity.MINUTE, as_of=now)

    project = build_project_overview_response(
        scope=OverviewResourceScope("tenant-a", "project-biao"),
        requested_window=_window(now),
        rollup_buckets=buckets,
        request_id="req-1",
        trace_id="trace-1",
        generated_at=now,
    )
    agent = build_agent_overview_response(
        scope=OverviewResourceScope("tenant-a", "project-biao", agent_id="agent-a", environment_id="env-dev"),
        requested_window=_window(now),
        rollup_buckets=buckets,
        selector=SelectorInfo(active_set=("deployment-a",), traffic_weights={"deployment-a": 1.0}),
        request_id="req-2",
        trace_id="trace-2",
        generated_at=now,
    )

    assert project.kind == OverviewKind.PROJECT
    assert project.resource_scope.agent_id is None
    assert project.metrics["usage_tokens"].value == 30
    assert agent.kind == OverviewKind.AGENT
    assert agent.selector["active_set"] == ["deployment-a"]
    assert agent.selector["traffic_weights"] == {"deployment-a": 1.0}
    assert GET_INGEST_COUNT == 0
    assert EVENT_SCAN_COUNT == 0

    with pytest.raises(ValueError, match="project_overview_must_not_implicitly_select_agent"):
        build_project_overview_response(
            scope=OverviewResourceScope("tenant-a", "project-biao", agent_id="agent-a"),
            requested_window=_window(now),
            rollup_buckets=buckets,
            request_id="req-3",
            trace_id="trace-3",
            generated_at=now,
        )


def test_cross_scope_rollup_buckets_are_rejected_not_silently_mixed() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    own_buckets = build_rollup_buckets([_fact("evt-own", now)], granularity=BucketGranularity.MINUTE, as_of=now)
    foreign_project = build_rollup_buckets(
        [_fact("evt-foreign-project", now, project_id="project-other")], granularity=BucketGranularity.MINUTE, as_of=now
    )
    foreign_tenant = build_rollup_buckets(
        [_fact("evt-foreign-tenant", now, tenant_id="tenant-b")], granularity=BucketGranularity.MINUTE, as_of=now
    )
    foreign_agent = build_rollup_buckets(
        [_fact("evt-foreign-agent", now, agent_id="agent-other")], granularity=BucketGranularity.MINUTE, as_of=now
    )

    with pytest.raises(ValueError, match="rollup_bucket_scope_integrity_error"):
        build_project_overview_response(
            scope=OverviewResourceScope("tenant-a", "project-biao"),
            requested_window=_window(now),
            rollup_buckets=own_buckets + foreign_project,
            request_id="req-1",
            trace_id="trace-1",
            generated_at=now,
        )
    with pytest.raises(ValueError, match="rollup_bucket_scope_integrity_error"):
        build_project_overview_response(
            scope=OverviewResourceScope("tenant-a", "project-biao"),
            requested_window=_window(now),
            rollup_buckets=own_buckets + foreign_tenant,
            request_id="req-2",
            trace_id="trace-2",
            generated_at=now,
        )
    with pytest.raises(ValueError, match="rollup_bucket_scope_integrity_error"):
        build_agent_overview_response(
            scope=OverviewResourceScope("tenant-a", "project-biao", agent_id="agent-a", environment_id="env-dev"),
            requested_window=_window(now),
            rollup_buckets=own_buckets + foreign_agent,
            selector=SelectorInfo(),
            request_id="req-3",
            trace_id="trace-3",
            generated_at=now,
        )


def test_unwired_default_sections_report_no_telemetry_not_ok() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    response = build_project_overview_response(
        scope=OverviewResourceScope("tenant-a", "project-biao"),
        requested_window=_window(now),
        rollup_buckets=[],
        request_id="req-1",
        trace_id="trace-1",
        generated_at=now,
    )

    for name in ("risks", "todos", "incidents", "dependency_health"):
        section = response.sections[name]
        assert section.state == OverviewState.NO_TELEMETRY
        assert section.state != OverviewState.OK
        assert section.items == ()


def test_aggregated_metric_watermark_is_slowest_source_min() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    early = now - timedelta(minutes=30)
    buckets = build_rollup_buckets([_fact("evt-early", early), _fact("evt-late", now)], granularity=BucketGranularity.MINUTE, as_of=now)

    metric = metric_from_rollups("usage_tokens", buckets, unit="tokens", as_of=now, source="p20_rollup", drilldown="/drilldown/usage")

    assert metric.watermark == early


def test_missing_partial_and_source_timeout_are_not_zero_filled() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    missing = empty_metric(
        name="cost",
        unit="minor_units",
        state=OverviewState.NO_TELEMETRY,
        as_of=now,
        source="p20_rollup",
        drilldown="/drilldown/cost",
    )
    timeout = source_timeout_metric(name="dependency_health", as_of=now)

    assert missing.value is None
    assert timeout.value is None
    assert timeout.state == OverviewState.SOURCE_TIMEOUT
    with pytest.raises(ValueError, match="missing_or_partial_metric_must_not_be_zero_filled"):
        OverviewMetric(
            name="bad",
            value=0,
            unit="count",
            state=OverviewState.NO_TELEMETRY,
            as_of=now,
            coverage=0,
            sample_count=0,
            denominator=0,
            evaluator_version="test",
            source="test",
            watermark=None,
            drilldown="/bad",
        )


def test_top_n_section_has_limit_and_has_more() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    section = top_n_section(
        name="risks",
        items=[{"id": "r1"}, {"id": "r2"}, {"id": "r3"}],
        limit=2,
        as_of=now,
        watermark=now,
        drilldown="/drilldown/risks",
    )

    assert len(section.items) == 2
    assert section.has_more is True
    assert section.limit == 2


def test_cache_key_binds_subject_scope_window_contract_and_etag() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    response = build_project_overview_response(
        scope=OverviewResourceScope("tenant-a", "project-biao"),
        requested_window=_window(now),
        rollup_buckets=[],
        request_id="req-1",
        trace_id="trace-1",
        generated_at=now,
    )
    cache = InMemoryOverviewReadModelCache()
    key = cache.make_key(subject_id="user-a", capability_version="cap-v1", response=response)
    other_subject_key = cache.make_key(subject_id="user-b", capability_version="cap-v1", response=response)

    assert key.stable_key != other_subject_key.stable_key
    assert cache.begin_compute(key) == CacheLookupStatus.MISS
    assert cache.begin_compute(key) == CacheLookupStatus.STAMPEDE_SUPPRESSED
    stored = cache.set(key, response)
    assert stored.etag == response.etag
    assert cache.get(key).status == CacheLookupStatus.HIT
    assert cache.get(key, if_none_match=response.etag).status == CacheLookupStatus.NOT_MODIFIED
    assert cache.get(other_subject_key).status == CacheLookupStatus.MISS


def test_shadow_diff_detects_missing_vs_zero_and_cross_scope_auto_stop() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)
    read_model = build_project_overview_response(
        scope=OverviewResourceScope("tenant-a", "project-biao"),
        requested_window=_window(now),
        rollup_buckets=[],
        request_id="req-1",
        trace_id="trace-1",
        generated_at=now,
    )
    compat_metric = OverviewMetric(
        name="usage_tokens",
        value=0,
        unit="tokens",
        state=OverviewState.OK,
        as_of=now,
        coverage=1,
        sample_count=1,
        denominator=1,
        evaluator_version="compat",
        source="compat",
        watermark=now,
        drilldown="/drilldown/usage",
    )
    compat = OverviewResponse(
        kind=OverviewKind.PROJECT,
        resource_scope=OverviewResourceScope("tenant-a", "project-biao"),
        version_selector={},
        requested_window=_window(now),
        generated_at=now,
        request_id="req-compat",
        trace_id="trace-compat",
        metrics={"usage_tokens": compat_metric},
        sections={},
    )
    cross_scope = OverviewResponse(
        kind=OverviewKind.PROJECT,
        resource_scope=OverviewResourceScope("tenant-a", "project-other"),
        version_selector={},
        requested_window=_window(now),
        generated_at=now,
        request_id="req-cross",
        trace_id="trace-cross",
        metrics={"usage_tokens": compat_metric},
        sections={},
    )

    missing_vs_zero = compare_shadow(compat=compat, read_model=read_model)
    scope_diff = compare_shadow(compat=cross_scope, read_model=read_model)

    assert missing_vs_zero.auto_stop is True
    assert "missing_vs_zero:usage_tokens" in missing_vs_zero.differences
    assert scope_diff.auto_stop is True
    assert "cross_scope_diff" in scope_diff.differences
    assert CONTROL_V2_OVERVIEW_READ_MODEL_DEFAULT_ENABLED is False
    assert PRODUCTION_READ_MODEL_SWITCH_ALLOWED is False
    assert PRODUCTION_SHADOW_TRAFFIC_ALLOWED is False


def test_shadow_diff_detects_read_model_rendering_missing_as_zero() -> None:
    now = datetime(2026, 7, 12, 10, 0, tzinfo=UTC)

    def metric(value: float | None, source: str) -> OverviewMetric:
        return OverviewMetric(
            name="usage_tokens",
            value=value,
            unit="tokens",
            state=OverviewState.OK if value is not None else OverviewState.NO_TELEMETRY,
            as_of=now,
            coverage=1,
            sample_count=1,
            denominator=1,
            evaluator_version=source,
            source=source,
            watermark=now,
            drilldown="/drilldown/usage",
        )

    def response(metric_obj: OverviewMetric, request_id: str) -> OverviewResponse:
        return OverviewResponse(
            kind=OverviewKind.PROJECT,
            resource_scope=OverviewResourceScope("tenant-a", "project-biao"),
            version_selector={},
            requested_window=_window(now),
            generated_at=now,
            request_id=request_id,
            trace_id=request_id,
            metrics={"usage_tokens": metric_obj},
            sections={},
        )

    diff = compare_shadow(
        compat=response(metric(None, "compat"), "req-compat"),
        read_model=response(metric(0, "read_model"), "req-read"),
    )

    assert diff.auto_stop is True
    assert "zero_vs_missing:usage_tokens" in diff.differences
