from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable

import pymysql
import pymysql.cursors


class YudaoMysqlError(RuntimeError):
    pass


def check_date(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("date must be YYYY-MM-DD") from exc
    return text


def esc_like(value: str) -> str:
    return re.sub(r"([%_\\])", r"\\\1", value)


def money(value: Any, *, cents: bool = False) -> str:
    if value in (None, ""):
        amount = Decimal("0")
    else:
        amount = Decimal(str(value))
    if cents:
        amount = amount / Decimal("100")
    return f"{amount.quantize(Decimal('0.01')):,}"


def number(value: Any, digits: int = 2) -> str:
    if value in (None, ""):
        value = 0
    amount = Decimal(str(value))
    q = Decimal("1") if digits <= 0 else Decimal("1").scaleb(-digits)
    return f"{amount.quantize(q):,}"


def md_table(headers: Iterable[str], rows: Iterable[Iterable[Any]], *, limit: int = 20) -> str:
    hs = [str(h) for h in headers]
    out = ["| " + " | ".join(hs) + " |", "| " + " | ".join("---" for _ in hs) + " |"]
    for idx, row in enumerate(rows):
        if idx >= limit:
            break
        out.append("| " + " | ".join(str(v) for v in row) + " |")
    return "\n".join(out)


class YudaoMysqlDB:
    """Small read-only MySQL client for pre-compiled analytics queries.

    The model never supplies SQL. Callers pass static SELECT statements with
    bound parameters. The connector rejects non-SELECT statements defensively.
    """

    def __init__(self, cfg: dict | None = None):
        cfg = cfg or {}
        yc = cfg.get("yudao_biz") or {}
        self.host = os.getenv("YUDAO_MYSQL_HOST") or self._cfg_value(yc.get("host"), "yudao-mysql")
        self.port = int(os.getenv("YUDAO_MYSQL_PORT") or yc.get("port") or 3306)
        self.database = os.getenv("YUDAO_MYSQL_DATABASE") or self._cfg_value(yc.get("database"), "ruoyi_vue_pro")
        self.user = os.getenv("YUDAO_MYSQL_USER") or self._cfg_value(yc.get("user"), "")
        self.password = os.getenv("YUDAO_MYSQL_PASSWORD") or self._cfg_value(yc.get("password"), "")
        self.connect_timeout = int(yc.get("connect_timeout") or 5)
        self.read_timeout = int(yc.get("read_timeout") or 20)

    @staticmethod
    def _cfg_value(value: Any, default: str) -> str:
        if value in (None, ""):
            return default
        text = str(value)
        return default if text.startswith("${") and text.endswith("}") else text

    @contextmanager
    def connection(self):
        if not self.user or not self.password:
            raise YudaoMysqlError("missing YUDAO_MYSQL_USER/YUDAO_MYSQL_PASSWORD")
        conn = pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
            connect_timeout=self.connect_timeout,
            read_timeout=self.read_timeout,
            write_timeout=10,
        )
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _ensure_select(sql: str) -> None:
        compact = re.sub(r"\s+", " ", sql or "").strip().lower()
        if not compact.startswith("select "):
            raise YudaoMysqlError("only SELECT queries are allowed")
        if ";" in compact.rstrip(";"):
            raise YudaoMysqlError("multi-statement SQL is forbidden")
        forbidden = (" insert ", " update ", " delete ", " drop ", " alter ", " create ", " truncate ", " replace ")
        if any(token in f" {compact} " for token in forbidden):
            raise YudaoMysqlError("non-read SQL token is forbidden")

    def query(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        self._ensure_select(sql)
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                return list(cur.fetchall())

    def scalar(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        rows = self.query(sql, params)
        if not rows:
            return None
        return next(iter(rows[0].values()))
