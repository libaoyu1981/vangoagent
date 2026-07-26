from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.gateway.action_registry import (
    ActionDefinition,
    ActionRegistry,
    ActionRegistryError,
    RiskClass,
    SideEffectClass,
    build_default_p10_action_registry,
)
from app.gateway.authorization import AuthorizationError, AuthorizationService, assert_requested_scope_subset
from app.gateway.identity_context import (
    CapabilityGrant,
    CredentialType,
    DeploymentMode,
    IdentityContext,
    IdentityContractError,
    ProjectMembership,
    SubjectType,
    TenantMembership,
    TenantSource,
    build_identity_context_from_legacy_identity,
)
from app.gateway.legacy_scope_adapter import (
    LegacyScopeAdapterError,
    LegacyScopeInput,
    LegacyUsageRecorder,
    canonicalize_legacy_scope,
)
from app.gateway.resource_scope import (
    EnvironmentMode,
    QueryContext,
    ResourceDto,
    ResourceScope,
    ScopeContractError,
    ScopeLevel,
    VersionSelector,
)
from vango_harness.context import Identity


def _identity(*, capabilities: tuple[str, ...] = ("automation.job.request_disable",)) -> IdentityContext:
    now = datetime.now(UTC)
    grants = tuple(CapabilityGrant(code=code, version="cap-v1") for code in capabilities)
    return IdentityContext(
        subject_id="user-1",
        subject_type=SubjectType.HUMAN,
        tenant_memberships=(
            TenantMembership(
                tenant_id="tenant-a",
                source=TenantSource.CLAIM,
                version="m-v1",
                roles=("admin",),
                capabilities=grants,
            ),
        ),
        project_memberships=(
            ProjectMembership(
                tenant_id="tenant-a",
                project_id="project-biao",
                version="m-v1",
                role_bundles=("admin",),
                capabilities=grants,
                environment_ids=("env-prod",),
            ),
        ),
        role_capability_version="cap-v1",
        credential_type=CredentialType.BEARER_TOKEN,
        credential_id="cred-1",
        authn_assurance="aal1",
        session_id="session-1",
        issued_at=now,
        expires_at=now + timedelta(hours=1),
    )


def _automation_scope(*, project_id: str = "project-biao", environment_id: str | None = "env-prod") -> ResourceScope:
    return ResourceScope(
        scope_level=ScopeLevel.PROJECT,
        tenant_id="tenant-a",
        project_id=project_id,
        environment_id=environment_id,
        resource_type="automation_job",
        resource_id="job-1",
    )


def test_identity_context_allows_config_tenant_only_in_explicit_single_tenant_mode() -> None:
    legacy = Identity(
        user_id="alice",
        channel_user_id="alice",
        roles=["viewer"],
        permissions=["agent:biao:notice:search"],
        attrs={},
    )

    ctx = build_identity_context_from_legacy_identity(
        legacy,
        deployment_mode=DeploymentMode.SINGLE_TENANT_LOCAL,
        configured_tenant_id="tenant-local",
    )

    assert ctx.tenant_memberships[0].tenant_id == "tenant-local"
    assert ctx.tenant_memberships[0].source == TenantSource.CONFIG
    audit_payload = ctx.to_audit_public()
    assert "raw_token" not in audit_payload
    assert "authorization" not in str(audit_payload).lower()


def test_identity_context_fail_closes_multi_tenant_fallback_and_wildcard() -> None:
    no_tenant = Identity(
        user_id="alice",
        channel_user_id="alice",
        roles=["viewer"],
        permissions=["agent:biao:notice:search"],
        attrs={},
    )
    with pytest.raises(IdentityContractError, match="trusted tenant"):
        build_identity_context_from_legacy_identity(no_tenant, deployment_mode=DeploymentMode.MULTI_TENANT)

    config_tenant = Identity(
        user_id="alice",
        channel_user_id="alice",
        roles=["viewer"],
        permissions=["agent:biao:notice:search"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "config", "capability_version": "cap-v1"},
    )
    with pytest.raises(IdentityContractError) as exc:
        build_identity_context_from_legacy_identity(config_tenant, deployment_mode=DeploymentMode.MULTI_TENANT)
    assert exc.value.code == "CONFIG_TENANT_FALLBACK_FORBIDDEN"

    wildcard = Identity(
        user_id="alice",
        channel_user_id="alice",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "claim", "capability_version": "cap-v1"},
    )
    with pytest.raises(IdentityContractError) as wildcard_exc:
        build_identity_context_from_legacy_identity(wildcard, deployment_mode=DeploymentMode.PRODUCTION)
    assert wildcard_exc.value.code == "WILDCARD_HUMAN_FORBIDDEN"


