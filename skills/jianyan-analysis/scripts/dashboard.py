"""检验经营看板（req2）——基于清洗后的 jianyan 库，出趋势/客户贡献/项目/收入分类。

确定性 SQL 聚合，不靠模型。剔除测试数据（is_test）。销量=数量(qty)，销售额=实际应收付(actual_price)。
支持 --month（YYYY-MM，逗号分隔多月）与 --customer（名称子串）过滤，无参=全量。
同时导出「经营看板_明细数据.xlsx」（月度趋势 / 客户排名全量 / 项目排名 / 收入分类）。
自包含脚本：DSN 从环境变量 JIANYAN_DSN 读取（由 run_skill_script 注入，或手动 export）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import psycopg2

from _jianyan_runtime import OUTPUT_DIR, SKILL_DIR, ensure_package
from _jianyan_runtime import dsn as _runtime_dsn

# 人工基准（保守口径）：跨系统人工合成经营报表
MANUAL_BASELINE = "约 10-15 天（跨系统人工合成经营报表）"
EXCEL_NAME = "经营看板_明细数据.xlsx"
EXCEL_ITEM_LIMIT = 200  # Excel 项目排名收录行数
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _dsn() -> str:
    return _runtime_dsn()


def q(cur, sql: str, params=None) -> list[tuple]:
    cur.execute(sql, params or None)
    return cur.fetchall()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="检验经营看板：趋势/客户贡献/项目/收入分类（默认全量）")
    ap.add_argument("--month", help="按月过滤，格式 YYYY-MM，多月用逗号分隔，如 2025-06,2025-07")
    ap.add_argument("--customer", help="按客户名称模糊过滤（子串匹配），如 延安")
    return ap.parse_args(argv)


def _fail_arg(msg: str) -> None:
    print(f"参数错误：{msg}", file=sys.stderr)
    raise SystemExit(2)


def build_filter(args: argparse.Namespace) -> tuple[str, list, str]:
    """组装 where 片段 + 绑定参数 + 过滤范围描述（空串=全量）。"""
    where, params, notes = "not is_test", [], []
    if args.month is not None:
        months = [m.strip() for m in args.month.split(",") if m.strip()]
        if not months:
            _fail_arg("--month 不能为空，格式 YYYY-MM（多月用逗号分隔）")
        bad = [m for m in months if not MONTH_RE.match(m)]
        if bad:
            _fail_arg(f"--month 需为 YYYY-MM 格式（多月用逗号分隔），无法识别：{'、'.join(bad)}")
        where += " and ym = any(%s)"
        params.append(months)
        notes.append("月份 " + "、".join(months))
    if args.customer is not None:
        name = args.customer.strip()
        if not name:
            _fail_arg("--customer 不能为空字符串")
        where += " and customer_name like %s"
        params.append(f"%{name}%")
        notes.append(f"客户含「{name}」")
    return where, params, "；".join(notes)


def build(cur, base: str, params: list) -> dict:
    out: dict = {}
    # KPI 概览
    out["kpi"] = q(cur, f"""
      select count(*) 明细数, round(coalesce(sum(qty),0)) 检验量,
             round(coalesce(sum(actual_price),0),2) 销售额,
             count(distinct customer_name) 客户数, count(distinct test_item) 项目数,
             min(apply_time)::date 起, max(apply_time)::date 止
      {base}""", params)[0]
    # 月趋势
    out["month_trend"] = q(cur, f"""
      select ym, round(coalesce(sum(qty),0)) 检验量, round(coalesce(sum(actual_price),0),2) 销售额
      {base} and ym is not null group by ym order by ym""", params)
    # 客户贡献 TOP15 + 集中度
    out["top_customers"] = q(cur, f"""
      select customer_name, round(coalesce(sum(actual_price),0),2) 销售额,
             round(coalesce(sum(qty),0)) 检验量
      {base} group by customer_name order by 2 desc limit 15""", params)
    out["concentration"] = q(cur, f"""
      with c as (select customer_name, sum(actual_price) s {base} group by customer_name),
           t as (select sum(s) tot from c)
      select
        round(100.0*(select sum(s) from (select s from c order by s desc limit 5) x)/nullif((select tot from t),0),1) top5_占比,
        round(100.0*(select sum(s) from (select s from c order by s desc limit 10) y)/nullif((select tot from t),0),1) top10_占比
      """, params)[0]
    # 检验项目 TOP15（按销售额）
    out["top_items"] = q(cur, f"""
      select test_item, round(coalesce(sum(actual_price),0),2) 销售额, round(coalesce(sum(qty),0)) 检验量
      {base} group by test_item order by 2 desc limit 15""", params)
    # 收入分类占比
    out["income"] = q(cur, f"""
      select coalesce(nullif(income_category,''),'(未分类)') 收入分类,
             round(coalesce(sum(actual_price),0),2) 销售额, count(*) 明细数
      {base} group by 1 order by 2 desc""", params)
    # 域内/域外、患者类别
    out["area"] = q(cur, f"""
      select coalesce(nullif(customer_category,''),'(未知)') 类别,
             round(coalesce(sum(actual_price),0),2) 销售额, count(distinct customer_name) 客户数
      {base} group by 1 order by 2 desc""", params)
    out["patient_cat"] = q(cur, f"""
      select coalesce(nullif(patient_category,''),'(未知)') 患者类别, count(*) 明细数,
             round(coalesce(sum(actual_price),0),2) 销售额
      {base} group by 1 order by 2 desc""", params)
    # Excel 明细：客户全量排名（含占比）、项目排名 TOP N
    out["all_customers"] = q(cur, f"""
      select customer_name, round(coalesce(sum(actual_price),0),2) 销售额,
             round(coalesce(sum(qty),0)) 检验量,
             round(100.0*sum(actual_price)/nullif(sum(sum(actual_price)) over(),0),2) 占比
      {base} group by customer_name order by 2 desc""", params)
    out["excel_items"] = q(cur, f"""
      select test_item, round(coalesce(sum(actual_price),0),2) 销售额, round(coalesce(sum(qty),0)) 检验量
      {base} group by test_item order by 2 desc limit {EXCEL_ITEM_LIMIT}""", params)
    return out


def _conclusion(d: dict) -> list[str]:
    c, k, mt = d["concentration"], d["kpi"], d["month_trend"]
    watch = [f"TOP5 客户销售额占比 {c[0]}%、TOP10 占 {c[1]}%，头部客户贡献集中，服务保障与续约值得优先安排"]
    if len(mt) >= 2:
        hi = max(mt, key=lambda r: r[2])
        # 峰谷只在"主力月份"（销售额达峰值 5% 以上）之间比较，零星明细月份单独提示
        sig = [r for r in mt if hi[2] and r[2] >= hi[2] / 20]  # 达峰值 5% 以上（Decimal 安全写法）
        if len(sig) >= 2:
            lo = min(sig, key=lambda r: r[2])
            note = f"（另有 {len(mt) - len(sig)} 个月仅零星明细）" if len(mt) > len(sig) else ""
            watch.append(f"主力月份存在峰谷波动：最高 {hi[0]}（¥{hi[2]:,.0f}）、最低 {lo[0]}（¥{lo[2]:,.0f}），"
                         f"排产与现金流安排可参考{note}")
    uncat = [r for r in d["income"] if r[0] == "(未分类)"]
    if uncat:
        watch.append(f"存在未分类收入明细 {uncat[0][2]:,} 条（¥{uncat[0][1]:,.0f}），建议补齐收入分类口径")
    return [
        "\n## 结论",
        f"**AI 已完成**：自动扫描 {k[0]:,} 条检验明细，合成 {len(mt)} 个月的经营看板（趋势/客户/项目/收入分类），并导出明细 Excel。",
        "**值得关注**：" + "；".join(watch) + "。",
        "**建议下一步**：对 TOP 客户建立月度贡献跟踪；对峰谷月份复盘产能与营销安排；"
        "需要聚焦单月或单客户时，可用 --month / --customer 重跑本看板。",
    ]


def render(d: dict, elapsed: float, scope: str) -> str:
    k = d["kpi"]
    title = f"# 检验经营看板（{k[5]} ~ {k[6]}）"
    if scope:
        title += f"｜过滤：{scope}"
    L = [title + "\n",
         f"⏱ AI 用时 {elapsed:.1f} 秒（实测） · 同口径人工预计{MANUAL_BASELINE}\n",
         f"**概览**：明细 {k[0]:,} 条 · 检验量 {k[1]:,} · 销售额 ¥{k[2]:,.0f} · 客户 {k[3]} 家 · 项目 {k[4]} 种\n"]
    c = d["concentration"]
    L.append(f"**核心客户依赖度**：TOP5 占 {c[0]}% · TOP10 占 {c[1]}%（集中度越高，越需要保障头部客户服务与续约）\n")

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
    L.extend(_conclusion(d))
    return "\n".join(L)


def _output_dir() -> Path:
    """输出目录约定：优先运行时注入目录（同 _jianyan_runtime.OUTPUT_DIR），否则兜底 skill 目录下 out/。"""
    injected = os.environ.get("OPENCLAW_OUTPUT_DIR") or os.environ.get("ARKCLAW_OUTPUT_DIR")
    out = OUTPUT_DIR if (injected or OUTPUT_DIR.is_dir()) else SKILL_DIR / "out"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _artifact_ref(path: Path) -> str:
    """产物路径写法：位于 skill 目录内时用相对 posix 路径（可被 collect_output_artifacts 收集），否则绝对路径。"""
    resolved = path.resolve()
    try:
        return resolved.relative_to(SKILL_DIR).as_posix()
    except ValueError:
        return str(resolved)


def write_excel(d: dict, path: Path) -> int:
    """导出明细 Excel（多 sheet），返回写入的数据行数。"""
    ensure_package("openpyxl")
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    rows_written = 0

    def sheet(name: str, headers: list[str], rows: list[tuple], widths: list[int]) -> None:
        nonlocal rows_written
        ws = wb.create_sheet(title=name)
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append(list(row))
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"
        rows_written += len(rows)

    sheet("月度趋势", ["月份", "检验量", "销售额(元)"], d["month_trend"], [12, 14, 16])
    sheet("客户排名", ["客户(医院)", "销售额(元)", "检验量", "销售额占比(%)"], d["all_customers"], [40, 16, 12, 14])
    sheet(f"项目排名TOP{EXCEL_ITEM_LIMIT}", ["检验项目", "销售额(元)", "检验量"], d["excel_items"], [40, 16, 12])
    sheet("收入分类", ["收入分类", "销售额(元)", "明细数"], d["income"], [22, 16, 12])
    wb.save(path)
    return rows_written


def main() -> None:
    t0 = time.monotonic()
    args = parse_args()
    where, params, scope = build_filter(args)
    base = f"from jianyan_detail where {where}"
    con = psycopg2.connect(_dsn())
    try:
        con.set_session(readonly=True, autocommit=True)
        d = build(con.cursor(), base, params)
    finally:
        con.close()
    if d["kpi"][0] == 0:
        print("# 检验经营看板\n")
        print(f"当前过滤条件（{scope or '全量'}）未匹配到任何明细，请检查 --month / --customer 取值。")
        return
    xlsx = _output_dir() / EXCEL_NAME
    write_excel(d, xlsx)
    elapsed = time.monotonic() - t0
    print(render(d, elapsed, scope))
    print(f"\n已生成 Excel 明细：{xlsx}")
    print(f"MEDIA:{xlsx}")
    print("VANGO_SKILL_RESULT_JSON: " + json.dumps({"artifacts": [_artifact_ref(xlsx)]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
