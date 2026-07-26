import json
import sqlite3

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.observability.evidence import build_observability_summary, build_run_evidence
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext, TenantContext


def _ident(user_id: str = "admin-a", roles=("admin",), tenant_id: str = "tenant-a") -> Identity:
    return Identity(
        user_id=user_id,
        channel_user_id=user_id,
        roles=list(roles),
        permissions=["*"] if "admin" in roles or "super_admin" in roles else [],
        attrs={"tenant_id": tenant_id, "tenant_source": "test"},
    )


def _patch_identity(monkeypatch, ident: Identity):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _ctx(run_id: str = "run-1", thread_id: str = "cid-1", tenant_id: str = "tenant-a") -> RunContext:
    return RunContext(
        run_id=run_id,
        trace_id=f"trace-{run_id}",
        request_id=f"req-{run_id}",
        thread_id=thread_id,
        tenant_id=tenant_id,
        tenant=TenantContext(tenant_id=tenant_id, source="test"),
        identity=Identity(user_id="admin-a", attrs={"tenant_id": tenant_id}),
        project="biao",
    )


def _seed_events(repo: RunEventRepository, ctx: RunContext) -> None:
    repo.append(ctx, "run_started", {"project": "biao", "message": "What is the secret tenant answer?"})
    repo.append(ctx, "model_request", {"model": "glm-test", "prompt": "full prompt sk-live-secret"})
    repo.append(
        ctx,
        "tool_call_requested",
        {"tool_name": "notice_search", "arguments": {"api_key": "sk-live-secret", "query": "private query"}},
    )
    repo.append(
        ctx,
        "rag_retrieval_completed",
        {
            "provider": "ragflow",
            "knowledge_id": "ragflow_enterprise_kb",
            "query_hash": "qh-1",
            "candidate_count": 3,
            "post_filter_allowed": 1,
            "post_filter_denied": 2,
            "acl_leak_count": 0,
            "source_ids": ["notice-1"],
            "metrics": {"latency_ms": 12, "raw_token": "sk-live-secret"},
        },
    )
    repo.append(
        ctx,
        "rag_citations_validated",
        {
            "query_hash": "qh-1",
            "citation_count": 1,
            "acl_leak_count": 0,
            "citations": [
                {
                    "source_id": "notice-1",
                    "title": "Tenant answer VA-P1-GO-GRAY-LOCAL",
                    "url": "https://example.invalid/private",
                    "score": 0.97,
                    "metadata": {
                        "knowledge_id": "ragflow_enterprise_kb",
                        "document_id": "doc-1",
                        "chunk_id": "chunk-1",
                    },
                }
            ],
        },
    )
    repo.append(ctx, "budget_consumed", {"counter": "rag_calls", "amount": 1, "remaining": 9})
    repo.append(ctx, "approval_requested", {"tool_name": "notice_write", "preview": {"secret": "sk-live-secret"}})
    repo.append(ctx, "final", {"content": "Full answer with VA-P1-GO-GRAY-LOCAL", "answer_hash": "ah-1"})


def test_evidence_export_sanitizes_payload_and_rag_package(tmp_path):
    repo = RunEventRepository(str(tmp_path / "events.db"))
    _seed_events(repo, _ctx())

    evidence = build_run_evidence(repo.list_by_run("tenant-a", "run-1"))
    rendered = json.dumps(evidence, ensure_ascii=False, sort_keys=True)

    assert evidence["schema_version"] == "p1-4.evidence.v1"
    assert evidence["summary"]["rag_metrics"]["retrieval_count"] == 1
    assert evidence["summary"]["tool_metrics"]["requested"] == 1
    assert evidence["summary"]["approval_metrics"]["requested"] == 1
    assert evidence["rag_evidence_package"]["retrievals"][0]["content_included"] is False
    assert evidence["rag_evidence_package"]["citations"][0]["content_included"] is False
    assert "full prompt sk-live-secret" not in rendered
    assert "Full answer with VA-P1-GO-GRAY-LOCAL" not in rendered
    assert "private query" not in rendered
    assert "sk-live-secret" not in rendered


def test_admin_run_evidence_export_is_audit_anchored_and_redacted(monkeypatch, tmp_path):
    db = str(tmp_path / "control.db")
    events = RunEventRepository(db)
    audit = SqliteRepository(db)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    monkeypatch.setattr(main, "_REPO", audit)
    _patch_identity(monkeypatch, _ident())
    _seed_events(events, _ctx())

    resp = TestClient(main.app).get("/v1/runs/run-1/evidence")

    assert resp.status_code == 200
    evidence = resp.json()["data"]
    assert evidence["audit_anchor"]["verifiable"] is True
    assert evidence["audit_anchor"]["audit_hash"]
    assert evidence["audit_anchor"]["evidence_hash"] == evidence["evidence_hash"]

    conn = sqlite3.connect(db)
    audit_body = conn.execute("select body from audit order by id desc limit 1").fetchone()[0]
    conn.close()
    audit_json = json.loads(audit_body)
    audit_payload = json.dumps(audit_json, ensure_ascii=False, sort_keys=True)
    assert audit_json["intent"] == "run_evidence_exported"
    assert audit_json["tool_trace"][0]["evidence_hash"] == evidence["evidence_hash"]
    assert "sk-live-secret" not in audit_payload
    assert "Full answer with VA-P1-GO-GRAY-LOCAL" not in audit_payload

    export_events = events.list_by_thread("tenant-a", "cid-1")
    assert any(row["event_type"] == "run_evidence_exported" for row in export_events)


def test_conversation_evidence_export_enforces_owner_and_uses_anchor(monkeypatch, tmp_path):
    db = str(tmp_path / "control.db")
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    events = RunEventRepository(db)
    monkeypatch.setattr(main, "_SESSIONS", sessions)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    _patch_identity(monkeypatch, _ident(user_id="admin-a"))

    sessions.create_conversation("admin-a", "hello", "biao", "cid-1", tenant_id="tenant-a")
    sessions.create_conversation("other", "hello", "biao", "cid-2", tenant_id="tenant-a")
    _seed_events(events, _ctx(thread_id="cid-1"))
    events.append(_ctx(run_id="run-2", thread_id="cid-2"), "final", {"content": "other tenant scoped content"})

    client = TestClient(main.app)
    ok = client.get("/v1/conversations/cid-1/evidence")
    denied = client.get("/v1/conversations/cid-2/evidence")

    assert ok.status_code == 200
    assert ok.json()["data"]["audit_anchor"]["audit_intent"] == "run_evidence_exported"
    assert denied.status_code == 403


def test_observability_summary_is_tenant_and_project_scoped(monkeypatch, tmp_path):
    db = str(tmp_path / "events.db")
    events = RunEventRepository(db)
    monkeypatch.setattr(main, "_RUN_EVENTS", events)
    _patch_identity(monkeypatch, _ident(tenant_id="tenant-a"))
    _seed_events(events, _ctx(tenant_id="tenant-a"))
    events.append(_ctx(run_id="run-other", tenant_id="tenant-b"), "budget_blocked", {"counter": "tool_calls"})

    direct_summary = build_observability_summary(events.list_recent("tenant-a", project="biao"))
    resp = TestClient(main.app).get("/v1/admin/observability/summary", params={"project": "biao"})

    assert direct_summary["window"]["event_count"] == 8
    assert direct_summary["budget_metrics"]["blocked_count"] == 0
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["tenant_id"] == "tenant-a"
    assert data["summary"]["window"]["event_count"] == 8
    assert data["summary"]["budget_metrics"]["blocked_count"] == 0
    assert data["summary"]["rag_metrics"]["post_filter_denied"] == 2
