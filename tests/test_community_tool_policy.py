from __future__ import annotations

import asyncio

from app.community_edition.runtime import CommunityMiddleware, CommunityService
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.tools.base import ToolMetadata, ToolRegistry


def _service() -> CommunityService:
    return CommunityService.from_config(
        {
            "deployment": {"purpose": "development", "role": "development-test"},
            "tools_mode": "inproc",
            "community": {
            "enabled_profile_keys": ["crm", "erp", "mall"],
                "max_enabled_agent_profiles": 3,
            },
        }
    )


class _Tool:
    description = "test"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, name: str, metadata: ToolMetadata | None):
        self.name = name
        if metadata is not None:
            self.metadata = metadata

    async def invoke(self, args, ctx):
        return ToolResult(tool_call_id="invoke", content="ok")


def _context() -> RunContext:
    return RunContext(
        run_id="run-1",
        thread_id="thread-1",
        identity=Identity(user_id="alice", roles=["admin"], permissions=["*"]),
        tenant_id="mock-tenant",
        project="crm",
        state={"agent_profile": "crm"},
    )


def test_schema_filter_keeps_only_explicit_trusted_community_tools() -> None:
    registry = ToolRegistry()
    registry.register(
        _Tool(
            "crm_marketing_analyze",
            ToolMetadata(
                risk_level="medium",
                side_effect="read",
                sandbox_profile="read_only",
                network_access="none",
            ),
        )
    )
    registry.register(
        _Tool(
            "run_skill_script",
            ToolMetadata(side_effect="read", sandbox_profile="high_risk_isolated"),
        )
    )
    registry.register(_Tool("unknown_dynamic", ToolMetadata(side_effect="read")))
    registry.register(_Tool("erp_resource_analyze", None))
    middleware = CommunityMiddleware(_service(), registry)
    ctx = _context()
    ctx.state["allowed_tools"] = registry.names()

    asyncio.run(middleware.before_agent(ctx, []))

    assert ctx.state["allowed_tools"] == ["crm_marketing_analyze"]


def test_forged_denied_tool_call_stops_before_call_next() -> None:
    registry = ToolRegistry()
    registry.register(
        _Tool(
            "run_skill_script",
            ToolMetadata(side_effect="read", sandbox_profile="high_risk_isolated"),
        )
    )
    middleware = CommunityMiddleware(_service(), registry)
    called = 0

    async def call_next():
        nonlocal called
        called += 1
        return ToolResult(tool_call_id="call-1", content="unexpected")

    result = asyncio.run(
        middleware.wrap_tool_call(
            _context(),
            ToolCall(id="call-1", name="run_skill_script", arguments={}),
            call_next,
        )
    )

    assert result.is_error is True
    assert result.meta["edition_denied"] is True
    assert result.meta["required_entitlement"] == "skill.script.execute"
    assert called == 0


def test_network_and_write_tools_are_denied_before_invocation() -> None:
    for metadata, required_entitlement in (
        (
            ToolMetadata(
                side_effect="read",
                sandbox_profile="network_allowlist",
                network_access="allowlist",
                network_allowlist=("https://example.invalid",),
            ),
            "tool.execute.external_side_effect",
        ),
        (
            ToolMetadata(side_effect="write", sandbox_profile="workspace_rw"),
            "tool.execute.write_commit",
        ),
        (
            ToolMetadata(
                risk_level="high",
                side_effect="read",
                sandbox_profile="high_risk_isolated",
            ),
            "tool.execute.high_risk",
        ),
    ):
        registry = ToolRegistry()
        registry.register(_Tool("crm_marketing_analyze", metadata))
        middleware = CommunityMiddleware(_service(), registry)

        async def call_next():
            raise AssertionError("denied tool reached call_next")

        result = asyncio.run(
            middleware.wrap_tool_call(
                _context(),
                ToolCall(id="call-1", name="crm_marketing_analyze", arguments={}),
                call_next,
            )
        )

        assert result.is_error is True
        assert result.meta["required_entitlement"] == required_entitlement
