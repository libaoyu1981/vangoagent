"""SqliteRepository —— dev 审计落库（append-only + 哈希链 + 可验证）。

实现 harness 的 Repository 协议。信创期换达梦/金仓只改这一处实现，调用方不动。
用 stdlib sqlite3（同步，本地文件足够快）；async 方法内做同步写。

哈希链：全局单链（prev = 全表最后一条 hash），存规范化预映像 body 以便 verify_chain
逐条重算 sha256(body+prev_hash) 比对 + 校验 prev_hash 接续，可对外出"链完整"证明（等保/H3）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.workspaces.state_scope import (
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WORKSPACE_STATE_SCHEMA_NOT_EXPANDED,
    WorkspaceStateError,
    require_workspace_state_authority,
    workspace_state_error,
)

from .audit_crypto import HMAC_VERSION, chain_date_from_ts, chain_hash, finalize_audit_verification, sign_audit_record, verify_audit_signature
from .migrations import apply_migrations

DDL = """
create table if not exists audit (
  id integer primary key autoincrement,
  tenant_id text not null default 'default',
  ts text, run_id text, thread_id text,
  user text, channel_user text, roles text, project text,
  intent text, question text, answer_preview text,
  tool_trace text, prev_hash text, hash text
);
create index if not exists idx_audit_thread on audit(thread_id);
create index if not exists idx_audit_tenant_thread on audit(tenant_id, thread_id);
"""

def _mig_add_body(c):
    # 0002：幂等加 body 列（旧库可能已有 body 列但无 schema_meta，直接 alter 会 duplicate column 崩）
    cols = [r[1] for r in c.execute("pragma table_info(audit)")]
    if "body" not in cols:
        c.execute("alter table audit add column body text")


def _mig_add_tenant(c):
    cols = [r[1] for r in c.execute("pragma table_info(audit)")]
    if "tenant_id" not in cols:
        c.execute("alter table audit add column tenant_id text not null default 'default'")
    c.execute("create index if not exists idx_audit_tenant_thread on audit(tenant_id, thread_id)")


def _mig_add_hmac(c):
    cols = [r[1] for r in c.execute("pragma table_info(audit)")]
    if "chain_date" not in cols:
        c.execute("alter table audit add column chain_date text")
    if "signature" not in cols:
        c.execute("alter table audit add column signature text")
    if "signature_version" not in cols:
        c.execute("alter table audit add column signature_version text")
    c.execute(
        "update audit set chain_date=substr(ts, 1, 10) "
        "where chain_date is null and ts is not null and length(ts) >= 10"
    )
    c.execute("create index if not exists idx_audit_tenant_chain_date on audit(tenant_id, chain_date, id)")


_AUDIT_V5_COLUMNS = {
    "scope_kind": "text",
    "installation_scope_id": "text",
    "workspace_id": "text",
    "profile_key": "text",
    "agent_instance_id": "text",
    "workspace_version": "integer",
    "agent_instance_version": "integer",
    "hash_version": "text",
}
_AUDIT_WORKSPACE_HASH_VERSION = "workspace-audit-v2"
_AUDIT_PLATFORM_HASH_VERSION = "workspace-audit-platform-v2"
_AUDIT_V2_FIELDS = tuple(_AUDIT_V5_COLUMNS)
_AUDIT_TRIGGER_NAMES = (
    "trg_audit_ws_scope_shape_insert",
    "trg_audit_ws_scope_shape_update",
)
_AUDIT_INDEX_NAMES = (
    "idx_audit_workspace_thread",
    "idx_audit_workspace_run",
)


def _audit_columns(c: sqlite3.Connection) -> set[str]:
    return {str(row[1]) for row in c.execute("pragma table_info(audit)")}


def _audit_catalog_sql(c: sqlite3.Connection, name: str) -> str | None:
    row = c.execute("select sql from sqlite_master where name=?", (name,)).fetchone()
    return str(row[0]) if row and row[0] is not None else None


def _audit_scope_shape_expression(prefix: str) -> str:
    all_null = " and ".join(f"{prefix}.{field} is null" for field in _AUDIT_V2_FIELDS)
    workspace_present = " and ".join(
        f"{prefix}.{field} is not null"
        for field in (
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "hash_version",
        )
    )
    versions = (
        f"typeof({prefix}.workspace_version)='integer' and "
        f"{prefix}.workspace_version between 1 and 9223372036854775807 and "
        f"typeof({prefix}.agent_instance_version)='integer' and "
        f"{prefix}.agent_instance_version between 1 and 9223372036854775807"
    )
    workspace = (
        f"{prefix}.scope_kind='workspace' and {workspace_present} and "
        f"{prefix}.hash_version='{_AUDIT_WORKSPACE_HASH_VERSION}' and {versions}"
    )
    platform = (
        f"{prefix}.scope_kind='platform' and "
        f"{prefix}.workspace_id is null and {prefix}.profile_key is null and "
        f"{prefix}.agent_instance_id is null and "
        f"{prefix}.workspace_version is null and {prefix}.agent_instance_version is null and "
        f"{prefix}.hash_version='{_AUDIT_PLATFORM_HASH_VERSION}'"
    )
    return f"(({all_null}) or ({workspace}) or ({platform}))"


def _validate_audit_v5_catalog(c: sqlite3.Connection) -> None:
    if not set(_AUDIT_V5_COLUMNS).issubset(_audit_columns(c)):
        raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    for name in _AUDIT_INDEX_NAMES:
        sql = _audit_catalog_sql(c, name)
        if sql is None or "audit" not in sql:
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)
    for name in _AUDIT_TRIGGER_NAMES:
        sql = _audit_catalog_sql(c, name)
        if (
            sql is None
            or WORKSPACE_STATE_INTEGRITY_ERROR not in sql
            or "scope_kind" not in sql
            or _AUDIT_WORKSPACE_HASH_VERSION not in sql
        ):
            raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED)


def _mig_add_workspace_scope(c: sqlite3.Connection) -> None:
    columns = _audit_columns(c)
    for name, ddl in _AUDIT_V5_COLUMNS.items():
        if name not in columns:
            c.execute(f"alter table audit add column {name} {ddl}")
    c.execute(
        "create index if not exists idx_audit_workspace_thread on audit("
        "installation_scope_id,tenant_id,workspace_id,thread_id,id)"
    )
    c.execute(
        "create index if not exists idx_audit_workspace_run on audit("
        "installation_scope_id,tenant_id,workspace_id,run_id,id)"
    )
    c.execute(
        "create trigger if not exists trg_audit_ws_scope_shape_insert "
        "before insert on audit begin "
        f"select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}') "
        f"where not {_audit_scope_shape_expression('new')}; end"
    )
    c.execute(
        "create trigger if not exists trg_audit_ws_scope_shape_update "
        "before update on audit begin "
        f"select raise(abort,'{WORKSPACE_STATE_INTEGRITY_ERROR}') "
        f"where not {_audit_scope_shape_expression('new')}; end"
    )
    _validate_audit_v5_catalog(c)


# 版本化迁移：列表追加即新版本，勿改既有项。每条须自身幂等。
_MIGRATIONS = [
    lambda c: c.executescript(DDL),  # 0001 初始 audit 表
    _mig_add_body,                   # 0002 存哈希预映像（幂等），供 verify_chain
    _mig_add_tenant,                 # 0003 tenant 维度
    _mig_add_hmac,                   # 0004 HMAC 签名与 tenant/day 分区预备字段
    _mig_add_workspace_scope,        # 0005 Workspace scope columns/triggers
]


class SqliteRepository:
    def __init__(self, db_path: str, hmac_secret: str | None = None):
        self.db_path = db_path
        self.hmac_secret = hmac_secret or None
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            try:
                apply_migrations(c, _MIGRATIONS)
                _validate_audit_v5_catalog(c)
            except WorkspaceStateError:
                raise
            except sqlite3.Error as exc:
                raise workspace_state_error(WORKSPACE_STATE_SCHEMA_NOT_EXPANDED) from exc

    def _conn(self):
        # WAL + busy_timeout：并发审计写入下排队而非报锁
        con = sqlite3.connect(self.db_path, timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    async def append_audit(self, record: dict) -> None:
        tenant_id = record.get("tenant_id", "default") or "default"
        chain_date = record.get("chain_date") or chain_date_from_ts(record.get("ts"))
        signature_version = record.get("signature_version")
        signature = record.get("signature")
        if self.hmac_secret and record.get("body") is not None and record.get("hash"):
            signature_version = signature_version or HMAC_VERSION
            signature = signature or sign_audit_record(
                self.hmac_secret,
                tenant_id=tenant_id,
                chain_date=chain_date,
                body=record.get("body") or "",
                prev_hash=record.get("prev_hash") or "",
                hash_value=record.get("hash") or "",
                signature_version=signature_version,
            )
        with self._conn() as c:
            c.execute(
                "insert into audit(tenant_id,ts,run_id,thread_id,user,channel_user,roles,project,intent,"
                "question,answer_preview,tool_trace,body,prev_hash,hash,chain_date,signature,signature_version) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    record.get("ts"), record.get("run_id"), record.get("thread_id"),
                    record.get("user"), record.get("channel_user"),
                    json.dumps(record.get("roles", []), ensure_ascii=False),
                    record.get("project"), record.get("intent"),
                    record.get("question"), record.get("answer_preview"),
                    json.dumps(record.get("tool_trace", []), ensure_ascii=False),
                    record.get("body"), record.get("prev_hash"), record.get("hash"),
                    chain_date, signature, signature_version,
                ),
            )

    def append_audit_chained(self, fields: dict, body: str) -> str:
        """原子链式落库（推荐路径，经 to_thread 调）：单事务内 读全局 prev→算 hash(body+prev)→insert。
        BEGIN IMMEDIATE 取写锁，并发 append 串行化，杜绝"读 prev 与 insert 间交错"导致的链分叉。"""
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)  # 手动事务
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("select hash from audit order by id desc limit 1").fetchone()
            prev = row[0] if row else ""
            tenant_id = fields.get("tenant_id", "default") or "default"
            chain_date = fields.get("chain_date") or chain_date_from_ts(fields.get("ts"))
            h = chain_hash(body, prev)
            signature_version = HMAC_VERSION if self.hmac_secret else None
            signature = sign_audit_record(
                self.hmac_secret,
                tenant_id=tenant_id,
                chain_date=chain_date,
                body=body,
                prev_hash=prev,
                hash_value=h,
                signature_version=signature_version or HMAC_VERSION,
            )
            con.execute(
                "insert into audit(tenant_id,ts,run_id,thread_id,user,channel_user,roles,project,intent,"
                "question,answer_preview,tool_trace,body,prev_hash,hash,chain_date,signature,signature_version) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    fields.get("ts"), fields.get("run_id"), fields.get("thread_id"),
                    fields.get("user"), fields.get("channel_user"),
                    json.dumps(fields.get("roles", []), ensure_ascii=False),
                    fields.get("project"), fields.get("intent"),
                    fields.get("question"), fields.get("answer_preview"),
                    json.dumps(fields.get("tool_trace", []), ensure_ascii=False),
                    body, prev, h,
                    chain_date, signature, signature_version,
                ),
            )
            con.execute("COMMIT")
            return h
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def _sign_or_none(
        self,
        *,
        tenant_id: str,
        chain_date: str,
        body: str,
        prev_hash: str,
        hash_value: str,
    ) -> tuple[str | None, str | None]:
        signature_version = HMAC_VERSION if self.hmac_secret else None
        signature = sign_audit_record(
            self.hmac_secret,
            tenant_id=tenant_id,
            chain_date=chain_date,
            body=body,
            prev_hash=prev_hash,
            hash_value=hash_value,
            signature_version=signature_version or HMAC_VERSION,
        )
        return signature, signature_version

    @staticmethod
    def _canonical_body_object(body: str) -> dict:
        try:
            decoded = json.loads(body)
        except (TypeError, json.JSONDecodeError) as exc:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR) from exc
        if type(decoded) is not dict:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        canonical = json.dumps(
            decoded,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if body != canonical:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        return decoded

    @staticmethod
    def _require_body_scope(body: str, expected: dict[str, object]) -> None:
        decoded = SqliteRepository._canonical_body_object(body)
        for key, value in expected.items():
            if decoded.get(key) != value:
                raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)

    def append_audit_workspace(self, authority, fields: dict, body: str) -> str:
        snapshot = require_workspace_state_authority(authority)
        tenant_id = snapshot.tenant_id
        expected = {
            "scope_kind": "workspace",
            "installation_scope_id": snapshot.installation_scope_id,
            "tenant_id": tenant_id,
            "workspace_id": snapshot.workspace_id,
            "profile_key": snapshot.profile_key,
            "agent_instance_id": snapshot.agent_instance_id,
            "workspace_version": snapshot.workspace_version,
            "agent_instance_version": snapshot.agent_instance_version,
            "hash_version": _AUDIT_WORKSPACE_HASH_VERSION,
        }
        self._require_body_scope(body, expected)
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("select hash from audit order by id desc limit 1").fetchone()
            prev = row[0] if row else ""
            chain_date = fields.get("chain_date") or chain_date_from_ts(fields.get("ts"))
            h = chain_hash(body, prev)
            signature, signature_version = self._sign_or_none(
                tenant_id=tenant_id,
                chain_date=chain_date,
                body=body,
                prev_hash=prev,
                hash_value=h,
            )
            con.execute(
                "insert into audit(tenant_id,ts,run_id,thread_id,user,channel_user,roles,project,intent,"
                "question,answer_preview,tool_trace,body,prev_hash,hash,chain_date,signature,signature_version,"
                "scope_kind,installation_scope_id,workspace_id,profile_key,agent_instance_id,"
                "workspace_version,agent_instance_version,hash_version) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    fields.get("ts"),
                    fields.get("run_id"),
                    fields.get("thread_id"),
                    fields.get("user"),
                    fields.get("channel_user"),
                    json.dumps(fields.get("roles", []), ensure_ascii=False),
                    fields.get("project"),
                    fields.get("intent"),
                    fields.get("question"),
                    fields.get("answer_preview"),
                    json.dumps(fields.get("tool_trace", []), ensure_ascii=False),
                    body,
                    prev,
                    h,
                    chain_date,
                    signature,
                    signature_version,
                    "workspace",
                    snapshot.installation_scope_id,
                    snapshot.workspace_id,
                    snapshot.profile_key,
                    snapshot.agent_instance_id,
                    snapshot.workspace_version,
                    snapshot.agent_instance_version,
                    _AUDIT_WORKSPACE_HASH_VERSION,
                ),
            )
            con.execute("COMMIT")
            return h
        except WorkspaceStateError:
            con.execute("ROLLBACK")
            raise
        except sqlite3.IntegrityError as exc:
            con.execute("ROLLBACK")
            if WORKSPACE_STATE_INTEGRITY_ERROR in str(exc):
                raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR) from exc
            raise
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def append_audit_platform(self, fields: dict, body: str) -> str:
        self._require_body_scope(
            body,
            {
                "scope_kind": "platform",
                "hash_version": _AUDIT_PLATFORM_HASH_VERSION,
            },
        )
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("select hash from audit order by id desc limit 1").fetchone()
            prev = row[0] if row else ""
            tenant_id = fields.get("tenant_id", "default") or "default"
            chain_date = fields.get("chain_date") or chain_date_from_ts(fields.get("ts"))
            h = chain_hash(body, prev)
            signature, signature_version = self._sign_or_none(
                tenant_id=tenant_id,
                chain_date=chain_date,
                body=body,
                prev_hash=prev,
                hash_value=h,
            )
            con.execute(
                "insert into audit(tenant_id,ts,run_id,thread_id,user,channel_user,roles,project,intent,"
                "question,answer_preview,tool_trace,body,prev_hash,hash,chain_date,signature,signature_version,"
                "scope_kind,hash_version) "
                "values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    fields.get("ts"),
                    fields.get("run_id"),
                    fields.get("thread_id"),
                    fields.get("user"),
                    fields.get("channel_user"),
                    json.dumps(fields.get("roles", []), ensure_ascii=False),
                    fields.get("project"),
                    fields.get("intent"),
                    fields.get("question"),
                    fields.get("answer_preview"),
                    json.dumps(fields.get("tool_trace", []), ensure_ascii=False),
                    body,
                    prev,
                    h,
                    chain_date,
                    signature,
                    signature_version,
                    "platform",
                    _AUDIT_PLATFORM_HASH_VERSION,
                ),
            )
            con.execute("COMMIT")
            return h
        except WorkspaceStateError:
            con.execute("ROLLBACK")
            raise
        except sqlite3.IntegrityError as exc:
            con.execute("ROLLBACK")
            if WORKSPACE_STATE_INTEGRITY_ERROR in str(exc):
                raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR) from exc
            raise
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    async def last_audit_hash(self, thread_id: str | None = None) -> str:
        """全局单链：thread_id 缺省取全表最后一条 hash（不可分叉链）。传 thread_id 则按线程取。"""
        with self._conn() as c:
            if thread_id is None:
                row = c.execute("select hash from audit order by id desc limit 1").fetchone()
            else:
                row = c.execute(
                    "select hash from audit where thread_id=? order by id desc limit 1", (thread_id,)
                ).fetchone()
        return row[0] if row else ""

    def verify_chain(self) -> dict:
        """逐条重算 + 校验链接续。返回 {ok, verified, legacy, total, break_at?, reason?}。同步，端点经 to_thread 调。

        prev 从空串("创世")起：检出"删首行/前缀截断"（首条 bodied 行 prev_hash 必须接续）。
        legacy(无 body)行不验内容但推进 prev，使 legacy→新链衔接处仍被校验。
        """
        with self._conn() as c:
            rows = c.execute(
                "select id, tenant_id, chain_date, body, prev_hash, hash, signature, signature_version, scope_kind "
                "from audit order by id"
            ).fetchall()
        prev, verified, legacy = "", 0, 0  # 创世锚点 = 空串
        signature_verified, signature_legacy = 0, 0
        workspace_v2, platform_v2 = 0, 0
        for rid, tenant_id, chain_date, body, prev_hash, h, signature, signature_version, scope_kind in rows:
            ph = prev_hash or ""
            if body is None:  # 迁移前旧记录无预映像：不验内容，但推进 prev 以校验后续接续
                legacy += 1
                if self.hmac_secret:
                    signature_legacy += 1
                prev = h
                continue
            if ph != prev:  # 接续校验（创世起点为空串 → 能抓"删首行/截断前缀"）
                return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "链断裂：prev_hash 不接续（疑删首行/截断）",
                        "verified": verified, "legacy": legacy, "total": len(rows),
                        "signature_enabled": bool(self.hmac_secret),
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy,
                        "workspace_v2": workspace_v2, "platform_v2": platform_v2}, self.hmac_secret)
            if chain_hash(body, ph) != h:
                return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "内容被篡改：hash 重算不匹配",
                        "verified": verified, "legacy": legacy, "total": len(rows),
                        "signature_enabled": bool(self.hmac_secret),
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy,
                        "workspace_v2": workspace_v2, "platform_v2": platform_v2}, self.hmac_secret)
            if self.hmac_secret:
                if not signature:
                    signature_legacy += 1
                else:
                    chain_day = chain_date or chain_date_from_ts(None)
                    ok = verify_audit_signature(
                        self.hmac_secret,
                        tenant_id=tenant_id or "default",
                        chain_date=chain_day,
                        body=body,
                        prev_hash=ph,
                        hash_value=h,
                        signature=signature,
                        signature_version=signature_version,
                    )
                    if not ok:
                        return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "签名被篡改：HMAC 校验不匹配",
                                "verified": verified, "legacy": legacy, "total": len(rows),
                                "signature_enabled": True,
                                "signature_verified": signature_verified, "signature_legacy": signature_legacy,
                                "workspace_v2": workspace_v2, "platform_v2": platform_v2}, self.hmac_secret)
                    signature_verified += 1
            prev = h
            verified += 1
            if scope_kind == "workspace":
                workspace_v2 += 1
            elif scope_kind == "platform":
                platform_v2 += 1
        return finalize_audit_verification({
            "ok": True,
            "verified": verified,
            "legacy": legacy,
            "total": len(rows),
            "signature_enabled": bool(self.hmac_secret),
            "signature_verified": signature_verified,
            "signature_legacy": signature_legacy,
            "workspace_v2": workspace_v2,
            "platform_v2": platform_v2,
        }, self.hmac_secret)

    def list_authz_shadow_mismatches(
        self,
        limit: int = 100,
        user: str | None = None,
        project: str | None = None,
        tenant_id: str | None = None,
    ) -> list[dict]:
        """Return flattened authz shadow-mode diffs recorded in audit bodies."""
        try:
            limit = int(limit or 100)
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 500))

        sql = "select id, tenant_id, ts, user, project, body from audit where body is not null"
        params: list = []
        if tenant_id:
            sql += " and tenant_id=?"
            params.append(tenant_id)
        sql += " order by id desc limit ?"
        params.append(limit * 20)

        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()

        out: list[dict] = []
        for audit_id, row_tenant, ts, row_user, row_project, body in rows:
            if user and row_user != user:
                continue
            if project and row_project != project:
                continue
            try:
                fields = json.loads(body)
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(fields, dict):
                continue
            mismatches = fields.get("authz_shadow_mismatches") or []
            if not isinstance(mismatches, list):
                continue
            for mismatch in mismatches:
                if not isinstance(mismatch, dict):
                    continue
                out.append(
                    {
                        "audit_id": audit_id,
                        "tenant_id": row_tenant,
                        "ts": ts,
                        "run_id": fields.get("run_id"),
                        "thread_id": fields.get("thread_id"),
                        "user": row_user,
                        "project": row_project,
                        "tool": mismatch.get("tool"),
                        "legacy_allowed": mismatch.get("legacy_allowed"),
                        "permission_allowed": mismatch.get("permission_allowed"),
                        "required_permissions": mismatch.get("required_permissions"),
                        "user_permissions": mismatch.get("user_permissions", fields.get("permissions", [])),
                    }
                )
                if len(out) >= limit:
                    return out
        return out
