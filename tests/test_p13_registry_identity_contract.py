from __future__ import annotations

import pytest

from app.control_registry import ImportDisposition, build_import_preview
from app.gateway.resource_scope import EnvironmentMode
from app.persistence.agent_registry import (
    AgentRecord,
    AgentRegistryError,
    InMemoryAgentRegistry,
    bootstrap_revision,
)
from app.persistence.deployment_registry import (
    DeploymentRecord,
    DeploymentRegistryError,
    EndpointRecord,
    TrafficPolicyRecord,
)
from app.persistence.environment_registry import (
    EnvironmentBinding,
    EnvironmentRecord,
    EnvironmentRegistryError,
    InMemoryEnvironmentRegistry,
)
from app.persistence.project_registry import InMemoryProjectRegistry, ProjectRecord, ProjectRegistryError
from app.projects.base import ProjectRegistry as RuntimeProjectRegistry


def test_project_registry_is_not_runtime_project_registry_and_forbids_workspace_id() -> None:
    registry = InMemoryProjectRegistry()
    assert not isinstance(registry, RuntimeProjectRegistry)
    assert registry.new_write_enabled is False
    assert registry.new_read_enabled is False

    record = ProjectRecord.build(
        project_id="project-biao",
        tenant_id="tenant-a",
        owner_subject_id="owner-1",
        legacy_project_key="biao",
        memberships_ref="membership-v1",
        provenance={"source": "fixture", "created_by_operation": "op-1", "audit_ref": "audit-1"},
        aliases=("biao-legacy",),
    )
    registry.add_preview(record)
    assert registry.resolve_alias("biao").project_id == "project-biao"
    assert registry.resolve_alias("biao-legacy").project_id == "project-biao"

    with pytest.raises(ProjectRegistryError) as workspace:
        ProjectRecord.build(
            project_id="project-x",
            tenant_id="tenant-a",
            owner_subject_id="owner-1",
            legacy_project_key="x",
            memberships_ref="membership-v1",
            provenance={"workspace_id": "ws-1"},
        )
    assert workspace.value.code == "WORKSPACE_ID_FORBIDDEN"


def test_import_preview_buckets_and_dry_run_no_authoritative_write() -> None:
    report = build_import_preview(
        project_sources=(
            {
                "legacy_project_key": "biao",
                "tenant_id": "tenant-a",
                "owner_subject_id": "owner-1",
                "aliases": ["biao-old"],
            },
            {"legacy_project_key": "unknown", "tenant_id": "tenant-a", "owner_subject_id": "owner-1"},
            {"legacy_project_key": "dirty", "tenant_id": "", "owner_subject_id": ""},
        ),
        profile_sources=(
            {"profile_key": "default", "tenant_id": "tenant-a", "project_id": "project-biao"},
            {"profile_key": "orphan", "tenant_id": "", "project_id": ""},
        ),
        approved_project_id_map={"biao": "project-biao"},
        approved_profile_agent_map={"default": ("agent-biao", "rev-bootstrap")},
        created_by_operation="op-1",
        audit_ref="audit-1",
    )
    public = report.public()

    assert public["write_performed"] is False
    assert public["registry_new_write_enabled"] is False
    assert public["registry_new_read_enabled"] is False
    assert public["counts"][ImportDisposition.MAPPABLE.value] == 2
    assert public["counts"][ImportDisposition.BLOCKED.value] == 1
    assert public["counts"][ImportDisposition.QUARANTINE.value] == 2
    assert "project_id" in public["items"][0]["mapping"]["mapping_type"]
    assert public["items"][0]["mapping"]["created_by_operation"] == "op-1"
    assert public["items"][0]["mapping"]["audit_ref"] == "audit-1"


def test_unknown_display_name_slug_or_profile_is_not_guessed() -> None:
    report = build_import_preview(
        project_sources=(
            {
                "legacy_project_key": "pretty-display-name",
                "slug": "biao",
                "tenant_id": "tenant-a",
                "owner_subject_id": "owner-1",
            },
        ),
        profile_sources=({"profile_key": "friendly-profile-name", "tenant_id": "tenant-a", "project_id": "project-biao"},),
        approved_project_id_map={},
        approved_profile_agent_map={},
        created_by_operation="op-1",
        audit_ref="audit-1",
    )

    dispositions = [item["disposition"] for item in report.public()["items"]]
    assert dispositions == ["blocked", "blocked"]


