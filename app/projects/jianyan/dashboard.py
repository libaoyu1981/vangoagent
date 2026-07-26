"""检验经营看板（req2）——基于清洗后的 jianyan 库，出趋势/客户贡献/项目/收入分类。

确定性 SQL 聚合，不靠模型。剔除测试数据（is_test）。销量=数量(qty)，销售额=实际应收付(actual_price)。
运行：python -m app.projects.jianyan.dashboard
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.jianyan.load_clean import resolve_dsn

BASE = "from jianyan_detail where not is_test"


def q(cur, sql: str) -> list[tuple]:
    cur.execute(sql)
    return cur.fetchall()


def build(cur) -> dict:
    out: dict = {}
    # KPI 概览
    out["kpi"] = q(cur, f"""
      select count(*) 明细数, round(coalesce(sum(qty),0)) 检验量,
             round(coalesce(sum(actual_price),0),2) 销售额,
             count(distinct customer_name) 客户数, count(distinct test_item) 项目数,
             min(apply_time)::date 起, max(apply_time)::date 止
      {BASE}""")[0]
    # 月趋势
    out["month_trend"] = q(cur, f"""
      select ym, round(coalesce(sum(qty),0)) 检验量, round(coalesce(sum(actual_price),0),2) 销售额
      {BASE} and ym is not null group by ym order by ym""")
    # 客户贡献 TOP15 + 集中度
    out["top_customers"] = q(cur, f"""
      select customer_name, round(coalesce(sum(actual_price),0),2) 销售额,
             round(coalesce(sum(qty),0)) 检验量
      {BASE} group by customer_name order by 2 desc limit 15""")
    out["concentration"] = q(cur, f"""
      with c as (select customer_name, sum(actual_price) s {BASE} group by customer_name),
           t as (select sum(s) tot from c)
      select
        round(100.0*(select sum(s) from (select s from c order by s desc limit 5) x)/nullif((select tot from t),0),1) top5_占比,
        round(100.0*(select sum(s) from (select s from c order by s desc limit 10) y)/nullif((select tot from t),0),1) top10_占比
      """)[0]
    # 检验项目 TOP15（按销售额）
    out["top_items"] = q(cur, f"""
      select test_item, round(coalesce(sum(actual_price),0),2) 销售额, round(coalesce(sum(qty),0)) 检验量
      {BASE} group by test_item order by 2 desc limit 15""")
    # 收入分类占比
    out["income"] = q(cur, f"""
      select coalesce(nullif(income_category,''),'(未分类)') 收入分类,
             round(coalesce(sum(actual_price),0),2) 销售额, count(*) 明细数
      {BASE} group by 1 order by 2 desc""")
    # 域内/域外、患者类别
    out["area"] = q(cur, f"""
      select coalesce(nullif(customer_category,''),'(未知)') 类别,
             round(coalesce(sum(actual_price),0),2) 销售额, count(distinct customer_name) 客户数
      {BASE} group by 1 order by 2 desc""")
    out["patient_cat"] = q(cur, f"""
      select coalesce(nullif(patient_category,''),'(未知)') 患者类别, count(*) 明细数,
             round(coalesce(sum(actual_price),0),2) 销售额
      {BASE} group by 1 order by 2 desc""")
    return out


def render(d: dict) -> str:
    k = d["kpi"]
    L = [f"# 检验经营看板（{k[5]} ~ {k[6]}）\n",
         f"**概览**：明细 {k[0]:,} 条 · 检验量 {k[1]:,} · 销售额 ¥{k[2]:,.0f} · 客户 {k[3]} 家 · 项目 {k[4]} 种\n"]
    c = d["concentration"]
    L.append(f"**核心客户依赖度**：TOP5 占 {c[0]}% · TOP10 占 {c[1]}%（集中度越高，大客户流失风险越大）\n")

    L.append("## 月度趋势（检验量 / 销售额）")
    L.append("| 月份 | 检验量 | 销售额(元) |\n|---|---:|---:|")
    for r in d["month_trend"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,.0f} |")

    L.append("\n## 客户贡献 TOP15")
    L.append("| 客户(医院) | 销售额(元) | 检验量 |\n|---|---:|---:|")
    for r in d["top_customers"]:
        L.append(f"| {r[0]} | {r[1]:,.0f} | {r[2]:,} |")

    L.append("\n## 检验项目 TOP15（按销售额）")
    L.append("| 项目 | 销售额(元) | 检验量 |\n|---|---:|---:|")
    for r in d["top_items"]:
        L.append(f"| {r[0]} | {r[1]:,.0f} | {r[2]:,} |")

    L.append("\n## 收入分类 / 域内外 / 患者类别")
    L.append("**收入分类**：" + " · ".join(f"{r[0]} ¥{r[1]:,.0f}" for r in d["income"]))
    L.append("\n**域内外**：" + " · ".join(f"{r[0]} ¥{r[1]:,.0f}({r[2]}家)" for r in d["area"]))
    L.append("\n**患者类别**：" + " · ".join(f"{r[0]} {r[1]:,}条" for r in d["patient_cat"]))
    return "\n".join(L)


def main() -> None:
    dsn = resolve_dsn(load_config())
    con = psycopg2.connect(dsn)
    try:
        con.set_session(readonly=True, autocommit=True)
        d = build(con.cursor())
    finally:
        con.close()
    print(render(d))


if __name__ == "__main__":
    main()
