from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

import app.workspaces as workspaces
from app.persistence.workspace_sqlite_repo import (
    SQLiteWorkspaceControlRepository,
)
from app.workspaces.bootstrap import (
    COMMUNITY_BOOTSTRAP_TENANT_ID,
    CommunityWorkspaceRuntime,
    build_community_workspace_runtime,
)
from app.workspaces.contracts import (
    ActorContext,
    WorkspaceBootstrapResult,
    WorkspaceControlError,
)
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_UNTRUSTED,
    WorkspaceDescriptorScope,
    WorkspaceStateAuthority,
    WorkspaceStateError,
    require_workspace_descriptor_scope,
    require_workspace_state_authority,
)


def _bootstrapped_runtime(
    tmp_path: Path,
) -> tuple[
    CommunityWorkspaceRuntime,
    SQLiteWorkspaceControlRepository,
    ActorContext,
    WorkspaceBootstrapResult,
]:
    repository = SQLiteWorkspaceControlRepository(tmp_path / "workspace-control.db")
    runtime = build_community_workspace_runtime(
        repository=repository,
        config={"yudao": {"auth_mode": "mock"}},
        edition="community",
        runtime_profile_projects={"crm": "crm", "erp": "erp", "mall": "mall"},
        runtime_enabled_profile_keys=("crm", "erp", "mall"),
    )
    result = runtime.bootstrap()
    assert result is not None
    actor = ActorContext(
        tenant_id=COMMUNITY_BOOTSTRAP_TENANT_ID,
        subject_id="authority-runtime-test",
    )
    return runtime, repository, actor, result


def _authority_locator(authority: WorkspaceStateAuthority) -> dict[str, Any]:
    return {
        **authority.binding.model_dump(),
        "workspace_version": authority.workspace_version,
        "agent_instance_version": authority.agent_instance_version,
    }


def test_workspace_package_exports_authority_contracts() -> None:
    assert workspaces.WorkspaceStateAuthority is WorkspaceStateAuthority
    assert workspaces.WorkspaceDescriptorScope is WorkspaceDescriptorScope


def test_resolve_enabled_authority_uses_one_snapshot_and_carries_versions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, _, actor, result = _bootstrapped_runtime(tmp_path)
    original_validated_state = runtime._validated_state
    calls: list[tuple[ActorContext, dict[str, Any]]] = []

    def counted_validated_state(
        observed_actor: ActorContext,
        **kwargs: Any,
    ):
        calls.append((observed_actor, kwargs))
        return original_validated_state(observed_actor, **kwargs)

    monkeypatch.setattr(runtime, "_validated_state", counted_validated_state)

    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    crm = next(item for item in result.agent_instances if item.profile_key == "crm")

    assert len(calls) == 1
    assert calls[0] == ((actor, {"deep_integrity": False}))
    assert authority.runtime_trusted is True
    assert authority.binding.runtime_trusted is True
    assert authority.workspace_version == result.workspace.version
    assert authority.agent_instance_version == crm.version
    assert authority.agent_enabled is True
    snapshot = require_workspace_state_authority(authority)
    assert snapshot.authority_proof is authority
    assert snapshot.binding_proof is authority.binding


def test_legacy_resolve_enabled_binding_remains_trusted_and_single_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    original_validated_state = runtime._validated_state
    calls = 0

    def counted_validated_state(
        observed_actor: ActorContext,
        **kwargs: Any,
    ):
        nonlocal calls
        calls += 1
        return original_validated_state(observed_actor, **kwargs)

    monkeypatch.setattr(runtime, "_validated_state", counted_validated_state)

    binding = runtime.resolve_enabled_binding(
        actor,
        project_id="crm",
        profile_key="crm",
    )

    assert calls == 1
    assert binding.runtime_trusted is True
    assert binding.project_id == "crm"
    assert binding.profile_key == "crm"


def test_revalidate_persisted_authority_returns_new_trusted_snapshot(
    tmp_path: Path,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )

    restored = runtime.revalidate_persisted_authority(**_authority_locator(authority))

    assert restored is not authority
    assert restored.binding is not authority.binding
    assert restored.binding.model_dump() == authority.binding.model_dump()
    assert restored.workspace_version == authority.workspace_version
    assert restored.agent_instance_version == authority.agent_instance_version
    assert restored.agent_enabled is True
    assert restored.runtime_trusted is True


