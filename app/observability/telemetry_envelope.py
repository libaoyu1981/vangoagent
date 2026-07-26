from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping

from .telemetry_redaction import validate_attribute_payload
from .telemetry_schema import ExecutionContextType, SCHEMA_VERSION, SpanKind


@dataclass(frozen=True)
class TelemetryEnvelope:
    tenant_id: str
    project_id: str
    run_id: str
    trace_id: str
    span_id: str
    execution_context_type: ExecutionContextType
    span_kind: SpanKind
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    environment_id: str | None = None
    agent_id: str | None = None
    revision_id: str | None = None
    evaluated_artifact_ref: str | None = None
    parent_span_id: str | None = None
    link_span_ids: tuple[str, ...] = ()
    endpoint_id: str | None = None
    deployment_id: str | None = None
    session_id: str | None = None
    shadow_replay: bool = False
    attributes: Mapping[str, Any] = field(default_factory=dict)
    metric_labels: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def validate(self) -> list[str]:
        errors: list[str] = []
        for field_name in ("tenant_id", "project_id", "run_id", "trace_id", "span_id"):
            if not str(getattr(self, field_name, "") or "").strip():
                errors.append(f"missing_required:{field_name}")
        if not self.timestamp.tzinfo:
            errors.append("timestamp_must_be_timezone_aware")
        if self.execution_context_type == ExecutionContextType.ENDPOINT_REQUEST:
            if not self.endpoint_id:
                errors.append("endpoint_request_requires:endpoint_id")
            if not self.deployment_id:
                errors.append("endpoint_request_requires:deployment_id")
        elif self.endpoint_id or self.deployment_id:
            errors.append("endpoint_or_deployment_fabricated_for_non_endpoint_context")
        if self.execution_context_type in {
            ExecutionContextType.BACKGROUND_JOB,
            ExecutionContextType.WEBHOOK,
            ExecutionContextType.SCHEDULED_AUTOMATION,
            ExecutionContextType.IM_DISPATCH,
            ExecutionContextType.OFFLINE_EVAL,
            ExecutionContextType.MIGRATION_REPLAY,
            ExecutionContextType.LOCAL_DEV,
        } and self.session_id:
            errors.append("session_id_not_applicable_for_context")
        if self.execution_context_type == ExecutionContextType.SHADOW_REPLAY and not self.shadow_replay:
            errors.append("shadow_replay_context_requires_marker")
        if self.shadow_replay and self.execution_context_type != ExecutionContextType.SHADOW_REPLAY:
            errors.append("shadow_replay_marker_requires_shadow_context")
        if (self.agent_id and not self.revision_id) or (self.revision_id and not self.agent_id):
            errors.append("agent_and_revision_must_be_paired")
        if not ((self.agent_id and self.revision_id) or self.evaluated_artifact_ref):
            errors.append("agent_revision_or_evaluated_artifact_ref_required")
        if self.parent_span_id and self.parent_span_id == self.span_id:
            errors.append("parent_span_must_not_equal_span")
        if self.span_id in set(self.link_span_ids):
            errors.append("link_span_must_not_equal_span")
        errors.extend(validate_attribute_payload(self.attributes, metric_labels=self.metric_labels))
        return errors

    def to_attribute_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "vango.tenant.id": self.tenant_id,
            "vango.project.id": self.project_id,
            "vango.run.id": self.run_id,
            "vango.trace.id": self.trace_id,
            "vango.span.id": self.span_id,
            "vango.span.kind": self.span_kind.value,
            "vango.execution_context_type": self.execution_context_type.value,
            "vango.shadow_replay": self.shadow_replay,
            "vango.emitter.schema_version": self.schema_version,
        }
        optional = {
            "vango.environment.id": self.environment_id,
            "vango.agent.id": self.agent_id,
            "vango.revision.id": self.revision_id,
            "vango.endpoint.id": self.endpoint_id,
            "vango.deployment.id": self.deployment_id,
            "vango.parent_span.id": self.parent_span_id,
            "vango.link_span.ids": ",".join(self.link_span_ids) if self.link_span_ids else None,
        }
        payload.update({key: value for key, value in optional.items() if value})
        payload.update(dict(self.attributes))
        return payload
