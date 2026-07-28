from __future__ import annotations

from pathlib import Path

from app.edition.build import PRODUCT_EDITION
from app.projects.yudao_biz.db import YudaoMysqlDB
from app.projects.yudao_biz.tools import MallOperationAnalyzeTool

MALL_INTENT_KEYWORDS = {
    "sales": ("交易", "GMV", "订单", "销售额", "支付", "成交", "退款"),
    "product": ("商品", "SKU", "SPU", "库存", "价格", "动销"),
    "member": ("会员", "新增会员", "等级", "积分", "复购"),
    "aftersale": ("售后", "退款", "退货", "售后率", "客诉"),
    "traffic": ("浏览", "收藏", "加购", "流量", "评论", "转化"),
}
MALL_INTENT_DEFAULT = "sales"

_SUB_PROMPT = (
    "你是电商运营子助手。围绕商城交易、商品、会员、售后、支付和流量行为回答问题。"
    "必须优先调用 mall_operation_analyze；金额字段按工具口径从分换算为元，不能编造业务结果。"
)


class MallProject:
    key = "mall"
    intent_keywords = MALL_INTENT_KEYWORDS
    intent_default = MALL_INTENT_DEFAULT
    sub_prompt = _SUB_PROMPT
    mcp_rls_attrs = ()

    def __init__(self, cfg: dict, root: Path):
        self._cfg = cfg
        self._root = root
        self.default_skill = cfg.get("mall", {}).get("default_skill", "mall-operation-assistant")

    def build_tools(self) -> list:
        return [
            MallOperationAnalyzeTool(
                YudaoMysqlDB(self._cfg),
                require_workspace_binding=PRODUCT_EDITION != "enterprise",
            )
        ]
