"""SQLite-backed pending approval repository.

P04 keeps the existing v1 approval store as the primary store, but hardens the
write path with a small operation/content-ref adapter.  The adapter is not the
final P12 Operation platform; it exists to make the current approve/reject path
fail closed unless scope, SoD, version, idempotency and audit/effect metadata
are present.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.observability.evidence import sanitize_payload
from app.workspaces.state_scope import (
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_BINDING_UNTRUSTED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    validate_workspace_state_binding_mode,
    workspace_state_build_edition,
    workspace_state_error,
)
from vango_harness.context import RunContext, WorkspaceBindingError
from vango_harness.messages import ToolCall

DDL = """
create table if not exists approval_requests(
  approval_id text primary key,
  tenant_id text not null,
  run_id text not null,
  trace_id text,
  request_id text,
  thread_id text,
  user_id text not null,
  project text not null,
  tool_name text not null,
  tool_call_id text,
  status text not null,
  idempotency_key text not null,
  args_json text not null,
  draft_json text not null,
  result_json text,
  error text,
  created_at text not null,
  updated_at text not null,
  decided_at text,
  decided_by text,
  decision_reason text,
  unique(tenant_id, project, tool_name, idempotency_key)
);
create index if not exists idx_approvals_run on approval_requests(tenant_id, run_id);
create index if not exists idx_approvals_user_status on approval_requests(tenant_id, user_id, status);
"""

P04_DDL = """
create table if not exists approval_content_refs(
  content_ref text primary key,
  tenant_id text not null,
  project text not null,
  approval_id text not null,
  classification text not null,
  digest text not null,
  content_json text not null,
  created_at text not null,
  expires_at text,
  read_audit_json text not null default '[]'
);
create index if not exists idx_approval_content_refs_approval
  on approval_content_refs(tenant_id, project, approval_id);

create table if not exists approval_operations(
  operation_id text primary key,
  tenant_id text not null,
  project text not null,
  approval_id text not null,
  operation text not null,
  resource_type text,
  resource_id text,
  expected_version text not null,
  idempotency_key text not null,
  request_hash text not null,
  status text not null,
  maker_user_id text not null,
  checker_user_id text,
  reason text,
  ticket text,
  audit_intent_json text not null,
  effect_contract_json text not null,
  receipt_json text,
  public_result_json text,
  error_code text,
  created_at text not null,
  updated_at text not null,
  completed_at text,
  unique(tenant_id, project, approval_id, idempotency_key)
);
create index if not exists idx_approval_operations_approval
  on approval_operations(tenant_id, project, approval_id);
