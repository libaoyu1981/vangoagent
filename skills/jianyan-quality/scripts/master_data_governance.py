"""主数据治理（master_data_governance）——用 LIS 项目主数据帮客户盘清财务侧命名与空缺。

catalog_ingest 已把 LIS《项目对应专业组》落成 `jianyan_item_master`（项目→归一名→实验分组，条数运行时实测）。
本脚本用它为财务侧 `jianyan_detail` 生成可执行的治理建议：
  · 主数据覆盖（财务项目 → LIS 主数据的归一命中率）
  · **实验部门回填**：财务侧 lab_dept(实验部门) 大面积空缺（空缺率运行时实测）→ 用主数据的专业组
    给这些空行生成回填建议（AI 补主数据的硬核价值）
  · 命名收敛：去脏前缀后多少写法收敛为同一项目（命名统一的依据）
  · 未入册项目：不在 LIS 主数据、建议补录
  · 同步产出 Excel 建议清单：「主数据治理_建议清单.xlsx」（可回填/命名收敛/未入册 三个 sheet）

回填/收敛均为**建议**，待人工确认；归一匹配非 1:1、可能误配。
norm_name 与 catalog_ingest 完全一致。自包含：DSN 从环境变量 JIANYAN_DSN 读。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from collections import defaultdict
from io import StringIO
from pathlib import Path

import psycopg2
from _jianyan_runtime import OUTPUT_DIR as _RUNTIME_OUT
from _jianyan_runtime import SKILL_DIR as _SKILL_DIR
from _jianyan_runtime import dsn as _runtime_dsn
from _jianyan_runtime import ensure_package

# Excel 明细清单每个 sheet 最多导出的组/行规模（比 stdout 的 TOP 更全）
EXCEL_TOP_N = 500


def _dsn() -> str:
    return _runtime_dsn()


def parse_args() -> None:
    """This entrypoint is intentionally full-volume; reject accidental scope flags."""
    argparse.ArgumentParser(description="主数据全量治理（不接受月份或客户过滤参数）").parse_args()


def _excel_dir() -> Path:
    """输出目录约定：优先运行时注入的输出目录（OPENCLAW/ARKCLAW_OUTPUT_DIR），兜底 skill 目录下 out/。"""
    if os.environ.get("OPENCLAW_OUTPUT_DIR") or os.environ.get("ARKCLAW_OUTPUT_DIR") or _RUNTIME_OUT.is_dir():
        try:
            _RUNTIME_OUT.mkdir(parents=True, exist_ok=True)
            return _RUNTIME_OUT
        except OSError:
            pass
    fallback = _SKILL_DIR / "out"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


# --- 名称归一（与 catalog_ingest.norm_name 完全一致）---
_PAREN = re.compile(r"^\s*(（[^）]*）|\([^)]*\))")
_SEQ = re.compile(r"^\s*\d+[.、]\s*")
_LEAD_DIGIT = re.compile(r"^\s*0*\d{1,3}(?=[一-鿿])")
_TIMEPT = re.compile(r"^\s*\d+(?:\.\d+)?h", re.I)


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


def _q1(cur, sql):
    cur.execute(sql)
    return cur.fetchone()


def _q(cur, sql):
    cur.execute(sql)
    return cur.fetchall()


def build(con) -> dict:
    cur = con.cursor()
    # 0) LIS 主数据规模（动态实测，不写死）
    master_total = _q1(cur, "select count(*) from jianyan_item_master")[0]
    # 1) LIS 主数据：归一名 → 专业组
    cur.execute("select item_name_norm, prof_group from jianyan_item_master where item_name_norm <> ''")
    master, master_norms = {}, set()
    for norm, grp in cur.fetchall():
        master_norms.add(norm)
        if norm not in master and grp and str(grp).strip():
            master[norm] = str(grp).strip()
    # 2) 财务侧 per test_item（含条数，供命名收敛/未入册用）
    cur.execute("select test_item, count(*) from jianyan_detail where not is_test and test_item is not null group by test_item")
    rows, norm_groups, in_master = [], defaultdict(list), 0
    for it, cnt in cur.fetchall():
        it = str(it)
        if not it.strip():
            continue
        nm = norm_name(it)
        inm = nm in master_norms
        if inm:
            in_master += 1
        rows.append((it, master.get(nm), inm))
        norm_groups[nm].append((it, int(cnt)))
    n_items = len(rows)
    o: dict = {"master_total": master_total, "n_items": n_items, "in_master": in_master,
               "wild": n_items - in_master, "distinct_norm": len(norm_groups)}
    # 3) 临时表：test_item → 建议专业组 + 是否在册
    cur.execute("create temp table _im(test_item text primary key, master_group text, in_master boolean)")

    def esc(v):
        return str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ").replace("\r", " ")

    buf = StringIO()
    for it, grp, inm in rows:
        buf.write(f"{esc(it)}\t{'' if not grp else esc(grp)}\t{'t' if inm else 'f'}\n")
    buf.seek(0)
    cur.copy_expert("copy _im from stdin with (format text, null '')", buf)

    o["sales_cov"] = _q1(cur, "select round(100.0*sum(case when a.in_master then d.actual_price else 0 end)"
                              "/nullif(sum(d.actual_price),0),1) from jianyan_detail d "
                              "join _im a on d.test_item=a.test_item where not d.is_test")[0]
    # 实验部门(lab_dept) 空 + 可回填
    LE = "(d.lab_dept is null or d.lab_dept in ('','无'))"
    o["lab"] = _q1(cur, f"""select count(*) tot,
      sum(case when {LE} then 1 else 0 end) empty_cnt,
      sum(case when {LE} and a.master_group is not null and a.master_group<>'' then 1 else 0 end) fillable
      from jianyan_detail d join _im a on d.test_item=a.test_item where not d.is_test""")
    o["fill_grp"] = _q(cur, f"""select a.master_group, count(*) cnt
      from jianyan_detail d join _im a on d.test_item=a.test_item
      where not d.is_test and {LE} and a.master_group is not null and a.master_group<>''
      group by a.master_group order by cnt desc limit 12""")
    # Excel 明细：可回填清单（项目 × 建议专业组 × 可回填行数）
    o["fill_items"] = _q(cur, f"""select d.test_item, a.master_group, count(*) cnt
      from jianyan_detail d join _im a on d.test_item=a.test_item
      where not d.is_test and {LE} and a.master_group is not null and a.master_group<>''
      group by d.test_item, a.master_group order by cnt desc limit {EXCEL_TOP_N}""")
    # 4) 命名收敛（去脏前缀后多写法归一为同项目）；variants 按条数降序保留 (写法, 条数)
    conv = []
    for nm, variants in norm_groups.items():
        if len(variants) >= 2:
            total = sum(c for _, c in variants)
            pairs = sorted(variants, key=lambda x: -x[1])
            conv.append((nm, len(variants), total, pairs))
    conv.sort(key=lambda x: -x[2])
    o["converge"] = conv[:10]
    o["converge_full"] = conv[:EXCEL_TOP_N]
    o["converge_groups"] = sum(1 for v in norm_groups.values() if len(v) >= 2)
    o["redundant"] = sum(len(v) - 1 for v in norm_groups.values() if len(v) >= 2)
    # 5) 未入册项目（不在 LIS 主数据）：stdout 取 TOP15，Excel 取更全清单
    o["wild_full"] = _q(cur, f"""select d.test_item, count(*), round(coalesce(sum(d.actual_price),0))
      from jianyan_detail d join _im a on d.test_item=a.test_item
      where not d.is_test and a.in_master=false and d.actual_price is not null
      group by d.test_item order by 3 desc nulls last limit {EXCEL_TOP_N}""")
    o["wild_top"] = o["wild_full"][:15]
    return o


def write_excel(o: dict) -> Path:
    """生成「主数据治理_建议清单.xlsx」：可回填实验部门清单 / 命名收敛建议 / 未入册项目。"""
    ensure_package("openpyxl")
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    def fill_sheet(ws, headers, data_rows, widths):
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in data_rows:
            ws.append(list(row))
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "可回填实验部门清单"
    fill_sheet(ws1, ["财务项目名", "建议专业组(来自LIS主数据)", "可回填行数"],
               [(it, grp, int(cnt)) for it, grp, cnt in o["fill_items"]], [45, 26, 14])
    conv_rows = []
    for nm, _k, _tt, pairs in o["converge_full"]:
        std = pairs[0][0]  # 最高频写法作为建议标准名
        for name, cnt in pairs:
            conv_rows.append((nm, name, int(cnt), std))
    ws2 = wb.create_sheet("命名收敛建议")
    fill_sheet(ws2, ["归一项目", "现有写法", "条数", "建议收敛为(最高频写法)"], conv_rows, [36, 45, 12, 45])
    ws3 = wb.create_sheet("未入册项目")
    fill_sheet(ws3, ["项目", "条数", "销售额(元)"],
               [(it, int(cnt), float(amt or 0)) for it, cnt, amt in o["wild_full"]], [45, 12, 16])
    path = _excel_dir() / "主数据治理_建议清单.xlsx"
    wb.save(path)
    return path


def render(o: dict, elapsed: float) -> str:
    ni, im, mt = o["n_items"], o["in_master"], o["master_total"]
    tot, empty_cnt, fillable = o["lab"]
    empty_rate = round(100 * empty_cnt / tot, 1) if tot else 0
    fill_rate = round(100 * fillable / empty_cnt, 1) if empty_cnt else 0
    L = ["# 主数据治理（LIS 项目主数据 → 财务侧命名与空缺）\n",
         f"⏱ AI 用时 {elapsed:.1f} 秒（实测） · 同口径人工预计约数周（逐项目梳理主数据、逐行核对空缺）\n",
         f"> 用 LIS {mt:,} 条项目主数据（项目→专业组）为财务侧生成治理建议。回填/收敛均为**建议**，"
         "待人工确认；归一匹配非 1:1、可能误配。\n",
         "## 一、主数据覆盖（财务项目 → LIS 主数据）",
         f"- 财务侧不同项目 **{ni:,}** 个；归一命中 LIS 主数据 **{im:,}（{round(100*im/ni,1)}%）**，"
         f"金额口径覆盖 **{o['sales_cov']}%**",
         f"- **未在册（不在 LIS 主数据）{o['wild']:,} 个** → 建议补录主数据（见 §四）\n",
         f"## 二、实验部门回填（实测空缺率 {empty_rate}% · 核心价值）",
         f"- 实验部门(lab_dept) 空缺 **{empty_cnt:,} 行（{empty_rate}%）**",
         f"- 其中**可由主数据直接回填 {fillable:,} 行**（占空缺 **{fill_rate}%**）"
         "——AI 已按主数据生成回填建议，业务侧复核后即可补齐",
         "\n回填后各专业组分布（TOP）："]
    L.append("| 建议专业组 | 可回填行数 |\n|---|---:|")
    for g, c in o["fill_grp"]:
        L.append(f"| {g} | {c:,} |")
    L.append("\n## 三、命名收敛（去脏前缀后多写法归一 · 命名统一的依据）")
    L.append(f"- {ni:,} 个财务项目名，归一后收敛为 **{o['distinct_norm']:,}** 个；"
             f"**{o['converge_groups']:,} 组多写法项目**、冗余变体 {o['redundant']:,} 个")
    L.append("\n收敛 TOP（多写法 → 同一项目）：")
    L.append("| 归一项目 | 写法数 | 合计条数 | 变体示例 |\n|---|---:|---:|---|")
    for nm, k, tt, pairs in o["converge"]:
        names = [name for name, _ in pairs]
        ex = " / ".join(names[:3]) + ("…" if len(names) > 3 else "")
        L.append(f"| {nm} | {k} | {tt:,} | {ex} |")
    L.append("\n## 四、未入册项目 TOP15（不在 LIS 主数据 → 建议补录）")
    L.append("| 项目 | 条数 | 销售额(元) |\n|---|---:|---:|")
    for r in o["wild_top"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,.0f} |")
    L.append("\n## 五、结论")
    L.append(f"- **AI 已完成**：全量比对财务侧 {ni:,} 个项目名与 LIS {mt:,} 条项目主数据，"
             f"定位实验部门空缺 {empty_cnt:,} 行并生成其中 {fillable:,} 行的回填建议，"
             f"梳理出 {o['converge_groups']:,} 组多写法命名与 {o['wild']:,} 个未入册项目，"
             "明细已同步产出 Excel 建议清单。")
    L.append(f"- **值得关注**：实验部门空缺行中约 {fill_rate}% 可由主数据直接回填；"
             f"{o['redundant']:,} 个冗余命名变体建议收敛为标准写法；"
             "未入册项目待确认是「新项目未维护进主数据」还是「命名待收敛」。")
    L.append("- **建议下一步**：1) 业务侧按《可回填实验部门清单》复核后批量回填；"
             "2) 按《命名收敛建议》确定标准名、统一录入口径；"
             "3) 按《未入册项目》清单扩充 LIS 项目册收录。"
             "回填/收敛均为建议，人工确认后再写回业务系统。")
    return "\n".join(L)


def main() -> None:
    parse_args()
    t0 = time.monotonic()
    con = psycopg2.connect(_dsn())
    try:
        o = build(con)
    finally:
        con.rollback()
        con.close()
    xlsx_path = write_excel(o)
    elapsed = time.monotonic() - t0
    print(render(o, elapsed))
    print()
    print(f"VANGO_SKILL_RESULT_JSON: {json.dumps({'artifacts': [str(xlsx_path)]}, ensure_ascii=False)}")
    print(str(xlsx_path))


if __name__ == "__main__":
    main()
