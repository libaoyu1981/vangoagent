from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from app.persistence.workspace_state_sqlite import normalize_state_access
from app.workspaces.state_scope import (
    WORKSPACE_STATE_DATABASE_PATH_CONFLICT,
    WORKSPACE_STATE_PARENT_MISMATCH,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    validate_workspace_state_binding_mode,
    workspace_state_build_edition,
    workspace_state_error,
)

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


_SESSION_V6_COLUMNS = {
    "conversations": (
        "installation_scope_id text",
        "workspace_id text",
        "profile_key text",
        "agent_instance_id text",
        "workspace_version integer",
        "agent_instance_version integer",
    ),
    "messages": (
        "installation_scope_id text",
        "workspace_id text",
        "project text",
        "profile_key text",
        "agent_instance_id text",
        "workspace_version integer",
        "agent_instance_version integer",
        "replication_id text",
    ),
    "message_feedback": (
        "installation_scope_id text",
        "workspace_id text",
        "project text",
        "profile_key text",
        "agent_instance_id text",
        "workspace_version integer",
        "agent_instance_version integer",
    ),
}

_CONVERSATION_V2_FIELDS = (
    "installation_scope_id",
    "workspace_id",
    "profile_key",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
)
_MESSAGE_V2_FIELDS = (
    "installation_scope_id",
    "workspace_id",
    "project",
    "profile_key",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
    "replication_id",
)
_FEEDBACK_V2_FIELDS = (
    "installation_scope_id",
    "workspace_id",
    "project",
    "profile_key",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
)
_CONVERSATION_V1_NULL_PREDICATE = (
    "installation_scope_id is null and workspace_id is null and "
    "profile_key is null and agent_instance_id is null and "
    "workspace_version is null and agent_instance_version is null"
)
_MESSAGE_V1_NULL_PREDICATE = (
    "installation_scope_id is null and workspace_id is null and project is null and "
    "profile_key is null and agent_instance_id is null and workspace_version is null and "
    "agent_instance_version is null and replication_id is null"
)
_FEEDBACK_V1_NULL_PREDICATE = (
    "installation_scope_id is null and workspace_id is null and project is null and "
    "profile_key is null and agent_instance_id is null and workspace_version is null and "
    "agent_instance_version is null"
)


