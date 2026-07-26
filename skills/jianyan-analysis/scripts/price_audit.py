"""价格稽核（req4·系统内）——标准价/合同价/实收 三价勾稽 + 待核查清单。

只用现有数据先做"系统内"稽核（电子合同/项目册待客户补后可做"对权威价"版）。
口径：标准价 standard_price=项目挂牌价；合同价 contract_price=客户协议价（通常≤标准价）；
      应收 expected=合同价×数量；price_gap=实收 actual_price − 应收。剔测试数据。
叙事口径：AI 数字员工帮客户守住经营——所有差异一律表述为「实收低于/高于应收，待核查/待确认」，
      不下结论、不问责；清单移交财务/信息中心复核。
自包含脚本：DSN 从环境变量 JIANYAN_DSN 读取（由 run_skill_script 注入，或手动 export）。
Excel 产物：价格稽核_待核查清单.xlsx（标准价缺失/价格倒挂/实收与应收差异/同项目多价）。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from decimal import Decimal
from pathlib import Path

import psycopg2
from _jianyan_runtime import OUTPUT_DIR as _RUNTIME_OUT
from _jianyan_runtime import SKILL_DIR
from _jianyan_runtime import dsn as _runtime_dsn

BASE = "from jianyan_detail where not is_test"
EXCEL_NAME = "价格稽核_待核查清单.xlsx"
TOP_N = 500          # Excel 明细清单每表上限
BIG_AMOUNT = 5000    # 单笔大额明细复核阈值（元）


def _dsn() -> str:
    return _runtime_dsn()


def parse_args() -> None:
    """This entrypoint is intentionally full-volume; reject accidental scope flags."""
    argparse.ArgumentParser(description="系统内三价全量稽核（不接受月份或客户过滤参数）").parse_args()


def _output_dir() -> Path:
    # 输出目录约定：复用 _jianyan_runtime 的 OUTPUT_DIR（OPENCLAW/ARKCLAW 注入时生效），
    # 本地无环境变量时兜底 skill 目录下 out/。
    if os.environ.get("OPENCLAW_OUTPUT_DIR") or os.environ.get("ARKCLAW_OUTPUT_DIR"):
        out = _RUNTIME_OUT
    else:
        out = SKILL_DIR / "out"
    out.mkdir(parents=True, exist_ok=True)
    return out


def q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def build(cur) -> dict:
    o: dict = {}
    o["tot"] = q(cur, f"select count(*), round(coalesce(sum(actual_price),0),2) {BASE}")[0]
    o["std_zero"] = q(cur, f"select count(*), round(coalesce(sum(actual_price),0),2) {BASE} and (standard_price is null or standard_price=0)")[0]
    o["inverted"] = q(cur, f"select count(*) {BASE} and standard_price>0 and contract_price>standard_price")[0]
    o["zero_neg"] = q(cur, f"select count(*) {BASE} and (actual_price is null or actual_price<=0)")[0]
    # 实收 vs 应收(合同价×量) 勾稽差异（中性口径：低于=待核查，高于=待确认）
    o["gap_under"] = q(cur, f"select count(*), round(coalesce(sum(price_gap),0),2) {BASE} and price_gap < -0.01")[0]
    o["gap_over"] = q(cur, f"select count(*), round(coalesce(sum(price_gap),0),2) {BASE} and price_gap > 0.01")[0]
    # 实收低于应收 TOP（按差异金额）：按客户+项目聚合
    o["under_top"] = q(cur, f"""
      select customer_name, test_item, count(*) 条数, round(sum(price_gap),2) 差异金额
      {BASE} and price_gap < -0.01
      group by customer_name, test_item order by 差异金额 asc limit 15""")
    # 同一项目合同价不一致（同项目多价）：项目内合同价 min/max 差异大
    o["price_var"] = q(cur, f"""
      select test_item, count(distinct contract_price) 不同价数,
             min(contract_price) 最低, max(contract_price) 最高, round(coalesce(sum(actual_price),0),2) 销售额
      {BASE} and contract_price is not null
      group by test_item having count(distinct contract_price) >= 3
      order by 销售额 desc limit 15""")
    o["multi_cnt"] = q(cur, f"""
      select count(*) from (select test_item {BASE} and contract_price is not null
      group by test_item having count(distinct contract_price) >= 3) x""")[0][0]
    # 单笔大额明细（建议复核）
    o["outlier"] = q(cur, f"""
      select detail_id, customer_name, test_item, standard_price, contract_price, qty, actual_price, adjust_reason
      {BASE} and actual_price > {BIG_AMOUNT} order by actual_price desc limit 12""")
    # --- Excel 明细清单（比 stdout 更全）---
    o["xls_std_zero"] = q(cur, f"""
      select detail_id, customer_name, test_item, contract_price, qty, actual_price, ym
      {BASE} and (standard_price is null or standard_price=0)
      order by actual_price desc nulls last limit {TOP_N}""")
    o["xls_inverted"] = q(cur, f"""
      select detail_id, customer_name, test_item, standard_price, contract_price, qty, actual_price, ym
      {BASE} and standard_price>0 and contract_price>standard_price
      order by (contract_price-standard_price) desc limit {TOP_N}""")
    o["xls_gap"] = q(cur, f"""
      select detail_id, customer_name, test_item, contract_price, qty,
             round(coalesce(expected_price, contract_price*qty),2), actual_price,
             round(price_gap,2), adjust_reason, ym
      {BASE} and abs(price_gap) > 0.01
      order by abs(price_gap) desc limit {TOP_N}""")
    o["xls_multi"] = q(cur, f"""
      select test_item, count(distinct contract_price), min(contract_price), max(contract_price),
             count(*), round(coalesce(sum(actual_price),0),2)
      {BASE} and contract_price is not null
      group by test_item having count(distinct contract_price) >= 3
      order by 6 desc limit {TOP_N}""")
    return o


def _cell(v):
    return float(v) if isinstance(v, Decimal) else v


def _disp_width(v) -> int:
    s = "" if v is None else str(v)
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _add_sheet(wb, title: str, headers: list[str], rows) -> None:
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(title=title)
    ws.append(headers)
    bold = Font(bold=True)
    for c in ws[1]:
        c.font = bold
    for r in rows:
        ws.append([_cell(v) for v in r])
    for idx, header in enumerate(headers, 1):
        sample = [header] + [r[idx - 1] for r in rows[:80]]
        width = max(_disp_width(v) for v in sample) + 2
        ws.column_dimensions[get_column_letter(idx)].width = min(60, max(10, width))
    ws.freeze_panes = "A2"


def export_excel(o: dict) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    _add_sheet(wb, "标准价缺失",
               ["明细ID", "客户", "项目", "合同价", "数量", "实收金额", "月份"],
               o["xls_std_zero"])
    _add_sheet(wb, "价格倒挂",
               ["明细ID", "客户", "项目", "标准价", "合同价", "数量", "实收金额", "月份"],
               o["xls_inverted"])
    gap_rows = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7],
                 "实收低于应收，待核查" if (r[7] or 0) < 0 else "实收高于应收，待确认",
                 r[8], r[9]) for r in o["xls_gap"]]
    _add_sheet(wb, "实收与应收差异",
               ["明细ID", "客户", "项目", "合同价", "数量", "应收(合同价×数量)", "实收金额",
                "差异(实收−应收)", "核查方向", "调帐原因", "月份"],
               gap_rows)
    _add_sheet(wb, "同项目多价",
               ["项目", "不同合同价数", "最低合同价", "最高合同价", "条数", "销售额(元)"],
               o["xls_multi"])
    path = _output_dir() / EXCEL_NAME
    wb.save(path)
    return path


def render(o: dict, elapsed_s: float) -> str:
    tot = o["tot"]
    L = [f"# 价格稽核报告（系统内三价勾稽，共 {tot[0]:,} 条明细 / 销售额 ¥{tot[1]:,.0f}）\n",
         f"⏱ AI 用时 {elapsed_s:.1f} 秒（实测） · 同口径人工预计：{tot[0]:,} 条明细逐条三价勾稽人工不可行，通常只能抽样核查\n",
         "## 待核查总览（中性陈述，非定论）"]
    L.append(f"- **标准价缺失(=0/空)**：{o['std_zero'][0]:,} 条（涉及销售额 ¥{o['std_zero'][1]:,.0f}）—— 项目未配标准价，建议补齐价格配置")
    L.append(f"- **价格倒挂（合同价 > 标准价）**：{o['inverted'][0]:,} 条 —— 建议复核价格配置")
    L.append(f"- **0 元 / 负价明细**：{o['zero_neg'][0]:,} 条 —— 待确认业务口径（退费/赠送/冲账）")
    gu, go = o["gap_under"], o["gap_over"]
    L.append(f"- **实收低于应收（按合同价×数量）**：{gu[0]:,} 条，合计差异 ¥{abs(gu[1]):,.0f} —— 待核查（部分可能为已登记调账）")
    L.append(f"- **实收高于应收**：{go[0]:,} 条，合计差异 ¥{go[1]:,.0f} —— 待确认")

    L.append("\n## 实收低于应收 TOP15（客户 × 项目，按差异金额，待核查）")
    L.append("| 客户 | 项目 | 条数 | 差异金额(元) |\n|---|---|---:|---:|")
    for r in o["under_top"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]:,} | {abs(r[3]):,.0f} |")

    L.append("\n## 同项目多价 TOP15（同一项目存在多个合同价，建议统一定价口径）")
    L.append("| 项目 | 不同价数 | 最低 | 最高 | 销售额(元) |\n|---|---:|---:|---:|---:|")
    for r in o["price_var"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]:,.0f} |")

    L.append(f"\n## 单笔大额明细（实收 > {BIG_AMOUNT:,} 元，建议复核）")
    L.append("| 客户 | 项目 | 标准价 | 合同价 | 数量 | 实收 | 调帐原因 |\n|---|---|---:|---:|---:|---:|---|")
    for r in o["outlier"]:
        L.append(f"| {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]:,.0f} | {r[7] or '—'} |")

    L.append("\n> 口径说明：以上为系统内三价勾稽的**待核查项**，非直接定论；部分差异可能为已登记调账。")
    L.append("\n## 结论")
    L.append(f"**AI 已完成**：对 {tot[0]:,} 条明细完成标准价/合同价/实收三价全量勾稽，"
             f"覆盖标准价配置、价格倒挂、实收与应收差异、同项目多价四类核查点，"
             f"并已导出明细清单《{EXCEL_NAME}》。")
    L.append(f"**值得关注**：实收低于应收 {gu[0]:,} 条（合计差异 ¥{abs(gu[1]):,.0f}，其中部分可能为已登记调账）；"
             f"实收高于应收 {go[0]:,} 条（合计差异 ¥{go[1]:,.0f}）；"
             f"{o['multi_cnt']:,} 个项目存在 3 种及以上合同价。以上均为待核查项，不构成定论。")
    L.append("**建议下一步**：1) 将《价格稽核_待核查清单.xlsx》移交财务复核，优先核对差异金额较大的客户×项目组合；"
             "2) 请信息中心复核标准价缺失与价格倒挂对应的价格配置；"
             "3) 接入电子合同/项目册后，可升级为「对权威价」的自动稽核。")
    return "\n".join(L)


def main() -> None:
    parse_args()
    t0 = time.monotonic()
    con = psycopg2.connect(_dsn())
    try:
        con.set_session(readonly=True, autocommit=True)
        o = build(con.cursor())
    finally:
        con.close()
    xlsx = export_excel(o)
    elapsed = time.monotonic() - t0
    print(render(o, elapsed))
    print(f"\n产物文件：{xlsx}")
    paths = [str(xlsx)]
    try:
        paths.append(xlsx.resolve().relative_to(SKILL_DIR.resolve()).as_posix())
    except ValueError:
        pass
    print(f"VANGO_SKILL_RESULT_JSON: {json.dumps({'artifacts': paths}, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
