"""yanchang 数据访问（PG）。

与 biao(只读) 不同：yanchang 既问数(读)又入库(写磅单/计划)。
写路径仅供网关受控调用（识别确认/计划入库），问数工具只用 query(只读)。
"""
from __future__ import annotations

import re

import psycopg2
import psycopg2.extras

_LIKE_ESC = re.compile(r"([\\%_])")


def resolve_dsn(cfg: dict) -> str:
    """yanchang 库 DSN：优先 cfg.yanchang.pg_dsn，否则由 biao DSN 换库名为 yanchang 派生（同服务器，免新增 env）。"""
    dsn = cfg.get("yanchang", {}).get("pg_dsn")
    if dsn:
        return dsn
    return re.sub(r"/[^/?]+(\?|$)", "/yanchang\\1", cfg["biao"]["pg_dsn"])


def esc_like(v: str) -> str:
    """转义 LIKE 通配符（\\ % _），配合 escape '\\' 用，防过度匹配。"""
    return _LIKE_ESC.sub(r"\\\1", v or "")


def check_date(v):
    """日期入参校验：None 放过，否则须 YYYY-MM-DD，非法 raise。"""
    if v in (None, ""):
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        raise ValueError(f"日期格式应为 YYYY-MM-DD：{v!r}")
    return v


class YanchangDB:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _conn(self):
        return psycopg2.connect(self.dsn)

    def query(self, sql: str, params=None) -> list[tuple]:
        """只读查询（问数用）。会话强制 read only，模型路径绝不可写。"""
        con = self._conn()
        try:
            con.set_session(readonly=True, autocommit=True)
            cur = con.cursor()
            cur.execute(sql, params or [])
            return cur.fetchall()
        finally:
            con.close()

    def execute(self, sql: str, params=None):
        """写/DDL（仅网关受控写路径调用：识别确认入库 / 计划入库）。返回 RETURNING 行（如有）。"""
        con = self._conn()
        try:
            con.autocommit = True
            cur = con.cursor()
            cur.execute(sql, params or [])
            if cur.description:
                return cur.fetchall()
            return None
        finally:
            con.close()

    def insert_returning_id(self, sql: str, params=None) -> int | None:
        rows = self.execute(sql, params)
        return rows[0][0] if rows else None

    def execute_txn(self, ops: list[tuple[str, list]]) -> list:
        """多写操作在同一事务内原子提交（计划覆盖+插入等）。任一失败整体回滚。返回每 op 的 RETURNING 行(无则 None)。"""
        con = self._conn()
        try:
            con.autocommit = False
            cur = con.cursor()
            results = []
            for sql, params in ops:
                cur.execute(sql, params or [])
                results.append(cur.fetchall() if cur.description else None)
            con.commit()
            return results
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
