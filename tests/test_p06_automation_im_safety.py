from __future__ import annotations

import hmac
import json
import sqlite3
import time
from hashlib import sha256

from fastapi.testclient import TestClient

import app.gateway.main as main
from app.automation.policy import validate_agent_turn_spec
from app.automation.scheduler import SchedulerProvider
from app.automation.store import AutomationStore
from app.automation.webhook import WebhookVerifier
from app.im.models import validate_channel_spec
from app.im.platforms.feishu import FeishuWebhookVerifier
from app.im.store import ImStore
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity


def _admin(user_id: str = "admin-a", roles: list[str] | None = None) -> Identity:
    return Identity(
        user_id=user_id,
        channel_user_id=user_id,
        roles=roles or ["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


def _patch_identity(monkeypatch, ident: Identity):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _job_spec(**overrides):
    spec = {
        "target": "agent_turn",
        "prompt_template": "Summarize alpha",
        "allowlist": {"tenant_ids": ["tenant-a"], "projects": ["biao"], "profile_keys": ["profile-a"]},
        "schedule": {"kind": "manual"},
        "timeout_seconds": 5,
    }
    spec.update(overrides)
    return validate_agent_turn_spec(spec, tenant_id="tenant-a", project="biao", profile_key="profile-a")


async def _executor(job, prompt):
    return {"ok": True, "content_included": False}


def _p06_headers(key: str, version: int) -> dict[str, str]:
    return {"Idempotency-Key": key, "If-Match": f'"{version}"', "x-vango-project": "biao"}


def _p06_body(reason: str = "ok", version: int = 1) -> dict:
    return {"reason": reason, "ticket": "P06-TEST", "expected_version": version}


def _sign(body: bytes, *, delivery_id: str, nonce: str, secret: bytes = b"signing-value", ts: str | None = None) -> dict[str, str]:
    ts = ts or str(int(time.time()))
    signed = ts.encode("utf-8") + b"." + nonce.encode("utf-8") + b"." + delivery_id.encode("utf-8") + b"." + body
    sig = hmac.new(secret, signed, sha256).hexdigest()
    return {
        "content-type": "application/json",
        "x-vango-delivery-id": delivery_id,
        "x-vango-nonce": nonce,
        "x-vango-hook-token": "token-value",
        "x-vango-timestamp": ts,
        "x-vango-signature": f"sha256={sig}",
    }


def _sign_feishu(body: bytes, key: str = "encrypt-key", *, ts: str | None = None, nonce: str = "nonce-1") -> dict[str, str]:
    ts = ts or str(int(time.time()))
    sig = sha256(ts.encode("utf-8") + nonce.encode("utf-8") + key.encode("utf-8") + body).hexdigest()
    return {
        "content-type": "application/json",
        "x-lark-request-timestamp": ts,
        "x-lark-request-nonce": nonce,
        "x-lark-signature": sig,
    }


def _operation_rows(store: AutomationStore, action_code: str) -> list[dict]:
    with sqlite3.connect(store.db_path) as c:
        c.row_factory = sqlite3.Row
        return [dict(row) for row in c.execute("select * from automation_operations where action_code=? order by created_at", (action_code,)).fetchall()]


def _client(monkeypatch, tmp_path, store: AutomationStore, ident: Identity | None = None) -> TestClient:
    db = str(tmp_path / "control.db")
    monkeypatch.setattr(main, "_AUTOMATION", store)
    monkeypatch.setattr(main, "_WEBHOOK_VERIFIER", WebhookVerifier(store))
    monkeypatch.setattr(main, "_SCHEDULER", SchedulerProvider(store, _executor))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_SESSIONS", SessionRepository(str(tmp_path / "sessions.db")))
    _patch_identity(monkeypatch, ident or _admin())
    return TestClient(main.app)


def test_p06_dynamic_action_requires_controls_and_replays_terminal_operation(monkeypatch, tmp_path):
    store = AutomationStore(str(tmp_path / "automation.db"))
    client = _client(monkeypatch, tmp_path, store)
    job = store.propose_job(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="admin-a",
        name="p06-job",
        spec=_job_spec(),
    )

    missing = client.post(f"/v1/admin/automation/jobs/{job['job_id']}/approve", headers={"x-vango-project": "biao"}, json={"reason": "ok"})
    assert missing.status_code == 428
    assert store.get_job("tenant-a", job["job_id"])["status"] == "proposed"

    first = client.post(
        f"/v1/admin/automation/jobs/{job['job_id']}/approve",
        headers=_p06_headers("p06-approve-1", 1),
        json=_p06_body("approve", 1),
    )
    assert first.status_code == 200
    assert first.json()["data"]["status"] == "approved"
    op_id = first.json()["operation"]["operation_id"]

    replay = client.post(
        f"/v1/admin/automation/jobs/{job['job_id']}/approve",
        headers=_p06_headers("p06-approve-1", 1),
        json=_p06_body("approve", 1),
    )
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["operation"]["operation_id"] == op_id

    conflict = client.post(
        f"/v1/admin/automation/jobs/{job['job_id']}/approve",
        headers=_p06_headers("p06-approve-1", 1),
        json={"reason": "different", "ticket": "P06-TEST", "expected_version": 1},
    )
    assert conflict.status_code == 409


def test_p06_owner_rewrite_and_global_kill_switch_fail_closed(monkeypatch, tmp_path):
    store = AutomationStore(str(tmp_path / "automation.db"))
    job = store.propose_job(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="owner-a",
        name="owner-fence-job",
        spec=_job_spec(),
    )
    try:
        store.propose_job(
            tenant_id="tenant-a",
            project="biao",
            profile_key="profile-a",
            owner_user_id="owner-b",
            name="owner-fence-job",
            spec=_job_spec(job_id=job["job_id"]),
        )
    except ValueError as exc:
        assert str(exc) == "job_name_exists"
    else:
        raise AssertionError("same-name proposal must not rewrite owner")

    im = ImStore(str(tmp_path / "im.db"))
    spec = validate_channel_spec(
        {
            "platform": "feishu",
            "connection_mode": "webhook",
            "credential_refs": {
                "verification_token_ref": "secret://tenant-a/biao/feishu_token",
                "encrypt_key_ref": "secret://tenant-a/biao/feishu_key",
            },
            "transport": {"webhook": {"public_ingress_approved": True}},
        },
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
    )
    im.propose_channel(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="owner-a",
        name="owner-fence-im",
        platform="feishu",
        connection_mode="webhook",
        spec=spec,
    )
    try:
        im.propose_channel(
            tenant_id="tenant-a",
            project="biao",
            profile_key="profile-a",
            owner_user_id="owner-b",
            name="owner-fence-im",
            platform="feishu",
            connection_mode="webhook",
            spec=spec,
        )
    except ValueError as exc:
        assert str(exc) == "im_channel_name_exists"
    else:
        raise AssertionError("IM channel upsert must not rewrite owner")

    client = _client(monkeypatch, tmp_path, store)
    resp = client.post(
        "/v1/admin/automation/kill-switch",
        headers={"x-vango-project": "biao"},
        json={"enabled": True, "reason": "test", "ticket": "P06-TEST"},
    )
    assert resp.status_code == 501
    assert resp.json()["risk_class"] == "R4"
    assert store.policy()["global_kill_switch"] is False


def test_p06_automation_webhook_v2_rejects_before_effect_and_rate_limits(monkeypatch, tmp_path):
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_HOOK_TOKEN", "token-value")
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_HOOK_SIGNING", "signing-value")
    calls: list[str] = []

    async def _counting_executor(job, prompt):
        calls.append(job["job_id"])
        return {"ok": True, "content_included": False}

    store = AutomationStore(str(tmp_path / "automation.db"))
    db = str(tmp_path / "control.db")
    monkeypatch.setattr(main, "_AUTOMATION", store)
    monkeypatch.setattr(main, "_WEBHOOK_VERIFIER", WebhookVerifier(store))
    monkeypatch.setattr(main, "_SCHEDULER", SchedulerProvider(store, _counting_executor))
    monkeypatch.setattr(main, "_RUN_EVENTS", RunEventRepository(db))
    monkeypatch.setattr(main, "_REPO", SqliteRepository(db))
    monkeypatch.setattr(main, "_SESSIONS", SessionRepository(str(tmp_path / "sessions.db")))
    _patch_identity(monkeypatch, _admin())
    client = TestClient(main.app)

    job = store.propose_job(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="admin-a",
        name="hook-job",
        spec=_job_spec(payload_untrusted=True),
    )
    store.transition_job("tenant-a", job["job_id"], action="approve", actor="admin-a")
    store.transition_job("tenant-a", job["job_id"], action="enable", actor="admin-a")
    mapping = store.propose_webhook(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="admin-a",
        name="hook-map",
        spec={
            "job_id": job["job_id"],
            "token_ref": "secret://tenant-a/biao/hook_token",
            "signing_secret_ref": "secret://tenant-a/biao/hook_signing",
            "provider_contract": "vango-hmac-sha256-v2",
            "max_events_per_minute": 1,
            "allowlist": {"tenant_ids": ["tenant-a"], "projects": ["biao"], "profile_keys": ["profile-a"]},
            "payload_untrusted": True,
        },
    )
    store.transition_webhook("tenant-a", mapping["mapping_id"], action="approve", actor="admin-a")
    mapping = store.transition_webhook("tenant-a", mapping["mapping_id"], action="enable", actor="admin-a")

    body = b'{"message":"do not leak token-value"}'
    bad = client.post(
        f"/v1/hooks/{mapping['mapping_id']}",
        content=body,
        headers={**_sign(body, delivery_id="delivery-bad", nonce="nonce-bad"), "x-vango-signature": "sha256=bad"},
    )
    assert bad.status_code == 401
    assert bad.json()["detail"] == "webhook_rejected"
    assert "token-value" not in bad.text
    assert calls == []

    ok = client.post(f"/v1/hooks/{mapping['mapping_id']}", content=body, headers=_sign(body, delivery_id="delivery-1", nonce="nonce-1"))
    assert ok.status_code == 200
    assert ok.json()["operation"]["action_code"] == "automation.webhook.inbound"
    assert calls == [job["job_id"]]

    limited = client.post(f"/v1/hooks/{mapping['mapping_id']}", content=body, headers=_sign(body, delivery_id="delivery-2", nonce="nonce-2"))
    assert limited.status_code == 429
    assert calls == [job["job_id"]]


def test_p06_im_webhook_persists_operation_before_queue_and_replay_does_not_duplicate(monkeypatch, tmp_path):
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_TOKEN", "verify-token")
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_KEY", "encrypt-key")
    automation = AutomationStore(str(tmp_path / "automation.db"))
    im = ImStore(str(tmp_path / "im.db"))

    class _NoopDispatcher:
        async def run_ready(self, **kwargs):
            return []

    cfg = dict(main._EFFECTIVE_CFG)
    automation_cfg = dict(cfg.get("automation") or {})
    policy = dict(automation_cfg.get("policy") or {})
    policy["im_enabled"] = True
    automation_cfg["policy"] = policy
    cfg["automation"] = automation_cfg
    monkeypatch.setattr(main, "_EFFECTIVE_CFG", cfg)
    monkeypatch.setattr(main, "_AUTOMATION", automation)
    monkeypatch.setattr(main, "_IM", im)
    monkeypatch.setattr(main, "_FEISHU_IM_VERIFIER", FeishuWebhookVerifier(im))
    monkeypatch.setattr(main, "_IM_DISPATCHER", _NoopDispatcher())
    _patch_identity(monkeypatch, _admin())
    client = TestClient(main.app)

    spec = validate_channel_spec(
        {
            "platform": "feishu",
            "connection_mode": "webhook",
            "credential_refs": {
                "verification_token_ref": "secret://tenant-a/biao/feishu_token",
                "encrypt_key_ref": "secret://tenant-a/biao/feishu_key",
            },
            "transport": {"webhook": {"public_ingress_approved": True}},
            "limits": {"max_events_per_minute_per_channel": 60, "max_events_per_minute_per_user": 20},
        },
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
    )
    channel = im.propose_channel(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="admin-a",
        name="p06-im-hook",
        platform="feishu",
        connection_mode="webhook",
        spec=spec,
    )
    im.transition_channel("tenant-a", channel["channel_id"], action="approve", actor="admin-a")
    channel = im.transition_channel("tenant-a", channel["channel_id"], action="enable", actor="admin-a")

    body = json.dumps(
        {
            "token": "verify-token",
            "header": {"event_id": "evt-p06-im-1", "event_type": "im.message.receive_v1"},
            "event": {
                "sender": {"sender_id": {"user_id": "ou_1"}},
                "message": {"chat_id": "oc_1", "chat_type": "p2p", "message_type": "text", "content": "{\"text\":\"hello\"}"},
            },
        }
    ).encode("utf-8")

    bad = client.post(f"/v1/im/hooks/{channel['channel_id']}", content=body, headers={**_sign_feishu(body), "x-lark-signature": "bad"})
    assert bad.status_code == 200
    assert bad.json()["reason"] == "signature_invalid"
    assert "verify-token" not in bad.text
    assert _operation_rows(automation, "im.webhook.inbound") == []

    ok = client.post(f"/v1/im/hooks/{channel['channel_id']}", content=body, headers=_sign_feishu(body, nonce="nonce-ok"))
    assert ok.status_code == 200
    assert ok.json()["queued"] is True
    assert ok.json()["operation"]["action_code"] == "im.webhook.inbound"
    rows = _operation_rows(automation, "im.webhook.inbound")
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["effect_id"].startswith("im.event:")
    events = im.list_events("tenant-a", channel_id=channel["channel_id"])
    assert any(event["ingress_status"] == "accepted" and event["dispatch_status"] == "queued" for event in events)

    duplicate = client.post(f"/v1/im/hooks/{channel['channel_id']}", content=body, headers=_sign_feishu(body, nonce="nonce-dup"))
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert len(_operation_rows(automation, "im.webhook.inbound")) == 1


def test_p06_scheduler_global_scan_is_closed(tmp_path):
    store = AutomationStore(str(tmp_path / "automation.db"))
    provider = SchedulerProvider(store, _executor, policy_provider=lambda: {"scheduler_enabled": True})
    assert provider.safe_status(tenant_id="tenant-a", project="biao")["recent_runs"] == []
    import asyncio

    assert asyncio.run(provider.fire_due(tenant_id=None)) == []
