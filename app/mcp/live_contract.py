from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from app.security.network_policy import NetworkPolicy
from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver

from .registry import McpServerSpec

CONTRACT_SCHEMA_VERSION = "p1-close.http-mcp-live-contract.v1"


async def collect_http_mcp_live_contract(
    spec: McpServerSpec,
    *,
    invoke_tool: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    secret_resolver: SecretResolver | None = None,
) -> dict[str, Any]:
    """Collect a sanitized HTTP MCP beta live-contract fixture."""
    started = time.perf_counter()
    report: dict[str, Any] = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "server": spec.name,
        "transport": spec.transport,
        "status": "unknown",
        "ok": False,
        "checks": {},
        "oauth_token_included": False,
        "request_body_included": False,
        "response_body_included": False,
    }
    server_denial = _server_static_denial(spec)
    if server_denial:
        report.update({"status": "blocked", "reason": server_denial})
        report["checks"] = _checks(False, reason=server_denial)
        report["duration_ms"] = _duration_ms(started)
        return report

    policy = NetworkPolicy(
        allowed_base_urls=spec.allowed_base_urls,
        allow_private_hosts=spec.allowed_base_urls if spec.allow_private_base_urls else (),
        resolve_dns=transport is None,
    )
    network = policy.validate_url(str(spec.url or ""))
    report["network_decision"] = network.to_dict()
    if not network.allowed:
        report.update({"status": "blocked", "reason": network.reason})
        report["checks"] = _checks(False, reason=network.reason)
        report["duration_ms"] = _duration_ms(started)
        return report

    auth_headers, auth_reason = _auth_headers(spec, secret_resolver=secret_resolver)
    if auth_reason:
        report.update({"status": "blocked", "reason": auth_reason})
        report["checks"] = _checks(False, reason=auth_reason)
        report["duration_ms"] = _duration_ms(started)
        return report

    try:
        async with httpx.AsyncClient(
            timeout=max(spec.discovery_timeout_ms, 1) / 1000,
            follow_redirects=False,
            transport=transport,
        ) as client:
            listed = await _jsonrpc(client, str(spec.url), "tools/list", headers=auth_headers)
            tools = _extract_tools(listed)
            report["discovery"] = {
                "status": "ok" if tools else "empty",
                "tool_count": len(tools),
                "catalog_hash": _stable_hash(tools),
                "tool_names": [item.get("name", "") for item in tools],
                "cache_anchor_required": True,
                "content_included": False,
            }
            invocation = None
            if invoke_tool:
                invocation = await _invoke_tool(client, str(spec.url), invoke_tool, headers=auth_headers)
            report["invocation"] = invocation or {"status": "skipped", "reason": "invoke_tool_not_requested"}
    except httpx.TimeoutException:
        report.update({"status": "failed", "reason": "timeout"})
        report["checks"] = _checks(False, reason="timeout")
        report["duration_ms"] = _duration_ms(started)
        return report
    except httpx.HTTPError as exc:
        report.update({"status": "failed", "reason": type(exc).__name__})
        report["checks"] = _checks(False, reason=type(exc).__name__)
        report["duration_ms"] = _duration_ms(started)
        return report
    except ValueError as exc:
        report.update({"status": "failed", "reason": str(exc)})
        report["checks"] = _checks(False, reason=str(exc))
        report["duration_ms"] = _duration_ms(started)
        return report

    ok = bool((report.get("discovery") or {}).get("tool_count", 0) > 0)
    if invoke_tool:
        ok = ok and (report.get("invocation") or {}).get("status") == "ok"
    report["status"] = "ok" if ok else "failed"
    report["ok"] = ok
    report["checks"] = _checks(ok, reason="" if ok else "contract_check_failed")
    report["duration_ms"] = _duration_ms(started)
    return report


def static_http_mcp_contract(spec: McpServerSpec) -> dict[str, Any]:
    """Return a no-network contract summary for admin surfaces."""
    denial = _server_static_denial(spec)
    policy = NetworkPolicy(
        allowed_base_urls=spec.allowed_base_urls,
        allow_private_hosts=spec.allowed_base_urls if spec.allow_private_base_urls else (),
        resolve_dns=False,
    )
    decision = policy.validate_url(str(spec.url or "")) if spec.url else None
    static_tools = tuple(spec.static_tools or ())
    ok = not denial and bool(decision and decision.allowed) and bool(static_tools)
    reason = denial or (decision.reason if decision and not decision.allowed else "") or ("" if static_tools else "missing_static_or_discovered_catalog")
    oauth2 = _oauth2_contract(spec)
    mtls = _mtls_contract(spec)
    return {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "server": spec.name,
        "status": "ready_for_live" if ok else "blocked",
        "ok": ok,
        "reason": reason,
        "transport": spec.transport,
        "tool_count": len(static_tools),
        "catalog_hash": _stable_hash(static_tools),
        "network_decision": decision.to_dict() if decision else None,
        "oauth2_1_contract": oauth2,
        "mtls_contract": mtls,
        "oauth_token_included": False,
        "request_body_included": False,
        "response_body_included": False,
    }


