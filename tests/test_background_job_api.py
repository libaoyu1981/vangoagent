from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from vango_harness.context import Identity, RunContext


@pytest.fixture
def client():
    return TestClient(main.app)


def _tenant_id() -> str:
    return str(main.CFG.get("yudao", {}).get("tenant_id") or "default")


def _identity(user_id: str = "user-a", *, roles: list[str] | None = None) -> Identity:
    return Identity(
        user_id=user_id,
        channel_user_id=user_id,
        roles=roles or ["analyst"],
        permissions=["agent:baixingle:skill:run"],
    )


def _patch_identity(monkeypatch, ident: Identity) -> None:
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _repo(monkeypatch, tmp_path) -> RunEventRepository:
    repo = RunEventRepository(str(tmp_path / "run-events.db"))
    monkeypatch.setattr(main, "_RUN_EVENTS", repo)
    return repo


def _ctx(user_id: str = "user-a", *, run_id: str = "run-bg-api") -> RunContext:
    ctx = RunContext(
        run_id=run_id,
        thread_id="thread-bg-api",
        tenant_id=_tenant_id(),
        identity=_identity(user_id),
        project="baixingle",
    )
    ctx.state["agent_profile"] = "baixingle"
    return ctx


def _seed_running_job(repo: RunEventRepository, *, job_id: str = "job-api-1", user_id: str = "user-a") -> str:
    ctx = _ctx(user_id=user_id)
    repo.append(ctx, "background_job_started", {
        "job_id": job_id,
        "status": "running",
        "skill": "yb-medical-policy",
        "entrypoint": "refresh",
    })
    repo.append(ctx, "background_job_output", {
        "job_id": job_id,
        "status": "running",
        "stream": "stdout",
        "text": "refresh started",
    })
    repo.append(ctx, "background_job_heartbeat", {
        "job_id": job_id,
        "status": "running",
        "elapsed_s": 1.2,
    })
    return job_id


def _insert_job_event(
    repo: RunEventRepository,
    ctx: RunContext,
    seq: int,
    event_type: str,
    payload: dict,
    created_at: str,
) -> None:
    repo.insert_event({
        "event_id": str(uuid.uuid4()),
        "tenant_id": ctx.tenant_id,
        "run_id": ctx.run_id,
        "seq": seq,
        "trace_id": ctx.trace_id,
        "request_id": ctx.request_id,
        "thread_id": ctx.thread_id,
        "user_id": ctx.identity.user_id,
        "project": ctx.project,
        "agent_profile": ctx.state.get("agent_profile"),
        "event_type": event_type,
        "payload": payload,
        "created_at": created_at,
    })


