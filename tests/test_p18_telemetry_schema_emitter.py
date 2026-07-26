from __future__ import annotations

from datetime import UTC, datetime

from app.observability.runtime_emitter import EmitterConfig, RuntimeEmitterProof
from app.observability.telemetry_envelope import TelemetryEnvelope
from app.observability.telemetry_redaction import validate_attribute_payload
from app.observability.telemetry_schema import (
    ExecutionContextType,
    OTEL_CORE_SEMCONV_COMPAT,
    OTEL_GENAI_SEMCONV_REF,
    OTEL_GENAI_SEMCONV_SOURCE,
    OTEL_GENAI_SEMCONV_STATUS,
    PRODUCTION_BACKEND_WRITES_ALLOWED,
    PRODUCTION_DOUBLE_SEND_ALLOWED,
    RUN_EVENTS_REMAINS_AUTHORITATIVE,
    SCHEMA_VERSION,
    SCHEMA_SPIKE_ONLY,
    SpanKind,
)


def _valid_envelope(**overrides: object) -> TelemetryEnvelope:
    values = {
        "tenant_id": "tenant-1",
        "project_id": "project-1",
        "environment_id": "env-1",
        "agent_id": "agent-1",
        "revision_id": "rev-1",
        "run_id": "run-1",
        "trace_id": "trace-1",
        "span_id": "span-1",
        "execution_context_type": ExecutionContextType.ENDPOINT_REQUEST,
        "span_kind": SpanKind.MODEL,
        "endpoint_id": "endpoint-1",
        "deployment_id": "deployment-1",
        "session_id": "session-1",
        "timestamp": datetime.now(UTC),
        "attributes": {
            "gen_ai.operation.name": "chat",
            "gen_ai.usage.input_tokens": 3,
            "vango.emitter.schema_version": "cpv2-p18-r0-spike-v0",
        },
        "metric_labels": {
            "span_kind": "model",
            "execution_context_type": "endpoint_request",
            "coverage_state": "captured",
        },
    }
    values.update(overrides)
    return TelemetryEnvelope(**values)


def test_p18_schema_is_spike_only_and_keeps_run_events_authoritative() -> None:
    assert SCHEMA_SPIKE_ONLY is True
    assert PRODUCTION_DOUBLE_SEND_ALLOWED is False
    assert PRODUCTION_BACKEND_WRITES_ALLOWED is False
    assert RUN_EVENTS_REMAINS_AUTHORITATIVE is True
    assert SCHEMA_VERSION == "cpv2-p18-r1-nonprod-v1"
    assert OTEL_GENAI_SEMCONV_SOURCE == "open-telemetry/semantic-conventions-genai"
    assert OTEL_GENAI_SEMCONV_REF == "63f8200eee093730ce845d26ce2aafb621b0807e"
    assert OTEL_CORE_SEMCONV_COMPAT == "1.43.0"
    assert OTEL_GENAI_SEMCONV_STATUS == "owner_approved_snapshot"


def test_envelope_accepts_valid_endpoint_context() -> None:
    envelope = _valid_envelope()

    assert envelope.validate() == []
    payload = envelope.to_attribute_payload()
    assert payload["vango.tenant.id"] == "tenant-1"
    assert payload["vango.endpoint.id"] == "endpoint-1"
    assert "prompt" not in payload


def test_envelope_rejects_fabricated_endpoint_and_session_context() -> None:
    envelope = _valid_envelope(
        execution_context_type=ExecutionContextType.WEBHOOK,
        endpoint_id="endpoint-should-not-exist",
        deployment_id="deployment-should-not-exist",
        session_id="session-should-not-exist",
    )

    errors = envelope.validate()
    assert "endpoint_or_deployment_fabricated_for_non_endpoint_context" in errors
    assert "session_id_not_applicable_for_context" in errors


def test_envelope_requires_shadow_marker_for_shadow_replay() -> None:
    envelope = _valid_envelope(
        execution_context_type=ExecutionContextType.SHADOW_REPLAY,
        endpoint_id=None,
        deployment_id=None,
        session_id=None,
        shadow_replay=False,
    )

    assert "shadow_replay_context_requires_marker" in envelope.validate()


