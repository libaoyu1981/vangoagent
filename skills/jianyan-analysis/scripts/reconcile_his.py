"""真实 HIS 样本对账（reconcile_his）——门诊/住院单(HIS 侧) vs 佰美检验明细(佰美侧)。

取代原 reconcile.py 的"确定性模拟 HIS"：现用客户补发的真实门诊/住院收费单
（已脱敏入库 jianyan_his_charge，样本规模运行时实测）做**项目级方法验证**。

方法已在真实样本上验证、路径清晰；全量推广需要三项数据支撑（诚实标注）：
  · 医院标识列：当前 HIS 单据无医院名列，样本仅覆盖单家医院；
  · 全量 HIS 收费数据：当前为客户补发的小样本单据；
  · 患者级连接键：两侧患者已脱敏、无单号/条码映射 → 暂只能项目级，行级/患者级待连接键到位。
另：HIS 单价≈零售挂牌、佰美实收≈批发 → 金额不可直接相减。
能做：项目匹配 + 重叠率实测 + 「HIS 有、佰美系统查无」清单 + 全量对账方法路径。
norm_name 与 catalog_ingest / ingest_his 完全一致。自包含：DSN 从环境变量 JIANYAN_DSN 读。
"""
from __future__ import annotations

import argparse
import re
import time
from collections import defaultdict

import psycopg2
from _jianyan_runtime import dsn as _runtime_dsn

_PAREN = re.compile(r"^\s*(（[^）]*）|\([^)]*\))")
_SEQ = re.compile(r"^\s*\d+[.、]\s*")
_LEAD_DIGIT = re.compile(r"^\s*0*\d{1,3}(?=[一-鿿])")
_TIMEPT = re.compile(r"^\s*\d+(?:\.\d+)?h", re.I)


def parse_args() -> None:
    """The available HIS sample has no reliable month/customer scope columns."""
    argparse.ArgumentParser(description="真实 HIS 样本项目级对账（不接受月份或客户过滤参数）").parse_args()


def norm_name(s) -> str:
    s = ("" if s is None else str(s)).strip()
    prev = None
    while s and s != prev:
        prev = s
        s = _PAREN.sub("", s)
        s = _SEQ.sub("", s)
        s = _TIMEPT.sub("", s)
        s = _LEAD_DIGIT.sub("", s)
    s = re.sub(r"\s+", "", s)
    return s.strip().lower()


def _dsn() -> str:
    return _runtime_dsn()


def _q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def build(con) -> dict:
    cur = con.cursor()
    # 佰美侧：distinct test_item 归一集合（对账对象=佰美系统里做过的项目）
    cur.execute("select distinct test_item from jianyan_detail where not is_test and test_item is not null")
    bm = {norm_name(r[0]) for r in cur.fetchall() if str(r[0]).strip()}
    # HIS 样本快照（样本规模动态实测，不写死）
    snap = _q(cur, """select source, count(*) 记录, count(distinct item_name_norm) 项目数,
              count(distinct visit_no) 就诊数, round(coalesce(sum(amount),0)) 金额
              from jianyan_his_charge group by source order by source""")
    # HIS 项目级（source × 归一项目）
    rows = _q(cur, """select source, item_name_norm, max(item_name) nm, count(*) c,
              round(coalesce(sum(qty),0)) qty, round(coalesce(sum(amount),0)) amt
              from jianyan_his_charge group by source, item_name_norm""")
    per_src = defaultdict(lambda: {"items": 0, "matched": 0, "amt": 0.0, "amt_matched": 0.0})
    unmatched = []
    for source, norm, name, c, qty, amt in rows:
        d = per_src[source]
        d["items"] += 1
        d["amt"] += float(amt or 0)
        if norm in bm:
            d["matched"] += 1
            d["amt_matched"] += float(amt or 0)
        else:
            unmatched.append((source, name, int(c), float(amt or 0)))
    return {
        "snap": snap,
        "per_src": {k: dict(v) for k, v in per_src.items()},
        "unmatched_top": sorted(unmatched, key=lambda x: -x[3])[:15],
        "unmatched_cnt": len(unmatched),
        "unmatched_amt": sum(x[3] for x in unmatched),
        "bm_items": len(bm),
    }


