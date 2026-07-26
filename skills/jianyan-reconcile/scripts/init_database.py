"""Initialize the jianyan analysis database from ArkClaw/OpenClaw input Excel files.

Expected files under /root/.openclaw/workspace/input:
  1、门诊单项目查询.xlsx
  2、住院单项目明细.xlsx
  2026年项目册汇总（原项目册+外送+自免）.xlsx
  20260630_财务标本数据导出.xlsx

The script is idempotent: if all required jianyan tables already exist and contain data,
it prints the current state and exits without re-importing.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from _jianyan_runtime import INPUT_DIR, OUTPUT_DIR, dsn, ensure_package, redact_dsn

DETAIL_COLS = [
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
DB_COLS = [
    "detail_id", "customer_name", "customer_type", "customer_category", "submit_unit",
    "contract_entity", "outsource_type", "detail_type", "detail_source_note", "adjust_reason",
    "data_source", "apply_no", "barcode", "ward", "apply_dept", "apply_doctor",
    "patient_category", "patient_name", "gender", "age_raw", "age", "test_item", "item_type",
    "standard_price", "contract_price", "qty", "receivable_price", "actual_price",
    "operate_dept", "lab_dept", "income_category", "apply_time", "collect_time", "report_time",
    "billed", "report_published", "is_test", "ym", "iso_week", "expected_price", "price_gap",
]
DETAIL_DDL = """
drop table if exists jianyan_detail;
create table jianyan_detail(
  id bigserial primary key,
  tenant_id text default 'jianyan',
  project text default 'jianyan',
  detail_id text, customer_name text, customer_type text, customer_category text,
  submit_unit text, contract_entity text, outsource_type text, detail_type text,
  detail_source_note text, adjust_reason text, data_source text, apply_no text, barcode text,
  ward text, apply_dept text, apply_doctor text, patient_category text, patient_name text,
  gender text, age_raw text, age int, test_item text, item_type text,
  standard_price numeric, contract_price numeric, qty numeric, receivable_price numeric,
  actual_price numeric, operate_dept text, lab_dept text, income_category text,
  apply_time timestamp, collect_time timestamp, report_time timestamp,
  billed text, report_published text,
  is_test boolean, ym text, iso_week text,
  expected_price numeric, price_gap numeric
);
"""
CATALOG_DDL = """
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
HIS_DDL = """
drop table if exists jianyan_his_charge;
create table jianyan_his_charge(
  id serial primary key, source text, item_name text, item_name_norm text,
  item_code text, stat_cat text, unit_price numeric, qty numeric, unit text,
  amount numeric, dept text, exec_dept text, insurance text,
  charge_date text, visit_no text);
create index on jianyan_his_charge(item_name_norm);
create index on jianyan_his_charge(source);
"""
STATE_DDL = """
create table if not exists jianyan_init_state(
  id serial primary key,
  initialized_at timestamp default now(),
  detail_file text,
  catalog_file text,
  outpatient_file text,
  inpatient_file text,
  file_sha256 jsonb,
  detail_rows bigint,
  price_rows bigint,
  master_rows bigint,
  his_rows bigint
);
"""
PA_COLS = ["source_sheet", "outsource_org", "item_name_raw", "item_name_norm", "price_code",
           "price_type", "price_l3", "price_l2", "price_l1", "price_single", "method", "prof_group"]
IM_COLS = ["seq", "lis_id", "item_name_raw", "item_name_norm", "prof_group"]
HIS_COLS = ["source", "item_name", "item_name_norm", "item_code", "stat_cat", "unit_price", "qty",
            "unit", "amount", "dept", "exec_dept", "insurance", "charge_date", "visit_no"]
