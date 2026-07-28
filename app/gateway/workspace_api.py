"""Actor-scoped HTTP API for the Community Workspace aggregate."""

from __future__ import annotations

import inspect
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, TypeAlias

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.workspaces.bootstrap import CommunityWorkspaceRuntime
from app.workspaces.contracts import (
    ActorContext,
    AgentInstanceRecord,
    AgentInstanceStatus,
    WorkspaceControlError,
    WorkspaceRecord,
    validate_idempotency_key,
)
from vango_harness.context import Identity, TenantContext


IdentityResolver: TypeAlias = Callable[
    [Request],
    Identity | None | Awaitable[Identity | None],
]
TenantResolver: TypeAlias = Callable[[Identity], TenantContext | str]

_IF_MATCH_RE = re.compile(r'^"v([1-9][0-9]{0,18})"$')
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_REQUEST_BODY_BYTES = 16 * 1024
_MAX_SIGNED_BIGINT = 9_223_372_036_854_775_807
_ADMIN_ROLES = frozenset({"admin", "super_admin"})
_SCOPE_FIELDS = frozenset(
    {
        "tenant",
        "tenant_id",
        "tenantId",
        "installation_scope_id",
        "installationScopeId",
        "owner_subject_id",
        "ownerSubjectId",
        "is_default",
        "isDefault",
        "status",
        "version",
        "workspace_id",
        "workspaceId",
    }
)

_DOMAIN_HTTP_STATUS = {
    "AGENT_VERSION_CONFLICT": 412,
    "WORKSPACE_VERSION_CONFLICT": 412,
    "IDEMPOTENCY_KEY_REUSED": 409,
    "AGENT_STATE_CONFLICT": 409,
    "COMMUNITY_QUOTA_DRIFT": 409,
    "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED": 403,
    "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED": 403,
    "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED": 403,
    "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED": 403,
    "COMMUNITY_WORKSPACE_STATE_BUSY": 503,
    "WORKSPACE_DEFAULT_CONFLICT": 409,
    "WORKSPACE_SLUG_CONFLICT": 409,
}
_NOT_FOUND_CODES = frozenset(
    {
        "AGENT_INSTANCE_NOT_FOUND",
        "AGENT_NOT_FOUND",
        "WORKSPACE_NOT_FOUND",
        "WORKSPACE_TENANT_MISMATCH",
    }
)
_INPUT_CODES = frozenset(
    {
        "AGENT_PROFILE_KEY_INVALID",
        "AGENT_VERSION_INVALID",
        "DISABLED_REASON_INVALID",
        "IDEMPOTENCY_KEY_INVALID",
        "IDEMPOTENCY_KEY_REQUIRED",
        "WORKSPACE_NAME_INVALID",
        "WORKSPACE_NAME_REQUIRED",
        "WORKSPACE_SLUG_INVALID",
        "WORKSPACE_SLUG_REQUIRED",
        "WORKSPACE_VERSION_INVALID",
    }
)
_RETRYABLE_CODES = frozenset(
    {
        "CONTROL_SCHEMA_UNAVAILABLE",
        "WORKSPACE_CONTROL_STORAGE_UNAVAILABLE",
    }
)


class _ApiInputError(ValueError):
    def __init__(self, code: str, detail: str, *, status: int = 422) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status


