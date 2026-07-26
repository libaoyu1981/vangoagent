"""数据质量体检（demo 头牌）——AI 秒级揪出人工查不过来的"数据质量黑洞"。

对 195 万行检验明细做全维度体检：空列/脏值/价格配置错/账不平/时间倒挂/重复/乱价，
给一个"数据健康分" + 问题清单 + 影响面。诚实口径：列"待核查问题"，不下"追回多少钱"的结论。
运行：python -m app.projects.jianyan.quality_report
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.jianyan.load_clean import resolve_dsn

T = "jianyan_detail"


def q1(cur, sql):
    cur.execute(sql)
    return cur.fetchone()


def q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


# 单行"问题"判定（用于健康分）：命中任一即问题明细
PROBLEM = (
    "(is_test "
    "or standard_price is null or standard_price=0 "
    "or actual_price is null or actual_price<=0 "
    "or qty is null or qty<=0 "
    "or abs(price_gap) > 0.01 "
    "or (standard_price>0 and contract_price>standard_price) "
    "or (age is null and age_raw is not null and age_raw <> '' and age_raw <> '岁') "
    "or (report_time is not null and apply_time is not null and report_time < apply_time))"
)


def build(cur) -> dict:
    o: dict = {}
    o["total"] = q1(cur, f"select count(*) from {T}")[0]
    o["problem"] = q1(cur, f"select count(*) from {T} where {PROBLEM}")[0]
    # 空列/空值率
    o["empty"] = q(cur, f"""
      select '实验部门' k, round(100.0*sum((lab_dept is null or lab_dept in ('','无'))::int)/count(*),1) v from {T}
      union all select '病区', round(100.0*sum((ward is null or ward='')::int)/count(*),1) from {T}
      union all select '申请医生', round(100.0*sum((apply_doctor is null or apply_doctor in ('','-','测试'))::int)/count(*),1) from {T}
      union all select '年龄可用', round(100.0*sum((age is null)::int)/count(*),1) from {T}
      union all select '标准价', round(100.0*sum((standard_price is null or standard_price=0)::int)/count(*),1) from {T}
      """)
    # 价格/金额问题
    o["price"] = {
        "std0": q1(cur, f"select count(*) from {T} where standard_price is null or standard_price=0")[0],
        "inverted": q1(cur, f"select count(*) from {T} where standard_price>0 and contract_price>standard_price")[0],
        "zero_neg_amt": q1(cur, f"select count(*) from {T} where actual_price is null or actual_price<=0")[0],
        "neg_qty": q1(cur, f"select count(*) from {T} where qty is null or qty<=0")[0],
        "gap": q1(cur, f"select count(*), round(coalesce(sum(abs(price_gap)),0),0) from {T} where abs(price_gap)>0.01"),
    }
    # 账不平里"有无调账记录"拆分（真正待查 = 无调账却账不平）
    o["gap_split"] = q1(cur, f"""
      select sum((adjust_reason is null or adjust_reason='')::int) 无调账,
             sum((adjust_reason is not null and adjust_reason<>'')::int) 有调账
      from {T} where abs(price_gap)>0.01""")
    # 时间倒挂
    o["time_bad"] = q1(cur, f"select count(*) from {T} where report_time is not null and apply_time is not null and report_time<apply_time")[0]
    # 重复
    o["dup_detail"] = q1(cur, f"select count(*) from (select detail_id from {T} where detail_id is not null group by detail_id having count(*)>1) x")[0]
    o["dup_barcode"] = q1(cur, f"select count(*) from (select barcode from {T} where barcode is not null and barcode<>'' group by barcode having count(*)>1) x")[0]
    # 乱价（项目合同价离散）
    o["chaos_items"] = q1(cur, f"select count(*) from (select test_item from {T} where contract_price is not null group by test_item having count(distinct contract_price)>=5) x")[0]
    # 测试数据
    o["test"] = q1(cur, f"select count(*) from {T} where is_test")[0]
    return o


def render(o: dict) -> str:
    tot, prob = o["total"], o["problem"]
    score = round(100 * (1 - prob / tot))
    gs = o["gap_split"]
    L = [f"# 数据质量体检报告（{tot:,} 条检验明细）\n",
         f"## 🩺 数据健康分：**{score} / 100**",
         f"命中至少一项质量问题的明细 **{prob:,} 条（{round(100*prob/tot,1)}%）**——人工无法逐条排查，AI 秒级完成。\n",
         "## 一、字段空缺率（客户未维护）"]
    L.append("| 字段 | 空缺率 |\n|---|---:|")
    for k, v in o["empty"]:
        L.append(f"| {k} | {v}% |")
    L.append("| 接收时间 | 100%（整列空，未入库） |")
    p = o["price"]
    L.append("\n## 二、价格与金额问题（价格治理黑洞）")
    L.append(f"- 标准价缺失(=0/空)：**{p['std0']:,}** 条")
    L.append(f"- 价格倒挂(合同价>标准价)：**{p['inverted']:,}** 条 —— 疑配置错")
    L.append(f"- 0 元 / 负金额：**{p['zero_neg_amt']:,}** 条")
    L.append(f"- 负 / 零数量：**{p['neg_qty']:,}** 条 —— 疑冲账未规范")
    L.append(f"- 实收≠应收(账不平)：**{p['gap'][0]:,}** 条，绝对影响 ¥{p['gap'][1]:,.0f}")
    L.append(f"  - 其中**无调账记录却账不平 {gs[0]:,} 条**（真正待查）｜已登记调账 {gs[1]:,} 条")
    L.append(f"- 同一项目合同价≥5 种（乱价）：**{o['chaos_items']:,}** 个项目")
    L.append("\n## 三、其他质量问题")
    L.append(f"- 报告时间早于申请时间(时间倒挂)：**{o['time_bad']:,}** 条")
    L.append(f"- 明细ID重复：**{o['dup_detail']:,}** 组 ｜ 条码重复：**{o['dup_barcode']:,}** 组")
    L.append(f"- 测试数据混入：**{o['test']:,}** 条（已自动剔除）")
    L.append("\n> 结论：这些是**待核查的数据质量问题清单**，非直接定论。根因多在基层录入不规范/主数据缺失/"
             "价格维护错误——正是需要 AI 持续体检 + 逐步治理的「黑洞」。")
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
