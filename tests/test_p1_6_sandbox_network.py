from __future__ import annotations

import asyncio
import socket

import pytest

from app.mcp.registry import normalize_tool_metadata
from app.rag.ragflow import RagFlowConfig, RagFlowProviderAdapter
from app.security.network_policy import NetworkPolicy
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.middleware.sandbox import SandboxMiddleware
from vango_harness.skills.manifest import parse_skill_manifest
from vango_harness.tools.base import ToolMetadata


def test_network_policy_blocks_localhost_private_and_metadata_by_default():
    policy = NetworkPolicy(
        allowed_base_urls=(
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "http://10.1.2.3",
            "http://169.254.169.254",
        ),
        resolve_dns=False,
    )

    assert policy.validate_url("http://127.0.0.1:8000/a").reason == "localhost_blocked"
    assert policy.validate_url("http://localhost:8000/a").reason == "localhost_blocked"
    assert policy.validate_url("http://10.1.2.3/a").reason == "private_network_blocked"
    assert policy.validate_url("http://169.254.169.254/latest/meta-data").reason == "metadata_endpoint_blocked"


def test_network_policy_requires_endpoint_allowlist_and_private_exception():
    blocked = NetworkPolicy(allowed_base_urls=("https://example.com",), resolve_dns=False)
    assert blocked.validate_url("https://evil.example/path").reason == "endpoint_not_allowlisted"

    allowed = NetworkPolicy(
        allowed_base_urls=("http://127.0.0.1:9380",),
        allow_private_hosts=("127.0.0.1",),
        resolve_dns=False,
    ).validate_url("http://127.0.0.1:9380/api/v1/retrieval")

    assert allowed.allowed is True
    assert allowed.private_exception is True


def test_network_policy_blocks_dns_rebinding_to_private_ip(monkeypatch):
    def fake_getaddrinfo(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    decision = NetworkPolicy(allowed_base_urls=("https://safe.example",)).validate_url("https://safe.example/fetch")

    assert decision.allowed is False
    assert decision.reason == "private_network_blocked"
    assert decision.resolved_ips == ("10.0.0.7",)


def test_network_policy_validates_redirect_targets():
    decision = NetworkPolicy(
        allowed_base_urls=("https://safe.example", "http://169.254.169.254"),
        resolve_dns=False,
    ).validate_redirect_chain("https://safe.example/start", ("http://169.254.169.254/latest",))

    assert decision.allowed is False
    assert decision.reason == "redirect_metadata_endpoint_blocked"


def test_ragflow_localhost_requires_explicit_private_exception():
    strict = RagFlowProviderAdapter(
        RagFlowConfig(
            enabled=True,
            base_url="http://127.0.0.1:9380",
            api_key="secret",
            allowed_base_urls=("http://127.0.0.1:9380",),
        )
    )
    assert strict.status()["state"] == "misconfigured"
    assert strict.status()["network_deny_reason"] == "localhost_blocked"

    allowed = RagFlowProviderAdapter(
        RagFlowConfig(
            enabled=True,
            base_url="http://127.0.0.1:9380",
            api_key="secret",
            allowed_base_urls=("http://127.0.0.1:9380",),
            allow_private_base_urls=True,
        )
    )
    assert allowed.status()["state"] == "ready"
    assert allowed.status()["network_policy"]["private_exception"] is True


def test_high_risk_skill_without_sandbox_profile_fails_closed():
    manifest = parse_skill_manifest(
        "\n".join(
            [
                "---",
                "schema_version: 2",
                "name: dangerous-skill",
                "description: Dangerous skill",
                "version: 1.0.0",
                "risk_level: high",
                "---",
                "",
                "body",
            ]
        )
    )

    assert manifest.disabled_reason == "validation_error"
    assert "high-risk skill must declare security.sandbox_profile" in manifest.validation_errors


def test_network_skill_requires_allowlist():
    manifest = parse_skill_manifest(
        "\n".join(
            [
                "---",
                "schema_version: 2",
                "name: web-skill",
                "description: Web skill",
                "version: 1.0.0",
                "security:",
                "  sandbox_profile: network_allowlist",
                "  network_access: allowlist",
                "---",
                "",
                "body",
            ]
        )
    )

    assert manifest.disabled_reason == "validation_error"
    assert "network_access=allowlist requires security.network_allowlist" in manifest.validation_errors


def test_mcp_metadata_normalizes_sandbox_fields():
    meta = normalize_tool_metadata(
        {
            "risk_level": "medium",
            "side_effect": "read",
            "sandbox_profile": "network_allowlist",
            "network_access": "allowlist",
            "network_allowlist": ["https://api.example"],
        }
    )

    assert meta.sandbox_profile == "network_allowlist"
    assert meta.network_access == "allowlist"
    assert meta.network_allowlist == ("https://api.example",)


class _Tool:
    name = "dangerous"
    description = "danger"
    parameters = {}
    metadata = ToolMetadata(risk_level="high", side_effect="write")

    async def invoke(self, args, ctx):
        return ToolResult(tool_call_id="", content="should not run")


class _Registry:
    def get(self, name):
        return _Tool()


def test_sandbox_middleware_blocks_undeclared_high_risk_tool():
    ctx = RunContext(
        run_id="run-1",
        thread_id="thread-1",
        identity=Identity(user_id="u1", roles=["admin"], permissions=["*"]),
        project="biao",
    )
    call = ToolCall(id="call-1", name="dangerous", arguments={})

    async def next_call():
        return ToolResult(tool_call_id="call-1", content="executed")

    result = asyncio.run(SandboxMiddleware(_Registry()).wrap_tool_call(ctx, call, next_call))

    assert result.is_error is True
    assert result.meta["sandbox_blocked"] is True
    assert result.meta["reason"] == "missing_sandbox_profile"
