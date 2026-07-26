"""价格稽核（req4·系统内）——标准价/合同价/实收 三价偏离 + 异常揪查。

只用现有数据先做"系统内"稽核（电子合同/项目册待客户补后可做"对权威价"版）。
口径：标准价 standard_price=项目挂牌价；合同价 contract_price=客户协议价（通常≤标准价）；
      应收 expected=合同价×数量；price_gap=实收 actual_price − 应收。剔测试数据。
运行：python -m app.projects.jianyan.price_audit
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.jianyan.load_clean import resolve_dsn

BASE = "from jianyan_detail where not is_test"


def q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def build(cur) -> dict:
    o: dict = {}
    o["std_zero"] = q(cur, f"select count(*), round(coalesce(sum(actual_price),0),2) {BASE} and (standard_price is null or standard_price=0)")[0]
    o["inverted"] = q(cur, f"select count(*) {BASE} and standard_price>0 and contract_price>standard_price")[0]
    o["zero_neg"] = q(cur, f"select count(*) {BASE} and (actual_price is null or actual_price<=0)")[0]
    # 实收 vs 应收(合同价×量) 勾稽不符
    o["gap_under"] = q(cur, f"select count(*), round(coalesce(sum(price_gap),0),2) {BASE} and price_gap < -0.01")[0]  # 少收
    o["gap_over"] = q(cur, f"select count(*), round(coalesce(sum(price_gap),0),2) {BASE} and price_gap > 0.01")[0]   # 多收
    # 少收 TOP（金额影响）：按客户+项目聚合负缺口
    o["under_top"] = q(cur, f"""
      select customer_name, test_item, count(*) 条数, round(sum(price_gap),2) 缺口金额
      {BASE} and price_gap < -0.01
      group by customer_name, test_item order by 缺口金额 asc limit 15""")
    # 同一项目合同价不一致（乱价）：项目内合同价 min/max 差异大
    o["price_var"] = q(cur, f"""
      select test_item, count(distinct contract_price) 不同价数,
             min(contract_price) 最低, max(contract_price) 最高, round(coalesce(sum(actual_price),0),2) 销售额
      {BASE} and contract_price is not null
      group by test_item having count(distinct contract_price) >= 3
      order by 销售额 desc limit 15""")
    # 离群大额（疑调账/错单）
    o["outlier"] = q(cur, f"""
      select detail_id, customer_name, test_item, standard_price, contract_price, qty, actual_price, adjust_reason
      {BASE} and actual_price > 5000 order by actual_price desc limit 12""")
    o["tot"] = q(cur, f"select count(*), round(coalesce(sum(actual_price),0),2) {BASE}")[0]
    return o


def render(o: dict) -> str:
    tot = o["tot"]
    L = [f"# 价格稽核报告（系统内三价，共 {tot[0]:,} 条明细 / 销售额 ¥{tot[1]:,.0f}）\n",
         "## 异常总览（待人工核查，非直接结论）"]
    L.append(f"- **标准价缺失(=0/空)**：{o['std_zero'][0]:,} 条（涉及销售额 ¥{o['std_zero'][1]:,.0f}）—— 项目未配标准价")
    L.append(f"- **价格倒挂（合同价 > 标准价）**：{o['inverted'][0]:,} 条 —— 不合常理，疑配置错")
    L.append(f"- **0 元 / 负价明细**：{o['zero_neg'][0]:,} 条")
    gu, go = o["gap_under"], o["gap_over"]
    L.append(f"- **实收 < 应收(按合同价×量)**：{gu[0]:,} 条，合计缺口 **¥{abs(gu[1]):,.0f}**（疑少收/未记调账）")
    L.append(f"- **实收 > 应收**：{go[0]:,} 条，合计 ¥{go[1]:,.0f}（疑多收/加收）")

    L.append("\n## 疑似少收 TOP15（客户 × 项目，按缺口金额）")
    L.append("| 客户 | 项目 | 条数 | 缺口金额(元) |\n|---|---|---:|---:|")
    for r in o["under_top"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]:,} | {r[3]:,.0f} |")

    L.append("\n## 同一项目合同价不一致（乱价 TOP15）")
    L.append("| 项目 | 不同价数 | 最低 | 最高 | 销售额(元) |\n|---|---:|---:|---:|---:|")
    for r in o["price_var"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]:,.0f} |")

    L.append("\n## 离群大额明细（疑调账/错单）")
    L.append("| 客户 | 项目 | 标准价 | 合同价 | 数量 | 实收 | 调帐原因 |\n|---|---|---:|---:|---:|---:|---|")
    for r in o["outlier"]:
        L.append(f"| {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]:,.0f} | {r[7] or '—'} |")
    L.append("\n> 口径说明：以上为系统内三价勾稽的**待核查异常**，非直接定论；部分缺口可能是已登记调账。"
             "接入电子合同/项目册后，可升级为「对权威价」的偏离修正。")
    return "\n".join(L)


def main() -> None:
    con = psycopg2.connect(resolve_dsn(load_config()))
    try:
        con.set_session(readonly=True, autocommit=True)
        o = build(con.cursor())
    finally:
        con.close()
    print(render(o))


if __name__ == "__main__":
    main()
