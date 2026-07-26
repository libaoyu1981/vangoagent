import asyncio

from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role, ToolCall, ToolResult
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.rbac import RBACMiddleware


class FakeEnforcer:
    def __init__(self, allowed_roles: set[str]):
        self.allowed_roles = allowed_roles

    def enforce(self, role: str, project: str, obj: str, action: str) -> bool:
        return role in self.allowed_roles and project == "yanchang" and obj == "tool:yc_plan_stats" and action == "use"


class FakeAdminEnforcer:
    def enforce(self, role: str, project: str, obj: str, action: str) -> bool:
        return role in {"admin", "super_admin"} and action == "use"


def _ctx(roles=None, permissions=None):
    return RunContext(
        run_id="r",
        thread_id="t",
        project="yanchang",
        identity=Identity(user_id="u", roles=roles or [], permissions=permissions or []),
    )


def test_permission_source_filters_visible_tools():
    mw = RBACMiddleware(
        all_tools=["yc_plan_stats", "yc_record_plan"],
        tool_permissions={
            "yc_plan_stats": ["agent:yanchang:plan:read"],
            "yc_record_plan": ["agent:yanchang:plan:write"],
        },
        source="yudao_permissions",
    )
    ctx = _ctx(permissions=["agent:yanchang:plan:read"])
    asyncio.run(mw.before_agent(ctx, []))
    assert ctx.state["allowed_tools"] == ["yc_plan_stats"]


def test_permission_source_allows_super_admin_role_without_permission_snapshot():
    mw = RBACMiddleware(
        all_tools=["crm_marketing_analyze", "server_datetime"],
        tool_permissions={
            "crm_marketing_analyze": ["agent:crm:analytics:read"],
            "server_datetime": ["agent:system:datetime:read"],
        },
        source="yudao_permissions",
    )
    ctx = RunContext(
        run_id="r",
        thread_id="t",
        project="crm",
        identity=Identity(user_id="u", roles=["common", "super_admin"], permissions=[]),
    )

    asyncio.run(mw.before_agent(ctx, []))

    assert ctx.state["allowed_tools"] == ["crm_marketing_analyze", "server_datetime"]


def test_project_scope_filters_cross_project_tools_even_for_admin_roles():
    mw = RBACMiddleware(
        enforcer=FakeAdminEnforcer(),
        all_tools=["notice_report", "yc_plan_stats", "server_datetime"],
        tool_permissions={
            "notice_report": ["agent:biao:notice:report"],
            "yc_plan_stats": ["agent:yanchang:plan:read"],
            "server_datetime": ["agent:system:datetime:read"],
        },
        source="legacy_csv",
    )
    ctx = _ctx(roles=["super_admin"], permissions=["*"])

    asyncio.run(mw.before_agent(ctx, []))

    assert ctx.state["allowed_tools"] == ["yc_plan_stats", "server_datetime"]
    assert ctx.state["authz_project_denials"][0]["tool"] == "notice_report"


def test_project_scope_wrap_tool_call_blocks_cross_project_direct_call():
    mw = RBACMiddleware(
        enforcer=FakeAdminEnforcer(),
        tool_permissions={"notice_report": ["agent:biao:notice:report"]},
        source="legacy_csv",
    )
    ctx = _ctx(roles=["super_admin"], permissions=["*"])
    call = ToolCall(id="c", name="notice_report", arguments={})

    async def _next():
        return ToolResult(tool_call_id="c", content="ok")

    result = asyncio.run(mw.wrap_tool_call(ctx, call, _next))

    assert result.is_error is True
    assert result.meta["project_denied"] is True
    assert result.meta["project"] == "yanchang"
    assert result.meta["tool_projects"] == ["biao"]


def test_permission_source_denies_unmapped_tools_by_default():
    mw = RBACMiddleware(all_tools=["unknown_tool"], source="yudao_permissions")
    ctx = _ctx(permissions=["*"])
    asyncio.run(mw.before_agent(ctx, []))
    assert ctx.state["allowed_tools"] == []


