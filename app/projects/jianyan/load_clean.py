"""检验经营分析 · 数据准备（load_clean）——佰美/西安区检 POC 第一步。

把客户导出的 ~195 万行"财务标本检验明细"（269MB xlsx，2 sheet，sheet2 表头丢失）
一次性读入 → 确定性清洗（修表头/剔测试数据/归一年龄/数值化价格/标异常/派生时间维度）
→ 落 PG `jianyan` 库 detail 表，供后续看板/毛利/价格稽核/对账各分析脚本秒级查询。

守 vangoagent 边界：清洗全是确定性代码，不靠模型。运行：
  python -m app.projects.jianyan.load_clean  [xlsx路径]
"""
from __future__ import annotations

import io
import re
import sys
import time
from pathlib import Path

import pandas as pd
import psycopg2

from vango_harness.config import load_config

# 中文列 → 英文 snake_case（sheet1 的 36 列顺序）
COLS = [
    "detail_id", "customer_name", "customer_type", "customer_category", "submit_unit",
    "contract_entity", "outsource_type", "detail_type", "detail_source_note", "adjust_reason",
    "data_source", "apply_no", "barcode", "ward", "apply_dept", "apply_doctor",
    "patient_category", "patient_name", "gender", "age_raw", "test_item", "item_type",
    "standard_price", "contract_price", "qty", "receivable_price", "actual_price",
    "operate_dept", "lab_dept", "income_category", "apply_time", "collect_time",
    "receive_time", "report_time", "billed", "report_published",
]
NUM_COLS = ["standard_price", "contract_price", "qty", "receivable_price", "actual_price"]
TIME_COLS = ["apply_time", "collect_time", "receive_time", "report_time"]

DDL = """
drop table if exists jianyan_detail;
create table jianyan_detail(
  id            bigserial primary key,
  tenant_id     text default 'jianyan',
  project       text default 'jianyan',
  detail_id     text, customer_name text, customer_type text, customer_category text,
  submit_unit   text, contract_entity text, outsource_type text, detail_type text,
  detail_source_note text, adjust_reason text, data_source text, apply_no text, barcode text,
  ward text, apply_dept text, apply_doctor text, patient_category text, patient_name text,
  gender text, age_raw text, age int, test_item text, item_type text,
  standard_price numeric, contract_price numeric, qty numeric, receivable_price numeric,
  actual_price  numeric, operate_dept text, lab_dept text, income_category text,
  apply_time timestamp, collect_time timestamp, report_time timestamp,
  billed text, report_published text,
  is_test boolean, ym text, iso_week text,
  expected_price numeric, price_gap numeric
);
"""
# 入库列顺序（与下方清洗后的 df 对齐；receive_time 整列空，不入库）
DB_COLS = [
    "detail_id", "customer_name", "customer_type", "customer_category", "submit_unit",
    "contract_entity", "outsource_type", "detail_type", "detail_source_note", "adjust_reason",
    "data_source", "apply_no", "barcode", "ward", "apply_dept", "apply_doctor",
    "patient_category", "patient_name", "gender", "age_raw", "age", "test_item", "item_type",
    "standard_price", "contract_price", "qty", "receivable_price", "actual_price",
    "operate_dept", "lab_dept", "income_category", "apply_time", "collect_time", "report_time",
    "billed", "report_published", "is_test", "ym", "iso_week", "expected_price", "price_gap",
]


def resolve_dsn(cfg: dict) -> str:
    jc = cfg.get("jianyan") or {}
    if jc.get("pg_dsn"):
        return jc["pg_dsn"]
    return re.sub(r"/[^/?]+(\?|$)", "/jianyan\\1", cfg["biao"]["pg_dsn"])


def _dbname(dsn: str) -> str:
    m = re.search(r"/([^/?]+)(\?|$)", dsn)
    return m.group(1) if m else "jianyan"


def _age(v) -> int | None:
    m = re.search(r"\d+", str(v) if v is not None else "")
    if not m:
        return None
    n = int(m.group())
    return n if 0 <= n <= 130 else None