def test_attribute_payload_rejects_sensitive_or_high_cardinality_fields() -> None:
    violations = validate_attribute_payload(
        {
            "gen_ai.operation.name": "chat",
            "prompt": "tell me a secret",
            "vango.content_ref.id": "content-ref-1",
            "vango.tool.id": "C:\\data\\secret.txt",
        },
        metric_labels={
            "span_kind": "model",
            "tenant_id": "tenant-1",
            "error_type": "Bearer abcdefghijklmnopqrstuvwxyz",
        },
    )

    assert "attribute_not_allowlisted:prompt" in violations
    assert "forbidden_attribute_key:prompt" in violations
    assert "forbidden_attribute_value:vango.tool.id" in violations
    assert "metric_label_not_allowlisted:tenant_id" in violations
    assert "high_cardinality_metric_label:tenant_id" in violations
    assert "forbidden_metric_label_value:error_type" in violations


def test_redaction_flags_expanded_secret_and_pii_shapes() -> None:
    samples = {
        "github_pat": "ghp_" + "A" * 36,
        "github_oauth": "gho_" + "b" * 36,
        "github_server": "ghs_" + "C" * 36,
        # 运行时拼接:redaction 正则须命中拼接后的完整形状,而仓库的
        # secret_leak_scan 按行静态扫描不应把测试样本当成真实泄露。
        "slack_token": "xoxb-" + "1234567890-abcdefghij",
        "google_api_key": "AIza" + "a" * 32,
        "gitlab_pat": "glpat-" + "a" * 20,
        "standalone_hex_secret": "0af7651916cd43dd8448eb211c80319c",
        "cn_national_id": "11010519491231002X",
        "e164_phone": "+4915112345678",
    }

    for label, value in samples.items():
        violations = validate_attribute_payload({"vango.tool.id": value})
        assert "forbidden_attribute_value:vango.tool.id" in violations, label


def test_trace_and_span_hex_ids_are_not_redacted_by_hex_secret_rule() -> None:
    trace_hex = "0af7651916cd43dd8448eb211c80319c"

    violations = validate_attribute_payload(
        {
            "vango.trace.id": trace_hex,
            "vango.span.id": "b7ad6b7169203331",
            "vango.parent_span.id": trace_hex,
            "vango.link_span.ids": [trace_hex, trace_hex],
            "vango.run.id": trace_hex,
        }
    )

    assert violations == []
    # The same hex blob under a non-ID key still counts as a secret shape.
    assert "forbidden_attribute_value:vango.tool.id" in validate_attribute_payload({"vango.tool.id": trace_hex})


def test_emitter_default_off_does_not_enqueue_or_send() -> None:
    emitter = RuntimeEmitterProof()

    result = emitter.emit(_valid_envelope())

    assert result.accepted is False
    assert result.reason == "feature_flag_disabled"
    assert result.queue_depth == 0
    assert emitter.flush_synthetic() == []


def test_emitter_queues_only_to_synthetic_sink_when_enabled() -> None:
    emitter = RuntimeEmitterProof(config=EmitterConfig(feature_flag_enabled=True, sample_rate=1.0, queue_limit=2))

    first = emitter.emit(_valid_envelope(span_id="span-1"))
    second = emitter.emit(_valid_envelope(span_id="span-2"))
    third = emitter.emit(_valid_envelope(span_id="span-3"))

    assert first.accepted is True
    assert second.accepted is True
    assert third.accepted is False
    assert third.reason == "queue_full"
    assert len(emitter.flush_synthetic()) == 2
    assert emitter.proof_metrics()["backend_kind"] == "synthetic_local_only"


def test_emitter_validation_failure_is_returned_not_raised() -> None:
    emitter = RuntimeEmitterProof(config=EmitterConfig(feature_flag_enabled=True, sample_rate=1.0))
    bad_envelope = _valid_envelope(attributes={"prompt": "raw body"})

    result = emitter.emit(bad_envelope)

    assert result.accepted is False
    assert "forbidden_attribute_key:prompt" in result.reason
    assert emitter.flush_synthetic() == []


def test_emitter_config_rejects_production_backend_or_double_send() -> None:
    config = EmitterConfig(feature_flag_enabled=True, sample_rate=1.0, backend_kind="otlp")

    assert "backend_must_be_synthetic_local_only" in config.validate()
