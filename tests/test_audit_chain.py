"""审计哈希链：原子链式落库 / verify 检出篡改·中间删除·前缀截断 / 并发无分叉 / 迁移幂等。"""
import asyncio
import concurrent.futures
import json
import os
import sqlite3
import tempfile

import pytest

from app.persistence.audit_crypto import chain_hash
from app.persistence.sqlite_repo import DDL, SqliteRepository
from app.workspaces.state_scope import (
    WORKSPACE_STATE_INTEGRITY_ERROR,
    WorkspaceStateError,
    _trusted_workspace_state_authority,
)
from vango_harness.context import _trusted_workspace_run_binding
from vango_harness.context import Identity, RunContext, TenantContext
from vango_harness.messages import Message, Role
from vango_harness.middleware.audit import AuditMiddleware


def _repo(hmac_secret: str | None = None):
    p = os.path.join(tempfile.mkdtemp(), "audit.db")
    return SqliteRepository(p, hmac_secret=hmac_secret), p


def _fields(q: str) -> dict:
    return {"ts": "t", "run_id": "r", "thread_id": "th", "user": "u", "channel_user": "",
            "roles": ["x"], "project": "biao", "intent": None, "question": q,
            "answer_preview": "a", "tool_trace": []}


def _authority(*, workspace_id: str = "workspace-a"):
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-01",
        tenant_id="tenant-a",
        workspace_id=workspace_id,
        project_id="crm",
        profile_key="crm",
        agent_instance_id=f"agent-{workspace_id}",
    )
    return _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=7,
        agent_instance_version=11,
        agent_enabled=True,
    )


