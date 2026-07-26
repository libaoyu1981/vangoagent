"""Legacy-to-canonical scope adapter for CPv2 P10.

This adapter records how v1 route/header/query hints would be canonicalized.  It
does not resolve display names or slugs dynamically and it never invents a
workspace_id.  Unknown project/profile/resource inputs fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.gateway.identity_context import DeploymentMode, IdentityContext
from app.gateway.resource_scope import EnvironmentMode, ResourceScope, ScopeContractError, ScopeLevel, VersionSelector


class LegacyScopeAdapterError(ValueError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class LegacyScopeInput:
    tenant_hint: str | None = None
    project_hint: str | None = None
    profile_key: str | None = None
    environment_id: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    route_path: str | None = None


@dataclass(frozen=True, slots=True)
class LegacyCanonicalizationResult:
    resource_scope: ResourceScope
    version_selector: VersionSelector
    usage_event: dict[str, str]
    deprecation: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class LegacyUsageRecorder:
    events: list[dict[str, str]] = field(default_factory=list)

    def record(self, event: dict[str, str]) -> None:
        self.events.append(dict(event))


def canonicalize_legacy_scope(
    legacy: LegacyScopeInput,
    *,
    subject: IdentityContext,
    deployment_mode: DeploymentMode,
    project_id_map: dict[str, str],
    profile_agent_map: dict[str, tuple[str, str]],
    environment_mode: EnvironmentMode = EnvironmentMode.NONE,
    recorder: LegacyUsageRecorder | None = None,
) -> LegacyCanonicalizationResult:
    if legacy.route_path and "workspace_id" in legacy.route_path:
        raise LegacyScopeAdapterError("WORKSPACE_SCOPE_FORBIDDEN", "workspace_id is not a v2 authorization dimension")
    tenant_id = legacy.tenant_hint or next(iter(sorted(subject.tenant_ids)), "")
    if not tenant_id or subject.tenant_membership(tenant_id) is None:
        raise LegacyScopeAdapterError("TENANT_FORBIDDEN", "legacy tenant hint is not in subject membership", status_code=403)
    if deployment_mode != DeploymentMode.SINGLE_TENANT_LOCAL and not legacy.tenant_hint:
        raise LegacyScopeAdapterError("TENANT_HINT_REQUIRED", "multi-tenant legacy adapter requires explicit tenant hint")

    project_hint = legacy.project_hint
    if not project_hint:
        raise LegacyScopeAdapterError("PROJECT_REQUIRED", "legacy project hint is required")
    project_id = project_id_map.get(project_hint)
    if not project_id:
        raise LegacyScopeAdapterError("UNKNOWN_PROJECT", "legacy project key has no audited canonical mapping", status_code=404)
    if subject.project_membership(tenant_id, project_id) is None:
        raise LegacyScopeAdapterError("PROJECT_FORBIDDEN", "subject is not a member of the canonical project", status_code=403)

    agent_id: str | None = None
    revision_id: str | None = None
    if legacy.profile_key:
        mapped = profile_agent_map.get(legacy.profile_key)
        if not mapped:
            raise LegacyScopeAdapterError("UNKNOWN_PROFILE", "legacy profile key has no audited canonical mapping", status_code=404)
        agent_id, revision_id = mapped

    scope = ResourceScope(
        scope_level=ScopeLevel.AGENT if agent_id else ScopeLevel.PROJECT,
        tenant_id=tenant_id,
        project_id=project_id,
        agent_id=agent_id,
        environment_id=legacy.environment_id,
        resource_type=legacy.resource_type,
        resource_id=legacy.resource_id,
    )
    try:
        scope.assert_environment_mode(environment_mode)
    except ScopeContractError as exc:
        raise LegacyScopeAdapterError(exc.code, exc.detail, status_code=exc.status_code) from exc

    selector = VersionSelector(revision_id=revision_id)
    event = {
        "adapter": "legacy_scope_adapter",
        "tenant_id": tenant_id,
        "project_hint": project_hint,
        "project_id": project_id,
        "profile_key": legacy.profile_key or "",
        "agent_id": agent_id or "",
        "revision_id": revision_id or "",
        "route_path": legacy.route_path or "",
    }
    if recorder:
        recorder.record(event)
    return LegacyCanonicalizationResult(
        resource_scope=scope,
        version_selector=selector,
        usage_event=event,
        deprecation={
            "display_key": "control.legacy_scope_adapter.deprecated",
            "replacement": "canonical_v2_path",
        },
    )
