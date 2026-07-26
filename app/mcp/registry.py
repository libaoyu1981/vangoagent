from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal
from urllib.parse import urlparse

from vango_harness.tools.base import NETWORK_ACCESS_LEVELS, SANDBOX_PROFILES, ToolMetadata

Transport = Literal["stdio", "http"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(item) for item in value if str(item))


def _as_static_tools(value: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    tools: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        tools.append({
            "name": name,
            "description": str(item.get("description") or ""),
            "parameters": dict(item.get("parameters") or item.get("input_schema") or {}),
        })
    return tuple(tools)


def _as_scope(value: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(value, dict):
        return {"tenant_ids": (), "projects": (), "profile_keys": ()}
    return {
        "tenant_ids": _as_tuple(value.get("tenant_ids") or value.get("tenants")),
        "projects": _as_tuple(value.get("projects")),
        "profile_keys": _as_tuple(value.get("profile_keys") or value.get("profiles")),
    }


def _safe_url(value: str | None) -> str:
    parsed = urlparse(str(value or ""))
    if not parsed.scheme or not parsed.netloc:
        return ""
    return parsed._replace(params="", query="", fragment="").geturl()


def safe_name(value: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9_]+", "_", str(value).strip())
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return normalized.lower() or "unnamed"


def mcp_registration_name(server_name: str, tool_name: str) -> str:
    return f"mcp__{safe_name(server_name)}__{safe_name(tool_name)}"


def normalize_tool_metadata(raw: dict[str, Any] | None) -> ToolMetadata:
    raw = raw or {}
    risk_level = raw.get("risk_level", "medium")
    if risk_level not in {"low", "medium", "high"}:
        risk_level = "medium"
    side_effect = raw.get("side_effect", "read")
    if side_effect not in {"none", "read", "write"}:
        side_effect = "read"
    audit_level = raw.get("audit_level", "standard")
    if audit_level not in {"none", "standard", "high"}:
        audit_level = "standard"
    requires_approval = bool(raw.get("requires_approval", False))
    if side_effect == "write" or risk_level == "high":
        requires_approval = True
    timeout_ms = raw.get("timeout_ms")
    try:
        timeout_ms = int(timeout_ms) if timeout_ms is not None else None
    except (TypeError, ValueError):
        timeout_ms = None
    sandbox_profile = str(raw.get("sandbox_profile") or raw.get("sandbox") or "").strip()
    if sandbox_profile and sandbox_profile not in SANDBOX_PROFILES:
        sandbox_profile = ""
    network_access = str(raw.get("network_access") or "none").strip()
    if network_access not in NETWORK_ACCESS_LEVELS:
        network_access = "none"
    return ToolMetadata(
        risk_level=risk_level,
        data_domains=_as_tuple(raw.get("data_domains")),
        side_effect=side_effect,
        requires_approval=requires_approval,
        idempotency_key=raw.get("idempotency_key"),
        timeout_ms=timeout_ms,
        rate_limit=raw.get("rate_limit"),
        audit_level=audit_level,
        sandbox_profile=sandbox_profile or None,
        network_access=network_access,  # type: ignore[arg-type]
        network_allowlist=_as_tuple(raw.get("network_allowlist") or raw.get("allowed_base_urls")),
        network_deny_reason=str(raw.get("network_deny_reason") or ""),
    )


@dataclass(frozen=True)
class McpServerSpec:
    name: str
    transport: Transport
    command: str | None = None
    args: tuple[str, ...] = ()
    enabled: bool = True
    display_name: str = ""
    project: str | None = None
    trust_level: str = "internal"
    command_allowlist: tuple[str, ...] = ()
    cwd: str | None = None
    env_policy: Literal["allowlist", "replace"] = "allowlist"
    env_allowlist: tuple[str, ...] = ("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONPATH")
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    timeout_ms: int = 60000
    discovery_timeout_ms: int = 10000
    health_timeout_ms: int = 3000
    enabled_tools: tuple[str, ...] = ()
    disabled_tools: tuple[str, ...] = ()
    tool_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    server_metadata: dict[str, Any] = field(default_factory=dict)
    allowed_base_urls: tuple[str, ...] = ()
    allow_private_base_urls: bool = False
    auth_type: str = "none"
    oauth_secret_ref: str | None = None
    oauth2_1: dict[str, Any] = field(default_factory=dict)
    mtls: dict[str, Any] = field(default_factory=dict)
    beta_enabled: bool = False
    beta_scope: dict[str, tuple[str, ...]] = field(default_factory=lambda: {"tenant_ids": (), "projects": (), "profile_keys": ()})
    rate_limit_per_minute: int = 30
    kill_switch: bool = False
    static_tools: tuple[dict[str, Any], ...] = ()

    def bridge_config(self) -> dict[str, Any]:
        if self.transport != "stdio" or not self.command:
            raise ValueError(f"MCP server {self.name} is not a stdio server")
        return {
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "cwd": self.cwd,
            "env_policy": self.env_policy,
            "env_allowlist": list(self.env_allowlist),
            "env": dict(self.env),
            "command_allowlist": list(self.command_allowlist or (self.command,)),
            "timeout_ms": self.timeout_ms,
        }

    def command_allowed(self) -> bool:
        if self.transport != "stdio" or not self.command:
            return False
        return self.command in set(self.command_allowlist or (self.command,))

    def safe_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "display_name": self.display_name or self.name,
            "project": self.project,
            "transport": self.transport,
            "enabled": self.enabled,
            "trust_level": self.trust_level,
            "command": self.command,
            "args": list(self.args),
            "command_allowlist": list(self.command_allowlist or (self.command,) if self.command else ()),
            "env_policy": self.env_policy,
            "env_allowlist": list(self.env_allowlist),
            "timeout_ms": self.timeout_ms,
            "discovery_timeout_ms": self.discovery_timeout_ms,
            "health_timeout_ms": self.health_timeout_ms,
            "server_metadata": dict(self.server_metadata),
            "url": _safe_url(self.url),
            "allowed_base_urls": list(self.allowed_base_urls),
            "allow_private_base_urls": self.allow_private_base_urls,
            "auth_type": self.auth_type,
            "oauth_secret_ref": self.oauth_secret_ref,
            "oauth_secret_included": False,
            "oauth2_1": _safe_secretref_dict(self.oauth2_1),
            "mtls": _safe_secretref_dict(self.mtls),
            "beta_enabled": self.beta_enabled,
            "beta_scope": {key: list(value) for key, value in self.beta_scope.items()},
            "rate_limit_per_minute": self.rate_limit_per_minute,
            "kill_switch": self.kill_switch,
            "static_tool_count": len(self.static_tools),
        }


@dataclass
class McpServerHealth:
    name: str
    status: Literal["disabled", "healthy", "degraded", "unhealthy"] = "disabled"
    last_checked_at: str | None = None
    last_error: str | None = None
    tool_count: int = 0

    def mark(self, status: Literal["disabled", "healthy", "degraded", "unhealthy"], *, error: str | None = None, tool_count: int | None = None) -> None:
        self.status = status
        self.last_checked_at = _utc_now()
        self.last_error = error
        if tool_count is not None:
            self.tool_count = tool_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "last_checked_at": self.last_checked_at,
            "last_error": self.last_error,
            "tool_count": self.tool_count,
        }


