"""yanchang 意图关键词表（仅审计打标用）。词表属项目层，内核 router 只提供匹配机制。"""
YANCHANG_INTENT_KEYWORDS = {
    "ask_data": ["多少", "吨", "车", "统计", "汇总", "排名", "占比", "趋势", "净重", "毛重",
                 "磅单", "计划", "拉了", "发运", "到货", "提货", "煤种"],
}
YANCHANG_INTENT_DEFAULT = "ask_data"
