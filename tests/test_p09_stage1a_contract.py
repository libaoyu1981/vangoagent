from __future__ import annotations

import copy
import re

import pytest
import yaml

import scripts.audit_p09_stage1a_contract as p09


def test_p09_static_contract_gate_is_current() -> None:
    report = p09.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["decision_count"] == 16
    assert report["summary"]["workspace_id_allowed"] is False
    assert report["summary"]["implementation_approved"] is True
    assert report["summary"]["p10_admission"] == "approved_for_p10_input"
    assert report["summary"]["openapi_path_count"] >= 8
    assert report["summary"]["schema_count"] >= len(p09.REQUIRED_SCHEMAS)


@pytest.mark.parametrize(
    ("decision_id", "required_term"),
    (("B-03", "no production backend write"), ("B-04", "no online judge"), ("B-08", "not production capacity commitments")),
)
def test_limited_b_decisions_require_explicit_non_production_scope(
    decision_id: str, required_term: str
) -> None:
    decision_log = p09.ADR_DECISION_LOG.read_text(encoding="utf-8")
    mutated = decision_log.replace(required_term, "scope_removed_for_test", 1)

    errors, _, _ = p09.audit_decision_log(mutated)

    assert any(
        decision_id in error and "limited non-production approval scope" in error
        for error in errors
    )


@pytest.mark.parametrize("decision_id", ("A-01", "B-01", "B-03"))
def test_decision_status_requires_exact_table_token(decision_id: str) -> None:
    decision_log = p09.ADR_DECISION_LOG.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"(?m)^(\|\s*{re.escape(decision_id)}\b[^|]*\|\s*)`{p09.APPROVED_STATUS}`"
    )
    mutated, replacements = pattern.subn(
        lambda match: f"{match.group(1)}`not_{p09.APPROVED_STATUS}`",
        decision_log,
        count=1,
    )
    assert replacements == 1

    errors, _, _ = p09.audit_decision_log(mutated)

    assert any(
        decision_id in error and p09.APPROVED_STATUS in error for error in errors
    )


def test_openapi_rejects_polymorphic_resource_path() -> None:
    doc = p09.load_openapi_doc()
    mutated = p09.clone_openapi_with_path(
        doc,
        "/v2/resources/{id}",
        {
            "get": {
                "operationId": "getForbiddenResource",
                "x-vango-scope-level": "project",
                "responses": {"200": {"description": "forbidden"}},
            }
        },
    )

    errors, _, _ = p09.audit_openapi_document(mutated, yaml.safe_dump(mutated, allow_unicode=True))

    assert any("forbidden polymorphic resource path" in error for error in errors)


def test_openapi_rejects_duplicate_action_code() -> None:
    doc = p09.load_openapi_doc()
    mutated = p09.clone_openapi_with_path(
        doc,
        "/v2/tenants/{tenant_id}/projects/{project_id}/automation/jobs/{job_id}:request-freeze",
        {
            "post": {
                "operationId": "requestFreezeJob",
                "x-vango-scope-level": "project",
                "x-vango-action-code": "automation.job.request_disable",
                "x-vango-command": "request-freeze",
                "responses": {"202": {"description": "accepted"}},
            }
        },
    )

    errors, _, _ = p09.audit_openapi_document(mutated, yaml.safe_dump(mutated, allow_unicode=True))

    assert any("duplicate action codes" in error for error in errors)


def test_openapi_rejects_request_body_resource_scope_authorization() -> None:
    doc = p09.load_openapi_doc()
    mutated = copy.deepcopy(doc)
    mutated["components"]["schemas"]["BadBodyScopeRequest"] = {
        "type": "object",
        "properties": {
            "resource_scope": {"$ref": "#/components/schemas/ResourceScope"},
            "reason": {"type": "string"},
        },
    }
    mutated = p09.clone_openapi_with_path(
        mutated,
        "/v2/tenants/{tenant_id}/projects/{project_id}/automation/jobs/{job_id}:request-start",
        {
            "post": {
                "operationId": "requestStartJob",
                "x-vango-scope-level": "project",
                "x-vango-action-code": "automation.job.request_start",
                "x-vango-command": "request-start",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/BadBodyScopeRequest"}
                        }
                    },
                },
                "responses": {"202": {"description": "accepted"}},
            }
        },
    )

    errors, _, _ = p09.audit_openapi_document(mutated, yaml.safe_dump(mutated, allow_unicode=True))

    assert any("request body resource_scope" in error for error in errors)