def render(o: dict, elapsed: float) -> str:
    total_rows = sum(int(r[1]) for r in o["snap"])
    sample_desc = "、".join(f"{r[0]} {int(r[1]):,} 行" for r in o["snap"])
    L = ["# 真实 HIS 样本对账（门诊/住院单 vs 佰美检验明细）\n",
         f"⏱ AI 用时 {elapsed:.1f} 秒（实测） · 同口径人工对账预计约数小时/家医院\n",
         f"> 基于客户补发的真实收费单样本（{sample_desc}，共 {total_rows:,} 行，PII 已剔除）做"
         "**项目级方法验证**：匹配项目、实测重叠率、列出「HIS 有、佰美系统查无」清单。"
         "口径提示：HIS 单价≈零售挂牌、佰美实收≈批发，金额不可直接相减；"
         "全量/患者级对账所需的数据支撑见 §四。\n",
         "## 一、HIS 样本快照（PII 已剔除）",
         "| 来源 | 记录 | 项目数 | 就诊数 | 金额(元) |\n|---|---:|---:|---:|---:|"]
    for r in o["snap"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,} | {r[3]:,} | {r[4]:,.0f} |")
    L.append("\n## 二、项目重叠率（HIS 项目 → 佰美系统，实测）")
    L.append("> 替代此前假设口径；佰美侧共 "
             f"{o['bm_items']:,} 个归一项目。")
    L.append("| 来源 | HIS项目数 | 命中佰美 | 项目口径 | 金额口径 |\n|---|---:|---:|---:|---:|")
    for src, d in o["per_src"].items():
        it, m, amt, amtm = d["items"], d["matched"], d["amt"], d["amt_matched"]
        L.append(f"| {src} | {it:,} | {m:,} | {round(100*m/it,1) if it else 0}% | "
                 f"{round(100*amtm/amt,1) if amt else 0}% |")
    L.append("\n## 三、HIS 有、佰美系统查无 TOP15（可能为外院送检 / 未对接 / 命名差异，建议业务侧确认）")
    L.append("| 来源 | 项目 | 记录 | 金额(元) |\n|---|---|---:|---:|")
    for r in o["unmatched_top"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]:,} | {r[3]:,.0f} |")
    L.append("\n## 四、全量推广需要的三项数据支撑（项目级方法已验证、路径清晰）")
    L.append("- **医院标识列**：HIS 单据带医院名/编码后，可逐医院输出「量」「金额」核对表；")
    L.append("- **全量 HIS 收费数据**：覆盖全部就诊记录后，逐项目核对量价，区分三类差异——"
             "HIS 有佰美无（疑外院送检/未对接）、佰美有 HIS 无（疑自费/口径差异）、量价待核对；")
    L.append("- **患者级连接键**：HIS↔佰美 的就诊号或样本条码映射到位后，可下钻到单据/患者级逐行核对。")
    L.append("\n## 五、结论")
    L.append(f"- **AI 已完成**：解析真实门诊/住院收费单 {total_rows:,} 行，"
             f"与佰美系统 {o['bm_items']:,} 个归一项目完成项目级匹配，"
             "实测项目/金额两个口径的重叠率，并生成「HIS 有、佰美系统查无」清单。")
    L.append(f"- **值得关注**：{o['unmatched_cnt']:,} 个 HIS 项目（金额合计约 {o['unmatched_amt']:,.0f} 元）"
             "在佰美系统查无对应，可能为外院送检、未对接或命名差异，建议业务侧逐项确认；"
             "本样本仅覆盖单家医院，重叠率与清单仅在样本内成立。")
    L.append("- **建议下一步**：对账方法已在真实样本上验证——补齐医院标识列、接入全量 HIS 收费数据、"
             "建立患者级连接键三项数据支撑后，AI 即可自动输出逐医院、逐项目的量价核对表。")
    return "\n".join(L)


def main() -> None:
    parse_args()
    t0 = time.monotonic()
    con = psycopg2.connect(_dsn())
    try:
        con.set_session(readonly=True, autocommit=True)
        o = build(con)
    finally:
        con.close()
    print(render(o, time.monotonic() - t0))


if __name__ == "__main__":
    main()