def _null_predicate(fields: tuple[str, ...], alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return " and ".join(f"{prefix}{field} is null" for field in fields)


def _conversation_v1_null(alias: str = "") -> str:
    return _null_predicate(_CONVERSATION_V2_FIELDS, alias)


def _message_v1_null(alias: str = "") -> str:
    return _null_predicate(_MESSAGE_V2_FIELDS, alias)


def _feedback_v1_null(alias: str = "") -> str:
    return _null_predicate(_FEEDBACK_V2_FIELDS, alias)


def _shape_expression(prefix: str, fields: tuple[str, ...]) -> str:
    all_null = " and ".join(f"{prefix}.{field} is null" for field in fields)
    all_present = " and ".join(f"{prefix}.{field} is not null" for field in fields)
    versions = (
        f"typeof({prefix}.workspace_version)='integer' and "
        f"{prefix}.workspace_version between 1 and 9223372036854775807 and "
        f"typeof({prefix}.agent_instance_version)='integer' and "
        f"{prefix}.agent_instance_version between 1 and 9223372036854775807"
    )
    return f"(({all_null}) or (({all_present}) and {versions}))"


def _v2_presence_expression(prefix: str, fields: tuple[str, ...]) -> str:
    return " and ".join(f"{prefix}.{field} is not null" for field in fields)


def _message_parent_expression(prefix: str) -> str:
    return (
        "exists (select 1 from conversations parent where "
        f"parent.tenant_id={prefix}.tenant_id and "
        f"parent.id={prefix}.conversation_id and "
        f"parent.project={prefix}.project and "
        f"parent.installation_scope_id={prefix}.installation_scope_id and "
        f"parent.workspace_id={prefix}.workspace_id and "
        f"parent.profile_key={prefix}.profile_key and "
        f"parent.agent_instance_id={prefix}.agent_instance_id and "
        f"parent.workspace_version={prefix}.workspace_version and "
        f"parent.agent_instance_version={prefix}.agent_instance_version)"
    )


def _session_v6_statements() -> list[str]:
    statements: list[str] = []
    for table, columns in _SESSION_V6_COLUMNS.items():
        for column in columns:
            statements.append(f"alter table {table} add column {column}")
    statements.extend(
        [
            "create index idx_conv_ws_user_project_updated on conversations("
            "installation_scope_id,tenant_id,workspace_id,user_id,project,updated_at)",
            "create index idx_msg_ws_conversation_id on messages("
            "installation_scope_id,tenant_id,workspace_id,conversation_id,id)",
            "create index idx_feedback_ws_conversation on message_feedback("
            "installation_scope_id,tenant_id,workspace_id,conversation_id,id)",
            "create unique index uidx_messages_replication_id_not_null "
            "on messages(replication_id) where replication_id is not null",
        ]
    )
    for name, table, event, fields in (
        ("trg_conv_ws_shape_v2_insert", "conversations", "insert", _CONVERSATION_V2_FIELDS),
        ("trg_conv_ws_shape_v2_update", "conversations", "update", _CONVERSATION_V2_FIELDS),
    ):
        statements.append(
            f"create trigger {name} before {event} on {table} "
            f"when not {_shape_expression('new', fields)} begin "
            "select raise(abort,'WORKSPACE_STATE_INTEGRITY_ERROR'); end"
        )
    for name, table, event, fields in (
        ("trg_message_ws_shape_parent_v2_insert", "messages", "insert", _MESSAGE_V2_FIELDS),
        ("trg_message_ws_shape_parent_v2_update", "messages", "update", _MESSAGE_V2_FIELDS),
        ("trg_feedback_ws_shape_parent_v2_insert", "message_feedback", "insert", _FEEDBACK_V2_FIELDS),
        ("trg_feedback_ws_shape_parent_v2_update", "message_feedback", "update", _FEEDBACK_V2_FIELDS),
    ):
        statements.append(
            f"create trigger {name} before {event} on {table} begin "
            f"select raise(abort,'WORKSPACE_STATE_INTEGRITY_ERROR') "
            f"where not {_shape_expression('new', fields)}; "
            f"select raise(abort,'{WORKSPACE_STATE_PARENT_MISMATCH}') "
            f"where {_v2_presence_expression('new', fields)} and "
            f"not {_message_parent_expression('new')}; end"
        )
    statements.append(
        "create virtual table messages_fts_ws_v2 using fts5("
        "content, replication_id unindexed, installation_scope_id unindexed, "
        "tenant_id unindexed, workspace_id unindexed, conversation_id unindexed, "
        "project unindexed, profile_key unindexed, agent_instance_id unindexed, "
        "workspace_version unindexed, agent_instance_version unindexed, "
        "role unindexed, created_at unindexed)"
    )
    return statements


def _catalog_sql(c: sqlite3.Connection, name: str) -> str | None:
    row = c.execute(
        "select sql from sqlite_master where name=?",
        (name,),
    ).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def _columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in c.execute(f"pragma table_info({table})")}


def _validate_session_v6_catalog(c: sqlite3.Connection) -> None:
    for table, columns in _SESSION_V6_COLUMNS.items():
        expected = {column.split(" ", 1)[0] for column in columns}
        if not expected <= _columns(c, table):
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    expected_names = {
        "idx_conv_ws_user_project_updated",
        "idx_msg_ws_conversation_id",
        "idx_feedback_ws_conversation",
        "uidx_messages_replication_id_not_null",
        "trg_conv_ws_shape_v2_insert",
        "trg_conv_ws_shape_v2_update",
        "trg_message_ws_shape_parent_v2_insert",
        "trg_message_ws_shape_parent_v2_update",
        "trg_feedback_ws_shape_parent_v2_insert",
        "trg_feedback_ws_shape_parent_v2_update",
        "messages_fts_ws_v2",
    }
    names = {
        row[0]
        for row in c.execute(
            "select name from sqlite_master where type in ('table','index','trigger')"
        )
    }
    if not expected_names <= names:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    fts_sql = (_catalog_sql(c, "messages_fts_ws_v2") or "").lower()
    if "virtual table" not in fts_sql or "using fts5" not in fts_sql:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    for trigger in (
        "trg_message_ws_shape_parent_v2_insert",
        "trg_message_ws_shape_parent_v2_update",
        "trg_feedback_ws_shape_parent_v2_insert",
        "trg_feedback_ws_shape_parent_v2_update",
    ):
        sql = _catalog_sql(c, trigger) or ""
        if (
            WORKSPACE_STATE_PARENT_MISMATCH not in sql
            or "parent.installation_scope_id" not in sql
            or "parent.agent_instance_version" not in sql
        ):
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)


