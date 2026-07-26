from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .migrations import apply_migrations

DDL = """
create table if not exists conversations(
  id text, tenant_id text not null default 'default', user_id text, title text, project text,
  created_at text, updated_at text,
  primary key(tenant_id, id)
);
create index if not exists idx_conv_user on conversations(user_id, updated_at);
create index if not exists idx_conv_tenant_user_project on conversations(tenant_id, user_id, project, updated_at);
create table if not exists messages(
  id integer primary key autoincrement, tenant_id text not null default 'default', conversation_id text, role text,
  content text, meta text, created_at text
);
create index if not exists idx_msg_conv on messages(conversation_id, id);
create index if not exists idx_msg_tenant_conv on messages(tenant_id, conversation_id, id);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _add_pinned_col(c) -> None:
    cols = {r[1] for r in c.execute("PRAGMA table_info(conversations)")}
    if "pinned" not in cols:
        c.execute("alter table conversations add column pinned integer default 0")


def _add_tenant_cols(c) -> None:
    conv_cols = {r[1] for r in c.execute("PRAGMA table_info(conversations)")}
    if "tenant_id" not in conv_cols:
        c.execute("alter table conversations add column tenant_id text not null default 'default'")
    msg_cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
    if "tenant_id" not in msg_cols:
        c.execute("alter table messages add column tenant_id text not null default 'default'")
    c.execute("create index if not exists idx_conv_tenant_user_project on conversations(tenant_id, user_id, project, updated_at)")
    c.execute("create index if not exists idx_msg_tenant_conv on messages(tenant_id, conversation_id, id)")


def _setup_messages_fts(c) -> None:
    try:
        c.execute(
            "create virtual table if not exists messages_fts using fts5("
            "content, tenant_id unindexed, conversation_id unindexed, role unindexed, created_at unindexed)"
        )
        c.execute("delete from messages_fts")
        rows = c.execute("select id, content, tenant_id, conversation_id, role, created_at from messages").fetchall()
        for row in rows:
            c.execute(
                "insert into messages_fts(rowid,content,tenant_id,conversation_id,role,created_at) values(?,?,?,?,?,?)",
                (row["id"], row["content"] or "", row["tenant_id"] or "default", row["conversation_id"], row["role"], row["created_at"]),
            )
    except sqlite3.OperationalError:
        pass


def _add_feedback_table(c) -> None:
    c.executescript("""
    create table if not exists message_feedback(
      id integer primary key autoincrement,
      tenant_id text not null default 'default',
      conversation_id text not null,
      message_ts text not null,
      rating text not null,
      categories text,
      note text,
      user_id text,
      created_at text not null,
      unique(tenant_id, conversation_id, message_ts)
    );
    create index if not exists idx_feedback_conv on message_feedback(tenant_id, conversation_id);
    """)


_MIGRATIONS = [
    lambda c: c.executescript(DDL),
    _add_pinned_col,
    _add_tenant_cols,
    _setup_messages_fts,
    _add_feedback_table,
]


class SessionRepository:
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

    def create_conversation(self, user_id: str, title: str, project: str, conv_id: str, tenant_id: str = "default") -> str:
        now = _now()
        with self._c() as c:
            c.execute(
                "insert or ignore into conversations(id,tenant_id,user_id,title,project,created_at,updated_at) "
                "values(?,?,?,?,?,?,?)",
                (conv_id, tenant_id or "default", user_id, (title or "New conversation")[:40], project, now, now),
            )
        return conv_id

    def get_conversation(self, conv_id: str, tenant_id: str = "default") -> dict | None:
        with self._c() as c:
            row = c.execute(
                "select * from conversations where id=? and tenant_id=?",
                (conv_id, tenant_id or "default"),
            ).fetchone()
        return dict(row) if row else None

    def list_conversations(
        self, user_id: str, project: str | None = None, limit: int = 50, tenant_id: str = "default"
    ) -> list[dict]:
        sql = "select id,title,project,created_at,updated_at,pinned,tenant_id from conversations where tenant_id=? and user_id=?"
        params: list = [tenant_id or "default", user_id]
        if project:
            sql += " and project=?"
            params.append(project)
        sql += " order by pinned desc, updated_at desc limit ?"
        params.append(limit)
        with self._c() as c:
            return [dict(row) for row in c.execute(sql, params).fetchall()]

    def rename_conversation(self, conv_id: str, title: str, tenant_id: str = "default") -> None:
        with self._c() as c:
            c.execute(
                "update conversations set title=?, updated_at=? where id=? and tenant_id=?",
                (title[:40], _now(), conv_id, tenant_id or "default"),
            )

    def set_pinned(self, conv_id: str, pinned: bool, tenant_id: str = "default") -> None:
        with self._c() as c:
            c.execute(
                "update conversations set pinned=? where id=? and tenant_id=?",
                (1 if pinned else 0, conv_id, tenant_id or "default"),
            )

    def delete_conversation(self, conv_id: str, tenant_id: str = "default") -> None:
        tenant = tenant_id or "default"
        with self._c() as c:
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where conversation_id=? and tenant_id=?",
                    (conv_id, tenant),
                ).fetchall()
            ]
            self._delete_fts(c, ids)
            c.execute("delete from messages where conversation_id=? and tenant_id=?", (conv_id, tenant))
            c.execute("delete from message_feedback where conversation_id=? and tenant_id=?", (conv_id, tenant))
            c.execute("delete from conversations where id=? and tenant_id=?", (conv_id, tenant))

    def clear_conversation_history(self, conv_id: str, tenant_id: str = "default") -> int:
        tenant = tenant_id or "default"
        with self._c() as c:
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where conversation_id=? and tenant_id=?",
                    (conv_id, tenant),
                ).fetchall()
            ]
            self._delete_fts(c, ids)
            c.execute("delete from messages where conversation_id=? and tenant_id=?", (conv_id, tenant))
            c.execute("delete from message_feedback where conversation_id=? and tenant_id=?", (conv_id, tenant))
            c.execute(
                "update conversations set updated_at=? where id=? and tenant_id=?",
                (_now(), conv_id, tenant),
            )
            return len(ids)

    def add_message(
        self, conv_id: str, role: str, content: str, meta: dict | None = None, tenant_id: str = "default"
    ) -> None:
        with self._c() as c:
            cur = c.execute(
                "insert into messages(tenant_id,conversation_id,role,content,meta,created_at) values(?,?,?,?,?,?)",
                (tenant_id or "default", conv_id, role, content, json.dumps(meta or {}, ensure_ascii=False), _now()),
            )
            self._sync_fts(c, int(cur.lastrowid))

    def list_messages(self, conv_id: str, limit: int = 200, tenant_id: str = "default") -> list[dict]:
        with self._c() as c:
            rows = c.execute(
                "select role,content,meta,created_at,tenant_id from messages "
                "where tenant_id=? and conversation_id=? order by id limit ?",
                (tenant_id or "default", conv_id, limit),
            ).fetchall()
        return [
            {
                "role": row["role"],
                "content": row["content"],
                "meta": json.loads(row["meta"] or "{}"),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def search_messages(
        self,
        user_id: str,
        query: str,
        *,
        project: str | None = None,
        tenant_id: str = "default",
        limit: int = 20,
    ) -> list[dict]:
        q = (query or "").strip()
        if not q:
            return []
        try:
            with self._c() as c:
                sql = (
                    "select m.id, m.conversation_id, m.role, m.content, m.created_at, c.title, c.project, c.tenant_id "
                    "from messages_fts f join messages m on m.id=f.rowid "
                    "join conversations c on c.tenant_id=m.tenant_id and c.id=m.conversation_id "
                    "where messages_fts match ? and c.tenant_id=? and c.user_id=?"
                )
                params: list = [_fts_query(q), tenant_id or "default", user_id]
                if project:
                    sql += " and c.project=?"
                    params.append(project)
                sql += " order by rank limit ?"
                params.append(max(1, int(limit)))
                rows = c.execute(sql, params).fetchall()
                if rows:
                    return [dict(row) | {"retrieval_method": "fts5"} for row in rows]
        except sqlite3.OperationalError:
            pass
        like = f"%{q}%"
        sql = (
            "select m.id, m.conversation_id, m.role, m.content, m.created_at, c.title, c.project, c.tenant_id "
            "from messages m join conversations c on c.tenant_id=m.tenant_id and c.id=m.conversation_id "
            "where c.tenant_id=? and c.user_id=? and m.content like ?"
        )
        params = [tenant_id or "default", user_id, like]
        if project:
            sql += " and c.project=?"
            params.append(project)
        sql += " order by m.id desc limit ?"
        params.append(max(1, int(limit)))
        with self._c() as c:
            return [dict(row) | {"retrieval_method": "like"} for row in c.execute(sql, params).fetchall()]

    def truncate(self, conv_id: str, keep: int, tenant_id: str = "default") -> None:
        keep = max(0, int(keep))
        with self._c() as c:
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where tenant_id=? and conversation_id=? order by id",
                    (tenant_id or "default", conv_id),
                ).fetchall()
            ]
            drop = ids[keep:]
            if drop:
                qs = ",".join("?" * len(drop))
                c.execute(f"delete from messages where id in ({qs})", drop)
                self._delete_fts(c, drop)

    def touch(self, conv_id: str, tenant_id: str = "default") -> None:
        with self._c() as c:
            c.execute(
                "update conversations set updated_at=? where id=? and tenant_id=?",
                (_now(), conv_id, tenant_id or "default"),
            )

    def upsert_feedback(
        self,
        conv_id: str,
        message_ts: str,
        rating: str,
        categories: list[str] | None = None,
        note: str | None = None,
        user_id: str | None = None,
        tenant_id: str = "default",
    ) -> dict:
        now = _now()
        cats = json.dumps(categories or [], ensure_ascii=False) if categories else None
        with self._c() as c:
            c.execute(
                "insert into message_feedback(tenant_id,conversation_id,message_ts,rating,categories,note,user_id,created_at) "
                "values(?,?,?,?,?,?,?,?) "
                "on conflict(tenant_id,conversation_id,message_ts) do update set "
                "rating=excluded.rating, categories=excluded.categories, note=excluded.note, created_at=excluded.created_at",
                (tenant_id or "default", conv_id, message_ts, rating, cats, note, user_id, now),
            )
        return {"conversation_id": conv_id, "message_ts": message_ts, "rating": rating}

    def list_feedback(self, conv_id: str, tenant_id: str = "default") -> list[dict]:
        with self._c() as c:
            rows = c.execute(
                "select message_ts, rating, categories, note, created_at from message_feedback "
                "where tenant_id=? and conversation_id=? order by id",
                (tenant_id or "default", conv_id),
            ).fetchall()
        out = []
        for row in rows:
            cats = None
            if row["categories"]:
                try:
                    cats = json.loads(row["categories"])
                except json.JSONDecodeError:
                    cats = None
            out.append({
                "message_ts": row["message_ts"],
                "rating": row["rating"],
                "categories": cats,
                "note": row["note"],
                "created_at": row["created_at"],
            })
        return out

    def _sync_fts(self, c, message_id: int) -> None:
        try:
            row = c.execute(
                "select id, content, tenant_id, conversation_id, role, created_at from messages where id=?",
                (message_id,),
            ).fetchone()
            if not row:
                return
            c.execute("delete from messages_fts where rowid=?", (message_id,))
            c.execute(
                "insert into messages_fts(rowid,content,tenant_id,conversation_id,role,created_at) values(?,?,?,?,?,?)",
                (row["id"], row["content"] or "", row["tenant_id"], row["conversation_id"], row["role"], row["created_at"]),
            )
        except sqlite3.OperationalError:
            pass

    def _delete_fts(self, c, message_ids: list[int]) -> None:
        try:
            for message_id in message_ids:
                c.execute("delete from messages_fts where rowid=?", (message_id,))
        except sqlite3.OperationalError:
            pass


def _fts_query(query: str) -> str:
    tokens = [part.replace('"', " ").strip() for part in query.split() if part.strip()]
    return " OR ".join(f'"{token}"' for token in tokens) if tokens else '""'
