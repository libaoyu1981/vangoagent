"""毛利分析 + 客户分级（req3）——假设成本率（按收入分类，示意可调）算毛利，客户 ABC 分级 + 差异化策略。

成本为假设值（客户未提供成本数据）；全程标"示意"，同行对比只给方法不编数字。
支持 --month（YYYY-MM，逗号分隔多月）过滤，客户分级基于过滤后数据；无参=全量。
同时导出「客户分级与毛利示意.xlsx」（客户 ABC 全量清单 + 分类毛利表）。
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

# 假设成本率（按收入分类，示意——试剂/人工/折旧综合，实际以客户成本数据为准）
COST_RATE = {
    "生化检验": 0.45, "临床常规检验": 0.40, "免疫检验": 0.42, "微生物检验": 0.50,
    "临床分子诊断": 0.60, "质谱检验": 0.55, "病理检验": 0.48,
    "自身免疫抗体检验": 0.45, "普检部": 0.40,
}
_CASE = "case income_category " + " ".join(f"when '{k}' then {v}" for k, v in COST_RATE.items()) + " else 0.45 end"
GP = f"actual_price * (1 - {_CASE})"   # 单条假设毛利

# 人工基准（保守口径）：全客户毛利测算 + ABC 分级
MANUAL_BASELINE = "约数天（全客户毛利测算 + ABC 分级）"
EXCEL_NAME = "客户分级与毛利示意.xlsx"
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
DISCLAIMER = ("> 【重要口径声明】本报告成本率为按收入分类设定的**假设值（示意）**——客户尚未提供真实成本数据，"
              "毛利数字仅用于演示测算方法与分级逻辑，接入真实成本后即可按同一口径复算。")


def _dsn() -> str:
    return _runtime_dsn()


def q(cur, sql, params=None):
    cur.execute(sql, params or None)
    return cur.fetchall()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="毛利分析 + 客户 ABC 分级（假设成本 · 示意，默认全量）")
    ap.add_argument("--month", help="按月过滤，格式 YYYY-MM，多月用逗号分隔，如 2025-06,2025-07")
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
    return where, params, "；".join(notes)


def build(cur, base: str, params: list) -> dict:
    o: dict = {}
    o["overall"] = q(cur, f"select round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利 {base}", params)[0]
    o["by_income"] = q(cur, f"""
      select income_category, round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利,
             round(100.0*sum({GP})/nullif(sum(actual_price),0),1) 毛利率
      {base} and income_category is not null group by income_category order by 3 desc""", params)
    o["top_margin_items"] = q(cur, f"""
      select test_item, round(sum(actual_price),0) 销售额, round(sum({GP}),0) 假设毛利,
             round(100.0*sum({GP})/nullif(sum(actual_price),0),1) 毛利率
      {base} group by test_item order by 3 desc limit 15""", params)
    # 客户 ABC 分级（按销售额帕累托：累计≤70%=A，≤90%=B，其余 C）
    o["abc"] = q(cur, f"""
      with c as (select customer_name, sum(actual_price) sales, sum({GP}) gp {base} group by customer_name),
           r as (select *, sum(sales) over(order by sales desc, customer_name) cum, sum(sales) over() tot from c),
           g as (select *, case when cum/nullif(tot,0)<=0.7 then 'A'
                                when cum/nullif(tot,0)<=0.9 then 'B' else 'C' end tier from r)
      select tier, count(*) 客户数, round(sum(sales),0) 销售额, round(sum(gp),0) 假设毛利,
             round(100.0*sum(sales)/nullif(max(tot),0),1) 销售占比
      from g group by tier order by tier""", params)
    # Excel 明细：客户 ABC 全量清单（收入/占比/累计占比/分级）
    o["abc_full"] = q(cur, f"""
      with c as (select customer_name, sum(actual_price) sales {base} group by customer_name),
           r as (select *, sum(sales) over(order by sales desc, customer_name) cum, sum(sales) over() tot from c)
      select customer_name, round(sales,0) 收入,
             round(100.0*sales/nullif(tot,0),2) 占比,
             round(100.0*cum/nullif(tot,0),2) 累计占比,
             case when cum/nullif(tot,0)<=0.7 then 'A'
                  when cum/nullif(tot,0)<=0.9 then 'B' else 'C' end 分级
      from r order by sales desc, customer_name""", params)
    return o


STRATEGY = {
    "A": "核心客户（贡献前 70%）：专属客户经理 + 优先服务 + 稳价保量，重点保障续约与服务（依赖度高）",
    "B": "腰部客户（70–90%）：标准化服务 + 交叉销售高毛利项目，向 A 培育",
    "C": "长尾客户（后 10%）：自助化/批量化降本，复盘投入产出，控服务成本",
}


def _conclusion(o: dict) -> list[str]:
    tiers = {r[0]: r for r in o["abc"]}
    total_customers = sum(r[1] for r in o["abc"])
    a, c = tiers.get("A"), tiers.get("C")
    watch = []
    if a:
        watch.append(f"A 类客户 {a[1]} 家贡献销售额约 {a[4]}%，头部依赖度较高，服务保障与续约值得优先投入")
    if c:
        watch.append(f"C 类客户 {c[1]} 家合计销售占比约 {c[4]}%，服务投入产出建议复盘")
    return [
        "\n## 结论",
        f"**AI 已完成**：对全部 {total_customers} 家客户完成毛利测算（示意口径）与 ABC 分级，并导出全量清单 Excel。",
        "**值得关注**：" + "；".join(watch) + "。",
        "**建议下一步**：建议接入真实成本数据替换示意成本率，得到可用于决策的毛利口径；"
        "对 A 类客户落实专属服务与续约计划；对 C 类客户评估标准化/自助化服务模式；"
        "需要看单月口径时，可用 --month 重跑本报告。",
    ]


def render(o: dict, elapsed: float, scope: str) -> str:
    ov = o["overall"]
    rate = round(100 * ov[1] / ov[0], 1) if ov[0] else 0
    title = "# 毛利分析 + 客户分级（假设成本 · 示意）"
    if scope:
        title += f"｜过滤：{scope}"
    L = [title + "\n",
         DISCLAIMER + "\n",
         f"⏱ AI 用时 {elapsed:.1f} 秒（实测） · 同口径人工预计{MANUAL_BASELINE}\n",
         f"**总览**：销售额 ¥{ov[0]:,.0f} · 假设毛利 ¥{ov[1]:,.0f} · 综合毛利率（示意）**{rate}%**\n",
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
    L.extend(_conclusion(o))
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


def write_excel(o: dict, path: Path) -> int:
    """导出「客户 ABC 全量清单 + 分类毛利表」Excel，返回写入的数据行数。"""
    ensure_package("openpyxl")
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    rows_written = 0

    def sheet(name: str, headers: list[str], rows: list, widths: list[int]) -> None:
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

    abc_rows = [(r[0], r[1], r[2], r[3], r[4], STRATEGY.get(r[4], "")) for r in o["abc_full"]]
    sheet("客户ABC全量清单",
          ["客户(医院)", "收入(元)", "收入占比(%)", "累计占比(%)", "分级", "建议策略"],
          abc_rows, [40, 14, 12, 12, 8, 72])
    sheet("分类毛利表",
          ["收入分类", "销售额(元)", "假设毛利(元)", "毛利率(%)(示意)"],
          o["by_income"], [22, 16, 16, 16])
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
        o = build(con.cursor(), base, params)
    finally:
        con.close()
    if o["overall"][0] is None:
        print("# 毛利分析 + 客户分级（假设成本 · 示意）\n")
        print(f"当前过滤条件（{scope or '全量'}）未匹配到任何明细，请检查 --month 取值。")
        return
    xlsx = _output_dir() / EXCEL_NAME
    write_excel(o, xlsx)
    elapsed = time.monotonic() - t0
    print(render(o, elapsed, scope))
    print(f"\n已生成 Excel 明细：{xlsx}")
    print(f"MEDIA:{xlsx}")
    print("VANGO_SKILL_RESULT_JSON: " + json.dumps({"artifacts": [_artifact_ref(xlsx)]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
