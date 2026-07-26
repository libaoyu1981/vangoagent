from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.persistence.run_event_repo import RunEventRepository
from vango_harness.context import Identity, RunContext
from vango_harness.tools.artifacts import RESULT_JSON_MARKER, collect_output_artifacts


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


def _repo(monkeypatch, tmp_path: Path) -> RunEventRepository:
    repo = RunEventRepository(str(tmp_path / "run-events.db"))
    monkeypatch.setattr(main, "_RUN_EVENTS", repo)
    return repo


def _ctx(user_id: str = "user-a", *, run_id: str = "run-artifact") -> RunContext:
    ctx = RunContext(
        run_id=run_id,
        thread_id="thread-artifact",
        tenant_id=_tenant_id(),
        identity=_identity(user_id),
        project="baixingle",
    )
    ctx.state["agent_profile"] = "baixingle"
    return ctx


def test_collect_output_artifacts_from_result_json_and_recent_outputs(tmp_path):
    base = tmp_path / "skill"
    out = base / "导出结果"
    cancelled = out / "_cancelled"
    out.mkdir(parents=True)
    cancelled.mkdir()
    (out / "report.xlsx").write_bytes(b"xlsx")
    (out / "detail.csv").write_bytes(b"csv")
    (out / "scan.pdf").write_bytes(b"pdf")
    (cancelled / "old.partial.csv").write_bytes(b"partial")
    payload = {
        "report_sample": ["导出结果/report.xlsx"],
        "csv_files": ["导出结果/detail.csv", "导出结果/_cancelled/old.partial.csv"],
    }
    stdout = f"{RESULT_JSON_MARKER} {json.dumps(payload, ensure_ascii=False)}"

    artifacts = collect_output_artifacts(
        base_dir=base,
        cwd=base,
        stdout=stdout,
        since_ts=time.time() - 5,
        run_id="run-1",
        skill="demo-skill",
    )
    paths = {item["path"] for item in artifacts}

    assert "导出结果/report.xlsx" in paths
    assert "导出结果/detail.csv" in paths
    assert "导出结果/scan.pdf" in paths
    assert "导出结果/_cancelled/old.partial.csv" not in paths
    assert all(item["download_url"].startswith("/v1/skill-artifacts/download?") for item in artifacts)


def test_download_skill_artifact_requires_declared_run_artifact(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    skill_dir = tmp_path / "skills" / "custom" / "demo-skill"
    output = skill_dir / "导出结果"
    output.mkdir(parents=True)
    target = output / "report.xlsx"
    target.write_bytes(b"artifact-bytes")
    monkeypatch.setattr(main, "_SKILLS_ROOTS", [str(tmp_path / "skills")])
    _patch_identity(monkeypatch, _identity("user-a"))

    ctx = _ctx("user-a")
    repo.append(ctx, "tool_finished", {
        "tool_call_id": "tool-1",
        "name": "run_skill_script",
        "meta": {
            "skill": "demo-skill",
            "artifacts": [
                {
                    "name": "report.xlsx",
                    "path": "导出结果/report.xlsx",
                    "skill": "demo-skill",
                }
            ],
        },
    })

    ok = client.get(
        "/v1/skill-artifacts/download",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "导出结果/report.xlsx"},
    )
    assert ok.status_code == 501
    assert ok.json()["detail"] == "artifact_content_export_unsupported"
    assert ok.json()["data"]["content_included"] is False
    assert "artifact-bytes" not in ok.text

    missing = client.get(
        "/v1/skill-artifacts/download",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "导出结果/other.xlsx"},
    )
    assert missing.status_code == 404

    traversal = client.get(
        "/v1/skill-artifacts/download",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "../secret.txt"},
    )
    assert traversal.status_code == 400


def test_preview_skill_artifact_requires_declared_run_artifact(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    skill_dir = tmp_path / "skills" / "custom" / "demo-skill"
    output = skill_dir / "exports"
    output.mkdir(parents=True)
    target = output / "detail.csv"
    target.write_text("name,count\nalpha,2\nbeta,3\n", encoding="utf-8")
    monkeypatch.setattr(main, "_SKILLS_ROOTS", [str(tmp_path / "skills")])
    _patch_identity(monkeypatch, _identity("user-a"))

    ctx = _ctx("user-a")
    repo.append(ctx, "tool_finished", {
        "tool_call_id": "tool-1",
        "name": "run_skill_script",
        "meta": {
            "skill": "demo-skill",
            "artifacts": [
                {
                    "name": "detail.csv",
                    "path": "exports/detail.csv",
                    "skill": "demo-skill",
                }
            ],
        },
    })

    ok = client.get(
        "/v1/file-preview/artifact",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "exports/detail.csv"},
    )
    assert ok.status_code == 501
    body = ok.json()
    assert body["detail"] == "artifact_content_export_unsupported"
    assert body["data"]["content_included"] is False

    missing = client.get(
        "/v1/file-preview/artifact",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "exports/other.csv"},
    )
    assert missing.status_code == 404


def test_download_skill_artifact_forbids_other_users(monkeypatch, client, tmp_path):
    repo = _repo(monkeypatch, tmp_path)
    skill_dir = tmp_path / "skills" / "custom" / "demo-skill"
    output = skill_dir / "导出结果"
    output.mkdir(parents=True)
    (output / "report.xlsx").write_bytes(b"artifact-bytes")
    monkeypatch.setattr(main, "_SKILLS_ROOTS", [str(tmp_path / "skills")])

    ctx = _ctx("user-a")
    repo.append(ctx, "background_job_finished", {
        "job_id": "job-1",
        "status": "succeeded",
        "skill": "demo-skill",
        "artifacts": [
            {
                "name": "report.xlsx",
                "path": "导出结果/report.xlsx",
                "skill": "demo-skill",
            }
        ],
    })
    _patch_identity(monkeypatch, _identity("user-b"))

    resp = client.get(
        "/v1/skill-artifacts/download",
        params={"run_id": ctx.run_id, "skill": "demo-skill", "path": "导出结果/report.xlsx"},
    )

    assert resp.status_code == 403