def read_and_clean(xlsx: str) -> tuple[pd.DataFrame, dict]:
    t0 = time.time()
    s1 = pd.read_excel(xlsx, sheet_name=0, engine="calamine", dtype=str)
    s2 = pd.read_excel(xlsx, sheet_name=1, engine="calamine", dtype=str, header=None)  # sheet2 表头丢失→无表头全读
    s1.columns = COLS
    s2 = s2.iloc[:, : len(COLS)]
    s2.columns = COLS
    df = pd.concat([s1, s2], ignore_index=True)
    raw_n = len(df)
    print(f"[读取] 两 sheet 合计 {raw_n:,} 行，耗时 {time.time()-t0:.0f}s", flush=True)

    for c in NUM_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in TIME_COLS:
        df[c] = pd.to_datetime(df[c], errors="coerce")
    df["age"] = df["age_raw"].map(_age).astype("Int64")  # 可空整型：空值→<NA>，避免 to_csv 写成 "56.0"

    # 测试数据标记（检验项目/医生=测试，或调帐原因含测试）
    tt = df["test_item"].fillna("").str.strip().eq("测试")
    td = df["apply_doctor"].fillna("").str.strip().eq("测试")
    ta = df["adjust_reason"].fillna("").str.contains("测试")
    df["is_test"] = tt | td | ta

    # 派生时间维度 + 价格勾稽（应收 ≈ 合同价×数量）
    df["ym"] = df["apply_time"].dt.strftime("%Y-%m")
    df["iso_week"] = df["apply_time"].dt.strftime("%G-W%V")
    df["expected_price"] = (df["contract_price"] * df["qty"]).round(4)
    df["price_gap"] = (df["actual_price"] - df["expected_price"]).round(4)

    stats = {
        "raw_rows": raw_n,
        "test_rows": int(df["is_test"].sum()),
        "date_min": str(df["apply_time"].min()),
        "date_max": str(df["apply_time"].max()),
        "customers": int(df["customer_name"].nunique()),
        "items": int(df["test_item"].nunique()),
        "income_cats": sorted(x for x in df["income_category"].dropna().unique()),
        "actual_gt_5000": int((df["actual_price"] > 5000).sum()),
        "price_gap_nonzero": int((df["price_gap"].abs() > 0.01).sum()),
        "std_price_zero": int((df["standard_price"] == 0).sum()),
    }
    return df, stats


def ensure_db(cfg: dict, dsn: str) -> None:
    admin = re.sub(r"/[^/?]+(\?|$)", "/postgres\\1", cfg["biao"]["pg_dsn"])
    con = psycopg2.connect(admin)
    con.autocommit = True
    try:
        cur = con.cursor()
        cur.execute("select 1 from pg_database where datname=%s", (_dbname(dsn),))
        if not cur.fetchone():
            cur.execute(f'create database "{_dbname(dsn)}"')
            print(f"[库] 已创建 {_dbname(dsn)}", flush=True)
    finally:
        con.close()


def load_pg(df: pd.DataFrame, dsn: str) -> int:
    con = psycopg2.connect(dsn)
    con.autocommit = True
    try:
        cur = con.cursor()
        for stmt in DDL.strip().split(";"):
            if stmt.strip():
                cur.execute(stmt)
        buf = io.StringIO()
        df[DB_COLS].to_csv(buf, index=False, header=False, na_rep="")
        buf.seek(0)
        t0 = time.time()
        cur.copy_expert(
            f"copy jianyan_detail ({','.join(DB_COLS)}) from stdin with (format csv, null '')", buf)
        cur.execute("create index if not exists idx_jd_apply on jianyan_detail(apply_time)")
        cur.execute("create index if not exists idx_jd_cust on jianyan_detail(customer_name)")
        cur.execute("create index if not exists idx_jd_item on jianyan_detail(test_item)")
        cur.execute("select count(*) from jianyan_detail")
        n = cur.fetchone()[0]
        print(f"[入库] {n:,} 行，COPY+索引耗时 {time.time()-t0:.0f}s", flush=True)
        return n
    finally:
        con.close()


def main() -> None:
    xlsx = sys.argv[1] if len(sys.argv) > 1 else str(
        Path.home() / "Desktop" / "财务标本数据导出.xlsx")
    cfg = load_config()
    dsn = resolve_dsn(cfg)
    df, stats = read_and_clean(xlsx)
    ensure_db(cfg, dsn)
    load_pg(df, dsn)
    print("\n===== 清洗小结 =====")
    for k, v in stats.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
