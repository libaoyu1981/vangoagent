from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Iterable

from mcp import StdioServerParameters

from app.security.network_policy import NetworkPolicy
from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.tools.mcp_bridge import MCPBridge, MCPStdioSessionPool, MCPToolProxy

from .approval_adapters import McpApprovalAdapterRegistry
from .http_proxy import HTTPMCPToolProxy, HTTPMCPSessionPool
from .registry import (
    McpServerHealth,
    McpServerSpec,
    McpToolDescriptor,
    load_mcp_config,
    mcp_registration_name,
    normalize_tool_metadata,
    permission_map,
)

logger = logging.getLogger(__name__)


class McpManager:
    """Static MCP server manager owned by the gateway process."""

    def __init__(
        self,
        specs: Iterable[McpServerSpec],
        *,
        cwd: str | None = None,
        projects: Any = None,
        approval_adapters: McpApprovalAdapterRegistry | None = None,
    ):
        self.specs = list(specs)
        self.cwd = cwd
        self.projects = projects
        self.approval_adapters = approval_adapters or McpApprovalAdapterRegistry()
        self.health: dict[str, McpServerHealth] = {spec.name: McpServerHealth(spec.name) for spec in self.specs}
        self.descriptors: list[McpToolDescriptor] = []
        self.stdio_session_pool = MCPStdioSessionPool()
        self.http_session_pool = HTTPMCPSessionPool()
        self.loaded_config_hash = _specs_hash(self.specs)
        self.loaded_catalog_hash = ""
        self.last_refresh_error = ""

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        cwd: str | None = None,
        projects: Any = None,
        approval_adapters: McpApprovalAdapterRegistry | None = None,
    ) -> "McpManager":
        return cls(load_mcp_config(path), cwd=cwd, projects=projects, approval_adapters=approval_adapters)

    def _project(self, spec: McpServerSpec):
        if not self.projects or not spec.project:
            return None
        getter = getattr(self.projects, "get", None)
        if callable(getter):
            return getter(spec.project)
        return None

    def _rls_attrs(self, spec: McpServerSpec) -> tuple[str, ...]:
        project = self._project(spec)
        return tuple(getattr(project, "mcp_rls_attrs", ()) or ())

    def _project_code(self, spec: McpServerSpec) -> str | None:
        project = self._project(spec)
        return getattr(project, "key", None) or spec.project

    def _tool_raw(self, spec: McpServerSpec, tool_name: str) -> dict[str, Any]:
        return dict((spec.tool_metadata or {}).get(tool_name) or {})

    def _tool_permissions(self, spec: McpServerSpec, tool_name: str) -> tuple[str, ...]:
        raw = self._tool_raw(spec, tool_name)
        value = raw.get("permission_codes")
        if value is None:
            value = raw.get("permissions")
        if isinstance(value, str):
            return (value,) if value else ()
        return tuple(str(item) for item in (value or []) if str(item))

    def _disabled_descriptor(
        self,
        spec: McpServerSpec,
        remote: dict[str, Any],
        reason: str,
        *,
        health_status: str = "disabled",
    ) -> McpToolDescriptor:
        tool_name = str(remote.get("name") or "")
        metadata = normalize_tool_metadata(self._tool_raw(spec, tool_name))
        return McpToolDescriptor(
            server_name=spec.name,
            project_code=self._project_code(spec),
            transport=spec.transport,
            registration_name=mcp_registration_name(spec.name, tool_name),
            tool_name=tool_name,
            description=str(remote.get("description") or ""),
            parameters=dict(remote.get("parameters") or {}),
            metadata=metadata,
            permission_codes=self._tool_permissions(spec, tool_name),
            enabled=False,
            disabled_reason=reason,
            health_status=health_status,
            supports_rls=bool(self._rls_attrs(spec)),
        )

    def build_tool_from_remote(
        self,
        spec: McpServerSpec,
        remote: dict[str, Any],
        params: StdioServerParameters,
        *,
        existing_names: set[str],
    ) -> tuple[McpToolDescriptor, MCPToolProxy | None]:
        tool_name = str(remote.get("name") or "")
        registration_name = mcp_registration_name(spec.name, tool_name)
        metadata = normalize_tool_metadata(self._tool_raw(spec, tool_name))
        permission_codes = self._tool_permissions(spec, tool_name)
        approval_adapter = None
        enabled = True
        disabled_reason = ""

        if not tool_name:
            enabled = False
            disabled_reason = "missing_tool_name"
        elif spec.enabled_tools and tool_name not in spec.enabled_tools:
            enabled = False
            disabled_reason = "not_in_enabled_tools"
        elif tool_name in spec.disabled_tools:
            enabled = False
            disabled_reason = "disabled_by_config"
        elif registration_name in existing_names:
            enabled = False
            disabled_reason = "tool_name_collision"
        elif not permission_codes:
            enabled = False
            disabled_reason = "missing_permission_mapping"
        elif _requires_sandbox_declaration(metadata) and not metadata.sandbox_profile:
            enabled = False
            disabled_reason = "missing_sandbox_profile"
        elif metadata.network_access == "allowlist" and not metadata.network_allowlist:
            enabled = False
            disabled_reason = "missing_network_allowlist"
        elif metadata.requires_approval:
            approval_adapter = self.approval_adapters.get(spec.name, tool_name)
            if approval_adapter is None:
                enabled = False
                disabled_reason = "missing_approval_adapter"

        if enabled:
            approval_adapter = self.approval_adapters.get(spec.name, tool_name) if metadata.requires_approval else None

        descriptor = McpToolDescriptor(
            server_name=spec.name,
            project_code=self._project_code(spec),
            transport=spec.transport,
            registration_name=registration_name,
            tool_name=tool_name,
            description=str(remote.get("description") or ""),
            parameters=dict(remote.get("parameters") or {}),
            metadata=metadata,
            permission_codes=permission_codes,
            enabled=enabled,
            disabled_reason=disabled_reason,
            health_status="healthy" if enabled else "disabled",
            supports_rls=bool(self._rls_attrs(spec)),
        )
        if not enabled:
            return descriptor, None

        proxy = MCPToolProxy(
            params,
            registration_name,
            descriptor.description,
            descriptor.parameters,
            self._rls_attrs(spec),
            remote_name=tool_name,
            metadata=metadata,
            server_name=spec.name,
            server_transport=spec.transport,
            timeout_ms=metadata.timeout_ms or spec.timeout_ms,
            approval_adapter=approval_adapter,
            session=self.stdio_session_pool.register(spec.name, params, health_timeout_ms=spec.health_timeout_ms),
        )
        existing_names.add(registration_name)
        return descriptor, proxy

    def build_http_tool_from_remote(
        self,
        spec: McpServerSpec,
        remote: dict[str, Any],
        *,
        existing_names: set[str],
        server_denial: str = "",
    ) -> tuple[McpToolDescriptor, HTTPMCPToolProxy | None]:
        tool_name = str(remote.get("name") or "")
        registration_name = mcp_registration_name(spec.name, tool_name)
        metadata = normalize_tool_metadata(self._tool_raw(spec, tool_name))
        permission_codes = self._tool_permissions(spec, tool_name)
        approval_adapter = None
        enabled = True
        disabled_reason = ""

        if server_denial:
            enabled = False
            disabled_reason = server_denial
        elif not tool_name:
            enabled = False
            disabled_reason = "missing_tool_name"
        elif spec.enabled_tools and tool_name not in spec.enabled_tools:
            enabled = False
            disabled_reason = "not_in_enabled_tools"
        elif tool_name in spec.disabled_tools:
            enabled = False
            disabled_reason = "disabled_by_config"
        elif registration_name in existing_names:
            enabled = False
            disabled_reason = "tool_name_collision"
        elif not permission_codes:
            enabled = False
            disabled_reason = "missing_permission_mapping"
        elif _requires_sandbox_declaration(metadata) and not metadata.sandbox_profile:
            enabled = False
            disabled_reason = "missing_sandbox_profile"
        elif metadata.network_access == "allowlist" and not metadata.network_allowlist:
            enabled = False
            disabled_reason = "missing_network_allowlist"
        elif metadata.requires_approval:
            approval_adapter = self.approval_adapters.get(spec.name, tool_name)
            if approval_adapter is None:
                enabled = False
                disabled_reason = "missing_approval_adapter"

        if enabled:
            approval_adapter = self.approval_adapters.get(spec.name, tool_name) if metadata.requires_approval else None

        descriptor = McpToolDescriptor(
            server_name=spec.name,
            project_code=self._project_code(spec),
            transport=spec.transport,
            registration_name=registration_name,
            tool_name=tool_name,
            description=str(remote.get("description") or ""),
            parameters=dict(remote.get("parameters") or {}),
            metadata=metadata,
            permission_codes=permission_codes,
            enabled=enabled,
            disabled_reason=disabled_reason,
            health_status="healthy" if enabled else "disabled",
            supports_rls=bool(self._rls_attrs(spec)),
        )
        if not enabled:
            return descriptor, None

        proxy = HTTPMCPToolProxy(
            endpoint=str(spec.url or ""),
            name=registration_name,
            remote_name=tool_name,
            description=descriptor.description,
            parameters=descriptor.parameters,
            metadata=metadata,
            server_name=spec.name,
            timeout_ms=metadata.timeout_ms or spec.timeout_ms,
            network_policy=NetworkPolicy(
                allowed_base_urls=spec.allowed_base_urls,
                allow_private_hosts=spec.allowed_base_urls if spec.allow_private_base_urls else (),
            ),
            beta_scope=spec.beta_scope,
            rate_limit_per_minute=spec.rate_limit_per_minute,
            auth_type=spec.auth_type,
            oauth_secret_ref=spec.oauth_secret_ref,
            session_pool=self.http_session_pool,
        )
        existing_names.add(registration_name)
        return descriptor, proxy

    async def discover_enabled_servers(self, *, existing_tool_names: Iterable[str] = ()) -> list[Any]:
        self.descriptors = []
        proxies: list[MCPToolProxy] = []
        existing_names = set(existing_tool_names)
        for spec in self.specs:
            health = self.health.setdefault(spec.name, McpServerHealth(spec.name))
            if not spec.enabled:
                health.mark("disabled", error="disabled_by_config", tool_count=0)
                continue
            if spec.transport == "http":
                enabled_count, http_proxies = self._discover_http_static_tools(spec, existing_names)
                proxies.extend(http_proxies)
                server_denial = _http_server_denial(spec)
                status = "healthy" if enabled_count else ("disabled" if server_denial else "degraded")
                health.mark(status, error=server_denial or None, tool_count=enabled_count)
                self.http_session_pool.register(spec.name, str(spec.url or ""))
                continue
            if spec.transport != "stdio":
                health.mark("disabled", error="unsupported_transport", tool_count=0)
                continue
            if spec.trust_level != "internal":
                health.mark("disabled", error="unsupported_trust_level", tool_count=0)
                continue
            if not spec.command_allowed():
                health.mark("disabled", error="command_not_allowlisted", tool_count=0)
                continue

            try:
                bridge = MCPBridge([spec.bridge_config()], cwd=spec.cwd or self.cwd, rls_attrs=self._rls_attrs(spec))
                remote_tools = await asyncio.wait_for(
                    bridge.discover_remote_tools(),
                    timeout=max(spec.discovery_timeout_ms, 1) / 1000,
                )
                enabled_count = 0
                for remote in remote_tools:
                    descriptor, proxy = self.build_tool_from_remote(
                        spec,
                        remote,
                        remote["params"],
                        existing_names=existing_names,
                    )
                    self.descriptors.append(descriptor)
                    if proxy is not None:
                        proxies.append(proxy)
                        enabled_count += 1
                health.mark("healthy" if enabled_count else "degraded", tool_count=enabled_count)
            except Exception as exc:
                logger.warning("MCP discover failed: server=%s error=%s: %s", spec.name, type(exc).__name__, exc)
                health.mark("unhealthy", error=f"{type(exc).__name__}: {exc}", tool_count=0)
        self.loaded_catalog_hash = self.catalog_hash()
        self.stdio_session_pool.prune({spec.name for spec in self.specs if spec.transport == "stdio"})
        self.http_session_pool.prune({spec.name for spec in self.specs if spec.transport == "http"})
        return proxies

    def _discover_http_static_tools(self, spec: McpServerSpec, existing_names: set[str]) -> tuple[int, list[HTTPMCPToolProxy]]:
        server_denial = _http_server_denial(spec)
        if not spec.static_tools and not server_denial:
            server_denial = "missing_static_tool_catalog"
        enabled_count = 0
        proxies: list[HTTPMCPToolProxy] = []
        for remote in spec.static_tools or ({"name": "__server__", "description": "", "parameters": {}},):
            descriptor, proxy = self.build_http_tool_from_remote(
                spec,
                remote,
                existing_names=existing_names,
                server_denial=server_denial,
            )
            self.descriptors.append(descriptor)
            if proxy is not None:
                enabled_count += 1
                proxies.append(proxy)
        return enabled_count, proxies

    def tool_permission_map(self) -> dict[str, list[str]]:
        return permission_map(self.descriptors)

    def safe_servers(self) -> list[dict[str, Any]]:
        rows = []
        runtime = self.runtime_status()
        drift = self.drift_status()
        for spec in self.specs:
            item = spec.safe_dict()
            item["health"] = self.health.get(spec.name, McpServerHealth(spec.name)).to_dict()
            item["runtime"] = (runtime.get("stdio", {}).get("servers", {}) or {}).get(spec.name) or (
                runtime.get("http", {}).get("servers", {}) or {}
            ).get(spec.name) or {}
            item["drift"] = (drift.get("servers") or {}).get(spec.name, {})
            rows.append(item)
        return rows

    def safe_tools(self, *, include_disabled: bool = True, project: str | None = None) -> list[dict[str, Any]]:
        rows = []
        for descriptor in self.descriptors:
            if project and descriptor.project_code != project:
                continue
            if not include_disabled and not descriptor.enabled:
                continue
            rows.append(descriptor.to_catalog_dict())
        return rows

    def catalog_entries(self, project: str | None = None, *, include_disabled: bool = True) -> list[dict[str, Any]]:
        return self.safe_tools(include_disabled=include_disabled, project=project)

    def readiness(self, *, required: bool = False) -> dict[str, Any]:
        servers = self.safe_servers()
        bad = [
            item for item in servers
            if item.get("enabled") and item.get("health", {}).get("status") in {"unhealthy"}
        ]
        ok = not (required and bad)
        return {
            "ok": ok,
            "required": required,
            "servers": servers,
            "tool_count": sum(1 for item in self.descriptors if item.enabled),
            "runtime": self.runtime_status(),
            "drift": self.drift_status(),
        }

    async def refresh_specs(self, specs: Iterable[McpServerSpec], *, existing_tool_names: Iterable[str] = ()) -> list[Any]:
        self.specs = list(specs)
        self.loaded_config_hash = _specs_hash(self.specs)
        self.health = {spec.name: self.health.get(spec.name, McpServerHealth(spec.name)) for spec in self.specs}
        try:
            proxies = await self.discover_enabled_servers(existing_tool_names=existing_tool_names)
            self.last_refresh_error = ""
            return proxies
        except Exception as exc:
            self.last_refresh_error = f"{type(exc).__name__}: {exc}"[:300]
            raise

    async def keepalive(self) -> dict[str, Any]:
        return {
            "schema_version": "p1h-5.mcp-keepalive.v1",
            "stdio": await self.stdio_session_pool.keepalive_all(),
            "http": self.http_session_pool.status(),
        }

    async def close(self) -> None:
        await self.stdio_session_pool.close_all()
        await self.http_session_pool.close_all()

    def set_server_kill_switch(self, server_name: str, enabled: bool, *, reason: str = "") -> dict[str, Any]:
        spec = next((item for item in self.specs if item.name == server_name), None)
        if spec is None:
            raise ValueError(f"unknown MCP server: {server_name}")
        if spec.transport != "http":
            raise ValueError("runtime kill-switch is currently supported for HTTP MCP servers")
        state = self.http_session_pool.set_kill_switch(server_name, enabled, reason=reason)
        if enabled:
            self.health.setdefault(server_name, McpServerHealth(server_name)).mark("disabled", error="runtime_server_kill_switch")
        return state

    def runtime_status(self) -> dict[str, Any]:
        return {
            "schema_version": "p1h-5.mcp-runtime.v1",
            "stdio": self.stdio_session_pool.status(),
            "http": self.http_session_pool.status(),
            "loaded_config_hash": self.loaded_config_hash,
            "loaded_catalog_hash": self.loaded_catalog_hash,
            "current_catalog_hash": self.catalog_hash(),
            "last_refresh_error": self.last_refresh_error,
        }

    def catalog_hash(self) -> str:
        safe = [item.to_catalog_dict() for item in sorted(self.descriptors, key=lambda row: row.registration_name)]
        return _stable_hash(safe)

    def drift_status(self) -> dict[str, Any]:
        current_catalog_hash = self.catalog_hash()
        return {
            "schema_version": "p1h-5.mcp-drift.v1",
            "config_hash": self.loaded_config_hash,
            "loaded_catalog_hash": self.loaded_catalog_hash,
            "current_catalog_hash": current_catalog_hash,
            "catalog_drift_detected": bool(self.loaded_catalog_hash and self.loaded_catalog_hash != current_catalog_hash),
            "servers": {
                spec.name: {
                    "config_hash": _stable_hash(spec.safe_dict()),
                    "static_tool_count": len(spec.static_tools),
                    "kill_switch": spec.kill_switch,
                    "beta_enabled": spec.beta_enabled,
                }
                for spec in self.specs
            },
        }


