from __future__ import annotations

import scripts.audit_p18_telemetry as p18


def _ready_report(**summary: object) -> dict[str, object]:
    base = {
        "implementation_allowed": True,
        "preflight_status": "ready_for_implementation",
        "ok": True,
    }
    base.update(summary)
    return {"summary": base}


def _blocked_report(status: str) -> dict[str, object]:
    return {
        "summary": {
            "implementation_allowed": False,
            "preflight_status": status,
            "ok": True,
        }
    }


def _approved_p09_text() -> str:
    return "\n".join(
        [
            "| B-03 Telemetry backend | `approved_for_implementation` | owner | input | P18 | ok |",
            "| B-04 Evaluation owner | `approved_for_implementation` | owner | input | P18 | ok |",
            "| B-07 retention | `approved_for_implementation` | owner | input | P18 | ok |",
            "| B-08 容量与成本包络 | `approved_for_implementation` | owner | input | P18 | ok |",
        ]
    )


def _complete_blocked_text() -> tuple[str, str]:
    sprint = """
preflight blocked
Do not wire a production runtime OTel emitter.
Only isolated schema/emitter proof modules may be created; they must not import or call production runtime paths.
Do not enable production double-send.
Do not freeze telemetry backend, store, collector, sampling, retention, data residency or unit-cost budget.
Do not migrate UsageFact authority or billing authority.
Do not copy prompt/response/tool args/RAG chunk/IM/message/body content into telemetry attributes or metric labels.
Do not use `100/1k/10k/100k` test points as real capacity targets.
Do not fabricate endpoint/deployment/session/environment relationships.
Do not treat dropped/unsupported/no_telemetry as zero.
Do not make emitter failure block the runtime.
endpoint_request playground offline_eval background_job webhook scheduled_automation im_dispatch shadow_replay migration_replay local_dev
CPU/memory latency event bytes cardinality sampling double-send backend lag unit cost Automatic stop thresholds
"""
    adr = """
OpenTelemetry GenAI semantic conventions
open-telemetry/semantic-conventions-genai
no GitHub releases or tags
Schema URL TODO
OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED
execution_context_type
agent model tool mcp rag handoff guardrail
Vango namespace allowlist
gen_ai.operation.name
gen_ai.usage.input_tokens
gen_ai.response.time_to_first_chunk
prompt response tool args RAG chunk IM message PII secret internal path
content_ref
feature flag default off
batch/queue/backpressure/drop/timeout
coverage/lag/error/overhead
run_events authoritative append
100/1k/10k/100k test points are only test points
tenant_id project_id environment_id agent_id revision_id evaluated_artifact_ref run_id trace_id span_id parent_span_id link_span_ids timestamp endpoint_id deployment_id session_id shadow_replay
"""
    return sprint, adr


