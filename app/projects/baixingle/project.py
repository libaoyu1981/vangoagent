from __future__ import annotations

from pathlib import Path

BAIXINGLE_INTENT_KEYWORDS = {
    "expiry": ("近效期", "效期", "滞销", "预警", "库存", "养护"),
    "policy": ("医保", "政策", "限价", "合规", "药品政策"),
    "delivery": ("配送", "到货", "配送率", "门店", "补货"),
    "platform": ("平台", "美团", "饿了么", "第三方", "线上"),
    "pricing": ("涨价", "调价", "价格", "毛利"),
    "performance": ("业绩", "绩效", "提成", "考勤", "销售数据"),
}
BAIXINGLE_INTENT_DEFAULT = "expiry"

_SUB_PROMPT = (
    "你是百姓乐大药房智慧经营子助手。优先围绕药店经营分析、近效期/预警、医保政策、配送、平台报表、"
    "涨价分析、业绩绩效等问题工作。需要运行已迁移 arkClaw/OpenClaw skill 时，先激活匹配 skill，"
    "再使用 run_skill_script 的受控入口；不要编造数据库结果，不要暴露连接串、密钥或本地路径中的敏感信息。"
)


class BaixingleProject:
    key = "baixingle"
    intent_keywords = BAIXINGLE_INTENT_KEYWORDS
    intent_default = BAIXINGLE_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("baixingle", {}).get("default_skill", "baixingle-assistant")

    def build_tools(self) -> list:
        return []
