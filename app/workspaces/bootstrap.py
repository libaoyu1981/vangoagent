"""Trusted Community Workspace bootstrap and runtime resolution.

This module deliberately has no dependency on the Gateway application.  It
accepts only process-owned configuration and a single authoritative Workspace
repository; request headers, request bodies, and model output are never inputs
to bootstrap tenant selection.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from threading import RLock
from typing import Any

from app.persistence.workspace_repository import WorkspaceControlRepository
from app.workspaces.contracts import (
    COMMUNITY_PROFILE_KEYS,
    ActorContext,
    AgentCatalogEntry,
    AgentCatalogPolicy,
    AgentInstanceRecord,
    AgentInstanceStatus,
    EditionQuotaRecord,
    EditionQuotaSnapshot,
    WorkspaceBootstrapResult,
    WorkspaceControlError,
    WorkspaceRecord,
    WorkspaceStatus,
)
from app.workspaces.service import WorkspaceControlService
from app.workspaces.state_scope import (
    WorkspaceDescriptorScope,
    WorkspaceStateAuthority,
    _trusted_workspace_descriptor_scope,
    _trusted_workspace_state_authority,
)
from vango_harness.context import (
    WorkspaceRunBinding,
    _trusted_workspace_run_binding,
)


COMMUNITY_BOOTSTRAP_TENANT_ID = "community-local"
COMMUNITY_BOOTSTRAP_SUBJECT_ID = "system:community-workspace-bootstrap"
COMMUNITY_BOOTSTRAP_IDEMPOTENCY_KEY = "community-bootstrap-default-v1"
COMMUNITY_WORKSPACE_SLUG = "community-default"
COMMUNITY_WORKSPACE_NAME = "Community Workspace"

_COMMUNITY_CATALOG_ITEMS = (
    ("crm", "crm"),
    ("erp", "erp"),
    ("mall", "mall"),
)
_RUNTIME_STATE_VALIDATION_ATTEMPTS = 4
_READINESS_STATE_VALIDATION_ATTEMPTS = 16


def community_quota_snapshot() -> EditionQuotaSnapshot:
    """Return the build-fixed Community quota snapshot."""

    return EditionQuotaSnapshot(
        edition="community",
        max_workspaces=1,
        max_enabled_agent_instances=3,
        max_enabled_agents_per_workspace=3,
    )


def community_agent_catalog() -> AgentCatalogPolicy:
    """Return the build-fixed CRM/ERP/Mall Community catalog."""

    return AgentCatalogPolicy(
        entries=tuple(
            AgentCatalogEntry(profile_key=profile_key, project_id=project_id)
            for profile_key, project_id in _COMMUNITY_CATALOG_ITEMS
        )
    )


def resolve_community_bootstrap_tenant(
    config: Mapping[str, Any],
    *,
    auth_mode: str | None = None,
) -> str:
    """Resolve the sole bootstrap Tenant from trusted process configuration.

    Mock mode is intentionally collapsed to the reserved ``community-local``
    tenant.  Real auth requires an explicit Workspace tenant, which must match
    an explicitly configured Yudao tenant when both are present.
    """

    workspace = _mapping(config.get("workspace"), field_name="workspace")
    yudao = _mapping(config.get("yudao"), field_name="yudao")
    configured = _clean(workspace.get("bootstrap_tenant_id"))
    normalized_mode = _clean(auth_mode or yudao.get("auth_mode") or "mock").lower()
    if normalized_mode not in {"mock", "real"}:
        raise WorkspaceControlError(
            "COMMUNITY_WORKSPACE_AUTH_MODE_INVALID",
            "community Workspace bootstrap auth mode must be mock or real",
        )

    if normalized_mode != "real":
        if configured and configured != COMMUNITY_BOOTSTRAP_TENANT_ID:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_BOOTSTRAP_TENANT_CONFLICT",
                "community mock mode uses the reserved local bootstrap tenant",
            )
        return COMMUNITY_BOOTSTRAP_TENANT_ID

    if not configured:
        raise WorkspaceControlError(
            "COMMUNITY_WORKSPACE_TENANT_REQUIRED",
            "community real auth requires an explicit bootstrap tenant",
        )
    yudao_tenant = _clean(yudao.get("tenant_id"))
    if yudao_tenant and yudao_tenant != configured:
        raise WorkspaceControlError(
            "COMMUNITY_WORKSPACE_BOOTSTRAP_TENANT_CONFLICT",
            "workspace and authentication bootstrap tenants do not match",
        )
    return configured


def validate_community_runtime_registry(
    *,
    profile_projects: Mapping[str, str],
    enabled_profile_keys: Iterable[str],
) -> None:
    """Require exact Profile→Project bindings and enabled sample profiles.

    Comparing the two sets independently is insufficient: a swapped
    ``crm``/``erp`` binding would otherwise survive startup and fail only when
    a request reaches the Agent gate.  Community boot must establish one
    trusted catalogue before accepting traffic.
    """

    raw_bindings = tuple(profile_projects.items())
    bindings = {
        _clean(profile_key): _clean(project_id)
        for profile_key, project_id in raw_bindings
        if _clean(profile_key) and _clean(project_id)
    }
    enabled = _normalized_keys(enabled_profile_keys)
    if (
        len(raw_bindings) != len(_COMMUNITY_CATALOG_ITEMS)
        or len(bindings) != len(_COMMUNITY_CATALOG_ITEMS)
        or bindings != dict(_COMMUNITY_CATALOG_ITEMS)
        or len(enabled) != len(COMMUNITY_PROFILE_KEYS)
        or set(enabled) != set(COMMUNITY_PROFILE_KEYS)
    ):
        raise WorkspaceControlError(
            "COMMUNITY_AGENT_RUNTIME_REGISTRY_MISMATCH",
            "community runtime registry must bind and enable exactly crm, erp, and mall",
        )


class CommunityWorkspaceRuntime:
    """Lifecycle owner and fail-closed runtime resolver for Community state."""

    def __init__(
        self,
        *,
        service: WorkspaceControlService | None,
        bootstrap_actor: ActorContext | None,
        edition: str,
    ) -> None:
        self.service = service
        self.bootstrap_actor = bootstrap_actor
        self.edition = str(edition or "").strip().lower()
        self._bootstrapped = False
        self._workspace_id: str | None = None
        self._agent_ids_by_profile: dict[str, str] = {}
        self._lock = RLock()

    @property
    def enabled(self) -> bool:
        return self.edition == "community"

    def service_required(self) -> WorkspaceControlService:
        """Return the Community service or fail closed for a disabled runtime."""

        return self._require_components()[0]

    def bootstrap(self) -> WorkspaceBootstrapResult | None:
        """Idempotently create and verify the default Community aggregate."""

        if not self.enabled:
            return None
        service, actor = self._require_components()
        with self._lock:
            result = service.bootstrap_default(
                actor=actor,
                idempotency_key=COMMUNITY_BOOTSTRAP_IDEMPOTENCY_KEY,
            )
            _, workspace, agents = self._validated_state(
                actor,
                deep_integrity=True,
            )
            self._workspace_id = workspace.workspace_id
            self._agent_ids_by_profile = {
                item.profile_key: item.agent_instance_id for item in agents
            }
            self._bootstrapped = True
            return result

    def readiness(self) -> dict[str, Any]:
        """Return a safe readiness summary without tenant or resource IDs."""

        if not self.enabled:
            return {
                "ok": True,
                "edition": self.edition or "enterprise",
                "workspace_runtime": {"enabled": False, "state": "disabled"},
            }
        if not self._bootstrapped:
            return _damaged_public_status("COMMUNITY_WORKSPACE_NOT_BOOTSTRAPPED")
        try:
            service, actor = self._require_components()
            report = service.integrity_report()
            if (
                not report.initialized
                or not report.ok
                or not report.default_workspace_present
                or report.observed_workspace_count != 1
                or report.observed_agent_instance_count != 3
                or not report.catalog_complete
                or not 0 <= report.observed_enabled_agent_count <= 3
            ):
                raise WorkspaceControlError(
                    "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                    "community Workspace authority failed its integrity check",
                )
            _, _, agents = self._validated_state(
                actor,
                deep_integrity=False,
                max_attempts=_READINESS_STATE_VALIDATION_ATTEMPTS,
            )
        except WorkspaceControlError as error:
            return _damaged_public_status(error.code)
        except Exception:
            return _damaged_public_status("COMMUNITY_WORKSPACE_READINESS_FAILED")
        return {
            "ok": True,
            "edition": "community",
            "workspace": {
                "state": "ready",
                "current": 1,
                "limit": 1,
                "default_present": True,
            },
            "agents": {
                "enabled": sum(
                    item.status is AgentInstanceStatus.ENABLED for item in agents
                ),
                "limit": 3,
                "allowed_profile_keys": list(COMMUNITY_PROFILE_KEYS),
            },
        }

    def status_public(self) -> dict[str, Any]:
        """Return the same ID-free authority summary used by edition status."""

        return self.readiness()

    def list_profile_instances(
        self,
        actor: ActorContext,
    ) -> tuple[AgentInstanceRecord, ...]:
        """Return the exact actor-scoped persistent CRM/ERP/Mall instances."""

        _, _, agents = self._validated_state(actor, deep_integrity=False)
        by_profile = {item.profile_key: item for item in agents}
        return tuple(by_profile[key] for key in COMMUNITY_PROFILE_KEYS)

    def require_actor_scope(self, actor: ActorContext) -> None:
        """Reject actors outside the process-owned Community tenant.

        This check is deliberately in-memory and must run before any mutation
        reaches the repository, including rejected-operation persistence.
        """

        _, bootstrap_actor = self._require_components()
        if actor.tenant_id != bootstrap_actor.tenant_id:
            raise WorkspaceControlError(
                "WORKSPACE_NOT_FOUND",
                "Workspace was not found",
            )

    def agent_instance_id_for_profile(
        self,
        actor: ActorContext,
        *,
        profile_key: str,
        workspace_id: str,
    ) -> str:
        """Resolve an immutable bootstrap ID without a repository pre-read.

        The ID is cached only after a fully validated bootstrap.  Repository
        idempotency can therefore replay a historical disable operation even
        if the live aggregate later becomes unavailable.
        """

        self.require_actor_scope(actor)
        entry = self._catalog().resolve(profile_key)
        with self._lock:
            agent_instance_id = self._agent_ids_by_profile.get(entry.profile_key)
            current_workspace_id = self._workspace_id
        if not self._bootstrapped or not agent_instance_id or not current_workspace_id:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_NOT_BOOTSTRAPPED",
                "community Workspace runtime has not completed bootstrap",
            )
        if workspace_id != current_workspace_id:
            raise WorkspaceControlError(
                "AGENT_NOT_FOUND",
                "Agent Instance was not found",
            )
        return agent_instance_id

    def lookup_profile_instance(
        self,
        actor: ActorContext,
        *,
        profile_key: str,
    ) -> AgentInstanceRecord:
        """Resolve an actor-scoped instance without treating selectors as grants."""

        entry = self._catalog().resolve(profile_key)
        for instance in self.list_profile_instances(actor):
            if instance.profile_key == entry.profile_key:
                return instance
        raise WorkspaceControlError(
            "AGENT_NOT_FOUND",
            "Agent Instance was not found",
        )

    def require_enabled_agent(
        self,
        actor: ActorContext,
        *,
        project_id: str,
        profile_key: str | None = None,
    ) -> AgentInstanceRecord:
        """Return the enabled record using the trusted binding validation path."""

        _, _, instance = self._resolve_enabled_agent_state(
            actor,
            project_id=project_id,
            profile_key=profile_key,
        )
        return instance

    def resolve_enabled_binding(
        self,
        actor: ActorContext,
        *,
        project_id: str,
        profile_key: str | None = None,
    ) -> WorkspaceRunBinding:
        """Resolve a trusted, immutable binding before any Agent side effect."""

        return self.resolve_enabled_authority(
            actor,
            project_id=project_id,
            profile_key=profile_key,
        ).binding

    def resolve_enabled_authority(
        self,
        actor: ActorContext,
        *,
        project_id: str,
        profile_key: str | None = None,
    ) -> WorkspaceStateAuthority:
        """Resolve one trusted enabled-Agent authority from a stable snapshot."""

        quota, workspace, instance = self._resolve_enabled_agent_state(
            actor,
            project_id=project_id,
            profile_key=profile_key,
        )
        return self._authority_from_validated_state(
            quota=quota,
            workspace=workspace,
            instance=instance,
        )

    def resolve_descriptor_scope(
        self,
        actor: ActorContext,
    ) -> WorkspaceDescriptorScope:
        """Resolve a payload-free descriptor scope for the actor's Workspace."""

        quota, workspace, _ = self._validated_state(
            actor,
            deep_integrity=False,
        )
        return self._descriptor_scope_from_validated_state(
            quota=quota,
            workspace=workspace,
        )

    def revalidate_persisted_binding(
        self,
        *,
        installation_scope_id: str,
        tenant_id: str,
        workspace_id: str,
        project_id: str,
        profile_key: str,
        agent_instance_id: str,
    ) -> WorkspaceRunBinding:
        """Revalidate an untrusted six-field locator against live authority.

        Persisted or deserialized values are only locators.  Trust is created
        again only after the complete current aggregate has passed the same
        stable-snapshot validation used by synchronous request resolution.
        """

        quota, workspace, instance = self._revalidate_persisted_agent_state(
            installation_scope_id=installation_scope_id,
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            profile_key=profile_key,
            agent_instance_id=agent_instance_id,
        )
        return self._binding_from_validated_state(
            quota=quota,
            workspace=workspace,
            instance=instance,
        )

    def revalidate_persisted_authority(
        self,
        *,
        installation_scope_id: str,
        tenant_id: str,
        workspace_id: str,
        project_id: str,
        profile_key: str,
        agent_instance_id: str,
        workspace_version: int,
        agent_instance_version: int,
    ) -> WorkspaceStateAuthority:
        """Revalidate an untrusted locator and its persisted authority versions."""

        self._require_authority_versions(
            workspace_version=workspace_version,
            agent_instance_version=agent_instance_version,
        )
        quota, workspace, instance = self._revalidate_persisted_agent_state(
            installation_scope_id=installation_scope_id,
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            profile_key=profile_key,
            agent_instance_id=agent_instance_id,
        )
        if (
            workspace.version != workspace_version
            or instance.version != agent_instance_version
        ):
            raise self._authority_version_mismatch()
        return self._authority_from_validated_state(
            quota=quota,
            workspace=workspace,
            instance=instance,
        )

    def _revalidate_persisted_agent_state(
        self,
        *,
        installation_scope_id: str,
        tenant_id: str,
        workspace_id: str,
        project_id: str,
        profile_key: str,
        agent_instance_id: str,
    ) -> tuple[EditionQuotaRecord, WorkspaceRecord, AgentInstanceRecord]:
        """Resolve one persisted locator from exactly one validated snapshot."""

        _, bootstrap_actor = self._require_components()
        try:
            locator = WorkspaceRunBinding(
                installation_scope_id=installation_scope_id,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                profile_key=profile_key,
                agent_instance_id=agent_instance_id,
            )
        except (TypeError, ValueError):
            raise self._binding_locator_mismatch() from None
        if locator.tenant_id != bootstrap_actor.tenant_id:
            raise self._binding_locator_mismatch()

        quota, workspace, agents = self._validated_state(
            bootstrap_actor,
            deep_integrity=False,
        )
        matches = tuple(
            item
            for item in agents
            if item.agent_instance_id == locator.agent_instance_id
        )
        if len(matches) != 1:
            raise self._binding_locator_mismatch()
        instance = matches[0]
        supplied = (
            locator.installation_scope_id,
            locator.tenant_id,
            locator.workspace_id,
            locator.project_id,
            locator.profile_key,
            locator.agent_instance_id,
        )
        expected = (
            quota.installation_scope_id,
            workspace.tenant_id,
            workspace.workspace_id,
            instance.project_id,
            instance.profile_key,
            instance.agent_instance_id,
        )
        if supplied != expected:
            raise self._binding_locator_mismatch()
        if instance.status is not AgentInstanceStatus.ENABLED:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_INSTANCE_DISABLED",
                "the requested Community Agent is disabled",
            )
        return quota, workspace, instance

    def _resolve_enabled_agent_state(
        self,
        actor: ActorContext,
        *,
        project_id: str,
        profile_key: str | None,
    ) -> tuple[EditionQuotaRecord, WorkspaceRecord, AgentInstanceRecord]:
        """Return one enabled Agent and its parents from one stable snapshot."""

        self.require_actor_scope(actor)
        normalized_project = _clean(project_id)
        if not normalized_project:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_SELECTOR_INVALID",
                "a trusted Community project selector is required",
            )
        catalog = self._catalog()
        if profile_key is None:
            matching = tuple(
                entry
                for entry in catalog.entries
                if entry.project_id == normalized_project
            )
            if len(matching) != 1:
                raise WorkspaceControlError(
                    "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED",
                    "the requested Agent project is not allowed by this edition",
                )
            entry = matching[0]
        else:
            entry = catalog.resolve(profile_key)
            if entry.project_id != normalized_project:
                raise WorkspaceControlError(
                    "COMMUNITY_AGENT_SELECTOR_CONFLICT",
                    "project and profile selectors do not identify the same Agent",
                )

        quota, workspace, agents = self._validated_state(
            actor,
            deep_integrity=False,
        )
        matches = tuple(
            item for item in agents if item.profile_key == entry.profile_key
        )
        if len(matches) != 1:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community Agent instance authority is not unique",
            )
        instance = matches[0]
        if (
            instance.project_id != entry.project_id
            or instance.profile_key != entry.profile_key
            or instance.installation_scope_id != quota.installation_scope_id
            or instance.installation_scope_id != workspace.installation_scope_id
            or instance.tenant_id != workspace.tenant_id
            or instance.tenant_id != actor.tenant_id
            or instance.workspace_id != workspace.workspace_id
        ):
            raise WorkspaceControlError(
                "AGENT_CATALOG_BINDING_MISMATCH",
                "Agent Instance does not match the trusted runtime catalog",
            )
        if instance.status is not AgentInstanceStatus.ENABLED:
            raise WorkspaceControlError(
                "COMMUNITY_AGENT_INSTANCE_DISABLED",
                "the requested Community Agent is disabled",
            )
        return quota, workspace, instance

    @staticmethod
    def _binding_from_validated_state(
        *,
        quota: EditionQuotaRecord,
        workspace: WorkspaceRecord,
        instance: AgentInstanceRecord,
    ) -> WorkspaceRunBinding:
        """Create trust only from an already validated persistent aggregate."""

        return _trusted_workspace_run_binding(
            installation_scope_id=quota.installation_scope_id,
            tenant_id=workspace.tenant_id,
            workspace_id=workspace.workspace_id,
            project_id=instance.project_id,
            profile_key=instance.profile_key,
            agent_instance_id=instance.agent_instance_id,
        )

    @classmethod
    def _authority_from_validated_state(
        cls,
        *,
        quota: EditionQuotaRecord,
        workspace: WorkspaceRecord,
        instance: AgentInstanceRecord,
    ) -> WorkspaceStateAuthority:
        """Mint authority and binding from the same validated state snapshot."""

        binding = cls._binding_from_validated_state(
            quota=quota,
            workspace=workspace,
            instance=instance,
        )
        return _trusted_workspace_state_authority(
            binding=binding,
            workspace_version=workspace.version,
            agent_instance_version=instance.version,
            agent_enabled=instance.status is AgentInstanceStatus.ENABLED,
        )

    @staticmethod
    def _descriptor_scope_from_validated_state(
        *,
        quota: EditionQuotaRecord,
        workspace: WorkspaceRecord,
    ) -> WorkspaceDescriptorScope:
        """Mint descriptor-only scope from a validated Workspace aggregate."""

        return _trusted_workspace_descriptor_scope(
            installation_scope_id=quota.installation_scope_id,
            tenant_id=workspace.tenant_id,
            workspace_id=workspace.workspace_id,
        )

    @staticmethod
    def _require_authority_versions(
        *,
        workspace_version: int,
        agent_instance_version: int,
    ) -> None:
        if (
            type(workspace_version) is not int
            or workspace_version < 1
            or type(agent_instance_version) is not int
            or agent_instance_version < 1
        ):
            raise WorkspaceControlError(
                "WORKSPACE_AUTHORITY_VERSION_INVALID",
                "persisted Workspace authority versions must be positive integers",
            )

    @staticmethod
    def _binding_locator_mismatch() -> WorkspaceControlError:
        return WorkspaceControlError(
            "WORKSPACE_BINDING_LOCATOR_MISMATCH",
            "persisted Workspace binding locator does not match current authority",
        )

    @staticmethod
    def _authority_version_mismatch() -> WorkspaceControlError:
        return WorkspaceControlError(
            "WORKSPACE_AUTHORITY_VERSION_MISMATCH",
            "persisted Workspace authority version does not match current authority",
        )

    def _validated_state(
        self,
        actor: ActorContext,
        *,
        deep_integrity: bool,
        max_attempts: int = _RUNTIME_STATE_VALIDATION_ATTEMPTS,
    ) -> tuple[
        EditionQuotaRecord,
        WorkspaceRecord,
        tuple[AgentInstanceRecord, ...],
    ]:
        service, _ = self._require_components()
        self.require_actor_scope(actor)

        if deep_integrity:
            report = service.integrity_report()
            if (
                not report.initialized
                or not report.ok
                or not report.default_workspace_present
                or report.observed_workspace_count != 1
                or not 0 <= report.observed_enabled_agent_count <= 3
            ):
                raise WorkspaceControlError(
                    "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                    "community Workspace authority failed its integrity check",
                )

        for _ in range(max_attempts):
            quota_before = service.get_quota()
            workspaces = service.list_workspaces(actor=actor)
            if len(workspaces) != 1:
                workspace = None
                agents = ()
            else:
                workspace = workspaces[0]
                agents = service.list_agent_instances(
                    actor=actor,
                    workspace_id=workspace.workspace_id,
                )
            quota_after = service.get_quota()
            if (quota_before is None and quota_after is None) or (
                quota_before is not None
                and quota_after is not None
                and quota_before.version == quota_after.version
            ):
                break
        else:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_STATE_BUSY",
                "community Workspace state changed during validation",
                retryable=True,
            )

        quota = quota_after
        if (
            quota is None
            or not quota.limits_match(service.quota_snapshot)
            or quota.workspace_count != 1
            or not 0 <= quota.enabled_agent_count <= 3
        ):
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community Workspace quota authority is unavailable",
            )
        if workspace is None:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community Workspace aggregate is not unique",
            )
        if (
            not workspace.is_default
            or workspace.slug != COMMUNITY_WORKSPACE_SLUG
            or workspace.status is not WorkspaceStatus.ACTIVE
            or workspace.tenant_id != actor.tenant_id
            or workspace.installation_scope_id != quota.installation_scope_id
        ):
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community default Workspace is invalid",
            )

        expected = self._catalog().as_dict()
        observed = {item.profile_key: item.project_id for item in agents}
        if len(agents) != 3 or observed != expected:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community Agent instances do not match the trusted catalog",
            )
        if any(
            item.status
            not in {AgentInstanceStatus.ENABLED, AgentInstanceStatus.DISABLED}
            for item in agents
        ):
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community Agent instance state is not runnable",
            )
        if quota.enabled_agent_count != sum(
            item.status is AgentInstanceStatus.ENABLED for item in agents
        ):
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_INTEGRITY_FAILED",
                "community enabled Agent quota does not match persistent state",
            )
        return quota, workspace, agents

    def _require_components(
        self,
    ) -> tuple[WorkspaceControlService, ActorContext]:
        if not self.enabled or self.service is None or self.bootstrap_actor is None:
            raise WorkspaceControlError(
                "COMMUNITY_WORKSPACE_RUNTIME_DISABLED",
                "Community Workspace runtime is not enabled in this build",
            )
        return self.service, self.bootstrap_actor

    def _catalog(self) -> AgentCatalogPolicy:
        return self._require_components()[0].catalog


