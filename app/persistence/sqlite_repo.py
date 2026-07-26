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


# 版本化迁移：列表追加即新版本，勿改既有项。每条须自身幂等。
_MIGRATIONS = [
    lambda c: c.executescript(DDL),  # 0001 初始 audit 表
    _mig_add_body,                   # 0002 存哈希预映像（幂等），供 verify_chain
    _mig_add_tenant,                 # 0003 tenant 维度
    _mig_add_hmac,                   # 0004 HMAC 签名与 tenant/day 分区预备字段
]


class SqliteRepository:
    def __init__(self, db_path: str, hmac_secret: str | None = None):
        self.db_path = db_path
        self.hmac_secret = hmac_secret or None
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            apply_migrations(c, _MIGRATIONS)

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
                "select id, tenant_id, chain_date, body, prev_hash, hash, signature, signature_version "
                "from audit order by id"
            ).fetchall()
        prev, verified, legacy = "", 0, 0  # 创世锚点 = 空串
        signature_verified, signature_legacy = 0, 0
        for rid, tenant_id, chain_date, body, prev_hash, h, signature, signature_version in rows:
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
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
            if chain_hash(body, ph) != h:
                return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "内容被篡改：hash 重算不匹配",
                        "verified": verified, "legacy": legacy, "total": len(rows),
                        "signature_enabled": bool(self.hmac_secret),
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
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
                                "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
                    signature_verified += 1
            prev = h
            verified += 1
        return finalize_audit_verification({
            "ok": True,
            "verified": verified,
            "legacy": legacy,
            "total": len(rows),
            "signature_enabled": bool(self.hmac_secret),
            "signature_verified": signature_verified,
            "signature_legacy": signature_legacy,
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