def _requires_sandbox_declaration(metadata: Any) -> bool:
    return metadata.risk_level == "high" or metadata.side_effect == "write"


def _http_server_denial(spec: McpServerSpec) -> str:
    if spec.transport != "http":
        return ""
    if spec.trust_level not in {"internal", "trusted_beta"}:
        return "unsupported_trust_level"
    if not spec.beta_enabled:
        return "http_mcp_beta_not_enabled"
    if spec.kill_switch:
        return "server_kill_switch"
    if not spec.url:
        return "missing_http_endpoint"
    if not spec.allowed_base_urls:
        return "missing_endpoint_allowlist"
    decision = NetworkPolicy(
        allowed_base_urls=spec.allowed_base_urls,
        allow_private_hosts=spec.allowed_base_urls if spec.allow_private_base_urls else (),
        resolve_dns=False,
    ).validate_url(str(spec.url))
    if not decision.allowed:
        return decision.reason
    if not any(spec.beta_scope.get(key) for key in ("tenant_ids", "projects", "profile_keys")):
        return "missing_beta_scope"
    if spec.auth_type not in {"none", "oauth_bearer"}:
        return "unsupported_auth_type"
    if spec.auth_type == "oauth_bearer":
        if not spec.oauth_secret_ref:
            return "missing_oauth_secret_ref"
        if parse_secret_ref(spec.oauth_secret_ref) is None:
            return "invalid_oauth_secret_ref"
    if (spec.mtls or {}).get("enabled"):
        if not (spec.mtls or {}).get("client_cert_ref") or not (spec.mtls or {}).get("client_key_ref"):
            return "missing_mtls_secret_ref"
    return ""


def _stable_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _specs_hash(specs: Iterable[McpServerSpec]) -> str:
    return _stable_hash([spec.safe_dict() for spec in specs])
