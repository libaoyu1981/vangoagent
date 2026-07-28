from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError, fields
from typing import Any

import pytest

from app.persistence.agent_registry import AgentRecord
from app.persistence.project_registry import ProjectRecord, ProjectRegistryError
from app.persistence.workspace_repository import WorkspaceControlRepository
from app.workspaces.contracts import (
    COMMUNITY_PROFILE_KEYS,
    ActorContext,
    AgentCatalogEntry,
    AgentCatalogPolicy,
    AgentInstanceRecord,
    AgentInstanceStatus,
    CreateWorkspaceCommand,
    DisableAgentCommand,
    EditionQuotaRecord,
    EditionQuotaSnapshot,
    EnableAgentCommand,
    UpdateWorkspaceCommand,
    WorkspaceBootstrapCommand,
    WorkspaceBootstrapResult,
    WorkspaceControlError,
    WorkspaceIntegrityReport,
    WorkspaceRecord,
    WorkspaceStatus,
    agent_status_consumes_quota,
    canonical_request_hash,
    new_agent_instance_id,
    new_installation_scope_id,
    new_workspace_id,
    utc_now_iso,
    workspace_status_consumes_quota,
)
from app.workspaces.service import WorkspaceControlService


def _snapshot() -> EditionQuotaSnapshot:
    return EditionQuotaSnapshot(
        edition="community",
        max_workspaces=1,
        max_enabled_agent_instances=3,
        max_enabled_agents_per_workspace=3,
    )


def _catalog() -> AgentCatalogPolicy:
    return AgentCatalogPolicy(
        entries=(
            AgentCatalogEntry("crm", "project-crm"),
            AgentCatalogEntry("erp", "project-erp"),
            AgentCatalogEntry("mall", "project-mall"),
        )
    )


def _workspace(
    *,
    tenant_id: str = "tenant-a",
    status: WorkspaceStatus = WorkspaceStatus.ACTIVE,
) -> WorkspaceRecord:
    now = utc_now_iso()
    return WorkspaceRecord(
        workspace_id=new_workspace_id(),
        installation_scope_id=new_installation_scope_id(),
        tenant_id=tenant_id,
        slug="community-default",
        name="Community Workspace",
        status=status,
        is_default=True,
        quota_consuming=workspace_status_consumes_quota(status),
        owner_subject_id="owner-1",
        version=1,
        created_by="owner-1",
        created_at=now,
        updated_by=None,
        updated_at=now,
    )


def _agent(
    workspace: WorkspaceRecord,
    *,
    profile_key: str = "crm",
    project_id: str = "project-crm",
    status: AgentInstanceStatus = AgentInstanceStatus.DISABLED,
    version: int = 2,
) -> AgentInstanceRecord:
    now = utc_now_iso()
    return AgentInstanceRecord(
        agent_instance_id=new_agent_instance_id(),
        installation_scope_id=workspace.installation_scope_id,
        tenant_id=workspace.tenant_id,
        workspace_id=workspace.workspace_id,
        project_id=project_id,
        profile_key=profile_key,
        status=status,
        quota_consuming=agent_status_consumes_quota(status),
        config_revision_id=None,
        disabled_reason=None,
        version=version,
        created_by="owner-1",
        created_at=now,
        updated_by="owner-1",
        updated_at=now,
    )


