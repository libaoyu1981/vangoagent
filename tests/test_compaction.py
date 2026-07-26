"""轻量 compaction：超阈值折叠旧工具结果、保留最近 K、保留配对、幂等。"""
import asyncio

from vango_harness.context import Identity, RunContext
from vango_harness.messages import Message, Role, ToolCall
from vango_harness.middleware.compaction import CompactionMiddleware, _COMPACTED
from vango_harness.models.base import ModelRequest


def _ctx():
    return RunContext(run_id="r", thread_id="t", identity=Identity(user_id="u"))


def _run(mw, req):
    asyncio.run(mw.before_model(_ctx(), req))


def test_no_compaction_under_threshold():
    req = ModelRequest(messages=[Message(role=Role.USER, content="hi")], model="m")
    _run(CompactionMiddleware(max_input_tokens=10_000), req)
    assert req.messages[0].content == "hi"


def test_folds_old_keeps_recent_and_count():
    big = "x" * 4000
    msgs = [Message(role=Role.USER, content="q")] + [
        Message(role=Role.TOOL, content=big, tool_call_id=str(i), name="t") for i in range(4)
    ]
    req = ModelRequest(messages=msgs, model="m")
    _run(CompactionMiddleware(max_input_tokens=3000, keep_recent_tools=2), req)
    tools = [m for m in req.messages if m.role == Role.TOOL]
    assert tools[0].content == _COMPACTED and tools[1].content == _COMPACTED  # 旧的折叠
    assert tools[2].content == big and tools[3].content == big                 # 最近 2 条保留
    assert req.messages[0].content == "q"                                      # 非工具消息不动
    assert len(req.messages) == 5                                              # 不删消息（保配对）


def test_protects_current_batch():
    # 一步并发产生多条 TOOL（最后一条 assistant tool_calls 之后），即便超 keep 也不折（模型这步要用）
    big = "x" * 4000
    tc = [ToolCall(id="x", name="t", arguments={})]
    msgs = [
        Message(role=Role.USER, content="q"),
        Message(role=Role.ASSISTANT, content=None, tool_calls=tc),
        Message(role=Role.TOOL, content=big, tool_call_id="o1", name="t"),  # 旧批
        Message(role=Role.TOOL, content=big, tool_call_id="o2", name="t"),
        Message(role=Role.ASSISTANT, content=None, tool_calls=tc),          # 最后一条 tool_calls
        Message(role=Role.TOOL, content=big, tool_call_id="c1", name="t"),  # 本回合批（不折）
        Message(role=Role.TOOL, content=big, tool_call_id="c2", name="t"),
        Message(role=Role.TOOL, content=big, tool_call_id="c3", name="t"),
    ]
    req = ModelRequest(messages=msgs, model="m")
    _run(CompactionMiddleware(max_input_tokens=3000, keep_recent_tools=1), req)
    assert msgs[2].content == _COMPACTED and msgs[3].content == _COMPACTED  # 旧批折叠
    assert msgs[5].content == big and msgs[6].content == big and msgs[7].content == big  # 本回合保住


def test_keep_zero_folds_all_old():
    big = "x" * 4000
    msgs = [Message(role=Role.TOOL, content=big, tool_call_id=str(i), name="t") for i in range(3)]
    req = ModelRequest(messages=msgs, model="m")
    _run(CompactionMiddleware(max_input_tokens=1000, keep_recent_tools=0), req)
    assert all(m.content == _COMPACTED for m in msgs)  # keep=0 应全折（非 [:-0] 退化为全留）


def test_idempotent():
    big = "x" * 4000
    msgs = [Message(role=Role.TOOL, content=big, tool_call_id=str(i), name="t") for i in range(4)]
    req = ModelRequest(messages=msgs, model="m")
    mw = CompactionMiddleware(max_input_tokens=2000, keep_recent_tools=2)
    _run(mw, req)
    _run(mw, req)  # 二次不应把已折叠的再算/把保留的也折叠
    folded = [m for m in req.messages if m.content == _COMPACTED]
    assert len(folded) == 2