def create_workspace_router(
    *,
    runtime: CommunityWorkspaceRuntime,
    resolve_identity: IdentityResolver,
    resolve_tenant: TenantResolver,
) -> APIRouter:
    """Create a router whose authority dependencies are supplied by Gateway.

    ``resolve_tenant`` receives only the authenticated Identity.  The API never
    forwards request headers or body fields to tenant resolution.
    """

    router = APIRouter(prefix="/v1/workspaces", tags=["workspaces"])

    @router.get("")
    async def list_workspaces(request: Request) -> JSONResponse:
        operation = "workspace.list"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=False,
                capability="workspace.read",
            )
            runtime.require_actor_scope(actor)
            workspace, agents = _current_aggregate(runtime, actor)
            body = {
                "data": [
                    {
                        **_workspace_body(workspace),
                        "agents": [_agent_body(item) for item in agents],
                    }
                ],
                "meta": _community_meta(agents),
            }
            return _json(body)
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.read",
            )

    @router.post("")
    async def create_workspace(request: Request) -> JSONResponse:
        operation = "workspace.create"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=True,
                capability="workspace:current:manage",
            )
            runtime.require_actor_scope(actor)
            idempotency_key = _idempotency_key(request)
            body = await _json_object(request, required=True)
            _reject_untrusted_scope(body)
            _require_exact_fields(body, required={"slug", "name"})
            workspace = runtime.service_required().create_workspace(
                actor=actor,
                idempotency_key=idempotency_key,
                slug=_required_string(body, "slug"),
                name=_required_string(body, "name"),
                is_default=False,
            )
            return _json(
                {"data": _workspace_body(workspace)},
                status=201,
                etag=workspace.version,
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.create",
            )

    @router.get("/{workspace_id}")
    async def get_workspace(workspace_id: str, request: Request) -> JSONResponse:
        operation = "workspace.get"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=False,
                capability="workspace.read",
            )
            runtime.require_actor_scope(actor)
            workspace, agents = _current_aggregate(runtime, actor)
            if workspace.workspace_id != workspace_id:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_FOUND",
                    "Workspace was not found",
                )
            return _json(
                {
                    "data": {
                        **_workspace_body(workspace),
                        "agents": [_agent_body(item) for item in agents],
                    },
                    "meta": _community_meta(agents),
                },
                etag=workspace.version,
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.read",
            )

    @router.patch("/{workspace_id}")
    async def update_workspace(
        workspace_id: str,
        request: Request,
    ) -> JSONResponse:
        operation = "workspace.update"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=True,
                capability="workspace:current:manage",
            )
            runtime.require_actor_scope(actor)
            idempotency_key = _idempotency_key(request)
            expected_version = _if_match_version(request)
            body = await _json_object(request, required=True)
            _reject_untrusted_scope(body)
            _require_exact_fields(body, required={"name"})
            workspace = runtime.service_required().update_workspace(
                actor=actor,
                idempotency_key=idempotency_key,
                workspace_id=workspace_id,
                name=_required_string(body, "name"),
                expected_version=expected_version,
            )
            return _json(
                {"data": _workspace_body(workspace)},
                etag=workspace.version,
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.update_current",
            )

    @router.delete("/{workspace_id}")
    async def delete_workspace(
        workspace_id: str,
        request: Request,
    ) -> JSONResponse:
        operation = "workspace.delete"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=True,
                capability="workspace:current:manage",
            )
            runtime.require_actor_scope(actor)
            workspace = runtime.service_required().get_workspace(
                actor=actor,
                workspace_id=workspace_id,
            )
            code = (
                "COMMUNITY_DEFAULT_WORKSPACE_DELETE_FORBIDDEN"
                if workspace.is_default
                else "COMMUNITY_WORKSPACE_DELETE_FORBIDDEN"
            )
            raise WorkspaceControlError(
                code,
                "community source edition does not delete Workspaces",
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.update_current",
            )

    @router.get("/{workspace_id}/agents")
    async def list_agents(
        workspace_id: str,
        request: Request,
    ) -> JSONResponse:
        operation = "agent.list"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=False,
                capability="workspace.read",
            )
            runtime.require_actor_scope(actor)
            workspace, agents = _current_aggregate(runtime, actor)
            if workspace.workspace_id != workspace_id:
                raise WorkspaceControlError(
                    "WORKSPACE_NOT_FOUND",
                    "Workspace was not found",
                )
            return _json(
                {
                    "data": [_agent_body(item) for item in agents],
                    "meta": _community_meta(agents),
                }
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="workspace.read",
            )

    @router.post("/{workspace_id}/agents/{profile_key}:enable")
    async def enable_agent(
        workspace_id: str,
        profile_key: str,
        request: Request,
    ) -> JSONResponse:
        operation = "agent.enable"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=True,
                capability="agent:official:toggle",
            )
            runtime.require_actor_scope(actor)
            idempotency_key = _idempotency_key(request)
            expected_version = _if_match_version(request)
            body = await _json_object(request, required=False)
            _reject_untrusted_scope(body)
            _require_exact_fields(body, required=set())
            runtime.service_required().catalog.resolve(profile_key)
            agent = runtime.service_required().enable_agent(
                actor=actor,
                idempotency_key=idempotency_key,
                workspace_id=workspace_id,
                profile_key=profile_key,
                expected_version=expected_version,
            )
            return _json(
                {"data": _agent_body(agent)},
                etag=agent.version,
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="agent.profile.toggle_official",
            )

    @router.post("/{workspace_id}/agents/{profile_key}:disable")
    async def disable_agent(
        workspace_id: str,
        profile_key: str,
        request: Request,
    ) -> JSONResponse:
        operation = "agent.disable"
        try:
            actor, _ = await _read_actor(
                request,
                resolve_identity=resolve_identity,
                resolve_tenant=resolve_tenant,
                mutation=True,
                capability="agent:official:toggle",
            )
            runtime.require_actor_scope(actor)
            idempotency_key = _idempotency_key(request)
            expected_version = _if_match_version(request)
            body = await _json_object(request, required=False)
            _reject_untrusted_scope(body)
            _require_exact_fields(
                body,
                required=set(),
                optional={"disabled_reason"},
            )
            agent_instance_id = runtime.agent_instance_id_for_profile(
                actor,
                profile_key=profile_key,
                workspace_id=workspace_id,
            )
            disabled_reason = body.get("disabled_reason")
            if disabled_reason is not None and not isinstance(disabled_reason, str):
                raise _ApiInputError(
                    "DISABLED_REASON_INVALID",
                    "disabled_reason must be a string",
                )
            if isinstance(disabled_reason, str) and (
                not disabled_reason.strip() or len(disabled_reason.strip()) > 256
            ):
                raise _ApiInputError(
                    "DISABLED_REASON_INVALID",
                    "disabled_reason must contain between 1 and 256 characters",
                )
            updated = runtime.service_required().disable_agent(
                actor=actor,
                idempotency_key=idempotency_key,
                agent_instance_id=agent_instance_id,
                expected_version=expected_version,
                disabled_reason=disabled_reason,
            )
            return _json(
                {"data": _agent_body(updated)},
                etag=updated.version,
            )
        except Exception as error:
            return _error_response(
                request,
                error,
                operation=operation,
                capability="agent.profile.toggle_official",
            )

    return router


