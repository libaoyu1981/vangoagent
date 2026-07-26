import json
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext, TenantContext


def _ident(user_id: str = "user-a", *, roles=("analyst",), tenant_id: str = "tenant-a") -> Identity:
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


def _ctx(
    user_id: str = "user-a",
    *,
    run_id: str = "run-p05",
    thread_id: str = "thread-p05",
    tenant_id: str = "tenant-a",
    project: str = "biao",
) -> RunContext:
    return RunContext(
        run_id=run_id,
        request_id=f"req-{run_id}",
        trace_id=f"trace-{run_id}",
        thread_id=thread_id,
        tenant_id=tenant_id,
        tenant=TenantContext(tenant_id=tenant_id, source="test"),
        identity=_ident(user_id, tenant_id=tenant_id),
        project=project,
    )


class InstrumentedRunEventRepository(RunEventRepository):
    def __init__(self, db_path: str):
        super().__init__(db_path)
        self.calls: list[str] = []

    def describe_run(self, *args, **kwargs):
        self.calls.append("describe_run")
        return super().describe_run(*args, **kwargs)

    def list_run_window(self, *args, **kwargs):
        self.calls.append("list_run_window")
        return super().list_run_window(*args, **kwargs)

    def list_by_run(self, *args, **kwargs):
        self.calls.append("list_by_run")
        return super().list_by_run(*args, **kwargs)


def _install(monkeypatch, tmp_path: Path) -> InstrumentedRunEventRepository:
    db = str(tmp_path / "p05.db")
    repo = InstrumentedRunEventRepository(db)
    monkeypatch.setattr(main, "_RUN_EVENTS", repo)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    return repo


def test_run_events_forbidden_before_payload_window_read(monkeypatch, tmp_path):
    repo = _install(monkeypatch, tmp_path)
    repo.append(_ctx("user-a"), "run_started", {"content": "secret text"})
    _patch_identity(monkeypatch, _ident("user-b"))

    resp = TestClient(main.app).get("/v1/runs/run-p05/events")

    assert resp.status_code == 403
    assert repo.calls == ["describe_run"]
    assert "secret text" not in resp.text


def test_run_events_use_hard_limit_stable_order_and_redaction(monkeypatch, tmp_path):
    repo = _install(monkeypatch, tmp_path)
    ctx = _ctx("user-a")
    repo.append(ctx, "run_started", {"message": "张三 13800138000"})
    repo.append(ctx, "tool_call_requested", {"arguments": {"api_key": "sk-p05-secret", "path": "C:/secret/file.txt"}})
    repo.append(ctx, "final", {"content": "alice@example.com 北京市海淀区"})
    _patch_identity(monkeypatch, _ident("user-a"))

    resp = TestClient(main.app).get("/v1/runs/run-p05/events", params={"limit": 2})

    assert resp.status_code == 200
    body = resp.json()
    assert body["window"]["window_limit"] == 2
    assert body["window"]["window_order"] == "seq_asc"
    assert body["window"]["returned"] == 2
    assert body["window"]["truncated"] is True
    assert [row["seq"] for row in body["data"]] == [1, 2]
    rendered = json.dumps(body, ensure_ascii=False)
    assert "张三" not in rendered
    assert "13800138000" not in rendered
    assert "sk-p05-secret" not in rendered
    assert "C:/secret/file.txt" not in rendered
    assert "alice@example.com" not in rendered
    assert repo.calls == ["describe_run", "list_run_window"]


def test_run_mixed_owner_returns_integrity_error_and_quarantine_without_payload(monkeypatch, tmp_path):
    repo = _install(monkeypatch, tmp_path)
    repo.append(_ctx("user-a"), "run_started", {"content": "owner a private"})
    repo.append(_ctx("user-b"), "final", {"content": "owner b private"})
    _patch_identity(monkeypatch, _ident("admin-a", roles=("admin",)))

    resp = TestClient(main.app).get("/v1/runs/run-p05/events")

    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("application/problem+json")
    body = resp.json()
    assert body["code"] == "INTEGRITY_ERROR"
    rendered = json.dumps(body, ensure_ascii=False)
    assert "owner a private" not in rendered
    assert "owner b private" not in rendered
    assert repo.calls == ["describe_run"]
    quarantine_events = repo.list_by_thread("tenant-a", "http:run-access:run-p05")
    assert any(row["event_type"] == "run_access_integrity_error" for row in quarantine_events)


def test_artifact_forbidden_before_payload_window_read(monkeypatch, tmp_path):
    repo = _install(monkeypatch, tmp_path)
    skill_dir = tmp_path / "skills" / "custom" / "demo-skill" / "exports"
    skill_dir.mkdir(parents=True)
    (skill_dir / "report.txt").write_text("artifact body", encoding="utf-8")
    monkeypatch.setattr(main, "_SKILLS_ROOTS", [str(tmp_path / "skills")])
    repo.append(
        _ctx("user-a"),
        "tool_finished",
        {
            "meta": {
                "skill": "demo-skill",
                "artifacts": [{"skill": "demo-skill", "path": "exports/report.txt"}],
            }
        },
    )
    _patch_identity(monkeypatch, _ident("user-b"))

    resp = TestClient(main.app).get(
        "/v1/skill-artifacts/download",
        params={"run_id": "run-p05", "skill": "demo-skill", "path": "exports/report.txt"},
    )

    assert resp.status_code == 403
    assert repo.calls == ["describe_run"]
    assert "artifact body" not in resp.text


def test_run_events_unsupported_repository_returns_typed_501(monkeypatch):
    class UnsupportedRunRepo:
        pass

    monkeypatch.setattr(main, "_RUN_EVENTS", UnsupportedRunRepo())
    _patch_identity(monkeypatch, _ident("user-a"))

    resp = TestClient(main.app).get("/v1/runs/run-p05/events")

    assert resp.status_code == 501
    assert resp.json()["disposition"] == "unsupported"
