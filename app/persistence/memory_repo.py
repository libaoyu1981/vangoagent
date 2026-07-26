from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from app.memory.retrieval import bm25_rank, rrf_fuse

from .migrations import apply_migrations

DDL = """
create table if not exists memory(
  id integer primary key autoincrement,
  tenant_id text not null default 'default',
  user_id text not null,
  project text,
  type text,
  name text,
  content text,
  embedding text,
  created_at text,
  updated_at text
);
create index if not exists idx_mem_user on memory(user_id, project);
create index if not exists idx_mem_tenant_user on memory(tenant_id, user_id, project);
create unique index if not exists idx_mem_tenant_user_name on memory(tenant_id, user_id, project, name);
"""

GOVERNANCE_COLUMNS = {
    "status": "text not null default 'approved'",
    "profile_key": "text",
    "sensitivity": "text not null default 'internal'",
    "confidence": "real not null default 1.0",
    "source_run_id": "text",
    "source_message_id": "text",
    "creator_user_id": "text",
    "approved_by": "text",
    "approved_at": "text",
    "rejected_by": "text",
    "rejected_at": "text",
    "deleted_by": "text",
    "deleted_at": "text",
    "expires_at": "text",
    "retention_policy": "text not null default 'user_managed'",
    "provenance_json": "text not null default '{}'",
    "decision_reason": "text",
    "embedding_version": "text not null default 'legacy'",
    "dedupe_key": "text",
    "threat_scan_json": "text not null default '{}'",
    "last_recalled_at": "text",
    "recall_count": "integer not null default 0",
    "recall_score_sum": "real not null default 0",
    "recall_last_score": "real not null default 0",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _expires_at(ttl_days: int | None = None, expires_at: str | None = None) -> str | None:
    if expires_at:
        return expires_at
    if ttl_days is None:
        return None
    return (datetime.now() + timedelta(days=max(0, int(ttl_days)))).isoformat(timespec="seconds")


def _json_loads(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return value


def _add_tenant_col(c) -> None:
    cols = {r[1] for r in c.execute("PRAGMA table_info(memory)")}
    if "tenant_id" not in cols:
        c.execute("alter table memory add column tenant_id text not null default 'default'")
    c.execute("drop index if exists idx_mem_user_name")
    c.execute("create index if not exists idx_mem_tenant_user on memory(tenant_id, user_id, project)")
    c.execute(
        "create unique index if not exists idx_mem_tenant_user_name on memory(tenant_id, user_id, project, name)"
    )


def _add_governance_cols(c) -> None:
    cols = {r[1] for r in c.execute("PRAGMA table_info(memory)")}
    for name, ddl in GOVERNANCE_COLUMNS.items():
        if name not in cols:
            c.execute(f"alter table memory add column {name} {ddl}")
    c.execute("create index if not exists idx_mem_tenant_user_status on memory(tenant_id, user_id, project, status)")
    c.execute("create index if not exists idx_mem_expiry on memory(tenant_id, expires_at, status)")
    c.execute("create index if not exists idx_mem_profile on memory(tenant_id, user_id, project, profile_key)")
    c.execute("create index if not exists idx_mem_dedupe on memory(tenant_id, user_id, project, dedupe_key)")


def _setup_fts(c) -> None:
    try:
        c.execute(
            "create virtual table if not exists memory_fts using fts5("
            "content, name, tenant_id unindexed, user_id unindexed, project unindexed, profile_key unindexed)"
        )
        c.execute("delete from memory_fts")
        rows = c.execute(
            "select id, content, name, tenant_id, user_id, project, profile_key from memory where deleted_at is null"
        ).fetchall()
        for row in rows:
            c.execute(
                "insert into memory_fts(rowid,content,name,tenant_id,user_id,project,profile_key) values(?,?,?,?,?,?,?)",
                (row[0], row[1] or "", row[2] or "", row[3] or "default", row[4] or "", row[5] or "", row[6] or ""),
            )
    except sqlite3.OperationalError:
        # Some embedded SQLite builds may omit FTS5. Search falls back to LIKE/BM25.
        pass


_MIGRATIONS = [
    lambda c: c.executescript(DDL),
    _add_tenant_col,
    _add_governance_cols,
    _setup_fts,
]


class MemoryRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._c() as c:
            apply_migrations(c, _MIGRATIONS)

    def _c(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def add(
        self,
        user_id: str,
        project: str,
        mtype: str,
        name: str,
        content: str,
        embedding: list[float],
        tenant_id: str = "default",
        *,
        status: str = "approved",
        profile_key: str | None = None,
        sensitivity: str = "internal",
        confidence: float = 1.0,
        source_run_id: str | None = None,
        source_message_id: str | None = None,
        creator_user_id: str | None = None,
        approved_by: str | None = None,
        ttl_days: int | None = None,
        expires_at: str | None = None,
        retention_policy: str = "user_managed",
        provenance: dict[str, Any] | None = None,
        embedding_version: str = "legacy",
        dedupe_key: str | None = None,
        threat_scan: dict[str, Any] | None = None,
    ) -> int:
        if not project:
            raise ValueError("memory.add: project cannot be empty")
        now = _now()
        status = status or "approved"
        approved_at = now if status == "approved" else None
        expires = _expires_at(ttl_days, expires_at)
        provenance_json = json.dumps(provenance or {}, ensure_ascii=False, sort_keys=True, default=str)
        threat_scan_json = json.dumps(threat_scan or {}, ensure_ascii=False, sort_keys=True, default=str)
        with self._c() as c:
            c.execute(
                """
                insert into memory(
                  tenant_id,user_id,project,type,name,content,embedding,created_at,updated_at,
                  status,profile_key,sensitivity,confidence,source_run_id,source_message_id,creator_user_id,
                  approved_by,approved_at,expires_at,retention_policy,provenance_json,deleted_at,decision_reason,
                  embedding_version,dedupe_key,threat_scan_json
                )
                values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                on conflict(tenant_id,user_id,project,name) do update set
                  type=excluded.type,
                  content=excluded.content,
                  embedding=excluded.embedding,
                  updated_at=excluded.updated_at,
                  status=excluded.status,
                  profile_key=excluded.profile_key,
                  sensitivity=excluded.sensitivity,
                  confidence=excluded.confidence,
                  source_run_id=excluded.source_run_id,
                  source_message_id=excluded.source_message_id,
                  creator_user_id=excluded.creator_user_id,
                  approved_by=excluded.approved_by,
                  approved_at=excluded.approved_at,
                  rejected_by=null,
                  rejected_at=null,
                  deleted_by=null,
                  deleted_at=null,
                  expires_at=excluded.expires_at,
                  retention_policy=excluded.retention_policy,
                  provenance_json=excluded.provenance_json,
                  decision_reason=null,
                  embedding_version=excluded.embedding_version,
                  dedupe_key=excluded.dedupe_key,
                  threat_scan_json=excluded.threat_scan_json
                """,
                (
                    tenant_id or "default",
                    user_id,
                    project,
                    mtype,
                    name,
                    content,
                    json.dumps(embedding),
                    now,
                    now,
                    status,
                    profile_key,
                    sensitivity,
                    float(confidence),
                    source_run_id,
                    source_message_id,
                    creator_user_id or user_id,
                    approved_by,
                    approved_at,
                    expires,
                    retention_policy,
                    provenance_json,
                    None,
                    None,
                    embedding_version,
                    dedupe_key,
                    threat_scan_json,
                ),
            )
            row = c.execute(
                "select id from memory where tenant_id=? and user_id=? and project=? and name=?",
                (tenant_id or "default", user_id, project, name),
            ).fetchone()
            mem_id = int(row["id"])
            self._sync_fts(c, mem_id)
        return mem_id

    def propose(
        self,
        user_id: str,
        project: str,
        mtype: str,
        name: str,
        content: str,
        embedding: list[float],
        tenant_id: str = "default",
        **kwargs,
    ) -> int:
        return self.add(
            user_id,
            project,
            mtype,
            name,
            content,
            embedding,
            tenant_id=tenant_id,
            status="pending_review",
            **kwargs,
        )

    def count(
        self,
        user_id: str,
        project: str,
        tenant_id: str = "default",
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] = ("approved",),
        include_expired: bool = False,
    ) -> int:
        sql, params = self._visible_sql(
            "select count(*) from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
        )
        with self._c() as c:
            return int(c.execute(sql, params).fetchone()[0])

    def list_memories(
        self,
        user_id: str,
        project: str,
        tenant_id: str = "default",
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] | None = None,
        include_deleted: bool = False,
        include_expired: bool = True,
        limit: int = 200,
    ) -> list[dict]:
        sql, params = self._visible_sql(
            "select * from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_deleted=include_deleted,
            include_expired=include_expired,
        )
        sql += " order by updated_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._c() as c:
            rows = c.execute(sql, params).fetchall()
        return [self._row_dict(row) for row in rows]

    def review_queue(
        self,
        tenant_id: str = "default",
        *,
        project: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        sql = "select * from memory where tenant_id=? and status='pending_review' and deleted_at is null"
        params: list[Any] = [tenant_id or "default"]
        if project:
            sql += " and project=?"
            params.append(project)
        if user_id:
            sql += " and user_id=?"
            params.append(user_id)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._c() as c:
            return [self._row_dict(row) for row in c.execute(sql, params).fetchall()]

    def get(self, user_id: str, mem_id: int, tenant_id: str = "default") -> dict | None:
        with self._c() as c:
            row = c.execute(
                "select * from memory where id=? and tenant_id=? and user_id=?",
                (mem_id, tenant_id or "default", user_id),
            ).fetchone()
        return self._row_dict(row) if row else None

    def approve(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "") -> bool:
        now = _now()
        with self._c() as c:
            cur = c.execute(
                """
                update memory
                set status='approved', approved_by=?, approved_at=?, rejected_by=null, rejected_at=null,
                    decision_reason=?, updated_at=?
                where id=? and tenant_id=? and user_id=? and deleted_at is null
                """,
                (actor, now, reason, now, mem_id, tenant_id or "default", user_id),
            )
            if cur.rowcount:
                self._sync_fts(c, mem_id)
            return cur.rowcount > 0

    def reject(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "") -> bool:
        now = _now()
        with self._c() as c:
            cur = c.execute(
                """
                update memory
                set status='rejected', rejected_by=?, rejected_at=?, decision_reason=?, updated_at=?
                where id=? and tenant_id=? and user_id=? and deleted_at is null
                """,
                (actor, now, reason, now, mem_id, tenant_id or "default", user_id),
            )
            if cur.rowcount:
                self._delete_fts(c, mem_id)
            return cur.rowcount > 0

    def delete(
        self,
        user_id: str,
        mem_id: int,
        tenant_id: str = "default",
        *,
        actor: str | None = None,
        reason: str = "",
        hard: bool = False,
    ) -> bool:
        with self._c() as c:
            if hard:
                cur = c.execute(
                    "delete from memory where id=? and user_id=? and tenant_id=?",
                    (mem_id, user_id, tenant_id or "default"),
                )
                if cur.rowcount:
                    self._delete_fts(c, mem_id)
                return cur.rowcount > 0
            now = _now()
            cur = c.execute(
                """
                update memory
                set status='deleted', deleted_by=?, deleted_at=?, decision_reason=?, updated_at=?
                where id=? and user_id=? and tenant_id=? and deleted_at is null
                """,
                (actor or user_id, now, reason, now, mem_id, user_id, tenant_id or "default"),
            )
            if cur.rowcount:
                self._delete_fts(c, mem_id)
            return cur.rowcount > 0

    def expire_due(self, tenant_id: str = "default", *, now: str | None = None) -> int:
        rows = self.expire_due_rows(tenant_id=tenant_id, now=now)
        return len(rows)

    def expire_due_rows(self, tenant_id: str = "default", *, now: str | None = None) -> list[dict]:
        now = now or _now()
        with self._c() as c:
            rows = c.execute(
                """
                select * from memory
                where tenant_id=? and status='approved' and deleted_at is null and expires_at is not null and expires_at <= ?
                """,
                (tenant_id or "default", now),
            ).fetchall()
            ids = [int(row["id"]) for row in rows]
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            c.execute(
                f"update memory set status='expired', updated_at=? where id in ({placeholders})",
                [now, *ids],
            )
            for mem_id in ids:
                self._delete_fts(c, mem_id)
            return [self._row_dict(dict(row) | {"status": "expired", "updated_at": now}) for row in rows]

    def mark_recalled(self, tenant_id: str, user_id: str, project: str, scores: dict[int, float]) -> int:
        if not scores:
            return 0
        now = _now()
        changed = 0
        with self._c() as c:
            for mem_id, score in scores.items():
                cur = c.execute(
                    """
                    update memory
                    set last_recalled_at=?, recall_count=coalesce(recall_count,0)+1,
                        recall_score_sum=coalesce(recall_score_sum,0)+?,
                        recall_last_score=?, updated_at=updated_at
                    where id=? and tenant_id=? and user_id=? and project=? and deleted_at is null
                    """,
                    (now, float(score or 0.0), float(score or 0.0), int(mem_id), tenant_id or "default", user_id, project),
                )
                changed += cur.rowcount
        return changed

    def export_user(self, user_id: str, project: str, tenant_id: str = "default") -> dict:
        rows = self.list_memories(
            user_id,
            project,
            tenant_id=tenant_id,
            statuses=None,
            include_deleted=True,
            include_expired=True,
            limit=1000,
        )
        return {
            "schema_version": "p1-8.memory-export.v1",
            "tenant_id": tenant_id or "default",
            "user_id": user_id,
            "project": project,
            "memory_count": len(rows),
            "content_included": True,
            "items": rows,
        }

    def admin_search(
        self,
        tenant_id: str = "default",
        *,
        project: str | None = None,
        user_id: str | None = None,
        query: str | None = None,
        statuses: tuple[str, ...] | None = None,
        limit: int = 100,
    ) -> list[dict]:
        clauses = ["tenant_id=?"]
        params: list[Any] = [tenant_id or "default"]
        if project:
            clauses.append("project=?")
            params.append(project)
        if user_id:
            clauses.append("user_id=?")
            params.append(user_id)
        if statuses is not None:
            clauses.append(f"status in ({','.join('?' for _ in statuses)})")
            params.extend(statuses)
        if query:
            lowered = f"%{query.lower()}%"
            clauses.append("(lower(name) like ? or lower(content) like ?)")
            params.extend([lowered, lowered])
        sql = f"select * from memory where {' and '.join(clauses)} order by updated_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._c() as c:
            rows = c.execute(sql, params).fetchall()
        return [self._row_dict(row) for row in rows]

    def search(
        self,
        user_id: str,
        project: str,
        query_emb: list[float],
        top_k: int = 5,
        tenant_id: str = "default",
        *,
        query_text: str = "",
        profile_key: str | None = None,
        min_score: float = 0.0,
    ) -> list[dict]:
        rows = self._active_rows(user_id, project, tenant_id, profile_key=profile_key)
        if not rows:
            return []
        dense = self._dense_rank(rows, query_emb, min_score=min_score, top_k=max(top_k, top_k * 4))
        lexical = bm25_rank(query_text, rows, top_k=max(top_k, top_k * 4)) if query_text else []
        fused = rrf_fuse(dense, lexical, top_k=top_k) if lexical else dense[:top_k]
        dense_scores = {idx: score for idx, score in dense}
        lexical_scores = {idx: score for idx, score in lexical}
        out: list[dict] = []
        for idx, fused_score in fused:
            item = dict(rows[idx])
            item["score"] = float(dense_scores.get(idx, fused_score))
            item["lexical_score"] = float(lexical_scores.get(idx, 0.0))
            item["rrf_score"] = float(fused_score)
            item["retrieval_method"] = "hybrid_rrf" if lexical else "vector"
            out.append(self._row_dict(item))
        return out

    def search_text(
        self,
        user_id: str,
        project: str,
        query: str,
        tenant_id: str = "default",
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] = ("approved",),
        include_expired: bool = False,
        limit: int = 20,
    ) -> list[dict]:
        fts_rows = self._search_text_fts(
            user_id,
            project,
            query,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
            limit=limit,
        )
        if fts_rows:
            return fts_rows
        rows = self._active_rows(
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
        )
        if not rows:
            return []
        ranked = bm25_rank(query, rows, top_k=max(1, int(limit)))
        if ranked:
            return [self._row_dict(dict(rows[idx]) | {"lexical_score": score, "retrieval_method": "bm25"}) for idx, score in ranked]
        lowered = query.lower()
        fallback = [
            self._row_dict(dict(row) | {"lexical_score": 1.0, "retrieval_method": "like"})
            for row in rows
            if lowered in str(row.get("content") or "").lower() or lowered in str(row.get("name") or "").lower()
        ]
        return fallback[:limit]

    def _search_text_fts(
        self,
        user_id: str,
        project: str,
        query: str,
        tenant_id: str,
        *,
        profile_key: str | None,
        statuses: tuple[str, ...],
        include_expired: bool,
        limit: int,
    ) -> list[dict]:
        terms = [t for t in (query or "").replace('"', " ").split() if t]
        if not terms:
            return []
        match = " OR ".join(f'"{term}"' for term in terms[:8])
        clauses = ["m.tenant_id=?", "m.user_id=?", "m.project=?", "m.deleted_at is null"]
        params: list[Any] = [tenant_id or "default", user_id, project]
        if statuses is not None:
            clauses.append(f"m.status in ({','.join('?' for _ in statuses)})")
            params.extend(statuses)
        if not include_expired:
            clauses.append("(m.expires_at is null or m.expires_at > ?)")
            params.append(_now())
            clauses.append("m.status != 'expired'")
        if profile_key:
            clauses.append("(m.profile_key is null or m.profile_key='' or m.profile_key=?)")
            params.append(profile_key)
        try:
            with self._c() as c:
                rows = c.execute(
                    f"""
                    select m.*, bm25(memory_fts) as lexical_score
                    from memory_fts join memory m on m.id = memory_fts.rowid
                    where memory_fts match ? and {' and '.join(clauses)}
                    order by bm25(memory_fts)
                    limit ?
                    """,
                    [match, *params, max(1, int(limit))],
                ).fetchall()
            return [
                self._row_dict(dict(row) | {"retrieval_method": "fts5", "score": float(abs(row["lexical_score"] or 0.0))})
                for row in rows
            ]
        except sqlite3.OperationalError:
            return []

    def _active_rows(
        self,
        user_id: str,
        project: str,
        tenant_id: str,
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] = ("approved",),
        include_expired: bool = False,
    ) -> list[dict]:
        sql, params = self._visible_sql(
            "select * from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
        )
        sql += " order by updated_at desc"
        with self._c() as c:
            return [dict(row) for row in c.execute(sql, params).fetchall()]

    def _dense_rank(
        self,
        rows: list[dict],
        query_emb: list[float],
        *,
        min_score: float,
        top_k: int,
    ) -> list[tuple[int, float]]:
        if not rows:
            return []
        dim = len(query_emb)
        kept: list[int] = []
        vecs: list[list[float]] = []
        for idx, row in enumerate(rows):
            v = _json_loads(row.get("embedding"), [])
            if isinstance(v, list) and len(v) == dim:
                kept.append(idx)
                vecs.append(v)
        if not kept:
            return []
        mat = np.array(vecs, dtype=np.float32)
        mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
        q = np.array(query_emb, dtype=np.float32)
        q = q / (np.linalg.norm(q) + 1e-9)
        scores = mat @ q
        order = np.argsort(-scores)[:top_k]
        return [(kept[i], float(scores[i])) for i in order if float(scores[i]) >= min_score]

    def _visible_sql(
        self,
        prefix: str,
        user_id: str,
        project: str,
        tenant_id: str,
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] | None = ("approved",),
        include_deleted: bool = False,
        include_expired: bool = False,
    ) -> tuple[str, list[Any]]:
        clauses = ["tenant_id=?", "user_id=?", "project=?"]
        params: list[Any] = [tenant_id or "default", user_id, project]
        if statuses is not None:
            clauses.append(f"status in ({','.join('?' for _ in statuses)})")
            params.extend(statuses)
        if not include_deleted:
            clauses.append("deleted_at is null")
        if not include_expired:
            clauses.append("(expires_at is null or expires_at > ?)")
            params.append(_now())
            clauses.append("status != 'expired'")
        if profile_key:
            clauses.append("(profile_key is null or profile_key='' or profile_key=?)")
            params.append(profile_key)
        return f"{prefix} where {' and '.join(clauses)}", params

    def _row_dict(self, row: sqlite3.Row | dict) -> dict:
        data = dict(row)
        data["provenance"] = _json_loads(data.pop("provenance_json", None), {})
        data["threat_scan"] = _json_loads(data.pop("threat_scan_json", None), {})
        data["expired"] = bool(data.get("expires_at") and _parse_ts(data.get("expires_at")) and _parse_ts(data.get("expires_at")) <= datetime.now())
        count = int(data.get("recall_count") or 0)
        data["recall_avg_score"] = (float(data.get("recall_score_sum") or 0.0) / count) if count else 0.0
        data["content_included"] = True
        return data

    def _sync_fts(self, c, mem_id: int) -> None:
        try:
            row = c.execute(
                "select id,content,name,tenant_id,user_id,project,profile_key,deleted_at,status from memory where id=?",
                (mem_id,),
            ).fetchone()
            if not row:
                return
            self._delete_fts(c, mem_id)
            if row["deleted_at"] or row["status"] not in {"approved", "pending_review"}:
                return
            c.execute(
                "insert into memory_fts(rowid,content,name,tenant_id,user_id,project,profile_key) values(?,?,?,?,?,?,?)",
                (
                    mem_id,
                    row["content"] or "",
                    row["name"] or "",
                    row["tenant_id"] or "default",
                    row["user_id"] or "",
                    row["project"] or "",
                    row["profile_key"] or "",
                ),
            )
        except sqlite3.OperationalError:
            pass

    def _delete_fts(self, c, mem_id: int) -> None:
        try:
            c.execute("delete from memory_fts where rowid=?", (mem_id,))
        except sqlite3.OperationalError:
            pass