HIS_KEEP = {
    "item_name": "项目名称", "item_code": "项目代码", "stat_cat": "统计分类",
    "unit_price": "单价", "qty": "数量", "unit": "单位", "amount": "金额",
    "dept": "科室", "exec_dept": "执行科室", "insurance": "医保类别",
}
PII_DROPPED = ["患者姓名", "身份证号", "联系电话", "年龄", "性别", "门诊诊断", "出院诊断", "医生",
               "入院日期", "出院日期", "在院天数", "记账时间", "执行日期"]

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


def ensure_python_deps() -> None:
    ensure_package("psycopg2", "psycopg2-binary")
    ensure_package("pandas")
    ensure_package("python_calamine", "python-calamine")


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _dbname(pg_dsn: str) -> str:
    parts = urlsplit(pg_dsn)
    db = parts.path.lstrip("/")
    return db or "jianyan"


def _with_db(pg_dsn: str, db_name: str) -> str:
    parts = urlsplit(pg_dsn)
    return urlunsplit((parts.scheme, parts.netloc, "/" + db_name, parts.query, parts.fragment))


def _is_local(pg_dsn: str) -> bool:
    host = urlsplit(pg_dsn).hostname or ""
    return host in ("", "localhost", "127.0.0.1", "::1")


def install_local_postgres_if_possible() -> None:
    if not _is_local(dsn()):
        return
    if shutil.which("psql") and shutil.which("pg_isready"):
        return
    if not shutil.which("apt-get"):
        return
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return
    print("[数据库] 未发现 PostgreSQL，尝试 apt-get 安装 postgresql...", flush=True)
    _run(["apt-get", "update"])
    _run(["apt-get", "install", "-y", "postgresql", "postgresql-contrib"])


def start_local_postgres_if_possible() -> None:
    if not _is_local(dsn()):
        return
    if shutil.which("pg_ctlcluster"):
        version_dirs = sorted(Path("/etc/postgresql").glob("*")) if Path("/etc/postgresql").exists() else []
        for v in version_dirs:
            if (v / "main").exists():
                _run(["pg_ctlcluster", v.name, "main", "start"], check=False)
                break
    if shutil.which("service"):
        _run(["service", "postgresql", "start"], check=False)
    if shutil.which("runuser"):
        _run(["runuser", "-u", "postgres", "--", "psql", "-c",
              "alter user postgres with password 'postgres';"], check=False)


def ensure_database(pg_dsn: str):
    import psycopg2
    from psycopg2 import OperationalError

    install_local_postgres_if_possible()
    start_local_postgres_if_possible()
    db_name = _dbname(pg_dsn)
    try:
        return psycopg2.connect(pg_dsn)
    except OperationalError:
        pass
    admin = _with_db(pg_dsn, "postgres")
    try:
        con = psycopg2.connect(admin)
    except OperationalError as exc:
        raise SystemExit(
            "无法连接 PostgreSQL。请设置 JIANYAN_DSN，或在 ArkClaw 环境允许安装/启动本地 PostgreSQL。\n"
            f"当前 DSN: {redact_dsn(pg_dsn)}\n原始错误: {exc}"
        ) from exc
    con.autocommit = True
    try:
        cur = con.cursor()
        cur.execute("select 1 from pg_database where datname=%s", (db_name,))
        if not cur.fetchone():
            cur.execute(f'create database "{db_name}"')
            print(f"[数据库] 已创建 {db_name}", flush=True)
    finally:
        con.close()
    return psycopg2.connect(pg_dsn)


def table_count(cur, table: str) -> int | None:
    cur.execute("select to_regclass(%s)", (table,))
    if cur.fetchone()[0] is None:
        return None
    cur.execute(f"select count(*) from {table}")
    return int(cur.fetchone()[0] or 0)


def already_initialized(con) -> tuple[bool, dict[str, int | None]]:
    cur = con.cursor()
    counts = {t: table_count(cur, t) for t in (
        "jianyan_detail", "jianyan_price_authority", "jianyan_item_master", "jianyan_his_charge"
    )}
    ok = all(v is not None and v > 0 for v in counts.values())
    return ok, counts


