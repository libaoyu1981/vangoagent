"""项目册治理（catalog_ingest）——把 10 sheet 脏项目册 → 干净「权威价目录」+「LIS 项目主数据」。

客户 2026-07-01 补发的《2026年项目册汇总（原项目册+外送+自免）》是权威价来源，但本身很脏：
合并表头、类目分隔行、「三级/二级/一级」三档价挤在一格（如 40/32/26）、多物价编码、自主定价、
分子/神免/外送各有不同版式。本脚本用 LLM 之外的确定性解析把它治成两张分析表，落 PG jianyan 库：
  · jianyan_price_authority  权威价目录（项目名/归一名/物价编码/三档价 或 单一指导/市场/外送价/方法/专业组）
  · jianyan_item_master      LIS 项目主数据（LIS ID / 项目名 / 归一名 / 实验分组）——用于项目归一 + 补专业组

归一名 norm_name 与财务侧（price_vs_authority）共用同一套，两边在"去脏前缀 + 小写 + 去空格"后相遇。
运行：uv run --with python-calamine python -m app.projects.jianyan.catalog_ingest [项目册.xlsx]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import psycopg2
from python_calamine import CalamineWorkbook

from vango_harness.config import load_config
from app.projects.jianyan.project import resolve_dsn

DEFAULT_XLSX = r"D:/vango/btw/20260629_佰美基因Agent/2026年项目册汇总（原项目册+外送+自免）.xlsx"

# --- 名称归一（catalog 与财务侧共用）：去机构/序号/时点前缀 + 小写 + 去空格 ---
_PAREN = re.compile(r"^\s*(（[^）]*）|\([^)]*\))")          # 前导括号组 如 (延大)
_SEQ = re.compile(r"^\s*\d+[.、]\s*")                        # 前导序号 01. / 1、
_LEAD_DIGIT = re.compile(r"^\s*0*\d{1,3}(?=[一-鿿])")  # 前导裸数字贴中文 如 01实体肿瘤
_TIMEPT = re.compile(r"^\s*\d+(?:\.\d+)?h", re.I)           # 时点 0.5h / 2h


def norm_name(s) -> str:
    s = ("" if s is None else str(s)).strip()
    prev = None
    while s and s != prev:  # 反复剥离叠加的脏前缀
        prev = s
        s = _PAREN.sub("", s)
        s = _SEQ.sub("", s)
        s = _TIMEPT.sub("", s)
        s = _LEAD_DIGIT.sub("", s)
    s = re.sub(r"\s+", "", s)
    return s.strip().lower()


def _num(s):
    m = re.findall(r"\d+(?:\.\d+)?", str(s or "").replace("／", "/"))
    return m


def parse_price(raw):
    """'40/32/26'→('tier',[40,32,26])；'354.0'→('single',354.0)；空/'/'→None。"""
    s = str(raw or "").strip()
    if not s or s in ("/", "-", "—", "无"):
        return None
    nums = _num(s)
    if "/" in s.replace("／", "/") and len(nums) >= 2:
        return ("tier", [float(x) for x in nums[:3]])
    if nums:
        return ("single", float(nums[0]))
    return None


def _cell(r, i):
    return "" if i is None or i >= len(r) or r[i] is None else str(r[i]).strip()


def _find_col(header, *keys):
    for i, c in enumerate(header):
        cs = str(c or "")
        if any(k in cs for k in keys):
            return i
    return None


def _header_row(rows):
    for i, r in enumerate(rows[:6]):
        joined = " ".join(str(c or "") for c in r)
        if ("项目名称" in joined or "检测项目" in joined or "外送项目" in joined) and (
            "收费" in joined or "指导价" in joined or "物价编码" in joined or "编码" in joined
        ):
            return i
    return 0


def parse_price_sheet(sheet_name, rows):
    """通用解析一张价目 sheet → list[dict]。跳过类目分隔行（无价无码）。"""
    hi = _header_row(rows)
    header = rows[hi]
    name_c = _find_col(header, "项目名称", "检测项目", "外送项目")
    code_c = _find_col(header, "物价编码", "项目编码")
    method_c = _find_col(header, "检测方法")
    org_c = _find_col(header, "外送机构")
    price_c = _find_col(header, "陕西省收费", "收费价", "市场指导价", "指导价", "收费")
    ph = str(header[price_c] or "") if price_c is not None else ""
    if "三级" in ph or "陕西省收费" in ph:
        ptype = "物价三档"
    elif "市场指导价" in ph:
        ptype = "市场指导价"
    elif "外送" in sheet_name or org_c is not None:
        ptype = "外送收费价"
    elif "指导价" in ph:
        ptype = "指导价"
    else:
        ptype = "其他"
    group = sheet_name.replace("检测项目", "").replace("项目表", "").replace("项目", "").strip() or sheet_name

    out = []
    for r in rows[hi + 1:]:
        name = _cell(r, name_c)
        if not name:
            continue
        code = _cell(r, code_c)
        price = parse_price(_cell(r, price_c)) if price_c is not None else None
        # 类目分隔行 / 空行：无价 且 无有效码 → 丢
        code_ok = bool(re.search(r"\d", code)) or "自主定价" in code
        if price is None and not code_ok:
            continue
        row = {
            "source_sheet": sheet_name,
            "outsource_org": _cell(r, org_c) or None,
            "item_name_raw": name,
            "item_name_norm": norm_name(name),
            "price_code": code or None,
            "price_type": "自主定价" if ("自主定价" in code and price is None) else ptype,
            "price_l3": None, "price_l2": None, "price_l1": None, "price_single": None,
            "method": _cell(r, method_c) or None,
            "prof_group": (_cell(r, org_c) or group) if org_c is not None else group,
        }
        if price and price[0] == "tier":
            t = price[1] + [None, None, None]
            row["price_l3"], row["price_l2"], row["price_l1"] = t[0], t[1], t[2]
        elif price and price[0] == "single":
            row["price_single"] = price[1]
            if row["price_type"] == "物价三档":  # 单值落在三档表里→当自主定价
                row["price_type"] = "自主定价"
        out.append(row)
    return out


def parse_lis_master(rows):
    header = rows[0]
    id_c = _find_col(header, "ID")
    name_c = _find_col(header, "项目名称")
    grp_c = _find_col(header, "实验分组", "专业组")
    seq_c = _find_col(header, "序号")
    out = []
    for r in rows[1:]:
        name = _cell(r, name_c)
        lid = _cell(r, id_c)
        if not name and not lid:
            continue
        out.append({
            "seq": _cell(r, seq_c) or None, "lis_id": lid or None,
            "item_name_raw": name, "item_name_norm": norm_name(name),
            "prof_group": _cell(r, grp_c) or None,
        })
    return out


def build(xlsx: str):
    wb = CalamineWorkbook.from_path(xlsx)
    price_rows, master_rows = [], []
    for sn in wb.sheet_names:
        rows = wb.get_sheet_by_name(sn).to_python()
        if "LIS" in sn:
            master_rows = parse_lis_master(rows)
        elif "设计要求" in sn or len(rows) < 3:
            continue
        else:
            price_rows.extend(parse_price_sheet(sn, rows))
    return price_rows, master_rows


DDL = """
drop table if exists jianyan_price_authority;
create table jianyan_price_authority(
  id serial primary key, source_sheet text, outsource_org text,
  item_name_raw text, item_name_norm text, price_code text, price_type text,
  price_l3 numeric, price_l2 numeric, price_l1 numeric, price_single numeric,
  method text, prof_group text);
