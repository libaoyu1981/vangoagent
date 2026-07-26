from __future__ import annotations

import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext
from vango_harness.skills.store import SkillStore
from vango_harness.skills.supply_chain import SkillSupplyChainStore


def _admin_ident() -> Identity:
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


def _patch_admin(monkeypatch, tmp_path: Path) -> str:
    async def _identity(request, fallback_user="demo-user"):
        return _admin_ident()

    db = str(tmp_path / "control.db")
    monkeypatch.setattr(main, "_identity", _identity)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    return db


def _ctx(run_id: str = "run-a") -> RunContext:
    return RunContext(
        run_id=run_id,
        request_id=f"req-{run_id}",
        trace_id=f"trace-{run_id}",
        thread_id=f"thread-{run_id}",
        tenant_id="tenant-a",
        identity=Identity(user_id="user-a"),
        project="biao",
    )


def _archive(tmp_path: Path, name: str) -> Path:
    path = tmp_path / f"{name}.skill"
    skill_md = "\n".join(
        [
            "---",
            "schema_version: 2",
            f"name: {name}",
            "description: Test skill",
            "version: 1.0.0",
            "project: biao",
            "risk_level: low",
            "security:",
            "  sandbox_profile: read_only",
            "  network_access: none",
            "  signature_status: valid",
            "---",
            "body",
        ]
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("SKILL.md", skill_md)
    return path


def test_admin_run_explorer_returns_summaries_without_payload(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    main._RUN_EVENTS.append(_ctx("run-a"), "run_started", {"secret": "sk-run-secret"})
    main._RUN_EVENTS.append(_ctx("run-a"), "final", {"content": "answer"})
    main._RUN_EVENTS.append(_ctx("run-b"), "approval_requested", {"approval_id": "a1"})

    response = TestClient(main.app).get("/v1/admin/runs", params={"project": "biao"})

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["payload_included"] is False
    assert body["summary"]["project"] == "biao"
    assert body["scope"]["project"] == "biao"
    assert body["scope"]["profile_scope"] == "not_applicable"
    assert {item["run_id"] for item in body["data"]} == {"run-a", "run-b"}
    assert "final" in {item["last_event_type"] for item in body["data"]}
    assert "sk-run-secret" not in json.dumps(body, ensure_ascii=False)


def test_admin_run_explorer_rejects_unknown_project_selector(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)

    response = TestClient(main.app).get("/v1/admin/runs", params={"project": "no-such-project"})

    assert response.status_code == 400
    assert response.json()["detail"] == "unknown_project"


def test_admin_doctor_status_is_sanitized_and_explains_findings(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)

    response = TestClient(main.app).get(
        "/v1/admin/doctor/status",
        params={"project": "biao", "profile_key": "biao"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["schema_version"] == "p1h-1.doctor.v1"
    assert data["project"] == "biao"
    assert data["profile_key"] == "biao"
    assert data["scope"]["project"] == "biao"
    assert data["scope"]["profile_key"] == "biao"
    assert "summary" in data
    assert "findings" in data
    rendered = json.dumps(data, ensure_ascii=False)
    assert "RAGFLOW_API_KEY" not in rendered
    assert "sk-" not in rendered


def test_skill_proposal_reject_records_audit_and_status(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    dest_root = tmp_path / "skills"
    monkeypatch.setattr(
        main,
        "_SKILL_SUPPLY_CHAIN",
        SkillSupplyChainStore(state_file=tmp_path / "skill-state.json", archive_dir=tmp_path / "archives"),
    )
    monkeypatch.setattr(main, "_SKILLS_DEST_ROOT", str(dest_root))
    monkeypatch.setattr(main, "_SKILLS", SkillStore([str(dest_root)]).discover())
    proposal = main._SKILL_SUPPLY_CHAIN.propose(
        _archive(tmp_path, "p1h-one-reject"),
        filename="p1h-one-reject.skill",
        actor="admin-a",
        reason="review",
    )

    response = TestClient(main.app).post(
        f"/v1/admin/skills/proposals/{proposal.proposal_id}/reject",
        json={"reason": "unsafe for prod"},
    )

    assert response.status_code == 200
    assert response.json()["proposal"]["status"] == "rejected"
    assert main._SKILL_SUPPLY_CHAIN.status()["rejected"] == 1
    events = main._RUN_EVENTS.list_by_thread("tenant-a", "http:admin:skill")
    assert "skill_proposal_rejected" in [item["event_type"] for item in events]
