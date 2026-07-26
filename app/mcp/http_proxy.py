from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

import httpx

from app.security.network_policy import NetworkPolicy
from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from vango_harness.run_events import record_run_event
from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver
from vango_harness.tools.base import ToolMetadata


@dataclass
class FixedWindowRateLimiter:
    limit_per_minute: int
    calls: deque[float] = field(default_factory=deque)

    def allow(self, now: float | None = None) -> bool:
        if self.limit_per_minute <= 0:
            return False
        ts = time.monotonic() if now is None else now
        window_start = ts - 60
        while self.calls and self.calls[0] < window_start:
            self.calls.popleft()
        if len(self.calls) >= self.limit_per_minute:
            return False
        self.calls.append(ts)
        return True


@dataclass
class HTTPMCPServerRuntimeState:
    server_name: str
    endpoint: str
    failure_count: int = 0
    circuit_open_until: float = 0.0
    runtime_kill_switch: bool = False
    runtime_kill_reason: str = ""
    last_error: str = ""
    last_status: str = "not_called"
    last_checked_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "server_name": self.server_name,
            "transport": "http",
            "endpoint": self.endpoint,
            "status": "runtime_killed" if self.runtime_kill_switch else self.last_status,
            "failure_count": self.failure_count,
            "circuit_open": self.circuit_open_until > time.monotonic(),
            "circuit_open_until_ms": int(max(self.circuit_open_until - time.monotonic(), 0) * 1000),
            "runtime_kill_switch": self.runtime_kill_switch,
            "runtime_kill_reason": self.runtime_kill_reason,
            "last_error": self.last_error[:300],
            "last_checked_at": self.last_checked_at,
        }


class HTTPMCPSessionPool:
    """Per-server HTTP client pool plus runtime kill-switch and circuit breaker."""

    def __init__(self, *, max_failures: int = 3, cooldown_seconds: int = 60):
        self.max_failures = max(max_failures, 1)
        self.cooldown_seconds = max(cooldown_seconds, 1)
        self._clients: dict[str, httpx.AsyncClient] = {}
        self._states: dict[str, HTTPMCPServerRuntimeState] = {}

    def register(self, server_name: str, endpoint: str) -> None:
        self._states.setdefault(server_name, HTTPMCPServerRuntimeState(server_name=server_name, endpoint=endpoint))

    def before_call(self, server_name: str) -> str:
        state = self._states.setdefault(server_name, HTTPMCPServerRuntimeState(server_name=server_name, endpoint=""))
        if state.runtime_kill_switch:
            return "runtime_server_kill_switch"
        if state.circuit_open_until > time.monotonic():
            state.last_status = "circuit_open"
            return "server_circuit_open"
        return ""

    def client(self, server_name: str) -> httpx.AsyncClient:
        existing = self._clients.get(server_name)
        if existing is not None:
            return existing
        client = httpx.AsyncClient(follow_redirects=False)
        self._clients[server_name] = client
        return client

    def record_success(self, server_name: str) -> None:
        state = self._states.setdefault(server_name, HTTPMCPServerRuntimeState(server_name=server_name, endpoint=""))
        state.failure_count = 0
        state.last_status = "healthy"
        state.last_error = ""
        state.last_checked_at = time.time()

    def record_failure(self, server_name: str, reason: str) -> None:
        state = self._states.setdefault(server_name, HTTPMCPServerRuntimeState(server_name=server_name, endpoint=""))
        state.failure_count += 1
        state.last_status = "unhealthy"
        state.last_error = reason[:300]
        state.last_checked_at = time.time()
        if state.failure_count >= self.max_failures:
            state.circuit_open_until = time.monotonic() + self.cooldown_seconds
            state.last_status = "circuit_open"

    def set_kill_switch(self, server_name: str, enabled: bool, *, reason: str = "") -> dict[str, Any]:
        state = self._states.setdefault(server_name, HTTPMCPServerRuntimeState(server_name=server_name, endpoint=""))
        state.runtime_kill_switch = bool(enabled)
        state.runtime_kill_reason = reason[:300]
        state.last_checked_at = time.time()
        state.last_status = "runtime_killed" if enabled else "manual_enabled"
        return state.to_dict()

    async def close_all(self) -> None:
        for client in list(self._clients.values()):
            await client.aclose()
        self._clients.clear()

    def prune(self, active_server_names: set[str]) -> None:
        for name in list(self._states):
            if name not in active_server_names:
                self._states.pop(name, None)

    def status(self) -> dict[str, Any]:
        return {
            "schema_version": "p1h-5.http-mcp-session-pool.v1",
            "server_count": len(self._states),
            "pooled_client_count": len(self._clients),
            "servers": {name: state.to_dict() for name, state in sorted(self._states.items())},
        }