async def _read_actor(
    request: Request,
    *,
    resolve_identity: IdentityResolver,
    resolve_tenant: TenantResolver,
    mutation: bool,
    capability: str,
) -> tuple[ActorContext, Identity]:
    identity_result = resolve_identity(request)
    identity = (
        await identity_result
        if inspect.isawaitable(identity_result)
        else identity_result
    )
    if identity is None:
        raise _ApiInputError(
            "AUTHENTICATION_REQUIRED",
            "authentication is required",
            status=401,
        )
    if mutation and not _can_mutate(identity, capability):
        raise _ApiInputError(
            "WORKSPACE_MUTATION_FORBIDDEN",
            "the authenticated actor cannot mutate Community Workspace state",
            status=403,
        )
    try:
        tenant = resolve_tenant(identity)
        tenant_id = (
            tenant.tenant_id if isinstance(tenant, TenantContext) else str(tenant)
        ).strip()
    except Exception as error:
        raise _ApiInputError(
            "TENANT_CONTEXT_REQUIRED",
            "a trusted tenant context is required",
            status=403,
        ) from error
    if not tenant_id:
        raise _ApiInputError(
            "TENANT_CONTEXT_REQUIRED",
            "a trusted tenant context is required",
            status=403,
        )
    return (
        ActorContext(tenant_id=tenant_id, subject_id=identity.user_id),
        identity,
    )


def _can_mutate(identity: Identity, capability: str) -> bool:
    roles = set(identity.roles or [])
    permissions = set(identity.permissions or [])
    if roles & _ADMIN_ROLES or "*" in permissions:
        return True
    allowed = {
        "workspace:current:manage",
        "agent:official:toggle",
    }
    return capability in permissions and capability in allowed


def _current_aggregate(
    runtime: CommunityWorkspaceRuntime,
    actor: ActorContext,
) -> tuple[WorkspaceRecord, tuple[AgentInstanceRecord, ...]]:
    agents = runtime.list_profile_instances(actor)
    workspace = runtime.service_required().get_default_workspace(actor=actor)
    if workspace is None:
        raise WorkspaceControlError(
            "WORKSPACE_NOT_FOUND",
            "Workspace was not found",
        )
    return workspace, agents


def _workspace_body(workspace: WorkspaceRecord) -> dict[str, Any]:
    return {
        "workspace_id": workspace.workspace_id,
        "slug": workspace.slug,
        "name": workspace.name,
        "status": workspace.status.value,
        "is_default": workspace.is_default,
        "version": workspace.version,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
    }


