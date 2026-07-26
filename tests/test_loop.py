"""AgentLoop 停止纪律与韧性：去重 / 强制收口(不再"已达最大步数") / max_steps 钳制 / 坏JSON / 工具异常补齐。"""
import asyncio
import json

from vango_harness.context import Identity, RunContext
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role, ToolResult
from vango_harness.middleware.base import Middleware, Pipeline
from vango_harness.models.base import ChatChunk, ToolCallDelta
from vango_harness.tools.base import ToolRegistry


class FakeTool:
    name = "ping"
    description = "测试工具"
    parameters = {"type": "object", "properties": {}}

    def __init__(self, content="ok", raises=False):
        self.calls = 0
        self._content = content
        self._raises = raises

    async def invoke(self, args, ctx):
        self.calls += 1
        if self._raises:
            raise RuntimeError("boom")
        return ToolResult(tool_call_id="", content=self._content)


class FakeModel:
    """req.tools is None（强制收口轮）→ 出最终文本；否则按 mode 出工具调用。"""
    name = "fake"

    def __init__(self, mode="thrash", bad_json=False):
        self.mode = mode
        self.bad_json = bad_json
        self.turn = 0

    async def stream(self, req):
        self.turn += 1
        if req.tools is None:
            yield ChatChunk(delta_content="最终答案", finish_reason="stop")
            return
        if self.bad_json:
            args = "{not valid json"
        elif self.mode == "dup":
            args = json.dumps({"q": "same"})            # 每轮相同 → 应被去重
        else:
            args = json.dumps({"q": self.turn})          # 每轮不同 → 不去重（模拟 thrash）
        yield ChatChunk(
            tool_call_deltas=[ToolCallDelta(index=0, id=f"c{self.turn}", name="ping", arguments=args)],
            finish_reason="tool_calls",
        )


def _loop(model, tool, **kw):
    reg = ToolRegistry()
    reg.register(tool)
    return AgentLoop(model, Pipeline([]), registry=reg, **kw)


def _ctx():
    return RunContext(run_id="run", thread_id="th", identity=Identity(user_id="u"), project="biao")


def _collect(loop):
    async def go():
        return [ev async for ev in loop.run(_ctx(), [Message(role=Role.USER, content="hi")])]
    return asyncio.run(go())


def test_max_steps_clamped():
    assert AgentLoop(FakeModel(), Pipeline([]), max_steps=1).max_steps == 2
    assert AgentLoop(FakeModel(), Pipeline([]), max_steps=0).max_steps == 2
    assert AgentLoop(FakeModel(), Pipeline([]), max_steps=8).max_steps == 8


def test_streaming_path_enters_model_wrapper():
    class Probe(Middleware):
        async def wrap_model_stream(self, ctx, req, call_next):
            ctx.state["stream_wrapped"] = req.model
            async for chunk in call_next():
                yield chunk

    ctx = _ctx()
    loop = AgentLoop(FakeModel(), Pipeline([Probe()]), registry=None)

    async def go():
        return [ev async for ev in loop.run(ctx, [Message(role=Role.USER, content="hi")])]

    evs = asyncio.run(go())

    assert ctx.state["stream_wrapped"] == "fake"
    assert [e for e in evs if e.type == "final"][-1].data["content"] == "最终答案"


def test_always_terminates_with_real_answer():
    # thrash：高产出(不触发低产出 streak)，靠 step/cap 强制收口，必出真答案、绝不"已达最大步数"
    tool = FakeTool(content="x" * 500)
    evs = _collect(_loop(FakeModel("thrash"), tool, max_steps=6))
    finals = [e for e in evs if e.type == "final"]
    assert finals and finals[-1].data["content"] == "最终答案"
    assert all("已达最大步数" not in (e.data.get("content") or "") for e in evs)
    assert tool.calls <= 6  # 受 max_steps 约束


def test_dedup_short_circuits_repeat():
    tool = FakeTool(content="small")  # 短结果→低产出，配合去重很快收口
    evs = _collect(_loop(FakeModel("dup"), tool, max_steps=8))
    assert tool.calls == 1  # 相同调用只真打一次
    assert any(e.type == "tool_end" and e.data.get("deduped") for e in evs)
    assert [e for e in evs if e.type == "final"]


def test_empty_tool_result_call_id_is_backfilled():
    tool = FakeTool(content="small")
    evs = _collect(_loop(FakeModel("dup"), tool, max_steps=4))
    tool_end = next(e for e in evs if e.type == "tool_end" and not e.data.get("deduped"))

    assert tool_end.data["tool_call_id"] == "c1"


def test_bad_json_returns_input_error_without_invoking():
    tool = FakeTool()
    evs = _collect(_loop(FakeModel(bad_json=True), tool, max_steps=4))
    assert tool.calls == 0  # 坏 JSON 不进工具
    assert any(e.type == "tool_end" and e.data.get("input_error") for e in evs)
    assert [e for e in evs if e.type == "final"]  # 不崩，仍收口


def test_tool_exception_is_normalized():
    tool = FakeTool(raises=True)
    evs = _collect(_loop(FakeModel("thrash"), tool, max_steps=4))
    assert any(e.type == "tool_end" and e.data.get("exec_error") for e in evs)  # 异常补齐为 is_error
    assert [e for e in evs if e.type == "final"]  # 整体不崩
