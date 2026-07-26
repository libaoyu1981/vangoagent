"""子任务执行器：完成/超时回收部分结果/异常分类 + 结构化耗时与工具数。"""
import asyncio

from vango_harness.context import Identity, RunContext
from vango_harness.messages import Event, Message, Role
from vango_harness.subagents.executor import SubagentExecutor


class FakeLoop:
    def __init__(self, mode):
        self.mode = mode

    async def run(self, ctx, messages):
        if self.mode == "boom":
            raise RuntimeError("permission denied")  # 函数含 yield → 仍是异步生成器
        if self.mode == "slow":
            messages.append(Message(role=Role.ASSISTANT, content="部分进展"))
            await asyncio.sleep(5)
        else:
            messages.append(Message(role=Role.ASSISTANT, content="partial"))
        yield Event(type="final", data={"content": "done"})


def _ctx():
    return RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"))


def _run(mode, timeout=60.0):
    ex = SubagentExecutor(lambda ctx: FakeLoop(mode), timeout=timeout)  # factory 现收 ctx（按项目选提示/工具）
    return asyncio.run(ex.run("do it", _ctx()))


def test_completed_with_metrics():
    r = _run("ok")
    assert r.status == "completed" and r.answer == "done"
    assert r.duration_ms >= 0 and r.error_type is None


def test_timeout_recovers_partial():
    r = _run("slow", timeout=0.1)
    assert r.status == "timeout" and r.error_type == "timeout"
    assert "部分进展" in r.answer  # 超时回收已得到的部分结果


def test_failure_classified_rbac():
    r = _run("boom")
    assert r.status == "failed" and r.error_type == "rbac"