def _norm_file_name(p: Path) -> str:
    return p.name.replace(" ", "").replace("　", "").lower()


def _xlsx_candidates(root: Path) -> list[Path]:
    if not root.exists():
        return []
    direct = sorted(root.glob("*.xlsx"))
    if direct:
        return direct
    return sorted(root.rglob("*.xlsx"))


def find_input_files(root: Path) -> dict[str, Path]:
    files = _xlsx_candidates(root)
    by_norm = {_norm_file_name(p): p for p in files}

    def exact_or_match(exact: str, pred) -> Path | None:
        hit = by_norm.get(exact.replace(" ", "").lower())
        if hit:
            return hit
        hits = [p for p in files if pred(_norm_file_name(p))]
        return sorted(hits, key=lambda x: len(str(x)))[0] if hits else None

    found = {
        "outpatient": exact_or_match("1、门诊单项目查询.xlsx", lambda n: "门诊" in n and "项目" in n),
        "inpatient": exact_or_match("2、住院单项目明细.xlsx", lambda n: "住院" in n and "项目" in n),
        "catalog": exact_or_match("2026年项目册汇总（原项目册+外送+自免）.xlsx",
                                  lambda n: "项目册" in n and "汇总" in n),
        "detail": exact_or_match("20260630_财务标本数据导出.xlsx",
                                 lambda n: "财务" in n and "标本" in n and "导出" in n),
    }
    missing = [k for k, v in found.items() if v is None]
    if missing:
        seen = "\n".join(f"- {p.name}" for p in files[:30]) or "(未发现 xlsx)"
        raise SystemExit(
            "初始化缺少必要 Excel 文件。\n"
            f"输入目录: {root}\n"
            f"缺失: {', '.join(missing)}\n"
            "需要四个文件：1、门诊单项目查询.xlsx；2、住院单项目明细.xlsx；"
            "2026年项目册汇总（原项目册+外送+自免）.xlsx；20260630_财务标本数据导出.xlsx\n"
            f"当前发现:\n{seen}"
        )
    return {k: v for k, v in found.items() if v is not None}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _age(v) -> int | None:
    m = re.search(r"\d+", str(v) if v is not None else "")
    if not m:
        return None
    n = int(m.group())
    return n if 0 <= n <= 130 else None


def load_detail(con, xlsx: Path) -> tuple[int, dict]:
    import pandas as pd

    t0 = time.time()
    print(f"[财务明细] 读取 {xlsx.name}", flush=True)
    s1 = pd.read_excel(xlsx, sheet_name=0, engine="calamine", dtype=str)
    s2 = pd.read_excel(xlsx, sheet_name=1, engine="calamine", dtype=str, header=None)
    s1.columns = DETAIL_COLS
    s2 = s2.iloc[:, : len(DETAIL_COLS)]
    s2.columns = DETAIL_COLS
    df = pd.concat([s1, s2], ignore_index=True)
    raw_n = len(df)
    for c in NUM_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in TIME_COLS:
        df[c] = pd.to_datetime(df[c], errors="coerce")
    df["age"] = df["age_raw"].map(_age).astype("Int64")
    df["is_test"] = (
        df["test_item"].fillna("").str.strip().eq("测试")
        | df["apply_doctor"].fillna("").str.strip().eq("测试")
        | df["adjust_reason"].fillna("").str.contains("测试")
    )
    df["ym"] = df["apply_time"].dt.strftime("%Y-%m")
    df["iso_week"] = df["apply_time"].dt.strftime("%G-W%V")
    df["expected_price"] = (df["contract_price"] * df["qty"]).round(4)
    df["price_gap"] = (df["actual_price"] - df["expected_price"]).round(4)
    cur = con.cursor()
    for stmt in DETAIL_DDL.strip().split(";"):
        if stmt.strip():
            cur.execute(stmt)
    buf = io.StringIO()
    df[DB_COLS].to_csv(buf, index=False, header=False, na_rep="")
    buf.seek(0)
    cur.copy_expert(
        f"copy jianyan_detail ({','.join(DB_COLS)}) from stdin with (format csv, null '')",
        buf,
    )
    cur.execute("create index if not exists idx_jd_apply on jianyan_detail(apply_time)")
    cur.execute("create index if not exists idx_jd_cust on jianyan_detail(customer_name)")
    cur.execute("create index if not exists idx_jd_item on jianyan_detail(test_item)")
    cur.execute("analyze jianyan_detail")
    cur.execute("select count(*) from jianyan_detail")
    n = int(cur.fetchone()[0])
    stats = {
        "raw_rows": raw_n,
        "test_rows": int(df["is_test"].sum()),
        "customers": int(df["customer_name"].nunique()),
        "items": int(df["test_item"].nunique()),
        "seconds": round(time.time() - t0),
    }
    return n, stats


