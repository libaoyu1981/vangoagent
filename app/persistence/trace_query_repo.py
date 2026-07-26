"""P22 in-memory trace query repository proof.

The repository uses the P11 cursor/list contract and returns only public span
DTOs.  It is not a production primary and is not wired to HTTP routes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping

from app.gateway.resource_scope import ResourceScope, ScopeContractError
from app.observability.trace_query import SpanDto, TraceQueryError, assert_no_sensitive_payload
from app.persistence.capabilities import RepositoryBackend
from app.persistence.cursor import CursorCodec
from app.persistence.list_contract import ListEnvelope, ListRequest
from app.persistence.repository_contract import InMemoryCursorRepository


@dataclass(frozen=True)
class LegacyTraceEventRecord:
    event_id: str
    thread_id: str | None
    run_id: str
    trace_id: str | None
    tenant_id: str | None
    project_id: str | None
    agent_id: str | None = None
    environment_id: str | None = None
    created_at: str | None = None

    @property
    def scope_key(self) -> tuple[str | None, str | None, str | None, str | None]:
        return (self.tenant_id, self.project_id, self.agent_id, self.environment_id)


@dataclass(frozen=True)
class LegacyMappingResult:
    status: str
    run_id: str
    tenant_id: str | None = None
    project_id: str | None = None
    trace_ids: tuple[str, ...] = ()
    event_count: int = 0
    reason: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "run_id": self.run_id,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "trace_ids": list(self.trace_ids),
            "event_count": self.event_count,
            "reason": self.reason,
        }


@dataclass(slots=True)
class InMemoryTraceQueryRepository:
    spans: tuple[Mapping[str, Any], ...]
    cursor_codec: CursorCodec
    backend_id: str = "p22-trace-query-memory"
    payload_read_count: int = 0
    _cursor_repo: InMemoryCursorRepository = field(init=False)

    def __post_init__(self) -> None:
        sanitized = tuple(_span_item(span) for span in self.spans)
        self._cursor_repo = InMemoryCursorRepository.build(
            backend=RepositoryBackend.SQLITE,
            items=sanitized,
            cursor_codec=self.cursor_codec,
            backend_id=self.backend_id,
            read_source="p22-proof",
        )

    @classmethod
    def from_span_dtos(cls, spans: Iterable[SpanDto], *, cursor_codec: CursorCodec) -> "InMemoryTraceQueryRepository":
        return cls(spans=tuple(span.public() for span in spans), cursor_codec=cursor_codec)

    def list_spans(self, request: ListRequest) -> ListEnvelope:
        _assert_project_scope(request.resource_scope)
        envelope = self._cursor_repo.list_page(request)
        # Public DTO materialization happens after P11 subject/scope/cursor checks.
        self.payload_read_count += len(envelope.items)
        for item in envelope.items:
            assert_no_sensitive_payload(item)
        return envelope

    def span_detail(self, *, scope: ResourceScope, trace_id: str, span_id: str) -> Mapping[str, Any] | None:
        _assert_project_scope(scope)
        for item in self.spans:
            if item.get("trace_id") == trace_id and item.get("span_id") == span_id:
                if not _item_matches_scope(item, scope):
                    raise ScopeContractError("RESOURCE_SCOPE_MISMATCH", "span belongs to a different scope", status_code=403)
                self.payload_read_count += 1
                assert_no_sensitive_payload(item)
                return dict(item)
        return None


def reconcile_legacy_trace_mapping(records: Iterable[LegacyTraceEventRecord]) -> LegacyMappingResult:
    rows = tuple(records)
    if not rows:
        return LegacyMappingResult(status="quarantine", run_id="", reason="empty_legacy_mapping")
    run_ids = {row.run_id for row in rows if row.run_id}
    if len(run_ids) != 1:
        return LegacyMappingResult(status="integrity_error", run_id="mixed", reason="mixed_run_id")
    run_id = next(iter(run_ids))
    scopes = {row.scope_key for row in rows}
    if any(not tenant or not project for tenant, project, _, _ in scopes):
        return LegacyMappingResult(status="quarantine", run_id=run_id, reason="null_scope")
    if len(scopes) != 1:
        return LegacyMappingResult(status="integrity_error", run_id=run_id, reason="mixed_scope")
    tenant_id, project_id, _, _ = next(iter(scopes))
    trace_ids = tuple(sorted({row.trace_id for row in rows if row.trace_id}))
    if not trace_ids:
        return LegacyMappingResult(status="quarantine", run_id=run_id, tenant_id=tenant_id, project_id=project_id, reason="missing_trace_id")
    return LegacyMappingResult(
        status="mapped",
        run_id=run_id,
        tenant_id=tenant_id,
        project_id=project_id,
        trace_ids=trace_ids,
        event_count=len(rows),
    )


def _span_item(span: Mapping[str, Any]) -> dict[str, Any]:
    item = dict(span)
    item.setdefault("created_at", item.get("started_at") or datetime.now(UTC).isoformat())
    item.setdefault("id", item.get("span_id"))
    item.setdefault("resource_id", item.get("trace_id"))
    item.setdefault("content_included", False)
    assert_no_sensitive_payload(item)
    return item


def _assert_project_scope(scope: ResourceScope) -> None:
    if not scope.tenant_id or not scope.project_id:
        raise ScopeContractError("TRACE_QUERY_PROJECT_SCOPE_REQUIRED", "trace query requires tenant and project scope", status_code=422)


def _item_matches_scope(item: Mapping[str, Any], scope: ResourceScope) -> bool:
    for key, expected in (("tenant_id", scope.tenant_id), ("project_id", scope.project_id), ("agent_id", scope.agent_id), ("environment_id", scope.environment_id)):
        if expected and item.get(key) and str(item[key]) != str(expected):
            return False
    return True
