"""创建 yanchang 库 + 建表。用法：python -m app.projects.yanchang.setup_db

yanchang DSN 取 config 的 yanchang.pg_dsn；若库不存在，用 biao DSN(同服务器) 连上去 CREATE DATABASE。
"""
from __future__ import annotations

import psycopg2

from vango_harness.config import load_config
from app.projects.yanchang.schema import ALL_DDL
from app.projects.yanchang.yanchang_db import resolve_dsn


def _dbname(dsn: str) -> str:
    return dsn.rstrip("/").rsplit("/", 1)[-1].split("?")[0]


def main() -> None:
    cfg = load_config()
    yc_dsn = resolve_dsn(cfg)
    biao_dsn = cfg["biao"]["pg_dsn"]
    target = _dbname(yc_dsn)

    # 1) 用 biao 库连接 CREATE DATABASE（CREATE DATABASE 不能在事务里，autocommit）
    admin = psycopg2.connect(biao_dsn)
    admin.autocommit = True
    cur = admin.cursor()
    cur.execute("select 1 from pg_database where datname=%s", (target,))
    if cur.fetchone():
        print(f"库 {target} 已存在")
    else:
        cur.execute(f'create database "{target}"')
        print(f"已创建库 {target}")
    admin.close()

    # 2) 连到 yanchang 库建表
    con = psycopg2.connect(yc_dsn)
    con.autocommit = True
    c = con.cursor()
    for ddl in ALL_DDL:
        c.execute(ddl)
    con.close()
    print(f"已在 {target} 建表：weighbill / weighbill_drafts / transport_plan")


if __name__ == "__main__":
    main()