def _num_values(s):
    return re.findall(r"\d+(?:\.\d+)?", str(s or "").replace("／", "/"))


def parse_price(raw):
    s = str(raw or "").strip()
    if not s or s in ("/", "-", "—", "无"):
        return None
    nums = _num_values(s)
    if "/" in s.replace("／", "/") and len(nums) >= 2:
        return ("tier", [float(x) for x in nums[:3]])
    if nums:
        return ("single", float(nums[0]))
    return None


def _cell(row, idx):
    return "" if idx is None or idx >= len(row) or row[idx] is None else str(row[idx]).strip()


def _find_col(header, *keys):
    for i, c in enumerate(header):
        text = str(c or "")
        if any(k in text for k in keys):
            return i
    return None


def _catalog_header_row(rows):
    for i, r in enumerate(rows[:6]):
        joined = " ".join(str(c or "") for c in r)
        if ("项目名称" in joined or "检测项目" in joined or "外送项目" in joined) and (
            "收费" in joined or "指导价" in joined or "物价编码" in joined or "编码" in joined
        ):
            return i
    return 0


def parse_price_sheet(sheet_name, rows):
    hi = _catalog_header_row(rows)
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
    for row in rows[hi + 1:]:
        name = _cell(row, name_c)
        if not name:
            continue
        code = _cell(row, code_c)
        price = parse_price(_cell(row, price_c)) if price_c is not None else None
        code_ok = bool(re.search(r"\d", code)) or "自主定价" in code
        if price is None and not code_ok:
            continue
        rec = {
            "source_sheet": sheet_name,
            "outsource_org": _cell(row, org_c) or None,
            "item_name_raw": name,
            "item_name_norm": norm_name(name),
            "price_code": code or None,
            "price_type": "自主定价" if ("自主定价" in code and price is None) else ptype,
            "price_l3": None, "price_l2": None, "price_l1": None, "price_single": None,
            "method": _cell(row, method_c) or None,
            "prof_group": (_cell(row, org_c) or group) if org_c is not None else group,
        }
        if price and price[0] == "tier":
            tiers = price[1] + [None, None, None]
            rec["price_l3"], rec["price_l2"], rec["price_l1"] = tiers[0], tiers[1], tiers[2]
        elif price and price[0] == "single":
            rec["price_single"] = price[1]
            if rec["price_type"] == "物价三档":
                rec["price_type"] = "自主定价"
        out.append(rec)
    return out


def parse_lis_master(rows):
    header = rows[0]
    id_c = _find_col(header, "ID")
    name_c = _find_col(header, "项目名称")
    grp_c = _find_col(header, "实验分组", "专业组")
    seq_c = _find_col(header, "序号")
    out = []
    for row in rows[1:]:
        name = _cell(row, name_c)
        lis_id = _cell(row, id_c)
        if not name and not lis_id:
            continue
        out.append({
            "seq": _cell(row, seq_c) or None,
            "lis_id": lis_id or None,
            "item_name_raw": name,
            "item_name_norm": norm_name(name),
            "prof_group": _cell(row, grp_c) or None,
        })
    return out


