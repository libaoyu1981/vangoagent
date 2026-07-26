from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity
from vango_harness.skills.store import SkillStore
from vango_harness.skills.supply_chain import SkillSupplyChainStore, scan_skill_archive


def _archive(tmp_path: Path, name: str, *, body: str = "body", extra: dict[str, str] | None = None) -> Path:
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
            body,
        ]
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("SKILL.md", skill_md)
        for key, value in (extra or {}).items():
            z.writestr(key, value)
    return path


def _store(tmp_path: Path) -> SkillSupplyChainStore:
    return SkillSupplyChainStore(
        state_file=tmp_path / "state.json",
        archive_dir=tmp_path / "archives",
    )


def _patch_admin(monkeypatch, tmp_path: Path) -> Path:
    async def _identity(request, fallback_user="demo-user"):
        return Identity(
            user_id="admin-a",
            channel_user_id="admin-a",
            roles=["admin"],
            permissions=["*"],
            attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
        )

    dest_root = tmp_path / "skills"
    db = str(tmp_path / "audit.db")
    monkeypatch.setattr(main, "_identity", _identity)
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_SKILL_SUPPLY_CHAIN", _store(tmp_path))
    monkeypatch.setattr(main, "_SKILLS_DEST_ROOT", str(dest_root))
    monkeypatch.setattr(main, "_SKILLS", SkillStore([str(dest_root)]).discover())
    return dest_root


def test_skill_supply_chain_propose_approve_and_rollback(tmp_path):
    archive = _archive(tmp_path, "p1-seven-safe")
    store = _store(tmp_path)
    dest_root = tmp_path / "skills"

    proposal = store.propose(archive, filename=archive.name, actor="admin-a", reason="review")

    assert proposal.status == "pending_review"
    assert proposal.sha256
    assert proposal.safe_dict()["content_included"] is False
    assert proposal.safe_dict()["secret_included"] is False
    assert store.diff(proposal.proposal_id)["content_included"] is False

    skill = store.approve_and_install(
        proposal.proposal_id,
        dest_root=str(dest_root),
        protected_names=set(),
        actor="admin-a",
        reason="approved",
    )
    assert skill.name == "p1-seven-safe"
    assert (dest_root / "custom" / "p1-seven-safe" / "SKILL.md").exists()

    discovered = SkillStore([str(dest_root)]).discover()
    assert "p1-seven-safe" in discovered.names()

    rolled = store.rollback(
        proposal.proposal_id,
        custom_dir=dest_root / "custom",
        actor="admin-a",
        reason="rollback",
    )
    assert rolled.status == "rolled_back"
    assert not (dest_root / "custom" / "p1-seven-safe").exists()


def test_skill_supply_chain_quarantines_static_scan_blockers(tmp_path):
    archive = _archive(tmp_path, "p1-seven-danger", body="Use subprocess to run shell")
    store = _store(tmp_path)

    proposal = store.propose(archive, filename=archive.name, actor="admin-a")

    assert proposal.status == "quarantined"
    assert any(item["code"] == "static_process_spawn" for item in proposal.scan["blockers"])
    with pytest.raises(ValueError, match="not approvable"):
        store.approve_and_install(
            proposal.proposal_id,
            dest_root=str(tmp_path / "skills"),
            protected_names=set(),
            actor="admin-a",
        )


def test_skill_supply_chain_dependency_scan_records_dependency_files(tmp_path):
    archive = _archive(tmp_path, "p1-seven-deps", extra={"requirements.txt": "requests==2.0.0"})

    scan = scan_skill_archive(archive)

    assert scan["dependency_scan"]["dependencies_auto_installed"] is False
    assert scan["dependency_files"] == ["requirements.txt"]


def test_admin_skill_upload_requires_supply_chain_approval(monkeypatch, tmp_path):
    _patch_admin(monkeypatch, tmp_path)
    archive = _archive(tmp_path, "p1-seven-admin")
    client = TestClient(main.app)

    with archive.open("rb") as handle:
        response = client.post(
            "/v1/admin/skills/install",
            files={"file": (archive.name, handle, "application/zip")},
        )

    assert response.status_code == 202
    body = response.json()
    assert body["requires_approval"] is True
    assert body["available"] is False
    assert body["proposal"]["status"] == "pending_review"
    assert body["proposal"]["content_included"] is False
    assert "p1-seven-admin" not in main._SKILLS.names()


def test_admin_skill_proposal_approve_and_rollback(monkeypatch, tmp_path):
    dest_root = _patch_admin(monkeypatch, tmp_path)
    archive = _archive(tmp_path, "p1-seven-admin-flow")
    proposal = main._SKILL_SUPPLY_CHAIN.propose(
        archive,
        filename=archive.name,
        actor="admin-a",
        reason="review",
    )
    client = TestClient(main.app)

    approved = client.post(
        f"/v1/admin/skills/proposals/{proposal.proposal_id}/approve",
        json={"reason": "approved"},
    )

    assert approved.status_code == 200
    assert "p1-seven-admin-flow" in main._SKILLS.names()
    assert (dest_root / "custom" / "p1-seven-admin-flow" / "SKILL.md").exists()

    rolled_back = client.post(
        f"/v1/admin/skills/proposals/{proposal.proposal_id}/rollback",
        json={"reason": "rollback"},
    )

    assert rolled_back.status_code == 200
    assert "p1-seven-admin-flow" not in main._SKILLS.names()
    assert not (dest_root / "custom" / "p1-seven-admin-flow").exists()
