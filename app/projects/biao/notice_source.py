"""标讯语料源（PG / biaonew）。供 ingest 取正文做向量索引。只读。"""
from __future__ import annotations

from dataclasses import dataclass

from app.projects.biao.notice_db import NoticeDB


@dataclass
class NoticeRow:
    notice_id: str
    title: str
    region_name: str | None
    industry_type_code: str | None
    publish_date: str | None
    source_site: str | None
    detail_url: str | None
    full_text: str


def load_notices(db: NoticeDB, limit: int = 0, min_len: int = 50) -> list[NoticeRow]:
    sql = """
        select n.notice_id, n.title, n.region_name, n.industry_type_code,
               n.publish_date, n.source_site, n.detail_url, d.full_text
        from notices n
        join notice_details d on n.notice_id = d.notice_id and n.source_site = d.source_site
        where d.full_text is not null and length(d.full_text) >= %s
        order by n.publish_date desc nulls last
    """
    params = [min_len]
    if limit and limit > 0:
        sql += " limit %s"
        params.append(limit)
    rows = db.query(sql, params)
    return [
        NoticeRow(
            notice_id=r[0], title=r[1] or "", region_name=r[2], industry_type_code=r[3],
            publish_date=str(r[4]) if r[4] else None, source_site=r[5], detail_url=r[6],
            full_text=r[7] or "",
        )
        for r in rows
    ]