def _repair_known_session_v6_skeleton(c: sqlite3.Connection) -> None:
    parent_triggers = (
        "trg_message_ws_shape_parent_v2_insert",
        "trg_message_ws_shape_parent_v2_update",
        "trg_feedback_ws_shape_parent_v2_insert",
        "trg_feedback_ws_shape_parent_v2_update",
    )
    trigger_sql = {name: _catalog_sql(c, name) or "" for name in parent_triggers}
    if all(WORKSPACE_STATE_PARENT_MISMATCH in sql for sql in trigger_sql.values()):
        return
    if not all("WORKSPACE_STATE_INTEGRITY_ERROR" in sql for sql in trigger_sql.values()):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    c.execute("begin immediate")
    try:
        for name in parent_triggers:
            c.execute(f"drop trigger {name}")
        for statement in _session_v6_statements():
            if statement.startswith("create trigger trg_message_ws_shape_parent_v2") or statement.startswith(
                "create trigger trg_feedback_ws_shape_parent_v2"
            ):
                c.execute(statement)
        _validate_session_v6_catalog(c)
        c.commit()
    except WorkspaceStateError:
        c.rollback()
        raise
    except sqlite3.Error:
        c.rollback()
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED) from None


def _preflight_session_domain(c: sqlite3.Connection) -> None:
    tables = {
        row[0]
        for row in c.execute(
            "select name from sqlite_master where type in ('table','view')"
        )
    }
    if "memory" in tables and not {"conversations", "messages"} <= tables:
        raise workspace_state_error(WORKSPACE_STATE_DATABASE_PATH_CONFLICT)


def _expand_session_v6(c: sqlite3.Connection) -> None:
    current = c.execute("select max(version) from schema_meta").fetchone()[0]
    if current == 6:
        _repair_known_session_v6_skeleton(c)
        _validate_session_v6_catalog(c)
        return
    if current != 5:
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    try:
        c.execute("begin immediate")
        for statement in _session_v6_statements():
            c.execute(statement)
        c.execute("insert into schema_meta(version) values(6)")
        _validate_session_v6_catalog(c)
        c.commit()
    except WorkspaceStateError:
        c.rollback()
        raise
    except sqlite3.Error:
        c.rollback()
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED) from None
    except Exception:
        c.rollback()
        raise