def test_permission_source_wrap_tool_call_denies_missing_permission():
    mw = RBACMiddleware(
        tool_permissions={"yc_record_plan": ["agent:yanchang:plan:write"]},
        source="yudao_permissions",
    )
    ctx = _ctx(permissions=["agent:yanchang:plan:read"])
    call = ToolCall(id="c", name="yc_record_plan", arguments={})

    async def _next():
        return ToolResult(tool_call_id="c", content="ok")

    result = asyncio.run(mw.wrap_tool_call(ctx, call, _next))
    assert result.is_error is True
    assert result.meta["required_permissions"] == ["agent:yanchang:plan:write"]


def test_both_source_requires_legacy_and_permission():
    mw = RBACMiddleware(
        enforcer=FakeEnforcer({"analyst"}),
        all_tools=["yc_plan_stats"],
        tool_permissions={"yc_plan_stats": ["agent:yanchang:plan:read"]},
        source="both",
    )

    ctx = _ctx(roles=["analyst"], permissions=[])
    asyncio.run(mw.before_agent(ctx, []))
    assert ctx.state["allowed_tools"] == []

    ctx = _ctx(roles=["analyst"], permissions=["agent:yanchang:plan:read"])
    asyncio.run(mw.before_agent(ctx, []))
    assert ctx.state["allowed_tools"] == ["yc_plan_stats"]


def test_shadow_source_records_permission_diff_without_blocking():
    mw = RBACMiddleware(
        enforcer=FakeEnforcer({"analyst"}),
        all_tools=["yc_plan_stats"],
        tool_permissions={"yc_plan_stats": ["agent:yanchang:plan:read"]},
        source="shadow",
    )
    ctx = _ctx(roles=["analyst"], permissions=[])
    asyncio.run(mw.before_agent(ctx, []))

    assert ctx.state["allowed_tools"] == ["yc_plan_stats"]
    assert ctx.state["authz_shadow_mismatches"][0]["tool"] == "yc_plan_stats"
    assert ctx.state["authz_shadow_mismatches"][0]["legacy_allowed"] is True
    assert ctx.state["authz_shadow_mismatches"][0]["permission_allowed"] is False


def test_shadow_source_wrap_tool_call_does_not_block_legacy_allowed_call():
    mw = RBACMiddleware(
        enforcer=FakeEnforcer({"analyst"}),
        tool_permissions={"yc_plan_stats": ["agent:yanchang:plan:read"]},
        source="shadow",
    )
    ctx = _ctx(roles=["analyst"], permissions=[])
    call = ToolCall(id="c", name="yc_plan_stats", arguments={})

    async def _next():
        return ToolResult(tool_call_id="c", content="ok")

    result = asyncio.run(mw.wrap_tool_call(ctx, call, _next))
    assert result.is_error is False
    assert result.content == "ok"
    assert ctx.state["authz_shadow_mismatches"][0]["tool"] == "yc_plan_stats"


def test_audit_records_permissions_and_shadow_mismatches():
    class FakeRepo:
        fields = None

        def append_audit_chained(self, fields, body):
            self.fields = fields
            return "h"

    repo = FakeRepo()
    mw = AuditMiddleware(repo)
    ctx = _ctx(roles=["analyst"], permissions=["agent:yanchang:plan:read"])
    ctx.state["authz_shadow_mismatches"] = [{"tool": "yc_plan_stats"}]
    messages = [
        Message(role=Role.USER, content="q"),
        Message(role=Role.ASSISTANT, content="a"),
    ]

    asyncio.run(mw.after_agent(ctx, messages))

    assert repo.fields["permissions"] == ["agent:yanchang:plan:read"]
    assert repo.fields["authz_shadow_mismatches"] == [{"tool": "yc_plan_stats"}]
