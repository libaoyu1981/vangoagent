"""极简 DB 迁移：schema_meta(version) + 有序迁移列表。

每个迁移是 (conn)->None 的幂等函数；只跑 version 之后的。信创换达梦/金仓时迁移列表照搬、
方言差异在各 migration 内吸收。生产数据（审计/会话）上线后不能删库重建，靠它平滑演进。
"""
from __future__ import annotations

import sqlite3
from typing import Callable

Migration = Callable[[sqlite3.Connection], None]


def apply_migrations(conn: sqlite3.Connection, migrations: list[Migration]) -> int:
    """按序补跑未应用的迁移，返回最终版本号。migrations[i] 对应版本 i+1。

    每条迁移 + 版本写入为一个事务、逐条提交：某条失败则回滚该条并抛出，已成功的迁移已持久化，
    重启从断点续跑（不会"部分应用却不记版本"导致永久崩溃循环）。迁移须自身幂等。
    """
    conn.execute("create table if not exists schema_meta (version integer not null)")
    conn.commit()
    row = conn.execute("select max(version) from schema_meta").fetchone()
    current = row[0] if row and row[0] is not None else 0
    for i, mig in enumerate(migrations, start=1):
        if i <= current:
            continue
        try:
            mig(conn)
            conn.execute("insert into schema_meta(version) values(?)", (i,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return max(current, len(migrations))
