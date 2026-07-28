from __future__ import annotations

from pathlib import Path

from app.edition.build import PRODUCT_EDITION
from app.projects.yudao_biz.db import YudaoMysqlDB
from app.projects.yudao_biz.tools import ErpResourceAnalyzeTool

ERP_INTENT_KEYWORDS = {
    "sales": ("销售", "出库", "客户", "收入", "发货", "销售额"),
    "purchase": ("采购", "入库", "供应商", "采购额", "到货"),
    "inventory": ("库存", "存货", "低库存", "周转", "价值", "库存金额"),
    "partner": ("供应商", "客户主数据", "往来单位", "税率", "联系人"),
}
ERP_INTENT_DEFAULT = "sales"

_SUB_PROMPT = (
    "你是企业资源计划子助手。围绕 ERP 采购、销售、库存、供应商和客户主数据回答问题。"
    "必须优先调用 erp_resource_analyze；只输出工具支撑的数字和口径，不裸写 SQL。"
)


class ErpProject:
    key = "erp"
    intent_keywords = ERP_INTENT_KEYWORDS
    intent_default = ERP_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("erp", {}).get("default_skill", "erp-resource-assistant")

    def build_tools(self) -> list:
        return [
            ErpResourceAnalyzeTool(
                YudaoMysqlDB(self._cfg),
                require_workspace_binding=PRODUCT_EDITION != "enterprise",
            )
        ]
