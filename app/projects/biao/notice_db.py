"""biao 数据访问层（PG / biaonew）。stats / report / ingest 共用。只读会话。

信创期换达梦/金仓只改这一处（DSN + 方言），调用方不动 —— Repository 纪律。
"""
from __future__ import annotations

import re

import psycopg2

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def esc_like(v: str) -> str:
    """转义 LIKE/ILIKE 通配符，配合 SQL 的 escape '\\' 使用，防止值内 %/_ 过度匹配。"""
    return v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def check_date(v):
    """日期格式校验（YYYY-MM-DD）；供工具 args_model 用，非法让模型重填而非静默错排。"""
    if v is not None and not _DATE_RE.match(str(v)):
        raise ValueError("日期须为 YYYY-MM-DD 格式")
    return v


# GB/T 4754-2017 门类（industry_type_code → 名称）
INDUSTRY = {
    "A": "农林牧渔业", "B": "采矿业", "C": "制造业", "D": "电力热力燃气及水",
    "E": "建筑业", "F": "批发和零售业", "G": "交通运输仓储邮政", "H": "住宿和餐饮业",
    "I": "信息传输软件和IT服务", "J": "金融业", "K": "房地产业", "L": "租赁和商务服务",
    "M": "科学研究和技术服务", "N": "水利环境和公共设施", "O": "居民服务修理及其他",
    "P": "教育", "Q": "卫生和社会工作", "R": "文化体育和娱乐", "S": "公共管理社保社会组织",
    "T": "国际组织",
}


class NoticeDB:
    """只读 PG 访问。每次 query 开/关一连接（dev 足够；生产可换连接池）。"""

    def __init__(self, dsn: str):
        self.dsn = dsn

    def query(self, sql: str, params=()) -> list[tuple]:
        con = psycopg2.connect(self.dsn, options="-c client_encoding=UTF8")
        try:
            con.set_session(readonly=True, autocommit=True)  # 强制只读：写操作被 PG 拒绝
            cur = con.cursor()
            cur.execute(sql, tuple(params))
            return cur.fetchall()
        finally:
            con.close()
