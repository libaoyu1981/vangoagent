"""Stable CPv2 action registry.

Roles are intentionally not represented as authorization primitives here.  An
action declares capabilities; role-to-capability bundling is resolved into the
IdentityContext before authorization.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable

from app.gateway.resource_scope import EnvironmentMode, ScopeLevel


class ActionRegistryError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


class RiskClass(StrEnum):
    R0 = "R0"
    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"


class SideEffectClass(StrEnum):
    NONE = "none"
    READ = "read"
    WRITE = "write"
    EXTERNAL = "external"
    GLOBAL = "global"


_ACTION_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
_KEBAB_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_ROLE_LIKE = {"admin", "super_admin", "tenant_admin", "viewer", "developer", "operator", "approver", "owner"}


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    code: str
    command: str
    risk: RiskClass
    resource_type: str
    scope_level: ScopeLevel
    required_capabilities: tuple[str, ...]
    side_effect: SideEffectClass = SideEffectClass.READ
    method: str | None = None
    path_template: str | None = None
    environment_mode: EnvironmentMode = EnvironmentMode.NONE
    description: str = ""

    def __post_init__(self) -> None:
        if not _ACTION_CODE_RE.fullmatch(self.code):
            raise ActionRegistryError("INVALID_ACTION_CODE", f"invalid stable dot action code: {self.code}")
        if not _KEBAB_RE.fullmatch(self.command):
            raise ActionRegistryError("INVALID_COMMAND", f"invalid kebab command: {self.command}")
        if not self.resource_type or self.resource_type == "workspace":
            raise ActionRegistryError("INVALID_RESOURCE_TYPE", "resource_type must be stable and must not be workspace")
        for capability in self.required_capabilities:
            if capability in _ROLE_LIKE or capability.startswith("role:"):
                raise ActionRegistryError("ROLE_USED_AS_CAPABILITY", "roles must be bundles, not direct capabilities")
            if capability == "*":
                raise ActionRegistryError("WILDCARD_CAPABILITY_FORBIDDEN", "wildcard capability is forbidden")

    @property
    def is_write(self) -> bool:
        return self.side_effect not in {SideEffectClass.NONE, SideEffectClass.READ}


class ActionRegistry:
    def __init__(self, actions: Iterable[ActionDefinition] = ()):
        self._by_code: dict[str, ActionDefinition] = {}
        self._by_command: dict[tuple[str, str], ActionDefinition] = {}
        for action in actions:
            self.register(action)

    def register(self, action: ActionDefinition) -> None:
        if action.code in self._by_code:
            raise ActionRegistryError("DUPLICATE_ACTION_CODE", f"duplicate action code: {action.code}")
        command_key = (action.resource_type, action.command)
        if command_key in self._by_command:
            raise ActionRegistryError(
                "DUPLICATE_ACTION_COMMAND",
                f"duplicate command for {action.resource_type}: {action.command}",
            )
        self._by_code[action.code] = action
        self._by_command[command_key] = action

    def get(self, code: str) -> ActionDefinition:
        try:
            return self._by_code[code]
        except KeyError as exc:
            raise ActionRegistryError("UNKNOWN_ACTION", f"unknown action: {code}") from exc

    def command(self, resource_type: str, command: str) -> ActionDefinition:
        try:
            return self._by_command[(resource_type, command)]
        except KeyError as exc:
            raise ActionRegistryError("UNKNOWN_COMMAND", f"unknown command: {resource_type}:{command}") from exc

    def all(self) -> tuple[ActionDefinition, ...]:
        return tuple(self._by_code.values())


def build_default_p10_action_registry() -> ActionRegistry:
    """Small signed P10 registry slice; route wiring remains future work."""

    return ActionRegistry(
        (
            ActionDefinition(
                code="automation.job.request_disable",
                command="request-disable",
                risk=RiskClass.R3,
                resource_type="automation_job",
                scope_level=ScopeLevel.PROJECT,
                required_capabilities=("automation.job.request_disable",),
                side_effect=SideEffectClass.WRITE,
                method="POST",
                path_template="/v2/tenants/{tenant_id}/projects/{project_id}/automation/jobs/{job_id}:request-disable",
                environment_mode=EnvironmentMode.BINDING_REQUIRED,
            ),
            ActionDefinition(
                code="content.reveal.request",
                command="request-reveal",
                risk=RiskClass.R1,
                resource_type="content_ref",
                scope_level=ScopeLevel.PROJECT,
                required_capabilities=("content.reveal.request",),
                side_effect=SideEffectClass.READ,
                method="POST",
                path_template="/v2/tenants/{tenant_id}/projects/{project_id}/content/{content_ref}:request-reveal",
                environment_mode=EnvironmentMode.NONE,
            ),
            ActionDefinition(
                code="revision.create",
                command="create",
                risk=RiskClass.R2,
                resource_type="agent_revision",
                scope_level=ScopeLevel.AGENT,
                required_capabilities=("revision.create",),
                side_effect=SideEffectClass.WRITE,
                method="POST",
                path_template="/v2/tenants/{tenant_id}/projects/{project_id}/agents/{agent_id}/revisions",
                environment_mode=EnvironmentMode.NONE,
            ),
        )
    )