create index on jianyan_price_authority(item_name_norm);
drop table if exists jianyan_item_master;
create table jianyan_item_master(
  id serial primary key, seq text, lis_id text,
  item_name_raw text, item_name_norm text, prof_group text);
create index on jianyan_item_master(item_name_norm);
"""

_PA_COLS = ["source_sheet", "outsource_org", "item_name_raw", "item_name_norm", "price_code",
            "price_type", "price_l3", "price_l2", "price_l1", "price_single", "method", "prof_group"]
_IM_COLS = ["seq", "lis_id", "item_name_raw", "item_name_norm", "prof_group"]


def load_pg(dsn, price_rows, master_rows):
    con = psycopg2.connect(dsn)
    try:
        con.autocommit = False
        cur = con.cursor()
        cur.execute(DDL)
        cur.executemany(
            f"insert into jianyan_price_authority({','.join(_PA_COLS)}) values ({','.join(['%s'] * len(_PA_COLS))})",
            [[r[c] for c in _PA_COLS] for r in price_rows])
        cur.executemany(
            f"insert into jianyan_item_master({','.join(_IM_COLS)}) values ({','.join(['%s'] * len(_IM_COLS))})",
            [[r[c] for c in _IM_COLS] for r in master_rows])
        con.commit()
    finally:
        con.close()


def summary(price_rows, master_rows) -> str:
    from collections import Counter
    by_sheet = Counter(r["source_sheet"] for r in price_rows)
    by_type = Counter(r["price_type"] for r in price_rows)
    tiered = sum(1 for r in price_rows if r["price_l3"] is not None)
    single = sum(1 for r in price_rows if r["price_single"] is not None)
    unpriced = sum(1 for r in price_rows if r["price_l3"] is None and r["price_single"] is None)
    L = [f"# 项目册治理结果",
         f"权威价目录：**{len(price_rows)}** 条 ｜ LIS 项目主数据：**{len(master_rows)}** 条\n",
         "## 价目按 sheet"]
    for k, v in by_sheet.most_common():
        L.append(f"- {k}: {v}")
    L.append("\n## 价格类型分布")
    for k, v in by_type.most_common():
        L.append(f"- {k}: {v}")
    L.append(f"\n三档价 {tiered} ｜ 单一价 {single} ｜ 无价(待人工) {unpriced}")
    L.append("\n## 归一样例（原名 → 归一）")
    for r in price_rows[:6]:
        L.append(f"- {r['item_name_raw']}  →  {r['item_name_norm']}  [{r['price_type']} "
                 f"{r['price_l3'] or r['price_single'] or '—'}]")
    return "\n".join(L)


def main():
    xlsx = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_XLSX
    if not Path(xlsx).is_file():
        raise SystemExit(f"项目册 xlsx 不存在：{xlsx}")
    price_rows, master_rows = build(xlsx)
    dsn = resolve_dsn(load_config())
    load_pg(dsn, price_rows, master_rows)
    print(summary(price_rows, master_rows))


if __name__ == "__main__":
    main()
