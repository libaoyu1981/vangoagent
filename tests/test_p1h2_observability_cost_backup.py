from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.observability.trace_context import context_from_headers, parse_traceparent
from app.observability.usage_ledger import UsageLedger
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext


def _admin_ident() -> Identity:
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


def _patch_admin(monkeypatch, tmp_path: Path) -> None:
    async def _identity(request, fallback_user="demo-user"):
        return _admin_ident()

    audit_db = tmp_path / "audit.db"
    usage_db = tmp_path / "usage.db"
    cfg = dict(main.CFG)
    cfg["security"] = {**dict(cfg.get("security") or {}), "audit_db": str(audit_db)}
    cfg["sessions"] = {**dict(cfg.get("sessions") or {}), "db": str(tmp_path / "sessions.db")}
    cfg["memory"] = {**dict(cfg.get("memory") or {}), "db": str(tmp_path / "memory.db")}
    cfg["config_migration"] = {**dict(cfg.get("config_migration") or {}), "db": str(tmp_path / "config.db")}
    cfg["observability"] = {
        **dict(cfg.get("observability") or {}),
        "usage_ledger_db": str(usage_db),
        "model_prices": {"glm-5.2": {"input_per_1k": 0.001, "output_per_1k": 0.002}},
    }
    cfg["persistence"] = {**dict(cfg.get("persistence") or {}), "pg_dsn": ""}
    monkeypatch.setattr(main, "CFG", cfg)
    monkeypatch.setattr(main, "_identity", _identity)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(str(audit_db)))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(str(audit_db)))
    monkeypatch.setattr(main, "_USAGE_LEDGER", UsageLedger.from_config(cfg))


def _ctx(run_id: str = "run-a") -> RunContext:
    return RunContext(
        run_id=run_id,
        request_id=f"req-{run_id}",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        thread_id=f"thread-{run_id}",
        tenant_id="tenant-a",
        identity=Identity(user_id="user-a"),
        project="biao",
    )


def test_traceparent_contract_accepts_w3c_and_rejects_invalid():
    parsed = parse_traceparent("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")
    assert parsed is not None
    assert parsed.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert parsed.traceparent.endswith("-00f067aa0ba902b7-01")
    assert parse_traceparent("00-00000000000000000000000000000000-00f067aa0ba902b7-01") is None
    generated = context_from_headers(None, "legacy-trace")
    assert len(generated.trace_id) == 32
    assert len(generated.span_id) == 16


def test_admin_usage_ledger_persists_usage_and_redacts_payload(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    model_event = main._RUN_EVENTS.append(
        _ctx("run-cost"),
        "model_call_finished",
        {
            "model": "glm-5.2",
            "usage": {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500},
            "secret": "sk-should-not-appear",
        },
    )
    tool_event = main._RUN_EVENTS.append(_ctx("run-cost"), "tool_finished", {"tool_name": "safe_tool"})
    main._USAGE_LEDGER.record_event(model_event)
    main._USAGE_LEDGER.record_event(tool_event)
    rows_before_read = main._USAGE_LEDGER.count()

    response = TestClient(main.app).get("/v1/admin/usage", params={"project": "biao"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["schema_version"] == "p1h-2.usage-ledger.v1"
    assert data["payload_included"] is False
    assert data["secret_included"] is False
    assert data["summary"]["total_tokens"] == 1500
    assert data["summary"]["model_call_count"] >= 1
    assert data["summary"]["tool_call_count"] >= 1
    assert data["read_model"]["write_on_read"] is False
    assert main._USAGE_LEDGER.count() == rows_before_read
    assert "sk-should-not-appear" not in json.dumps(data, ensure_ascii=False)


def test_metrics_are_sanitized_and_low_cardinality(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    main._RUN_EVENTS.append(_ctx("run-metrics"), "budget_blocked", {"secret": "sk-secret"})
    main._RUN_EVENTS.append(_ctx("run-metrics"), "rag_retrieval_completed", {"provider": "ragflow", "knowledge_id": "kb"})

    response = TestClient(main.app).get("/metrics", params={"project": "biao"})

    assert response.status_code == 200
    text = response.text
    assert "vango_run_events_total" in text
    assert "budget_blocked" in text
    assert "rag_retrieval_completed" in text
    assert "run-metrics" not in text
    assert "user-a" not in text
    assert "sk-secret" not in text


def test_retention_checkpoint_and_backup_status_are_redacted_and_writes_fail_closed(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    main._RUN_EVENTS.append(_ctx("run-retention"), "run_started", {"ok": True})

    client = TestClient(main.app)
    checkpoint = client.post("/v1/admin/retention/checkpoint", params={"project": "biao"})
    assert checkpoint.status_code == 501
    checkpoint_body = checkpoint.json()
    assert checkpoint_body["detail"] == "unsupported_stage0_action"
    assert checkpoint_body["disposition"] == "fail_closed"
    assert checkpoint_body["action_code"] == "retention.checkpoint.create"

    backup_status = client.get("/v1/admin/backup/status")
    assert backup_status.status_code == 200
    backup_status_data = backup_status.json()["data"]
    assert backup_status_data["integrity"]["ok"] is True
    assert backup_status_data["path_included"] is False
    assert str(tmp_path) not in json.dumps(backup_status_data, ensure_ascii=False)

    backup = client.post("/v1/admin/backup/run", json={"reason": "test evidence"})
    assert backup.status_code == 501
    backup_body = backup.json()
    assert backup_body["detail"] == "unsupported_stage0_action"
    assert backup_body["disposition"] == "fail_closed"
    assert backup_body["action_code"] == "backup.run"

    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:backup")
    assert "backup_evidence_created" not in [item["event_type"] for item in events]
