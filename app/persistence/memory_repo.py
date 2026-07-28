from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from app.persistence.workspace_state_sqlite import normalize_state_access
from app.memory.retrieval import bm25_rank, rrf_fuse
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    validate_workspace_state_binding_mode,
    workspace_state_build_edition,
    workspace_state_error,
)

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

_MEMORY_V5_COLUMNS = {
    "installation_scope_id": "text",
    "workspace_id": "text",
    "agent_instance_id": "text",
    "workspace_version": "integer",
    "agent_instance_version": "integer",
    "record_id": "text",
    "dedupe_scope_hash": "text",
    "dedupe_key_version": "text",
}
_MEMORY_V2_FIELDS = (
    "installation_scope_id",
    "workspace_id",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
    "record_id",
)
_MEMORY_V1_NULL_PREDICATE = (
    "installation_scope_id is null and workspace_id is null and agent_instance_id is null and "
    "workspace_version is null and agent_instance_version is null and record_id is null and "
    "dedupe_scope_hash is null and dedupe_key_version is null"
)


def _memory_shape_expression(prefix: str) -> str:
    all_null = " and ".join(f"{prefix}.{field} is null" for field in _MEMORY_V2_FIELDS)
    all_present = " and ".join(f"{prefix}.{field} is not null" for field in _MEMORY_V2_FIELDS)
    versions = (
        f"typeof({prefix}.workspace_version)='integer' and "
        f"{prefix}.workspace_version between 1 and 9223372036854775807 and "
        f"typeof({prefix}.agent_instance_version)='integer' and "
        f"{prefix}.agent_instance_version between 1 and 9223372036854775807"
    )
    return f"(({all_null}) or (({all_present}) and {versions}))"


def _memory_columns(c: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in c.execute("pragma table_info(memory)")}


def _memory_catalog_sql(c: sqlite3.Connection, name: str) -> str | None:
    row = c.execute("select sql from sqlite_master where name=?", (name,)).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def _memory_v5_statements() -> list[str]:
    statements = [
        f"alter table memory add column {name} {ddl}"
        for name, ddl in _MEMORY_V5_COLUMNS.items()
    ]
    statements.extend(
        [
            "create index idx_memory_ws_user_project_status on memory("
            "installation_scope_id,tenant_id,workspace_id,user_id,project,status)",
            "create unique index uidx_memory_record_id_not_null "
            "on memory(record_id) where record_id is not null",
            "create trigger trg_memory_ws_shape_v2_insert before insert on memory begin "
            f"select raise(abort,'WORKSPACE_STATE_INTEGRITY_ERROR') where not {_memory_shape_expression('new')}; end",
            "create trigger trg_memory_ws_shape_v2_update before update on memory begin "
            f"select raise(abort,'WORKSPACE_STATE_INTEGRITY_ERROR') where not {_memory_shape_expression('new')}; "
            "select raise(abort,'WORKSPACE_STATE_INTEGRITY_ERROR') "
            "where old.record_id is not new.record_id; end",
            "create virtual table memory_fts_ws_v2 using fts5("
            "content, name, record_id unindexed, installation_scope_id unindexed, "
            "tenant_id unindexed, workspace_id unindexed, user_id unindexed, "
            "project unindexed, profile_key unindexed, agent_instance_id unindexed)",
        ]
    )
    return statements


def _validate_memory_v5_catalog(c: sqlite3.Connection) -> None:
    if not set(_MEMORY_V5_COLUMNS) <= _memory_columns(c):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    names = {
        row[0]
        for row in c.execute(
            "select name from sqlite_master where type in ('table','index','trigger')"
        )
    }
    expected = {
        "idx_memory_ws_user_project_status",
        "uidx_memory_record_id_not_null",
        "trg_memory_ws_shape_v2_insert",
        "trg_memory_ws_shape_v2_update",
        "memory_fts_ws_v2",
    }
    if not expected <= names:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    fts_sql = (_memory_catalog_sql(c, "memory_fts_ws_v2") or "").lower()
    if "virtual table" not in fts_sql or "using fts5" not in fts_sql:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)