def _workspace_body(fields: dict, authority) -> str:
    body = {
        **fields,
        "scope_kind": "workspace",
        "installation_scope_id": authority.binding.installation_scope_id,
        "tenant_id": authority.binding.tenant_id,
        "workspace_id": authority.binding.workspace_id,
        "profile_key": authority.binding.profile_key,
        "agent_instance_id": authority.binding.agent_instance_id,
        "workspace_version": authority.workspace_version,
        "agent_instance_version": authority.agent_instance_version,
        "hash_version": "workspace-audit-v2",
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _append(repo, q: str) -> str:
    f = _fields(q)
    return repo.append_audit_chained(f, json.dumps(f, ensure_ascii=False, sort_keys=True))


def _seed(repo, n=3):
    for i in range(n):
        _append(repo, f"q{i}")


def test_verify_ok():
    repo, _ = _repo()
    _seed(repo, 3)
    res = repo.verify_chain()
    # A hash-only chain detects ordinary corruption but cannot prove a full
    # privileged rewrite; P01 must report that condition fail-closed.
    assert not res["ok"] and res["integrity_ok"]
    assert res["verification_status"] == "unverifiable"
    assert res["verified"] == 3 and res["legacy"] == 0


def test_detects_body_tamper():
    repo, p = _repo()
    _seed(repo, 3)
    c = sqlite3.connect(p)
    c.execute("update audit set body=? where id=2", (json.dumps({"hacked": 1}),))
    c.commit()
    c.close()
    res = repo.verify_chain()
    assert not res["ok"] and res["break_at"] == 2 and "篡改" in res["reason"]


def test_detects_middle_deletion():
    repo, p = _repo()
    _seed(repo, 3)
    c = sqlite3.connect(p)
    c.execute("delete from audit where id=2")
    c.commit()
    c.close()
    res = repo.verify_chain()
    assert not res["ok"] and "断裂" in res["reason"]


def test_detects_genesis_deletion():
    # 删链首行：旧逻辑(prev=None 跳过首条)会漏，新逻辑(创世 prev='')须检出
    repo, p = _repo()
    _seed(repo, 3)
    c = sqlite3.connect(p)
    c.execute("delete from audit where id=1")
    c.commit()
    c.close()
    res = repo.verify_chain()
    assert not res["ok"] and "断裂" in res["reason"]


def test_concurrent_append_no_fork():
    # 30 线程并发 append：BEGIN IMMEDIATE 串行化，不分叉，verify 仍通
    repo, _ = _repo()

    def one(i):
        return _append(repo, f"q{i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(one, range(30)))
    res = repo.verify_chain()
    assert not res["ok"] and res["integrity_ok"]
    assert res["verification_status"] == "unverifiable"
    assert res["verified"] == 30


def test_migration_idempotent_and_versioned():
    p = os.path.join(tempfile.mkdtemp(), "audit.db")
    SqliteRepository(p)
    SqliteRepository(p)  # 二次实例化不应重跑 0002 报 duplicate column
    c = sqlite3.connect(p)
    ver = c.execute("select max(version) from schema_meta").fetchone()[0]
    cols = [r[1] for r in c.execute("pragma table_info(audit)")]
    c.close()
    assert ver == 5 and {
        "body",
        "tenant_id",
        "signature",
        "chain_date",
        "signature_version",
        "scope_kind",
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
        "hash_version",
    } <= set(cols)


def test_migration_existing_body_col_no_crash():
    # 旧库：已有 body 列但无 schema_meta → 0002 必须幂等跳过、不崩
    p = os.path.join(tempfile.mkdtemp(), "audit.db")
    c = sqlite3.connect(p)
    c.executescript(DDL)
    c.execute("alter table audit add column body text")
    c.commit()
    c.close()
    SqliteRepository(p)  # 不应抛 duplicate column name: body
    c = sqlite3.connect(p)
    ver = c.execute("select max(version) from schema_meta").fetchone()[0]
    c.close()
    assert ver == 5


def test_audit_v5_expands_without_rehashing_existing_v1_chain():
    repo, p = _repo()
    original_hashes = [_append(repo, "q0"), _append(repo, "q1")]

    SqliteRepository(p)

    c = sqlite3.connect(p)
    hashes = [row[0] for row in c.execute("select hash from audit order by id")]
    scope_values = c.execute(
        "select scope_kind, workspace_id, hash_version from audit order by id"
    ).fetchall()
    c.close()
    assert hashes == original_hashes
    assert scope_values == [(None, None, None), (None, None, None)]
    res = repo.verify_chain()
    assert res["verified"] == 2
    assert res["workspace_v2"] == 0


def test_audit_workspace_v2_partial_scope_direct_sql_rejected():
    repo, p = _repo()
    c = sqlite3.connect(p)
    try:
        try:
            c.execute(
                "insert into audit(tenant_id,ts,run_id,thread_id,body,prev_hash,hash,scope_kind,"
                "installation_scope_id,workspace_id,hash_version) values(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "tenant-a",
                    "t",
                    "r",
                    "th",
                    "{}",
                    "",
                    "h",
                    "workspace",
                    "install-01",
                    "workspace-a",
                    "workspace-audit-v2",
                ),
            )
        except sqlite3.IntegrityError as exc:
            assert str(exc) == WORKSPACE_STATE_INTEGRITY_ERROR
        else:  # pragma: no cover - assertion clarity
            raise AssertionError("partial workspace audit row was accepted")
    finally:
        c.close()
    assert repo.verify_chain()["total"] == 0


def test_audit_workspace_append_rejects_body_scope_mismatch():
    repo, _ = _repo()
    authority = _authority()
    fields = _fields("q")
    mismatched = json.loads(_workspace_body(fields, authority))
    mismatched["workspace_id"] = "workspace-other"

    try:
        repo.append_audit_workspace(
            authority,
            fields,
            json.dumps(mismatched, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        )
    except WorkspaceStateError as exc:
        assert exc.code == WORKSPACE_STATE_INTEGRITY_ERROR
    else:  # pragma: no cover - assertion clarity
        raise AssertionError("mismatched workspace audit body was accepted")


def test_verify_chain_reports_workspace_v2_counts_and_keeps_hmac_legacy():
    repo, _ = _repo(hmac_secret="test-secret")
    _append(repo, "legacy")
    authority = _authority()
    fields = _fields("workspace")
    fields["tenant_id"] = "tenant-a"
    repo.append_audit_workspace(authority, fields, _workspace_body(fields, authority))

    res = repo.verify_chain()

    assert res["ok"]
    assert res["verified"] == 2
    assert res["legacy"] == 0
    assert res["workspace_v2"] == 1
    assert res["platform_v2"] == 0
    assert res["signature_verified"] == 2


class _AuditProbeRepo:
    def __init__(self) -> None:
        self.workspace_calls: list[tuple[object, dict, str]] = []
        self.legacy_calls: list[tuple[dict, str]] = []

    def append_audit_workspace(self, authority, fields: dict, body: str) -> str:
        self.workspace_calls.append((authority, fields, body))
        return "workspace-hash"

    def append_audit_chained(self, fields: dict, body: str) -> str:
        self.legacy_calls.append((fields, body))
        return "legacy-hash"


def _audit_ctx(authority=None) -> RunContext:
    binding = authority.binding if authority is not None else None
    state = {"current_message": "q"}
    if authority is not None:
        state["workspace_state_authority"] = authority
    return RunContext(
        run_id="run-audit",
        thread_id="thread-audit",
        tenant_id="tenant-a",
        tenant=TenantContext(tenant_id="tenant-a", source="authenticated"),
        identity=Identity(user_id="user-a"),
        project="crm",
        workspace_binding=binding,
        state=state,
    )


def test_audit_middleware_prefers_workspace_append_when_bound():
    repo = _AuditProbeRepo()
    authority = _authority()
    middleware = AuditMiddleware(repo)

    asyncio.run(
        middleware.after_agent(
            _audit_ctx(authority),
            [
                Message(role=Role.USER, content="q"),
                Message(role=Role.ASSISTANT, content="a"),
            ],
        )
    )

    assert len(repo.workspace_calls) == 1
    assert repo.legacy_calls == []
    called_authority, fields, body = repo.workspace_calls[0]
    decoded = json.loads(body)
    assert called_authority is authority
    assert fields["tenant_id"] == "tenant-a"
    assert decoded["scope_kind"] == "workspace"
    assert decoded["hash_version"] == "workspace-audit-v2"
    assert decoded["workspace_id"] == authority.binding.workspace_id


class _StrictAuditRepo:
    require_workspace_binding = True

    def append_audit_chained(self, _fields: dict, _body: str) -> str:
        raise AssertionError("strict workspace audit must not use legacy append")


def test_audit_middleware_strict_missing_binding_fails_closed():
    middleware = AuditMiddleware(_StrictAuditRepo())

    with pytest.raises(WorkspaceStateError) as caught:
        asyncio.run(
            middleware.after_agent(
                _audit_ctx(None),
                [Message(role=Role.USER, content="q")],
            )
        )

    assert caught.value.code == "WORKSPACE_BINDING_REQUIRED"


def test_hmac_signature_detects_full_chain_rewrite():
    repo, p = _repo(hmac_secret="test-secret")
    _seed(repo, 2)
    res = repo.verify_chain()
    assert res["ok"] and res["signature_enabled"] and res["signature_verified"] == 2

    c = sqlite3.connect(p)
    prev_hash = c.execute("select prev_hash from audit where id=2").fetchone()[0]
    new_body = json.dumps({"rewritten": True}, ensure_ascii=False, sort_keys=True)
    c.execute(
        "update audit set body=?, hash=? where id=2",
        (new_body, chain_hash(new_body, prev_hash or "")),
    )
    c.commit()
    c.close()

    res = repo.verify_chain()
    assert not res["ok"] and res["break_at"] == 2 and "HMAC" in res["reason"]


def test_list_authz_shadow_mismatches_flattens_audit_body():
    repo, _ = _repo()
    fields = _fields("q")
    fields["permissions"] = ["agent:yanchang:plan:read"]
    fields["authz_shadow_mismatches"] = [
        {
            "tool": "yc_record_plan",
            "legacy_allowed": True,
            "permission_allowed": False,
            "required_permissions": ["agent:yanchang:plan:write"],
            "user_permissions": ["agent:yanchang:plan:read"],
        }
    ]
    repo.append_audit_chained(fields, json.dumps(fields, ensure_ascii=False, sort_keys=True))

    rows = repo.list_authz_shadow_mismatches(project="biao")

    assert rows == [
        {
            "audit_id": 1,
            "tenant_id": "default",
            "ts": "t",
            "run_id": "r",
            "thread_id": "th",
            "user": "u",
            "project": "biao",
            "tool": "yc_record_plan",
            "legacy_allowed": True,
            "permission_allowed": False,
            "required_permissions": ["agent:yanchang:plan:write"],
            "user_permissions": ["agent:yanchang:plan:read"],
        }
    ]
    assert repo.list_authz_shadow_mismatches(project="other") == []


def test_list_authz_shadow_mismatches_filters_tenant():
    repo, _ = _repo()
    for tenant in ("tenant-a", "tenant-b"):
        fields = _fields(f"q-{tenant}")
        fields["tenant_id"] = tenant
        fields["authz_shadow_mismatches"] = [{"tool": "yc_plan_stats"}]
        repo.append_audit_chained(fields, json.dumps(fields, ensure_ascii=False, sort_keys=True))

    rows = repo.list_authz_shadow_mismatches(tenant_id="tenant-a")

    assert len(rows) == 1
    assert rows[0]["tenant_id"] == "tenant-a"
    assert rows[0]["tool"] == "yc_plan_stats"
