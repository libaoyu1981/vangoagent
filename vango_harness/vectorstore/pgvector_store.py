"""PgVectorStore —— pgvector 向量库（VectorStore 协议 drop-in，全量/上规模）。

需 PG 装 vector 扩展（见 docs/pgvector-setup.md）。向量以字符串 '[...]'::vector 读写，
不依赖 pgvector python 包。元数据存 jsonb（领域无关，与 NumpyVectorStore 同语义）。
提供 lexical_search（ILIKE 词法路）供 HybridRetriever 在大规模下做混合检索（免在内存建 BM25）。
信创期换达梦/金仓向量能力只改本文件。
"""
from __future__ import annotations

import json

import jieba
import psycopg2
from psycopg2.extras import execute_values

from .base import SearchHit, VectorItem


def _vec_literal(v) -> str:
    return "[" + ",".join(f"{x:.7f}" for x in v) + "]"


def _meta(raw) -> dict:
    return raw if isinstance(raw, dict) else json.loads(raw or "{}")


class PgVectorStore:
    def __init__(self, dsn: str, dim: int = 2048, table: str = "vango_vectors"):
        self.dsn = dsn
        self.dim = dim
        self.table = table

    def _conn(self):
        return psycopg2.connect(self.dsn, options="-c client_encoding=UTF8")

    def ensure_schema(self) -> None:
        with self._conn() as c:
            cur = c.cursor()
            cur.execute("create extension if not exists vector")
            cur.execute(
                f"create table if not exists {self.table}("
                f"id text primary key, text text, metadata jsonb, embedding vector({self.dim}))"
            )
            cur.execute(
                f"create index if not exists {self.table}_hnsw on {self.table} "
                f"using hnsw (embedding vector_cosine_ops)"
            )
            c.commit()

    def upsert(self, items: list[VectorItem]) -> None:
        if not items:
            return
        rows = [(it.id, it.text, json.dumps(it.metadata, ensure_ascii=False), _vec_literal(it.vector)) for it in items]
        with self._conn() as c:
            execute_values(
                c.cursor(),
                f"insert into {self.table}(id,text,metadata,embedding) values %s on conflict(id) do nothing",
                rows, template="(%s,%s,%s::jsonb,%s::vector)",
            )
            c.commit()

    @staticmethod
    def _where(where: dict | None) -> tuple[str, list]:
        cl, p = [], []
        for k, v in (where or {}).items():
            if v in (None, ""):
                continue
            cl.append("metadata->>%s ilike %s")
            p += [k, f"%{v}%"]
        return (" and ".join(cl), p)

    def search(self, query_vector, top_k: int = 5, where: dict | None = None) -> list[SearchHit]:
        vec = _vec_literal(query_vector)
        wc, wp = self._where(where)
        sql = f"select id, text, metadata, 1-(embedding <=> %s::vector) as score from {self.table}"
        params = [vec]
        if wc:
            sql += " where " + wc
            params += wp
        sql += " order by embedding <=> %s::vector limit %s"
        params += [vec, int(top_k)]
        with self._conn() as c:
            cur = c.cursor()
            cur.execute(sql, params)
            data = cur.fetchall()
        return [SearchHit(id=r[0], text=r[1], metadata=_meta(r[2]), score=round(float(r[3]), 4)) for r in data]

    def lexical_search(self, query: str, top_k: int = 20, where: dict | None = None) -> list[SearchHit]:
        terms = [t for t in jieba.lcut(query) if len(t) >= 2][:6]
        if not terms:
            return []
        ors = " or ".join(["text ilike %s or metadata->>'title' ilike %s"] * len(terms))
        params: list = []
        for t in terms:
            params += [f"%{t}%", f"%{t}%"]
        wc, wp = self._where(where)
        sql = f"select id, text, metadata from {self.table} where ({ors})"
        if wc:
            sql += " and " + wc
            params += wp
        sql += f" order by metadata->>'publish_date' desc nulls last limit {int(top_k)}"
        with self._conn() as c:
            cur = c.cursor()
            cur.execute(sql, params)
            data = cur.fetchall()
        return [SearchHit(id=r[0], text=r[1], metadata=_meta(r[2]), score=0.0) for r in data]

    def count(self) -> int:
        with self._conn() as c:
            cur = c.cursor()
            cur.execute(f"select count(*) from {self.table}")
            return cur.fetchone()[0]