def test_environment_binding_requires_explicit_environment_and_forbids_empty_shared_write() -> None:
    registry = InMemoryEnvironmentRegistry()
    env = registry.add_environment(
        EnvironmentRecord(environment_id="env-prod", tenant_id="tenant-a", project_id="project-biao", name="prod")
    )
    binding = registry.add_binding(
        EnvironmentBinding(
            binding_id="bind-1",
            tenant_id="tenant-a",
            project_id="project-biao",
            environment_id=env.environment_id,
            environment_mode=EnvironmentMode.BINDING_REQUIRED,
            tool_versions={"tool-a": "v1"},
            mcp_versions={},
            model_versions={},
            knowledge_snapshots={"knowledge-a": "snapshot-1"},
            memory_namespaces={"agent-biao": "tenant-a/project-biao/env-prod/agent-biao"},
            policy_versions={},
            secret_refs={"provider": "secret-ref-1"},
            network_grants={"provider": "egress-grant-1"},
        )
    )
    assert binding.public()["secret_ref_count"] == 1
    assert binding.public()["environment_mode"] == "binding_required"

    with pytest.raises(EnvironmentRegistryError) as missing_env:
        EnvironmentBinding(
            binding_id="bind-2",
            tenant_id="tenant-a",
            project_id="project-biao",
            environment_id=None,
            environment_mode=EnvironmentMode.BINDING_REQUIRED,
            tool_versions={},
            mcp_versions={},
            model_versions={},
            knowledge_snapshots={},
            memory_namespaces={},
            policy_versions={},
            secret_refs={},
            network_grants={},
        )
    assert missing_env.value.code == "ENVIRONMENT_REQUIRED"


def test_agent_bootstrap_revision_requires_approved_profile_mapping_and_is_immutable() -> None:
    registry = InMemoryAgentRegistry()
    registry.add_agent(
        AgentRecord(
            agent_id="agent-biao",
            tenant_id="tenant-a",
            project_id="project-biao",
            owner_subject_id="owner-1",
            profile_key="default",
        )
    )
    revision = bootstrap_revision(
        profile_key="default",
        agent_id="agent-biao",
        revision_id="rev-bootstrap",
        tenant_id="tenant-a",
        project_id="project-biao",
        config_payload={"model": "demo", "tools": ["notice_search"]},
        created_by_operation="op-1",
        audit_ref="audit-1",
    )
    registry.add_revision(revision)
    assert revision.public()["immutable"] is True
    assert revision.public()["bootstrap_revision"] is True
    assert revision.public()["provenance"]["created_by_operation"] == "op-1"

    with pytest.raises(AgentRegistryError) as mapping_missing:
        bootstrap_revision(
            profile_key="default",
            agent_id="",
            revision_id="",
            tenant_id="tenant-a",
            project_id="project-biao",
            config_payload={},
            created_by_operation="op-1",
            audit_ref="audit-1",
        )
    assert mapping_missing.value.code == "APPROVED_PROFILE_MAPPING_REQUIRED"


def test_deployment_endpoint_and_traffic_policy_identity_without_execution() -> None:
    deployment = DeploymentRecord(
        deployment_id="deploy-1",
        tenant_id="tenant-a",
        project_id="project-biao",
        environment_id="env-prod",
        agent_id="agent-biao",
        revision_id="rev-bootstrap",
        manifest_checksum="sha256:manifest",
    )
    endpoint = EndpointRecord(
        endpoint_id="endpoint-1",
        tenant_id="tenant-a",
        project_id="project-biao",
        environment_id=deployment.environment_id,
        auth_policy_ref="auth-policy-1",
        region="cn-test",
    )
    policy = TrafficPolicyRecord(
        traffic_policy_id="tp-1",
        endpoint_id=endpoint.endpoint_id,
        deployment_weights=((deployment.deployment_id, 100),),
        version=1,
    )
    assert policy.public()["execution_enabled"] is False

    with pytest.raises(DeploymentRegistryError) as p25_boundary:
        TrafficPolicyRecord(
            traffic_policy_id="tp-2",
            endpoint_id=endpoint.endpoint_id,
            deployment_weights=((deployment.deployment_id, 100),),
            version=1,
            execution_enabled=True,
        )
    assert p25_boundary.value.code == "TRAFFIC_EXECUTION_FORBIDDEN"