def _agent_body(agent: AgentInstanceRecord) -> dict[str, Any]:
    return {
        "agent_instance_id": agent.agent_instance_id,
        "workspace_id": agent.workspace_id,
        "profile_key": agent.profile_key,
        "project_id": agent.project_id,
        "status": agent.status.value,
        "enabled": agent.status is AgentInstanceStatus.ENABLED,
        "disabled_reason": agent.disabled_reason,
        "version": agent.version,
        "created_at": agent.created_at,
        "updated_at": agent.updated_at,
    }


def _community_meta(
    agents: tuple[AgentInstanceRecord, ...],
) -> dict[str, Any]:
    return {
        "edition": "community",
        "workspace": {"current": 1, "limit": 1},
        "enabled_agents": {
            "current": sum(
                item.status is AgentInstanceStatus.ENABLED for item in agents
            ),
            "limit": 3,
        },
        "allowed_profile_keys": ["crm", "erp", "mall"],
    }


def _idempotency_key(request: Request) -> str:
    value = request.headers.get("idempotency-key")
    if value is None or not value.strip():
        raise _ApiInputError(
            "IDEMPOTENCY_KEY_REQUIRED",
            "Idempotency-Key is required",
        )
    try:
        return validate_idempotency_key(value)
    except WorkspaceControlError as error:
        raise _ApiInputError(error.code, "Idempotency-Key is invalid") from error


def _if_match_version(request: Request) -> int:
    value = request.headers.get("if-match")
    if value is None or not value.strip():
        raise _ApiInputError(
            "PRECONDITION_REQUIRED",
            'a strong If-Match header such as "v1" is required',
            status=428,
        )
    match = _IF_MATCH_RE.fullmatch(value.strip())
    if match is None:
        raise _ApiInputError(
            "IF_MATCH_INVALID",
            'If-Match must contain one strong entity-tag in the form "vN"',
        )
    version = int(match.group(1))
    if version > _MAX_SIGNED_BIGINT:
        raise _ApiInputError(
            "IF_MATCH_INVALID",
            "If-Match version is outside the supported range",
        )
    return version


async def _json_object(
    request: Request,
    *,
    required: bool,
) -> dict[str, Any]:
    declared_length = request.headers.get("content-length")
    if declared_length:
        try:
            parsed_length = int(declared_length)
        except ValueError as error:
            raise _ApiInputError(
                "REQUEST_BODY_INVALID",
                "request body length is invalid",
            ) from error
        if parsed_length < 0:
            raise _ApiInputError(
                "REQUEST_BODY_INVALID",
                "request body length is invalid",
            )
        if parsed_length > _MAX_REQUEST_BODY_BYTES:
            raise _ApiInputError(
                "REQUEST_BODY_TOO_LARGE",
                "request body exceeds the Workspace API limit",
                status=413,
            )
    raw = await request.body()
    if len(raw) > _MAX_REQUEST_BODY_BYTES:
        raise _ApiInputError(
            "REQUEST_BODY_TOO_LARGE",
            "request body exceeds the Workspace API limit",
            status=413,
        )
    if not raw:
        if required:
            raise _ApiInputError(
                "REQUEST_BODY_REQUIRED",
                "a JSON request body is required",
            )
        return {}
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _ApiInputError(
            "REQUEST_BODY_INVALID",
            "request body must be a valid JSON object",
        ) from error
    if not isinstance(value, dict):
        raise _ApiInputError(
            "REQUEST_BODY_INVALID",
            "request body must be a JSON object",
        )
    return value


def _reject_untrusted_scope(body: Mapping[str, Any]) -> None:
    if set(body) & _SCOPE_FIELDS:
        raise _ApiInputError(
            "UNTRUSTED_SCOPE_INPUT",
            "tenant, installation, owner, status, and version are server-controlled",
        )


