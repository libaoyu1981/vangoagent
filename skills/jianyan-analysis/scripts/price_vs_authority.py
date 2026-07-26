"""价格折扣结构分析（price_vs_authority）——佰美实收 vs 陕西省挂牌价（req4）。

口径（李 2026-07-01 拍板）：陕西省收费=**医院向患者的零售挂牌价**；佰美是外送第三方 lab，
实收为 **B2B 批发价、天然低于挂牌** → 折扣属正常商业安排。故本表不做收入结论，
只看 **折扣率分布是否收敛 + 倒挂待确认 + 同项目折扣离散**——纯内部风控口径。

做法：财务侧 `jianyan_detail` 实收，按**归一项目名** join `jianyan_price_authority` 权威价目录
（默认三级挂牌价 price_l3，无则单一价）。附：归一后命中率（对比原始精确命中）+ 未入册项目。
norm_name 与 catalog_ingest 完全一致，否则 join 不上。
自包含：DSN 从环境变量 JIANYAN_DSN 读（run_skill_script 注入 / 或手动 export）。
Excel 产物：挂牌价对照_折扣分布.xlsx（折扣分布/倒挂清单/离散TOP/未入册项目清单）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from decimal import Decimal
from io import StringIO
from pathlib import Path

import psycopg2
from _jianyan_runtime import OUTPUT_DIR as _RUNTIME_OUT
from _jianyan_runtime import SKILL_DIR
from _jianyan_runtime import dsn as _runtime_dsn

EXCEL_NAME = "挂牌价对照_折扣分布.xlsx"
TOP_N = 500  # Excel 明细清单每表上限


def _dsn() -> str:
    return _runtime_dsn()


def parse_args() -> None:
    """This entrypoint is intentionally full-volume; reject accidental scope flags."""
    argparse.ArgumentParser(description="挂牌价折扣结构全量分析（不接受月份或客户过滤参数）").parse_args()


def _output_dir() -> Path:
    # 输出目录约定：复用 _jianyan_runtime 的 OUTPUT_DIR（OPENCLAW/ARKCLAW 注入时生效），
    # 本地无环境变量时兜底 skill 目录下 out/。
    if os.environ.get("OPENCLAW_OUTPUT_DIR") or os.environ.get("ARKCLAW_OUTPUT_DIR"):
        out = _RUNTIME_OUT
    else:
        out = SKILL_DIR / "out"
    out.mkdir(parents=True, exist_ok=True)
    return out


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


def _median(xs: list[float]):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def build(con) -> dict:
    cur = con.cursor()
    # 0) 全量明细规模（供效率标注与结论用）
    cur.execute("select count(*) from jianyan_detail where not is_test")
    tot_rows = cur.fetchone()[0]
    # 1) 权威价：每个归一名一条挂牌价（优先三级档 l3，否则单一价 single）
    cur.execute("""select item_name_norm, max(price_l3) l3, max(price_single) sg, min(price_type) pt
                   from jianyan_price_authority where item_name_norm <> '' group by item_name_norm""")
    auth = {}
    for norm, l3, sg, pt in cur.fetchall():
        ap = l3 if l3 is not None else sg
        if ap is not None and float(ap) > 0:
            auth[norm] = (float(ap), pt or "")
    # 2) 财务侧 distinct test_item → 原始/归一命中判定
    cur.execute("select distinct test_item from jianyan_detail where not is_test and test_item is not null")
    items = [r[0] for r in cur.fetchall() if str(r[0]).strip()]
    rows, raw_hit, norm_hit, zizhu = [], 0, 0, 0
    for it in items:
        raw = str(it).strip().lower()
        nm = norm_name(it)
        if raw in auth:
            raw_hit += 1
        matched = nm in auth
        ap = pt = None
        if matched:
            norm_hit += 1
            ap, pt = auth[nm]
            if pt == "自主定价":
                zizhu += 1
        rows.append((it, ap, pt, matched))
    # 3) 临时表：test_item→挂牌价映射灌进 PG，行级折扣在 SQL 里跑（全量明细库内计算）
    cur.execute("create temp table _ia(test_item text primary key, auth_price numeric, price_type text, matched boolean)")

    def esc(v):
        return str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ").replace("\r", " ")

    buf = StringIO()
    for it, ap, pt, m in rows:
        buf.write(f"{esc(it)}\t{'' if ap is None else ap}\t{'' if pt is None else esc(pt)}\t{'t' if m else 'f'}\n")
    buf.seek(0)
    cur.copy_expert("copy _ia from stdin with (format text, null '')", buf)

    o: dict = {"tot_rows": tot_rows, "n_items": len(items), "raw_hit": raw_hit,
               "norm_hit": norm_hit, "zizhu": zizhu, "wild": len(items) - norm_hit}
    cur.execute(
        "select round(100.0*sum(case when a.matched then d.actual_price else 0 end)/nullif(sum(d.actual_price),0),1) "
        "from jianyan_detail d join _ia a on d.test_item=a.test_item where not d.is_test")
    o["sales_hit_pct"] = cur.fetchone()[0]
    # 4) 每项目折扣（命中、有挂牌价、有量、实收>0）：折扣率 = 实收 / 挂牌应收(挂牌单价×量)
    cur.execute("""
      select test_item, count(*) cnt, sum(sales) sales, sum(list) list, min(r) min_r, max(r) max_r
      from (
        select d.test_item, d.actual_price sales, a.auth_price*d.qty list,
               d.actual_price/nullif(a.auth_price*d.qty,0) r
        from jianyan_detail d join _ia a on d.test_item=a.test_item
        where not d.is_test and a.matched and a.auth_price is not null
              and d.qty>0 and d.actual_price is not null
      ) t group by test_item""")
    per_item = cur.fetchall()
    tot_sales = sum(float(x[2] or 0) for x in per_item)
    tot_list = sum(float(x[3] or 0) for x in per_item)
    o["cmp_items"] = len(per_item)
    o["cmp_rows"] = sum(int(x[1]) for x in per_item)
    o["wavg_disc"] = round(100 * tot_sales / tot_list, 1) if tot_list else None
    o["median_disc"] = round(_median([100 * float(x[2]) / float(x[3]) for x in per_item if x[3]]) or 0, 1)
    # 分布桶（按项目数 + 销售额）
    defs = [("倒挂 >100%", 100, 1e9), ("70–100%", 70, 100), ("50–70%", 50, 70),
            ("30–50%", 30, 50), ("10–30%", 10, 30), ("极低 ≤10%", -1, 10)]
    bkt = {d[0]: [0, 0.0] for d in defs}
    dao_real, dao_err = [], 0
    for item, cnt, sales, lst, minr, maxr in per_item:
        if not lst:
            continue
        d = 100 * float(sales) / float(lst)
        for name, lo, hi in defs:
            if lo < d <= hi:
                bkt[name][0] += 1
                bkt[name][1] += float(sales)
                break
        if 105 < d <= 300:                 # 实收高于挂牌，待确认
            dao_real.append((item, int(cnt), round(d, 1), float(sales)))
        elif d > 300:                      # 多为单位口径不一致/匹配偏差，列入数据核查
            dao_err += 1
    o["buckets"] = [(n, bkt[n][0], round(bkt[n][1])) for n, _, _ in defs]
    o["daogua_full"] = sorted(dao_real, key=lambda x: -x[3])
    o["daogua"] = o["daogua_full"][:15]
    o["daogua_err"] = dao_err
    # 同项目折扣离散：只在"干净带"(实收>0、折扣 5%–300%)上算，剔退费负值/口径噪声
    cur.execute("""
      select test_item, count(*) cnt, round(100*min(r),1) mn, round(100*max(r),1) mx, round(sum(sales)) sales
      from (select d.test_item, d.actual_price sales, d.actual_price/nullif(a.auth_price*d.qty,0) r
            from jianyan_detail d join _ia a on d.test_item=a.test_item
            where not d.is_test and a.matched and a.auth_price is not null and d.qty>0 and d.actual_price>0) t
      where r between 0.05 and 3.0
      group by test_item having count(*) >= 20""")
    luan = [(it, int(c), mn, mx, round(float(mx) - float(mn), 1), float(s)) for it, c, mn, mx, s in cur.fetchall()]
    o["luan_full"] = sorted(luan, key=lambda x: -x[4])
    o["luanjia"] = o["luan_full"][:15]
    # 5) 未入册项目（项目册未收录、暂无挂牌价可对照 → 建议扩充收录）
    cur.execute("""select count(*), round(coalesce(sum(d.actual_price),0))
      from jianyan_detail d join _ia a on d.test_item=a.test_item
      where not d.is_test and a.matched=false""")
    o["wild_rows"], o["wild_sales"] = cur.fetchone()
    cur.execute(f"""
      select d.test_item, count(*) 条数, round(sum(d.actual_price)) 销售额
      from jianyan_detail d join _ia a on d.test_item=a.test_item
      where not d.is_test and a.matched=false and d.actual_price is not null
      group by d.test_item order by 销售额 desc nulls last limit {TOP_N}""")
    o["wild_full"] = cur.fetchall()
    o["wild_top"] = o["wild_full"][:15]
    return o


def _cell(v):
    return float(v) if isinstance(v, Decimal) else v


def _disp_width(v) -> int:
    s = "" if v is None else str(v)
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _add_sheet(wb, title: str, headers: list[str], rows) -> None:
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(title=title)
    ws.append(headers)
    bold = Font(bold=True)
    for c in ws[1]:
        c.font = bold
    for r in rows:
        ws.append([_cell(v) for v in r])
    for idx, header in enumerate(headers, 1):
        sample = [header] + [r[idx - 1] for r in rows[:80]]
        width = max(_disp_width(v) for v in sample) + 2
        ws.column_dimensions[get_column_letter(idx)].width = min(60, max(10, width))
    ws.freeze_panes = "A2"


def export_excel(o: dict) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    _add_sheet(wb, "折扣分布",
               ["折扣率区间", "项目数", "销售额(元)"],
               o["buckets"])
    _add_sheet(wb, "倒挂清单",
               ["项目", "条数", "折扣率(%)", "销售额(元)"],
               o["daogua_full"][:TOP_N])
    _add_sheet(wb, "离散TOP",
               ["项目", "条数", "最低折扣(%)", "最高折扣(%)", "跨度(pp)", "销售额(元)"],
               o["luan_full"][:TOP_N])
    _add_sheet(wb, "未入册项目清单",
               ["项目", "条数", "销售额(元)"],
               o["wild_full"][:TOP_N])
    path = _output_dir() / EXCEL_NAME
    wb.save(path)
    return path


def render(o: dict, elapsed_s: float) -> str:
    ni, rh, nh = o["n_items"], o["raw_hit"], o["norm_hit"]
    hit_pct = round(100 * nh / ni, 1) if ni else 0
    focus_note = ""
    try:
        if float(o["sales_hit_pct"] or 0) > hit_pct:
            focus_note = "（覆盖范围内集中了走量较大的项目）"
    except (TypeError, ValueError):
        pass
    L = ["# 价格折扣结构分析（req4 · 佰美实收 vs 陕西省挂牌价）\n",
         f"⏱ AI 用时 {elapsed_s:.1f} 秒（实测） · 同口径人工预计：{o['tot_rows']:,} 条明细逐项对照挂牌价人工不可行，通常只能抽样\n",
         "> 口径声明：实收价与省挂牌价的差异属于第三方检验的**正常批发折扣**，本分析只看折扣结构是否收敛，"
         "**不构成收入结论**。陕西省收费=医院向患者的零售挂牌价；佰美系外送第三方，实收为 B2B 批发价、天然低于挂牌。\n",
         "## 一、项目册覆盖情况（挂牌价目录匹配）",
         f"- 财务侧不同项目 **{ni:,}** 个",
         f"- 原始精确命中 {rh:,}（{round(100*rh/ni,1)}%）→ 名称归一治理后命中 {nh:,}（{hit_pct}%），净增 {nh-rh:,} 个",
         f"- **项目册覆盖范围内的销售额占比：{o['sales_hit_pct']}%**{focus_note}",
         f"- 未匹配项目 **{o['wild']:,}** 个，多为项目册尚未收录；命中项目中自主定价 {o['zizhu']:,} 个。"
         "建议扩充项目册收录，以扩大稽核覆盖面。\n",
         "## 二、折扣率总览（项目册覆盖范围内、有挂牌价）"]
    L.append(f"- 可比 {o['cmp_items']:,} 项目 / {o['cmp_rows']:,} 条，"
             f"**加权平均折扣率 {o['wavg_disc']}%**，项目**中位折扣率 {o['median_disc']}%**（中位数抗离群）")
    L.append("\n| 折扣率区间 | 项目数 | 销售额(元) |\n|---|---:|---:|")
    for name, c, s in o["buckets"]:
        L.append(f"| {name} | {c:,} | {s:,.0f} |")
    L.append("\n## 三、实收高于挂牌 TOP15（折扣率 105–300%，待确认）")
    L.append("| 项目 | 条数 | 折扣率 | 销售额(元) |\n|---|---:|---:|---:|")
    for r in o["daogua"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,.0f}% | {r[3]:,.0f} |")
    L.append(f"\n> 另有 **{o['daogua_err']}** 个项目折扣率 >300%，多为计量单位或名称匹配口径不一致，"
             "建议数据核查确认，不计入本节。")
    L.append("\n## 四、同项目折扣离散 TOP15（折扣跨度较大，建议复核定价口径；统计带 5–300%、≥20 单）")
    L.append("| 项目 | 条数 | 最低折扣 | 最高折扣 | 跨度(pp) | 销售额(元) |\n|---|---:|---:|---:|---:|---:|")
    for r in o["luanjia"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]}% | {r[3]}% | {r[4]:,.0f} | {r[5]:,.0f} |")
    L.append("\n## 五、未入册项目 TOP15（项目册未收录，暂无挂牌价可对照）")
    L.append("| 项目 | 条数 | 销售额(元) |\n|---|---:|---:|")
    for r in o["wild_top"]:
        L.append(f"| {r[0]} | {r[1]:,} | {r[2]:,.0f} |")
    L.append("\n> 口径：挂牌价默认取三级档（客户医院等级表待补）；名称归一匹配非 1:1，个别项目可能存在匹配偏差，"
             "倒挂与极端折扣建议先做数据核查。未入册项目需确认是「新项目未入册」还是「命名待规范」。")
    top_bucket = max(o["buckets"], key=lambda b: b[2]) if o["buckets"] else ("—", 0, 0)
    L.append("\n## 结论")
    L.append(f"**AI 已完成**：将 {o['tot_rows']:,} 条检验明细与省挂牌价目录自动对照（含名称归一治理），"
             f"完成 {o['cmp_items']:,} 个可比项目 / {o['cmp_rows']:,} 条明细的折扣率分布、倒挂与离散度全量测算，"
             f"并已导出明细清单《{EXCEL_NAME}》。")
    L.append(f"**值得关注**：加权平均折扣率 {o['wavg_disc']}% / 项目中位 {o['median_disc']}%，"
             f"销售额主要集中在「{top_bucket[0]}」区间；{len(o['daogua_full']):,} 个项目实收高于挂牌（待确认）；"
             f"{len(o['luan_full']):,} 个项目折扣跨度较大（建议复核）；"
             f"未入册项目 {o['wild']:,} 个（涉及 {o['wild_rows']:,} 条明细、销售额 ¥{o['wild_sales']:,.0f}）。"
             "以上均为中性陈述，不构成收入结论。")
    L.append("**建议下一步**：1) 扩充项目册收录（优先收录销售额较大的未入册项目），以扩大稽核覆盖面；"
             "2) 财务复核《挂牌价对照_折扣分布.xlsx》中「倒挂清单」与「离散TOP」两表；"
             "3) 补充客户医院等级表后，可按医院等级精确对档挂牌价。")
    return "\n".join(L)


def main() -> None:
    parse_args()
    t0 = time.monotonic()
    con = psycopg2.connect(_dsn())
    try:
        o = build(con)
    finally:
        con.rollback()  # 只读意图 + 丢弃临时表
        con.close()
    xlsx = export_excel(o)
    elapsed = time.monotonic() - t0
    print(render(o, elapsed))
    print(f"\n产物文件：{xlsx}")
    paths = [str(xlsx)]
    try:
        paths.append(xlsx.resolve().relative_to(SKILL_DIR.resolve()).as_posix())
    except ValueError:
        pass
    print(f"VANGO_SKILL_RESULT_JSON: {json.dumps({'artifacts': paths}, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