@dataclass(frozen=True)
class McpToolDescriptor:
    server_name: str
    project_code: str | None
    transport: str
    registration_name: str
    tool_name: str
    description: str
    parameters: dict[str, Any]
    metadata: ToolMetadata
    permission_codes: tuple[str, ...]
    enabled: bool
    disabled_reason: str = ""
    health_status: str = "unknown"
    supports_rls: bool = False
    source: str = "mcp"

    def to_catalog_dict(self) -> dict[str, Any]:
        primary_permission = self.permission_codes[0] if self.permission_codes else ""
        return {
            "tool_name": self.registration_name,
            "display_name": self.tool_name,
            "project_code": self.project_code or "",
            "required_permission": primary_permission,
            "required_permissions": list(self.permission_codes),
            "group": "mcp",
            "action": "use",
            "risk_level": self.metadata.risk_level,
            "data_domains": list(self.metadata.data_domains),
            "supports_audit": self.metadata.audit_level != "none",
            "supports_rls": self.supports_rls,
            "enabled": self.enabled,
            "sort": 900,
            "surface": "tool",
            "description": self.description,
            "source": self.source,
            "mcp_server": self.server_name,
            "mcp_transport": self.transport,
            "mcp_tool": self.tool_name,
            "health_status": self.health_status,
            "requires_approval": self.metadata.requires_approval,
            "side_effect": self.metadata.side_effect,
            "audit_level": self.metadata.audit_level,
            "sandbox_profile": self.metadata.sandbox_profile,
            "network_access": self.metadata.network_access,
            "network_allowlist": list(self.metadata.network_allowlist),
            "network_deny_reason": self.metadata.network_deny_reason,
            "disabled_reason": self.disabled_reason,
        }


