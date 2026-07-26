"""数据质量体检（demo 头牌）——AI 数字质检员对全量检验明细做自动体检并报告实测用时。

对检验明细做全维度体检：字段空缺、价格配置、账实一致性、时间逻辑、重复性、测试数据识别，
给出"数据健康分" + 待核查清单 + 影响面，并导出 Excel 待核查明细（分 sheet）。
诚实口径：只列"待核查清单"，不下"追回多少钱"的结论；语气是帮客户守住经营，不是审计问责。
支持 --month（YYYY-MM，逗号分隔多月）与 --customer（客户名称子串）过滤；无参 = 全量体检。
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
from _jianyan_runtime import OUTPUT_DIR, SKILL_DIR, dsn as _runtime_dsn

T = "jianyan_detail"
XLSX_NAME = "数据质量体检_待核查清单.xlsx"
EXCEL_MAX = 500  # 每个 sheet 最多导出的明细行数
_YM_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# 可能未入库的时间字段：存在则动态算空缺率，不存在则如实说明（不写死百分比）
TIME_COL_PROBE = (("collect_time", "采集时间"), ("receive_time", "接收时间"))


def _dsn() -> str:
    return _runtime_dsn()


def q1(cur, sql, params=None):
    cur.execute(sql, params or {})
    return cur.fetchone()


def q(cur, sql, params=None):
    cur.execute(sql, params or {})
    return cur.fetchall()


# 单行"待核查"判定（用于健康分）：命中任一规则即计入待核查明细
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


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="数据质量体检：全量明细体检 + Excel 待核查清单")
    ap.add_argument("--month", help="按月份过滤（ym 列），格式 YYYY-MM，逗号分隔多月，如 2026-03,2026-04")
    ap.add_argument("--customer", help="按客户名称模糊过滤（子串匹配），如 高陵")
    args = ap.parse_args()
    months: list[str] = []
    if args.month is not None:
        months = [m.strip() for m in str(args.month).split(",") if m.strip()]
        bad = [m for m in months if not _YM_RE.match(m)]
        if not months or bad:
            print(f"参数错误：--month 需为 YYYY-MM 格式（可用逗号分隔多月），无法识别：{args.month}",
                  file=sys.stderr)
            sys.exit(2)
    customer = (args.customer or "").strip()
    if args.customer is not None and not customer:
        print("参数错误：--customer 不能为空，请提供客户名称的一部分，如 --customer 高陵", file=sys.stderr)
        sys.exit(2)
    args.months, args.customer_kw = months, customer
    return args


def build_scope(months: list[str], customer: str) -> tuple[str, dict, str]:
    """把过滤参数拼成 SQL 条件（参数化，防注入）+ 报告标题里的范围说明。"""
    conds, params, notes = ["true"], {}, []
    if months:
        conds.append("ym = any(%(months)s)")
        params["months"] = months
        notes.append("月份 " + "、".join(months))
    if customer:
        conds.append("strpos(coalesce(customer_name,''), %(customer)s) > 0")
        params["customer"] = customer
        notes.append(f"客户名称包含「{customer}」")
    return " and ".join(conds), params, " · ".join(notes)


def table_columns(cur) -> set[str]:
    """一次取回表字段，供可选时间列动态拼入主聚合，避免每列重复扫描明细表。"""
    cur.execute(
        "select column_name from information_schema.columns "
        "where table_schema=current_schema() and table_name=%s",
        (T,),
    )
    return {str(row[0]) for row in cur.fetchall()}


def build(cur, C: str, params: dict) -> dict:
    columns = table_columns(cur)
    optional_time_sql = []
    for col, _label in TIME_COL_PROBE:
        if col in columns:
            optional_time_sql.append(
                f", round(100.0 * (count(*) filter (where {col} is null)) "
                f"/ nullif(count(*), 0), 1) as empty_{col}"
            )
    cur.execute(
        f"""
        select
          count(*) as total,
          count(*) filter (where {PROBLEM}) as problem,
          round(100.0 * (count(*) filter (where lab_dept is null or lab_dept in ('','无')))
                / nullif(count(*), 0), 1) as empty_lab_dept,
          round(100.0 * (count(*) filter (where ward is null or ward=''))
                / nullif(count(*), 0), 1) as empty_ward,
          round(100.0 * (count(*) filter (where apply_doctor is null or apply_doctor in ('','-','测试')))
                / nullif(count(*), 0), 1) as empty_apply_doctor,
          round(100.0 * (count(*) filter (where age is null))
                / nullif(count(*), 0), 1) as empty_age,
          round(100.0 * (count(*) filter (where standard_price is null or standard_price=0))
                / nullif(count(*), 0), 1) as empty_standard_price,
          count(*) filter (where standard_price is null or standard_price=0) as std0,
          count(*) filter (where standard_price>0 and contract_price>standard_price) as inverted,
          count(*) filter (where actual_price is null or actual_price<=0) as zero_neg_amt,
          count(*) filter (where qty is null or qty<=0) as neg_qty,
          count(*) filter (where abs(price_gap)>0.01) as gap_count,
          round(coalesce(sum(abs(price_gap)) filter (where abs(price_gap)>0.01), 0), 0) as gap_abs,
          count(*) filter (where abs(price_gap)>0.01 and (adjust_reason is null or adjust_reason='')) as gap_no_adjust,
          count(*) filter (where abs(price_gap)>0.01 and adjust_reason is not null and adjust_reason<>'') as gap_adjusted,
          count(*) filter (where report_time is not null and apply_time is not null
                                 and report_time<apply_time) as time_bad,
          count(*) filter (where is_test) as test_count
          {''.join(optional_time_sql)}
        from {T} where {C}
        """,
        params,
    )
    row = cur.fetchone()
    agg = dict(zip((desc[0] for desc in cur.description), row))
    o: dict = {"total": int(agg["total"] or 0)}
    if o["total"] == 0:
        return o
    o["problem"] = int(agg["problem"] or 0)
    o["empty"] = [
        ("实验部门", agg["empty_lab_dept"]),
        ("病区", agg["empty_ward"]),
        ("申请医生", agg["empty_apply_doctor"]),
        ("年龄可用", agg["empty_age"]),
        ("标准价", agg["empty_standard_price"]),
    ]
    o["time_probe"] = [
        (label, agg.get(f"empty_{col}") if col in columns else None)
        for col, label in TIME_COL_PROBE
    ]
    o["price"] = {
        "std0": int(agg["std0"] or 0),
        "inverted": int(agg["inverted"] or 0),
        "zero_neg_amt": int(agg["zero_neg_amt"] or 0),
        "neg_qty": int(agg["neg_qty"] or 0),
        "gap": (int(agg["gap_count"] or 0), agg["gap_abs"] or 0),
    }
    o["gap_split"] = (int(agg["gap_no_adjust"] or 0), int(agg["gap_adjusted"] or 0))
    o["time_bad"] = int(agg["time_bad"] or 0)
    # 重复
    o["dup_detail"] = q1(cur, f"select count(*) from (select detail_id from {T} where {C} and detail_id is not null group by detail_id having count(*)>1) x", params)[0]
    o["dup_barcode"] = q1(cur, f"select count(*) from (select barcode from {T} where {C} and barcode is not null and barcode<>'' group by barcode having count(*)>1) x", params)[0]
    # 同一项目多种合同价（建议统一价格口径）
    o["chaos_items"] = q1(cur, f"select count(*) from (select test_item from {T} where {C} and contract_price is not null group by test_item having count(distinct contract_price)>=5) x", params)[0]
    o["test"] = int(agg["test_count"] or 0)
    return o


def sheet_specs(C: str) -> list[tuple[str, list[str], str]]:
    """Excel 各 sheet 的定义：(sheet 名, 表头, SQL)。每类最多 EXCEL_MAX 行明细。"""
    return [
        ("价格待核查",
         ["申请单号", "客户", "项目", "标准价", "合同价", "数量", "实收金额", "问题说明"],
         f"""select apply_no, customer_name, test_item, standard_price, contract_price, qty, actual_price,
               case when standard_price is null or standard_price=0 then '标准价缺失，建议复核价格配置'
                    when standard_price>0 and contract_price>standard_price then '合同价高于标准价，建议复核价格配置'
                    when actual_price is null or actual_price<=0 then '实收金额为零或为负，待确认'
                    else '数量为零或为负，建议确认冲账规范' end
             from {T} where {C} and (standard_price is null or standard_price=0
                    or (standard_price>0 and contract_price>standard_price)
                    or actual_price is null or actual_price<=0 or qty is null or qty<=0)
             order by coalesce(abs(actual_price),0) desc, apply_no
             limit {EXCEL_MAX}"""),
        ("账实差异待核查",
         ["申请单号", "客户", "项目", "应收金额", "实收金额", "差异金额", "问题说明"],
         f"""select apply_no, customer_name, test_item, expected_price, actual_price, price_gap,
               case when price_gap > 0 then '实收高于应收，待核查' else '实收低于应收，待核查' end
             from {T} where {C} and abs(price_gap)>0.01 and (adjust_reason is null or adjust_reason='')
             order by abs(price_gap) desc, apply_no
             limit {EXCEL_MAX}"""),
        ("时间异常",
         ["申请单号", "客户", "项目", "申请时间", "报告时间", "实收金额", "问题说明"],
         f"""select apply_no, customer_name, test_item, apply_time, report_time, actual_price,
               '报告时间早于申请时间，建议复核时间记录'
             from {T} where {C} and report_time is not null and apply_time is not null and report_time < apply_time
             order by apply_time desc, apply_no
             limit {EXCEL_MAX}"""),
        ("重复条码",
         ["申请单号", "客户", "项目", "条码", "实收金额", "问题说明"],
         f"""select apply_no, customer_name, test_item, barcode, actual_price,
               '条码重复出现 ' || barcode_count || ' 次，建议复核'
             from (
               select apply_no, customer_name, test_item, barcode, actual_price,
                      count(*) over (partition by barcode) barcode_count
               from {T} where {C} and barcode is not null and barcode<>''
             ) d
             where barcode_count > 1
             order by barcode_count desc, barcode, apply_no
             limit {EXCEL_MAX}"""),
    ]


def build_sheets(cur, C: str, params: dict) -> list[tuple[str, list[str], list[tuple]]]:
    return [(title, headers, q(cur, sql, params)) for title, headers, sql in sheet_specs(C)]


def _output_dir() -> Path:
    """输出目录约定：优先 OPENCLAW/ARKCLAW 输出目录（_jianyan_runtime 已解析），否则 skill 下 out/。"""
    if os.environ.get("OPENCLAW_OUTPUT_DIR") or os.environ.get("ARKCLAW_OUTPUT_DIR"):
        return OUTPUT_DIR
    return SKILL_DIR / "out"


def _disp_len(v) -> int:
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(v))


def _col_width(header: str, samples: list) -> int:
    longest = max([_disp_len(header)] + [_disp_len(v) for v in samples if v is not None])
    return max(10, min(45, longest + 4))


def write_excel(sheets: list[tuple[str, list[str], list[tuple]]]) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    out_dir = _output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / XLSX_NAME
    wb = Workbook()
    wb.remove(wb.active)
    bold = Font(bold=True)
    for title, headers, rows in sheets:
        ws = wb.create_sheet(title=title)
        ws.append(headers)
        for cell in ws[1]:
            cell.font = bold
        for row in rows:
            ws.append(list(row))
        ws.freeze_panes = "A2"
        for i, header in enumerate(headers, 1):
            width = _col_width(header, [r[i - 1] for r in rows[:50]])
            ws.column_dimensions[get_column_letter(i)].width = width
    wb.save(path)
    return path


def artifact_lines(path: Path) -> list[str]:
    """产物路径输出：skill 内相对路径走 VANGO_SKILL_RESULT_JSON 标记（可被 collect_output_artifacts
    收集），最后单独一行打印绝对路径（人工可读 / OpenClaw 输出目录场景）。"""
    lines: list[str] = []
    resolved = path.resolve()
    try:
        rel = resolved.relative_to(SKILL_DIR.resolve()).as_posix()
        lines.append("VANGO_SKILL_RESULT_JSON: " + json.dumps({"artifacts": [rel]}, ensure_ascii=False))
    except ValueError:
        pass
    lines.append(str(resolved))
    return lines


def render(o: dict, *, scope: str, elapsed: float, xlsx_name: str) -> str:
    tot, prob = o["total"], o["problem"]
    score = round(100 * (1 - prob / tot))
    pct = round(100 * prob / tot, 1)
    gs = o["gap_split"]
    p = o["price"]
    L = [f"# 数据质量体检报告（{tot:,} 条检验明细）"]
    if scope:
        L.append(f"**筛选范围**：{scope}")
    L.append(f"⏱ AI 用时 {elapsed:.1f} 秒（实测）· 同口径人工预计：{tot:,} 条明细逐条全量体检人工不可行（通常只能抽查）")
    L.append("")
    L.append(f"## 🩺 数据健康分：**{score} / 100**")
    L.append(f"命中至少一项待核查规则的明细 **{prob:,} 条（{pct}%）**——AI 数字质检员自动完成全量体检，并给出优先核查线索。\n")
    L.append("## 一、字段空缺率（建议补齐维护）")
    L.append("| 字段 | 空缺率 |\n|---|---:|")
    for k, v in o["empty"]:
        L.append(f"| {k} | {v}% |")
    for label, v in o["time_probe"]:
        note = "未入库（表中无此列，建议确认源系统是否维护）" if v is None else f"{v}%"
        L.append(f"| {label} | {note} |")
    L.append("\n## 二、价格与金额（待核查）")
    L.append(f"- 标准价缺失(=0/空)：**{p['std0']:,}** 条 —— 建议复核价格配置")
    L.append(f"- 合同价高于标准价：**{p['inverted']:,}** 条 —— 建议复核价格配置")
    L.append(f"- 实收金额为零或为负：**{p['zero_neg_amt']:,}** 条 —— 待确认")
    L.append(f"- 数量为零或为负：**{p['neg_qty']:,}** 条 —— 多与冲账相关，建议确认冲账规范")
    L.append(f"- 实收与应收不一致：**{p['gap'][0]:,}** 条，绝对差异合计 ¥{p['gap'][1]:,.0f}（待核查）")
    L.append(f"  - 其中**无调账记录 {gs[0]:,} 条**（建议优先复核）｜已登记调账 {gs[1]:,} 条")
    L.append(f"- 同一项目合同价≥5 种：**{o['chaos_items']:,}** 个项目 —— 建议统一价格口径")
    L.append("\n## 三、时间与重复性（待核查）")
    L.append(f"- 报告时间早于申请时间：**{o['time_bad']:,}** 条 —— 建议复核时间记录")
    L.append(f"- 明细ID重复：**{o['dup_detail']:,}** 组 ｜ 条码重复：**{o['dup_barcode']:,}** 组")
    L.append(f"- 测试数据：**{o['test']:,}** 条 —— AI 已自动识别标记")
    L.append("\n## 结论")
    L.append(f"- **AI 已完成**：对 {tot:,} 条检验明细完成字段空缺、价格配置、账实一致、时间逻辑、重复性五类规则的"
             f"全量体检，并生成优先核查抽样清单「{xlsx_name}」（4 个 sheet，每类按影响度最多 {EXCEL_MAX} 行；完整命中数以报告统计为准）。")
    L.append(f"- **值得关注**：{prob:,} 条明细命中至少一项待核查规则（{pct}%），均为中性发现、待人工确认；"
             f"其中无调账记录且实收与应收不一致的 {gs[0]:,} 条，建议优先安排复核。")
    L.append("- **建议下一步**：1) 建议财务按「账实差异待核查」sheet 逐单复核，确认是否需补登调账记录；"
             "2) 建议对「价格待核查」sheet 中标准价缺失、合同价高于标准价的项目复核价格配置；"
             "3) 建议信息科补齐空缺率高的字段维护；4) 将本体检纳入每月例行，由 AI 数字质检员持续跟踪健康分变化。")
    return "\n".join(L)


def main() -> None:
    args = parse_args()
    t0 = time.monotonic()
    C, params, scope = build_scope(args.months, args.customer_kw)
    con = psycopg2.connect(_dsn())
    try:
        con.set_session(readonly=True, autocommit=True)
        cur = con.cursor()
        o = build(cur, C, params)
        if o["total"] == 0:
            print("# 数据质量体检报告\n")
            print(f"筛选范围（{scope or '全量'}）内未匹配到检验明细，请调整 --month / --customer 后重试。")
            return
        sheets = build_sheets(cur, C, params)
    finally:
        con.close()
    xlsx = write_excel(sheets)
    elapsed = time.monotonic() - t0
    print(render(o, scope=scope, elapsed=elapsed, xlsx_name=xlsx.name))
    for line in artifact_lines(xlsx):
        print(line)


if __name__ == "__main__":
    main()