def test_scope_environment_and_selector_conflicts_are_typed_fail_closed() -> None:
    scope = _automation_scope()
    scope.assert_environment_mode(EnvironmentMode.BINDING_REQUIRED, command_is_write=True)

    with pytest.raises(ScopeContractError) as missing_env:
        _automation_scope(environment_id=None).assert_environment_mode(EnvironmentMode.BINDING_REQUIRED)
    assert missing_env.value.code == "ENVIRONMENT_REQUIRED"

    with pytest.raises(ScopeContractError) as env_forbidden:
        _automation_scope().assert_environment_mode(EnvironmentMode.NONE)
    assert env_forbidden.value.code == "ENVIRONMENT_NOT_APPLICABLE"

    selector = VersionSelector(revision_id="rev-a", deployment_id="deploy-b")
    records = {
        "rev-a": ResourceScope(
            scope_level=ScopeLevel.AGENT,
            tenant_id="tenant-a",
            project_id="project-biao",
            agent_id="agent-a",
        ),
        "deploy-b": ResourceScope(
            scope_level=ScopeLevel.AGENT,
            tenant_id="tenant-a",
            project_id="project-other",
            agent_id="agent-a",
        ),
    }
    with pytest.raises(ScopeContractError) as selector_conflict:
        selector.assert_consistent(
            ResourceScope(
                scope_level=ScopeLevel.AGENT,
                tenant_id="tenant-a",
                project_id="project-biao",
                agent_id="agent-a",
            ),
            records,
        )
    assert selector_conflict.value.code == "VERSION_SELECTOR_CONFLICT"


def test_action_registry_rejects_duplicate_actions_and_role_authorization() -> None:
    ActionDefinition(
        code="demo.action.read",
        command="read",
        risk=RiskClass.R0,
        resource_type="demo",
        scope_level=ScopeLevel.PROJECT,
        required_capabilities=("demo.action.read",),
        side_effect=SideEffectClass.READ,
    )
    with pytest.raises(ActionRegistryError) as role_error:
        ActionDefinition(
            code="demo.action.write",
            command="write",
            risk=RiskClass.R3,
            resource_type="demo",
            scope_level=ScopeLevel.PROJECT,
            required_capabilities=("admin",),
            side_effect=SideEffectClass.WRITE,
        )
    assert role_error.value.code == "ROLE_USED_AS_CAPABILITY"

    duplicate = ActionDefinition(
        code="demo.action.read",
        command="read",
        risk=RiskClass.R0,
        resource_type="demo",
        scope_level=ScopeLevel.PROJECT,
        required_capabilities=("demo.action.read",),
    )
    registry = ActionRegistry([duplicate])
    with pytest.raises(ActionRegistryError) as duplicate_error:
        registry.register(duplicate)
    assert duplicate_error.value.code == "DUPLICATE_ACTION_CODE"


def test_authorize_before_read_never_loads_payload_for_unauthorized_scope() -> None:
    service = AuthorizationService(build_default_p10_action_registry())
    calls: list[str] = []

    decision = service.authorize_before_read(
        _identity(),
        "automation.job.request_disable",
        _automation_scope(project_id="project-other"),
        lambda: calls.append("read") or _automation_scope(project_id="project-other"),
    )

    assert decision.allowed is False
    assert decision.reason_code == "PROJECT_FORBIDDEN"
    assert calls == []


