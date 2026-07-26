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
from vango_harness.context import RunContext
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


_MIGRATIONS = [lambda c: c.executescript(DDL), _p04_migration]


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
        except Exception:
            conn.rollback()
            raise
    return max(current, len(_MIGRATIONS))


class ApprovalRepository:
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

    def create_or_get(
        self,
        ctx: RunContext,
        call: ToolCall,
        *,
        idempotency_key: str,
        draft: dict,
    ) -> dict:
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

    def get(self, tenant_id: str, approval_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute(
                "select * from approval_requests where tenant_id=? and approval_id=?",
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
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        try:
            limit = int(limit or 100)
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 500))
        sql = "select * from approval_requests where tenant_id=?"
        params: list[Any] = [tenant_id]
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

    def status_counts(self, tenant_id: str, *, project: str | None = None) -> dict[str, int]:
        tenant_id = tenant_id or "default"
        sql = "select status, count(*) from approval_requests where tenant_id=?"
        params: list[Any] = [tenant_id]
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
        )

    def mark_committed(self, tenant_id: str, approval_id: str, result: dict) -> dict | None:
        return self._set_terminal(tenant_id, approval_id, "committed", result=result)

    def mark_failed(self, tenant_id: str, approval_id: str, error: str) -> dict | None:
        return self._set_terminal(tenant_id, approval_id, "failed", error=error)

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
    ) -> dict | None:
        tenant_id = tenant_id or "default"
        now = _now()
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "select * from approval_requests where tenant_id=? and approval_id=?",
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
            )
            operation_id = str(uuid.uuid4())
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
                      reason,ticket,audit_intent_json,effect_contract_json,created_at,updated_at
                    ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
                    decided_at=?, updated_at=?, operation_id=?
                where tenant_id=? and approval_id=? and status='pending'
                """,
                (status, decided_by, decided_by, reason, ticket, now, now, operation_id, tenant_id, approval_id),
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
    ) -> dict | None:
        now = _now()
        tenant_id = tenant_id or "default"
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
            row = c.execute(
                "select * from approval_requests where tenant_id=? and approval_id=?",
                (tenant_id, approval_id),
            ).fetchone()
            if row is None:
                return None
            c.execute(
                """
                update approval_requests
                set status=?, result_json=?, error=?, public_result_json=?, receipt_json=?,
                    result_digest=?, error_digest=?, updated_at=?
                where tenant_id=? and approval_id=?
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
                    tenant_id,
                    approval_id,
                ),
            )
            if row["operation_id"]:
                c.execute(
                    """
                    update approval_operations
                    set status=?, receipt_json=?, public_result_json=?, error_code=?, updated_at=?, completed_at=?
                    where operation_id=?
                    """,
                    (
                        "succeeded" if status == "committed" else "failed",
                        _json_dumps(receipt),
                        _json_dumps(public_result) if public_result is not None else None,
                        error_code,
                        now,
                        now,
                        row["operation_id"],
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
