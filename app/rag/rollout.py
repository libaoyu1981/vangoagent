from __future__ import annotations

import copy
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from vango_harness.context import RunContext

from app.config.versioned import DOMAIN_RAG_ROLLOUT, VersionedConfigStore, build_versioned_config_store

from .provider import FILE_CENTER_MANAGED_BY, KnowledgeMapping


ROLLOUT_STATE_VERSION = 1
DEFAULT_ROLLOUT_STATE_FILE = "data/rag_rollout_state.json"


@dataclass(frozen=True)
class RagRolloutDecision:
    allowed: bool
    reason: str
    provider: str
    tenant_id: str
    project: str
    profile_key: str
    knowledge_ids: tuple[str, ...]
    global_kill_switch: bool
    rollout_enabled: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "provider": self.provider,
            "tenant_id": self.tenant_id,
            "project": self.project,
            "profile_key": self.profile_key,
            "knowledge_ids": list(self.knowledge_ids),
            "global_kill_switch": self.global_kill_switch,
            "rollout_enabled": self.rollout_enabled,
        }


class RagRolloutStore:
    def __init__(
        self,
        path: str | Path = DEFAULT_ROLLOUT_STATE_FILE,
        config: dict[str, Any] | None = None,
        *,
        config_store: Any | None = None,
    ):
        self.path = Path(path)
        self.config = dict(config or {})
        self.config_store = config_store

    @classmethod
    def from_config(cls, rag_config: dict[str, Any] | None, *, config_store: Any | None = None) -> "RagRolloutStore":
        root = dict(rag_config or {})
        cfg = dict(root.get("rag") or root)
        rollout = dict(cfg.get("rollout") or {})
        return cls(rollout.get("state_file") or DEFAULT_ROLLOUT_STATE_FILE, config=root, config_store=config_store)

    def read(self) -> dict[str, Any]:
        active = self._versioned_active_state()
        if active is not None:
            return active
        return self.file_state()

    def bootstrap_state(self) -> dict[str, Any]:
        return _default_state(reason="bootstrap_default_closed")

    def file_state(self) -> dict[str, Any]:
        if not self.path.exists():
            return self.bootstrap_state()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return _default_state(reason="state_unreadable")
        state = _normalize_state(raw)
        state["source"] = "state_file"
        return state

    def safe_status(self) -> dict[str, Any]:
        state = self.read()
        pending = [item for item in state["requests"] if item.get("status") == "pending"]
        approved = [item for item in state["requests"] if item.get("status") == "approved"]
        return {
            "state_version": state["state_version"],
            "enabled": bool(state["enabled"]),
            "global_kill_switch": bool(state["global_kill_switch"]),
            "active_scope": copy.deepcopy(state["active_scope"]),
            "pending_count": len(pending),
            "approved_count": len(approved),
            "last_request": _safe_request(state["requests"][-1]) if state["requests"] else None,
            "last_action": state.get("last_action"),
            "last_reason": state.get("last_reason") or "",
            "updated_at": state.get("updated_at") or "",
            "state_file": _safe_path_label(self.path),
            "source": state.get("source") or "state_file_or_bootstrap",
            "events": {
                "requested": "rag_rollout_requested",
                "approved": "rag_rollout_approved",
                "rejected": "rag_rollout_rejected",
                "enabled": "rag_rollout_enabled",
                "disabled": "rag_rollout_disabled",
                "rollback": "rag_rollout_rollback",
                "provider_allowed": "rag_provider_allowed",
                "provider_blocked": "rag_provider_blocked",
            },
            "requirements": {
                "explicit_admin_operation_required": True,
                "approval_required_before_enable": True,
                "global_kill_switch_overrides_allowlist": True,
                "ragflow_chat_completion_allowed": False,
                "frontend_direct_ragflow_allowed": False,
            },
        }

    def create_request(self, scope: dict[str, Any], *, actor: str, reason: str = "", ticket: str = "") -> dict[str, Any]:
        state = self.read()
        request = {
            "request_id": str(uuid.uuid4()),
            "status": "pending",
            "scope": _normalize_scope(scope),
            "requested_by": actor,
            "requested_at": _now(),
            "reason": str(reason or ""),
            "ticket": str(ticket or ""),
        }
        state["requests"].append(request)
        self._write(_with_last_action(state, "rag_rollout_requested", reason or "rollout requested"))
        return _safe_request(request)

    def approve(self, request_id: str, *, actor: str, reason: str = "") -> dict[str, Any]:
        state = self.read()
        request = _find_request(state, request_id)
        if request is None:
            raise ValueError("unknown_rollout_request")
        if request.get("status") != "pending":
            raise ValueError("rollout_request_not_pending")
        request["status"] = "approved"
        request["approved_by"] = actor
        request["approved_at"] = _now()
        request["approval_reason"] = str(reason or "")
        self._write(_with_last_action(state, "rag_rollout_approved", reason or "rollout approved"))
        return _safe_request(request)

    def reject(self, request_id: str, *, actor: str, reason: str = "") -> dict[str, Any]:
        state = self.read()
        request = _find_request(state, request_id)
        if request is None:
            raise ValueError("unknown_rollout_request")
        if request.get("status") not in {"pending", "approved"}:
            raise ValueError("rollout_request_not_rejectable")
        request["status"] = "rejected"
        request["rejected_by"] = actor
        request["rejected_at"] = _now()
        request["reject_reason"] = str(reason or "")
        self._write(_with_last_action(state, "rag_rollout_rejected", reason or "rollout rejected"))
        return _safe_request(request)

    def enable(self, request_id: str, *, actor: str, reason: str = "", clear_global_kill_switch: bool = False) -> dict[str, Any]:
        state = self.read()
        request = _find_request(state, request_id)
        if request is None:
            raise ValueError("unknown_rollout_request")
        if request.get("status") != "approved":
            raise ValueError("approved_rollout_request_required")
        state["previous_active"] = {
            "enabled": bool(state["enabled"]),
            "global_kill_switch": bool(state["global_kill_switch"]),
            "active_scope": copy.deepcopy(state["active_scope"]),
        }
        request["status"] = "enabled"
        request["enabled_by"] = actor
        request["enabled_at"] = _now()
        request["enable_reason"] = str(reason or "")
        state["enabled"] = True
        state["active_scope"] = copy.deepcopy(request["scope"])
        if clear_global_kill_switch:
            state["global_kill_switch"] = False
        self._write(_with_last_action(state, "rag_rollout_enabled", reason or "rollout enabled"))
        return self.safe_status()

    def disable(self, *, actor: str, reason: str = "", global_kill_switch: bool = True) -> dict[str, Any]:
        state = self.read()
        state["previous_active"] = {
            "enabled": bool(state["enabled"]),
            "global_kill_switch": bool(state["global_kill_switch"]),
            "active_scope": copy.deepcopy(state["active_scope"]),
        }
        state["enabled"] = False
        state["global_kill_switch"] = bool(global_kill_switch)
        state["disabled_by"] = actor
        state["disabled_at"] = _now()
        self._write(_with_last_action(state, "rag_rollout_disabled", reason or "rollout disabled"))
        return self.safe_status()

    def rollback(self, *, actor: str, reason: str = "") -> dict[str, Any]:
        state = self.read()
        previous = state.get("previous_active") or {}
        state["enabled"] = bool(previous.get("enabled", False))
        state["global_kill_switch"] = bool(previous.get("global_kill_switch", False))
        state["active_scope"] = _normalize_scope(previous.get("active_scope") or {})
        state["rolled_back_by"] = actor
        state["rolled_back_at"] = _now()
        self._write(_with_last_action(state, "rag_rollout_rollback", reason or "rollout rollback"))
        return self.safe_status()

    def _write(self, state: dict[str, Any]) -> None:
        state = _normalize_state(state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _versioned_active_state(self) -> dict[str, Any] | None:
        root = dict(self.config or {})
        if not VersionedConfigStore.is_configured(root):
            return None
        store = self.config_store or build_versioned_config_store(root)
        payload = store.active_payload(DOMAIN_RAG_ROLLOUT)
        if not isinstance(payload, dict):
            return None
        state = _normalize_state(payload)
        state["source"] = "versioned_config_db"
        return state


class RagRolloutPolicy:
    def __init__(self, store: RagRolloutStore):
        self.store = store

    @classmethod
    def from_config(cls, rag_config: dict[str, Any] | None) -> "RagRolloutPolicy":
        return cls(RagRolloutStore.from_config(rag_config))

    def decide(self, ctx: RunContext, provider: str, mappings: list[KnowledgeMapping] | tuple[KnowledgeMapping, ...]) -> RagRolloutDecision:
        state = self.store.read()
        knowledge_ids = tuple(mapping.knowledge_id for mapping in mappings)
        profile_key = str(ctx.state.get("agent_profile") or ctx.state.get("profile_key") or "")
        decision = RagRolloutDecision(
            allowed=False,
            reason="unknown",
            provider=provider,
            tenant_id=ctx.tenant_id or "default",
            project=ctx.project,
            profile_key=profile_key,
            knowledge_ids=knowledge_ids,
            global_kill_switch=bool(state["global_kill_switch"]),
            rollout_enabled=bool(state["enabled"]),
        )

        if provider != "ragflow":
            return _decision(decision, allowed=False, reason="provider_not_in_p1_1_scope")
        if state["global_kill_switch"]:
            return _decision(decision, allowed=False, reason="global_kill_switch")
        if mappings and all(_is_file_center_runtime_mapping(mapping) for mapping in mappings):
            for mapping in mappings:
                if mapping.project and mapping.project != ctx.project:
                    return _decision(decision, allowed=False, reason="mapping_project_mismatch")
            return _decision(decision, allowed=True, reason="file_center_runtime")
        if not state["enabled"]:
            return _decision(decision, allowed=False, reason="rollout_not_enabled")

        scope = _normalize_scope(state.get("active_scope") or {})
        missing = [key for key, values in scope.items() if not values]
        if missing:
            return _decision(decision, allowed=False, reason="rollout_scope_incomplete:" + ",".join(sorted(missing)))

        if decision.tenant_id not in set(scope["tenant_ids"]):
            return _decision(decision, allowed=False, reason="tenant_not_allowlisted")
        if ctx.project not in set(scope["projects"]):
            return _decision(decision, allowed=False, reason="project_not_allowlisted")
        if not profile_key or profile_key not in set(scope["profile_keys"]):
            return _decision(decision, allowed=False, reason="profile_not_allowlisted")
        if not knowledge_ids or not set(knowledge_ids).issubset(set(scope["knowledge_ids"])):
            return _decision(decision, allowed=False, reason="knowledge_not_allowlisted")

        for mapping in mappings:
            if mapping.project and mapping.project != ctx.project:
                return _decision(decision, allowed=False, reason="mapping_project_mismatch")
            if mapping.profiles and profile_key not in mapping.profiles:
                return _decision(decision, allowed=False, reason="mapping_profile_mismatch")

        return _decision(decision, allowed=True, reason="allowlisted")


def _default_state(*, reason: str = "") -> dict[str, Any]:
    return {
        "state_version": ROLLOUT_STATE_VERSION,
        "enabled": False,
        "global_kill_switch": False,
        "active_scope": _normalize_scope({}),
        "previous_active": None,
        "requests": [],
        "last_action": "default_closed",
        "last_reason": reason or "rollout defaults to disabled",
        "updated_at": _now(),
    }


def _normalize_state(raw: dict[str, Any]) -> dict[str, Any]:
    state = _default_state()
    if isinstance(raw, dict):
        state.update({key: value for key, value in raw.items() if key in state})
    state["state_version"] = int(state.get("state_version") or ROLLOUT_STATE_VERSION)
    state["enabled"] = bool(state.get("enabled", False))
    state["global_kill_switch"] = bool(state.get("global_kill_switch", False))
    state["active_scope"] = _normalize_scope(state.get("active_scope") or {})
    if state.get("previous_active"):
        previous = dict(state["previous_active"])
        previous["active_scope"] = _normalize_scope(previous.get("active_scope") or {})
        state["previous_active"] = previous
    state["requests"] = [_normalize_request(item) for item in state.get("requests") or [] if isinstance(item, dict)]
    state["last_action"] = str(state.get("last_action") or "default_closed")
    state["last_reason"] = str(state.get("last_reason") or "")
    state["updated_at"] = str(state.get("updated_at") or _now())
    return state


def _normalize_request(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(raw)
    out["request_id"] = str(out.get("request_id") or uuid.uuid4())
    out["status"] = str(out.get("status") or "pending")
    out["scope"] = _normalize_scope(out.get("scope") or {})
    return out


def _normalize_scope(raw: dict[str, Any]) -> dict[str, list[str]]:
    raw = dict(raw or {})
    return {
        "tenant_ids": _string_list(raw.get("tenant_ids") or raw.get("tenants")),
        "projects": _string_list(raw.get("projects")),
        "profile_keys": _string_list(raw.get("profile_keys") or raw.get("profiles")),
        "knowledge_ids": _string_list(raw.get("knowledge_ids") or raw.get("knowledge")),
    }


def _safe_request(request: dict[str, Any] | None) -> dict[str, Any] | None:
    if not request:
        return None
    allowed = {
        "request_id",
        "status",
        "scope",
        "requested_by",
        "requested_at",
        "approved_by",
        "approved_at",
        "rejected_by",
        "rejected_at",
        "enabled_by",
        "enabled_at",
        "reason",
        "ticket",
        "approval_reason",
        "reject_reason",
        "enable_reason",
    }
    return {key: copy.deepcopy(value) for key, value in request.items() if key in allowed}


def _find_request(state: dict[str, Any], request_id: str) -> dict[str, Any] | None:
    for request in state.get("requests") or []:
        if request.get("request_id") == request_id:
            return request
    return None


def _with_last_action(state: dict[str, Any], action: str, reason: str) -> dict[str, Any]:
    state["last_action"] = action
    state["last_reason"] = str(reason or "")
    state["updated_at"] = _now()
    return state


def _decision(decision: RagRolloutDecision, *, allowed: bool, reason: str) -> RagRolloutDecision:
    return RagRolloutDecision(
        allowed=allowed,
        reason=reason,
        provider=decision.provider,
        tenant_id=decision.tenant_id,
        project=decision.project,
        profile_key=decision.profile_key,
        knowledge_ids=decision.knowledge_ids,
        global_kill_switch=decision.global_kill_switch,
        rollout_enabled=decision.rollout_enabled,
    )


def _string_list(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        return [value] if value else []
    try:
        return [str(item) for item in value if item not in (None, "")]
    except TypeError:
        return [str(value)]


def _is_file_center_runtime_mapping(mapping: KnowledgeMapping) -> bool:
    schema = mapping.metadata_schema or {}
    return (
        str(schema.get("managed_by") or "") == FILE_CENTER_MANAGED_BY
        and str(schema.get("source") or "") == "file_center_runtime"
    )


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_path_label(path: Path) -> str:
    text = str(path)
    return text.replace("\\", "/")
