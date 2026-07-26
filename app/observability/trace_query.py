"""P22 trace query and workbench contract helpers.

This module is a local/non-production proof of the Session/Run/Trace/Span
query model.  It deliberately exposes only public/redacted DTOs and contains no
route wiring, external calls, raw reveal/export or Dataset writes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable, Mapping

from app.gateway.resource_scope import ResourceScope, VersionSelector
from app.observability.telemetry_schema import ExecutionContextType, SpanKind


TRACE_QUERY_CONTRACT_VERSION = "cpv2-p22-r0-trace-query-v1"
MAX_SEGMENT_LIMIT = 200

RAW_REVEAL_ALLOWED = False
EXPORT_ALLOWED = False
DATASET_WRITE_ALLOWED = False
PLAYGROUND_EXTERNAL_SEND_ALLOWED = False

FORBIDDEN_CONTENT_FRAGMENTS: tuple[str, ...] = (
    "prompt",
    "response",
    "tool_args",
    "tool_result",
    "rag_chunk",
    "im_body",
    "im_message",
    "secret",
    "token",
    "credential",
    "password",
    "pii",
    "internal_path",
    "provider_private_id",
    "raw",
    "body",
)


class TraceQueryError(ValueError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code

    def public(self, *, request_id: str | None = None) -> dict[str, Any]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status_code,
            "detail": self.detail,
            "request_id": request_id,
        }


class TraceQueryState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNSUPPORTED = "unsupported"
    FORBIDDEN = "forbidden"
    STALE = "stale"
    INTEGRITY_ERROR = "integrity_error"
    NO_TELEMETRY = "no_telemetry"


class TraceRelationKind(StrEnum):
    PARENT = "parent"
    CHILD = "child"
    LINK = "link"
    RETRY = "retry"
    RESUME = "resume"
    HANDOFF = "handoff"


class TraceSegmentKind(StrEnum):
    DAG_SUMMARY = "dag_summary"
    WATERFALL = "waterfall"
    SPAN_PAGE = "span_page"
    SPAN_DETAIL = "span_detail"
    EVIDENCE_MESSAGES_FEEDBACK = "evidence_messages_feedback"


@dataclass(frozen=True)
class QueryWindow:
    start: datetime
    end: datetime
    timezone: str

    @property
    def public(self) -> dict[str, str]:
        return {
            "from": _aware(self.start).isoformat(),
            "to": _aware(self.end).isoformat(),
            "timezone": self.timezone,
        }


@dataclass(frozen=True)
class TraceQueryContext:
    resource_scope: ResourceScope
    version_selector: VersionSelector
    window: QueryWindow
    request_id: str
    trace_id: str
    coverage: float
    contract_version: str = TRACE_QUERY_CONTRACT_VERSION

    def public_context(self) -> dict[str, Any]:
        return {
            "resource_scope": self.resource_scope.normalized(),
            "version_selector": self.version_selector.normalized(),
            "time_window": self.window.public,
            "request_id": self.request_id,
            "trace_id": self.trace_id,
            "coverage": self.coverage,
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class SessionDto:
    session_id: str | None
    execution_context_type: ExecutionContextType
    run_ids: tuple[str, ...]
    feedback_count: int = 0
    content_included: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "execution_context_type": self.execution_context_type.value,
            "run_ids": list(self.run_ids),
            "feedback_count": self.feedback_count,
            "content_included": self.content_included,
        }


@dataclass(frozen=True)
class RunDto:
    run_id: str
    session_id: str | None
    trace_ids: tuple[str, ...]
    execution_context_type: ExecutionContextType
    status: str
    content_included: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "trace_ids": list(self.trace_ids),
            "execution_context_type": self.execution_context_type.value,
            "status": self.status,
            "content_included": self.content_included,
        }


@dataclass(frozen=True)
class TraceDto:
    trace_id: str
    run_id: str
    attempt: int
    status: str
    execution_context_type: ExecutionContextType
    parent_trace_id: str | None = None
    link_trace_ids: tuple[str, ...] = ()
    relation_kinds: tuple[TraceRelationKind, ...] = ()
    content_included: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "run_id": self.run_id,
            "attempt": self.attempt,
            "status": self.status,
            "execution_context_type": self.execution_context_type.value,
            "parent_trace_id": self.parent_trace_id,
            "link_trace_ids": list(self.link_trace_ids),
            "relation_kinds": [item.value for item in self.relation_kinds],
            "content_included": self.content_included,
        }


@dataclass(frozen=True)
class SpanDto:
    span_id: str
    trace_id: str
    span_kind: SpanKind
    name: str
    started_at: datetime
    ended_at: datetime | None
    status: str
    public_summary: str
    parent_span_id: str | None = None
    content_ref_digest: str | None = None
    content_included: bool = False

    def public(self) -> dict[str, Any]:
        summary = {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "span_kind": self.span_kind.value,
            "name": self.name,
            "started_at": _aware(self.started_at).isoformat(),
            "ended_at": _aware(self.ended_at).isoformat() if self.ended_at else None,
            "status": self.status,
            "public_summary": self.public_summary,
            "parent_span_id": self.parent_span_id,
            "content_ref_digest": self.content_ref_digest,
            "content_included": self.content_included,
        }
        assert_no_sensitive_payload(summary)
        return summary


@dataclass(frozen=True)
class TraceRelation:
    source_trace_id: str
    target_trace_id: str
    kind: TraceRelationKind

    def __post_init__(self) -> None:
        if not self.source_trace_id or not self.target_trace_id:
            raise TraceQueryError("TRACE_RELATION_INVALID", "trace relation requires explicit source and target")
        if self.source_trace_id == self.target_trace_id:
            raise TraceQueryError("TRACE_RELATION_INVALID", "trace relation cannot target itself")
        object.__setattr__(self, "kind", TraceRelationKind(self.kind))


@dataclass(frozen=True)
class TraceDagNode:
    trace_id: str
    child_trace_ids: tuple[str, ...] = ()
    link_trace_ids: tuple[str, ...] = ()
    relation_kinds: tuple[TraceRelationKind, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "child_trace_ids": list(self.child_trace_ids),
            "link_trace_ids": list(self.link_trace_ids),
            "relation_kinds": [item.value for item in self.relation_kinds],
        }


@dataclass(frozen=True)
class TraceSegmentRequest:
    trace_id: str
    segment: TraceSegmentKind
    offset: int = 0
    limit: int = 100
    span_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "segment", TraceSegmentKind(self.segment))
        if not self.trace_id:
            raise TraceQueryError("TRACE_ID_REQUIRED", "trace_id is required", status_code=422)
        if self.limit < 1 or self.limit > MAX_SEGMENT_LIMIT:
            raise TraceQueryError("TRACE_SEGMENT_LIMIT_INVALID", "segment limit must be between 1 and 200", status_code=422)
        if self.offset < 0:
            raise TraceQueryError("TRACE_SEGMENT_OFFSET_INVALID", "segment offset must be non-negative", status_code=422)
        if self.segment == TraceSegmentKind.SPAN_DETAIL and not self.span_id:
            raise TraceQueryError("SPAN_ID_REQUIRED", "span detail segment requires span_id", status_code=422)


@dataclass(frozen=True)
class TraceSegmentResponse:
    segment: TraceSegmentKind
    state: TraceQueryState
    items: tuple[Mapping[str, Any], ...]
    limit: int
    offset: int
    has_more: bool
    content_included: bool = False
    source_errors: tuple[str, ...] = ()

    def public(self) -> dict[str, Any]:
        payload = {
            "segment": self.segment.value,
            "state": self.state.value,
            "items": [dict(item) for item in self.items],
            "limit": self.limit,
            "offset": self.offset,
            "has_more": self.has_more,
            "content_included": self.content_included,
            "source_errors": list(self.source_errors),
        }
        assert_no_sensitive_payload(payload)
        return payload


@dataclass(frozen=True)
class TailPolicy:
    connection_budget: int
    backpressure_buffer: int
    disconnect_budget_seconds: int
    visibility_pause: bool
    reconnect_jitter: bool
    retry_storm_guard: bool


@dataclass(frozen=True)
class HistoryQueryPolicy:
    timeout_ms: int
    query_budget_rows: int
    bulkhead: str
    rate_limit_per_minute: int
    circuit_breaker: bool
    retry_after_backoff: bool


def content_policy() -> dict[str, Any]:
    return {
        "contract_version": TRACE_QUERY_CONTRACT_VERSION,
        "default_content_included": False,
        "raw_reveal_allowed": RAW_REVEAL_ALLOWED,
        "export_allowed": EXPORT_ALLOWED,
        "dataset_write_allowed": DATASET_WRITE_ALLOWED,
        "playground_external_send_allowed": PLAYGROUND_EXTERNAL_SEND_ALLOWED,
        "reveal_requirements": ["R1 capability", "reason", "TTL", "read audit", "second confirmation"],
    }


def default_tail_policy() -> TailPolicy:
    return TailPolicy(
        connection_budget=1,
        backpressure_buffer=500,
        disconnect_budget_seconds=30,
        visibility_pause=True,
        reconnect_jitter=True,
        retry_storm_guard=True,
    )


def default_history_policy() -> HistoryQueryPolicy:
    return HistoryQueryPolicy(
        timeout_ms=10_000,
        query_budget_rows=5_000,
        bulkhead="trace-history-read",
        rate_limit_per_minute=60,
        circuit_breaker=True,
        retry_after_backoff=True,
    )


def assert_tail_history_separated(tail: TailPolicy, history: HistoryQueryPolicy) -> None:
    if not tail.visibility_pause or not tail.reconnect_jitter or not tail.retry_storm_guard:
        raise TraceQueryError("TAIL_POLICY_UNSAFE", "tail policy must pause on hidden pages and jitter retries")
    if history.bulkhead == "trace-tail" or not history.circuit_breaker or not history.retry_after_backoff:
        raise TraceQueryError("HISTORY_POLICY_UNSAFE", "history query must use a separate bulkhead and backoff")


def build_trace_dag(trace_ids: Iterable[str], relations: Iterable[TraceRelation]) -> dict[str, TraceDagNode]:
    trace_set = set(trace_ids)
    nodes: dict[str, dict[str, set[str] | set[TraceRelationKind]]] = {
        trace_id: {"children": set(), "links": set(), "kinds": set()} for trace_id in trace_set
    }
    structural_edges: dict[str, set[str]] = {trace_id: set() for trace_id in trace_set}

    for relation in relations:
        if relation.source_trace_id not in trace_set or relation.target_trace_id not in trace_set:
            raise TraceQueryError("TRACE_RELATION_UNKNOWN", "relation references an unknown trace", status_code=409)
        if relation.kind == TraceRelationKind.LINK:
            nodes[relation.source_trace_id]["links"].add(relation.target_trace_id)  # type: ignore[union-attr]
        else:
            nodes[relation.source_trace_id]["children"].add(relation.target_trace_id)  # type: ignore[union-attr]
            structural_edges[relation.source_trace_id].add(relation.target_trace_id)
        nodes[relation.source_trace_id]["kinds"].add(relation.kind)  # type: ignore[union-attr]

    _assert_no_cycle(structural_edges)
    return {
        trace_id: TraceDagNode(
            trace_id=trace_id,
            child_trace_ids=tuple(sorted(nodes[trace_id]["children"])),  # type: ignore[arg-type]
            link_trace_ids=tuple(sorted(nodes[trace_id]["links"])),  # type: ignore[arg-type]
            relation_kinds=tuple(sorted(nodes[trace_id]["kinds"], key=lambda item: item.value)),  # type: ignore[arg-type]
        )
        for trace_id in sorted(trace_set)
    }


def segment_trace(
    *,
    spans: Iterable[SpanDto],
    dag_nodes: Mapping[str, TraceDagNode],
    request: TraceSegmentRequest,
) -> TraceSegmentResponse:
    ordered_spans = sorted((span for span in spans if span.trace_id == request.trace_id), key=lambda item: (item.started_at, item.span_id))
    if request.segment == TraceSegmentKind.DAG_SUMMARY:
        node = dag_nodes.get(request.trace_id)
        items = (node.public(),) if node else ()
        return TraceSegmentResponse(request.segment, TraceQueryState.OK if node else TraceQueryState.NO_TELEMETRY, items, 1, 0, False)
    if request.segment == TraceSegmentKind.WATERFALL:
        bounded = ordered_spans[request.offset : request.offset + request.limit]
        return TraceSegmentResponse(
            request.segment,
            TraceQueryState.OK,
            tuple(span.public() for span in bounded),
            request.limit,
            request.offset,
            len(ordered_spans) > request.offset + request.limit,
        )
    if request.segment == TraceSegmentKind.SPAN_PAGE:
        bounded = ordered_spans[request.offset : request.offset + request.limit]
        return TraceSegmentResponse(
            request.segment,
            TraceQueryState.OK,
            tuple(span.public() for span in bounded),
            request.limit,
            request.offset,
            len(ordered_spans) > request.offset + request.limit,
        )
    if request.segment == TraceSegmentKind.SPAN_DETAIL:
        selected = [span.public() for span in ordered_spans if span.span_id == request.span_id]
        return TraceSegmentResponse(
            request.segment,
            TraceQueryState.OK if selected else TraceQueryState.NO_TELEMETRY,
            tuple(selected[:1]),
            1,
            0,
            False,
        )
    return TraceSegmentResponse(
        request.segment,
        TraceQueryState.UNSUPPORTED,
        tuple(),
        request.limit,
        request.offset,
        False,
        source_errors=("lazy_evidence_messages_feedback_not_wired_in_p22_r0",),
    )


def safe_deep_link_params(params: Mapping[str, Any]) -> dict[str, str]:
    allowed = {"saved_view_id", "from", "to", "timezone", "trace_id", "span_id", "filter", "sort"}
    sanitized: dict[str, str] = {}
    for key, value in params.items():
        if key not in allowed:
            raise TraceQueryError("DEEPLINK_PARAM_UNSUPPORTED", f"unsupported deep-link param: {key}", status_code=422)
        text = str(value or "")
        assert_no_sensitive_payload({key: text})
        sanitized[key] = text
    return sanitized


def safe_cache_key(
    *,
    subject_id: str,
    capability_version: str,
    scope: ResourceScope,
    selector: VersionSelector,
    window: QueryWindow,
    saved_view_id: str | None = None,
) -> str:
    payload = {
        "subject_id": subject_id,
        "capability_version": capability_version,
        "scope": scope.normalized(),
        "selector": selector.normalized(),
        "window": window.public,
        "saved_view_id": saved_view_id,
        "contract_version": TRACE_QUERY_CONTRACT_VERSION,
    }
    assert_no_sensitive_payload(payload)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def assert_no_sensitive_payload(payload: Mapping[str, Any]) -> None:
    for path, value in _walk_payload(payload):
        normalized_path = ".".join(path).lower()
        if any(fragment in normalized_path for fragment in FORBIDDEN_CONTENT_FRAGMENTS):
            raise TraceQueryError("TRACE_QUERY_SENSITIVE_FIELD", f"sensitive field is not allowed: {'.'.join(path)}")
        if isinstance(value, str):
            normalized_value = value.lower()
            if any(fragment in normalized_value for fragment in ("sk-", "secret=", "bearer ", "internal_path=")):
                raise TraceQueryError("TRACE_QUERY_SENSITIVE_VALUE", "sensitive value is not allowed")


def _walk_payload(value: Any, path: tuple[str, ...] = ()) -> Iterable[tuple[tuple[str, ...], Any]]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield from _walk_payload(item, (*path, str(key)))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _walk_payload(item, (*path, str(index)))
    else:
        yield path, value


def _assert_no_cycle(edges: Mapping[str, set[str]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise TraceQueryError("TRACE_DAG_CYCLE", "trace DAG cycle detected", status_code=409)
        if node in visited:
            return
        visiting.add(node)
        for child in edges.get(node, set()):
            visit(child)
        visiting.remove(node)
        visited.add(node)

    for node_id in edges:
        visit(node_id)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