def _server_static_denial(spec: McpServerSpec) -> str:
    if spec.transport != "http":
        return "not_http_transport"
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
    if not any(spec.beta_scope.get(key) for key in ("tenant_ids", "projects", "profile_keys")):
        return "missing_beta_scope"
    if spec.auth_type == "oauth_bearer" and not spec.oauth_secret_ref:
        return "missing_oauth_secret_ref"
    if spec.auth_type not in {"none", "oauth_bearer"}:
        return "unsupported_auth_type"
    if (spec.mtls or {}).get("enabled"):
        if not (spec.mtls or {}).get("client_cert_ref") or not (spec.mtls or {}).get("client_key_ref"):
            return "missing_mtls_secret_ref"
    return ""


def _oauth2_contract(spec: McpServerSpec) -> dict[str, Any]:
    raw = dict(spec.oauth2_1 or {})
    flow = str(raw.get("flow") or "").strip()
    token_ref = str(spec.oauth_secret_ref or raw.get("token_secret_ref") or "").strip()
    return {
        "declared": bool(raw or spec.auth_type == "oauth_bearer"),
        "auth_type": spec.auth_type,
        "flow": flow or ("static_bearer_secretref" if spec.auth_type == "oauth_bearer" else ""),
        "pkce_required": flow in {"authorization_code_pkce", "device_code_pkce"},
        "refresh_token_secretref_required": flow in {"authorization_code_pkce", "device_code_pkce", "client_credentials"},
        "token_secretref_present": bool(token_ref),
        "secret_plaintext_included": False,
        "production_flow_enabled": False,
        "beta_contract_only": True,
    }


def _mtls_contract(spec: McpServerSpec) -> dict[str, Any]:
    raw = dict(spec.mtls or {})
    enabled = bool(raw.get("enabled"))
    return {
        "declared": bool(raw),
        "enabled": enabled,
        "client_cert_ref_present": bool(raw.get("client_cert_ref")),
        "client_key_ref_present": bool(raw.get("client_key_ref")),
        "ca_bundle_ref_present": bool(raw.get("ca_bundle_ref")),
        "secret_plaintext_included": False,
        "production_mtls_enabled": False,
        "beta_contract_only": True,
    }


def _auth_headers(
    spec: McpServerSpec,
    *,
    secret_resolver: SecretResolver | None = None,
) -> tuple[dict[str, str], str]:
    if spec.auth_type in {"", "none"}:
        return {}, ""
    if spec.auth_type != "oauth_bearer":
        return {}, "unsupported_auth_type"
    ref = parse_secret_ref(spec.oauth_secret_ref or "")
    if ref is None:
        return {}, "invalid_oauth_secret_ref"
    resolved = (secret_resolver or SecretResolver()).resolve_ref(ref)
    if not resolved.value:
        return {}, "oauth_secret_missing"
    return {"Authorization": f"Bearer {resolved.value}"}, ""


async def _jsonrpc(client: httpx.AsyncClient, endpoint: str, method: str, *, headers: dict[str, str]) -> Any:
    response = await client.post(
        endpoint,
        headers={"Content-Type": "application/json", **headers},
        json={"jsonrpc": "2.0", "id": method, "method": method, "params": {}},
    )
    if 300 <= response.status_code < 400:
        raise ValueError("redirect_not_allowed")
    if response.status_code >= 400:
        raise ValueError(f"http_{response.status_code}")
    data = response.json()
    if isinstance(data, dict) and data.get("error"):
        raise ValueError("jsonrpc_error")
    return data


async def _invoke_tool(client: httpx.AsyncClient, endpoint: str, tool_name: str, *, headers: dict[str, str]) -> dict[str, Any]:
    response = await client.post(
        endpoint,
        headers={"Content-Type": "application/json", **headers},
        json={
            "jsonrpc": "2.0",
            "id": "tools/call",
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": {}},
        },
    )
    if response.status_code >= 400:
        return {"status": "failed", "reason": f"http_{response.status_code}", "content_included": False}
    data = response.json()
    if isinstance(data, dict) and data.get("error"):
        return {"status": "failed", "reason": "jsonrpc_error", "content_included": False}
    return {"status": "ok", "result_hash": _stable_hash(data.get("result") if isinstance(data, dict) else data), "content_included": False}


def _extract_tools(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    result = data.get("result") or {}
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        return []
    safe = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        safe.append(
            {
                "name": str(item.get("name") or ""),
                "description_hash": _stable_hash(item.get("description") or ""),
                "schema_hash": _stable_hash(item.get("inputSchema") or item.get("parameters") or {}),
            }
        )
    return safe


def _checks(ok: bool, *, reason: str) -> dict[str, Any]:
    return {
        "endpoint_allowlist": ok,
        "secretref_only": ok,
        "catalog_anchor": ok,
        "token_redacted": True,
        "payload_sanitized": True,
        "reason": reason,
    }


def _stable_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _duration_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
