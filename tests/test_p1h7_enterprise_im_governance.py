from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.im.dispatcher import ImApprovalActionService
from app.im.models import action_token_hash, stable_hash, validate_channel_spec
from app.im.platforms.feishu import FeishuWebhookVerifier
from app.im.store import ImStore
from vango_harness.context import Identity


def _admin_ident():
    return Identity(
        user_id="admin-a",
        channel_user_id="admin-a",
        roles=["admin"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


def _user_ident(user_id="bob"):
    return Identity(
        user_id=user_id,
        channel_user_id=user_id,
        roles=["analyst"],
        permissions=["*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test", "dept_id": "10"},
    )


def _patch_identity(monkeypatch, ident):
    async def _fake(request, fallback_user="demo-user"):
        return ident

    monkeypatch.setattr(main, "_identity", _fake)


def _p06_headers(key: str, version: int) -> dict[str, str]:
    return {"Idempotency-Key": key, "If-Match": f'"{version}"'}


def _p06_body(reason: str = "ok", version: int = 1) -> dict:
    return {"reason": reason, "ticket": "P06-TEST", "expected_version": version}


def _webhook_spec():
    return validate_channel_spec(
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


def _enabled_channel(store: ImStore) -> dict:
    spec = _webhook_spec()
    channel = store.propose_channel(
        tenant_id="tenant-a",
        project="biao",
        profile_key="profile-a",
        owner_user_id="admin-a",
        name="feishu-gray",
        platform="feishu",
        connection_mode="webhook",
        spec=spec,
    )
    store.transition_channel("tenant-a", channel["channel_id"], action="approve", actor="admin-a")
    return store.transition_channel("tenant-a", channel["channel_id"], action="enable", actor="admin-a")


def _sign(body: bytes, key: str, *, ts: str | None = None, nonce: str = "nonce-1") -> dict[str, str]:
    ts = ts or str(int(time.time()))
    sig = hashlib.sha256(ts.encode("utf-8") + nonce.encode("utf-8") + key.encode("utf-8") + body).hexdigest()
    return {
        "content-type": "application/json",
        "x-lark-request-timestamp": ts,
        "x-lark-request-nonce": nonce,
        "x-lark-signature": sig,
    }


def _encrypt_feishu(payload: dict, key: str) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    pad_len = 16 - (len(raw) % 16)
    padded = raw + bytes([pad_len]) * pad_len
    aes_key = hashlib.sha256(key.encode("utf-8")).digest()
    cipher = Cipher(algorithms.AES(aes_key), modes.CBC(aes_key[:16]))
    encryptor = cipher.encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return json.dumps({"encrypt": base64.b64encode(encrypted).decode("ascii")}).encode("utf-8")


def test_feishu_signature_challenge_encrypted_replay_and_body_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_TOKEN", "verify-token")
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_KEY", "encrypt-key")
    store = ImStore(str(tmp_path / "im.db"))
    channel = _enabled_channel(store)

    body = json.dumps(
        {
            "token": "verify-token",
            "header": {"event_id": "evt-1", "event_type": "im.message.receive_v1"},
            "event": {
                "sender": {"sender_id": {"user_id": "ou_1"}},
                "message": {"chat_id": "oc_1", "chat_type": "p2p", "message_type": "text", "content": "{\"text\":\"hello\"}"},
            },
        }
    ).encode("utf-8")
    verified = FeishuWebhookVerifier(store).verify(channel, headers=_sign(body, "encrypt-key"), body=body)
    assert verified.event is not None
    assert verified.event.platform_user_id_hash == stable_hash("ou_1")
    assert verified.event.message_text == "hello"
    duplicate = FeishuWebhookVerifier(store).verify(channel, headers=_sign(body, "encrypt-key", nonce="nonce-2"), body=body)
    assert duplicate.duplicate is True
    assert duplicate.duplicate_of_event_id

    encrypted = _encrypt_feishu({"token": "verify-token", "type": "url_verification", "challenge": "ok-challenge"}, "encrypt-key")
    challenge = FeishuWebhookVerifier(store).verify(channel, headers=_sign(encrypted, "encrypt-key", nonce="nonce-3"), body=encrypted)
    assert challenge.kind == "challenge"
    assert challenge.challenge == "ok-challenge"

    too_large = b"{}" + (b"x" * (300 * 1024))
    try:
        FeishuWebhookVerifier(store).verify(channel, headers=_sign(too_large, "encrypt-key", nonce="nonce-4"), body=too_large)
    except ValueError as exc:
        assert str(exc) == "body_too_large"
    else:
        raise AssertionError("oversized body must fail closed")


def test_im_event_state_machine_replay_ttl_and_dead_letter(tmp_path):
    store = ImStore(str(tmp_path / "im.db"))
    channel = _enabled_channel(store)
    ok, duplicate = store.remember_replay(channel["channel_id"], "replay-1", event_id="event-1", ttl_seconds=300)
    assert ok is True and duplicate is None
    ok, duplicate = store.remember_replay(channel["channel_id"], "replay-1", event_id="event-2", ttl_seconds=300)
    assert ok is False and duplicate == "event-1"

    event = store.record_event(
        event_id="event-queue",
        channel_id=channel["channel_id"],
        tenant_id="tenant-a",
        platform="feishu",
        ingress_status="accepted",
        dispatch_status="queued",
    )
    store.enqueue_event(event["event_id"], max_attempts=3)
    for _ in range(2):
        dispatch = store.lease_next_dispatch(tenant_id="tenant-a", channel_id=channel["channel_id"])
        assert dispatch is not None
        out = store.finish_dispatch(dispatch["dispatch_id"], status="failed", error="retryable", retry_delay_seconds=0)
        assert out["status"] == "failed"
        assert store.get_event(event["event_id"])["dispatch_status"] == "failed"
    dispatch = store.lease_next_dispatch(tenant_id="tenant-a", channel_id=channel["channel_id"])
    assert dispatch is not None
    out = store.finish_dispatch(dispatch["dispatch_id"], status="failed", error="boom", retry_delay_seconds=0)
    assert out["status"] == "dead_letter"
    assert store.get_event(event["event_id"])["dispatch_status"] == "dead_letter"

    try:
        store.record_event(
            channel_id=channel["channel_id"],
            tenant_id="tenant-a",
            platform="feishu",
            ingress_status="duplicate",
            dispatch_status="queued",
        )
    except ValueError as exc:
        assert str(exc) == "invalid_im_event_state_pair"
    else:
        raise AssertionError("invalid ingress/dispatch state pair must be rejected")


def test_gateway_im_admin_claim_and_provider_ack_drop_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_TOKEN", "verify-token")
    monkeypatch.setenv("VANGO_SECRET_TENANT_A_BIAO_FEISHU_KEY", "encrypt-key")
    store = ImStore(str(tmp_path / "im.db"))
    monkeypatch.setattr(main, "_IM", store)
    monkeypatch.setattr(main, "_FEISHU_IM_VERIFIER", FeishuWebhookVerifier(store))
    monkeypatch.setattr(main, "_IM_DISPATCHER", None)
    _patch_identity(monkeypatch, _admin_ident())
    client = TestClient(main.app)
    headers = {"x-vango-project": "biao"}

    proposed = client.post(
        "/v1/admin/im/channels/propose",
        headers=headers,
        json={
            "name": "feishu-gray",
            "platform": "feishu",
            "connection_mode": "webhook",
            "profile_key": "biao",
            "credential_refs": {
                "verification_token_ref": "secret://tenant-a/biao/feishu_token",
                "encrypt_key_ref": "secret://tenant-a/biao/feishu_key",
            },
            "transport": {"webhook": {"public_ingress_approved": True}},
        },
    )
    assert proposed.status_code == 200
    channel_id = proposed.json()["data"]["channel_id"]
    assert "verify-token" not in json.dumps(proposed.json())
    approved = client.post(
        f"/v1/admin/im/channels/{channel_id}/approve",
        headers={**headers, **_p06_headers("im-channel-approve-1", 1)},
        json=_p06_body("ok", 1),
    )
    assert approved.status_code == 200
    enabled = client.post(
        f"/v1/admin/im/channels/{channel_id}/enable",
        headers={**headers, **_p06_headers("im-channel-enable-1", 2)},
        json=_p06_body("ok", 2),
    )
    assert enabled.status_code == 200
    assert enabled.json()["operation"]["action_code"] == "im.channel.enable"

    _patch_identity(monkeypatch, _user_ident("bob"))
    claim = client.post(
        "/v1/im/bindings/claim",
        headers=headers,
        json={"channel_id": channel_id, "platform_user_id": "ou_bob", "provider_display": "Bob User", "claim_code": "123456"},
    )
    assert claim.status_code == 200
    assert claim.json()["data"]["status"] == "proposed"
    assert claim.json()["data"]["yudao_user_id"] == "bob"
    assert "ou_bob" not in json.dumps(claim.json())

    body = b'{"token":"bad"}'
    hook = client.post(f"/v1/im/hooks/{channel_id}", content=body, headers=_sign(body, "encrypt-key"))
    assert hook.status_code == 200
    assert hook.json()["reason"] == "im_disabled"
    events = store.list_events("tenant-a", channel_id=channel_id)
    assert events[0]["ingress_status"] == "rejected"
    assert events[0]["dispatch_status"] == "not_queued"
    assert events[0]["reject_reason"] == "im_disabled"


def test_im_approval_action_requires_operator_allowlist_and_maker_checker(tmp_path):
    store = ImStore(str(tmp_path / "im.db"))
    channel = _enabled_channel(store)
    requester_hash = stable_hash("ou_alice")
    approver_hash = stable_hash("ou_bob")
    requester = store.propose_binding(
        tenant_id="tenant-a",
        project="biao",
        platform="feishu",
        channel_id=channel["channel_id"],
        platform_user_id_hash=requester_hash,
        yudao_user_id="alice",
    )
    approver = store.propose_binding(
        tenant_id="tenant-a",
        project="biao",
        platform="feishu",
        channel_id=channel["channel_id"],
        platform_user_id_hash=approver_hash,
        yudao_user_id="bob",
    )
    store.transition_binding("tenant-a", requester["binding_id"], action="approve", actor="admin-a")
    store.transition_binding("tenant-a", approver["binding_id"], action="approve", actor="admin-a")
    channel["spec"]["approval"]["approver_user_ids"] = ["bob"]

    resolved: list[tuple[str, str, str, str]] = []

    async def _resolver(approval_id: str, decision: str, approver_user_id: str, reason: str):
        resolved.append((approval_id, decision, approver_user_id, reason))
        return {"ok": True, "approval_id": approval_id}

    service = ImApprovalActionService(store, approval_resolver=_resolver)
    store.create_action_token(
        token_hash=action_token_hash("token-bob"),
        tenant_id="tenant-a",
        channel_id=channel["channel_id"],
        action_type="approval_resolve",
        target_id="approval-1",
        requester_user_id="alice",
        route="approval_chat",
        expires_at="2999-01-01T00:00:00",
    )
    result = asyncio.run(
        service.resolve(
            token="token-bob",
            channel=channel,
            operator_platform_user_id="ou_bob",
            decision="approve",
            reason="ok",
        )
    )
    assert result["ok"] is True
    assert resolved == [("approval-1", "approve", "bob", "ok")]

    store.create_action_token(
        token_hash=action_token_hash("token-alice"),
        tenant_id="tenant-a",
        channel_id=channel["channel_id"],
        action_type="approval_resolve",
        target_id="approval-2",
        requester_user_id="alice",
        route="approval_chat",
        expires_at="2999-01-01T00:00:00",
    )
    try:
        asyncio.run(
            service.resolve(
                token="token-alice",
                channel=channel,
                operator_platform_user_id="ou_alice",
                decision="approve",
            )
        )
    except ValueError as exc:
        assert str(exc) == "requester_self_approval_forbidden"
    else:
        raise AssertionError("requester must not approve their own IM approval card")
