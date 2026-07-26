from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.gateway.resource_scope import ResourceScope, ScopeLevel, VersionSelector
from app.gateway.trace_query import (
    CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED,
    PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED,
    TraceQueryService,
)
from app.observability.telemetry_schema import ExecutionContextType, SpanKind
from app.observability.trace_query import (
    DATASET_WRITE_ALLOWED,
    PLAYGROUND_EXTERNAL_SEND_ALLOWED,
    RAW_REVEAL_ALLOWED,
    QueryWindow,
    SpanDto,
    TraceQueryError,
    TraceRelation,
    TraceRelationKind,
    TraceSegmentKind,
    TraceSegmentRequest,
    build_trace_dag,
    default_history_policy,
    default_tail_policy,
    safe_cache_key,
    safe_deep_link_params,
    segment_trace,
)
from app.persistence.cursor import CursorCodec, CursorError
from app.persistence.list_contract import ListRequest
from app.persistence.trace_query_repo import (
    InMemoryTraceQueryRepository,
    LegacyTraceEventRecord,
    reconcile_legacy_trace_mapping,
)
from app.persistence.trace_saved_view_repo import InMemoryTraceSavedViewRepository


ROOT = Path(__file__).resolve().parents[1]


def _scope(project_id: str = "project-1") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.PROJECT,
        tenant_id="tenant-1",
        project_id=project_id,
        environment_id="env-1",
        resource_type="trace",
        resource_id="trace-1",
    )


def _window() -> QueryWindow:
    return QueryWindow(
        start=datetime(2026, 7, 12, 0, 0, tzinfo=UTC),
        end=datetime(2026, 7, 12, 1, 0, tzinfo=UTC),
        timezone="Asia/Shanghai",
    )


def _span(index: int, *, trace_id: str = "trace-1") -> SpanDto:
    started = datetime(2026, 7, 12, tzinfo=UTC) + timedelta(milliseconds=index)
    return SpanDto(
        span_id=f"span-{index:04d}",
        trace_id=trace_id,
        span_kind=SpanKind.MODEL if index % 2 else SpanKind.TOOL,
        name=f"public-span-{index}",
        started_at=started,
        ended_at=started + timedelta(milliseconds=1),
        status="ok",
        public_summary="redacted public summary",
        parent_span_id=f"span-{index - 1:04d}" if index else None,
    )


def _repo(span_count: int = 1000) -> InMemoryTraceQueryRepository:
    spans = []
    for index in range(span_count):
        public = _span(index).public()
        public.update(
            {
                "tenant_id": "tenant-1",
                "project_id": "project-1",
                "environment_id": "env-1",
                "agent_id": "agent-1",
                "created_at": public["started_at"],
            }
        )
        spans.append(public)
    return InMemoryTraceQueryRepository(spans=tuple(spans), cursor_codec=CursorCodec("p22-test-secret"))


def test_p22_cursor_span_page_is_scope_bound_and_redacted() -> None:
    repo = _repo()
    request = ListRequest(
        subject_id="user-1",
        credential_or_capability_version="cap-v1",
        resource_scope=_scope(),
        effective_filters={"trace_id": "trace-1"},
        limit=50,
        request_id="req-1",
    )

    page = repo.list_spans(request)

    assert len(page.items) == 50
    assert page.has_more is True
    assert page.next_cursor
    assert all(item["content_included"] is False for item in page.items)
    assert "prompt" not in str(page.public()).lower()
    assert repo.payload_read_count == 50

    next_page = repo.list_spans(replace(request, cursor=page.next_cursor))
    assert next_page.items[0]["span_id"] == "span-0949"

    with pytest.raises(CursorError):
        repo.list_spans(replace(request, subject_id="user-2", cursor=page.next_cursor))


def test_p22_long_trace_segments_do_not_return_full_payload() -> None:
    spans = [_span(index) for index in range(1000)]
    dag = build_trace_dag(
        ["trace-1", "trace-2"],
        [TraceRelation("trace-1", "trace-2", TraceRelationKind.RETRY)],
    )

    page = segment_trace(
        spans=spans,
        dag_nodes=dag,
        request=TraceSegmentRequest(trace_id="trace-1", segment=TraceSegmentKind.SPAN_PAGE, limit=200),
    )
    detail = segment_trace(
        spans=spans,
        dag_nodes=dag,
        request=TraceSegmentRequest(trace_id="trace-1", segment=TraceSegmentKind.SPAN_DETAIL, span_id="span-0001"),
    )
    evidence = segment_trace(
        spans=spans,
        dag_nodes=dag,
        request=TraceSegmentRequest(trace_id="trace-1", segment=TraceSegmentKind.EVIDENCE_MESSAGES_FEEDBACK),
    )

    assert len(page.items) == 200
    assert page.has_more is True
    assert page.content_included is False
    assert len(detail.items) == 1
    assert evidence.state == "unsupported"


