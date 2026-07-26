"""构建预算口径资产：notices⋈summaries 的 budget 文本 → 数值，落本地 SQLite(budget.db)。

这就是"建一次、共用"的清洗后口径层（华晋同款）：解析与查询解耦，问数即席聚合。
数据更新后重建。用法：
  uv run python -m app.projects.biao.build_budget_index
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from vango_harness.config import load_config  # noqa: E402
from app.projects.biao.budget import parse_budget  # noqa: E402
from app.projects.biao.notice_db import NoticeDB  # noqa: E402

DDL = """
drop table if exists budget;
create table budget(
  notice_id text, source_site text, title text, region_name text,
  industry_type_code text, publish_date text, detail_url text,
  project_name text, buyer text, budget_raw text, budget_cny real
);
create index idx_budget_cny on budget(budget_cny);
create index idx_budget_region on budget(region_name);
"""


def main() -> None:
    cfg = load_config(ROOT / "config.yaml")
    db = NoticeDB(cfg["biao"]["pg_dsn"])
    rows = db.query(
        """select n.notice_id, n.source_site, n.title, n.region_name, n.industry_type_code,
                  to_char(n.publish_date,'YYYY-MM-DD'), n.detail_url, s.project_name, s.buyer, s.budget
           from notices n
           join notice_summaries s on n.notice_id=s.notice_id and n.source_site=s.source_site"""
    )
    out = ROOT / cfg["biao"]["budget_db"]
    out.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(out)
    con.executescript(DDL)
    parsed = 0
    for r in rows:
        cny = parse_budget(r[9])
        parsed += cny is not None
        con.execute("insert into budget values(?,?,?,?,?,?,?,?,?,?,?)", (*r, cny))
    con.commit()
    con.close()
    print(f"预算索引已建：{out}  总 {len(rows)} 条，可解析 {parsed} 条（{100*parsed//max(len(rows),1)}%）")


if __name__ == "__main__":
    main()