class SessionRepository:
    def __init__(
        self,
        db_path: str,
        *,
        require_workspace_binding: bool | None = None,
    ):
        self.db_path = db_path
        self._require_workspace_binding = validate_workspace_state_binding_mode(
            require_workspace_binding
        )
        self._build_edition = workspace_state_build_edition()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._c() as c:
            _preflight_session_domain(c)
            apply_migrations(c, _MIGRATIONS)
            _expand_session_v6(c)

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
    def _v2_scope_values(authority) -> tuple[str, str, str, str, str, str, int, int]:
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
    def _v2_conversation_where(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return (
            f"{prefix}installation_scope_id=? and {prefix}tenant_id=? and "
            f"{prefix}workspace_id=? and {prefix}project=? and "
            f"{prefix}profile_key=? and {prefix}agent_instance_id=? and "
            f"{prefix}workspace_version=? and {prefix}agent_instance_version=?"
        )

    @staticmethod
    def _v1_conversation(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "project": row["project"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "pinned": row["pinned"],
        }

    def create_conversation(
        self,
        user_id: str,
        title: str,
        project: str,
        conv_id: str,
        tenant_id: str = "default",
        *,
        authority=None,
        descriptor_scope=None,
        legacy_read=None,
        legacy_domain=None,
        legacy_installation_scope_id: str | None = None,
        legacy_workspace_id: str | None = None,
        legacy_project_id: str | None = None,
    ) -> str:
        access = self._access(
            "write",
            tenant_id,
            authority=authority,
            descriptor_scope=descriptor_scope,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        now = _now()
        if access.mode == "authority":
            scope = access.authority
            if scope is None or project != scope.project_id:
                raise workspace_state_error("WORKSPACE_BINDING_MISMATCH")
            with self._c() as c:
                c.execute(
                    "insert or ignore into conversations("
                    "id,tenant_id,user_id,title,project,created_at,updated_at,"
                    "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                    "workspace_version,agent_instance_version"
                    ") values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        conv_id,
                        scope.tenant_id,
                        user_id,
                        (title or "New conversation")[:40],
                        scope.project_id,
                        now,
                        now,
                        scope.installation_scope_id,
                        scope.workspace_id,
                        scope.profile_key,
                        scope.agent_instance_id,
                        scope.workspace_version,
                        scope.agent_instance_version,
                    ),
                )
            return conv_id
        with self._c() as c:
            c.execute(
                "insert or ignore into conversations(id,tenant_id,user_id,title,project,created_at,updated_at) "
                "values(?,?,?,?,?,?,?)",
                (conv_id, tenant_id or "default", user_id, (title or "New conversation")[:40], project, now, now),
            )
        return conv_id

    def get_conversation(
        self,
        conv_id: str,
        tenant_id: str = "default",
        *,
        authority=None,
        descriptor_scope=None,
        legacy_read=None,
        legacy_domain=None,
        legacy_installation_scope_id: str | None = None,
        legacy_workspace_id: str | None = None,
        legacy_project_id: str | None = None,
    ) -> dict | None:
        access = self._access(
            "read",
            tenant_id,
            authority=authority,
            descriptor_scope=descriptor_scope,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                row = c.execute(
                    "select id,tenant_id,user_id,title,project,created_at,updated_at,pinned,"
                    "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                    "workspace_version,agent_instance_version from conversations "
                    f"where id=? and {self._v2_conversation_where()}",
                    (conv_id, *self._v2_scope_values(scope)),
                ).fetchone()
                return dict(row) if row else None
            if access.mode == "legacy_read":
                scope = access.legacy
                row = c.execute(
                    "select id,tenant_id,user_id,title,project,created_at,updated_at,pinned "
                    "from conversations where id=? and tenant_id=? and project=? and "
                    f"{_CONVERSATION_V1_NULL_PREDICATE}",
                    (conv_id, scope.tenant_id, scope.project_id),
                ).fetchone()
                return self._v1_conversation(row) if row else None
            row = c.execute(
                "select id,tenant_id,user_id,title,project,created_at,updated_at,pinned "
                "from conversations where id=? and tenant_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}",
                (conv_id, tenant_id or "default"),
            ).fetchone()
        return self._v1_conversation(row) if row else None

    def get_conversation_descriptor(self, conv_id: str, tenant_id: str = "default", *, descriptor_scope=None) -> dict | None:
        access = self._access("descriptor", tenant_id, descriptor_scope=descriptor_scope)
        scope = access.descriptor
        with self._c() as c:
            row = c.execute(
                "select id,tenant_id,user_id,project,created_at,updated_at,pinned,"
                "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                "workspace_version,agent_instance_version from conversations "
                "where id=? and installation_scope_id=? and tenant_id=? and workspace_id=?",
                (
                    conv_id,
                    scope.installation_scope_id,
                    scope.tenant_id,
                    scope.workspace_id,
                ),
            ).fetchone()
        return dict(row) if row else None

    def list_conversations(
        self,
        user_id: str,
        project: str | None = None,
        limit: int = 50,
        tenant_id: str = "default",
        *,
        authority=None,
        legacy_read=None,
        legacy_domain=None,
        legacy_installation_scope_id: str | None = None,
        legacy_workspace_id: str | None = None,
        legacy_project_id: str | None = None,
    ) -> list[dict]:
        access = self._access(
            "read",
            tenant_id,
            authority=authority,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        if access.mode == "authority":
            scope = access.authority
            sql = (
                "select id,title,project,created_at,updated_at,pinned,tenant_id,"
                "installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                "workspace_version,agent_instance_version from conversations "
                f"where {self._v2_conversation_where()} and user_id=?"
            )
            params: list = [*self._v2_scope_values(scope), user_id]
        elif access.mode == "legacy_read":
            scope = access.legacy
            sql = (
                "select id,title,project,created_at,updated_at,pinned,tenant_id "
                "from conversations where tenant_id=? and user_id=? and project=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}"
            )
            params = [scope.tenant_id, user_id, scope.project_id]
        else:
            sql = (
                "select id,title,project,created_at,updated_at,pinned,tenant_id "
                "from conversations where tenant_id=? and user_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}"
            )
            params = [tenant_id or "default", user_id]
        if project:
            sql += " and project=?"
            params.append(project)
        sql += " order by pinned desc, updated_at desc limit ?"
        params.append(limit)
        with self._c() as c:
            return [dict(row) for row in c.execute(sql, params).fetchall()]

    def rename_conversation(self, conv_id: str, title: str, tenant_id: str = "default", *, authority=None) -> None:
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                c.execute(
                    "update conversations set title=?, updated_at=? where id=? and "
                    f"{self._v2_conversation_where()}",
                    (title[:40], _now(), conv_id, *self._v2_scope_values(scope)),
                )
                return
            c.execute(
                "update conversations set title=?, updated_at=? where id=? and tenant_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}",
                (title[:40], _now(), conv_id, tenant_id or "default"),
            )

    def set_pinned(self, conv_id: str, pinned: bool, tenant_id: str = "default", *, authority=None) -> None:
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                c.execute(
                    "update conversations set pinned=? where id=? and "
                    f"{self._v2_conversation_where()}",
                    (1 if pinned else 0, conv_id, *self._v2_scope_values(scope)),
                )
                return
            c.execute(
                "update conversations set pinned=? where id=? and tenant_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}",
                (1 if pinned else 0, conv_id, tenant_id or "default"),
            )

    def delete_conversation(self, conv_id: str, tenant_id: str = "default", *, authority=None) -> None:
        access = self._access("write", tenant_id, authority=authority)
        tenant = tenant_id or "default"
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                ids = [
                    row["id"]
                    for row in c.execute(
                        "select id from messages where conversation_id=? and "
                        f"{self._v2_conversation_where()}",
                        (conv_id, *self._v2_scope_values(scope)),
                    ).fetchall()
                ]
                self._delete_fts_v2(c, ids)
                c.execute("delete from messages where conversation_id=? and " f"{self._v2_conversation_where()}", (conv_id, *self._v2_scope_values(scope)))
                c.execute("delete from message_feedback where conversation_id=? and " f"{self._v2_conversation_where()}", (conv_id, *self._v2_scope_values(scope)))
                c.execute("delete from conversations where id=? and " f"{self._v2_conversation_where()}", (conv_id, *self._v2_scope_values(scope)))
                return
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where conversation_id=? and tenant_id=? and "
                    f"{_MESSAGE_V1_NULL_PREDICATE}",
                    (conv_id, tenant),
                ).fetchall()
            ]
            self._delete_fts(c, ids)
            c.execute("delete from messages where conversation_id=? and tenant_id=? and " f"{_MESSAGE_V1_NULL_PREDICATE}", (conv_id, tenant))
            c.execute("delete from message_feedback where conversation_id=? and tenant_id=? and " f"{_FEEDBACK_V1_NULL_PREDICATE}", (conv_id, tenant))
            c.execute("delete from conversations where id=? and tenant_id=? and " f"{_CONVERSATION_V1_NULL_PREDICATE}", (conv_id, tenant))

    def clear_conversation_history(self, conv_id: str, tenant_id: str = "default", *, authority=None) -> int:
        access = self._access("write", tenant_id, authority=authority)
        tenant = tenant_id or "default"
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                ids = [
                    row["id"]
                    for row in c.execute(
                        "select id from messages where conversation_id=? and "
                        f"{self._v2_conversation_where()}",
                        (conv_id, *self._v2_scope_values(scope)),
                    ).fetchall()
                ]
                self._delete_fts_v2(c, ids)
                c.execute(
                    "delete from messages where conversation_id=? and "
                    f"{self._v2_conversation_where()}",
                    (conv_id, *self._v2_scope_values(scope)),
                )
                c.execute(
                    "delete from message_feedback where conversation_id=? and "
                    f"{self._v2_conversation_where()}",
                    (conv_id, *self._v2_scope_values(scope)),
                )
                c.execute(
                    "update conversations set updated_at=? where id=? and "
                    f"{self._v2_conversation_where()}",
                    (_now(), conv_id, *self._v2_scope_values(scope)),
                )
                return len(ids)
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where conversation_id=? and tenant_id=? and "
                    f"{_MESSAGE_V1_NULL_PREDICATE}",
                    (conv_id, tenant),
                ).fetchall()
            ]
            self._delete_fts(c, ids)
            c.execute(
                "delete from messages where conversation_id=? and tenant_id=? and "
                f"{_MESSAGE_V1_NULL_PREDICATE}",
                (conv_id, tenant),
            )
            c.execute(
                "delete from message_feedback where conversation_id=? and tenant_id=? and "
                f"{_FEEDBACK_V1_NULL_PREDICATE}",
                (conv_id, tenant),
            )
            c.execute(
                "update conversations set updated_at=? where id=? and tenant_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}",
                (_now(), conv_id, tenant),
            )
            return len(ids)

    def add_message(
        self,
        conv_id: str,
        role: str,
        content: str,
        meta: dict | None = None,
        tenant_id: str = "default",
        *,
        authority=None,
    ) -> str | None:
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                replication_id = str(uuid.uuid4())
                cur = c.execute(
                    "insert into messages("
                    "tenant_id,conversation_id,role,content,meta,created_at,"
                    "installation_scope_id,workspace_id,project,profile_key,"
                    "agent_instance_id,workspace_version,agent_instance_version,"
                    "replication_id"
                    ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        scope.tenant_id,
                        conv_id,
                        role,
                        content,
                        json.dumps(meta or {}, ensure_ascii=False),
                        _now(),
                        scope.installation_scope_id,
                        scope.workspace_id,
                        scope.project_id,
                        scope.profile_key,
                        scope.agent_instance_id,
                        scope.workspace_version,
                        scope.agent_instance_version,
                        replication_id,
                    ),
                )
                self._sync_fts_v2(c, int(cur.lastrowid))
                return replication_id
            cur = c.execute(
                "insert into messages(tenant_id,conversation_id,role,content,meta,created_at) values(?,?,?,?,?,?)",
                (tenant_id or "default", conv_id, role, content, json.dumps(meta or {}, ensure_ascii=False), _now()),
            )
            self._sync_fts(c, int(cur.lastrowid))
        return None

    def list_messages(self, conv_id: str, limit: int = 200, tenant_id: str = "default", *, authority=None, legacy_read=None, legacy_domain=None, legacy_installation_scope_id: str | None = None, legacy_workspace_id: str | None = None, legacy_project_id: str | None = None) -> list[dict]:
        access = self._access(
            "read",
            tenant_id,
            authority=authority,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                rows = c.execute(
                    "select role,content,meta,created_at,tenant_id,installation_scope_id,"
                    "workspace_id,project,profile_key,agent_instance_id,replication_id "
                    "from messages where conversation_id=? and "
                    f"{self._v2_conversation_where()} order by id limit ?",
                    (conv_id, *self._v2_scope_values(scope), limit),
                ).fetchall()
            elif access.mode == "legacy_read":
                scope = access.legacy
                rows = c.execute(
                    "select role,content,meta,created_at,tenant_id from messages "
                    "where tenant_id=? and conversation_id=? and project is null and "
                    f"{_MESSAGE_V1_NULL_PREDICATE} order by id limit ?",
                    (scope.tenant_id, conv_id, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    "select role,content,meta,created_at,tenant_id from messages "
                    "where tenant_id=? and conversation_id=? and "
                    f"{_MESSAGE_V1_NULL_PREDICATE} order by id limit ?",
                    (tenant_id or "default", conv_id, limit),
                ).fetchall()
        return [
            {
                key: value
                for key, value in {
                    "role": row["role"],
                    "content": row["content"],
                    "meta": json.loads(row["meta"] or "{}"),
                    "created_at": row["created_at"],
                    "tenant_id": row["tenant_id"],
                    "workspace_id": row["workspace_id"] if "workspace_id" in row.keys() else None,
                    "profile_key": row["profile_key"] if "profile_key" in row.keys() else None,
                    "agent_instance_id": row["agent_instance_id"] if "agent_instance_id" in row.keys() else None,
                    "replication_id": row["replication_id"] if "replication_id" in row.keys() else None,
                }.items()
                if value is not None
            }
            for row in rows
        ]

    def _list_messages_v1_old(self, conv_id: str, limit: int = 200, tenant_id: str = "default") -> list[dict]:
        with self._c() as c:
            rows = c.execute(
                "select role,content,meta,created_at,tenant_id from messages "
                "where tenant_id=? and conversation_id=? and "
                f"{_MESSAGE_V1_NULL_PREDICATE} order by id limit ?",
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
        authority=None,
        legacy_read=None,
        legacy_domain=None,
        legacy_installation_scope_id: str | None = None,
        legacy_workspace_id: str | None = None,
        legacy_project_id: str | None = None,
    ) -> list[dict]:
        access = self._access(
            "read",
            tenant_id,
            authority=authority,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        q = (query or "").strip()
        if not q:
            return []
        if access.mode == "authority":
            scope = access.authority
            with self._c() as c:
                sql = (
                    "select m.id, m.conversation_id, m.role, m.content, m.created_at, "
                    "c.title, c.project, c.tenant_id, m.workspace_id, m.replication_id "
                    "from messages_fts_ws_v2 f join messages m on m.replication_id=f.replication_id "
                    "join conversations c on c.tenant_id=m.tenant_id and c.id=m.conversation_id "
                    "where messages_fts_ws_v2 match ? and "
                    f"{self._v2_conversation_where('m')} and c.workspace_id=m.workspace_id "
                    "and c.user_id=?"
                )
                params: list = [_fts_query(q), *self._v2_scope_values(scope), user_id]
                if project:
                    sql += " and c.project=?"
                    params.append(project)
                sql += " order by rank limit ?"
                params.append(max(1, int(limit)))
                rows = c.execute(sql, params).fetchall()
                return [dict(row) | {"retrieval_method": "fts5_ws_v2"} for row in rows]
        try:
            with self._c() as c:
                sql = (
                    "select m.id, m.conversation_id, m.role, m.content, m.created_at, c.title, c.project, c.tenant_id "
                    "from messages_fts f join messages m on m.id=f.rowid "
                    "join conversations c on c.tenant_id=m.tenant_id and c.id=m.conversation_id "
                    "where messages_fts match ? and c.tenant_id=? and c.user_id=? and "
                    f"{_message_v1_null('m')} and {_conversation_v1_null('c')}"
                )
                if access.mode == "legacy_read":
                    tenant = access.legacy.tenant_id
                    forced_project = access.legacy.project_id
                else:
                    tenant = tenant_id or "default"
                    forced_project = project
                params: list = [_fts_query(q), tenant, user_id]
                if forced_project:
                    sql += " and c.project=?"
                    params.append(forced_project)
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
            "where c.tenant_id=? and c.user_id=? and m.content like ? and "
            f"{_message_v1_null('m')} and {_conversation_v1_null('c')}"
        )
        if access.mode == "legacy_read":
            tenant = access.legacy.tenant_id
            forced_project = access.legacy.project_id
        else:
            tenant = tenant_id or "default"
            forced_project = project
        params = [tenant, user_id, like]
        if forced_project:
            sql += " and c.project=?"
            params.append(forced_project)
        sql += " order by m.id desc limit ?"
        params.append(max(1, int(limit)))
        with self._c() as c:
            return [dict(row) | {"retrieval_method": "like"} for row in c.execute(sql, params).fetchall()]

    def truncate(self, conv_id: str, keep: int, tenant_id: str = "default", *, authority=None) -> None:
        access = self._access("write", tenant_id, authority=authority)
        keep = max(0, int(keep))
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                ids = [
                    row["id"]
                    for row in c.execute(
                        "select id from messages where conversation_id=? and "
                        f"{self._v2_conversation_where()} order by id",
                        (conv_id, *self._v2_scope_values(scope)),
                    ).fetchall()
                ]
                drop = ids[keep:]
                if drop:
                    qs = ",".join("?" * len(drop))
                    self._delete_fts_v2(c, drop)
                    c.execute(f"delete from messages where id in ({qs})", drop)
                return
            ids = [
                row["id"]
                for row in c.execute(
                    "select id from messages where tenant_id=? and conversation_id=? and "
                    f"{_MESSAGE_V1_NULL_PREDICATE} order by id",
                    (tenant_id or "default", conv_id),
                ).fetchall()
            ]
            drop = ids[keep:]
            if drop:
                qs = ",".join("?" * len(drop))
                c.execute(f"delete from messages where id in ({qs})", drop)
                self._delete_fts(c, drop)

    def touch(self, conv_id: str, tenant_id: str = "default", *, authority=None) -> None:
        access = self._access("write", tenant_id, authority=authority)
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                c.execute(
                    "update conversations set updated_at=? where id=? and "
                    f"{self._v2_conversation_where()}",
                    (_now(), conv_id, *self._v2_scope_values(scope)),
                )
                return
            c.execute(
                "update conversations set updated_at=? where id=? and tenant_id=? and "
                f"{_CONVERSATION_V1_NULL_PREDICATE}",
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
        *,
        authority=None,
    ) -> dict:
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        cats = json.dumps(categories or [], ensure_ascii=False) if categories else None
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                c.execute(
                    "insert into message_feedback("
                    "tenant_id,conversation_id,message_ts,rating,categories,note,user_id,created_at,"
                    "installation_scope_id,workspace_id,project,profile_key,agent_instance_id,"
                    "workspace_version,agent_instance_version"
                    ") values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "on conflict(tenant_id,conversation_id,message_ts) do update set "
                    "rating=excluded.rating, categories=excluded.categories, note=excluded.note, "
                    "created_at=excluded.created_at",
                    (
                        scope.tenant_id,
                        conv_id,
                        message_ts,
                        rating,
                        cats,
                        note,
                        user_id,
                        now,
                        scope.installation_scope_id,
                        scope.workspace_id,
                        scope.project_id,
                        scope.profile_key,
                        scope.agent_instance_id,
                        scope.workspace_version,
                        scope.agent_instance_version,
                    ),
                )
                return {"conversation_id": conv_id, "message_ts": message_ts, "rating": rating}
            c.execute(
                "insert into message_feedback(tenant_id,conversation_id,message_ts,rating,categories,note,user_id,created_at) "
                "values(?,?,?,?,?,?,?,?) "
                "on conflict(tenant_id,conversation_id,message_ts) do update set "
                "rating=excluded.rating, categories=excluded.categories, note=excluded.note, created_at=excluded.created_at",
                (tenant_id or "default", conv_id, message_ts, rating, cats, note, user_id, now),
            )
        return {"conversation_id": conv_id, "message_ts": message_ts, "rating": rating}

    def list_feedback(self, conv_id: str, tenant_id: str = "default", *, authority=None, legacy_read=None, legacy_domain=None, legacy_installation_scope_id: str | None = None, legacy_workspace_id: str | None = None, legacy_project_id: str | None = None) -> list[dict]:
        access = self._access(
            "read",
            tenant_id,
            authority=authority,
            legacy_read=legacy_read,
            legacy_domain=legacy_domain,
            legacy_installation_scope_id=legacy_installation_scope_id,
            legacy_workspace_id=legacy_workspace_id,
            legacy_project_id=legacy_project_id,
        )
        with self._c() as c:
            if access.mode == "authority":
                scope = access.authority
                rows = c.execute(
                    "select message_ts, rating, categories, note, created_at from message_feedback "
                    "where conversation_id=? and "
                    f"{self._v2_conversation_where()} order by id",
                    (conv_id, *self._v2_scope_values(scope)),
                ).fetchall()
            elif access.mode == "legacy_read":
                rows = c.execute(
                    "select message_ts, rating, categories, note, created_at from message_feedback "
                    "where tenant_id=? and conversation_id=? and "
                    f"{_FEEDBACK_V1_NULL_PREDICATE} order by id",
                    (access.legacy.tenant_id, conv_id),
                ).fetchall()
            else:
                rows = c.execute(
                    "select message_ts, rating, categories, note, created_at from message_feedback "
                    "where tenant_id=? and conversation_id=? and "
                    f"{_FEEDBACK_V1_NULL_PREDICATE} order by id",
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

    def _sync_fts_v2(self, c, message_id: int) -> None:
        row = c.execute(
            "select id, content, tenant_id, conversation_id, project, profile_key, "
            "agent_instance_id, workspace_id, installation_scope_id, workspace_version, "
            "agent_instance_version, replication_id, role, created_at from messages where id=?",
            (message_id,),
        ).fetchone()
        if not row:
            return
        c.execute("delete from messages_fts_ws_v2 where replication_id=?", (row["replication_id"],))
        c.execute(
            "insert into messages_fts_ws_v2("
            "content,replication_id,installation_scope_id,tenant_id,workspace_id,"
            "conversation_id,project,profile_key,agent_instance_id,workspace_version,"
            "agent_instance_version,role,created_at"
            ") values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row["content"] or "",
                row["replication_id"],
                row["installation_scope_id"],
                row["tenant_id"],
                row["workspace_id"],
                row["conversation_id"],
                row["project"],
                row["profile_key"],
                row["agent_instance_id"],
                row["workspace_version"],
                row["agent_instance_version"],
                row["role"],
                row["created_at"],
            ),
        )

    def _delete_fts(self, c, message_ids: list[int]) -> None:
        try:
            for message_id in message_ids:
                c.execute("delete from messages_fts where rowid=?", (message_id,))
        except sqlite3.OperationalError:
            pass

    def _delete_fts_v2(self, c, message_ids: list[int]) -> None:
        for message_id in message_ids:
            row = c.execute("select replication_id from messages where id=?", (message_id,)).fetchone()
            if row and row["replication_id"]:
                c.execute("delete from messages_fts_ws_v2 where replication_id=?", (row["replication_id"],))


def _fts_query(query: str) -> str:
    tokens = [part.replace('"', " ").strip() for part in query.split() if part.strip()]
    return " OR ".join(f'"{token}"' for token in tokens) if tokens else '""'
