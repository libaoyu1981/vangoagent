"""毛利分析 + 客户分级（req3）——假设成本率（按收入分类，示意可调）算毛利，客户 ABC 分级 + 差异化策略。

⚠️ 成本为假设值（客户未提供成本数据）；全程标"示意"，同行对比只给方法不编数字。
运行：python -m app.projects.jianyan.margin
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.jianyan.load_clean import resolve_dsn

# 假设成本率（按收入分类，示意——试剂/人工/折旧综合，实际以客户成本数据为准）
COST_RATE = {
    "生化检验": 0.45, "临床常规检验": 0.40, "免疫检验": 0.42, "微生物检验": 0.50,
    "临床分子诊断": 0.60, "质谱检验": 0.55, "病理检验": 0.48,
    "自身免疫抗体检验": 0.45, "普检部": 0.40,
}
_CASE = "case income_category " + " ".join(f"when '{k}' then {v}" for k, v in COST_RATE.items()) + " else 0.45 end"
GP = f"actual_price * (1 - {_CASE})"   # 单条假设毛利
BASE = "from jianyan_detail where not is_test"


def q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def build(cur) -> dict:
    o: dict = {}
    o["overall"] = q(cur, f"select round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利 {BASE}")[0]
    o["by_income"] = q(cur, f"""
      select income_category, round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利,
             round(100.0*sum({GP})/nullif(sum(actual_price),0),1) 毛利率
      {BASE} and income_category is not null group by income_category order by 3 desc""")
    o["top_margin_items"] = q(cur, f"""
      select test_item, round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利,
             round(100.0*sum({GP})/nullif(sum(actual_price),0),1) 毛利率
      {BASE} group by test_item order by 3 desc limit 15""")
    # 客户 ABC 分级（按销售额帕累托：累计≤70%=A，≤90%=B，其余 C）
    o["abc"] = q(cur, f"""
      with c as (select customer_name, sum(actual_price) sales, sum({GP}) gp {BASE} group by customer_name),
           r as (select *, sum(sales) over(order by sales desc) cum, sum(sales) over() tot from c),
           g as (select *, case when cum/tot<=0.7 then 'A' when cum/tot<=0.9 then 'B' else 'C' end tier from r)
      select tier, count(*) 客户数, round(sum(sales),0) 销售额, round(sum(gp),0) 假设毛利,
             round(100.0*sum(sales)/max(tot),1) 销售占比
      from g group by tier order by tier""")
    return o


STRATEGY = {
    "A": "核心客户（贡献前 70%）：专属客户经理 + 优先服务 + 稳价保量，重点防流失（依赖度高）",
    "B": "腰部客户（70–90%）：标准化服务 + 交叉销售高毛利项目，向 A 培育",
    "C": "长尾客户（后 10%）：自助化/批量化降本，评估低效客户，控投入产出",
}


def render(o: dict) -> str:
    ov = o["overall"]
    rate = round(100 * ov[1] / ov[0], 1) if ov[0] else 0
    L = [f"# 毛利分析 + 客户分级（假设成本 · 示意）\n",
         f"**总览**：销售额 ¥{ov[0]:,.0f} · 假设毛利 ¥{ov[1]:,.0f} · 综合毛利率 **{rate}%**",
         "> 成本为按收入分类的假设值（客户未给成本数据）；数字为示意，接入真实成本后即准。\n",
         "## 各收入分类毛利（假设）"]
    L.append("| 收入分类 | 销售额 | 假设毛利 | 毛利率 |\n|---|---:|---:|---:|")
    for r in o["by_income"]:
        L.append(f"| {r[0]} | {r[1]:,.0f} | {r[2]:,.0f} | {r[3]}% |")
    L.append("\n## 高毛利项目 TOP15（假设毛利额）")
    L.append("| 项目 | 销售额 | 假设毛利 | 毛利率 |\n|---|---:|---:|---:|")
    for r in o["top_margin_items"]:
        L.append(f"| {r[0]} | {r[1]:,.0f} | {r[2]:,.0f} | {r[3]}% |")
    L.append("\n## 客户 ABC 分级（帕累托）+ 差异化策略")
    L.append("| 级别 | 客户数 | 销售额 | 假设毛利 | 销售占比 | 策略 |\n|---|---:|---:|---:|---:|---|")
    for r in o["abc"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]:,.0f} | {r[3]:,.0f} | {r[4]}% | {STRATEGY.get(r[0],'')} |")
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
