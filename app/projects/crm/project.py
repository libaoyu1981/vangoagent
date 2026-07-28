from __future__ import annotations

from pathlib import Path

from app.edition.build import PRODUCT_EDITION
from app.projects.yudao_biz.db import YudaoMysqlDB
from app.projects.yudao_biz.tools import CrmMarketingAnalyzeTool

CRM_INTENT_KEYWORDS = {
    "funnel": ("线索", "客户", "转化", "漏斗", "商机", "合同", "成交"),
    "customer": ("客户画像", "行业", "等级", "来源", "重点客户", "客户分层"),
    "receivable": ("回款", "合同金额", "现金", "收款", "应收", "到账"),
    "followup": ("跟进", "待办", "逾期", "下次联系", "销售动作", "拜访"),
}
CRM_INTENT_DEFAULT = "funnel"

_SUB_PROMPT = (
    "你是客户营销子助手。围绕 CRM 线索、客户、商机、合同、回款和跟进记录回答问题。"
    "必须优先调用 crm_marketing_analyze；只根据工具返回的统计口径作答，不编造客户和金额。"
)


class CrmProject:
    key = "crm"
    intent_keywords = CRM_INTENT_KEYWORDS
    intent_default = CRM_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("crm", {}).get("default_skill", "crm-marketing-assistant")

    def build_tools(self) -> list:
        return [
            CrmMarketingAnalyzeTool(
                YudaoMysqlDB(self._cfg),
                require_workspace_binding=PRODUCT_EDITION != "enterprise",
            )
        ]