def load_catalog(con, xlsx: Path) -> tuple[int, int, dict]:
    from python_calamine import CalamineWorkbook

    print(f"[项目册] 读取 {xlsx.name}", flush=True)
    wb = CalamineWorkbook.from_path(str(xlsx))
    price_rows, master_rows = [], []
    for sheet in wb.sheet_names:
        rows = wb.get_sheet_by_name(sheet).to_python()
        if "LIS" in sheet:
            master_rows = parse_lis_master(rows)
        elif "设计要求" in sheet or len(rows) < 3:
            continue
        else:
            price_rows.extend(parse_price_sheet(sheet, rows))
    cur = con.cursor()
    cur.execute(CATALOG_DDL)
    cur.executemany(
        f"insert into jianyan_price_authority({','.join(PA_COLS)}) values ({','.join(['%s'] * len(PA_COLS))})",
        [[row[c] for c in PA_COLS] for row in price_rows],
    )
    cur.executemany(
        f"insert into jianyan_item_master({','.join(IM_COLS)}) values ({','.join(['%s'] * len(IM_COLS))})",
        [[row[c] for c in IM_COLS] for row in master_rows],
    )
    stats = {
        "sheets": dict(Counter(row["source_sheet"] for row in price_rows)),
        "price_types": dict(Counter(row["price_type"] for row in price_rows)),
    }
    return len(price_rows), len(master_rows), stats


def _num(v):
    m = re.findall(r"-?\d+(?:\.\d+)?", str(v or ""))
    return float(m[0]) if m else None


def _his_header_row(rows):
    for i, row in enumerate(rows[:6]):
        if any("项目名称" in str(c or "") for c in row):
            return i
    return 0


def read_his_rows(files: dict[str, Path]) -> list[dict]:
    from python_calamine import CalamineWorkbook

    specs = [
        ("门诊", files["outpatient"], "收费日期", "门诊号"),
        ("住院", files["inpatient"], "结算时间", "住院号"),
    ]
    out = []
    for source, path, date_col, visit_col in specs:
        print(f"[HIS] 读取 {path.name}", flush=True)
        wb = CalamineWorkbook.from_path(str(path))
        rows = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
        hi = _his_header_row(rows)
        header = [str(c or "").strip() for c in rows[hi]]
        idx = {h: i for i, h in enumerate(header)}

        def get(row, col):
            i = idx.get(col)
            return str(row[i]).strip() if (i is not None and i < len(row) and row[i] is not None) else ""

        for row in rows[hi + 1:]:
            name = get(row, "项目名称")
            if not name:
                continue
            rec = {k: (get(row, col) or None) for k, col in HIS_KEEP.items()}
            rec["source"] = source
            rec["item_name_norm"] = norm_name(name)
            rec["unit_price"] = _num(rec["unit_price"])
            rec["qty"] = _num(rec["qty"])
            rec["amount"] = _num(rec["amount"])
            rec["charge_date"] = get(row, date_col) or None
            rec["visit_no"] = get(row, visit_col) or None
            out.append(rec)
    return out


def load_his(con, files: dict[str, Path]) -> tuple[int, dict]:
    recs = read_his_rows(files)
    cur = con.cursor()
    cur.execute(HIS_DDL)
    cur.executemany(
        f"insert into jianyan_his_charge({','.join(HIS_COLS)}) values ({','.join(['%s'] * len(HIS_COLS))})",
        [[rec.get(c) for c in HIS_COLS] for rec in recs],
    )
    return len(recs), dict(Counter(rec["source"] for rec in recs))