def test_p22_legacy_mapping_quarantines_unknown_or_mixed_scope() -> None:
    mapped = reconcile_legacy_trace_mapping(
        [
            LegacyTraceEventRecord("event-1", "thread-1", "run-1", "trace-1", "tenant-1", "project-1"),
            LegacyTraceEventRecord("event-2", "thread-1", "run-1", "trace-1", "tenant-1", "project-1"),
        ]
    )
    mixed = reconcile_legacy_trace_mapping(
        [
            LegacyTraceEventRecord("event-1", "thread-1", "run-1", "trace-1", "tenant-1", "project-1"),
            LegacyTraceEventRecord("event-2", "thread-1", "run-1", "trace-1", "tenant-1", "project-2"),
        ]
    )
    null_scope = reconcile_legacy_trace_mapping(
        [LegacyTraceEventRecord("event-1", "thread-1", "run-1", "trace-1", None, "project-1")]
    )

    assert mapped.status == "mapped"
    assert mixed.status == "integrity_error"
    assert mixed.reason == "mixed_scope"
    assert null_scope.status == "quarantine"
    assert null_scope.reason == "null_scope"


def test_p22_dag_requires_explicit_links_and_rejects_cycles() -> None:
    dag = build_trace_dag(["trace-1", "trace-2"], [])
    assert dag["trace-1"].child_trace_ids == ()
    assert dag["trace-2"].child_trace_ids == ()

    with pytest.raises(TraceQueryError, match="cycle"):
        build_trace_dag(
            ["trace-1", "trace-2"],
            [
                TraceRelation("trace-1", "trace-2", TraceRelationKind.RETRY),
                TraceRelation("trace-2", "trace-1", TraceRelationKind.RESUME),
            ],
        )


def test_p22_safe_deeplink_cache_and_service_keep_sensitive_content_closed() -> None:
    safe = safe_deep_link_params({"trace_id": "trace-1", "span_id": "span-1", "from": "2026-07-12T00:00:00Z"})
    assert safe["trace_id"] == "trace-1"
    with pytest.raises(TraceQueryError):
        safe_deep_link_params({"prompt": "secret prompt"})

    cache_key = safe_cache_key(
        subject_id="user-1",
        capability_version="cap-v1",
        scope=_scope(),
        selector=VersionSelector(revision_id="rev-1"),
        window=_window(),
        saved_view_id="view-1",
    )
    assert len(cache_key) == 64

    service = TraceQueryService(_repo(2), InMemoryTraceSavedViewRepository(), default_tail_policy(), default_history_policy())
    context = service.build_workbench_context(
        scope=_scope(),
        selector=VersionSelector(revision_id="rev-1"),
        window=_window(),
        request_id="req-1",
        trace_id="trace-1",
        coverage=1.0,
    )
    assert context["feature_flag"]["default_enabled"] is False
    assert context["content_policy"]["raw_reveal_allowed"] is False
    assert context["content_policy"]["dataset_write_allowed"] is False
    assert context["content_policy"]["playground_external_send_allowed"] is False


def test_p22_frontend_proof_files_keep_flags_and_closed_actions() -> None:
    client = ROOT / "web/apps/web-antd/src/views/superagent/control-v2/api/traceQueryClient.ts"
    workbench = ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/traces/TraceWorkbench.vue"
    runs = ROOT / "web/apps/web-antd/src/views/superagent/control-v2/views/project/runs/RunsView.vue"

    client_text = client.read_text(encoding="utf-8")
    workbench_text = workbench.read_text(encoding="utf-8")
    runs_text = runs.read_text(encoding="utf-8")

    assert "CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED = false" in client_text
    assert "TRACE_QUERY_RAW_REVEAL_ALLOWED = false" in client_text
    assert "TRACE_QUERY_DATASET_WRITE_ALLOWED = false" in client_text
    assert "TRACE_QUERY_PLAYGROUND_EXTERNAL_SEND_ALLOWED = false" in client_text
    assert "assertSafeTraceQuery" in client_text
    assert "Dataset write remains P24" in workbench_text
    assert "Playground external send is disabled by default" in workbench_text
    assert "defineAsyncComponent(() => import('../traces/TraceWorkbench.vue'))" in runs_text


def test_p22_global_switch_constants_remain_closed() -> None:
    assert CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED is False
    assert PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED is False
    assert RAW_REVEAL_ALLOWED is False
    assert DATASET_WRITE_ALLOWED is False
    assert PLAYGROUND_EXTERNAL_SEND_ALLOWED is False
