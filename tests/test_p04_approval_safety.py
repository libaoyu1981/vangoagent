import json

from fastapi.testclient import TestClient

from app.gateway import main
from app.persistence.approval_repo import ApprovalRepository
from vango_harness.context import Identity, RunContext, TenantContext
from vango_harness.messages import ToolCall, ToolResult


def _identity(user_id: str, *, tenant_id: str = "default") -> Identity:
    return Identity(
        user_id=user_id,
        roles=["admin"],
        permissions=["agent:*"],
        attrs={"tenant_id": tenant_id, "projects": ["yanchang"]},
    )


def _ctx(user_id: str = "maker") -> RunContext:
    return RunContext(
        run_id="run-p04",
        request_id="req-p04",
        trace_id="trace-p04",
        thread_id="thread-p04",
        tenant_id="default",
        identity=_identity(user_id),
        project="yanchang",
    )


class _CommitProbe:
    def __init__(self):
        self.calls = 0

    async def commit_approval(self, approval: dict, ctx: RunContext):
        self.calls += 1
        return ToolResult(tool_call_id=approval.get("tool_call_id") or "", content="raw provider output", meta={"count": 1})


def _patch_gateway(monkeypatch, repo: ApprovalRepository, probe: _CommitProbe):
    async def identity(request, fallback_user="demo-user"):
        return _identity("checker")

    monkeypatch.setattr(main, "_APPROVALS", repo)
    monkeypatch.setattr(main, "_identity", identity)
    monkeypatch.setattr(main, "_tenant_context", lambda ident, request=None: TenantContext(tenant_id="default"))
    monkeypatch.setattr(main, "_can_use", lambda ident, project, capability: True)
    monkeypatch.setattr(main, "_approval_tool", lambda tool_name: probe)


def test_approval_resolve_missing_p04_contract_fails_before_external_commit(monkeypatch, tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approvals.db"))
    probe = _CommitProbe()
    _patch_gateway(monkeypatch, repo, probe)
    row = repo.create_or_get(
        _ctx("maker"),
        ToolCall(id="call-1", name="yc_record_plan", arguments={"text": "secret raw text"}),
        idempotency_key="approval-key",
        draft={"preview": {"count": 1}},
    )

    resp = TestClient(main.app).post(
        f"/v1/approvals/{row['approval_id']}/resolve",
        json={"decision": "approve", "reason": "approve"},
    )

    assert resp.status_code == 412
    assert resp.json()["code"] == "approval_idempotency_key_required"
    assert probe.calls == 0


def test_approval_resolve_with_p04_contract_commits_once_and_redacts_public_channels(monkeypatch, tmp_path):
    repo = ApprovalRepository(str(tmp_path / "approvals.db"))
    probe = _CommitProbe()
    _patch_gateway(monkeypatch, repo, probe)
    row = repo.create_or_get(
        _ctx("maker"),
        ToolCall(id="call-1", name="yc_record_plan", arguments={"text": "secret raw text"}),
        idempotency_key="approval-key",
        draft={"preview": {"token": "sk-p04-secret", "count": 1}},
    )

    resp = TestClient(main.app).post(
        f"/v1/approvals/{row['approval_id']}/resolve",
        headers={"Idempotency-Key": "resolve-key"},
        json={
            "decision": "approve",
            "expected_version": row["resource_version"],
            "reason": "approve with gate",
            "ticket": "CHG-P04",
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "committed"
    assert payload["outcome"]["receipt_recorded"] is True
    assert probe.calls == 1
    public = json.dumps(payload, ensure_ascii=False)
    assert "secret raw text" not in public
    assert "raw provider output" not in public
    assert "sk-p04-secret" not in public
