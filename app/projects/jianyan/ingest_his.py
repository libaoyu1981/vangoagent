"""门诊/住院单 HIS 收费明细入库（ingest_his）——PII 脱敏后落 jianyan_his_charge，供 reconcile_his 对账。

⚠️ 硬 PII 一律剔除，绝不入库：患者姓名 / 身份证号 / 联系电话 / 年龄 / 性别 / 诊断 / 医生。
   只保留项目级对账必需列（项目/代码/单价/数量/金额/科室/执行科室/医保类别/日期/就诊序号）。
就诊序号(门诊号/住院号)非姓名/身份证，仅用于计 distinct 就诊数、量。
运行：uv run --with python-calamine python -m app.projects.jianyan.ingest_his
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import psycopg2
from python_calamine import CalamineWorkbook

from vango_harness.config import load_config
from app.projects.jianyan.project import resolve_dsn
from app.projects.jianyan.catalog_ingest import norm_name

DIR = Path(r"D:/vango/btw/20260629_佰美基因Agent")
# (来源, 文件名, 日期列, 就诊号列)
FILES = [
    ("门诊", "1、门诊单项目查询.xlsx", "收费日期", "门诊号"),
    ("住院", "2、住院单项目明细.xlsx", "结算时间", "住院号"),
]
# 保留列（PII 安全）：目标字段 → 源表头
KEEP = {
    "item_name": "项目名称", "item_code": "项目代码", "stat_cat": "统计分类",
    "unit_price": "单价", "qty": "数量", "unit": "单位", "amount": "金额",
    "dept": "科室", "exec_dept": "执行科室", "insurance": "医保类别",
}
# 明确丢弃（硬 PII / 非分析必需）——留作审计记录
DROPPED = ["患者姓名", "身份证号", "联系电话", "年龄", "性别", "门诊诊断", "出院诊断", "医生",
           "入院日期", "出院日期", "在院天数", "记账时间", "执行日期"]


def _num(v):
    m = re.findall(r"-?\d+(?:\.\d+)?", str(v or ""))
    return float(m[0]) if m else None


def _header_row(rows):
    for i, r in enumerate(rows[:6]):
        if any("项目名称" in str(c or "") for c in r):
            return i
    return 0


def read_rows():
    out = []
    for src, fn, date_col, visit_col in FILES:
        p = DIR / fn
        wb = CalamineWorkbook.from_path(str(p))
        rows = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
        hi = _header_row(rows)
        header = [str(c or "").strip() for c in rows[hi]]
        idx = {h: i for i, h in enumerate(header)}

        def g(r, col):
            i = idx.get(col)
            return str(r[i]).strip() if (i is not None and i < len(r) and r[i] is not None) else ""

        for r in rows[hi + 1:]:
            name = g(r, "项目名称")
            if not name:
                continue
            rec = {k: (g(r, col) or None) for k, col in KEEP.items()}
            rec["source"] = src
            rec["item_name_norm"] = norm_name(name)
            rec["unit_price"] = _num(rec["unit_price"])
            rec["qty"] = _num(rec["qty"])
            rec["amount"] = _num(rec["amount"])
            rec["charge_date"] = g(r, date_col) or None
            rec["visit_no"] = g(r, visit_col) or None
            out.append(rec)
    return out


DDL = """
drop table if exists jianyan_his_charge;
create table jianyan_his_charge(
  id serial primary key, source text, item_name text, item_name_norm text,
  item_code text, stat_cat text, unit_price numeric, qty numeric, unit text,
  amount numeric, dept text, exec_dept text, insurance text,
  charge_date text, visit_no text);
create index on jianyan_his_charge(item_name_norm);
create index on jianyan_his_charge(source);
"""
COLS = ["source", "item_name", "item_name_norm", "item_code", "stat_cat", "unit_price", "qty",
        "unit", "amount", "dept", "exec_dept", "insurance", "charge_date", "visit_no"]


def main():
    recs = read_rows()
    con = psycopg2.connect(resolve_dsn(load_config()))
    try:
        cur = con.cursor()
        cur.execute(DDL)
        cur.executemany(
            f"insert into jianyan_his_charge({','.join(COLS)}) values ({','.join(['%s'] * len(COLS))})",
            [[r.get(c) for c in COLS] for r in recs])
        con.commit()
    finally:
        con.close()
    by_src = Counter(r["source"] for r in recs)
    print(f"loaded jianyan_his_charge: {len(recs)} 行 {dict(by_src)}")
    print(f"PII 已剔除（未入库）：{', '.join(DROPPED)}")


if __name__ == "__main__":
    main()