def _server_from_dict(raw: dict[str, Any]) -> McpServerSpec:
    transport = raw.get("transport", "stdio")
    if transport not in {"stdio", "http"}:
        transport = "stdio"
    command = raw.get("command")
    command_allowlist = _as_tuple(raw.get("command_allowlist"))
    if command and not command_allowlist:
        command_allowlist = (str(command),)
    timeout_ms = int(raw.get("timeout_ms") or 60000)
    http = raw.get("http") or {}
    if not isinstance(http, dict):
        http = {}
    auth = raw.get("auth") or raw.get("oauth") or {}
    if not isinstance(auth, dict):
        auth = {}
    beta = raw.get("beta") or raw.get("http_beta") or {}
    if not isinstance(beta, dict):
        beta = {}
    oauth_secret_ref = str(
        raw.get("oauth_secret_ref")
        or auth.get("secret_ref")
        or auth.get("oauth_secret_ref")
        or ""
    ).strip() or None
    auth_type = str(raw.get("auth_type") or auth.get("type") or ("oauth_bearer" if oauth_secret_ref else "none")).strip()
    oauth2_1 = auth.get("oauth2_1") or raw.get("oauth2_1") or {}
    if not isinstance(oauth2_1, dict):
        oauth2_1 = {}
    mtls = raw.get("mtls") or http.get("mtls") or {}
    if not isinstance(mtls, dict):
        mtls = {}
    try:
        rate_limit_per_minute = int(raw.get("rate_limit_per_minute") or http.get("rate_limit_per_minute") or 30)
    except (TypeError, ValueError):
        rate_limit_per_minute = 30
    return McpServerSpec(
        name=str(raw["name"]),
        display_name=str(raw.get("display_name") or raw["name"]),
        enabled=raw.get("enabled", True) is not False,
        project=raw.get("project") or raw.get("project_code") or raw.get("name"),
        transport=transport,  # type: ignore[arg-type]
        command=str(command) if command else None,
        args=_as_tuple(raw.get("args")),
        trust_level=str(raw.get("trust_level") or "internal"),
        command_allowlist=command_allowlist,
        cwd=raw.get("cwd"),
        env_policy="replace" if raw.get("env_policy") == "replace" else "allowlist",
        env_allowlist=_as_tuple(raw.get("env_allowlist")) or ("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONPATH"),
        env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
        url=raw.get("url"),
        timeout_ms=timeout_ms,
        discovery_timeout_ms=int(raw.get("discovery_timeout_ms") or 10000),
        health_timeout_ms=int(raw.get("health_timeout_ms") or 3000),
        enabled_tools=_as_tuple(raw.get("enabled_tools")),
        disabled_tools=_as_tuple(raw.get("disabled_tools")),
        tool_metadata=dict(raw.get("tool_metadata") or {}),
        server_metadata=dict(raw.get("server_metadata") or {}),
        allowed_base_urls=_as_tuple(
            raw.get("allowed_base_urls")
            or raw.get("endpoint_allowlist")
            or http.get("allowed_base_urls")
            or http.get("endpoint_allowlist")
        ),
        allow_private_base_urls=bool(raw.get("allow_private_base_urls") or http.get("allow_private_base_urls")),
        auth_type=auth_type,
        oauth_secret_ref=oauth_secret_ref,
        oauth2_1={str(k): v for k, v in oauth2_1.items()},
        mtls={str(k): v for k, v in mtls.items()},
        beta_enabled=bool(raw.get("beta_enabled") or beta.get("enabled")),
        beta_scope=_as_scope(raw.get("beta_scope") or beta.get("scope")),
        rate_limit_per_minute=rate_limit_per_minute,
        kill_switch=bool(raw.get("kill_switch") or beta.get("kill_switch")),
        static_tools=_as_static_tools(raw.get("static_tools") or raw.get("tools")),
    )


def load_mcp_config(path_or_data: str | Path | dict[str, Any]) -> list[McpServerSpec]:
    if isinstance(path_or_data, (str, Path)):
        data = json.loads(Path(path_or_data).read_text(encoding="utf-8"))
    else:
        data = path_or_data
    servers = data.get("servers") or []
    return [_server_from_dict(server) for server in servers]


def _safe_secretref_dict(value: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, item in value.items():
        if "secret" in key.lower() or "token" in key.lower() or "key_ref" in key.lower() or key.endswith("_ref"):
            safe[str(key)] = str(item) if str(item).startswith("env://") or str(item).startswith("vault://") else "<redacted-ref>"
            continue
        safe[str(key)] = item
    return safe


def permission_map(descriptors: Iterable[McpToolDescriptor]) -> dict[str, list[str]]:
    return {
        item.registration_name: list(item.permission_codes)
        for item in descriptors
        if item.enabled and item.permission_codes
    }
