"""MCP stdio bridge for exposing remote MCP tools as harness tools."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
import inspect
import json
import os
import time
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..context import RunContext
from ..messages import ToolResult
from .base import ToolMetadata


class MCPToolProxy:
    """Wrap one remote MCP tool as a harness tool."""

    def __init__(
        self,
        server_params: StdioServerParameters,
        name: str,
        description: str,
        parameters: dict,
        rls_attrs: tuple[str, ...] = (),
        *,
        remote_name: str | None = None,
        metadata: ToolMetadata | None = None,
        server_name: str = "",
        server_transport: str = "stdio",
        timeout_ms: int = 60000,
        approval_adapter: Any | None = None,
        session: "PersistentMCPStdioSession | None" = None,
    ):
        self._params = server_params
        self.name = name
        self._remote_name = remote_name or name
        self.description = description
        self.parameters = parameters
        self._rls_attrs = tuple(rls_attrs)
        self.metadata = metadata or ToolMetadata()
        self.source = "mcp"
        self.server_name = server_name
        self.server_transport = server_transport
        self.mcp_tool_name = self._remote_name
        self.timeout_ms = max(int(timeout_ms or 60000), 1)
        self._approval_adapter = approval_adapter
        self._session = session

    def _meta(self, started_at: float, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        meta = {
            "source": "mcp",
            "mcp_server": self.server_name,
            "mcp_transport": self.server_transport,
            "mcp_tool": self._remote_name,
            "duration_ms": int((time.perf_counter() - started_at) * 1000),
        }
        if extra:
            meta.update(extra)
        return meta

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        call_args = {k: v for k, v in (args or {}).items() if k not in self._rls_attrs}
        for key in self._rls_attrs:
            value = ctx.identity.attrs.get(key)
            if value not in (None, ""):
                call_args[key] = value

        started_at = time.perf_counter()
        try:
            if self._session is not None:
                result = await self._session.call_tool(self._remote_name, call_args, timeout_ms=self.timeout_ms)
            else:
                async with stdio_client(self._params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await asyncio.wait_for(
                            session.call_tool(self._remote_name, call_args),
                            timeout=self.timeout_ms / 1000,
                        )
        except TimeoutError:
            return ToolResult(
                tool_call_id="",
                content=f"Tool {self.name} timed out",
                is_error=True,
                meta=self._meta(started_at, {"exec_error": True, "error_type": "timeout"}),
            )
        except Exception as exc:
            return ToolResult(
                tool_call_id="",
                content=f"Tool {self.name} failed: {type(exc).__name__}: {exc}",
                is_error=True,
                meta=self._meta(started_at, {"exec_error": True, "error_type": type(exc).__name__}),
            )

        text = "".join(
            getattr(chunk, "text", "")
            for chunk in (result.content or [])
            if getattr(chunk, "type", None) == "text"
        ) or "{}"
        if getattr(result, "isError", False):
            return ToolResult(
                tool_call_id="",
                content=text or f"Tool {self.name} returned an error",
                is_error=True,
                meta=self._meta(started_at, {"exec_error": True}),
            )

        try:
            payload = json.loads(text)
        except Exception:
            payload = {"content": text, "meta": {}}
        result_meta = payload.get("meta", {}) if isinstance(payload.get("meta", {}), dict) else {}
        return ToolResult(
            tool_call_id="",
            content=payload.get("content", ""),
            is_error=bool(payload.get("is_error", False)),
            meta=self._meta(started_at, result_meta),
        )

    async def prepare_approval(self, args: dict, ctx: RunContext) -> dict:
        if self._approval_adapter is None:
            return {
                "blocked": True,
                "message": "MCP tool requires approval but no controlled approval adapter is registered.",
                "preview": {
                    "approval_error": "missing_approval_adapter",
                    "mcp_server": self.server_name,
                    "mcp_tool": self._remote_name,
                },
            }
        return await _maybe_await(self._approval_adapter.prepare_approval(self, args, ctx))

    async def commit_approval(self, approval: dict, ctx: RunContext) -> ToolResult:
        if self._approval_adapter is None:
            return ToolResult(
                tool_call_id=approval.get("tool_call_id") or "",
                is_error=True,
                content="MCP approval commit blocked: missing approval adapter.",
                meta={"approval_error": "missing_approval_adapter"},
            )
        return await _maybe_await(self._approval_adapter.commit_approval(self, approval, ctx))


async def _maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


class MCPBridge:
    """Discover MCP stdio tools and build safe server parameters."""

    def __init__(
        self,
        servers: list[dict],
        cwd: str | None = None,
        extra_env: dict | None = None,
        rls_attrs: tuple[str, ...] = (),
    ):
        self.servers = servers
        self.cwd = cwd
        self.extra_env = extra_env or {}
        self.rls_attrs = tuple(rls_attrs)

    def _params(self, server: dict) -> StdioServerParameters:
        command = str(server["command"])
        allow_commands = set(server.get("command_allowlist") or [command])
        if command not in allow_commands:
            raise ValueError(f"MCP stdio command is not allowlisted: {command}")

        allowlist = tuple(server.get("env_allowlist") or ("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONPATH"))
        if server.get("env_policy") == "replace":
            env: dict[str, str] = {}
        else:
            env = {key: os.environ[key] for key in allowlist if key in os.environ}
        env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": self.cwd or ""})
        env.update({str(k): str(v) for k, v in self.extra_env.items()})
        env.update({str(k): str(v) for k, v in (server.get("env") or {}).items()})

        cwd = server.get("cwd") or self.cwd
        return StdioServerParameters(
            command=command,
            args=list(server.get("args") or []),
            cwd=cwd,
            env=env,
            encoding="utf-8",
        )

    async def discover_remote_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for server in self.servers:
            params = self._params(server)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    for item in listed.tools:
                        tools.append(
                            {
                                "server": server,
                                "params": params,
                                "name": item.name,
                                "description": item.description,
                                "parameters": item.inputSchema,
                            }
                        )
        return tools

    async def discover(self) -> list[MCPToolProxy]:
        proxies: list[MCPToolProxy] = []
        for item in await self.discover_remote_tools():
            server = item.get("server") or {}
            proxies.append(
                MCPToolProxy(
                    item["params"],
                    item["name"],
                    item.get("description") or "",
                    item.get("parameters") or {},
                    self.rls_attrs,
                    server_name=server.get("name", ""),
                    timeout_ms=int(server.get("timeout_ms") or 60000),
                )
            )
        return proxies


@dataclass
class PersistentMCPStdioSession:
    """Long-lived stdio MCP session with serialized RPC and circuit breaker."""

    server_name: str
    params: StdioServerParameters
    health_timeout_ms: int = 3000
    max_failures: int = 3
    cooldown_seconds: int = 60
    _stack: AsyncExitStack | None = field(default=None, init=False, repr=False)
    _session: ClientSession | None = field(default=None, init=False, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)
    _failure_count: int = field(default=0, init=False)
    _circuit_open_until: float = field(default=0.0, init=False)
    _last_connected_at: float = field(default=0.0, init=False)
    _last_checked_at: float = field(default=0.0, init=False)
    _last_error: str = field(default="", init=False)
    _status: str = field(default="not_connected", init=False)

    async def call_tool(self, name: str, args: dict[str, Any], *, timeout_ms: int) -> Any:
        self._assert_circuit_closed()
        async with self._lock:
            self._assert_circuit_closed()
            session = await self._ensure_session()
            try:
                result = await asyncio.wait_for(session.call_tool(name, args), timeout=max(timeout_ms, 1) / 1000)
            except Exception as exc:
                await self._mark_failure(exc)
                raise
            self._mark_success()
            return result

    async def keepalive(self) -> bool:
        self._assert_circuit_closed()
        async with self._lock:
            self._assert_circuit_closed()
            session = await self._ensure_session()
            try:
                await asyncio.wait_for(session.list_tools(), timeout=max(self.health_timeout_ms, 1) / 1000)
            except Exception as exc:
                await self._mark_failure(exc)
                raise
            self._mark_success()
            return True

    async def close(self) -> None:
        stack, self._stack = self._stack, None
        self._session = None
        if stack is not None:
            await stack.aclose()
        self._status = "closed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "server_name": self.server_name,
            "transport": "stdio",
            "status": self._status,
            "failure_count": self._failure_count,
            "circuit_open": self._circuit_open_until > time.monotonic(),
            "circuit_open_until_ms": int(max(self._circuit_open_until - time.monotonic(), 0) * 1000),
            "last_connected_at": self._last_connected_at,
            "last_checked_at": self._last_checked_at,
            "last_error": self._last_error[:300],
        }

    async def _ensure_session(self) -> ClientSession:
        if self._session is not None:
            return self._session
        stack = AsyncExitStack()
        read, write = await stack.enter_async_context(stdio_client(self.params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        self._stack = stack
        self._session = session
        self._last_connected_at = time.time()
        self._status = "connected"
        self._last_error = ""
        return session

    def _assert_circuit_closed(self) -> None:
        if self._circuit_open_until > time.monotonic():
            self._status = "circuit_open"
            raise RuntimeError("mcp_server_circuit_open")

    async def _mark_failure(self, exc: Exception) -> None:
        self._failure_count += 1
        self._last_checked_at = time.time()
        self._last_error = f"{type(exc).__name__}: {exc}"[:300]
        self._status = "unhealthy"
        await self.close()
        if self._failure_count >= self.max_failures:
            self._circuit_open_until = time.monotonic() + self.cooldown_seconds
            self._status = "circuit_open"
        else:
            self._status = "unhealthy"

    def _mark_success(self) -> None:
        self._failure_count = 0
        self._last_checked_at = time.time()
        self._last_error = ""
        self._status = "healthy"


class MCPStdioSessionPool:
    def __init__(self) -> None:
        self._sessions: dict[str, PersistentMCPStdioSession] = {}

    def register(
        self,
        server_name: str,
        params: StdioServerParameters,
        *,
        health_timeout_ms: int = 3000,
    ) -> PersistentMCPStdioSession:
        existing = self._sessions.get(server_name)
        if existing is not None:
            return existing
        session = PersistentMCPStdioSession(server_name, params, health_timeout_ms=health_timeout_ms)
        self._sessions[server_name] = session
        return session

    async def keepalive_all(self) -> dict[str, Any]:
        results: dict[str, Any] = {}
        for name, session in list(self._sessions.items()):
            try:
                await session.keepalive()
                results[name] = {"ok": True, "status": session.to_dict()}
            except Exception as exc:
                results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "status": session.to_dict()}
        return results

    async def close_all(self) -> None:
        for session in list(self._sessions.values()):
            await session.close()

    def prune(self, active_server_names: set[str]) -> None:
        for name in list(self._sessions):
            if name not in active_server_names:
                self._sessions.pop(name, None)

    def status(self) -> dict[str, Any]:
        return {
            "schema_version": "p1h-5.mcp-stdio-session-pool.v1",
            "session_count": len(self._sessions),
            "servers": {name: session.to_dict() for name, session in sorted(self._sessions.items())},
        }
