"""JianyanProject —— 检验经营分析项目束（平台第三真实样本 · 自包含 skill 示范）。

与 biao/yanchang 不同：jianyan 不注册项目私有数据工具，分析逻辑全部封装在**自包含 skill**
`jianyan-analysis` 的 `scripts/` 里，由全局的 `run_skill_script` 受治理执行。这正是"和 ArkClaw
同构、迁移近零成本"的样板——换平台只搬 skill 目录。

DB 由 resolve_dsn 从 biao DSN 派生（同 PG 服务器、库名 jianyan）；仅用 re，避免网关启动引入 pandas。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

JIANYAN_INTENT_KEYWORDS = {
    "quality": ("数据质量", "脏数据", "空值", "账不平", "乱价", "体检", "健康分"),
    "dashboard": ("看板", "趋势", "客户贡献", "销售额", "检验量", "集中度"),
    "margin": ("毛利", "毛利率", "分级", "abc", "客户价值"),
    "price": ("价格", "三价", "倒挂", "少收", "稽核", "标准价", "合同价"),
    "reconcile": ("对账", "his", "检测量", "一致性"),
}
JIANYAN_INTENT_DEFAULT = "quality"

_SUB_PROMPT = (
    "你是检验经营分析子助手，专注完成交给你的单个子问题：用 run_skill_script 跑 jianyan-analysis "
    "技能里对应的分析脚本，基于脚本输出简洁给出该子问题的结论与关键数字，并保留口径标注，不展开其他内容。"
)


def resolve_dsn(cfg: dict) -> str:
    """jianyan 库 DSN：环境变量优先，其次项目配置，最后从 biao DSN 派生。"""
    env_dsn = os.environ.get("JIANYAN_DSN", "").strip()
    if env_dsn:
        return env_dsn
    jc = cfg.get("jianyan") or {}
    if jc.get("pg_dsn"):
        return str(jc["pg_dsn"])
    return re.sub(r"/[^/?]+(\?|$)", "/jianyan\\1", cfg["biao"]["pg_dsn"])


class JianyanProject:
    key = "jianyan"
    intent_keywords = JIANYAN_INTENT_KEYWORDS
    intent_default = JIANYAN_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("jianyan", {}).get("default_skill", "jianyan-analysis")

    def dsn(self) -> str:
        return resolve_dsn(self._cfg)

    def build_tools(self) -> list:
        # 无项目私有数据工具：分析走自包含 skill + 全局 run_skill_script。
        return []