def test_p18_preflight_is_blocked_until_telemetry_inputs_are_signed() -> None:
    report = p18.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["preflight_status"] == "ready_for_isolated_emitter_implementation"
    assert report["summary"]["implementation_allowed"] is True
    assert report["summary"]["schema_spike_allowed"] is True
    assert report["summary"]["production_double_send_allowed"] is False
    assert report["summary"]["runtime_file_count"] == 0
    assert report["summary"]["schema_spike_status"] == "schema_spike_present"
    assert report["summary"]["proof_file_count"] == report["summary"]["required_proof_file_count"] == 4
    assert report["summary"]["p10_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p13_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["p14_preflight_status"] == "ready_for_implementation"
    assert report["summary"]["b03_status"] == "approved_for_implementation"
    assert report["summary"]["b04_status"] == "approved_for_implementation"
    assert report["summary"]["b07_status"] == "approved_for_implementation"
    assert report["summary"]["b08_status"] == "approved_for_implementation"
    blocker_ids = {item["id"] for item in report["blockers"]}
    assert blocker_ids == set()


def test_p18_preflight_text_accepts_ready_inputs_and_signed_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P18_TELEMETRY_ADR_APPROVED_FOR_IMPLEMENTATION owner=Architecture/SRE
APPROVAL_CONFIRMED::OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED owner=Architecture/SRE
APPROVAL_CONFIRMED::B04_EVAL_OBSERVABILITY_INTERFACE_APPROVED owner=Product/Architecture
APPROVAL_CONFIRMED::P18_CAPACITY_BENCHMARK_APPROVED owner=Data/Finance/SRE
"""

    result = p18.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _approved_p09_text(),
        "all capacity fields approved",
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    assert result["preflight_status"] == "ready_for_isolated_emitter_implementation"
    assert result["implementation_allowed"] is True
    assert result["schema_spike_allowed"] is True
    assert result["production_double_send_allowed"] is False
    assert result["blockers"] == []


def test_p18_production_double_send_requires_extra_markers() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P18_TELEMETRY_ADR_APPROVED_FOR_IMPLEMENTATION owner=Architecture/SRE
APPROVAL_CONFIRMED::OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED owner=Architecture/SRE
APPROVAL_CONFIRMED::B04_EVAL_OBSERVABILITY_INTERFACE_APPROVED owner=Product/Architecture
APPROVAL_CONFIRMED::P18_CAPACITY_BENCHMARK_APPROVED owner=Data/Finance/SRE
APPROVAL_CONFIRMED::P14_CANONICAL_ID_MAP_READY owner=Data/SRE
APPROVAL_CONFIRMED::P18_PRODUCTION_DOUBLE_SEND_APPROVED owner=SRE/Security
"""

    result = p18.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _approved_p09_text(),
        "all capacity fields approved",
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    assert result["implementation_allowed"] is True
    assert result["production_double_send_allowed"] is True


def test_p18_approval_marker_rejects_placeholder_owner_inputs() -> None:
    sprint, adr = _complete_blocked_text()
    markers = """
APPROVAL_CONFIRMED::P18_TELEMETRY_ADR_APPROVED_FOR_IMPLEMENTATION owner=libaoyu
APPROVAL_CONFIRMED::OTEL_GENAI_SEMCONV_SNAPSHOT_APPROVED owner=libaoyu source=open-telemetry/semantic-conventions-genai ref=<commit-or-release> core_semconv_compat=<version>
APPROVAL_CONFIRMED::B04_EVAL_OBSERVABILITY_INTERFACE_APPROVED owner=libaoyu
APPROVAL_CONFIRMED::P18_CAPACITY_BENCHMARK_APPROVED owner=libaoyu
"""

    result = p18.audit_preflight_texts(
        sprint + markers,
        adr + markers,
        _approved_p09_text(),
        "all capacity fields approved",
        _ready_report(),
        _ready_report(),
        _ready_report(),
    )

    blocker_ids = {item["id"] for item in result["blockers"]}
    assert "OTEL_GENAI_VERSION" in blocker_ids
    assert result["implementation_allowed"] is False


def test_p18_preflight_requires_blocked_telemetry_terms_when_dependencies_missing() -> None:
    result = p18.audit_preflight_texts(
        "placeholder",
        "placeholder",
        "",
        "待测 待批准",
        _blocked_report("p10_blocked"),
        _blocked_report("p13_blocked"),
        _blocked_report("p14_blocked"),
    )

    assert result["preflight_status"] == "blocked_schema_spike_only"
    assert result["implementation_allowed"] is False
    assert any("preflight blocked" in error for error in result["errors"])
    assert any("stop-line constraint" in error for error in result["errors"])
    assert any("ADR missing terms" in error for error in result["errors"])
    assert any("envelope missing terms" in error for error in result["errors"])
    assert any("execution context missing terms" in error for error in result["errors"])
    assert any("capacity/cost missing terms" in error for error in result["errors"])


def test_p18_blocked_docs_are_sufficient_for_consistent_fail_closed_state() -> None:
    sprint, adr = _complete_blocked_text()

    result = p18.audit_preflight_texts(
        sprint,
        adr,
        "",
        "待测 待批准",
        _blocked_report("p10_blocked"),
        _blocked_report("p13_blocked"),
        _blocked_report("p14_blocked"),
    )

    assert result["preflight_status"] == "blocked_schema_spike_only"
    assert result["implementation_allowed"] is False
    assert result["errors"] == []
