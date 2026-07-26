"""P05 run access descriptors and content access policy helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


RUN_CONTENT_CLASSIFICATION = "confidential"
RUN_WINDOW_ORDER = "seq_asc"
RUN_WINDOW_MAX = 500


@dataclass(frozen=True)
class RunAccessDescriptor:
    tenant_id: str
    run_id: str
    project: str
    owner_user_id: str
    event_count: int
    classification: str = RUN_CONTENT_CLASSIFICATION
    agent_profile: str | None = None
    request_id: str | None = None
    thread_id: str | None = None
    trace_id: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    integrity_error: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RunAccessDescriptor":
        return cls(
            tenant_id=str(value.get("tenant_id") or "default"),
            run_id=str(value.get("run_id") or ""),
            project=str(value.get("project") or ""),
            owner_user_id=str(value.get("owner_user_id") or ""),
            event_count=int(value.get("event_count") or 0),
            classification=str(value.get("classification") or RUN_CONTENT_CLASSIFICATION),
            agent_profile=str(value.get("agent_profile") or "") or None,
            request_id=str(value.get("request_id") or "") or None,
            thread_id=str(value.get("thread_id") or "") or None,
            trace_id=str(value.get("trace_id") or "") or None,
            started_at=str(value.get("started_at") or "") or None,
            updated_at=str(value.get("updated_at") or "") or None,
            integrity_error=str(value.get("integrity_error") or "") or None,
        )

    def public_scope(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "project": self.project,
            "run_id": self.run_id,
            "agent_profile": self.agent_profile,
            "classification": self.classification,
            "owner_present": bool(self.owner_user_id),
        }

    def public_summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "thread_id": self.thread_id,
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "project": self.project,
            "agent_profile": self.agent_profile,
            "classification": self.classification,
            "event_count": self.event_count,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "content_included": False,
        }


def content_access_policy() -> dict[str, Any]:
    return {
        "schema_version": "p05.content-access-policy.v1",
        "default_classification": RUN_CONTENT_CLASSIFICATION,
        "default_content_included": False,
        "reveal_enabled": False,
        "export_enabled": False,
        "requires_b02_signoff": True,
        "reveal_requirements": [
            "R1 capability",
            "reason",
            "second confirmation",
            "short TTL",
            "read audit",
        ],
        "raw_fields_closed": [
            "prompt",
            "response",
            "tool_args",
            "rag_chunk",
            "im_message",
            "artifact_body",
        ],
    }


def fixed_window(limit: int, returned: int, total: int) -> dict[str, Any]:
    return {
        "window_limit": limit,
        "window_order": RUN_WINDOW_ORDER,
        "returned": returned,
        "event_count": total,
        "truncated": total > returned,
        "cursor_approved": False,
    }