class _FakeRepository:
    def __init__(
        self,
        workspace: WorkspaceRecord | None = None,
        agents: tuple[AgentInstanceRecord, ...] = (),
    ) -> None:
        self.workspace = workspace
        self.agents = agents
        self.update_calls: list[tuple[Any, ...]] = []
        self.enable_calls: list[tuple[Any, ...]] = []
        self.disable_calls: list[tuple[Any, ...]] = []
        self.workspace_read_count = 0
        self.agent_read_count = 0

    def ensure_schema(self) -> None:
        return None

    def bootstrap_default(
        self,
        command: WorkspaceBootstrapCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> WorkspaceBootstrapResult:
        workspace = self.workspace or _workspace(tenant_id=command.actor.tenant_id)
        return WorkspaceBootstrapResult(workspace, self.agents)

    def create_workspace(
        self,
        command: CreateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        del quota_snapshot
        return self.workspace or _workspace(tenant_id=command.actor.tenant_id)

    def enable_agent(
        self,
        command: EnableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
        catalog: AgentCatalogPolicy,
    ) -> AgentInstanceRecord:
        self.enable_calls.append((command, quota_snapshot, catalog))
        existing = next(
            (item for item in self.agents if item.profile_key == command.profile_key),
            None,
        )
        if existing is not None:
            return existing
        assert self.workspace is not None
        entry = catalog.resolve(command.profile_key)
        return _agent(
            self.workspace,
            profile_key=entry.profile_key,
            project_id=entry.project_id,
            status=AgentInstanceStatus.ENABLED,
            version=1,
        )

    def update_workspace(
        self,
        command: UpdateWorkspaceCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> WorkspaceRecord:
        self.update_calls.append((command, quota_snapshot))
        assert self.workspace is not None
        return self.workspace

    def disable_agent(
        self,
        command: DisableAgentCommand,
        quota_snapshot: EditionQuotaSnapshot,
    ) -> AgentInstanceRecord:
        self.disable_calls.append((command, quota_snapshot))
        record = self.get_agent_instance(command.agent_instance_id)
        assert record is not None
        return record

    def get_quota(self) -> EditionQuotaRecord | None:
        return None

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None:
        self.workspace_read_count += 1
        if self.workspace is not None and self.workspace.workspace_id == workspace_id:
            return self.workspace
        return None

    def get_default_workspace(self, tenant_id: str) -> WorkspaceRecord | None:
        if (
            self.workspace is not None
            and self.workspace.tenant_id == tenant_id
            and self.workspace.is_default
        ):
            return self.workspace
        return None

    def list_workspaces(
        self,
        *,
        tenant_id: str | None = None,
    ) -> tuple[WorkspaceRecord, ...]:
        if self.workspace is None:
            return ()
        if tenant_id is not None and self.workspace.tenant_id != tenant_id:
            return ()
        return (self.workspace,)

    def get_agent_instance(
        self,
        agent_instance_id: str,
    ) -> AgentInstanceRecord | None:
        self.agent_read_count += 1
        return next(
            (
                item
                for item in self.agents
                if item.agent_instance_id == agent_instance_id
            ),
            None,
        )

    def list_agent_instances(
        self,
        workspace_id: str,
    ) -> tuple[AgentInstanceRecord, ...]:
        return tuple(item for item in self.agents if item.workspace_id == workspace_id)

    def integrity_report(
        self,
        quota_snapshot: EditionQuotaSnapshot | None = None,
        catalog: AgentCatalogPolicy | None = None,
    ) -> WorkspaceIntegrityReport:
        del quota_snapshot, catalog
        return WorkspaceIntegrityReport(
            initialized=self.workspace is not None,
            schema_ok=True,
            quota_ok=True,
            relationships_ok=True,
            default_workspace_present=self.workspace is not None,
            increase_operations_allowed=True,
            observed_workspace_count=int(self.workspace is not None),
            observed_enabled_agent_count=sum(
                item.quota_consuming for item in self.agents
            ),
        )


def _assert_error(code: str, callable_: Any) -> WorkspaceControlError:
    with pytest.raises(WorkspaceControlError) as caught:
        callable_()
    assert caught.value.code == code
    return caught.value


def test_commands_normalize_trusted_identity_before_hashing() -> None:
    padded = CreateWorkspaceCommand(
        actor=ActorContext(" tenant-a ", " subject-a "),
        idempotency_key=" idem-1 ",
        slug=" workspace-a ",
        name=" Workspace A ",
    )
    canonical = CreateWorkspaceCommand(
        actor=ActorContext("tenant-a", "subject-a"),
        idempotency_key="idem-1",
        slug="workspace-a",
        name="Workspace A",
    )

    assert padded == canonical
    assert canonical_request_hash(padded) == canonical_request_hash(canonical)
    assert padded.actor.tenant_id == "tenant-a"
    assert padded.idempotency_key == "idem-1"


def test_update_workspace_command_normalizes_name_and_requires_strong_version() -> None:
    padded = UpdateWorkspaceCommand(
        actor=ActorContext(" tenant-a ", " subject-a "),
        idempotency_key=" rename-1 ",
        workspace_id=" wsp-1 ",
        name=" Renamed Workspace ",
        expected_version=2,
    )
    canonical = UpdateWorkspaceCommand(
        actor=ActorContext("tenant-a", "subject-a"),
        idempotency_key="rename-1",
        workspace_id="wsp-1",
        name="Renamed Workspace",
        expected_version=2,
    )

    assert padded == canonical
    assert canonical_request_hash(padded) == canonical_request_hash(canonical)
    assert padded.request_payload()["operation_kind"] == "update_workspace"
    _assert_error(
        "WORKSPACE_VERSION_INVALID",
        lambda: UpdateWorkspaceCommand(
            actor=canonical.actor,
            idempotency_key="rename-invalid-version",
            workspace_id="wsp-1",
            name="Renamed Workspace",
            expected_version=0,
        ),
    )


def test_canonical_hash_is_order_stable_and_sensitive_to_trusted_scope() -> None:
    first = {
        "actor": {"tenant_id": "tenant-a", "subject_id": "user-1"},
        "profiles": {"mall", "crm", "erp"},
    }
    reordered = {
        "profiles": {"erp", "mall", "crm"},
        "actor": {"subject_id": "user-1", "tenant_id": "tenant-a"},
    }
    other_tenant = {
        "actor": {"tenant_id": "tenant-b", "subject_id": "user-1"},
        "profiles": {"mall", "crm", "erp"},
    }

    assert canonical_request_hash(first) == canonical_request_hash(reordered)
    assert canonical_request_hash(first) != canonical_request_hash(other_tenant)


@pytest.mark.parametrize(
    ("idempotency_key", "code"),
    [
        ("", "IDEMPOTENCY_KEY_REQUIRED"),
        ("with space", "IDEMPOTENCY_KEY_INVALID"),
        ("x" * 129, "IDEMPOTENCY_KEY_INVALID"),
    ],
)
def test_idempotency_key_contract_is_fail_closed(
    idempotency_key: str,
    code: str,
) -> None:
    _assert_error(
        code,
        lambda: WorkspaceBootstrapCommand(
            actor=ActorContext("tenant-a", "subject-a"),
            idempotency_key=idempotency_key,
        ),
    )


def test_bootstrap_identity_is_fixed_and_not_derived_from_caller_input() -> None:
    _assert_error(
        "COMMUNITY_BOOTSTRAP_IDENTITY_INVALID",
        lambda: WorkspaceBootstrapCommand(
            actor=ActorContext("tenant-a", "subject-a"),
            idempotency_key="bootstrap-custom",
            slug="tenant-a",
            name="Tenant A",
        ),
    )


def test_records_and_nested_public_payloads_are_immutable() -> None:
    workspace = _workspace()
    with pytest.raises(FrozenInstanceError):
        workspace.tenant_id = "tenant-b"  # type: ignore[misc]

    from app.workspaces.contracts import WorkspaceOperationRecord

    operation = WorkspaceOperationRecord(
        operation_id="wop-1",
        installation_scope_id=workspace.installation_scope_id,
        operation_kind="create_workspace",
        idempotency_key="idem-1",
        request_hash="a" * 64,
        actor_subject_id="subject-a",
        tenant_id="tenant-a",
        workspace_id=workspace.workspace_id,
        agent_instance_id=None,
        edition="community",
        edition_limits_json={"nested": {"max": 1}},
        status="succeeded",
        result_json={"ids": [workspace.workspace_id]},
        error_code=None,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )
    with pytest.raises(TypeError):
        operation.edition_limits_json["nested"]["max"] = 2  # type: ignore[index]


def test_agent_instance_identity_is_independent_from_p13_agent_id() -> None:
    identifier = new_agent_instance_id()
    assert identifier.startswith("agi_")
    assert "agent_instance_id" in {field.name for field in fields(AgentInstanceRecord)}
    assert "agent_id" not in {field.name for field in fields(AgentInstanceRecord)}
    assert "agent_id" in {field.name for field in fields(AgentRecord)}


def test_project_registry_still_rejects_workspace_provenance() -> None:
    with pytest.raises(ProjectRegistryError) as caught:
        ProjectRecord.build(
            project_id="project-crm",
            tenant_id="tenant-a",
            owner_subject_id="owner-a",
            legacy_project_key="crm",
            memberships_ref="membership-v1",
            provenance={"workspace_id": "wsp-untrusted"},
        )
    assert caught.value.code == "WORKSPACE_ID_FORBIDDEN"


def test_community_service_freezes_exact_edition_and_catalog() -> None:
    assert _catalog().allowed_profile_keys == COMMUNITY_PROFILE_KEYS
    repository = _FakeRepository()
    assert isinstance(repository, WorkspaceControlRepository)
    WorkspaceControlService(repository, _snapshot(), _catalog())

    _assert_error(
        "COMMUNITY_EDITION_SNAPSHOT_REQUIRED",
        lambda: WorkspaceControlService(
            repository,
            EditionQuotaSnapshot("enterprise", 1, 3, 3),
            _catalog(),
        ),
    )
    _assert_error(
        "COMMUNITY_EDITION_LIMITS_INVALID",
        lambda: WorkspaceControlService(
            repository,
            EditionQuotaSnapshot("community", 2, 3, 3),
            _catalog(),
        ),
    )
    _assert_error(
        "COMMUNITY_AGENT_CATALOG_INVALID",
        lambda: WorkspaceControlService(
            repository,
            _snapshot(),
            AgentCatalogPolicy(
                entries=(
                    AgentCatalogEntry("biao", "project-biao"),
                    AgentCatalogEntry("crm", "project-crm"),
                    AgentCatalogEntry("erp", "project-erp"),
                )
            ),
        ),
    )


def test_enable_rejects_unknown_profile_before_repository_mutation() -> None:
    workspace = _workspace()
    repository = _FakeRepository(workspace)
    service = WorkspaceControlService(repository, _snapshot(), _catalog())

    _assert_error(
        "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED",
        lambda: service.enable_agent(
            actor=ActorContext("tenant-a", "subject-a"),
            idempotency_key="enable-biao",
            workspace_id=workspace.workspace_id,
            profile_key="biao",
        ),
    )
    assert repository.enable_calls == []


def test_mutation_input_is_rejected_before_repository_reads() -> None:
    workspace = _workspace()
    agent = _agent(workspace, status=AgentInstanceStatus.ENABLED)
    repository = _FakeRepository(workspace, (agent,))
    service = WorkspaceControlService(repository, _snapshot(), _catalog())
    actor = ActorContext("tenant-a", "subject-a")

    _assert_error(
        "IDEMPOTENCY_KEY_REQUIRED",
        lambda: service.enable_agent(
            actor=actor,
            idempotency_key="",
            workspace_id=workspace.workspace_id,
            profile_key="crm",
        ),
    )
    _assert_error(
        "IDEMPOTENCY_KEY_INVALID",
        lambda: service.disable_agent(
            actor=actor,
            idempotency_key="not valid",
            agent_instance_id=agent.agent_instance_id,
            expected_version=agent.version,
        ),
    )
    assert repository.workspace_read_count == 0
    assert repository.agent_read_count == 0


def test_enable_forwards_trusted_catalog_and_version_without_state_preread() -> None:
    workspace = _workspace()
    disabled = _agent(workspace)
    repository = _FakeRepository(workspace, (disabled,))
    service = WorkspaceControlService(repository, _snapshot(), _catalog())
    actor = ActorContext("tenant-a", "subject-a")

    service.enable_agent(
        actor=actor,
        idempotency_key="enable-crm-stale",
        workspace_id=workspace.workspace_id,
        profile_key="crm",
        expected_version=disabled.version - 1,
    )

    command, snapshot, catalog = repository.enable_calls[0]
    assert command.actor == actor
    assert command.expected_version == disabled.version - 1
    assert catalog.resolve("crm").project_id == "project-crm"
    assert snapshot == _snapshot()
    assert repository.workspace_read_count == 0
    assert repository.agent_read_count == 0


def test_update_forwards_strong_version_without_state_preread() -> None:
    workspace = _workspace()
    repository = _FakeRepository(workspace)
    service = WorkspaceControlService(repository, _snapshot(), _catalog())
    actor = ActorContext("tenant-b", "subject-b")

    result = service.update_workspace(
        actor=actor,
        idempotency_key="rename-stale",
        workspace_id=workspace.workspace_id,
        name=" Renamed Workspace ",
        expected_version=workspace.version + 9,
    )

    assert result == workspace
    command, snapshot = repository.update_calls[0]
    assert command.actor == actor
    assert command.name == "Renamed Workspace"
    assert command.expected_version == workspace.version + 9
    assert snapshot == _snapshot()
    assert repository.workspace_read_count == 0
    assert repository.agent_read_count == 0


def test_disable_allows_catalog_shrink_and_defers_locked_guards_to_repository() -> None:
    workspace = _workspace()
    legacy = _agent(
        workspace,
        profile_key="biao",
        project_id="project-biao",
        status=AgentInstanceStatus.ENABLED,
    )
    repository = _FakeRepository(workspace, (legacy,))
    service = WorkspaceControlService(repository, _snapshot(), _catalog())

    result = service.disable_agent(
        actor=ActorContext("tenant-b", "subject-b"),
        idempotency_key="disable-biao-safe-shrink",
        agent_instance_id=legacy.agent_instance_id,
        expected_version=legacy.version - 1,
    )
    assert result.agent_instance_id == legacy.agent_instance_id
    assert len(repository.disable_calls) == 1
    command, snapshot = repository.disable_calls[0]
    assert command.actor.tenant_id == "tenant-b"
    assert command.expected_version == legacy.version - 1
    assert snapshot == _snapshot()
    assert repository.workspace_read_count == 0
    assert repository.agent_read_count == 1  # fake mutation reads its own state


def test_cross_later_state_replay_reaches_repository_idempotency_arbitration() -> None:
    workspace = _workspace()
    disabled_after_original_enable = _agent(
        workspace,
        status=AgentInstanceStatus.DISABLED,
        version=3,
    )
    enabled_repository = _FakeRepository(
        workspace,
        (disabled_after_original_enable,),
    )
    enabled_service = WorkspaceControlService(
        enabled_repository,
        _snapshot(),
        _catalog(),
    )
    actor = ActorContext("tenant-a", "subject-a")

    enabled_service.enable_agent(
        actor=actor,
        idempotency_key="replay-enable-crm",
        workspace_id=workspace.workspace_id,
        profile_key="crm",
        expected_version=None,
    )
    assert len(enabled_repository.enable_calls) == 1

    enabled_after_original_disable = _agent(
        workspace,
        status=AgentInstanceStatus.ENABLED,
        version=4,
    )
    disabled_repository = _FakeRepository(
        workspace,
        (enabled_after_original_disable,),
    )
    disabled_service = WorkspaceControlService(
        disabled_repository,
        _snapshot(),
        _catalog(),
    )
    disabled_service.disable_agent(
        actor=actor,
        idempotency_key="replay-disable-crm",
        agent_instance_id=enabled_after_original_disable.agent_instance_id,
        expected_version=2,
    )
    assert len(disabled_repository.disable_calls) == 1


def test_read_service_enforces_actor_tenant_and_parent_bindings() -> None:
    workspace = _workspace()
    agent = _agent(workspace)
    repository = _FakeRepository(workspace, (agent,))
    service = WorkspaceControlService(repository, _snapshot(), _catalog())

    _assert_error(
        "WORKSPACE_TENANT_MISMATCH",
        lambda: service.get_workspace(
            actor=ActorContext("tenant-b", "subject-b"),
            workspace_id=workspace.workspace_id,
        ),
    )
    assert service.list_agent_instances(
        actor=ActorContext("tenant-a", "subject-a"),
        workspace_id=workspace.workspace_id,
    ) == (agent,)


def test_commands_cannot_accept_installation_scope_or_project_override() -> None:
    for command_type in (
        WorkspaceBootstrapCommand,
        CreateWorkspaceCommand,
        UpdateWorkspaceCommand,
        EnableAgentCommand,
        DisableAgentCommand,
    ):
        assert "installation_scope_id" not in inspect.signature(command_type).parameters
    assert "project_id" not in inspect.signature(EnableAgentCommand).parameters
    assert (
        "project_id"
        not in inspect.signature(WorkspaceControlService.enable_agent).parameters
    )


def test_integrity_report_distinguishes_uninitialized_from_damaged() -> None:
    uninitialized = WorkspaceIntegrityReport(
        initialized=False,
        schema_ok=True,
        quota_ok=True,
        relationships_ok=True,
        default_workspace_present=False,
        increase_operations_allowed=True,
    )
    damaged = WorkspaceIntegrityReport(
        initialized=True,
        schema_ok=True,
        quota_ok=False,
        relationships_ok=True,
        default_workspace_present=True,
        increase_operations_allowed=False,
        error_codes=("COMMUNITY_QUOTA_DRIFT",),
    )

    assert uninitialized.state == "uninitialized"
    assert uninitialized.ok is True
    assert damaged.state == "damaged"
    assert damaged.ok is False