def _seed_stale_orphan_job(repo: RunEventRepository, *, job_id: str = "job-orphan-1") -> str:
    ctx = _ctx("user-a", run_id="run-bg-orphan")
    old = (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds")
    _insert_job_event(repo, ctx, 1, "background_job_started", {
        "job_id": job_id,
        "status": "running",
        "skill": "yb-medical-policy",
        "entrypoint": "refresh",
    }, old)
    _insert_job_event(repo, ctx, 2, "background_job_process_started", {
        "job_id": job_id,
        "status": "running",
        "pid": 987654,
        "skill": "yb-medical-policy",
        "entrypoint": "refresh",
    }, old)
    _insert_job_event(repo, ctx, 3, "background_job_heartbeat", {
        "job_id": job_id,
        "status": "running",
        "pid": 987654,
        "elapsed_s": 600,
        "skill": "yb-medical-policy",
        "entrypoint": "refresh",
    }, old)
    return job_id


def test_background_jobs_list_and_detail_return_owner_events(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    job_id = _seed_running_job(repo)
    _patch_identity(monkeypatch, _identity("user-a"))

    list_resp = client.get("/v1/background-jobs", params={"project": "baixingle"})
    assert list_resp.status_code == 200
    items = list_resp.json()["data"]
    assert [item["job_id"] for item in items] == [job_id]
    assert "events" not in items[0]
    assert items[0]["status"] == "running"
    assert items[0]["skill"] == "yb-medical-policy"
    assert items[0]["entrypoint"] == "refresh"

    detail_resp = client.get(f"/v1/background-jobs/{job_id}", params={"project": "baixingle"})
    assert detail_resp.status_code == 200
    detail = detail_resp.json()["data"]
    assert detail["job_id"] == job_id
    assert detail["event_count"] == 3
    assert [row["event_type"] for row in detail["events"]] == [
        "background_job_started",
        "background_job_output",
        "background_job_heartbeat",
    ]
    assert detail["events"][1]["payload"]["text"] == "refresh started"


def test_background_jobs_auto_marks_stale_orphan_interrupted(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    job_id = _seed_stale_orphan_job(repo)
    _patch_identity(monkeypatch, _identity("user-a"))
    monkeypatch.setattr(main, "_pid_is_alive", lambda pid: False)

    list_resp = client.get("/v1/background-jobs", params={"project": "baixingle"})
    assert list_resp.status_code == 200
    item = list_resp.json()["data"][0]
    assert item["job_id"] == job_id
    assert item["status"] == "interrupted"
    assert item["last_event_type"] == "background_job_failed"
    assert item["last_payload"]["retryable"] is True
    assert item["last_payload"]["reason"] == "orphaned_after_backend_restart_no_live_process"

    detail_resp = client.get(f"/v1/background-jobs/{job_id}", params={"project": "baixingle"})
    assert detail_resp.status_code == 200
    detail = detail_resp.json()["data"]
    assert detail["status"] == "interrupted"
    assert [row["event_type"] for row in detail["events"]][-1] == "background_job_failed"

    # A second read must not append duplicate terminal events.
    second = client.get(f"/v1/background-jobs/{job_id}", params={"project": "baixingle"})
    assert second.status_code == 200
    failed_events = [
        row for row in second.json()["data"]["events"]
        if row["event_type"] == "background_job_failed"
    ]
    assert len(failed_events) == 1


def test_background_job_detail_forbids_other_users(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    job_id = _seed_running_job(repo, user_id="user-a")
    _patch_identity(monkeypatch, _identity("user-b"))

    list_resp = client.get("/v1/background-jobs", params={"project": "baixingle"})
    assert list_resp.status_code == 200
    assert list_resp.json()["data"] == []

    detail_resp = client.get(f"/v1/background-jobs/{job_id}", params={"project": "baixingle"})
    assert detail_resp.status_code == 403


def test_background_job_admin_can_read_other_user(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    job_id = _seed_running_job(repo, user_id="user-a")
    _patch_identity(monkeypatch, _identity("admin-a", roles=["admin"]))

    resp = client.get(f"/v1/background-jobs/{job_id}", params={"project": "baixingle"})
    assert resp.status_code == 200
    assert resp.json()["data"]["user_id"] == "user-a"


def test_background_job_cancel_api_uses_live_manager(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    job_id = _seed_running_job(repo)
    _patch_identity(monkeypatch, _identity("user-a"))

    class _LiveJob:
        def __init__(self):
            self.job_id = job_id
            self.status = "running"

        def public(self):
            return {
                "job_id": self.job_id,
                "status": self.status,
                "tenant_id": _tenant_id(),
                "user_id": "user-a",
                "project": "baixingle",
                "agent_profile": "baixingle",
                "pid": 1234,
                "returncode": None,
            }

    class _FakeManager:
        def __init__(self):
            self.live = _LiveJob()

        def get(self, target_job_id):
            return self.live if target_job_id == job_id else None

        def list_live(self):
            return [self.live]

        async def cancel(self, target_job_id, *, reason=""):
            assert target_job_id == job_id
            assert reason == "requested_by:user-a"
            self.live.status = "cancelled"
            ctx = _ctx("user-a", run_id="run-bg-api")
            repo.append(ctx, "background_job_cancel_requested", {
                "job_id": job_id,
                "status": "cancel_requested",
                "reason": reason,
            })
            repo.append(ctx, "background_job_cancelled", {
                "job_id": job_id,
                "status": "cancelled",
                "returncode": -15,
            })
            return {"ok": True, "job": self.live.public()}

    monkeypatch.setattr(main, "BACKGROUND_JOBS", _FakeManager())

    resp = client.post(f"/v1/background-jobs/{job_id}/cancel")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["status"] == "cancelled"
    assert data["last_event_type"] == "background_job_cancelled"