"""

APPROVAL_REQUEST_HASH_VERSION_V2 = "workspace-approval-request-v2"
APPROVAL_RESOLUTION_HASH_VERSION_V2 = "workspace-approval-resolution-v2"
APPROVAL_IDEMPOTENCY_KEY_VERSION_V2 = "workspace-approval-idempotency-v2"
_APPROVAL_WORKSPACE_VERSION = 1
_APPROVAL_AGENT_INSTANCE_VERSION = 1
_APPROVAL_V3_REQUEST_COLUMNS = {
    "installation_scope_id": "installation_scope_id text",
    "workspace_id": "workspace_id text",
    "profile_key": "profile_key text",
    "agent_instance_id": "agent_instance_id text",
    "workspace_version": "workspace_version integer",
    "agent_instance_version": "agent_instance_version integer",
    "request_hash_version": "request_hash_version text",
    "resolution_hash_version": "resolution_hash_version text",
    "idempotency_key_version": "idempotency_key_version text",
    "idempotency_scope_hash": "idempotency_scope_hash text",
    "active_operation_id": "active_operation_id text",
    "commit_fence": "commit_fence text",
    "dispatch_state": "dispatch_state text",
    "dispatch_claim_owner": "dispatch_claim_owner text",
    "dispatch_claim_expires_at": "dispatch_claim_expires_at text",
}
_APPROVAL_V3_CHILD_COLUMNS = {
    "installation_scope_id": "installation_scope_id text",
    "workspace_id": "workspace_id text",
    "profile_key": "profile_key text",
    "agent_instance_id": "agent_instance_id text",
    "workspace_version": "workspace_version integer",
    "agent_instance_version": "agent_instance_version integer",
}
_APPROVAL_V3_OPERATION_COLUMNS = {
    **_APPROVAL_V3_CHILD_COLUMNS,
    "request_hash_version": "request_hash_version text",
    "resolution_hash_version": "resolution_hash_version text",
    "idempotency_key_version": "idempotency_key_version text",
    "idempotency_scope_hash": "idempotency_scope_hash text",
    "commit_fence": "commit_fence text",
    "dispatch_claim_owner": "dispatch_claim_owner text",
}
_APPROVAL_REQUEST_V3_FIELDS = tuple(_APPROVAL_V3_REQUEST_COLUMNS)
_APPROVAL_CHILD_V3_FIELDS = tuple(_APPROVAL_V3_CHILD_COLUMNS)
_APPROVAL_OPERATION_V3_FIELDS = tuple(_APPROVAL_V3_OPERATION_COLUMNS)
_APPROVAL_REQUEST_REQUIRED_V3_FIELDS = (
    "installation_scope_id",
    "workspace_id",
    "profile_key",
    "agent_instance_id",
    "workspace_version",
    "agent_instance_version",
    "request_hash_version",
    "idempotency_key_version",
    "idempotency_scope_hash",
    "dispatch_state",
)


class ApprovalSafetyError(RuntimeError):
    """Raised when an approval write path must remain fail-closed."""

    def __init__(self, code: str, detail: str, *, status_code: int = 409):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class ApprovalIdempotencyConflict(ApprovalSafetyError):
    def __init__(self, detail: str = "approval idempotency key was reused with a different request hash"):
        super().__init__("approval_idempotency_conflict", detail, status_code=409)


class ApprovalPreconditionFailed(ApprovalSafetyError):
    def __init__(self, code: str, detail: str, *, status_code: int = 412):
        super().__init__(code, detail, status_code=status_code)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ttl(days: int = 7) -> str:
    return (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


def _json_loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _digest(value: Any) -> str:
    return hashlib.sha256(_json_dumps(value).encode("utf-8")).hexdigest()


def _canonical_digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _scope_hash(scope: dict[str, object], idempotency_key: str) -> str:
    return _canonical_digest(
        {
            "idempotency_key": idempotency_key,
            "installation_scope_id": scope["installation_scope_id"],
            "tenant_id": scope["tenant_id"],
            "workspace_id": scope["workspace_id"],
            "project": scope["project"],
            "profile_key": scope["profile_key"],
            "agent_instance_id": scope["agent_instance_id"],
            "version": APPROVAL_IDEMPOTENCY_KEY_VERSION_V2,
        }
    )


def approval_request_hash(*, tool_name: str, project: str, arguments: dict, draft: dict) -> str:
    return _digest(
        {
            "arguments": arguments,
            "draft": draft,
            "project": project,
            "tool_name": tool_name,
            "version": "p04.approval.request.v1",
        }
    )


def approval_resolution_hash(
    *,
    decision: str,
    reason: str,
    ticket: str,
    expected_version: str,
    approval_id: str | None = None,
) -> str:
    return _digest(
        {
            "approval_id": approval_id or "",
            "decision": decision,
            "expected_version": expected_version,
            "reason": reason,
            "ticket": ticket,
            "version": "p04.approval.resolve.v1",
        }
    )


def approval_request_hash_v2(
    *,
    scope: dict[str, object],
    workspace_version: int,
    agent_instance_version: int,
    tool_name: str,
    args_digest: str,
    draft_digest: str,
    idempotency_key: str,
) -> str:
    return _canonical_digest(
        {
            "agent_instance_id": scope["agent_instance_id"],
            "agent_instance_version": agent_instance_version,
            "args_digest": args_digest,
            "draft_digest": draft_digest,
            "idempotency_key": idempotency_key,
            "installation_scope_id": scope["installation_scope_id"],
            "profile_key": scope["profile_key"],
            "project": scope["project"],
            "tenant_id": scope["tenant_id"],
            "tool_name": tool_name,
            "version": APPROVAL_REQUEST_HASH_VERSION_V2,
            "workspace_id": scope["workspace_id"],
            "workspace_version": workspace_version,
        }
    )


def approval_resolution_hash_v2(
    row: dict,
    *,
    decision: str,
    reason: str,
    ticket: str,
    expected_version: str,
    idempotency_key: str,
) -> str:
    return _canonical_digest(
        {
            "agent_instance_id": row.get("agent_instance_id"),
            "agent_instance_version": row.get("agent_instance_version"),
            "approval_id": row.get("approval_id"),
            "decision": decision,
            "expected_version": expected_version,
            "idempotency_key": idempotency_key,
            "installation_scope_id": row.get("installation_scope_id"),
            "profile_key": row.get("profile_key"),
            "project": row.get("project"),
            "reason": reason,
            "tenant_id": row.get("tenant_id"),
            "ticket": ticket,
            "version": APPROVAL_RESOLUTION_HASH_VERSION_V2,
            "workspace_id": row.get("workspace_id"),
            "workspace_version": row.get("workspace_version"),
        }
    )


def _public_draft(draft: dict, *, args_digest: str, draft_digest: str, content_ref: str) -> dict:
    return {
        "content_ref": content_ref,
        "digest": draft_digest,
        "preview": sanitize_payload(draft.get("preview") or {}),
        "raw_args_recorded": False,
        "raw_draft_recorded": False,
        "args_digest": args_digest,
    }


def _safe_error_code(error: str | None) -> str | None:
    if not error:
        return None
    code = str(error).strip().splitlines()[0][:120]
    return code or "approval_commit_failed"


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"pragma table_info({table})").fetchall()}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    if column not in _table_columns(conn, table):
        conn.execute(f"alter table {table} add column {ddl}")


def _null_predicate(fields: tuple[str, ...], prefix: str = "") -> str:
    owner = f"{prefix}." if prefix else ""
    return " and ".join(f"{owner}{field} is null" for field in fields)


def _present_predicate(fields: tuple[str, ...], prefix: str = "") -> str:
    owner = f"{prefix}." if prefix else ""
    return " and ".join(f"{owner}{field} is not null" for field in fields)


def _version_predicate(prefix: str) -> str:
    return (
        f"typeof({prefix}.workspace_version)='integer' and "
        f"{prefix}.workspace_version between 1 and 9223372036854775807 and "
        f"typeof({prefix}.agent_instance_version)='integer' and "
        f"{prefix}.agent_instance_version between 1 and 9223372036854775807"
    )


def _request_shape_expression(prefix: str) -> str:
    complete = (
        f"{_present_predicate(_APPROVAL_REQUEST_REQUIRED_V3_FIELDS, prefix)} and "
        f"{_version_predicate(prefix)} and "
        f"{prefix}.request_hash_version='{APPROVAL_REQUEST_HASH_VERSION_V2}' and "
        f"{prefix}.idempotency_key_version='{APPROVAL_IDEMPOTENCY_KEY_VERSION_V2}' and "
        f"{prefix}.dispatch_state in ('pending','dispatching','committed','failed','rejected')"
    )
    return f"(({_null_predicate(_APPROVAL_REQUEST_V3_FIELDS, prefix)}) or ({complete}))"


def _child_parent_expression(prefix: str) -> str:
    return (
        "exists (select 1 from approval_requests parent where "
        f"parent.approval_id={prefix}.approval_id and "
        f"parent.tenant_id={prefix}.tenant_id and "
        f"parent.project={prefix}.project and "
        f"parent.installation_scope_id={prefix}.installation_scope_id and "
        f"parent.workspace_id={prefix}.workspace_id and "
        f"parent.profile_key={prefix}.profile_key and "
        f"parent.agent_instance_id={prefix}.agent_instance_id and "
        f"parent.workspace_version={prefix}.workspace_version and "
        f"parent.agent_instance_version={prefix}.agent_instance_version)"
    )


def _child_shape_expression(prefix: str, fields: tuple[str, ...]) -> str:
    return (
        f"(({_null_predicate(fields, prefix)}) or "
        f"(({_present_predicate(fields, prefix)}) and {_version_predicate(prefix)} "
        f"and {_child_parent_expression(prefix)}))"
    )


def _approval_catalog_sql(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute("select sql from sqlite_master where name=?", (name,)).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def _validate_approval_v3_catalog(conn: sqlite3.Connection) -> None:
    table_columns = {
        table: _table_columns(conn, table)
        for table in (
            "approval_requests",
            "approval_content_refs",
            "approval_operations",
        )
    }
    if not set(_APPROVAL_V3_REQUEST_COLUMNS).issubset(table_columns["approval_requests"]):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    if not set(_APPROVAL_V3_CHILD_COLUMNS).issubset(table_columns["approval_content_refs"]):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    if not set(_APPROVAL_V3_OPERATION_COLUMNS).issubset(table_columns["approval_operations"]):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    for name in (
        "trg_approval_requests_ws_shape_v3_insert",
        "trg_approval_requests_ws_shape_v3_update",
        "trg_approval_content_refs_ws_parent_v3_insert",
        "trg_approval_content_refs_ws_parent_v3_update",
        "trg_approval_operations_ws_parent_v3_insert",
        "trg_approval_operations_ws_parent_v3_update",
    ):
        sql = _approval_catalog_sql(conn, name)
        if (
            sql is None
            or WORKSPACE_STATE_INTEGRITY_ERROR not in sql
            or "workspace_id" not in sql
            or "approval_requests" not in sql
        ):
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)


def _p04_migration(conn: sqlite3.Connection) -> None:
    for column, ddl in {
        "resource_type": "resource_type text",
        "resource_id": "resource_id text",
        "operation": "operation text",
        "resource_version": "resource_version text",
        "expected_version": "expected_version text",
        "maker_user_id": "maker_user_id text",
        "checker_user_id": "checker_user_id text",
        "claim_owner": "claim_owner text",
        "claim_expires_at": "claim_expires_at text",
        "expires_at": "expires_at text",
        "classification": "classification text",
        "args_digest": "args_digest text",
        "draft_digest": "draft_digest text",
        "content_ref": "content_ref text",
        "request_hash": "request_hash text",
        "side_effect_class": "side_effect_class text",
        "operation_id": "operation_id text",
        "receipt_json": "receipt_json text",
        "public_result_json": "public_result_json text",
        "result_digest": "result_digest text",
        "error_digest": "error_digest text",
        "ticket": "ticket text",
    }.items():
        _ensure_column(conn, "approval_requests", column, ddl)
    conn.executescript(P04_DDL)


def _approval_v3_migration(conn: sqlite3.Connection) -> None:
    for column, ddl in _APPROVAL_V3_REQUEST_COLUMNS.items():
        _ensure_column(conn, "approval_requests", column, ddl)
    for column, ddl in _APPROVAL_V3_CHILD_COLUMNS.items():
        _ensure_column(conn, "approval_content_refs", column, ddl)
    for column, ddl in _APPROVAL_V3_OPERATION_COLUMNS.items():
        _ensure_column(conn, "approval_operations", column, ddl)
    conn.executescript(
        f"""
        create index if not exists idx_approvals_ws_run
          on approval_requests(installation_scope_id,tenant_id,workspace_id,run_id);
        create index if not exists idx_approvals_ws_user_status
          on approval_requests(installation_scope_id,tenant_id,workspace_id,user_id,status);
        create index if not exists idx_approvals_ws_status
          on approval_requests(installation_scope_id,tenant_id,workspace_id,project,status);
        create index if not exists idx_approvals_ws_approval
          on approval_requests(installation_scope_id,tenant_id,workspace_id,approval_id);
        create index if not exists idx_approval_content_refs_ws_approval
          on approval_content_refs(installation_scope_id,tenant_id,workspace_id,approval_id);
        create index if not exists idx_approval_operations_ws_approval
          on approval_operations(installation_scope_id,tenant_id,workspace_id,approval_id);

        create trigger if not exists trg_approval_requests_ws_shape_v3_insert
        before insert on approval_requests begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_request_shape_expression('new')};
        end;
        create trigger if not exists trg_approval_requests_ws_shape_v3_update
        before update on approval_requests begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_request_shape_expression('new')};
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where old.approval_id is not new.approval_id;
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where old.workspace_id is not new.workspace_id;
        end;

        create trigger if not exists trg_approval_content_refs_ws_parent_v3_insert
        before insert on approval_content_refs begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_child_shape_expression('new', _APPROVAL_CHILD_V3_FIELDS)};
        end;
        create trigger if not exists trg_approval_content_refs_ws_parent_v3_update
        before update on approval_content_refs begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_child_shape_expression('new', _APPROVAL_CHILD_V3_FIELDS)};
        end;

        create trigger if not exists trg_approval_operations_ws_parent_v3_insert
        before insert on approval_operations begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_child_shape_expression('new', _APPROVAL_OPERATION_V3_FIELDS)};
        end;
        create trigger if not exists trg_approval_operations_ws_parent_v3_update
        before update on approval_operations begin
          select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}')
          where not {_child_shape_expression('new', _APPROVAL_OPERATION_V3_FIELDS)};
        end;
        """
    )
    _validate_approval_v3_catalog(conn)


_MIGRATIONS = [lambda c: c.executescript(DDL), _p04_migration, _approval_v3_migration]


def _apply_migrations(conn: sqlite3.Connection) -> int:
    conn.execute("create table if not exists approval_schema_meta(version integer not null)")
    conn.commit()
    row = conn.execute("select max(version) from approval_schema_meta").fetchone()
    current = row[0] if row and row[0] is not None else 0
    for i, mig in enumerate(_MIGRATIONS, start=1):
        if i <= current:
            continue
        try:
            mig(conn)
            conn.execute("insert into approval_schema_meta(version) values(?)", (i,))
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
    _validate_approval_v3_catalog(conn)
    return max(current, len(_MIGRATIONS))


class ApprovalRepository:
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

    @staticmethod
    def approval_resolution_hash_v2(
        row: dict,
        *,
        decision: str,
        reason: str,
        ticket: str,
        expected_version: str,
        idempotency_key: str,
    ) -> str:
        return approval_resolution_hash_v2(
            row,
            decision=decision,
            reason=reason,
            ticket=ticket,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
        )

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
    def _scope_values(scope_snapshot: object) -> dict[str, object]:
        try:
            return {
                "installation_scope_id": scope_snapshot.installation_scope_id,
                "tenant_id": scope_snapshot.tenant_id,
                "workspace_id": scope_snapshot.workspace_id,
                "project": scope_snapshot.project_id,
                "profile_key": scope_snapshot.profile_key,
                "agent_instance_id": scope_snapshot.agent_instance_id,
            }
        except AttributeError as exc:
            raise workspace_state_error(WORKSPACE_BINDING_REQUIRED) from exc

    @staticmethod
    def _scope_where(alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return (
            f"{prefix}installation_scope_id=? and {prefix}tenant_id=? and "
            f"{prefix}workspace_id=?"
        )

    @staticmethod
    def _scope_params(scope: dict[str, object]) -> tuple[object, ...]:
        return (
            scope["installation_scope_id"],
            scope["tenant_id"],
            scope["workspace_id"],
        )

    @staticmethod
    def _is_v2_row(row: sqlite3.Row | dict) -> bool:
        try:
            return bool(row["workspace_id"])
        except (KeyError, IndexError):
            return False

    def create_or_get(
        self,
        ctx: RunContext,
        call: ToolCall,
        *,
        idempotency_key: str,
        draft: dict,
    ) -> dict:
        scope_snapshot = self._ctx_scope(ctx)
        if scope_snapshot is not None:
            return self._create_or_get_v2(
                ctx,
                call,
                idempotency_key=idempotency_key,
                draft=draft,
                scope_snapshot=scope_snapshot,
            )
        tenant_id = ctx.tenant_id or "default"
        project = ctx.project or "default"
        now = _now()
        request_hash = approval_request_hash(
            tool_name=call.name,
            project=project,
            arguments=call.arguments or {},
            draft=draft or {},
        )
        args_digest = _digest(call.arguments or {})
        draft_digest = _digest(draft or {})
        classification = str((draft or {}).get("classification") or "confidential")
        resource_type = str((draft or {}).get("resource_type") or call.name)
        resource_id = str((draft or {}).get("resource_id") or idempotency_key)
        operation = str((draft or {}).get("operation") or call.name)
        resource_version = str((draft or {}).get("resource_version") or (draft or {}).get("version") or "1")
        side_effect_class = str((draft or {}).get("side_effect_class") or "external_write")
        expires_at = str((draft or {}).get("expires_at") or _ttl())
        with self._conn() as c:
            existing = c.execute(
                "select * from approval_requests where tenant_id=? and project=? and tool_name=? and idempotency_key=?",
                (tenant_id, project, call.name, idempotency_key),
            ).fetchone()
            if existing:
                existing_hash = existing["request_hash"] if "request_hash" in existing.keys() else None
                if existing_hash and existing_hash != request_hash:
                    raise ApprovalIdempotencyConflict()
                return self._decode(existing, c)
            approval_id = str(uuid.uuid4())
            content_ref = f"approval-content:{approval_id}"
            content = {
                "arguments": call.arguments or {},
                "draft": draft or {},
                "tool_name": call.name,
                "tool_call_id": call.id,
                "schema_version": "p04.approval.content.v1",
            }
            c.execute(
                """
                insert into approval_content_refs(
                  content_ref,tenant_id,project,approval_id,classification,digest,content_json,created_at,expires_at
                ) values(?,?,?,?,?,?,?,?,?)
                """,
                (
                    content_ref,
                    tenant_id,
                    project,
                    approval_id,
                    classification,
                    _digest(content),
                    _json_dumps(content),
                    now,
                    expires_at,
                ),
            )
            c.execute(
                """
                insert into approval_requests(
                  approval_id,tenant_id,run_id,trace_id,request_id,thread_id,user_id,
                  project,tool_name,tool_call_id,status,idempotency_key,args_json,draft_json,
                  created_at,updated_at,resource_type,resource_id,operation,resource_version,
                  expected_version,maker_user_id,expires_at,classification,args_digest,draft_digest,
                  content_ref,request_hash,side_effect_class
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    approval_id,
                    tenant_id,
                    ctx.run_id,
                    ctx.trace_id,
                    ctx.request_id,
                    ctx.thread_id,
                    ctx.identity.user_id,
                    project,
                    call.name,
                    call.id,
                    "pending",
                    idempotency_key,
                    _json_dumps({"digest": args_digest, "raw_recorded": False}),
                    _json_dumps(_public_draft(draft or {}, args_digest=args_digest, draft_digest=draft_digest, content_ref=content_ref)),
                    now,
                    now,
                    resource_type,
                    resource_id,
                    operation,
                    resource_version,
                    resource_version,
                    ctx.identity.user_id,
                    expires_at,
                    classification,
                    args_digest,
                    draft_digest,
                    content_ref,
                    request_hash,
                    side_effect_class,
                ),
            )
            row = c.execute("select * from approval_requests where approval_id=?", (approval_id,)).fetchone()
            return self._decode(row, c)

    def _create_or_get_v2(
        self,
        ctx: RunContext,
        call: ToolCall,
        *,
        idempotency_key: str,
        draft: dict,
        scope_snapshot: object,
    ) -> dict:
        scope = self._scope_values(scope_snapshot)
        now = _now()
        args_digest = _digest(call.arguments or {})
        draft_digest = _digest(draft or {})
        request_hash = approval_request_hash_v2(
            scope=scope,
            workspace_version=_APPROVAL_WORKSPACE_VERSION,
            agent_instance_version=_APPROVAL_AGENT_INSTANCE_VERSION,
            tool_name=call.name,
            args_digest=args_digest,
            draft_digest=draft_digest,
            idempotency_key=idempotency_key,
        )
        idempotency_scope_hash = _scope_hash(scope, idempotency_key)
        classification = str((draft or {}).get("classification") or "confidential")
        resource_type = str((draft or {}).get("resource_type") or call.name)
        resource_id = str((draft or {}).get("resource_id") or idempotency_key)
        operation = str((draft or {}).get("operation") or call.name)
        resource_version = str((draft or {}).get("resource_version") or (draft or {}).get("version") or "1")
        side_effect_class = str((draft or {}).get("side_effect_class") or "external_write")
        expires_at = str((draft or {}).get("expires_at") or _ttl())
        with self._conn() as c:
            existing = c.execute(
                "select * from approval_requests where tenant_id=? and project=? and tool_name=? and idempotency_key=?",
                (scope["tenant_id"], scope["project"], call.name, idempotency_key),
            ).fetchone()
            if existing:
                if existing["workspace_id"] != scope["workspace_id"]:
                    raise workspace_state_error(WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT)
                existing_hash = existing["request_hash"] if "request_hash" in existing.keys() else None
                if existing_hash == request_hash:
                    return self._decode(existing, c)
                raise ApprovalIdempotencyConflict()
            approval_id = str(uuid.uuid4())
            content_ref = f"approval-content:{approval_id}"
            content = {
                "arguments": call.arguments or {},
                "draft": draft or {},
                "tool_name": call.name,
                "tool_call_id": call.id,
                "schema_version": "workspace-approval-content-v2",
            }
            c.execute(
                """
                insert into approval_requests(
                  approval_id,tenant_id,run_id,trace_id,request_id,thread_id,user_id,
                  project,tool_name,tool_call_id,status,idempotency_key,args_json,draft_json,
                  created_at,updated_at,resource_type,resource_id,operation,resource_version,
                  expected_version,maker_user_id,expires_at,classification,args_digest,draft_digest,
                  content_ref,request_hash,side_effect_class,installation_scope_id,workspace_id,
                  profile_key,agent_instance_id,workspace_version,agent_instance_version,
                  request_hash_version,idempotency_key_version,idempotency_scope_hash,dispatch_state
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    approval_id,
                    scope["tenant_id"],
                    ctx.run_id,
                    ctx.trace_id,
                    ctx.request_id,
                    ctx.thread_id,
                    ctx.identity.user_id,
                    scope["project"],
                    call.name,
                    call.id,
                    "pending",
                    idempotency_key,
                    _json_dumps({"digest": args_digest, "raw_recorded": False}),
                    _json_dumps(_public_draft(draft or {}, args_digest=args_digest, draft_digest=draft_digest, content_ref=content_ref)),
                    now,
                    now,
                    resource_type,
                    resource_id,
                    operation,
                    resource_version,
                    resource_version,
                    ctx.identity.user_id,
                    expires_at,
                    classification,
                    args_digest,
                    draft_digest,
                    content_ref,
                    request_hash,
                    side_effect_class,
                    scope["installation_scope_id"],
                    scope["workspace_id"],
                    scope["profile_key"],
                    scope["agent_instance_id"],
                    _APPROVAL_WORKSPACE_VERSION,
                    _APPROVAL_AGENT_INSTANCE_VERSION,
                    APPROVAL_REQUEST_HASH_VERSION_V2,
                    APPROVAL_IDEMPOTENCY_KEY_VERSION_V2,
                    idempotency_scope_hash,
                    "pending",
                ),
            )
            c.execute(
                """
                insert into approval_content_refs(
                  content_ref,tenant_id,project,approval_id,classification,digest,content_json,
                  created_at,expires_at,installation_scope_id,workspace_id,profile_key,
                  agent_instance_id,workspace_version,agent_instance_version
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    content_ref,
                    scope["tenant_id"],
                    scope["project"],
                    approval_id,
                    classification,
                    _digest(content),
                    _json_dumps(content),
                    now,
                    expires_at,
                    scope["installation_scope_id"],
                    scope["workspace_id"],
                    scope["profile_key"],
                    scope["agent_instance_id"],
                    _APPROVAL_WORKSPACE_VERSION,
                    _APPROVAL_AGENT_INSTANCE_VERSION,
                ),
            )
            row = c.execute("select * from approval_requests where approval_id=?", (approval_id,)).fetchone()
            return self._decode(row, c)

    def get(self, tenant_id: str, approval_id: str, *, authority: object | None = None) -> dict | None:
        with self._conn() as c:
            if authority is not None:
                scope = self._scope_values(authority)
                if scope["tenant_id"] != (tenant_id or "default"):
                    raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
                row = c.execute(
                    "select * from approval_requests where "
                    f"{self._scope_where()} and approval_id=?",
                    (*self._scope_params(scope), approval_id),
                ).fetchone()
                return self._decode(row, c) if row else None
            row = c.execute(
                "select * from approval_requests where tenant_id=? and approval_id=? and installation_scope_id is null",
                (tenant_id or "default", approval_id),
            ).fetchone()
            return self._decode(row, c) if row else None

    def list(
        self,
        tenant_id: str,
        *,
        status: str | None = None,
        project: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
        authority: object | None = None,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        try:
            limit = int(limit or 100)
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 500))
        if authority is not None:
            scope = self._scope_values(authority)
            if scope["tenant_id"] != tenant_id:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            sql = "select * from approval_requests where " + self._scope_where()
            params: list[Any] = [*self._scope_params(scope)]
        else:
            sql = "select * from approval_requests where tenant_id=? and installation_scope_id is null"
            params = [tenant_id]
        if status:
            sql += " and status=?"
            params.append(status)
        if project:
            sql += " and project=?"
            params.append(project)
        if user_id:
            sql += " and user_id=?"
            params.append(user_id)
        sql += " order by updated_at desc, created_at desc limit ?"
        params.append(limit)
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
            return [self._decode(row, c) for row in rows]

    def status_counts(
        self,
        tenant_id: str,
        *,
        project: str | None = None,
        authority: object | None = None,
    ) -> dict[str, int]:
        tenant_id = tenant_id or "default"
        if authority is not None:
            scope = self._scope_values(authority)
            if scope["tenant_id"] != tenant_id:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            sql = "select status, count(*) from approval_requests where " + self._scope_where()
            params: list[Any] = [*self._scope_params(scope)]
        else:
            sql = "select status, count(*) from approval_requests where tenant_id=? and installation_scope_id is null"
            params = [tenant_id]
        if project:
            sql += " and project=?"
            params.append(project)
        sql += " group by status"
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return {str(row[0]): int(row[1]) for row in rows}

    def reject(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None = None,
        *,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        expected_version: str | None = None,
        ticket: str | None = None,
        authority: object | None = None,
    ) -> dict | None:
        return self._begin_decision(
            tenant_id,
            approval_id,
            decided_by,
            reason,
            decision="reject",
            status="rejected",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            expected_version=expected_version,
            ticket=ticket,
            authority=authority,
        )

    def begin_commit(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None = None,
        *,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        expected_version: str | None = None,
        ticket: str | None = None,
        authority: object | None = None,
    ) -> dict | None:
        return self._begin_decision(
            tenant_id,
            approval_id,
            decided_by,
            reason,
            decision="approve",
            status="committing",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            expected_version=expected_version,
            ticket=ticket,
            include_content=True,
            authority=authority,
        )

    def mark_committed(
        self,
        tenant_id: str,
        approval_id: str,
        result: dict,
        *,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        return self._set_terminal(
            tenant_id,
            approval_id,
            "committed",
            result=result,
            authority=authority,
            commit_fence=commit_fence,
        )

    def mark_failed(
        self,
        tenant_id: str,
        approval_id: str,
        error: str,
        *,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        return self._set_terminal(
            tenant_id,
            approval_id,
            "failed",
            error=error,
            authority=authority,
            commit_fence=commit_fence,
        )

    def _begin_decision(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None,
        *,
        decision: str,
        status: str,
        idempotency_key: str | None,
        request_hash: str | None,
        expected_version: str | None,
        ticket: str | None,
        include_content: bool = False,
        authority: object | None = None,
    ) -> dict | None:
        tenant_id = tenant_id or "default"
        now = _now()
        scope = self._scope_values(authority) if authority is not None else None
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            if scope is not None:
                if scope["tenant_id"] != tenant_id:
                    raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
                row = con.execute(
                    "select * from approval_requests where "
                    f"{self._scope_where()} and approval_id=?",
                    (*self._scope_params(scope), approval_id),
                ).fetchone()
            else:
                row = con.execute(
                    "select * from approval_requests where tenant_id=? and approval_id=? and installation_scope_id is null",
                    (tenant_id, approval_id),
                ).fetchone()
            if row is None:
                con.execute("ROLLBACK")
                return None

            if row["status"] != "pending":
                self._validate_operation_replay(con, row, idempotency_key, request_hash)
                con.execute("COMMIT")
                return self._decode(row, con)

            self._validate_decision_preconditions(
                row,
                decided_by=decided_by,
                reason=reason,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                expected_version=expected_version,
                ticket=ticket,
                decision=decision,
            )
            is_v2 = bool(row["workspace_id"])
            operation_id = str(uuid.uuid4())
            commit_fence = str(uuid.uuid4()) if is_v2 and decision == "approve" else None
            operation_name = str(row["operation"] or row["tool_name"])
            audit_intent = {
                "approval_id": approval_id,
                "decision": decision,
                "operation": operation_name,
                "project": row["project"],
                "resource_id": row["resource_id"],
                "resource_type": row["resource_type"],
                "schema_version": "p04.approval.audit_intent.v1",
                "tenant_id": tenant_id,
            }
            effect_contract = {
                "compensation": "manual_review",
                "content_ref": row["content_ref"],
                "irreversible": row["side_effect_class"] == "irreversible_external_write",
                "side_effect_class": row["side_effect_class"] or "external_write",
                "verification": "receipt_required",
            }
            try:
                con.execute(
                    """
                    insert into approval_operations(
                      operation_id,tenant_id,project,approval_id,operation,resource_type,resource_id,
                      expected_version,idempotency_key,request_hash,status,maker_user_id,checker_user_id,
                      reason,ticket,audit_intent_json,effect_contract_json,created_at,updated_at,
                      installation_scope_id,workspace_id,profile_key,agent_instance_id,
                      workspace_version,agent_instance_version,request_hash_version,
                      resolution_hash_version,idempotency_key_version,idempotency_scope_hash,
                      commit_fence,dispatch_claim_owner
                    ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        operation_id,
                        tenant_id,
                        row["project"],
                        approval_id,
                        operation_name,
                        row["resource_type"],
                        row["resource_id"],
                        expected_version,
                        idempotency_key,
                        request_hash,
                        "dispatching" if decision == "approve" else "succeeded",
                        row["maker_user_id"] or row["user_id"],
                        decided_by,
                        reason,
                        ticket,
                        _json_dumps(audit_intent),
                        _json_dumps(effect_contract),
                        now,
                        now,
                        row["installation_scope_id"],
                        row["workspace_id"],
                        row["profile_key"],
                        row["agent_instance_id"],
                        row["workspace_version"],
                        row["agent_instance_version"],
                        row["request_hash_version"],
                        APPROVAL_RESOLUTION_HASH_VERSION_V2 if is_v2 else None,
                        row["idempotency_key_version"],
                        row["idempotency_scope_hash"],
                        commit_fence if is_v2 else None,
                        decided_by if is_v2 else None,
                    ),
                )
            except sqlite3.IntegrityError:
                existing_op = con.execute(
                    """
                    select * from approval_operations
                    where tenant_id=? and project=? and approval_id=? and idempotency_key=?
                    """,
                    (tenant_id, row["project"], approval_id, idempotency_key),
                ).fetchone()
                if existing_op and existing_op["request_hash"] != request_hash:
                    raise ApprovalIdempotencyConflict()
                con.execute("COMMIT")
                return self._decode(row, con)

            con.execute(
                """
                update approval_requests
                set status=?, decided_by=?, checker_user_id=?, decision_reason=?, ticket=?,
                    decided_at=?, updated_at=?, operation_id=?, active_operation_id=?,
                    commit_fence=?, dispatch_state=?, dispatch_claim_owner=?,
                    resolution_hash_version=?
                where tenant_id=? and approval_id=? and status='pending'
                """,
                (
                    status,
                    decided_by,
                    decided_by,
                    reason,
                    ticket,
                    now,
                    now,
                    operation_id,
                    operation_id if is_v2 else None,
                    commit_fence if is_v2 else None,
                    ("dispatching" if decision == "approve" else "rejected") if is_v2 else None,
                    decided_by if is_v2 else None,
                    APPROVAL_RESOLUTION_HASH_VERSION_V2 if is_v2 else None,
                    tenant_id,
                    approval_id,
                ),
            )
            out = con.execute(
                "select * from approval_requests where tenant_id=? and approval_id=?",
                (tenant_id, approval_id),
            ).fetchone()
            con.execute("COMMIT")
            return self._decode(out, con, include_content=include_content)
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    @staticmethod
    def _validate_decision_preconditions(
        row: sqlite3.Row,
        *,
        decided_by: str,
        reason: str | None,
        idempotency_key: str | None,
        request_hash: str | None,
        expected_version: str | None,
        ticket: str | None,
        decision: str,
    ) -> None:
        if not idempotency_key:
            raise ApprovalPreconditionFailed(
                "approval_idempotency_key_required",
                "Approval resolve requires Idempotency-Key.",
            )
        if not request_hash:
            raise ApprovalPreconditionFailed("approval_request_hash_required", "Approval resolve hash is required.")
        if not reason or not reason.strip():
            raise ApprovalPreconditionFailed("approval_reason_required", "Approval resolve requires a reason.")
        if not ticket or not ticket.strip():
            raise ApprovalPreconditionFailed(
                "approval_ticket_required",
                "Approval resolve requires ticket or change_id.",
            )
        maker = row["maker_user_id"] or row["user_id"]
        if maker and maker == decided_by:
            raise ApprovalPreconditionFailed(
                "approval_sod_violation",
                "Approval maker and checker must be different.",
            )
        missing = [
            name
            for name in ("project", "resource_type", "resource_id", "operation", "classification", "content_ref", "args_digest", "draft_digest")
            if not row[name]
        ]
        if missing:
            raise ApprovalPreconditionFailed(
                "approval_legacy_quarantined",
                f"Approval is missing P04 metadata and remains read-only/quarantined: {', '.join(missing)}.",
                status_code=409,
            )
        current_version = str(row["resource_version"] or "")
        if not expected_version or str(expected_version) != current_version:
            raise ApprovalPreconditionFailed(
                "approval_version_mismatch",
                "Approval expected_version does not match current resource version.",
            )
        if row["workspace_id"]:
            expected_hash = approval_resolution_hash_v2(
                dict(row),
                decision=decision,
                reason=reason or "",
                ticket=ticket or "",
                expected_version=str(expected_version),
                idempotency_key=idempotency_key or "",
            )
            if request_hash != expected_hash:
                raise ApprovalPreconditionFailed(
                    "approval_request_hash_required",
                    "Approval resolve hash is invalid.",
                )

    @staticmethod
    def _validate_operation_replay(
        con: sqlite3.Connection,
        row: sqlite3.Row,
        idempotency_key: str | None,
        request_hash: str | None,
    ) -> None:
        if not idempotency_key:
            return
        op = con.execute(
            """
            select * from approval_operations
            where tenant_id=? and project=? and approval_id=? and idempotency_key=?
            """,
            (row["tenant_id"], row["project"], row["approval_id"], idempotency_key),
        ).fetchone()
        if op and request_hash and op["request_hash"] != request_hash:
            raise ApprovalIdempotencyConflict()

    def _set_terminal(
        self,
        tenant_id: str,
        approval_id: str,
        status: str,
        *,
        result: dict | None = None,
        error: str | None = None,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        now = _now()
        tenant_id = tenant_id or "default"
        scope = self._scope_values(authority) if authority is not None else None
        public_result = sanitize_payload(result or {}) if result is not None else None
        receipt = {
            "approval_id": approval_id,
            "completed_at": now,
            "public_result_recorded": public_result is not None,
            "schema_version": "p04.approval.receipt.v1",
            "status": status,
        }
        error_code = _safe_error_code(error)
        with self._conn() as c:
            if scope is not None:
                if scope["tenant_id"] != tenant_id:
                    raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
                row = c.execute(
                    "select * from approval_requests where "
                    f"{self._scope_where()} and approval_id=?",
                    (*self._scope_params(scope), approval_id),
                ).fetchone()
            else:
                row = c.execute(
                    "select * from approval_requests where tenant_id=? and approval_id=? and installation_scope_id is null",
                    (tenant_id, approval_id),
                ).fetchone()
            if row is None:
                return None
            if row["workspace_id"] and (
                not commit_fence or commit_fence != row["commit_fence"]
            ):
                return None
            next_dispatch_state = status if row["workspace_id"] else None
            c.execute(
                """
                update approval_requests
                set status=?, result_json=?, error=?, public_result_json=?, receipt_json=?,
                    result_digest=?, error_digest=?, updated_at=?, dispatch_state=?
                where tenant_id=? and approval_id=? and (commit_fence is ? or commit_fence=?)
                """,
                (
                    status,
                    _json_dumps({"digest": _digest(result), "raw_recorded": False}) if result is not None else None,
                    error_code,
                    _json_dumps(public_result) if public_result is not None else None,
                    _json_dumps(receipt),
                    _digest(result) if result is not None else None,
                    _digest(error) if error is not None else None,
                    now,
                    next_dispatch_state,
                    tenant_id,
                    approval_id,
                    commit_fence,
                    commit_fence,
                ),
            )
            if c.total_changes < 1:
                return None
            if row["operation_id"]:
                c.execute(
                    """
                    update approval_operations
                    set status=?, receipt_json=?, public_result_json=?, error_code=?, updated_at=?, completed_at=?
                    where operation_id=? and (commit_fence is ? or commit_fence=?)
                    """,
                    (
                        "succeeded" if status == "committed" else "failed",
                        _json_dumps(receipt),
                        _json_dumps(public_result) if public_result is not None else None,
                        error_code,
                        now,
                        now,
                        row["operation_id"],
                        commit_fence,
                        commit_fence,
                    ),
                )
            out = c.execute(
                "select * from approval_requests where tenant_id=? and approval_id=?",
                (tenant_id, approval_id),
            ).fetchone()
        return self._decode(out) if out else None

    def _load_content(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
        content_ref = row["content_ref"] if "content_ref" in row.keys() else None
        if not content_ref:
            return {}
        content_row = conn.execute(
            "select content_json from approval_content_refs where tenant_id=? and project=? and approval_id=? and content_ref=?",
            (row["tenant_id"], row["project"], row["approval_id"], content_ref),
        ).fetchone()
        if not content_row:
            return {}
        content = _json_loads(content_row["content_json"], {})
        return content if isinstance(content, dict) else {}

    def _decode(self, row: sqlite3.Row, conn: sqlite3.Connection | None = None, *, include_content: bool = False) -> dict:
        out = dict(row)
        for src, dest in (("args_json", "args"), ("draft_json", "draft"), ("result_json", "result")):
            value = out.get(src)
            default = None if src == "result_json" else {}
            out[dest] = _json_loads(value, default)
        out["public_result"] = _json_loads(out.get("public_result_json"), None)
        out["receipt"] = _json_loads(out.get("receipt_json"), None)
        out["legacy_quarantined"] = not all(
            out.get(name)
            for name in ("resource_type", "resource_id", "operation", "classification", "content_ref", "args_digest", "draft_digest")
        )
        if include_content and conn is not None:
            content = self._load_content(conn, row)
            if content:
                out["args"] = content.get("arguments") or {}
                out["draft"] = content.get("draft") or {}
                out["content_loaded"] = True
        return out
