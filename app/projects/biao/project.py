"""BiaoProject —— biao 标讯项目的 Project 束。

把 biao 特有的一切（数据工具装配、默认技能、子助手提示、意图词表、MCP 数据域键）收在这里。
读自己的配置块 cfg["biao"]；host 不再认识 biao，只通过 Project 协议拿这些。
RLS 策略在 app/projects/biao/rls.py（fail-closed）。
"""
from __future__ import annotations

from pathlib import Path

from vango_harness.models.registry import get_embedding, get_model
from vango_harness.rerank.llm import LLMReranker
from app.projects.biao.budget_tool import NoticeBudgetTool
from app.projects.biao.intent import BIAO_INTENT_DEFAULT, BIAO_INTENT_KEYWORDS
from app.projects.biao.notice_db import NoticeDB
from app.projects.biao.notice_search_tool import NoticeSearchTool
from app.projects.biao.notice_stats_tool import NoticeStatsTool
from app.projects.biao.report_tool import NoticeReportTool
from app.projects.biao.search_setup import build_search_store

_SUB_PROMPT = (
    "你是标讯子助手，专注完成交给你的单个子问题：用 notice_search/notice_stats/notice_report 查证后，"
    "简洁直接地给出该子问题的答案与关键数字/来源，不要展开其他内容。"
)


class BiaoProject:
    key = "biao"
    intent_keywords = BIAO_INTENT_KEYWORDS
    intent_default = BIAO_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ("region_scope", "data_scope")

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("biao", {}).get("default_skill", "biao-assistant")

    def build_tools(self) -> list:
        """构建 biao 数据工具实例（同时供 lead 与 sub；task/activate_skill/remember 是 host 加的 lead 专属内置）。"""
        cfg, root = self._cfg, self._root
        db = NoticeDB(cfg["biao"]["pg_dsn"])
        tools = [NoticeStatsTool(db), NoticeReportTool(db)]
        if (root / cfg["biao"]["budget_db"]).exists():
            tools.append(NoticeBudgetTool(str(root / cfg["biao"]["budget_db"])))
        store = build_search_store(cfg, root)
        if store is not None:
            rr = LLMReranker(get_model(cfg["default_model"])) if cfg["biao"].get("rerank") == "llm" else None
            rag_cfg = cfg["biao"].get("rag", {})
            tools.append(
                NoticeSearchTool(
                    get_embedding(cfg["default_embedding"]),
                    store,
                    rr,
                    min_citations=rag_cfg.get("min_citations", 1),
                    min_score=rag_cfg.get("min_score", 0.018),
                    overfetch_factor=rag_cfg.get("overfetch_factor", 4),
                )
            )
        return tools
