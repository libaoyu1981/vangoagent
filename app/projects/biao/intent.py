"""biao 意图关键词表（审计/观测打标用）。

词表属于项目层 —— 内核 router 只提供匹配机制，业务词汇放这里，不污染 vango_harness。
（当前 intent 仅写 ctx.state['intent'] 供审计，不参与工具/技能选择。）
"""

BIAO_INTENT_KEYWORDS = {
    "ask_data": ["多少", "产量", "进尺", "金额", "中标价", "统计", "排名", "占比", "环比", "同比"],
    "report": ["周报", "月报", "简报", "报告", "汇总材料", "班前会"],
}
BIAO_INTENT_DEFAULT = "ask_knowledge"  # biao 标讯以检索为主
