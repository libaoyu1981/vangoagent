"""P10 canonical authorization service.

The service is intentionally small and pure.  It proves the ordering contract:
membership/scope/capability checks happen before object payload lookup, and
object scope assertion happens before the caller can consume repository data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.gateway.action_registry import ActionDefinition, ActionRegistry
from app.gateway.identity_context import IdentityContext, IdentityContractError
from app.gateway.resource_scope import ResourceScope, ScopeContractError, ScopeLevel


class AuthorizationError(PermissionError):
    def __init__(self, code: str, detail: str, *, status_code: int = 403):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    allowed: bool
    action_code: str
    reason_code: str = "allowed"
    display_key: str = "control.action.allowed"
    params: dict[str, str] | None = None

    def denied_action(self) -> dict[str, object]:
        return {
            "reason_code": self.reason_code,
            "display_key": self.display_key,
            "params": self.params or {"action": self.action_code},
        }


def _require_scope_membership(subject: IdentityContext, scope: ResourceScope) -> None:
    if scope.scope_level == ScopeLevel.PLATFORM:
        return
    if not scope.tenant_id:
        raise AuthorizationError("TENANT_REQUIRED", "tenant scope is required")
    if subject.tenant_membership(scope.tenant_id) is None:
        raise AuthorizationError("TENANT_FORBIDDEN", "subject is not a member of requested tenant")
    if scope.scope_level in {ScopeLevel.PROJECT, ScopeLevel.AGENT}:
        if not scope.project_id:
            raise AuthorizationError("PROJECT_REQUIRED", "project scope is required")
        if subject.project_membership(scope.tenant_id, scope.project_id) is None:
            raise AuthorizationError("PROJECT_FORBIDDEN", "subject is not a member of requested project")


def _has_capability(subject: IdentityContext, action: ActionDefinition, scope: ResourceScope) -> bool:
    if not action.required_capabilities:
        return True
    capabilities = subject.capability_codes(tenant_id=scope.tenant_id, project_id=scope.project_id)
    return all(capability in capabilities for capability in action.required_capabilities)


def assert_requested_scope_subset(
    subject: IdentityContext,
    *,
    tenant_ids: list[str] | tuple[str, ...] | None = None,
    project_ids: list[str] | tuple[str, ...] | None = None,
) -> None:
    tenant_ids = tuple(tenant_ids or ())
    project_ids = tuple(project_ids or ())
    if any(item in {"*", ""} for item in (*tenant_ids, *project_ids)):
        raise AuthorizationError("SCOPE_WILDCARD_FORBIDDEN", "scope arrays must not contain wildcard or empty ids")
    unknown_tenants = sorted(set(tenant_ids) - subject.tenant_ids)
    if unknown_tenants:
        raise AuthorizationError("TENANT_SCOPE_FORBIDDEN", f"tenant scope out of bounds: {', '.join(unknown_tenants)}")
    known_projects = {project for _, project in subject.project_keys}
    unknown_projects = sorted(set(project_ids) - known_projects)
    if unknown_projects:
        raise AuthorizationError("PROJECT_SCOPE_FORBIDDEN", f"project scope out of bounds: {', '.join(unknown_projects)}")


class AuthorizationService:
    def __init__(self, registry: ActionRegistry):
        self.registry = registry

    def decide(
        self,
        subject: IdentityContext,
        action: ActionDefinition,
        requested_scope: ResourceScope,
        *,
        now: datetime | None = None,
    ) -> AuthorizationDecision:
        try:
            subject.assert_not_expired(now)
            requested_scope.assert_environment_mode(action.environment_mode, command_is_write=action.is_write)
            _require_scope_membership(subject, requested_scope)
            if not _has_capability(subject, action, requested_scope):
                return AuthorizationDecision(
                    allowed=False,
                    action_code=action.code,
                    reason_code="missing_capability",
                    display_key="control.action.denied.missing_capability",
                )
        except (IdentityContractError, ScopeContractError, AuthorizationError) as exc:
            return AuthorizationDecision(
                allowed=False,
                action_code=action.code,
                reason_code=getattr(exc, "code", "not_authorized"),
                display_key=f"control.action.denied.{getattr(exc, 'code', 'not_authorized').lower()}",
            )
        return AuthorizationDecision(allowed=True, action_code=action.code)

    def authorize(
        self,
        subject: IdentityContext,
        action_code: str,
        requested_scope: ResourceScope,
        *,
        object_scope: ResourceScope | None = None,
        now: datetime | None = None,
    ) -> AuthorizationDecision:
        action = self.registry.get(action_code)
        decision = self.decide(subject, action, requested_scope, now=now)
        if not decision.allowed:
            return decision
        if object_scope is not None:
            try:
                requested_scope.assert_same_authority(object_scope)
            except ScopeContractError as exc:
                return AuthorizationDecision(
                    allowed=False,
                    action_code=action.code,
                    reason_code=exc.code,
                    display_key=f"control.action.denied.{exc.code.lower()}",
                )
        return decision

    def authorize_before_read(
        self,
        subject: IdentityContext,
        action_code: str,
        requested_scope: ResourceScope,
        object_scope_loader: Callable[[], ResourceScope],
        *,
        now: datetime | None = None,
    ) -> AuthorizationDecision:
        """Run membership/capability checks before invoking repository lookup."""

        action = self.registry.get(action_code)
        pre_read_decision = self.decide(subject, action, requested_scope, now=now)
        if not pre_read_decision.allowed:
            return pre_read_decision
        object_scope = object_scope_loader()
        return self.authorize(subject, action_code, requested_scope, object_scope=object_scope, now=now)

    def allowed_actions_for_resource(
        self,
        subject: IdentityContext,
        requested_scope: ResourceScope,
        *,
        now: datetime | None = None,
    ) -> tuple[tuple[str, ...], dict[str, dict[str, object]]]:
        allowed: list[str] = []
        denied: dict[str, dict[str, object]] = {}
        for action in self.registry.all():
            if action.scope_level != requested_scope.scope_level:
                continue
            decision = self.decide(subject, action, requested_scope, now=now)
            if decision.allowed:
                allowed.append(action.code)
            else:
                denied[action.code] = decision.denied_action()
        return tuple(sorted(allowed)), dict(sorted(denied.items()))
