"""审计哈希链：原子链式落库 / verify 检出篡改·中间删除·前缀截断 / 并发无分叉 / 迁移幂等。"""
import concurrent.futures
import json
import os
import sqlite3
import tempfile

from app.persistence.audit_crypto import chain_hash
from app.persistence.sqlite_repo import DDL, SqliteRepository


def _repo(hmac_secret: str | None = None):
    p = os.path.join(tempfile.mkdtemp(), "audit.db")
    return SqliteRepository(p, hmac_secret=hmac_secret), p


def _fields(q: str) -> dict:
    return {"ts": "t", "run_id": "r", "thread_id": "th", "user": "u", "channel_user": "",
            "roles": ["x"], "project": "biao", "intent": None, "question": q,
            "answer_preview": "a", "tool_trace": []}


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
    assert ver == 4 and {"body", "tenant_id", "signature", "chain_date", "signature_version"} <= set(cols)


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
    assert ver == 4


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
