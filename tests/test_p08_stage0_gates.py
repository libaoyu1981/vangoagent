from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
import scripts.audit_p08_stage0_gates as p08
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity


def _admin_ident() -> Identity:
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test", "data_scope": "ALL"},
    )


def _patch_admin(monkeypatch, tmp_path: Path) -> None:
    async def _identity(request, fallback_user="demo-user"):
        return _admin_ident()

    cfg = dict(main.CFG)
    cfg["security"] = {**dict(cfg.get("security") or {}), "audit_db": str(tmp_path / "audit.db")}
    cfg["sessions"] = {**dict(cfg.get("sessions") or {}), "db": str(tmp_path / "sessions.db")}
    cfg["memory"] = {**dict(cfg.get("memory") or {}), "db": str(tmp_path / "memory.db")}
    cfg["config_migration"] = {**dict(cfg.get("config_migration") or {}), "db": str(tmp_path / "config.db")}
    cfg["observability"] = {
        **dict(cfg.get("observability") or {}),
        "usage_ledger_db": str(tmp_path / "usage.db"),
    }
    cfg["control_plane"] = {**dict(cfg.get("control_plane") or {}), "stage0_actions": {}}
    cfg["cpv2"] = {**dict(cfg.get("cpv2") or {}), "p08": {}}
    monkeypatch.setattr(main, "CFG", cfg)
    monkeypatch.setattr(main, "_identity", _identity)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(str(tmp_path / "audit.db")))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(str(tmp_path / "audit.db")))


def test_p08_static_gate_has_disposition_for_every_action():
    report = p08.audit_repo()

    assert report["summary"]["ok"] is True
    assert report["summary"]["route_count"] == 141
    assert report["summary"]["action_count"] == 151
    assert report["summary"]["pilot_ready"] == "conditional_owner_review_required"
    assert report["summary"]["enterprise_ready"] == "blocked"
    assert report["summary"]["p17"] == "pilot_ready_planning_only_not_enterprise"
    assert any(check["id"] == "P08-THREAT-OWNER-SIGNOFF-PENDING" for check in report["warnings"])
    assert not any(check["id"] == "P08-P03-E2E-RED" for check in report["warnings"])
    assert len(report["action_dispositions"]) == 151
    assert not [item for item in report["action_dispositions"] if not item["disposition"]]
    closed = {
        item["code"]: item
        for item in report["action_dispositions"]
        if item["disposition"] == "fail_closed_backend"
    }
    for code in p08.P08_BACKEND_CLOSED_ACTIONS:
        assert code in closed


def test_p08_remaining_infrastructure_writes_fail_closed_and_status_redacts_paths(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    client = TestClient(main.app)

    closed_requests = [
        ("post", "/v1/admin/config/runtime/reload", None, "config.runtime.reload"),
        ("post", "/v1/admin/runtime/drain", {"enabled": True, "reason": "freeze"}, "runtime.drain"),
        (
            "post",
            "/v1/admin/config/migration/propose",
            {"domain": "rag_knowledge", "payload": {}, "reason": "test"},
            "config.migration.propose",
        ),
        (
            "post",
            "/v1/admin/config/migration/approve",
            {"domain": "rag_knowledge", "version": 1, "reason": "test"},
            "config.migration.approve",
        ),
        (
            "post",
            "/v1/admin/config/migration/apply",
            {"domain": "rag_knowledge", "version": 1, "reason": "test"},
            "config.migration.apply",
        ),
        (
            "post",
            "/v1/admin/config/migration/rollback",
            {"domain": "rag_knowledge", "reason": "test"},
            "config.migration.rollback",
        ),
        ("post", "/v1/admin/retention/checkpoint", None, "retention.checkpoint.create"),
        ("post", "/v1/admin/backup/run", {"reason": "test"}, "backup.run"),
        ("post", "/v1/admin/mcp/runtime/refresh", None, "mcp.runtime.refresh"),
        (
            "post",
            "/v1/admin/mcp/servers/beta_http/runtime-kill-switch",
            {"enabled": True, "reason": "test"},
            "mcp.runtime.kill_switch",
        ),
    ]
    for method, path, body, action_code in closed_requests:
        response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        assert response.status_code == 501, path
        payload = response.json()
        assert payload["detail"] == "unsupported_stage0_action"
        assert payload["disposition"] == "fail_closed"
        assert payload["action_code"] == action_code
        assert payload["content_included"] is False
        assert payload["path_included"] is False

    backup_status = client.get("/v1/admin/backup/status")
    assert backup_status.status_code == 200
    backup_payload = backup_status.json()["data"]
    assert backup_payload["path_included"] is False
    assert backup_payload["run_supported"] is False
    assert str(tmp_path) not in json.dumps(backup_payload, ensure_ascii=False)

    retention_status = client.get("/v1/admin/retention/checkpoint")
    assert retention_status.status_code == 200
    assert retention_status.json()["data"]["latest_checkpoint"] is None
