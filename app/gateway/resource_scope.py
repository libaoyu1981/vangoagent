"""Canonical CPv2 ResourceScope, VersionSelector and QueryContext.

The helpers here are pure and side-effect free.  They validate path/selector
scope before downstream repositories are allowed to read object payloads.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class ScopeContractError(ValueError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class ScopeLevel(StrEnum):
    PLATFORM = "platform"
    TENANT = "tenant"
    PROJECT = "project"
    AGENT = "agent"


class EnvironmentMode(StrEnum):
    NONE = "none"
    BINDING_REQUIRED = "binding_required"
    SHARED_READONLY = "shared_readonly"


_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def _validate_stable_id(name: str, value: str | None, *, required: bool) -> None:
    if not value:
        if required:
            raise ScopeContractError(f"{name.upper()}_REQUIRED", f"{name} is required", status_code=422)
        return
    if not _STABLE_ID_RE.fullmatch(value):
        raise ScopeContractError(f"{name.upper()}_INVALID", f"{name} must be a stable canonical id", status_code=422)


@dataclass(frozen=True, slots=True)
class ResourceScope:
    scope_level: ScopeLevel
    tenant_id: str | None = None
    project_id: str | None = None
    agent_id: str | None = None
    environment_id: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "scope_level", ScopeLevel(self.scope_level))
        _validate_stable_id("tenant_id", self.tenant_id, required=self.scope_level != ScopeLevel.PLATFORM)
        _validate_stable_id(
            "project_id",
            self.project_id,
            required=self.scope_level in {ScopeLevel.PROJECT, ScopeLevel.AGENT},
        )
        _validate_stable_id("agent_id", self.agent_id, required=self.scope_level == ScopeLevel.AGENT)
        _validate_stable_id("environment_id", self.environment_id, required=False)
        _validate_stable_id("resource_id", self.resource_id, required=False)
        if self.scope_level == ScopeLevel.PLATFORM and any((self.tenant_id, self.project_id, self.agent_id)):
            raise ScopeContractError("PLATFORM_SCOPE_CONFLICT", "platform scope must not include tenant/project/agent")
        if self.scope_level == ScopeLevel.TENANT and any((self.project_id, self.agent_id)):
            raise ScopeContractError("TENANT_SCOPE_CONFLICT", "tenant scope must not include project/agent")
        if self.scope_level == ScopeLevel.PROJECT and self.agent_id:
            raise ScopeContractError("PROJECT_SCOPE_CONFLICT", "project scope must not include agent_id")

    def assert_environment_mode(self, mode: EnvironmentMode, *, command_is_write: bool = False) -> None:
        mode = EnvironmentMode(mode)
        if mode == EnvironmentMode.NONE and self.environment_id:
            raise ScopeContractError(
                "ENVIRONMENT_NOT_APPLICABLE",
                "environment_id is forbidden for this resource",
                status_code=422,
            )
        if mode == EnvironmentMode.BINDING_REQUIRED and not self.environment_id:
            raise ScopeContractError("ENVIRONMENT_REQUIRED", "environment_id is required", status_code=422)
        if mode == EnvironmentMode.SHARED_READONLY and command_is_write:
            raise ScopeContractError(
                "SHARED_READONLY_WRITE_FORBIDDEN",
                "shared_readonly resources do not allow writes",
                status_code=403,
            )

    def assert_same_authority(self, other: "ResourceScope") -> None:
        compared = ("tenant_id", "project_id", "agent_id", "environment_id", "resource_type", "resource_id")
        for field_name in compared:
            own = getattr(self, field_name)
            foreign = getattr(other, field_name)
            if own and foreign and own != foreign:
                raise ScopeContractError(
                    "RESOURCE_SCOPE_MISMATCH",
                    f"{field_name} mismatch between requested and object scope",
                    status_code=403,
                )

    def normalized(self) -> dict[str, str | None]:
        return {
            "scope_level": self.scope_level.value,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "agent_id": self.agent_id,
            "environment_id": self.environment_id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
        }


@dataclass(frozen=True, slots=True)
class VersionSelector:
    revision_id: str | None = None
    deployment_id: str | None = None
    endpoint_id: str | None = None
    traffic_policy_id: str | None = None
    as_of: str | None = None

    def normalized(self) -> dict[str, str | None]:
        return {
            "revision_id": self.revision_id,
            "deployment_id": self.deployment_id,
            "endpoint_id": self.endpoint_id,
            "traffic_policy_id": self.traffic_policy_id,
            "as_of": self.as_of,
        }

    def assert_consistent(
        self,
        scope: ResourceScope,
        selector_records: dict[str, ResourceScope],
    ) -> None:
        selected_ids = (
            self.revision_id,
            self.deployment_id,
            self.endpoint_id,
            self.traffic_policy_id,
        )
        selected_scopes = [selector_records[item] for item in selected_ids if item and item in selector_records]
        if len(selected_scopes) != len([item for item in selected_ids if item]):
            raise ScopeContractError("VERSION_SELECTOR_CONFLICT", "selector contains unknown version id", status_code=409)
        for selected_scope in selected_scopes:
            try:
                scope.assert_same_authority(selected_scope)
            except ScopeContractError as exc:
                raise ScopeContractError("VERSION_SELECTOR_CONFLICT", exc.detail, status_code=409) from exc
        for first, second in zip(selected_scopes, selected_scopes[1:], strict=False):
            try:
                first.assert_same_authority(second)
            except ScopeContractError as exc:
                raise ScopeContractError("VERSION_SELECTOR_CONFLICT", exc.detail, status_code=409) from exc


@dataclass(frozen=True, slots=True)
class QueryContext:
    window_from: str | None = None
    window_to: str | None = None
    timezone: str | None = None
    filters: tuple[tuple[str, str], ...] = ()
    sort: tuple[str, ...] = ("-created_at", "id")
    cursor: str | None = None
    limit: int = 50

    @classmethod
    def from_mapping(
        cls,
        data: dict[str, Any],
        *,
        allowed_filters: set[str] | None = None,
        allowed_sort: set[str] | None = None,
    ) -> "QueryContext":
        allowed_filters = allowed_filters or set()
        allowed_sort = allowed_sort or {"-created_at", "id"}
        raw_filters = dict(data.get("filters") or {})
        unknown_filters = sorted(set(raw_filters) - allowed_filters)
        if unknown_filters:
            raise ScopeContractError("QUERY_FILTER_UNSUPPORTED", f"unsupported filters: {', '.join(unknown_filters)}")
        sort = tuple(data.get("sort") or ("-created_at", "id"))
        unknown_sort = sorted({item.lstrip("-") for item in sort} - {item.lstrip("-") for item in allowed_sort})
        if unknown_sort:
            raise ScopeContractError("QUERY_SORT_UNSUPPORTED", f"unsupported sort fields: {', '.join(unknown_sort)}")
        limit = int(data.get("limit") or 50)
        if limit < 1 or limit > 500:
            raise ScopeContractError("QUERY_LIMIT_INVALID", "limit must be between 1 and 500", status_code=422)
        return cls(
            window_from=data.get("from"),
            window_to=data.get("to"),
            timezone=data.get("timezone"),
            filters=tuple(sorted((str(k), str(v)) for k, v in raw_filters.items())),
            sort=sort,
            cursor=data.get("cursor"),
            limit=limit,
        )

    def normalized(self) -> dict[str, Any]:
        return {
            "from": self.window_from,
            "to": self.window_to,
            "timezone": self.timezone,
            "filters": list(self.filters),
            "sort": list(self.sort),
            "cursor": self.cursor,
            "limit": self.limit,
        }

    def cache_key(
        self,
        *,
        subject_id: str,
        capability_version: str,
        scope: ResourceScope,
        selector: VersionSelector,
        resource_id: str | None = None,
        contract_version: str = "p10.v1",
    ) -> str:
        payload = {
            "contract_version": contract_version,
            "subject_id": subject_id,
            "capability_version": capability_version,
            "scope": scope.normalized(),
            "selector": selector.normalized(),
            "query": self.normalized(),
            "resource_id": resource_id,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=_json_default)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


@dataclass(frozen=True, slots=True)
class ResourceDto:
    id: str
    version: int
    resource_scope: ResourceScope
    owner: dict[str, str]
    status: str
    allowed_actions: tuple[str, ...] = ()
    denied_actions: dict[str, dict[str, Any]] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "resource_scope": self.resource_scope.normalized(),
            "owner": dict(self.owner),
            "status": self.status,
            "allowed_actions": list(self.allowed_actions),
            "denied_actions": self.denied_actions,
        }
