"""SQLite-backed RunTrace event repository."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_BINDING_UNTRUSTED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    canonical_run_event_v2,
    hash_run_event_v2,
    validate_workspace_state_binding_mode,
    workspace_state_build_edition,
    workspace_state_error,
)
from vango_harness.context import RunContext, WorkspaceBindingError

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

_RUN_EVENT_V4_COLUMNS = {
    "installation_scope_id": "text",
    "workspace_id": "text",
    "profile_key": "text",
    "agent_instance_id": "text",
    "workspace_version": "integer",
    "agent_instance_version": "integer",
    "hash_version": "text",
    "hash_body": "text",
}
_RUN_EVENT_V2_FIELDS = tuple(_RUN_EVENT_V4_COLUMNS)
_RUN_EVENT_V1_NULL_PREDICATE = (
    "installation_scope_id is null and workspace_id is null and profile_key is null and "
    "agent_instance_id is null and workspace_version is null and "
    "agent_instance_version is null and hash_version is null and hash_body is null"
)
_RUN_EVENT_V1_COLUMNS = (
    "event_id",
    "tenant_id",
    "run_id",
    "seq",
    "trace_id",
    "request_id",
    "thread_id",
    "user_id",
    "project",
    "agent_profile",
    "event_type",
    "payload_json",
    "created_at",
    "hash",
)
_RUN_EVENT_V2_COLUMNS = (
    *_RUN_EVENT_V1_COLUMNS,
    "installation_scope_id",
    "workspace_id",
    "profile_key",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
    "hash_version",
    "hash_body",
)
_RUN_EVENT_WORKSPACE_VERSION = 1
_RUN_EVENT_AGENT_INSTANCE_VERSION = 1
_RUN_EVENT_TRIGGER_NAMES = (
    "trg_run_events_ws_shape_v2_insert",
    "trg_run_events_ws_shape_v2_update",
)
_RUN_EVENT_INDEX_NAMES = (
    "idx_run_events_ws_run",
    "idx_run_events_ws_thread",
    "idx_run_events_ws_descriptor",
)


def _run_event_columns(c: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in c.execute("pragma table_info(run_events)")}


def _run_event_catalog_sql(c: sqlite3.Connection, name: str) -> str | None:
    row = c.execute("select sql from sqlite_master where name=?", (name,)).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def _run_event_shape_expression(prefix: str) -> str:
    all_null = " and ".join(f"{prefix}.{field} is null" for field in _RUN_EVENT_V2_FIELDS)
    all_present = " and ".join(f"{prefix}.{field} is not null" for field in _RUN_EVENT_V2_FIELDS)
    versions = (
        f"typeof({prefix}.workspace_version)='integer' and "
        f"{prefix}.workspace_version between 1 and 9223372036854775807 and "
        f"typeof({prefix}.agent_instance_version)='integer' and "
        f"{prefix}.agent_instance_version between 1 and 9223372036854775807"
    )
    profile_matches = (
        f"({prefix}.agent_profile is null or {prefix}.agent_profile='' or "
        f"{prefix}.agent_profile={prefix}.profile_key)"
    )
    v2_body = (
        f"{prefix}.hash_version='{RUN_EVENT_HASH_VERSION_V2}' and "
        f"{prefix}.project is not null and {prefix}.project<>'' and "
        f"{prefix}.profile_key is not null and {prefix}.profile_key<>'' and "
        f"{profile_matches}"
    )
    return f"(({all_null}) or (({all_present}) and {versions} and {v2_body}))"


def _run_event_v4_statements(c: sqlite3.Connection) -> list[str]:
    columns = _run_event_columns(c)
    statements = [
        f"alter table run_events add column {name} {ddl}"
        for name, ddl in _RUN_EVENT_V4_COLUMNS.items()
        if name not in columns
    ]
    statements.extend(
        [
            "create index if not exists idx_run_events_ws_run on run_events("
            "installation_scope_id,tenant_id,workspace_id,run_id,seq)",
            "create index if not exists idx_run_events_ws_thread on run_events("
            "installation_scope_id,tenant_id,workspace_id,thread_id,seq)",
            "create index if not exists idx_run_events_ws_descriptor on run_events("
            "installation_scope_id,tenant_id,workspace_id,run_id,project,user_id,profile_key)",
            "create trigger if not exists trg_run_events_ws_shape_v2_insert "
            "before insert on run_events begin "
            f"select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}') "
            f"where not {_run_event_shape_expression('new')}; end",
            "create trigger if not exists trg_run_events_ws_shape_v2_update "
            "before update on run_events begin "
            f"select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}') "
            f"where not {_run_event_shape_expression('new')}; "
            f"select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}') "
            "where old.event_id is not new.event_id; end",
        ]
    )
    return statements


def _expand_run_event_v4(c: sqlite3.Connection) -> None:
    for statement in _run_event_v4_statements(c):
        c.execute(statement)
    _validate_run_event_v4_catalog(c)


_MIGRATIONS.append(_expand_run_event_v4)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _canonical_payload(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _raise_schema_not_expanded() -> None:
    raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)


def _validate_run_event_v4_catalog(c: sqlite3.Connection) -> None:
    columns = _run_event_columns(c)
    if not set(_RUN_EVENT_V4_COLUMNS).issubset(columns):
        _raise_schema_not_expanded()
    for name in _RUN_EVENT_INDEX_NAMES:
        sql = _run_event_catalog_sql(c, name)
        if sql is None or "run_events" not in sql:
            _raise_schema_not_expanded()
    for name in _RUN_EVENT_TRIGGER_NAMES:
        sql = _run_event_catalog_sql(c, name)
        if (
            sql is None
            or WORKSPACE_STATE_INTEGRITY_ERROR not in sql
            or "hash_body" not in sql
            or RUN_EVENT_HASH_VERSION_V2 not in sql
        ):
            _raise_schema_not_expanded()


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
        except WorkspaceStateError:
            conn.rollback()
            raise
        except sqlite3.Error as exc:
            conn.rollback()
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED) from exc
        except Exception:
            conn.rollback()
            raise
    _validate_run_event_v4_catalog(conn)
    return max(current, len(_MIGRATIONS))


class RunEventRepository:
    def __init__(self, db_path: str, *, require_workspace_binding: bool | None = None):
        self.db_path = db_path
        self._require_workspace_binding = validate_workspace_state_binding_mode(
            require_workspace_binding
        )
        self._build_edition = workspace_state_build_edition()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            _apply_migrations(c)

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def _conn(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def _ctx_scope(self, ctx: RunContext):
        try:
            if self._require_workspace_binding:
                return ctx.require_workspace_binding(stage="context")
            return ctx.optional_workspace_binding(stage="context")
        except WorkspaceBindingError as exc:
            code = exc.code
            if code not in {
                WORKSPACE_BINDING_REQUIRED,
                WORKSPACE_BINDING_UNTRUSTED,
                WORKSPACE_BINDING_MISMATCH,
            }:
                code = WORKSPACE_BINDING_UNTRUSTED
            raise workspace_state_error(code) from exc

    @staticmethod
    def _scope_values(authority: object) -> dict[str, object]:
        try:
            return {
                "installation_scope_id": authority.installation_scope_id,
                "tenant_id": authority.tenant_id,
                "workspace_id": authority.workspace_id,
                "project": authority.project_id,
                "profile_key": authority.profile_key,
                "agent_instance_id": authority.agent_instance_id,
            }
        except AttributeError as exc:
            raise workspace_state_error(WORKSPACE_BINDING_REQUIRED) from exc

    @staticmethod
    def _scope_where(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return (
            f"{prefix}installation_scope_id=? and {prefix}tenant_id=? and "
            f"{prefix}workspace_id=? and {prefix}project=? and "
            f"{prefix}profile_key=? and {prefix}agent_instance_id=?"
        )

    @staticmethod
    def _scope_params(scope: dict[str, object]) -> tuple[object, ...]:
        return (
            scope["installation_scope_id"],
            scope["tenant_id"],
            scope["workspace_id"],
            scope["project"],
            scope["profile_key"],
            scope["agent_instance_id"],
        )

    def append(self, ctx: RunContext, event_type: str, payload: dict | None = None) -> dict:
        scope_snapshot = self._ctx_scope(ctx)
        if scope_snapshot is not None:
            return self._append_v2(ctx, scope_snapshot, event_type, payload)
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

    def _append_v2(
        self,
        ctx: RunContext,
        scope_snapshot: object,
        event_type: str,
        payload: dict | None = None,
    ) -> dict:
        scope = self._scope_values(scope_snapshot)
        payload_json = _canonical_payload(payload or {})
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "select max(seq) from run_events where tenant_id=? and run_id=?",
                (scope["tenant_id"], ctx.run_id),
            ).fetchone()
            seq = (row[0] or 0) + 1
            event_id = str(uuid.uuid4())
            created_at = _now_utc()
            fields = {
                "event_id": event_id,
                "installation_scope_id": scope["installation_scope_id"],
                "tenant_id": scope["tenant_id"],
                "workspace_id": scope["workspace_id"],
                "run_id": ctx.run_id,
                "seq": seq,
                "trace_id": ctx.trace_id or None,
                "request_id": ctx.request_id or None,
                "thread_id": ctx.thread_id or None,
                "user_id": ctx.identity.user_id or None,
                "project": scope["project"],
                "profile_key": scope["profile_key"],
                "agent_instance_id": scope["agent_instance_id"],
                "event_type": event_type,
                "payload_json": payload_json,
                "created_at": created_at,
                "hash_version": RUN_EVENT_HASH_VERSION_V2,
            }
            hash_body = canonical_run_event_v2(fields)
            h = hashlib.sha256(hash_body.encode("utf-8")).hexdigest()
            con.execute(
                "insert into run_events("
                "event_id,tenant_id,run_id,seq,trace_id,request_id,thread_id,"
                "user_id,project,agent_profile,event_type,payload_json,created_at,hash,"
                "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                "workspace_version,agent_instance_version,hash_version,hash_body"
                ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    scope["tenant_id"],
                    ctx.run_id,
                    seq,
                    ctx.trace_id or None,
                    ctx.request_id or None,
                    ctx.thread_id or None,
                    ctx.identity.user_id or None,
                    scope["project"],
                    scope["profile_key"],
                    event_type,
                    payload_json,
                    created_at,
                    h,
                    scope["installation_scope_id"],
                    scope["workspace_id"],
                    scope["profile_key"],
                    scope["agent_instance_id"],
                    _RUN_EVENT_WORKSPACE_VERSION,
                    _RUN_EVENT_AGENT_INSTANCE_VERSION,
                    RUN_EVENT_HASH_VERSION_V2,
                    hash_body,
                ),
            )
            con.execute("COMMIT")
            out = dict(fields)
            out["workspace_version"] = _RUN_EVENT_WORKSPACE_VERSION
            out["agent_instance_version"] = _RUN_EVENT_AGENT_INSTANCE_VERSION
            out["agent_profile"] = scope["profile_key"]
            out["hash_body"] = hash_body
            out["hash"] = h
            out["payload"] = payload or {}
            return out
        except WorkspaceStateError:
            con.execute("ROLLBACK")
            raise
        except sqlite3.IntegrityError as exc:
            con.execute("ROLLBACK")
            message = str(exc)
            code = (
                WORKSPACE_STATE_INTEGRITY_ERROR
                if WORKSPACE_STATE_INTEGRITY_ERROR in message
                else WORKSPACE_STATE_SCHEMA_NOT_EXPANDED
            )
            raise workspace_state_error(code) from exc
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def insert_event(self, event: dict) -> dict:
        """Insert an already materialized event, used by dual-write secondaries."""
        if event.get("hash_version") == RUN_EVENT_HASH_VERSION_V2:
            return self._insert_event_v2(event)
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

    def _insert_event_v2(self, event: dict) -> dict:
        fields = {
            "event_id": event.get("event_id"),
            "installation_scope_id": event.get("installation_scope_id"),
            "tenant_id": event.get("tenant_id") or "default",
            "workspace_id": event.get("workspace_id"),
            "run_id": event.get("run_id"),
            "seq": int(event.get("seq") or 0),
            "trace_id": event.get("trace_id"),
            "request_id": event.get("request_id"),
            "thread_id": event.get("thread_id"),
            "user_id": event.get("user_id"),
            "project": event.get("project"),
            "profile_key": event.get("profile_key"),
            "agent_instance_id": event.get("agent_instance_id"),
            "event_type": event.get("event_type"),
            "payload_json": event.get("payload_json")
            or _canonical_payload(event.get("payload") or {}),
            "created_at": event.get("created_at"),
            "hash_version": RUN_EVENT_HASH_VERSION_V2,
        }
        hash_body = event.get("hash_body")
        if type(hash_body) is not str or not hash_body:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        try:
            canonical_body = canonical_run_event_v2(fields)
        except WorkspaceStateError:
            raise
        if hash_body != canonical_body:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        h = event.get("hash")
        if h != hash_run_event_v2(fields):
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        with self._conn() as c:
            try:
                c.execute(
                    "insert into run_events("
                    "event_id,tenant_id,run_id,seq,trace_id,request_id,thread_id,"
                    "user_id,project,agent_profile,event_type,payload_json,created_at,hash,"
                    "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                    "workspace_version,agent_instance_version,hash_version,hash_body"
                    ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        fields["event_id"],
                        fields["tenant_id"],
                        fields["run_id"],
                        fields["seq"],
                        fields["trace_id"],
                        fields["request_id"],
                        fields["thread_id"],
                        fields["user_id"],
                        fields["project"],
                        event.get("agent_profile") or fields["profile_key"],
                        fields["event_type"],
                        fields["payload_json"],
                        fields["created_at"],
                        h,
                        fields["installation_scope_id"],
                        fields["workspace_id"],
                        fields["profile_key"],
                        fields["agent_instance_id"],
                        int(event.get("workspace_version") or 0),
                        int(event.get("agent_instance_version") or 0),
                        RUN_EVENT_HASH_VERSION_V2,
                        hash_body,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                message = str(exc)
                if WORKSPACE_STATE_INTEGRITY_ERROR in message:
                    raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR) from exc
                raise
        out = dict(event)
        try:
            out["payload"] = json.loads(str(fields["payload_json"]))
        except json.JSONDecodeError:
            out["payload"] = {}
        return out

    def list_by_run(
        self,
        tenant_id: str,
        run_id: str,
        limit: int = 500,
        *,
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 1000))
        if authority is not None:
            scope = self._scope_values(authority)
            if scope["tenant_id"] != tenant_id:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            with self._conn() as c:
                ids = c.execute(
                    "select event_id from run_events where "
                    f"{self._scope_where()} and run_id=? order by seq limit ?",
                    (*self._scope_params(scope), run_id, limit),
                ).fetchall()
                if not ids:
                    return []
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V2_COLUMNS)
                    + " from run_events where "
                    f"{self._scope_where()} and run_id=? order by seq limit ?",
                    (*self._scope_params(scope), run_id, limit),
                ).fetchall()
            return [self._decode(r) for r in rows]
        with self._conn() as c:
            rows = c.execute(
                "select "
                + ",".join(_RUN_EVENT_V1_COLUMNS)
                + " from run_events where tenant_id=? and run_id=? and "
                + _RUN_EVENT_V1_NULL_PREDICATE
                + " order by seq limit ?",
                (tenant_id, run_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def describe_run(
        self,
        tenant_id: str,
        run_id: str,
        *,
        authority: object | None = None,
    ) -> dict | None:
        """Return a payload-free descriptor used for auth-before-read.

        This query deliberately avoids payload_json.  Scope/owner anomalies are
        surfaced as integrity_error so the gateway can fail closed before any
        event body is read.
        """
        tenant_id = tenant_id or "default"
        if authority is not None:
            scope = self._scope_values(authority)
            if scope["tenant_id"] != tenant_id:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            where_sql = f"{self._scope_where()} and run_id=?"
            params: tuple[object, ...] = (*self._scope_params(scope), run_id)
            profile_column = "profile_key"
        else:
            where_sql = "tenant_id=? and run_id=? and installation_scope_id is null"
            params = (tenant_id, run_id)
            profile_column = "agent_profile"
        with self._conn() as c:
            row = c.execute(
                f"""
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
                  min({profile_column}) as agent_profile,
                  count(distinct project) as project_distinct,
                  count(distinct user_id) as owner_distinct,
                  count(distinct thread_id) as thread_distinct,
                  count(distinct {profile_column}) as profile_distinct,
                  sum(case when project is null or project='' then 1 else 0 end) as project_missing,
                  sum(case when user_id is null or user_id='' then 1 else 0 end) as owner_missing
                from run_events
                where {where_sql}
                group by run_id
                """,
                params,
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

    def list_run_window(
        self,
        tenant_id: str,
        run_id: str,
        limit: int = 500,
        *,
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 500))
        if authority is not None:
            return self.list_by_run(
                tenant_id,
                run_id,
                limit,
                authority=authority,
            )
        with self._conn() as c:
            rows = c.execute(
                "select "
                + ",".join(_RUN_EVENT_V1_COLUMNS)
                + " from run_events where tenant_id=? and run_id=? and "
                + _RUN_EVENT_V1_NULL_PREDICATE
                + " order by seq asc limit ?",
                (tenant_id, run_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def list_by_thread(
        self,
        tenant_id: str,
        thread_id: str,
        limit: int = 500,
        *,
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 5000))
        if authority is not None:
            scope = self._scope_values(authority)
            if scope["tenant_id"] != tenant_id:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            with self._conn() as c:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V2_COLUMNS)
                    + " from run_events where "
                    + self._scope_where()
                    + " and thread_id=? order by rowid limit ?",
                    (*self._scope_params(scope), thread_id, limit),
                ).fetchall()
            return [self._decode(row) for row in rows]
        with self._conn() as c:
            rows = c.execute(
                "select "
                + ",".join(_RUN_EVENT_V1_COLUMNS)
                + " from run_events where tenant_id=? and thread_id=? and "
                + _RUN_EVENT_V1_NULL_PREDICATE
                + " order by rowid limit ?",
                (tenant_id, thread_id, limit),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def list_recent(
        self,
        tenant_id: str,
        *,
        project: str | None = None,
        limit: int = 500,
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 500), 5000))
        if authority is not None:
            scope = self._scope_values(authority)
            if (
                scope["tenant_id"] != tenant_id
                or (project is not None and project != scope["project"])
            ):
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            with self._conn() as c:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V2_COLUMNS)
                    + " from run_events where "
                    + self._scope_where()
                    + " order by rowid desc limit ?",
                    (*self._scope_params(scope), limit),
                ).fetchall()
            return [self._decode(row) for row in reversed(rows)]
        with self._conn() as c:
            if project:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V1_COLUMNS)
                    + " from run_events where tenant_id=? and project=? and "
                    + _RUN_EVENT_V1_NULL_PREDICATE
                    + " order by rowid desc limit ?",
                    (tenant_id, project, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V1_COLUMNS)
                    + " from run_events where tenant_id=? and "
                    + _RUN_EVENT_V1_NULL_PREDICATE
                    + " order by rowid desc limit ?",
                    (tenant_id, limit),
                ).fetchall()
        return [self._decode(r) for r in reversed(rows)]

    def list_recent_all(self, *, project: str | None = None, limit: int = 1000) -> list[dict]:
        limit = max(1, min(int(limit or 1000), 10000))
        with self._conn() as c:
            if project:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V1_COLUMNS)
                    + " from run_events where project=? and "
                    + _RUN_EVENT_V1_NULL_PREDICATE
                    + " order by rowid desc limit ?",
                    (project, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V1_COLUMNS)
                    + " from run_events where "
                    + _RUN_EVENT_V1_NULL_PREDICATE
                    + " order by rowid desc limit ?",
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
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 100), 500))
        if authority is not None:
            scope = self._scope_values(authority)
            if (
                scope["tenant_id"] != tenant_id
                or (project is not None and project != scope["project"])
            ):
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            where = [self._scope_where()]
            params: list[Any] = list(self._scope_params(scope))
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
                    latest = c.execute(
                        "select "
                        + ",".join(_RUN_EVENT_V2_COLUMNS)
                        + " from run_events where rowid=? and "
                        + self._scope_where(),
                        (group["last_rowid"], *self._scope_params(scope)),
                    ).fetchone()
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
                where {where_sql} and {_RUN_EVENT_V1_NULL_PREDICATE}
                group by run_id
                order by last_rowid desc
                limit ?
                """,
                [*params, limit],
            ).fetchall()
            out = []
            for group in groups:
                latest = c.execute(
                    "select "
                    + ",".join(_RUN_EVENT_V1_COLUMNS)
                    + " from run_events where rowid=?",
                    (group["last_rowid"],),
                ).fetchone()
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
        if out.get("hash_version") == RUN_EVENT_HASH_VERSION_V2:
            hash_body = out.get("hash_body")
            if (
                type(hash_body) is not str
                or hashlib.sha256(hash_body.encode("utf-8")).hexdigest() != out.get("hash")
            ):
                raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
            fields = {
                key: out.get(key)
                for key in (
                    "event_id",
                    "installation_scope_id",
                    "tenant_id",
                    "workspace_id",
                    "run_id",
                    "seq",
                    "trace_id",
                    "request_id",
                    "thread_id",
                    "user_id",
                    "project",
                    "profile_key",
                    "agent_instance_id",
                    "event_type",
                    "payload_json",
                    "created_at",
                    "hash_version",
                )
            }
            if canonical_run_event_v2(fields) != hash_body:
                raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        try:
            out["payload"] = json.loads(out.get("payload_json") or "{}")
        except json.JSONDecodeError:
            out["payload"] = {}
        return out
