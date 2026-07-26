from __future__ import annotations

from enum import StrEnum

SCHEMA_SPIKE_ONLY = True
PRODUCTION_DOUBLE_SEND_ALLOWED = False
PRODUCTION_BACKEND_WRITES_ALLOWED = False
RUN_EVENTS_REMAINS_AUTHORITATIVE = True

SCHEMA_VERSION = "cpv2-p18-r1-nonprod-v1"
OTEL_GENAI_SEMCONV_SOURCE = "open-telemetry/semantic-conventions-genai"
OTEL_GENAI_SEMCONV_REF = "63f8200eee093730ce845d26ce2aafb621b0807e"
OTEL_CORE_SEMCONV_COMPAT = "1.43.0"
OTEL_GENAI_SEMCONV_STATUS = "owner_approved_snapshot"
VANGO_NAMESPACE = "vango"


class ExecutionContextType(StrEnum):
    ENDPOINT_REQUEST = "endpoint_request"
    PLAYGROUND = "playground"
    OFFLINE_EVAL = "offline_eval"
    BACKGROUND_JOB = "background_job"
    WEBHOOK = "webhook"
    SCHEDULED_AUTOMATION = "scheduled_automation"
    IM_DISPATCH = "im_dispatch"
    SHADOW_REPLAY = "shadow_replay"
    MIGRATION_REPLAY = "migration_replay"
    LOCAL_DEV = "local_dev"


class SpanKind(StrEnum):
    AGENT = "agent"
    MODEL = "model"
    TOOL = "tool"
    MCP = "mcp"
    RAG = "rag"
    HANDOFF = "handoff"
    GUARDRAIL = "guardrail"


class CoverageState(StrEnum):
    NO_TELEMETRY = "no_telemetry"
    PARTIAL = "partial"
    DROPPED = "dropped"
    UNSUPPORTED = "unsupported"
    CAPTURED = "captured"


ALLOWED_OTEL_GENAI_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.response.finish_reasons",
        "gen_ai.response.time_to_first_chunk",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "gen_ai.usage.cache_read.input_tokens",
        "gen_ai.usage.cache_creation.input_tokens",
        "gen_ai.usage.reasoning.output_tokens",
        "gen_ai.tool.name",
        "gen_ai.tool.type",
        "gen_ai.tool.call.id",
        "gen_ai.data_source.id",
        "gen_ai.evaluation.name",
        "gen_ai.evaluation.score.label",
        "gen_ai.evaluation.score.value",
    }
)

ALLOWED_VANGO_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "vango.tenant.id",
        "vango.project.id",
        "vango.environment.id",
        "vango.agent.id",
        "vango.revision.id",
        "vango.endpoint.id",
        "vango.deployment.id",
        "vango.run.id",
        "vango.trace.id",
        "vango.span.id",
        "vango.parent_span.id",
        "vango.link_span.ids",
        "vango.span.kind",
        "vango.execution_context_type",
        "vango.shadow_replay",
        "vango.knowledge.id",
        "vango.knowledge.version",
        "vango.memory.namespace",
        "vango.tool.id",
        "vango.tool.version",
        "vango.mcp.server.id",
        "vango.mcp.tool.id",
        "vango.policy.id",
        "vango.policy.version",
        "vango.eval.result",
        "vango.cost.currency",
        "vango.cost.estimated_minor_units",
        "vango.emitter.schema_version",
        "vango.emitter.coverage_state",
    }
)

ALLOWED_CONTENT_REFERENCE_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "vango.content_ref.id",
        "vango.content_ref.classification",
        "vango.content_ref.retention_policy",
        "vango.content_ref.residency",
    }
)

ALLOWED_LOW_CARDINALITY_METRIC_LABELS: frozenset[str] = frozenset(
    {
        "span_kind",
        "execution_context_type",
        "coverage_state",
        "schema_version",
        "backend_kind",
        "queue_state",
        "error_type",
    }
)

FORBIDDEN_ATTRIBUTE_KEY_FRAGMENTS: tuple[str, ...] = (
    "prompt",
    "response_text",
    "completion",
    "tool_args",
    "tool_result",
    "rag_chunk",
    "retrieval_query",
    "im_message",
    "message_body",
    "pii",
    "secret",
    "token",
    "credential",
    "password",
    "internal_path",
    "provider_private_id",
    "raw_provider",
    "body",
    "raw",
    "full_url",
)

HIGH_CARDINALITY_LABEL_KEYS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "project_id",
        "user_id",
        "subject_id",
        "session_id",
        "request_id",
        "trace_id",
        "span_id",
        "run_id",
        "email",
        "phone",
    }
)


def allowed_attribute_keys(*, include_content_ref: bool = True) -> frozenset[str]:
    keys = ALLOWED_OTEL_GENAI_ATTRIBUTES | ALLOWED_VANGO_ATTRIBUTES
    if include_content_ref:
        keys |= ALLOWED_CONTENT_REFERENCE_ATTRIBUTES
    return frozenset(keys)
