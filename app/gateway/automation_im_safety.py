from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from vango_harness.context import Identity


P06_TICKET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{2,127}$")


@dataclass(frozen=True)
class P06CommandControls:
    action_code: str
    resource_type: str
    resource_id: str
    project: str
    reason: str
    ticket: str
    idempotency_key: str
    expected_version: int
    request_hash: str


def stable_json_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _header(request: Request, name: str) -> str:
    return str(request.headers.get(name) or request.headers.get(name.lower()) or "").strip()


def parse_if_match(value: str) -> int | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    raw = raw.removeprefix("W/").strip().strip('"')
    if raw.startswith("v"):
        raw = raw[1:]
    try:
        parsed = int(raw)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def require_project_selector(request: Request, explicit_project: str | None = None, explicit_profile: str | None = None) -> None:
    if (explicit_project or "").strip():
        return
    if (explicit_profile or "").strip():
        return
    if (request.headers.get("x-vango-project") or "").strip():
        return
    if (request.headers.get("x-vango-agent-profile") or "").strip():
        return
    raise ValueError("project_scope_required")


def command_controls(
    request: Request,
    body: Any,
    *,
    action_code: str,
    resource_type: str,
    resource_id: str,
    project: str,
    current_version: int,
    extra: dict[str, Any] | None = None,
) -> P06CommandControls:
    reason = str(getattr(body, "reason", "") or "").strip()
    ticket = str(getattr(body, "ticket", "") or getattr(body, "change_id", "") or "").strip()
    if not reason:
        raise ValueError("reason_required")
    if not ticket or not P06_TICKET_RE.match(ticket):
        raise ValueError("ticket_required")
    key = _header(request, "idempotency-key")
    if len(key) < 8 or len(key) > 160:
        raise ValueError("idempotency_key_required")
    expected = getattr(body, "expected_version", None)
    if expected is None:
        expected = parse_if_match(_header(request, "if-match"))
    try:
        expected_int = int(expected)
    except (TypeError, ValueError) as exc:
        raise ValueError("expected_version_required") from exc
    request_hash = stable_json_hash(
        {
            "action_code": action_code,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "project": project,
            "expected_version": expected_int,
            "reason": reason,
            "ticket": ticket,
            "extra": extra or {},
        }
    )
    return P06CommandControls(
        action_code=action_code,
        resource_type=resource_type,
        resource_id=resource_id,
        project=project,
        reason=reason,
        ticket=ticket,
        idempotency_key=key,
        expected_version=expected_int,
        request_hash=request_hash,
    )


def public_operation(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "operation_id": row.get("operation_id"),
        "action_code": row.get("action_code"),
        "resource_type": row.get("resource_type"),
        "resource_id": row.get("resource_id"),
        "project": row.get("project"),
        "status": row.get("status"),
        "side_effect_class": row.get("side_effect_class"),
        "effect_id": row.get("effect_id") or "",
        "remote_effect_id": row.get("remote_effect_id") or "",
        "compensation_status": row.get("compensation_status") or "",
        "reversible_until": row.get("reversible_until") or "",
        "idempotent_replay": bool(row.get("idempotent_replay")),
        "content_included": False,
    }


def global_kill_switch_gate(ident: Identity | None, body: Any) -> tuple[bool, str]:
    if ident is None:
        return False, "unauthorized"
    roles = set(ident.roles or [])
    if "platform_operator" not in roles:
        return False, "platform_operator_required"
    if not bool(getattr(body, "step_up_verified", False)):
        return False, "step_up_required"
    if not bool(getattr(body, "quorum_approved", False) or getattr(body, "break_glass", False)):
        return False, "quorum_or_break_glass_required"
    try:
        ttl = int(getattr(body, "ttl_seconds", 0) or 0)
    except (TypeError, ValueError):
        ttl = 0
    if ttl < 60 or ttl > 24 * 3600:
        return False, "ttl_required"
    if not str(getattr(body, "notification_ref", "") or "").strip():
        return False, "tenant_notification_required"
    if not str(getattr(body, "recovery_verification", "") or "").strip():
        return False, "recovery_verification_required"
    return True, "ok"
