"""SQLite-backed RunTrace event repository."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from vango_harness.context import RunContext

DDL = """
create table if not exists run_events(
  event_id text primary key,
  tenant_id text not null,
  run_id text not null,
  seq integer not null,
  trace_id text,
  request_id text,
  thread_id text,
  user_id text,
  project text,
  agent_profile text,
  event_type text not null,
  payload_json text not null,
  created_at text not null,
  hash text not null,
  unique(tenant_id, run_id, seq)
);
create index if not exists idx_run_events_run on run_events(tenant_id, run_id, seq);
create index if not exists idx_run_events_thread on run_events(tenant_id, thread_id, seq);
create index if not exists idx_run_events_tenant_created on run_events(tenant_id, created_at);
create index if not exists idx_run_events_request on run_events(request_id);
create index if not exists idx_run_events_trace on run_events(trace_id);
create index if not exists idx_run_events_descriptor on run_events(tenant_id, run_id, project, user_id, agent_profile);
"""

_MIGRATIONS = [
    lambda c: c.executescript(DDL),
    lambda c: c.executescript(
        "create index if not exists idx_run_events_tenant_created on run_events(tenant_id, created_at);"
    ),
    lambda c: c.executescript(
        "create index if not exists idx_run_events_descriptor on run_events(tenant_id, run_id, project, user_id, agent_profile);"
    ),
]


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _apply_migrations(conn: sqlite3.Connection) -> int:
    """Run run_events migrations without sharing audit's schema_meta version."""
    conn.execute("create table if not exists run_event_schema_meta(version integer not null)")
    conn.commit()
    row = conn.execute("select max(version) from run_event_schema_meta").fetchone()
    current = row[0] if row and row[0] is not None else 0
    for i, mig in enumerate(_MIGRATIONS, start=1):
        if i <= current:
            continue
        try:
            mig(conn)
            conn.execute("insert into run_event_schema_meta(version) values(?)", (i,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return max(current, len(_MIGRATIONS))


class RunEventRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            _apply_migrations(c)

    def _conn(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def append(self, ctx: RunContext, event_type: str, payload: dict | None = None) -> dict:
        tenant_id = ctx.tenant_id or "default"
        payload_json = _json_dumps(payload or {})
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "select max(seq) from run_events where tenant_id=? and run_id=?",
                (tenant_id, ctx.run_id),
            ).fetchone()
            seq = (row[0] or 0) + 1
            event_id = str(uuid.uuid4())
            created_at = _now()
            fields = {
                "event_id": event_id,
                "tenant_id": tenant_id,
                "run_id": ctx.run_id,
                "seq": seq,
                "trace_id": ctx.trace_id,
                "request_id": ctx.request_id,
                "thread_id": ctx.thread_id,
                "user_id": ctx.identity.user_id,
                "project": ctx.project,
                "agent_profile": ctx.state.get("agent_profile"),
                "event_type": event_type,
                "payload_json": payload_json,
                "created_at": created_at,
            }
            body = _json_dumps(fields)
            h = hashlib.sha256(body.encode("utf-8")).hexdigest()
            con.execute(
                "insert into run_events(event_id,tenant_id,run_id,seq,trace_id,request_id,thread_id,"
                "user_id,project,agent_profile,event_type,payload_json,created_at,hash) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id, tenant_id, ctx.run_id, seq, ctx.trace_id, ctx.request_id, ctx.thread_id,
                    ctx.identity.user_id, ctx.project, ctx.state.get("agent_profile"), event_type,
                    payload_json, created_at, h,
                ),
            )
            con.execute("COMMIT")
            out = dict(fields)
            out["hash"] = h
            out["payload"] = payload or {}
            return out
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def insert_event(self, event: dict) -> dict:
        """Insert an already materialized event, used by dual-write secondaries."""
        payload_json = event.get("payload_json") or _json_dumps(event.get("payload") or {})
        fields = {
            "event_id": event["event_id"],
            "tenant_id": event.get("tenant_id") or "default",
            "run_id": event["run_id"],
            "seq": int(event["seq"]),
            "trace_id": event.get("trace_id"),
            "request_id": event.get("request_id"),
            "thread_id": event.get("thread_id"),
            "user_id": event.get("user_id"),
            "project": event.get("project"),
            "agent_profile": event.get("agent_profile"),
            "event_type": event["event_type"],
            "payload_json": payload_json,
            "created_at": event.get("created_at") or _now(),
        }
        h = event.get("hash")
        if not h:
            h = hashlib.sha256(_json_dumps(fields).encode("utf-8")).hexdigest()
        with self._conn() as c:
            c.execute(
                "insert into run_events(event_id,tenant_id,run_id,seq,trace_id,request_id,thread_id,"
                "user_id,project,agent_profile,event_type,payload_json,created_at,hash) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    fields["event_id"], fields["tenant_id"], fields["run_id"], fields["seq"],
                    fields["trace_id"], fields["request_id"], fields["thread_id"], fields["user_id"],
                    fields["project"], fields["agent_profile"], fields["event_type"], payload_json,
                    fields["created_at"], h,
                ),
            )
        out = dict(fields)
        out["hash"] = h
        try:
            out["payload"] = json.loads(payload_json)
        except json.JSONDecodeError:
            out["payload"] = {}
        return out

    def list_by_run(self, tenant_id: str, run_id: str, limit: int = 500) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 1000))
        with self._conn() as c:
            rows = c.execute(
                "select * from run_events where tenant_id=? and run_id=? order by seq limit ?",
                (tenant_id, run_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def describe_run(self, tenant_id: str, run_id: str) -> dict | None:
        """Return a payload-free descriptor used for auth-before-read.

        This query deliberately avoids payload_json.  Scope/owner anomalies are
        surfaced as integrity_error so the gateway can fail closed before any
        event body is read.
        """
        tenant_id = tenant_id or "default"
        with self._conn() as c:
            row = c.execute(
                """
                select
                  run_id,
                  count(*) as event_count,
                  min(created_at) as started_at,
                  max(created_at) as updated_at,
                  min(project) as project,
                  min(user_id) as owner_user_id,
                  min(thread_id) as thread_id,
                  min(trace_id) as trace_id,
                  min(request_id) as request_id,
                  min(agent_profile) as agent_profile,
                  count(distinct project) as project_distinct,
                  count(distinct user_id) as owner_distinct,
                  count(distinct thread_id) as thread_distinct,
                  count(distinct agent_profile) as profile_distinct,
                  sum(case when project is null or project='' then 1 else 0 end) as project_missing,
                  sum(case when user_id is null or user_id='' then 1 else 0 end) as owner_missing
                from run_events
                where tenant_id=? and run_id=?
                group by run_id
                """,
                (tenant_id, run_id),
            ).fetchone()
        if row is None:
            return None
        out = dict(row)
        integrity: list[str] = []
        if int(out.get("project_missing") or 0) > 0:
            integrity.append("missing_project")
        if int(out.get("owner_missing") or 0) > 0:
            integrity.append("missing_owner")
        if int(out.get("project_distinct") or 0) != 1:
            integrity.append("mixed_project")
        if int(out.get("owner_distinct") or 0) != 1:
            integrity.append("mixed_owner")
        if int(out.get("thread_distinct") or 0) > 1:
            integrity.append("mixed_thread")
        if int(out.get("profile_distinct") or 0) > 1:
            integrity.append("mixed_profile")
        return {
            "tenant_id": tenant_id,
            "run_id": out.get("run_id"),
            "project": out.get("project"),
            "owner_user_id": out.get("owner_user_id"),
            "thread_id": out.get("thread_id"),
            "trace_id": out.get("trace_id"),
            "request_id": out.get("request_id"),
            "agent_profile": out.get("agent_profile"),
            "classification": "confidential",
            "event_count": int(out.get("event_count") or 0),
            "started_at": out.get("started_at"),
            "updated_at": out.get("updated_at"),
            "integrity_error": ",".join(integrity) if integrity else None,
        }

    def list_run_window(self, tenant_id: str, run_id: str, limit: int = 500) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 500))
        with self._conn() as c:
            rows = c.execute(
                "select * from run_events where tenant_id=? and run_id=? order by seq asc limit ?",
                (tenant_id, run_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def list_by_thread(self, tenant_id: str, thread_id: str, limit: int = 500) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 5000))
        with self._conn() as c:
            rows = c.execute(
                "select * from run_events where tenant_id=? and thread_id=? order by rowid limit ?",
                (tenant_id, thread_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def list_recent(self, tenant_id: str, *, project: str | None = None, limit: int = 500) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 5000))
        with self._conn() as c:
            if project:
                rows = c.execute(
                    "select * from run_events where tenant_id=? and project=? order by rowid desc limit ?",
                    (tenant_id, project, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    "select * from run_events where tenant_id=? order by rowid desc limit ?",
                    (tenant_id, limit),
                ).fetchall()
        return [self._decode(r) for r in reversed(rows)]

    def list_recent_all(self, *, project: str | None = None, limit: int = 1000) -> list[dict]:
        limit = max(1, min(int(limit or 1000), 10000))
        with self._conn() as c:
            if project:
                rows = c.execute(
                    "select * from run_events where project=? order by rowid desc limit ?",
                    (project, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    "select * from run_events order by rowid desc limit ?",
                    (limit,),
                ).fetchall()
        return [self._decode(r) for r in reversed(rows)]

    def list_run_summaries(
        self,
        tenant_id: str,
        *,
        project: str | None = None,
        user_id: str | None = None,
        event_type: str | None = None,
        run_id: str | None = None,
        thread_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 100), 500))
        where = ["tenant_id=?"]
        params: list[Any] = [tenant_id]
        if project:
            where.append("project=?")
            params.append(project)
        if user_id:
            where.append("user_id=?")
            params.append(user_id)
        if event_type:
            where.append("event_type=?")
            params.append(event_type)
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if thread_id:
            where.append("thread_id=?")
            params.append(thread_id)
        where_sql = " and ".join(where)
        with self._conn() as c:
            groups = c.execute(
                f"""
                select
                  run_id,
                  min(created_at) as started_at,
                  max(created_at) as updated_at,
                  count(*) as event_count,
                  max(rowid) as last_rowid
                from run_events
                where {where_sql}
                group by run_id
                order by last_rowid desc
                limit ?
                """,
                [*params, limit],
            ).fetchall()
            out = []
            for group in groups:
                latest = c.execute("select * from run_events where rowid=?", (group["last_rowid"],)).fetchone()
                latest_decoded = self._decode(latest) if latest else {}
                out.append(
                    {
                        "tenant_id": tenant_id,
                        "run_id": group["run_id"],
                        "thread_id": latest_decoded.get("thread_id"),
                        "trace_id": latest_decoded.get("trace_id"),
                        "request_id": latest_decoded.get("request_id"),
                        "user_id": latest_decoded.get("user_id"),
                        "project": latest_decoded.get("project"),
                        "agent_profile": latest_decoded.get("agent_profile"),
                        "started_at": group["started_at"],
                        "updated_at": group["updated_at"],
                        "event_count": int(group["event_count"] or 0),
                        "last_event_type": latest_decoded.get("event_type"),
                        "last_event_hash": latest_decoded.get("hash"),
                    }
                )
        return out

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        out = dict(row)
        try:
            out["payload"] = json.loads(out.get("payload_json") or "{}")
        except json.JSONDecodeError:
            out["payload"] = {}
        return out
