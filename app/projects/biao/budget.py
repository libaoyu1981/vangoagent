"""预算文本 → 数值（元）容错解析 + 金额格式化。

budget 是公告原文文本，口径不一：261000元 / 500万元 / 10000万元 / 371.039318万元 /
1,234,567元 / 100-200万元 / 面议 / 详见文件。解析策略：取首个数字 × 串内主导单位（亿>万>元）；
无数字或非正数 → None（不可解析）。范围取下界（首数字），近似但透明。
"""
from __future__ import annotations

import re

# 金额 = 数字【紧邻】金额单位（年份2024、标段号'第1'后面不是单位 → 天然不被捕获）
_AMOUNT = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(亿元|万元|亿|万|元)")
_UNIT_FIRST = re.compile(r"(亿元|万元|亿|万|元)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)")  # 单位前置 兜底
_MULT = {"亿元": 1e8, "万元": 1e4, "亿": 1e8, "万": 1e4, "元": 1.0}
# 周期/单价/比例标记：命中则该数字不是项目总预算，排除（防 500元/年、单价、120% 污染）
_BLACK = re.compile(r"(/\s*(年|月|日|吨|台|个|部|平|度|人|次|套|株|棵|m|千瓦)|每|单价|费率|利率|折|%|％)")
_BUDGET_KW = re.compile(r"(预算|控制价|限价|最高限价|招标控制|金额|总价|中标价|成交价)")


def parse_budget(text) -> float | None:
    """从预算原文取项目总额（元）。多金额(多标段)取最大、优先预算关键词邻近值；
    周期/单价/比例排除；无法判定返回 None（宁可漏判，不造数污染聚合）。"""
    if not text:
        return None
    t = str(text).replace(",", "").replace("，", "").strip()
    cands: list[tuple[float, bool]] = []  # (金额, 是否紧邻预算关键词)
    for m in _AMOUNT.finditer(t):
        if _BLACK.search(t[max(0, m.start() - 8):m.end() + 4]):  # 周期/单价/比例 → 跳过
            continue
        val = float(m.group(1)) * _MULT[m.group(2)]
        if val > 0:
            cands.append((val, bool(_BUDGET_KW.search(t[max(0, m.start() - 6):m.start()]))))
    if not cands:  # 兜底：单位前置（"(万元):500"）
        for m in _UNIT_FIRST.finditer(t):
            if _BLACK.search(t[max(0, m.start() - 4):m.end() + 4]):
                continue
            val = float(m.group(2)) * _MULT[m.group(1)]
            if val > 0:
                cands.append((val, False))
    if not cands:
        return None
    kw = [v for v, near in cands if near]
    return max(kw) if kw else max(v for v, _ in cands)


def fmt_money(cny: float | None) -> str:
    if cny is None:
        return "—"
    if cny >= 1e8:
        return f"{cny / 1e8:.2f}亿元"
    if cny >= 1e4:
        return f"{cny / 1e4:.2f}万元"
    return f"{cny:.0f}元"
