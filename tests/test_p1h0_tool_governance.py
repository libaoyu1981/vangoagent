from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

from app.persistence.run_event_repo import RunEventRepository
from vango_harness.context import Identity, RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.middleware.base import Pipeline
from vango_harness.middleware.tool_governance import ToolGovernanceMiddleware, parse_rate_limit_per_minute
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.skills.parser import Skill
from vango_harness.tools.base import ToolMetadata, ToolRegistry
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool


def _ctx(tmp_path: Path) -> RunContext:
    ctx = RunContext(
        run_id="run-p1h0",
        thread_id="thread",
        tenant_id="tenant-a",
        identity=Identity(user_id="user-a", permissions=["*"]),
        project="biao",
    )
    ctx.state[SINK_STATE_KEY] = RunEventRepository(str(tmp_path / "run-events.db"))
    return ctx


class _GovernedTool:
    name = "governed"
    description = "governed test tool"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, *, metadata: ToolMetadata, delay_s: float = 0.0):
        self.metadata = metadata
        self.delay_s = delay_s
        self.calls = 0

    async def invoke(self, args, ctx):
        self.calls += 1
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return ToolResult(tool_call_id="", content="ok")


def test_parse_rate_limit_per_minute_accepts_common_forms():
    assert parse_rate_limit_per_minute("10/min") == 10
    assert parse_rate_limit_per_minute("10 per minute") == 10
    assert parse_rate_limit_per_minute("10 requests/min") == 10
    assert parse_rate_limit_per_minute("10") == 10
    assert parse_rate_limit_per_minute("bad") is None


def test_tool_governance_enforces_timeout_and_records_event(tmp_path):
    ctx = _ctx(tmp_path)
    registry = ToolRegistry()
    tool = _GovernedTool(metadata=ToolMetadata(timeout_ms=10), delay_s=0.05)
    registry.register(tool)
    pipeline = Pipeline([ToolGovernanceMiddleware(registry)])
    call = ToolCall(id="call-timeout", name="governed", arguments={})

    async def base_invoke():
        return await tool.invoke({}, ctx)

    result = asyncio.run(pipeline.run_tool(ctx, call, base_invoke))

    assert result.is_error is True
    assert result.meta["tool_timeout"] is True
    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    assert rows[-1]["event_type"] == "tool_timeout"
    assert rows[-1]["payload"]["timeout_ms"] == 10


def test_tool_governance_enforces_rate_limit_per_tenant_user_tool(tmp_path):
    ctx = _ctx(tmp_path)
    registry = ToolRegistry()
    tool = _GovernedTool(metadata=ToolMetadata(rate_limit="1/min"))
    registry.register(tool)
    pipeline = Pipeline([ToolGovernanceMiddleware(registry)])

    async def invoke(call_id: str):
        call = ToolCall(id=call_id, name="governed", arguments={})

        async def base_invoke():
            result = await tool.invoke({}, ctx)
            return result.model_copy(update={"tool_call_id": call.id})

        return await pipeline.run_tool(ctx, call, base_invoke)

    first = asyncio.run(invoke("call-1"))
    second = asyncio.run(invoke("call-2"))

    assert first.is_error is False
    assert second.is_error is True
    assert second.meta["rate_limited"] is True
    assert tool.calls == 1
    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    assert rows[-1]["event_type"] == "tool_rate_limit_blocked"
    assert rows[-1]["payload"]["limit_per_minute"] == 1


class _SkillStore:
    def __init__(self, skill: Skill):
        self.skill = skill

    def names(self):
        return [self.skill.name]

    def get(self, name):
        return self.skill


def test_run_skill_script_does_not_inherit_platform_env_and_redacts_injected_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("VANGO_SECRET_PLATFORM", "platform-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-platform-secret-value")
    input_dir = tmp_path / "arkclaw-input"
    input_dir.mkdir()
    monkeypatch.setenv("OPENCLAW_INPUT_DIR", str(input_dir))

    skill_dir = tmp_path / "skills" / "leak-check"
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("# leak-check\n", encoding="utf-8")
    (scripts_dir / "show_env.py").write_text(
        textwrap.dedent(
            """
            import os
            print("platform=" + str(os.environ.get("VANGO_SECRET_PLATFORM", "missing")))
            print("openai=" + str(os.environ.get("OPENAI_API_KEY", "missing")))
            print("dsn=" + str(os.environ.get("JIANYAN_DSN", "missing")))
            print("input=" + str(os.environ.get("OPENCLAW_INPUT_DIR", "missing")))
            print("output=" + str(os.environ.get("OPENCLAW_OUTPUT_DIR", "missing")))
            """
        ).strip(),
        encoding="utf-8",
    )
    skill = Skill(
        name="leak-check",
        description="test",
        body="",
        allowed_tools=["run_skill_script"],
        path=str(skill_dir / "SKILL.md"),
    )
    ctx = _ctx(tmp_path)
    ctx.state["active_skill"] = "leak-check"
    ctx.state["allowed_tools"] = ["run_skill_script"]
    tool = RunSkillScriptTool(_SkillStore(skill), env_extra={"JIANYAN_DSN": "postgres://secret-dsn"})

    result = asyncio.run(tool.invoke({"script": "show_env.py"}, ctx))

    assert result.is_error is False
    assert "platform=missing" in result.content
    assert "openai=missing" in result.content
    assert "postgres://secret-dsn" not in result.content
    assert "dsn=<redacted>" in result.content
    assert "VANGO_SECRET_PLATFORM" not in result.meta["env_keys"]
    assert "OPENAI_API_KEY" not in result.meta["env_keys"]
    assert "JIANYAN_DSN" in result.meta["env_keys"]
    assert f"input={input_dir}" in result.content
    assert "OPENCLAW_INPUT_DIR" in result.meta["env_keys"]
    expected_output_root = str(skill_dir / "out")
    assert f"output={expected_output_root}" in result.content
    assert "OPENCLAW_OUTPUT_DIR" in result.meta["env_keys"]
    assert "ARKCLAW_OUTPUT_DIR" in result.meta["env_keys"]