def _expand_memory_v5(c: sqlite3.Connection) -> None:
    current = c.execute("select max(version) from schema_meta").fetchone()[0]
    if current == 5:
        _validate_memory_v5_catalog(c)
        return
    if current != 4:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    try:
        c.execute("begin immediate")
        for statement in _memory_v5_statements():
            c.execute(statement)
        c.execute("insert into schema_meta(version) values(5)")
        _validate_memory_v5_catalog(c)
        c.commit()
    except WorkspaceStateError:
        c.rollback()
        raise
    except sqlite3.Error:
        c.rollback()
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED) from None


class MemoryRepository:
    def __init__(self, db_path: str, *, require_workspace_binding: bool | None = None):
        self.db_path = db_path
        self._require_workspace_binding = validate_workspace_state_binding_mode(
            require_workspace_binding
        )
        self._build_edition = workspace_state_build_edition()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._c() as c:
            apply_migrations(c, _MIGRATIONS)
            _expand_memory_v5(c)

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def _c(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def _access(self, operation: str, tenant_id: str, **proofs):
        return normalize_state_access(
            operation=operation,
            require_workspace_binding=self._require_workspace_binding,
            build_edition=self._build_edition,
            tenant_id=tenant_id or "default",
            **proofs,
        )

    @staticmethod
    def _scope_values(authority) -> tuple[str, str, str, str, str, str, int, int]:
        return (
            authority.installation_scope_id,
            authority.tenant_id,
            authority.workspace_id,
            authority.project_id,
            authority.profile_key,
            authority.agent_instance_id,
            authority.workspace_version,
            authority.agent_instance_version,
        )

    @staticmethod
    def _scope_where(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return (
            f"{prefix}installation_scope_id=? and {prefix}tenant_id=? and "
            f"{prefix}workspace_id=? and {prefix}project=? and "
            f"{prefix}profile_key=? and {prefix}agent_instance_id=? and "
            f"{prefix}workspace_version=? and {prefix}agent_instance_version=?"
        )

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
        authority=None,
    ) -> int:
        if not project:
            raise ValueError("memory.add: project cannot be empty")
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        status = status or "approved"
        approved_at = now if status == "approved" else None
        expires = _expires_at(ttl_days, expires_at)
        provenance_json = json.dumps(provenance or {}, ensure_ascii=False, sort_keys=True, default=str)
        threat_scan_json = json.dumps(threat_scan or {}, ensure_ascii=False, sort_keys=True, default=str)
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                if scope.project_id != project:
                    raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
                existing = c.execute(
                    "select * from memory where tenant_id=? and user_id=? and project=? and name=?",
                    (scope.tenant_id, user_id, scope.project_id, name),
                ).fetchone()
                record_id = str(uuid.uuid4())
                if existing:
                    if not (
                        existing["installation_scope_id"] == scope.installation_scope_id
                        and existing["workspace_id"] == scope.workspace_id
                        and existing["agent_instance_id"] == scope.agent_instance_id
                    ):
                        raise workspace_state_error(WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT)
                    mem_id = int(existing["id"])
                    c.execute(
                        """
                        update memory
                        set type=?, content=?, embedding=?, updated_at=?, status=?, profile_key=?,
                            sensitivity=?, confidence=?, source_run_id=?, source_message_id=?,
                            creator_user_id=?, approved_by=?, approved_at=?, rejected_by=null,
                            rejected_at=null, deleted_by=null, deleted_at=null, expires_at=?,
                            retention_policy=?, provenance_json=?, decision_reason=null,
                            embedding_version=?, dedupe_key=?, threat_scan_json=?
                        where id=? and tenant_id=? and user_id=? and project=? and name=? and
                        installation_scope_id=? and workspace_id=? and agent_instance_id=?
                        """,
                        (
                            mtype,
                            content,
                            json.dumps(embedding),
                            now,
                            status,
                            scope.profile_key,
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
                            embedding_version,
                            dedupe_key,
                            threat_scan_json,
                            mem_id,
                            scope.tenant_id,
                            user_id,
                            scope.project_id,
                            name,
                            scope.installation_scope_id,
                            scope.workspace_id,
                            scope.agent_instance_id,
                        ),
                    )
                else:
                    c.execute(
                        """
                        insert into memory(
                          tenant_id,user_id,project,type,name,content,embedding,created_at,updated_at,
                          status,profile_key,sensitivity,confidence,source_run_id,source_message_id,creator_user_id,
                          approved_by,approved_at,expires_at,retention_policy,provenance_json,deleted_at,decision_reason,
                          embedding_version,dedupe_key,threat_scan_json,installation_scope_id,workspace_id,
                          agent_instance_id,workspace_version,agent_instance_version,record_id,dedupe_scope_hash,
                          dedupe_key_version
                        )
                        values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            scope.tenant_id,
                            user_id,
                            scope.project_id,
                            mtype,
                            name,
                            content,
                            json.dumps(embedding),
                            now,
                            now,
                            status,
                            scope.profile_key,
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
                            scope.installation_scope_id,
                            scope.workspace_id,
                            scope.agent_instance_id,
                            scope.workspace_version,
                            scope.agent_instance_version,
                            record_id,
                            None,
                            "legacy-v1" if dedupe_key else None,
                        ),
                    )
                    mem_id = int(c.execute("select last_insert_rowid()").fetchone()[0])
                self._sync_fts_v2(c, mem_id)
                return mem_id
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
        authority=None,
    ) -> int:
        access = self._access("read", tenant_id, authority=authority)
        if access.mode == "authority":
            scope = access.authority
            sql, params = self._visible_sql_v2(
                "select count(*) from memory",
                user_id,
                scope,
                statuses=statuses,
                include_expired=include_expired,
            )
            with self._c() as c:
                return int(c.execute(sql, params).fetchone()[0])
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
        authority=None,
    ) -> list[dict]:
        access = self._access("read", tenant_id, authority=authority)
        if access.mode == "authority":
            scope = access.authority
            sql, params = self._visible_sql_v2(
                "select * from memory",
                user_id,
                scope,
                statuses=statuses,
                include_deleted=include_deleted,
                include_expired=include_expired,
            )
            sql += " order by updated_at desc limit ?"
            params.append(max(1, int(limit)))
            with self._c() as c:
                rows = c.execute(sql, params).fetchall()
            return [self._row_dict(row) for row in rows]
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
        authority=None,
    ) -> list[dict]:
        if authority is not None:
            scope = self._access("read", tenant_id, authority=authority).authority
            sql = (
                "select * from memory where "
                f"{self._scope_where()} and status='pending_review' and deleted_at is null"
            )
            params: list[Any] = [*self._scope_values(scope)]
        else:
            sql = (
                "select * from memory where tenant_id=? and status='pending_review' "
                f"and deleted_at is null and {_MEMORY_V1_NULL_PREDICATE}"
            )
            params = [tenant_id or "default"]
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

    def get(self, user_id: str, mem_id: int, tenant_id: str = "default", *, authority=None) -> dict | None:
        access = self._access("read", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                row = c.execute(
                    "select * from memory where id=? and user_id=? and "
                    f"{self._scope_where()}",
                    (mem_id, user_id, *self._scope_values(access.authority)),
                ).fetchone()
                return self._row_dict(row) if row else None
            row = c.execute(
                "select * from memory where id=? and tenant_id=? and user_id=? and "
                f"{_MEMORY_V1_NULL_PREDICATE}",
                (mem_id, tenant_id or "default", user_id),
            ).fetchone()
        return self._row_dict(row) if row else None

    def approve(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "", authority=None) -> bool:
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        with self._c() as c:
            if access.mode == "authority":
                cur = c.execute(
                    """
                    update memory
                    set status='approved', approved_by=?, approved_at=?, rejected_by=null, rejected_at=null,
                        decision_reason=?, updated_at=?
                    where id=? and user_id=? and deleted_at is null and
                    """
                    + self._scope_where(),
                    (actor, now, reason, now, mem_id, user_id, *self._scope_values(access.authority)),
                )
                if cur.rowcount:
                    self._sync_fts_v2(c, mem_id)
                return cur.rowcount > 0
            cur = c.execute(
                """
                update memory
                set status='approved', approved_by=?, approved_at=?, rejected_by=null, rejected_at=null,
                    decision_reason=?, updated_at=?
                where id=? and tenant_id=? and user_id=? and deleted_at is null and
                      installation_scope_id is null and workspace_id is null and agent_instance_id is null
                """,
                (actor, now, reason, now, mem_id, tenant_id or "default", user_id),
            )
            if cur.rowcount:
                self._sync_fts(c, mem_id)
            return cur.rowcount > 0

    def reject(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "", authority=None) -> bool:
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        with self._c() as c:
            if access.mode == "authority":
                cur = c.execute(
                    """
                    update memory
                    set status='rejected', rejected_by=?, rejected_at=?, decision_reason=?, updated_at=?
                    where id=? and user_id=? and deleted_at is null and
                    """
                    + self._scope_where(),
                    (actor, now, reason, now, mem_id, user_id, *self._scope_values(access.authority)),
                )
                if cur.rowcount:
                    self._delete_fts_v2(c, mem_id)
                return cur.rowcount > 0
            cur = c.execute(
                """
                update memory
                set status='rejected', rejected_by=?, rejected_at=?, decision_reason=?, updated_at=?
                where id=? and tenant_id=? and user_id=? and deleted_at is null and
                      installation_scope_id is null and workspace_id is null and agent_instance_id is null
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
        authority=None,
    ) -> bool:
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                if hard:
                    self._delete_fts_v2(c, mem_id)
                    cur = c.execute(
                        "delete from memory where id=? and user_id=? and " + self._scope_where(),
                        (mem_id, user_id, *self._scope_values(access.authority)),
                    )
                    return cur.rowcount > 0
                now = _now()
                cur = c.execute(
                    """
                    update memory
                    set status='deleted', deleted_by=?, deleted_at=?, decision_reason=?, updated_at=?
                    where id=? and user_id=? and deleted_at is null and
                    """
                    + self._scope_where(),
                    (actor or user_id, now, reason, now, mem_id, user_id, *self._scope_values(access.authority)),
                )
                if cur.rowcount:
                    self._delete_fts_v2(c, mem_id)
                return cur.rowcount > 0
            if hard:
                cur = c.execute(
                    "delete from memory where id=? and user_id=? and tenant_id=? and "
                    f"{_MEMORY_V1_NULL_PREDICATE}",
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
                where id=? and user_id=? and tenant_id=? and deleted_at is null and
                      installation_scope_id is null and workspace_id is null and agent_instance_id is null
                """,
                (actor or user_id, now, reason, now, mem_id, user_id, tenant_id or "default"),
            )
            if cur.rowcount:
                self._delete_fts(c, mem_id)
            return cur.rowcount > 0

    def expire_due(self, tenant_id: str = "default", *, now: str | None = None, authority=None) -> int:
        rows = self.expire_due_rows(tenant_id=tenant_id, now=now, authority=authority)
        return len(rows)

    def expire_due_rows(self, tenant_id: str = "default", *, now: str | None = None, authority=None) -> list[dict]:
        now = now or _now()
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                rows = c.execute(
                    "select * from memory where "
                    + self._scope_where()
                    + " and status='approved' and deleted_at is null and expires_at is not null and expires_at <= ?",
                    (*self._scope_values(access.authority), now),
                ).fetchall()
            else:
                rows = c.execute(
                    """
                    select * from memory
                    where tenant_id=? and status='approved' and deleted_at is null
                      and expires_at is not null and expires_at <= ?
                      and installation_scope_id is null and workspace_id is null and agent_instance_id is null
                    """,
                    (tenant_id or "default", now),
                ).fetchall()
            ids = [int(row["id"]) for row in rows]
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            if access.mode == "authority":
                c.execute(
                    f"update memory set status='expired', updated_at=? where id in ({placeholders}) and "
                    + self._scope_where(),
                    [now, *ids, *self._scope_values(access.authority)],
                )
            else:
                c.execute(
                    f"update memory set status='expired', updated_at=? where id in ({placeholders}) and "
                    f"{_MEMORY_V1_NULL_PREDICATE}",
                    [now, *ids],
                )
            for mem_id in ids:
                if access.mode == "authority":
                    self._delete_fts_v2(c, mem_id)
                else:
                    self._delete_fts(c, mem_id)
            return [self._row_dict(dict(row) | {"status": "expired", "updated_at": now}) for row in rows]

    def mark_recalled(self, tenant_id: str, user_id: str, project: str, scores: dict[int, float], *, authority=None) -> int:
        if not scores:
            return 0
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        changed = 0
        with self._c() as c:
            for mem_id, score in scores.items():
                if access.mode == "authority":
                    cur = c.execute(
                        """
                        update memory
                        set last_recalled_at=?, recall_count=coalesce(recall_count,0)+1,
                            recall_score_sum=coalesce(recall_score_sum,0)+?,
                            recall_last_score=?, updated_at=updated_at
                        where id=? and user_id=? and deleted_at is null and
                        """
                        + self._scope_where(),
                        (
                            now,
                            float(score or 0.0),
                            float(score or 0.0),
                            int(mem_id),
                            user_id,
                            *self._scope_values(access.authority),
                        ),
                    )
                    changed += cur.rowcount
                    continue
                cur = c.execute(
                    """
                    update memory
                    set last_recalled_at=?, recall_count=coalesce(recall_count,0)+1,
                        recall_score_sum=coalesce(recall_score_sum,0)+?,
                        recall_last_score=?, updated_at=updated_at
                    where id=? and tenant_id=? and user_id=? and project=? and deleted_at is null
                      and installation_scope_id is null and workspace_id is null and agent_instance_id is null
                    """,
                    (now, float(score or 0.0), float(score or 0.0), int(mem_id), tenant_id or "default", user_id, project),
                )
                changed += cur.rowcount
        return changed

    def export_user(self, user_id: str, project: str, tenant_id: str = "default", *, authority=None) -> dict:
        if authority is not None:
            return self.export_user_v2(user_id, project, tenant_id=tenant_id, authority=authority)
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

    def export_user_v2(self, user_id: str, project: str, tenant_id: str = "default", *, authority) -> dict:
        rows = self.list_memories(
            user_id,
            project,
            tenant_id=tenant_id,
            statuses=None,
            include_deleted=True,
            include_expired=True,
            limit=1000,
            authority=authority,
        )
        scope = self._access("read", tenant_id, authority=authority).authority
        return {
            "schema_version": "p1-8.memory-export.v2",
            "schema_epoch": "04c-expand",
            "tenant_id": scope.tenant_id,
            "workspace_id": scope.workspace_id,
            "project": scope.project_id,
            "profile_key": scope.profile_key,
            "agent_instance_id": scope.agent_instance_id,
            "user_id": user_id,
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
        authority=None,
    ) -> list[dict]:
        if authority is not None:
            scope = self._access("read", tenant_id, authority=authority).authority
            clauses = [self._scope_where()]
            params: list[Any] = [*self._scope_values(scope)]
        else:
            clauses = ["tenant_id=?", _MEMORY_V1_NULL_PREDICATE]
            params = [tenant_id or "default"]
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
        authority=None,
    ) -> list[dict]:
        if authority is not None:
            scope = self._access("read", tenant_id, authority=authority).authority
            rows = self._active_rows_v2(user_id, scope)
        else:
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
        authority=None,
    ) -> list[dict]:
        if authority is not None:
            scope = self._access("read", tenant_id, authority=authority).authority
            return self._search_text_fts_v2(
                user_id,
                scope,
                query,
                statuses=statuses,
                include_expired=include_expired,
                limit=limit,
            )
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

    def _search_text_fts_v2(
        self,
        user_id: str,
        scope,
        query: str,
        *,
        statuses: tuple[str, ...],
        include_expired: bool,
        limit: int,
    ) -> list[dict]:
        terms = [t for t in (query or "").replace('"', " ").split() if t]
        if not terms:
            return []
        match = " OR ".join(f'"{term}"' for term in terms[:8])
        clauses = [self._scope_where("m"), "m.user_id=?", "m.deleted_at is null"]
        params: list[Any] = [*self._scope_values(scope), user_id]
        if statuses is not None:
            clauses.append(f"m.status in ({','.join('?' for _ in statuses)})")
            params.extend(statuses)
        if not include_expired:
            clauses.append("(m.expires_at is null or m.expires_at > ?)")
            params.append(_now())
            clauses.append("m.status != 'expired'")
        with self._c() as c:
            rows = c.execute(
                f"""
                select m.*, bm25(memory_fts_ws_v2) as lexical_score
                from memory_fts_ws_v2 join memory m on m.record_id = memory_fts_ws_v2.record_id
                where memory_fts_ws_v2 match ? and {' and '.join(clauses)}
                order by bm25(memory_fts_ws_v2)
                limit ?
                """,
                [match, *params, max(1, int(limit))],
            ).fetchall()
        return [
            self._row_dict(
                dict(row)
                | {
                    "retrieval_method": "fts5_ws_v2",
                    "score": float(abs(row["lexical_score"] or 0.0)),
                }
            )
            for row in rows
        ]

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

    def _active_rows_v2(self, user_id: str, scope, *, statuses: tuple[str, ...] = ("approved",)) -> list[dict]:
        sql, params = self._visible_sql_v2(
            "select * from memory",
            user_id,
            scope,
            statuses=statuses,
            include_expired=False,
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
        clauses.append(_MEMORY_V1_NULL_PREDICATE)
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

    def _visible_sql_v2(
        self,
        prefix: str,
        user_id: str,
        scope,
        *,
        statuses: tuple[str, ...] | None = ("approved",),
        include_deleted: bool = False,
        include_expired: bool = False,
    ) -> tuple[str, list[Any]]:
        clauses = [self._scope_where(), "user_id=?"]
        params: list[Any] = [*self._scope_values(scope), user_id]
        if statuses is not None:
            clauses.append(f"status in ({','.join('?' for _ in statuses)})")
            params.extend(statuses)
        if not include_deleted:
            clauses.append("deleted_at is null")
        if not include_expired:
            clauses.append("(expires_at is null or expires_at > ?)")
            params.append(_now())
            clauses.append("status != 'expired'")
        return f"{prefix} where {' and '.join(clauses)}", params

    def _row_dict(self, row: sqlite3.Row | dict) -> dict:
        data = dict(row)
        data["provenance"] = _json_loads(data.pop("provenance_json", None), {})
        data["threat_scan"] = _json_loads(data.pop("threat_scan_json", None), {})
        data["expired"] = bool(data.get("expires_at") and _parse_ts(data.get("expires_at")) and _parse_ts(data.get("expires_at")) <= datetime.now())
        count = int(data.get("recall_count") or 0)
        data["recall_avg_score"] = (float(data.get("recall_score_sum") or 0.0) / count) if count else 0.0
        data["content_included"] = True
        for key in (
            "installation_scope_id",
            "workspace_id",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "record_id",
            "dedupe_scope_hash",
            "dedupe_key_version",
        ):
            if data.get(key) is None:
                data.pop(key, None)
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

    def _sync_fts_v2(self, c, mem_id: int) -> None:
        row = c.execute(
            "select id,content,name,tenant_id,user_id,project,profile_key,deleted_at,status,"
            "record_id,installation_scope_id,workspace_id,agent_instance_id from memory where id=?",
            (mem_id,),
        ).fetchone()
        if not row:
            return
        self._delete_fts_v2(c, mem_id)
        if row["deleted_at"] or row["status"] not in {"approved", "pending_review"}:
            return
        c.execute(
            "insert into memory_fts_ws_v2("
            "content,name,record_id,installation_scope_id,tenant_id,workspace_id,user_id,"
            "project,profile_key,agent_instance_id"
            ") values(?,?,?,?,?,?,?,?,?,?)",
            (
                row["content"] or "",
                row["name"] or "",
                row["record_id"],
                row["installation_scope_id"],
                row["tenant_id"] or "default",
                row["workspace_id"],
                row["user_id"] or "",
                row["project"] or "",
                row["profile_key"] or "",
                row["agent_instance_id"] or "",
            ),
        )

    def _delete_fts(self, c, mem_id: int) -> None:
        try:
            c.execute("delete from memory_fts where rowid=?", (mem_id,))
        except sqlite3.OperationalError:
            pass

    def _delete_fts_v2(self, c, mem_id: int) -> None:
        row = c.execute("select record_id from memory where id=?", (mem_id,)).fetchone()
        if row and row["record_id"]:
            c.execute("delete from memory_fts_ws_v2 where record_id=?", (row["record_id"],))