def record_state(con, files: dict[str, Path], counts: dict[str, int], hashes: dict[str, str]) -> None:
    import json

    cur = con.cursor()
    cur.execute(STATE_DDL)
    cur.execute(
        """insert into jianyan_init_state(
             detail_file, catalog_file, outpatient_file, inpatient_file, file_sha256,
             detail_rows, price_rows, master_rows, his_rows
           ) values (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)""",
        (
            str(files["detail"]), str(files["catalog"]), str(files["outpatient"]), str(files["inpatient"]),
            json.dumps(hashes, ensure_ascii=False),
            counts["detail"], counts["price"], counts["master"], counts["his"],
        ),
    )


def write_marker_report(summary: str) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / "jianyan_init_summary.md"
    path.write_text(summary, encoding="utf-8")
    return path


def main() -> None:
    t0 = time.time()
    ensure_python_deps()
    pg_dsn = dsn()
    con = ensure_database(pg_dsn)
    con.autocommit = False
    try:
        ok, counts = already_initialized(con)
        if ok and os.environ.get("JIANYAN_INIT_FORCE") != "1":
            state_rows = table_count(con.cursor(), "jianyan_init_state")
            provenance = (
                f"数据来源：已记录 {state_rows:,} 次初始化状态及源文件哈希。"
                if state_rows
                else "数据来源：核心表可用，但当前既有库缺少初始化状态记录，源文件哈希暂不可验证。"
            )
            summary = "\n".join([
                "# 检验经营分析数据库初始化",
                "",
                "状态：已存在可用数据库，跳过初始化。",
                f"DSN：{redact_dsn(pg_dsn)}",
                "",
                "| 表 | 行数 |",
                "|---|---:|",
                *[f"| {k} | {v:,} |" for k, v in counts.items() if v is not None],
                "",
                provenance,
                "如需补齐来源哈希或重建，请先切换到隔离数据库，再设置 `JIANYAN_INIT_FORCE=1`；不要覆盖当前演示库。",
            ])
            report = write_marker_report(summary)
            print(summary)
            print(f"\nMEDIA:{report}")
            return
        files = find_input_files(INPUT_DIR)
        print(f"[输入] 使用目录 {INPUT_DIR}", flush=True)
        for key, path in files.items():
            print(f"[输入] {key}: {path.name}", flush=True)
        hashes = {k: sha256_file(v) for k, v in files.items()}
        detail_n, detail_stats = load_detail(con, files["detail"])
        price_n, master_n, catalog_stats = load_catalog(con, files["catalog"])
        his_n, his_stats = load_his(con, files)
        counts_out = {"detail": detail_n, "price": price_n, "master": master_n, "his": his_n}
        record_state(con, files, counts_out, hashes)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    elapsed = round(time.time() - t0)
    summary = "\n".join([
        "# 检验经营分析数据库初始化",
        "",
        "状态：初始化完成。",
        f"DSN：{redact_dsn(pg_dsn)}",
        f"耗时：{elapsed}s",
        "",
        "| 数据表 | 行数 |",
        "|---|---:|",
        f"| jianyan_detail | {detail_n:,} |",
        f"| jianyan_price_authority | {price_n:,} |",
        f"| jianyan_item_master | {master_n:,} |",
        f"| jianyan_his_charge | {his_n:,} |",
        "",
        "## 明细清洗摘要",
        f"- 原始明细：{detail_stats['raw_rows']:,} 行",
        f"- 测试数据标记：{detail_stats['test_rows']:,} 行",
        f"- 客户数：{detail_stats['customers']:,}",
        f"- 项目数：{detail_stats['items']:,}",
        "",
        "## HIS 样本",
        "- " + "；".join(f"{k} {v:,} 行" for k, v in his_stats.items()),
        "",
        "## 安全口径",
        f"- HIS PII 已剔除，未入库字段：{', '.join(PII_DROPPED)}",
        "- 后续分析脚本会复用该数据库；再次运行初始化脚本时检测到表存在会跳过。",
    ])
    report = write_marker_report(summary)
    print(summary)
    print(f"\nMEDIA:{report}")
if __name__ == "__main__":
    main()
