from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.gateway.identity_context import (
    CapabilityGrant,
    CredentialType,
    IdentityContext,
    ProjectMembership,
    SubjectType,
    TenantMembership,
    TenantSource,
)
from app.gateway.workspace_portfolio import (
    PORTFOLIO_AUTHORITY,
    WorkspacePortfolioError,
    WorkspacePortfolioProof,
    p16_build_proof_has_no_chat_or_write_coupling,
)
from app.persistence.project_registry import InMemoryProjectRegistry, ProjectRecord


ROOT = Path(__file__).resolve().parents[1]


def _identity(*, project_id: str = "project-a") -> IdentityContext:
    now = datetime.now(UTC)
    grants = (
        CapabilityGrant(code="content.reveal.request", version="cap-v1"),
    )
    return IdentityContext(
        subject_id="user-a",
        subject_type=SubjectType.HUMAN,
        tenant_memberships=(
            TenantMembership(
                tenant_id="tenant-a",
                source=TenantSource.CLAIM,
                version="membership-v1",
                capabilities=grants,
            ),
        ),
        project_memberships=(
            ProjectMembership(
                tenant_id="tenant-a",
                project_id=project_id,
                version="membership-v1",
                capabilities=grants,
            ),
        ),
        role_capability_version="cap-v1",
        credential_type=CredentialType.BEARER_TOKEN,
        credential_id="cred-a",
        authn_assurance="aal1",
        session_id="session-a",
        issued_at=now,
        expires_at=now + timedelta(hours=1),
    )


def _project(project_id: str = "project-a", legacy_key: str = "biao", status: str = "active") -> ProjectRecord:
    return ProjectRecord.build(
        project_id=project_id,
        tenant_id="tenant-a",
        owner_subject_id="owner-a",
        legacy_project_key=legacy_key,
        memberships_ref="membership-ref-a",
        provenance={
            "source": "p13_registry_contract",
            "created_by_operation": "operation-a",
            "audit_ref": "audit-a",
        },
        aliases=(f"{legacy_key}-slug",),
        status=status,
        allowed_actions=("content.reveal.request",),
    )


def _proof() -> tuple[WorkspacePortfolioProof, ProjectRecord]:
    registry = InMemoryProjectRegistry()
    project = registry.add_preview(_project())
    registry.add_preview(_project(project_id="project-b", legacy_key="other"))
    return WorkspacePortfolioProof(registry), project


def test_p16_portfolio_uses_registry_authority_and_membership_scope() -> None:
    proof, _ = _proof()
    response = proof.build_portfolio(_identity(), tenant_id="tenant-a").public()

    assert response["authority"] == PORTFOLIO_AUTHORITY
    assert response["feature_flags"]["control_v2_enabled"] is False
    sections = {item["key"]: item for item in response["sections"]}
    assert set(sections) == {"needs_attention", "recent", "favorites", "all", "archived"}
    all_items = sections["all"]["items"]
    assert [item["project_id"] for item in all_items] == ["project-a"]
    assert all_items[0]["resource_scope"]["tenant_id"] == "tenant-a"
    assert all_items[0]["resource_scope"]["project_id"] == "project-a"
    assert "workspace_id" not in str(response)
    assert "router records" not in response["authority"]


def test_p16_portfolio_marks_unready_fields_without_fake_zero_or_no_alert() -> None:
    proof, project = _proof()
    shell = proof.project_shell(project).public()
    summary = proof.compatibility_summary(project).public()
    states = [item["state"] for item in shell["field_states"] + summary["states"]]

    assert "unsupported" in states
    assert "no_telemetry" in states
    assert "not_applicable" in states
    assert all(item["name"] != "platform totals" or item["state"] == "not_applicable" for item in shell["field_states"])
    assert "fake zero" not in str(shell).lower()
    assert "no-alert" not in str(summary).lower()


def test_p16_agent_shell_and_context_bar_do_not_claim_revision_endpoint_ready() -> None:
    proof, project = _proof()
    agent = proof.agent_shell(project, agent_id="agent-a").public()

    assert agent["AgentLifecycleShell"] is True
    assert agent["context_bar"]["project_id"] == "project-a"
    assert agent["context_bar"]["agent_id"] == "agent-a"
    assert agent["revision_state"]["state"] == "unsupported"
    assert agent["endpoint_state"]["state"] == "unsupported"


def test_p16_legacy_redirect_is_canonical_hash_replace_and_unknown_fails_closed() -> None:
    proof, _ = _proof()
    redirect = proof.legacy_redirect(legacy_project_key="biao", view="runs", filters={"state": "failed"}).public()

    assert redirect["legacy redirect"] is True
    assert redirect["replace"] is True
    assert redirect["hash_history"] is True
    assert redirect["target"] == "#/workspace/projects/project-a/control/runs"
    assert redirect["parsed_filter"] == {"state": "failed"}
    with pytest.raises(WorkspacePortfolioError) as exc:
        proof.legacy_redirect(legacy_project_key="unknown-slug")
    assert exc.value.code == "LEGACY_PROJECT_UNSUPPORTED"
    assert exc.value.status_code == 404


def test_p16_new_window_and_chat_write_boundaries_are_closed() -> None:
    proof, _ = _proof()
    policy = proof.new_window_policy()
    boundaries = p16_build_proof_has_no_chat_or_write_coupling()

    assert policy["rel"] == "noopener,noreferrer"
    assert policy["control_v2_enabled_default"] is False
    assert boundaries["Chat chunk dependency false"] is True
    assert boundaries["control_v2_commands_enabled"] is False
    assert boundaries["production_pilot_enabled"] is False
    assert boundaries["registry_new_write_enabled"] is False


def test_p16_frontend_build_proof_files_are_route_level_and_chat_free() -> None:
    workspace = ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "workspace-v2" / "index.ts"
    route = ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "routes" / "workspacePortfolio.ts"
    workspace_text = workspace.read_text(encoding="utf-8")
    route_text = route.read_text(encoding="utf-8")

    assert "P13 Registry / P15 Stage 1a approved read contract" in workspace_text
    assert "control_v2_enabled" in route_text
    assert "WorkspacePortfolioV2" in route_text
    assert "hash history" in route_text
    assert "useChatStream" not in workspace_text + route_text
    assert "src/views/superagent/chat" not in workspace_text + route_text
