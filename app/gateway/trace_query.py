"""P22 Trace Query service proof.

No route is registered here.  ``control_v2_trace_query`` remains default-off
and production switching/raw reveal/Dataset write/Playground external send are
not allowed by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope, VersionSelector
from app.observability.trace_query import (
    DATASET_WRITE_ALLOWED,
    PLAYGROUND_EXTERNAL_SEND_ALLOWED,
    RAW_REVEAL_ALLOWED,
    TRACE_QUERY_CONTRACT_VERSION,
    HistoryQueryPolicy,
    QueryWindow,
    TailPolicy,
    TraceQueryContext,
    assert_tail_history_separated,
    content_policy,
    default_history_policy,
    default_tail_policy,
    safe_deep_link_params,
)
from app.persistence.list_contract import ListRequest
from app.persistence.trace_query_repo import InMemoryTraceQueryRepository
from app.persistence.trace_saved_view_repo import InMemoryTraceSavedViewRepository


CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED = False
PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED = False


@dataclass(frozen=True)
class TraceWorkbenchCapabilityMatrix:
    raw_reveal: str = "forbidden"
    export: str = "forbidden"
    dataset_write: str = "unsupported"
    playground_external_send: str = "unsupported"
    production_tail: str = "unsupported"

    def public(self) -> dict[str, str]:
        return {
            "raw_reveal": self.raw_reveal,
            "export": self.export,
            "dataset_write": self.dataset_write,
            "playground_external_send": self.playground_external_send,
            "production_tail": self.production_tail,
        }


@dataclass
class TraceQueryService:
    trace_repo: InMemoryTraceQueryRepository
    saved_views: InMemoryTraceSavedViewRepository
    tail_policy: TailPolicy = default_tail_policy()
    history_policy: HistoryQueryPolicy = default_history_policy()

    def __post_init__(self) -> None:
        assert_tail_history_separated(self.tail_policy, self.history_policy)

    def list_span_page(self, request: ListRequest) -> dict[str, Any]:
        envelope = self.trace_repo.list_spans(request)
        public = envelope.public()
        public["content_policy"] = content_policy()
        public["capabilities"] = TraceWorkbenchCapabilityMatrix().public()
        return public

    def build_workbench_context(
        self,
        *,
        scope: ResourceScope,
        selector: VersionSelector,
        window: QueryWindow,
        request_id: str,
        trace_id: str,
        coverage: float,
    ) -> dict[str, Any]:
        context = TraceQueryContext(
            resource_scope=scope,
            version_selector=selector,
            window=window,
            request_id=request_id,
            trace_id=trace_id,
            coverage=coverage,
        )
        return {
            **context.public_context(),
            "feature_flag": {
                "name": "control_v2_trace_query",
                "default_enabled": CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED,
                "production_switch_allowed": PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED,
            },
            "content_policy": content_policy(),
            "capabilities": TraceWorkbenchCapabilityMatrix().public(),
        }

    def safe_deep_link(self, params: Mapping[str, Any]) -> dict[str, str]:
        return safe_deep_link_params(params)


assert CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED is False
assert PRODUCTION_TRACE_QUERY_SWITCH_ALLOWED is False
assert RAW_REVEAL_ALLOWED is False
assert DATASET_WRITE_ALLOWED is False
assert PLAYGROUND_EXTERNAL_SEND_ALLOWED is False
assert TRACE_QUERY_CONTRACT_VERSION