def test_authorize_before_read_asserts_object_scope_after_pre_read_gate() -> None:
    service = AuthorizationService(build_default_p10_action_registry())
    calls: list[str] = []

    decision = service.authorize_before_read(
        _identity(),
        "automation.job.request_disable",
        _automation_scope(),
        lambda: calls.append("read") or _automation_scope(project_id="project-other"),
    )

    assert calls == ["read"]
    assert decision.allowed is False
    assert decision.reason_code == "RESOURCE_SCOPE_MISMATCH"


def test_roles_do_not_authorize_without_capability_and_allowed_actions_are_server_side() -> None:
    service = AuthorizationService(build_default_p10_action_registry())
    subject = _identity(capabilities=())
    allowed, denied = service.allowed_actions_for_resource(subject, _automation_scope())

    assert allowed == ()
    assert denied["automation.job.request_disable"]["reason_code"] == "missing_capability"

    resource = ResourceDto(
        id="job-1",
        version=3,
        resource_scope=_automation_scope(),
        owner={"subject_id": "user-1"},
        status="active",
        allowed_actions=allowed,
        denied_actions=denied,
    ).public()

    assert resource["allowed_actions"] == []
    assert "automation.job.request_disable" in resource["denied_actions"]


def test_requested_scope_arrays_and_cache_keys_are_bound_to_subject_scope_selector_and_query() -> None:
    subject = _identity()
    assert_requested_scope_subset(subject, tenant_ids=("tenant-a",), project_ids=("project-biao",))
    with pytest.raises(AuthorizationError) as wildcard:
        assert_requested_scope_subset(subject, project_ids=("*",))
    assert wildcard.value.code == "SCOPE_WILDCARD_FORBIDDEN"

    query = QueryContext.from_mapping(
        {"filters": {"status": "active"}, "sort": ["-created_at", "id"], "limit": 50},
        allowed_filters={"status"},
        allowed_sort={"-created_at", "id"},
    )
    key_a = query.cache_key(
        subject_id=subject.subject_id,
        capability_version=subject.role_capability_version,
        scope=_automation_scope(),
        selector=VersionSelector(deployment_id="deploy-a"),
        resource_id="job-1",
    )
    key_b = query.cache_key(
        subject_id=subject.subject_id,
        capability_version=subject.role_capability_version,
        scope=_automation_scope(project_id="project-other"),
        selector=VersionSelector(deployment_id="deploy-a"),
        resource_id="job-1",
    )
    assert key_a != key_b


def test_legacy_adapter_canonicalizes_only_audited_mappings_and_records_deprecation() -> None:
    subject = _identity()
    recorder = LegacyUsageRecorder()

    result = canonicalize_legacy_scope(
        LegacyScopeInput(
            tenant_hint="tenant-a",
            project_hint="biao",
            profile_key="default",
            resource_type="automation_job",
            resource_id="job-1",
        ),
        subject=subject,
        deployment_mode=DeploymentMode.MULTI_TENANT,
        project_id_map={"biao": "project-biao"},
        profile_agent_map={"default": ("agent-biao", "rev-bootstrap")},
        recorder=recorder,
    )

    assert result.resource_scope.agent_id == "agent-biao"
    assert result.version_selector.revision_id == "rev-bootstrap"
    assert recorder.events[0]["project_id"] == "project-biao"

    with pytest.raises(LegacyScopeAdapterError) as unknown_project:
        canonicalize_legacy_scope(
            LegacyScopeInput(tenant_hint="tenant-a", project_hint="unknown"),
            subject=subject,
            deployment_mode=DeploymentMode.MULTI_TENANT,
            project_id_map={"biao": "project-biao"},
            profile_agent_map={},
        )
    assert unknown_project.value.code == "UNKNOWN_PROJECT"

    with pytest.raises(LegacyScopeAdapterError) as missing_tenant:
        canonicalize_legacy_scope(
            LegacyScopeInput(project_hint="biao"),
            subject=subject,
            deployment_mode=DeploymentMode.MULTI_TENANT,
            project_id_map={"biao": "project-biao"},
            profile_agent_map={},
        )
    assert missing_tenant.value.code == "TENANT_HINT_REQUIRED"
