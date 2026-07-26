"""YanchangProject —— 延长物流项目的 Project 束（平台第二真实样本）。

收 yanchang 特有的一切：问数工具(磅单/计划)、默认技能、子助手提示、意图词表。
读自己的 cfg['yanchang'] 块；DB 由 resolve_dsn 派生（同 PG 服务器、库名 yanchang）。
磅单识别(vision)与计划/磅单入库走网关旁路服务，不在 build_tools 里（AI 只产草稿、不入账）。
"""
from __future__ import annotations

from pathlib import Path

from app.projects.yanchang.intent import YANCHANG_INTENT_DEFAULT, YANCHANG_INTENT_KEYWORDS
from app.projects.yanchang.yanchang_db import YanchangDB, resolve_dsn
from app.projects.yanchang.yanchang_tools import PlanStatsTool, RecordPlanTool, WeighStatsTool

_SUB_PROMPT = (
    "你是延长物流子助手，专注完成交给你的单个子问题：用 yc_weigh_stats / yc_plan_stats 查证"
    "磅单与运输计划数据后，简洁直接地给出该子问题的答案与关键数字，不要展开其他内容。"
)


class YanchangProject:
    key = "yanchang"
    intent_keywords = YANCHANG_INTENT_KEYWORDS
    intent_default = YANCHANG_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("yanchang", {}).get("default_skill", "yanchang-assistant")

    def build_tools(self) -> list:
        db = YanchangDB(resolve_dsn(self._cfg))
        model_name = self._cfg.get("default_model", "glm-5.2")
        return [WeighStatsTool(db), PlanStatsTool(db), RecordPlanTool(db, model_name)]
