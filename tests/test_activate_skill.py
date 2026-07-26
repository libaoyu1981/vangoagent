import asyncio

from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role
from vango_harness.middleware.skill_activation import SkillActivationMiddleware
from vango_harness.skills.parser import Skill
from vango_harness.tools.base import ToolRegistry
from vango_harness.tools.builtins.activate_skill import ActivateSkillTool


class _FakeStore:
    def __init__(self, skills, package_statuses=None):
        self._s = {s.name: s for s in skills}
        self._packages = package_statuses or {}

    def names(self):
        return list(self._s)

    def get(self, n):
        return self._s[n]

    def list(self):
        return list(self._s.values())

    def package_enabled(self, package_id):
        return self._packages.get(package_id, (True, None))[0]

    def package_disabled_reason(self, package_id):
        return self._packages.get(package_id, (True, None))[1]


def _skill(name, project="biao", allowed=None, package="builtin-biao", permissions=None):
    return Skill(
        name=name,
        description=f"{name} description",
        body=f"{name} body",
        allowed_tools=allowed,
        project=project,
        scope="project",
        package=package,
        permission_codes=permissions or [],
    )


def _ctx(project="biao", permissions=None, roles=None):
    return RunContext(
        run_id="r",
        thread_id="t",
        project=project,
        identity=Identity(user_id="u", permissions=permissions or [], roles=roles or []),
    )


def test_activate_sets_state_and_narrows():
    store = _FakeStore([_skill("biao-brief", allowed=["notice_report", "notice_stats"])])
    tool = ActivateSkillTool(store)
    ctx = _ctx()
    ctx.state["allowed_tools"] = ["notice_search", "notice_report", "notice_stats", "activate_skill", "task"]

    res = asyncio.run(tool.invoke({"name": "biao-brief"}, ctx))

    assert not res.is_error
    assert ctx.state["active_skill"] == "biao-brief"
    assert ctx.state["skill_body"] == "biao-brief body"
    al = ctx.state["allowed_tools"]
    assert "notice_report" in al and "notice_stats" in al
    assert "notice_search" not in al and "task" not in al
    assert "activate_skill" not in al
    assert res.meta["skill_package"] == "builtin-biao"


def test_unknown_skill_errors():
    store = _FakeStore([_skill("x", allowed=None)])

    res = asyncio.run(ActivateSkillTool(store).invoke({"name": "nope"}, _ctx()))

    assert res.is_error
    assert res.meta["reason"] == "unknown_skill"


def test_activate_skill_schema_is_context_scoped():
    store = _FakeStore([
        _skill("biao-brief", project="biao", allowed=["notice_report"]),
        _skill("yanchang-assistant", project="yanchang", allowed=["yc_plan_stats"]),
    ])
    registry = ToolRegistry()
    registry.register(ActivateSkillTool(store))
    ctx = _ctx(project="biao")
    ctx.state["allowed_tools"] = ["activate_skill", "notice_report"]

    schema = registry.schemas_for(ctx)[0]
    enum = schema["function"]["parameters"]["properties"]["name"]["enum"]

    assert enum == ["biao-brief"]


def test_cross_project_skill_activation_is_denied():
    store = _FakeStore([_skill("yanchang-assistant", project="yanchang", allowed=["yc_plan_stats"])])
    ctx = _ctx(project="biao")
    ctx.state["allowed_tools"] = ["activate_skill", "yc_plan_stats"]

    res = asyncio.run(ActivateSkillTool(store).invoke({"name": "yanchang-assistant"}, ctx))

    assert res.is_error
    assert res.meta["reason"] == "project_mismatch"
    assert "active_skill" not in ctx.state
    assert "skill_body" not in ctx.state


def test_roster_and_slash_activation_are_context_scoped():
    store = _FakeStore([
        _skill("biao-brief", project="biao", allowed=["notice_report"]),
        _skill("yanchang-assistant", project="yanchang", allowed=["yc_plan_stats"]),
    ])
    ctx = _ctx(project="biao")
    ctx.state["allowed_tools"] = ["notice_report", "activate_skill"]
    messages = [Message(role=Role.USER, content="/yanchang-assistant hi")]

    asyncio.run(SkillActivationMiddleware(store).before_agent(ctx, messages))

    assert "active_skill" not in ctx.state
    assert "yanchang-assistant" not in ctx.state.get("skill_roster", "")
    assert "biao-brief" in ctx.state.get("skill_roster", "")
    assert messages[0].content == "/yanchang-assistant hi"


def test_default_skill_fail_soft_when_out_of_scope():
    store = _FakeStore([_skill("yanchang-assistant", project="yanchang", allowed=["yc_plan_stats"])])
    ctx = _ctx(project="biao")
    ctx.state["allowed_tools"] = ["yc_plan_stats", "activate_skill"]

    asyncio.run(SkillActivationMiddleware(store, "yanchang-assistant").before_agent(ctx, []))

    assert "active_skill" not in ctx.state
    assert ctx.state["skill_activation_warning"]["reason"] == "project_mismatch"


def test_admin_role_can_activate_permission_gated_default_skill():
    store = _FakeStore([
        _skill(
            "crm-marketing-assistant",
            project="crm",
            allowed=["crm_marketing_analyze", "server_datetime"],
            package="builtin-crm",
            permissions=["agent:crm:analytics:read"],
        )
    ])
    ctx = _ctx(project="crm", roles=["common", "super_admin"])
    ctx.state["allowed_tools"] = [
        "crm_marketing_analyze",
        "server_datetime",
        "activate_skill",
        "task",
    ]

    asyncio.run(SkillActivationMiddleware(store, "crm-marketing-assistant").before_agent(ctx, []))

    assert ctx.state["active_skill"] == "crm-marketing-assistant"
    assert ctx.state["allowed_tools"] == [
        "crm_marketing_analyze",
        "server_datetime",
    ]