def _require_exact_fields(
    body: Mapping[str, Any],
    *,
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    optional = optional or set()
    missing = required - set(body)
    unexpected = set(body) - required - optional
    if missing or unexpected:
        raise _ApiInputError(
            "REQUEST_BODY_INVALID",
            "request body fields do not match this operation",
        )


def _required_string(body: Mapping[str, Any], field: str) -> str:
    value = body.get(field)
    if not isinstance(value, str) or not value.strip():
        raise _ApiInputError(
            f"{field.upper()}_REQUIRED",
            f"{field} must be a non-empty string",
        )
    return value


def _json(
    body: Any,
    *,
    status: int = 200,
    etag: int | None = None,
) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = f'"v{etag}"'
    return JSONResponse(body, status_code=status, headers=headers)


def _error_response(
    request: Request,
    error: Exception,
    *,
    operation: str,
    capability: str,
) -> JSONResponse:
    if isinstance(error, _ApiInputError):
        return _problem(
            request,
            status=error.status,
            code=error.code,
            detail=error.detail,
            operation=operation,
            capability=capability,
        )
    if isinstance(error, WorkspaceControlError):
        code = error.code
        if code in _NOT_FOUND_CODES:
            normalized_code = (
                "AGENT_NOT_FOUND"
                if code.startswith("AGENT_")
                else "WORKSPACE_NOT_FOUND"
            )
            return _problem(
                request,
                status=404,
                code=normalized_code,
                detail=(
                    "Agent Instance was not found"
                    if normalized_code == "AGENT_NOT_FOUND"
                    else "Workspace was not found"
                ),
                operation=operation,
                capability=capability,
            )
        status = _DOMAIN_HTTP_STATUS.get(code)
        if status is None and code in _INPUT_CODES:
            status = 422
        if status is None and (
            code.startswith("CONTROL_")
            or code.startswith("WORKSPACE_CONTROL_")
            or code.endswith("_INTEGRITY_FAILED")
            or code.endswith("_INTEGRITY_ERROR")
        ):
            status = 503
        if status is None and code in {
            "COMMUNITY_DEFAULT_WORKSPACE_DELETE_FORBIDDEN",
            "COMMUNITY_WORKSPACE_DELETE_FORBIDDEN",
        }:
            status = 403
        if status is None:
            status = 409
        return _problem(
            request,
            status=status,
            code=code,
            detail=_public_detail(code),
            operation=operation,
            capability=capability,
            retryable=error.retryable or code in _RETRYABLE_CODES,
        )
    return _problem(
        request,
        status=503,
        code="WORKSPACE_CONTROL_UNAVAILABLE",
        detail="Workspace authority is temporarily unavailable",
        operation=operation,
        capability=capability,
        retryable=True,
    )


def workspace_error_response(
    request: Request,
    error: Exception,
    *,
    operation: str,
    capability: str,
) -> JSONResponse:
    """Narrow public adapter for chat/profile Community runtime rejections."""

    return _error_response(
        request,
        error,
        operation=operation,
        capability=capability,
    )


def _problem(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str,
    operation: str,
    capability: str,
    retryable: bool = False,
) -> JSONResponse:
    body = {
        "type": (
            "https://docs.vangoagent.example/problems/" + code.lower().replace("_", "-")
        ),
        "title": _title(code),
        "status": status,
        "code": code,
        "detail": detail,
        "operation": operation,
        "capability": capability,
        "request_id": _safe_request_id(request),
        "retryable": retryable,
    }
    return JSONResponse(
        body,
        status_code=status,
        media_type="application/problem+json",
        headers={"Cache-Control": "no-store"},
    )


def _safe_request_id(request: Request) -> str:
    candidate = str(request.headers.get("x-request-id") or "").strip()
    if candidate and _SAFE_REQUEST_ID_RE.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


def _title(code: str) -> str:
    return code.replace("_", " ").title()


def _public_detail(code: str) -> str:
    details = {
        "AGENT_VERSION_CONFLICT": "Agent Instance version is no longer current",
        "COMMUNITY_AGENT_ENABLE_LIMIT_EXCEEDED": "社区源码版最多启用 3 个 Agent。",
        "COMMUNITY_AGENT_INSTANCE_DISABLED": "该 Agent 当前已禁用，请先在工作空间中启用。",
        "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED": "社区源码版仅提供 CRM、ERP、Mall。",
        "COMMUNITY_AGENT_SELECTOR_CONFLICT": "Agent 选择参数互相冲突，请刷新后重试。",
        "COMMUNITY_DEFAULT_WORKSPACE_DELETE_FORBIDDEN": "社区源码版不能删除默认工作空间。",
        "COMMUNITY_WORKSPACE_AGENT_LIMIT_EXCEEDED": "社区源码版每个工作空间最多启用 3 个 Agent。",
        "COMMUNITY_WORKSPACE_DELETE_FORBIDDEN": "社区源码版不提供工作空间删除能力。",
        "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED": "社区源码版仅支持 1 个工作空间。",
        "IDEMPOTENCY_KEY_REUSED": "Idempotency-Key was already used for a different request",
        "WORKSPACE_VERSION_CONFLICT": "Workspace version is no longer current",
    }
    return details.get(code, "Workspace operation was rejected")