def test_revalidate_authority_rejects_workspace_version_drift_but_legacy_binding_survives(
    tmp_path: Path,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    runtime.service_required().update_workspace(
        actor=actor,
        idempotency_key="authority-workspace-version-drift",
        workspace_id=authority.binding.workspace_id,
        name="Renamed Community Workspace",
        expected_version=authority.workspace_version,
    )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_authority(**_authority_locator(authority))

    assert caught.value.code == "WORKSPACE_AUTHORITY_VERSION_MISMATCH"
    assert authority.binding.workspace_id not in caught.value.message
    assert authority.binding.agent_instance_id not in caught.value.message
    legacy = runtime.revalidate_persisted_binding(**authority.binding.model_dump())
    assert legacy.runtime_trusted is True
    assert legacy.model_dump() == authority.binding.model_dump()


def test_revalidate_authority_rejects_enabled_agent_version_drift(
    tmp_path: Path,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    disabled = runtime.service_required().disable_agent(
        actor=actor,
        idempotency_key="authority-disable-for-version-drift",
        agent_instance_id=authority.binding.agent_instance_id,
        expected_version=authority.agent_instance_version,
    )
    runtime.service_required().enable_agent(
        actor=actor,
        idempotency_key="authority-enable-for-version-drift",
        workspace_id=authority.binding.workspace_id,
        profile_key=authority.binding.profile_key,
        expected_version=disabled.version,
    )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_authority(**_authority_locator(authority))

    assert caught.value.code == "WORKSPACE_AUTHORITY_VERSION_MISMATCH"
    assert authority.binding.workspace_id not in caught.value.message
    assert authority.binding.agent_instance_id not in caught.value.message


def test_revalidate_authority_rejects_disabled_agent_before_version_drift(
    tmp_path: Path,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    runtime.service_required().disable_agent(
        actor=actor,
        idempotency_key="authority-disable-before-revalidation",
        agent_instance_id=authority.binding.agent_instance_id,
        expected_version=authority.agent_instance_version,
    )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_authority(**_authority_locator(authority))

    assert caught.value.code == "COMMUNITY_AGENT_INSTANCE_DISABLED"
    assert authority.binding.workspace_id not in caught.value.message
    assert authority.binding.agent_instance_id not in caught.value.message


@pytest.mark.parametrize(
    "field_name",
    (
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project_id",
        "profile_key",
        "agent_instance_id",
    ),
)
def test_revalidate_authority_rejects_each_locator_mismatch(
    tmp_path: Path,
    field_name: str,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    locator = _authority_locator(authority)
    locator[field_name] = f"{locator[field_name]}-tampered"

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_authority(**locator)

    assert caught.value.code == "WORKSPACE_BINDING_LOCATOR_MISMATCH"
    assert authority.binding.workspace_id not in caught.value.message
    assert authority.binding.agent_instance_id not in caught.value.message


@pytest.mark.parametrize(
    ("field_name", "invalid_version"),
    (
        ("workspace_version", 0),
        ("workspace_version", -1),
        ("workspace_version", True),
        ("workspace_version", "1"),
        ("agent_instance_version", 0),
        ("agent_instance_version", -1),
        ("agent_instance_version", True),
        ("agent_instance_version", "1"),
    ),
)
def test_revalidate_authority_rejects_invalid_versions_before_state_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field_name: str,
    invalid_version: object,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    locator = _authority_locator(authority)
    locator[field_name] = invalid_version

    def state_read_must_not_run(*args: Any, **kwargs: Any):
        raise AssertionError("invalid authority version reached persistent state")

    monkeypatch.setattr(runtime, "_validated_state", state_read_must_not_run)

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.revalidate_persisted_authority(**locator)

    assert caught.value.code == "WORKSPACE_AUTHORITY_VERSION_INVALID"
    assert authority.binding.workspace_id not in caught.value.message
    assert authority.binding.agent_instance_id not in caught.value.message


def test_descriptor_scope_is_trusted_payload_free_and_uses_one_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, repository, actor, result = _bootstrapped_runtime(tmp_path)
    original_validated_state = runtime._validated_state
    calls = 0

    def counted_validated_state(
        observed_actor: ActorContext,
        **kwargs: Any,
    ):
        nonlocal calls
        calls += 1
        return original_validated_state(observed_actor, **kwargs)

    monkeypatch.setattr(runtime, "_validated_state", counted_validated_state)

    scope = runtime.resolve_descriptor_scope(actor)
    quota = repository.get_quota()
    assert quota is not None

    assert calls == 1
    assert asdict(scope) == {
        "installation_scope_id": quota.installation_scope_id,
        "tenant_id": result.workspace.tenant_id,
        "workspace_id": result.workspace.workspace_id,
    }
    assert scope.runtime_trusted is True
    assert scope.content_read_allowed is False
    assert scope.mutation_allowed is False
    snapshot = require_workspace_descriptor_scope(scope)
    assert snapshot.descriptor_proof is scope
    assert not hasattr(scope, "project_id")
    assert not hasattr(scope, "profile_key")
    assert not hasattr(scope, "agent_instance_id")


def test_ordinary_authority_and_descriptor_scope_cannot_gain_privilege(
    tmp_path: Path,
) -> None:
    runtime, _, actor, _ = _bootstrapped_runtime(tmp_path)
    trusted_authority = runtime.resolve_enabled_authority(
        actor,
        project_id="crm",
        profile_key="crm",
    )
    trusted_scope = runtime.resolve_descriptor_scope(actor)
    ordinary_authority = WorkspaceStateAuthority(
        binding=trusted_authority.binding,
        workspace_version=trusted_authority.workspace_version,
        agent_instance_version=trusted_authority.agent_instance_version,
        agent_enabled=True,
    )
    ordinary_scope = WorkspaceDescriptorScope(**asdict(trusted_scope))

    assert ordinary_authority.runtime_trusted is False
    assert ordinary_scope.runtime_trusted is False
    with pytest.raises(WorkspaceStateError) as authority_error:
        require_workspace_state_authority(ordinary_authority)
    with pytest.raises(WorkspaceStateError) as scope_error:
        require_workspace_descriptor_scope(ordinary_scope)
    assert authority_error.value.code == WORKSPACE_BINDING_UNTRUSTED
    assert scope_error.value.code == WORKSPACE_BINDING_UNTRUSTED


def test_cross_tenant_descriptor_scope_is_rejected_before_repository_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, repository, _, _ = _bootstrapped_runtime(tmp_path)

    def repository_read_must_not_run(*args: Any, **kwargs: Any):
        raise AssertionError("cross-tenant descriptor reached repository state")

    for method_name in (
        "get_quota",
        "get_workspace",
        "list_workspaces",
        "list_agent_instances",
    ):
        monkeypatch.setattr(
            repository,
            method_name,
            repository_read_must_not_run,
        )

    with pytest.raises(WorkspaceControlError) as caught:
        runtime.resolve_descriptor_scope(
            ActorContext(
                tenant_id="another-tenant",
                subject_id="cross-tenant-descriptor-test",
            )
        )

    assert caught.value.code == "WORKSPACE_NOT_FOUND"


def test_enterprise_runtime_cannot_mint_community_authority_or_scope() -> None:
    runtime = build_community_workspace_runtime(
        repository=None,
        config={},
        edition="enterprise",
        runtime_profile_projects={},
        runtime_enabled_profile_keys=(),
    )
    actor = ActorContext(tenant_id="tenant-a", subject_id="enterprise-test")
    locator = {
        "installation_scope_id": "installation-a",
        "tenant_id": "tenant-a",
        "workspace_id": "workspace-a",
        "project_id": "crm",
        "profile_key": "crm",
        "agent_instance_id": "agent-a",
        "workspace_version": 1,
        "agent_instance_version": 1,
    }

    assert runtime.bootstrap() is None
    with pytest.raises(WorkspaceControlError) as resolve_error:
        runtime.resolve_enabled_authority(
            actor,
            project_id="crm",
            profile_key="crm",
        )
    with pytest.raises(WorkspaceControlError) as descriptor_error:
        runtime.resolve_descriptor_scope(actor)
    with pytest.raises(WorkspaceControlError) as revalidate_error:
        runtime.revalidate_persisted_authority(**locator)

    assert resolve_error.value.code == "COMMUNITY_WORKSPACE_RUNTIME_DISABLED"
    assert descriptor_error.value.code == "COMMUNITY_WORKSPACE_RUNTIME_DISABLED"
    assert revalidate_error.value.code == "COMMUNITY_WORKSPACE_RUNTIME_DISABLED"