def build_community_workspace_runtime(
    *,
    repository: WorkspaceControlRepository | None,
    config: Mapping[str, Any],
    edition: str,
    runtime_profile_projects: Mapping[str, str],
    runtime_enabled_profile_keys: Iterable[str],
    auth_mode: str | None = None,
) -> CommunityWorkspaceRuntime:
    """Build, but do not execute, the Community lifecycle runtime.

    Enterprise builds receive a disabled runtime and never touch the Community
    repository or apply Community limits.
    """

    normalized_edition = str(edition or "").strip().lower()
    if normalized_edition not in {"community", "enterprise"}:
        raise WorkspaceControlError(
            "WORKSPACE_EDITION_INVALID",
            "Workspace runtime requires a supported build edition",
        )
    if normalized_edition != "community":
        return CommunityWorkspaceRuntime(
            service=None,
            bootstrap_actor=None,
            edition=normalized_edition or "enterprise",
        )
    if repository is None:
        raise WorkspaceControlError(
            "COMMUNITY_WORKSPACE_REPOSITORY_REQUIRED",
            "community Workspace runtime requires an authoritative repository",
        )
    validate_community_runtime_registry(
        profile_projects=runtime_profile_projects,
        enabled_profile_keys=runtime_enabled_profile_keys,
    )
    tenant_id = resolve_community_bootstrap_tenant(config, auth_mode=auth_mode)
    actor = ActorContext(
        tenant_id=tenant_id,
        subject_id=COMMUNITY_BOOTSTRAP_SUBJECT_ID,
    )
    service = WorkspaceControlService(
        repository,
        community_quota_snapshot(),
        community_agent_catalog(),
    )
    return CommunityWorkspaceRuntime(
        service=service,
        bootstrap_actor=actor,
        edition="community",
    )


def _mapping(value: Any, *, field_name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise WorkspaceControlError(
            "COMMUNITY_WORKSPACE_CONFIG_INVALID",
            f"{field_name} configuration must be a mapping",
        )
    return value


def _clean(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _normalized_keys(values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    return tuple(_clean(value) for value in values if _clean(value))


def _damaged_public_status(code: str) -> dict[str, Any]:
    return {
        "ok": False,
        "edition": "community",
        "workspace": {
            "state": "damaged",
            "current": 0,
            "limit": 1,
            "default_present": False,
        },
        "agents": {
            "enabled": 0,
            "limit": 3,
            "allowed_profile_keys": list(COMMUNITY_PROFILE_KEYS),
        },
        "reason_code": str(code or "COMMUNITY_WORKSPACE_READINESS_FAILED"),
    }
