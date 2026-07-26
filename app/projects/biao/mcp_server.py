"""biao 能力 MCP server (stdio)。把 notice_search / notice_stats 暴露为 MCP 工具。

能力以 MCP 形式接入 → 可热插拔、跨项目可移植（蓝图核心，治"无共享资产"）。
复用现有 NoticeStatsTool / NoticeSearchTool 逻辑：bridge 注入的 region_scope 用于 RLS。
注意：本进程 stdout 只能是 MCP 协议帧，业务代码不得 print。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from vango_harness.config import load_config
from vango_harness.context import Identity, RunContext
from vango_harness.models.registry import get_embedding, get_model, init_embeddings, init_models
from vango_harness.rerank.llm import LLMReranker
from app.projects.biao.budget_tool import NoticeBudgetTool
from app.projects.biao.notice_db import NoticeDB
from app.projects.biao.notice_search_tool import NoticeSearchTool
from app.projects.biao.notice_stats_tool import NoticeStatsTool
from app.projects.biao.report_tool import NoticeReportTool
from app.projects.biao.rls import set_unscoped_policy
from app.projects.biao.search_setup import build_search_store

cfg = load_config(ROOT / "config.yaml")
init_models(cfg)
init_embeddings(cfg)
set_unscoped_policy(cfg.get("security", {}).get("rls_allow_unscoped", True))  # 与网关一致的 RLS 兜底策略

_db = NoticeDB(cfg["biao"]["pg_dsn"])
TOOLS = {"notice_stats": NoticeStatsTool(_db), "notice_report": NoticeReportTool(_db)}
if (ROOT / cfg["biao"]["budget_db"]).exists():
    TOOLS["notice_budget"] = NoticeBudgetTool(str(ROOT / cfg["biao"]["budget_db"]))
_store = build_search_store(cfg, ROOT)
if _store is not None:
    _reranker = LLMReranker(get_model(cfg["default_model"])) if cfg["biao"].get("rerank") == "llm" else None
    TOOLS["notice_search"] = NoticeSearchTool(get_embedding(cfg["default_embedding"]), _store, _reranker)

server = Server("biao")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [types.Tool(name=t.name, description=t.description, inputSchema=t.parameters) for t in TOOLS.values()]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    tool = TOOLS.get(name)
    if tool is None:
        payload = {"content": f"未知工具 {name}", "meta": {}}
        return [types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]
    args = dict(arguments or {})
    attrs = {}  # bridge 从可信身份注入的数据域键（RLS）：region_scope + data_scope
    for k in ("region_scope", "data_scope"):
        v = args.pop(k, None)
        if v not in (None, ""):
            attrs[k] = v
    ctx = RunContext(run_id="mcp", thread_id="mcp", identity=Identity(user_id="mcp", attrs=attrs))
    res = await tool.invoke(args, ctx)
    payload = {"content": res.content, "meta": res.meta, "is_error": res.is_error}
    return [types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]


async def main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