class HTTPMCPToolProxy:
    """Controlled beta HTTP/OAuth MCP tool proxy.

    The proxy intentionally supports a narrow static-tool beta shape. It does
    not accept arbitrary URLs or bypass the MCP manager catalog gates.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        name: str,
        remote_name: str,
        description: str,
        parameters: dict,
        metadata: ToolMetadata,
        server_name: str,
        timeout_ms: int,
        network_policy: NetworkPolicy,
        beta_scope: dict[str, tuple[str, ...]],
        rate_limit_per_minute: int,
        auth_type: str = "none",
        oauth_secret_ref: str | None = None,
        secret_resolver: SecretResolver | None = None,
        session_pool: HTTPMCPSessionPool | None = None,
    ):
        self.endpoint = endpoint
        self.name = name
        self._remote_name = remote_name
        self.description = description
        self.parameters = parameters
        self.metadata = metadata
        self.source = "mcp"
        self.server_name = server_name
        self.server_transport = "http"
        self.mcp_tool_name = remote_name
        self.timeout_ms = max(int(timeout_ms or 30000), 1)
        self.network_policy = network_policy
        self.beta_scope = beta_scope
        self.auth_type = auth_type or "none"
        self.oauth_secret_ref = oauth_secret_ref
        self.secret_resolver = secret_resolver or SecretResolver()
        self._rate_limiter = FixedWindowRateLimiter(max(int(rate_limit_per_minute or 1), 1))
        self.session_pool = session_pool or HTTPMCPSessionPool()
        self.session_pool.register(server_name, endpoint)

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        started_at = time.perf_counter()
        runtime_denial = self.session_pool.before_call(self.server_name)
        if runtime_denial:
            return await self._blocked(ctx, runtime_denial, started_at, {"runtime_gate": True})

        scope_reason = self._scope_denial(ctx)
        if scope_reason:
            return await self._blocked(ctx, "beta_scope_blocked", started_at, {"scope_reason": scope_reason})

        if not self._rate_limiter.allow():
            return await self._blocked(ctx, "rate_limited", started_at, {"limit_per_minute": self._rate_limiter.limit_per_minute})

        decision = self.network_policy.validate_url(self.endpoint)
        if not decision.allowed:
            return await self._blocked(ctx, decision.reason, started_at, {"network_decision": decision.to_dict()})

        headers = {"Content-Type": "application/json"}
        auth_headers, auth_error = self._auth_headers()
        if auth_error:
            return await self._blocked(ctx, auth_error, started_at, {"auth_type": self.auth_type})
        headers.update(auth_headers)

        payload = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {"name": self._remote_name, "arguments": args or {}},
        }
        try:
            client = self.session_pool.client(self.server_name)
            response = await client.post(
                self.endpoint,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(self.timeout_ms / 1000),
            )
        except (httpx.TimeoutException, asyncio.TimeoutError):
            self.session_pool.record_failure(self.server_name, "timeout")
            return self._result(started_at, "timeout", is_error=True, content=f"Tool {self.name} timed out")
        except httpx.HTTPError as exc:
            self.session_pool.record_failure(self.server_name, type(exc).__name__)
            return self._result(started_at, type(exc).__name__, is_error=True, content=f"Tool {self.name} failed: {type(exc).__name__}")

        if 300 <= response.status_code < 400:
            location = response.headers.get("location", "")
            redirect_decision = self.network_policy.validate_redirect_chain(self.endpoint, (location,))
            reason = "redirect_blocked" if not redirect_decision.allowed else "redirect_not_followed"
            return await self._blocked(ctx, reason, started_at, {"network_decision": redirect_decision.to_dict()})

        if response.status_code >= 400:
            self.session_pool.record_failure(self.server_name, f"http_{response.status_code}")
            return self._result(started_at, "http_error", is_error=True, content=f"Tool {self.name} returned HTTP {response.status_code}")

        try:
            data = response.json()
        except ValueError:
            self.session_pool.record_failure(self.server_name, "invalid_json")
            return self._result(started_at, "invalid_json", is_error=True, content=f"Tool {self.name} returned invalid JSON")

        if isinstance(data, dict) and data.get("error"):
            err = data.get("error") or {}
            message = err.get("message") if isinstance(err, dict) else str(err)
            self.session_pool.record_failure(self.server_name, "mcp_error")
            return self._result(started_at, "mcp_error", is_error=True, content=message or f"Tool {self.name} returned an error")

        content = _extract_content(data)
        self.session_pool.record_success(self.server_name)
        return self._result(
            started_at,
            "ok",
            content=content,
            extra={"oauth_token_included": False, "network_decision": decision.to_dict()},
        )

    def _scope_denial(self, ctx: RunContext) -> str:
        tenant_id = ctx.tenant_id or getattr(ctx.tenant, "tenant_id", None) or ctx.identity.attrs.get("tenant_id")
        project = ctx.project
        profile = ctx.state.get("agent_profile") or ctx.state.get("profile_key")
        if self.beta_scope.get("tenant_ids") and str(tenant_id) not in self.beta_scope["tenant_ids"]:
            return "tenant_not_allowlisted"
        if self.beta_scope.get("projects") and str(project) not in self.beta_scope["projects"]:
            return "project_not_allowlisted"
        if self.beta_scope.get("profile_keys") and str(profile) not in self.beta_scope["profile_keys"]:
            return "profile_not_allowlisted"
        return ""

    def _auth_headers(self) -> tuple[dict[str, str], str]:
        if self.auth_type in {"", "none"}:
            return {}, ""
        if self.auth_type != "oauth_bearer":
            return {}, "unsupported_auth_type"
        if not self.oauth_secret_ref:
            return {}, "missing_oauth_secret_ref"
        ref = parse_secret_ref(self.oauth_secret_ref)
        if ref is None:
            return {}, "invalid_oauth_secret_ref"
        value = self.secret_resolver.resolve_ref(ref)
        if not value.value:
            return {}, "oauth_secret_missing"
        return {"Authorization": f"Bearer {value.value}"}, ""

    async def _blocked(self, ctx: RunContext, reason: str, started_at: float, extra: dict[str, Any] | None = None) -> ToolResult:
        payload = {
            "tool_name": self.name,
            "mcp_server": self.server_name,
            "mcp_transport": "http",
            "reason": reason,
            "oauth_token_included": False,
        }
        if extra:
            payload.update(extra)
        await record_run_event(ctx, "http_mcp_blocked", payload)
        return self._result(started_at, reason, is_error=True, content=f"HTTP MCP tool {self.name} blocked: {reason}", extra=payload)

    def _result(
        self,
        started_at: float,
        status: str,
        *,
        is_error: bool = False,
        content: str = "",
        extra: dict[str, Any] | None = None,
    ) -> ToolResult:
        meta = {
            "source": "mcp",
            "mcp_server": self.server_name,
            "mcp_transport": "http",
            "mcp_tool": self._remote_name,
            "duration_ms": int((time.perf_counter() - started_at) * 1000),
            "status": status,
            "oauth_token_included": False,
        }
        if extra:
            meta.update(extra)
        return ToolResult(tool_call_id="", content=content, is_error=is_error, meta=meta)


def _extract_content(data: Any) -> str:
    if not isinstance(data, dict):
        return str(data)
    result = data.get("result", data)
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            return "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
        if content is not None:
            return content if isinstance(content, str) else str(content)
        if "structuredContent" in result:
            return str(result["structuredContent"])
    return str(result)
