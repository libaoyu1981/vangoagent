"""业务对账（req1）——自研系统 vs 卫生院 HIS 检测量比对，以 HIS 为准调整账单 + 差异归因。

⚠️ 客户未提供 HIS 数据 → 本脚本按客户维度**确定性模拟**一份 HIS 检测量（每客户一个稳定偏差因子，
   模拟"各卫生院 HIS 与自研系统系统性小差异"），演示对账能力。接入真实 HIS 后替换模拟即可。
口径：以 HIS 为准；调整量 = HIS − 自研；金额影响 = 调整量 × 客户均价。剔测试数据。
运行：python -m app.projects.jianyan.reconcile
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.jianyan.load_clean import resolve_dsn

BASE = "from jianyan_detail where not is_test"


def _his_factor(name: str) -> float:
    """确定性模拟：每客户一个稳定因子 [0.95,1.05)，模拟 HIS 与自研的系统性小差异。"""
    h = sum(ord(c) for c in (name or "")) % 100
    return round(0.95 + h / 1000, 4)


def build(cur) -> dict:
    cur.execute(f"""
      select customer_name, round(coalesce(sum(qty),0)) sys_qty,
             round(coalesce(sum(actual_price),0),2) sales,
             round(coalesce(sum(actual_price),0)/nullif(sum(qty),0),2) avg_price
      {BASE} and customer_name is not null group by customer_name""")
    rows = cur.fetchall()
    recs = []
    for name, sys_qty, sales, avg in rows:
        sys_qty = int(sys_qty or 0)
        his_qty = int(round(sys_qty * _his_factor(name)))
        adj = his_qty - sys_qty                  # 以 HIS 为准的调整量
        amt = round(adj * float(avg or 0), 2)    # 金额影响
        recs.append((name, sys_qty, his_qty, adj, amt, float(sales or 0)))
    return {"recs": recs}


def render(o: dict) -> str:
    recs = o["recs"]
    n_diff = sum(1 for r in recs if r[3] != 0)
    sys_tot = sum(r[1] for r in recs)
    his_tot = sum(r[2] for r in recs)
    net_amt = sum(r[4] for r in recs)
    abs_amt = sum(abs(r[4]) for r in recs)
    under = [r for r in recs if r[3] < 0]   # 自研多计（HIS<自研）
    over = [r for r in recs if r[3] > 0]    # 自研少计（HIS>自研）
    top = sorted(recs, key=lambda r: abs(r[4]), reverse=True)[:15]

    L = [f"# 业务对账报告（自研系统 vs 卫生院 HIS · 检测量一致性）\n",
         "> ⚠️ HIS 数据为**模拟**（客户未提供）；下方演示对账+差异归因流程，接入真实 HIS 即为实账。\n",
         "## 对账总览",
         f"- 客户 {len(recs)} 家，**{n_diff} 家检测量不一致**",
         f"- 自研合计 {sys_tot:,} 次 · HIS 合计 {his_tot:,} 次 · 差异 {his_tot-sys_tot:+,} 次",
         f"- 以 HIS 为准，**净金额调整 ¥{net_amt:,.0f}**（绝对影响 ¥{abs_amt:,.0f}）",
         f"- 自研多计（应调减）{len(under)} 家 · 自研少计（应调增）{len(over)} 家\n",
         "## 差异 TOP15（按金额影响）",
         "| 客户 | 自研检测量 | HIS检测量 | 差异 | 金额影响(元) |",
         "|---|---:|---:|---:|---:|"]
    for r in top:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,} | {r[3]:+,} | {r[4]:+,.0f} |")
    L.append("\n## 差异归因（示例逻辑）")
    L.append("- **系统性多计**（自研 > HIS）：疑重复录入/补样重记/未冲账 → 建议按 HIS 调减、核查录入流程")
    L.append("- **系统性少计**（自研 < HIS）：疑漏录/HIS 有自研无 → 建议补录、核查数据同步")
    L.append("- 差异集中在少数客户 → 优先核查其对接口径与录入规范（呼应「数据质量黑洞」）")
    L.append("\n> 说明：真实对账需 HIS 明细到 客户×项目×日 粒度，可逐条列出「HIS 有/自研无、自研有/HIS 无、量不符」三类差异。")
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
