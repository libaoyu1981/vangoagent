"""问数/问知端到端：跑 agent 循环（带 notice_stats + notice_search），把
工具调用(含生成的 SQL)与最终回答写成 JSON（UTF-8），供人工或 eval 校验。

uv run python scripts/stats_smoke.py "各地区招标数量排名前5" --out scripts/_stats_out.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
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
from app.projects.biao.notice_db import NoticeDB
from app.projects.biao.notice_search_tool import NoticeSearchTool
from app.projects.biao.notice_stats_tool import NoticeStatsTool
from app.projects.biao.report_tool import NoticeReportTool

SYSTEM = (
    "你是 Vango 标讯助手。问数(多少条/排名/分布/趋势)用 notice_stats；找具体公告用 notice_search。"
    "答案基于工具返回，标注来源/口径，查不到如实说，不编造。数据覆盖 2026-03-05~2026-05-15。"
)


def build_registry(cfg) -> ToolRegistry:
    reg = ToolRegistry()
    db = NoticeDB(cfg["biao"]["pg_dsn"])
    reg.register(NoticeStatsTool(db))
    reg.register(NoticeReportTool(db))
    if (ROOT / cfg["biao"]["budget_db"]).exists():
        from app.projects.biao.budget_tool import NoticeBudgetTool
        reg.register(NoticeBudgetTool(str(ROOT / cfg["biao"]["budget_db"])))
    sp = ROOT / cfg["biao"]["vector_store"]
    if sp.exists():
        store = NumpyVectorStore(); store.load(str(sp))
        from vango_harness.rerank.llm import LLMReranker
        rr = LLMReranker(get_model(cfg["default_model"])) if cfg["biao"].get("rerank") == "llm" else None
        reg.register(NoticeSearchTool(get_embedding(cfg["default_embedding"]), store, rr))
    return reg


async def run(question: str) -> dict:
    cfg = load_config(ROOT / "config.yaml")
    init_models(cfg); init_embeddings(cfg)
    loop = AgentLoop(get_model(cfg["default_model"]),
                     Pipeline([ContextInjectMiddleware(SYSTEM), AuditMiddleware()]),
                     registry=build_registry(cfg), max_steps=6)
    ctx = RunContext(run_id=str(uuid.uuid4()), thread_id=str(uuid.uuid4()),
                     identity=Identity(user_id="stats", channel_user_id="stats", roles=["tester"]))
    calls, pending, final = [], None, ""
    async for ev in loop.run(ctx, [Message(role=Role.USER, content=question)]):
        if ev.type == "tool_start":
            pending = {"name": ev.data.get("name"), "args": ev.data.get("args")}
        elif ev.type == "tool_end":
            d = dict(ev.data)
            calls.append({"name": (pending or {}).get("name"), "args": (pending or {}).get("args"),
                          "sql": d.get("sql"), "params": d.get("params"), "rows": d.get("rows"),
                          "sources": d.get("sources")})
            pending = None
        elif ev.type == "final":
            final = ev.data.get("content", "")
    return {"question": question, "tool_calls": calls, "final_answer": final}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default=None)
    ap.add_argument("--qfile", help="从 UTF-8 文件读取问题（避免中文 argv 编码问题）")
    ap.add_argument("--out", default=str(ROOT / "scripts" / "_stats_out.json"))
    args = ap.parse_args()
    q = Path(args.qfile).read_text(encoding="utf-8").strip() if args.qfile else args.question
    result = asyncio.run(run(q))
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("written:", args.out)
