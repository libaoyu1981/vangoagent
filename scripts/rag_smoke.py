"""RAG 端到端验证（进程内，结果写 UTF-8 文件，绕开 Windows 控制台编码）。

uv run python scripts/rag_smoke.py "你的问题"
"""
from __future__ import annotations

import asyncio
import io
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vango_harness.config import load_config
from vango_harness.context import Identity, RunContext
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.base import Pipeline
from vango_harness.middleware.context_inject import ContextInjectMiddleware
from vango_harness.models.registry import get_embedding, get_model, init_embeddings, init_models
from vango_harness.tools.base import ToolRegistry
from vango_harness.vectorstore.numpy_store import NumpyVectorStore
from app.projects.biao.notice_search_tool import NoticeSearchTool

OUT = ROOT / "scripts" / "_rag_smoke_out.txt"
SYSTEM = (
    "你是 Vango 标讯助手。涉及具体招标公告/项目/地区行业标讯的问题，必须先调用 notice_search 检索再作答，"
    "答案基于检索结果并标注来源链接；检索不到就如实说没有，不要编造。"
)


async def main(question: str) -> None:
    cfg = load_config(ROOT / "config.yaml")
    init_models(cfg); init_embeddings(cfg)
    store = NumpyVectorStore(); store.load(str(ROOT / cfg["biao"]["vector_store"]))
    registry = ToolRegistry()
    registry.register(NoticeSearchTool(get_embedding(cfg["default_embedding"]), store))
    loop = AgentLoop(get_model(cfg["default_model"]),
                     Pipeline([ContextInjectMiddleware(SYSTEM), AuditMiddleware()]),
                     registry=registry, max_steps=6)
    ctx = RunContext(run_id=str(uuid.uuid4()), thread_id=str(uuid.uuid4()),
                     identity=Identity(user_id="rag-smoke", channel_user_id="rag-smoke", roles=["tester"]))

    buf = io.StringIO()
    buf.write(f"问题：{question}\n向量库 vectors={len(store)}\n{'='*60}\n")
    async for ev in loop.run(ctx, [Message(role=Role.USER, content=question)]):
        if ev.type == "tool_start":
            buf.write(f"\n[工具调用] {ev.data.get('name')} args={ev.data.get('args')}\n")
        elif ev.type == "tool_end":
            srcs = ev.data.get("sources", [])
            buf.write(f"[工具返回] 命中 {len(srcs)} 条来源：\n")
            for s in srcs:
                buf.write(f"   - {s.get('title')}  (score={s.get('score')})  {s.get('url')}\n")
        elif ev.type == "final":
            buf.write(f"\n{'='*60}\n[最终回答]\n{ev.data.get('content','')}\n")
    OUT.write_text(buf.getvalue(), encoding="utf-8")
    print("written:", OUT)


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "帮我找几条招标公告，关于设备维修或化工的，列出标题、地区和来源链接"
    asyncio.run(main(q))
