from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from vango_harness.context import Identity, RunContext, TenantContext

from app.config.versioned import DOMAIN_RAG_KNOWLEDGE, VersionedConfigStore, build_versioned_config_store

from .provider import KnowledgeMapping, mapping_from_config
from .readiness import REQUIRED_METADATA_KEYS


KNOWLEDGE_REGISTRY_STATE_VERSION = 1
DEFAULT_KNOWLEDGE_REGISTRY_STATE_FILE = "data/knowledge_registry_state.json"
ALLOWED_PROVIDER = "ragflow"
RUNTIME_LIFECYCLE_STATUSES = {"ready_for_gray", "gray", "production"}
GRAY_OR_PRODUCTION_STATUSES = {"gray", "production"}
ROLLOUT_READY_STATUSES = {"ready_for_gray", "gray", "enabled", "production"}


@dataclass(frozen=True)
class KnowledgeRegistryRecord:
    knowledge_id: str
    provider: str
    provider_dataset_ids: tuple[str, ...] = ()
    provider_document_ids: tuple[str, ...] = ()
    project: str = ""
    profile_keys: tuple[str, ...] = ()
    tenant_ids: tuple[str, ...] = ()
    data_scopes: tuple[str, ...] = ()
    sensitivity: str = ""
    embedding_model: str = ""
    embedding_dim: int | None = None
    metadata_schema: dict[str, Any] = field(default_factory=dict)
    eval_status: str = "missing"
    eval: dict[str, Any] = field(default_factory=dict)
    rollout_status: str = "not_requested"
    rollout: dict[str, Any] = field(default_factory=dict)
    owner: str = ""
    lifecycle_status: str = "draft"
    provider_lifecycle: dict[str, Any] = field(default_factory=dict)
    metadata_quality: dict[str, Any] = field(default_factory=dict)
    display_name: str = ""
    description: str = ""
    deep_link: str = ""
    enabled: bool = True
    source: str = "config"
    version: int = 0
    disabled_reason: str = ""

    def gates(self) -> dict[str, Any]:
        quality = assess_metadata_quality(self.metadata_schema, self.metadata_quality, self.sensitivity)
        dataset_mapped = bool(self.provider_dataset_ids or self.provider_document_ids)
        provider_allowed = self.provider == ALLOWED_PROVIDER
        eval_passed = self.eval_status == "passed"
        rollout_ready = self.rollout_status in ROLLOUT_READY_STATUSES
        lifecycle_runtime = self.lifecycle_status in RUNTIME_LIFECYCLE_STATUSES
        lifecycle_gray_or_prod = self.lifecycle_status in GRAY_OR_PRODUCTION_STATUSES
        gray_production_gate = (
            not lifecycle_gray_or_prod
            or (quality["metadata_schema_complete"] and eval_passed and rollout_ready)
        )
        return {
            "enabled": bool(self.enabled),
            "single_provider_only": provider_allowed,
            "provider_allowed": provider_allowed,
            "dataset_or_document_mapped": dataset_mapped,
            "metadata_schema_complete": quality["metadata_schema_complete"],
            "eval_passed": eval_passed,
            "rollout_ready": rollout_ready,
            "lifecycle_runtime_ready": lifecycle_runtime,
            "gray_production_requires_metadata_eval_rollout": gray_production_gate,
            "ragflow_dataset_not_final_authz": True,
            "frontend_secret_visible": False,
        } | quality

    def effective_disabled_reason(self) -> str:
        if self.disabled_reason:
            return self.disabled_reason
        gates = self.gates()
        if not gates["enabled"]:
            return "disabled"
        if not gates["provider_allowed"]:
            return "provider_not_allowed_p1_2"
        if not gates["dataset_or_document_mapped"]:
            return "dataset_mapping_missing"
        if not gates["metadata_schema_complete"]:
            return "metadata_schema_incomplete"
        if not gates["eval_passed"]:
            return "eval_not_passed"
        if not gates["rollout_ready"]:
            return "rollout_evidence_missing"
        if not gates["lifecycle_runtime_ready"]:
            return "lifecycle_not_runtime_ready"
        if not gates["gray_production_requires_metadata_eval_rollout"]:
            return "gray_production_gate_failed"
        return ""

    def runtime_enabled(self) -> bool:
        return self.effective_disabled_reason() == ""

    def to_mapping(self) -> KnowledgeMapping:
        return KnowledgeMapping(
            knowledge_id=self.knowledge_id,
            provider=self.provider,
            dataset_ids=self.provider_dataset_ids,
            document_ids=self.provider_document_ids,
            project=self.project,
            profiles=self.profile_keys,
            enabled=self.runtime_enabled(),
            display_name=self.display_name or self.knowledge_id,
            description=self.description,
            acl_required=True,
            embedding_model=self.embedding_model,
            embedding_dim=self.embedding_dim,
            status=self.lifecycle_status,
            deep_link=self.deep_link,
            metadata_schema=self.metadata_schema,
            tenant_ids=self.tenant_ids,
            data_scopes=self.data_scopes,
            sensitivity=self.sensitivity,
            owner=self.owner,
            lifecycle_status=self.lifecycle_status,
            eval_status=self.eval_status,
            rollout_status=self.rollout_status,
            metadata_quality=self.gates(),
            provider_lifecycle=self.provider_lifecycle,
            disabled_reason=self.effective_disabled_reason(),
        )

    def to_status(
        self,
        *,
        identity: Identity | None = None,
        tenant: TenantContext | None = None,
        profile_key: str | None = None,
        include_private: bool = False,
    ) -> dict[str, Any]:
        authz = explain_access(self, identity=identity, tenant=tenant, profile_key=profile_key)
        gates = self.gates()
        return {
            "knowledge_id": self.knowledge_id,
            "provider": self.provider,
            "provider_dataset_count": len(self.provider_dataset_ids),
            "provider_document_count": len(self.provider_document_ids),
            "project": self.project,
            "profile_keys": list(self.profile_keys),
            "tenant_ids": list(self.tenant_ids),
            "data_scopes": list(self.data_scopes),
            "sensitivity": self.sensitivity,
            "embedding_model": self.embedding_model,
            "embedding_dim": self.embedding_dim,
            "metadata_schema": self.metadata_schema,
            "metadata_quality": gates,
            "eval_status": self.eval_status,
            "eval": _safe_nested(self.eval),
            "rollout_status": self.rollout_status,
            "rollout": _safe_nested(self.rollout),
            "owner": self.owner,
            "lifecycle_status": self.lifecycle_status,
            "provider_lifecycle": _safe_nested(self.provider_lifecycle),
            "display_name": self.display_name or self.knowledge_id,
            "description": self.description,
            "deep_link": self.deep_link,
            "enabled": bool(self.enabled),
            "runtime_enabled": self.runtime_enabled(),
            "disabled_reason": self.effective_disabled_reason(),
            "source": self.source,
            "version": self.version,
            "authorization": authz,
            "requirements": {
                "ragflow_dataset_is_not_final_authorization": True,
                "vangoagent_tenant_project_profile_data_scope_is_final_authorization": True,
                "metadata_eval_rollout_required_for_gray_or_production": True,
                "multiple_provider_federation_allowed": False,
                "ragflow_chat_completion_allowed": False,
            },
            **({"provider_dataset_ids": list(self.provider_dataset_ids), "provider_document_ids": list(self.provider_document_ids)} if include_private else {}),
        }


class KnowledgeRegistryStore:
    def __init__(
        self,
        config: dict[str, Any] | None = None,
        path: str | Path = DEFAULT_KNOWLEDGE_REGISTRY_STATE_FILE,
        *,
        config_store: Any | None = None,
    ):
        self.config = dict(config or {})
        self.path = Path(path)
        self.config_store = config_store

    @classmethod
    def from_config(cls, config: dict[str, Any] | None, *, config_store: Any | None = None) -> "KnowledgeRegistryStore":
        root = dict(config or {})
        rag = dict(root.get("rag") or root)
        registry_cfg = dict(rag.get("registry") or {})
        return cls(root, registry_cfg.get("state_file") or DEFAULT_KNOWLEDGE_REGISTRY_STATE_FILE, config_store=config_store)

    def read(self) -> dict[str, Any]:
        active = self._versioned_active_state()
        if active is not None:
            return active
        return self.file_state()

    def bootstrap_state(self) -> dict[str, Any]:
        return _default_state(self._bootstrap_records(), reason="bootstrap_config")

    def file_state(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                return _normalize_state(raw, self._bootstrap_records())
            except (OSError, json.JSONDecodeError):
                pass
        return self.bootstrap_state()

    def records(self) -> list[KnowledgeRegistryRecord]:
        state = self.read()
        return [_record_from_raw(knowledge_id, raw) for knowledge_id, raw in state["records"].items()]

    def list_status(
        self,
        *,
        identity: Identity | None = None,
        tenant: TenantContext | None = None,
        project: str | None = None,
        profile_key: str | None = None,
        include_private: bool = False,
    ) -> dict[str, Any]:
        records = self.records()
        if project:
            records = [item for item in records if not item.project or item.project == project]
        if profile_key:
            records = [item for item in records if not item.profile_keys or profile_key in item.profile_keys]
        # Query filtering is the authorization boundary.  Never return a row
        # with a denied flag and leave the caller to hide it: that would expose
        # knowledge existence, provider, and dataset metadata.
        if identity is not None or tenant is not None:
            records = [
                item
                for item in records
                if explain_access(item, identity=identity, tenant=tenant, profile_key=profile_key).get("allowed")
            ]
        rows = [
            item.to_status(identity=identity, tenant=tenant, profile_key=profile_key, include_private=include_private)
            for item in records
        ]
        return {
            "data": rows,
            "summary": {
                "total": len(rows),
                "runtime_enabled": sum(1 for row in rows if row.get("runtime_enabled")),
                "disabled": sum(1 for row in rows if row.get("disabled_reason")),
                "eval_passed": sum(1 for row in rows if row.get("eval_status") == "passed"),
                "metadata_complete": sum(1 for row in rows if row.get("metadata_quality", {}).get("metadata_schema_complete")),
                "gray_or_production": sum(1 for row in rows if row.get("lifecycle_status") in GRAY_OR_PRODUCTION_STATUSES),
                "ragflow_count": sum(1 for row in rows if row.get("provider") == ALLOWED_PROVIDER),
            },
            "state": self.safe_state_summary(),
        }

    def get(self, knowledge_id: str) -> KnowledgeRegistryRecord | None:
        for record in self.records():
            if record.knowledge_id == knowledge_id:
                return record
        return None

    def runtime_mappings(self) -> list[KnowledgeMapping]:
        return [record.to_mapping() for record in self.records() if record.runtime_enabled()]

    def profile_knowledge_ids(
        self,
        *,
        project: str,
        profile_key: str,
        identity: Identity | None = None,
        tenant: TenantContext | None = None,
        require_runtime: bool = True,
    ) -> tuple[str, ...]:
        # Runtime RAG selection must carry an authenticated caller scope.  A
        # profile declaration is never itself an authorization grant.
        if identity is None or tenant is None:
            return ()
        out: list[str] = []
        for record in self.records():
            if record.project and record.project != project:
                continue
            if record.profile_keys and profile_key not in record.profile_keys:
                continue
            if require_runtime and not record.runtime_enabled():
                continue
            access = explain_access(
                record,
                identity=identity,
                tenant=tenant,
                profile_key=profile_key,
                enforce_runtime=require_runtime,
            )
            if not access["allowed"]:
                continue
            out.append(record.knowledge_id)
        return tuple(out)

    def safe_state_summary(self) -> dict[str, Any]:
        state = self.read()
        return {
            "state_version": state["state_version"],
            "version": state["version"],
            "last_action": state["last_action"],
            "last_reason": state["last_reason"],
            "updated_at": state["updated_at"],
            "state_file": _safe_path_label(self.path),
            "history_count": len(state.get("history") or []),
            "source": state.get("source") or "state_file_or_bootstrap",
        }

    def update_record(self, knowledge_id: str, patch: dict[str, Any], *, actor: str, reason: str = "") -> dict[str, Any]:
        state = self.read()
        records = copy.deepcopy(state["records"])
        current = records.get(knowledge_id)
        if current is None:
            current = {"knowledge_id": knowledge_id, "provider": ALLOWED_PROVIDER, "enabled": False, "lifecycle_status": "draft"}
        previous_state = _state_snapshot(state, "before_update")
        updated = _deep_merge(current, _safe_patch(patch))
        updated["knowledge_id"] = knowledge_id
        updated["source"] = "registry"
        updated["version"] = int(state.get("version") or 0) + 1
        record = _record_from_raw(knowledge_id, updated)
        records[knowledge_id] = _record_to_raw(record)
        state["history"].append(previous_state)
        state["records"] = records
        state["version"] = record.version
        state["last_action"] = "knowledge_registry_updated"
        state["last_reason"] = reason or "registry updated"
        state["updated_at"] = _now()
        state["updated_by"] = actor
        self._write(state)
        return record.to_status(include_private=True)

    def rollback(self, *, actor: str, version: int | None = None, reason: str = "") -> dict[str, Any]:
        state = self.read()
        history = list(state.get("history") or [])
        if not history:
            raise ValueError("knowledge_registry_history_empty")
        selected = None
        if version is not None:
            for item in reversed(history):
                if int(item.get("version") or 0) == int(version):
                    selected = item
                    break
        else:
            selected = history[-1]
        if selected is None:
            raise ValueError("knowledge_registry_version_not_found")
        current_snapshot = _state_snapshot(state, "before_rollback")
        restored = {
            **state,
            "records": copy.deepcopy(selected.get("records") or {}),
            "version": int(selected.get("version") or 0),
            "history": history + [current_snapshot],
            "last_action": "knowledge_registry_rollback",
            "last_reason": reason or "registry rollback",
            "updated_at": _now(),
            "updated_by": actor,
        }
        self._write(restored)
        return self.safe_state_summary()

    def _write(self, state: dict[str, Any]) -> None:
        state = _normalize_state(state, self._bootstrap_records())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _bootstrap_records(self) -> dict[str, dict[str, Any]]:
        root = dict(self.config or {})
        rag = dict(root.get("rag") or root)
        knowledge = dict(rag.get("knowledge") or {})
        records: dict[str, dict[str, Any]] = {}
        for knowledge_id, raw in knowledge.items():
            if not isinstance(raw, dict):
                continue
            record = _record_from_raw(str(knowledge_id), _raw_from_config(str(knowledge_id), raw, root))
            records[record.knowledge_id] = _record_to_raw(record)
        return records

    def _versioned_active_state(self) -> dict[str, Any] | None:
        root = dict(self.config or {})
        if not VersionedConfigStore.is_configured(root):
            return None
        store = self.config_store or build_versioned_config_store(root)
        payload = store.active_payload(DOMAIN_RAG_KNOWLEDGE)
        if not isinstance(payload, dict):
            return None
        state = _normalize_state(payload, self._bootstrap_records())
        state["source"] = "versioned_config_db"
        state["state_file"] = _safe_path_label(self.path)
        return state


def assess_metadata_quality(
    metadata_schema: dict[str, Any],
    metadata_quality: dict[str, Any] | None = None,
    sensitivity: str = "",
) -> dict[str, Any]:
    metadata_quality = dict(metadata_quality or {})
    required = set((metadata_schema or {}).get("required") or ())
    missing = [key for key in REQUIRED_METADATA_KEYS if key not in required]
    invalid_value_count = int(metadata_quality.get("invalid_value_count") or 0)
    stale_doc_version_count = int(metadata_quality.get("stale_doc_version_count") or 0)
    source_id_duplicate_count = int(metadata_quality.get("source_id_duplicate_count") or 0)
    sensitivity_missing_count = int(metadata_quality.get("sensitivity_missing_count") or (0 if sensitivity else 1))
    return {
        "required_metadata_keys": list(REQUIRED_METADATA_KEYS),
        "missing_required_metadata": missing,
        "metadata_schema_complete": not missing,
        "required_key_coverage": 1.0 if not missing else round((len(REQUIRED_METADATA_KEYS) - len(missing)) / len(REQUIRED_METADATA_KEYS), 4),
        "invalid_value_count": invalid_value_count,
        "stale_doc_version_count": stale_doc_version_count,
        "sensitivity_missing_count": sensitivity_missing_count,
        "source_id_duplicate_count": source_id_duplicate_count,
        "metadata_quality_passed": not missing and invalid_value_count == 0 and stale_doc_version_count == 0 and sensitivity_missing_count == 0 and source_id_duplicate_count == 0,
    }


def explain_access(
    record: KnowledgeRegistryRecord,
    *,
    identity: Identity | None = None,
    tenant: TenantContext | None = None,
    profile_key: str | None = None,
    enforce_runtime: bool = True,
) -> dict[str, Any]:
    if identity is None or tenant is None:
        return {
            "allowed": False,
            "reasons": ["caller_scope_missing"],
            "tenant_id": "",
            "data_scope": "",
            "profile_key": profile_key or "",
            "final_authority": "vangoagent_yudao_rbac_rls",
            "provider_dataset_authority": False,
        }
    tenant_id = tenant.tenant_id
    data_scope = str((identity.attrs or {}).get("data_scope") or "") if identity is not None else ""
    reasons: list[str] = []
    allowed = True
    if record.tenant_ids and str(tenant_id or "") not in record.tenant_ids:
        allowed = False
        reasons.append("tenant_not_bound")
    if record.profile_keys and profile_key and profile_key not in record.profile_keys:
        allowed = False
        reasons.append("profile_not_bound")
    if record.data_scopes and data_scope and data_scope not in record.data_scopes:
        allowed = False
        reasons.append("data_scope_not_bound")
    if record.data_scopes and not data_scope:
        allowed = False
        reasons.append("data_scope_missing")
    if record.project:
        permissions = set(identity.permissions or [])
        if "*" not in permissions and not any(str(code).startswith(f"agent:{record.project}:") for code in permissions):
            allowed = False
            reasons.append("project_permission_missing")
    disabled_reason = record.effective_disabled_reason()
    if enforce_runtime and disabled_reason:
        allowed = False
        reasons.append(disabled_reason)
    return {
        "allowed": allowed,
        "reasons": reasons or ["allowed"],
        "tenant_id": str(tenant_id or ""),
        "data_scope": data_scope,
        "profile_key": profile_key or "",
        "final_authority": "vangoagent_yudao_rbac_rls",
        "provider_dataset_authority": False,
    }


def filter_mappings_for_context(
    mappings: list[KnowledgeMapping],
    ctx: RunContext,
) -> tuple[list[KnowledgeMapping], list[dict[str, Any]]]:
    allowed: list[KnowledgeMapping] = []
    denied: list[dict[str, Any]] = []
    profile_key = str(ctx.state.get("agent_profile") or ctx.state.get("profile_key") or "")
    for mapping in mappings:
        reason = mapping_context_denial(mapping, ctx, profile_key=profile_key)
        if reason:
            denied.append({"knowledge_id": mapping.knowledge_id, "reason": reason})
        else:
            allowed.append(mapping)
    return allowed, denied


def mapping_context_denial(mapping: KnowledgeMapping, ctx: RunContext, *, profile_key: str | None = None) -> str:
    profile_key = profile_key or str(ctx.state.get("agent_profile") or ctx.state.get("profile_key") or "")
    if not ctx.tenant_id or ctx.identity is None or not ctx.project:
        return "caller_scope_missing"
    if mapping.disabled_reason:
        return str(mapping.disabled_reason)
    if mapping.tenant_ids and ctx.tenant_id not in mapping.tenant_ids:
        return "tenant_not_bound"
    data_scope = str(ctx.identity.attrs.get("data_scope") or "")
    if mapping.data_scopes and not data_scope:
        return "data_scope_missing"
    if mapping.data_scopes and data_scope not in mapping.data_scopes:
        return "data_scope_not_bound"
    if mapping.project and mapping.project != ctx.project:
        return "project_not_bound"
    if mapping.profiles and profile_key and profile_key not in mapping.profiles:
        return "profile_not_bound"
    return ""


def profile_knowledge_ids_from_config(config: dict[str, Any], *, project: str, profile_key: str) -> tuple[str, ...]:
    return KnowledgeRegistryStore.from_config(config).profile_knowledge_ids(project=project, profile_key=profile_key)


def _default_state(records: dict[str, dict[str, Any]], *, reason: str = "") -> dict[str, Any]:
    return {
        "state_version": KNOWLEDGE_REGISTRY_STATE_VERSION,
        "version": 0,
        "records": copy.deepcopy(records),
        "history": [],
        "last_action": "bootstrap_config",
        "last_reason": reason or "bootstrap config registry",
        "updated_at": _now(),
    }


def _normalize_state(raw: dict[str, Any], bootstrap_records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    state = _default_state(bootstrap_records)
    if isinstance(raw, dict):
        state.update({key: value for key, value in raw.items() if key in state or key in {"updated_by"}})
    records = dict(state.get("records") or {})
    if not records:
        records = copy.deepcopy(bootstrap_records)
    normalized_records = {}
    for knowledge_id, record in records.items():
        normalized_records[str(knowledge_id)] = _record_to_raw(_record_from_raw(str(knowledge_id), record))
    state["records"] = normalized_records
    state["state_version"] = int(state.get("state_version") or KNOWLEDGE_REGISTRY_STATE_VERSION)
    state["version"] = int(state.get("version") or 0)
    state["history"] = [item for item in state.get("history") or [] if isinstance(item, dict)]
    state["last_action"] = str(state.get("last_action") or "bootstrap_config")
    state["last_reason"] = str(state.get("last_reason") or "")
    state["updated_at"] = str(state.get("updated_at") or _now())
    return state


def _raw_from_config(knowledge_id: str, raw: dict[str, Any], root_config: dict[str, Any]) -> dict[str, Any]:
    mapping = mapping_from_config(knowledge_id, raw)
    yudao_tenant = ((root_config.get("yudao") or {}).get("tenant_id") or "")
    return {
        **raw,
        "knowledge_id": knowledge_id,
        "provider": mapping.provider,
        "provider_dataset_ids": list(mapping.dataset_ids),
        "provider_document_ids": list(mapping.document_ids),
        "project": mapping.project,
        "profile_keys": list(mapping.profiles),
        "tenant_ids": _list(raw.get("tenant_ids") or raw.get("tenants") or ([] if not yudao_tenant else [str(yudao_tenant)])),
        "data_scopes": _list(raw.get("data_scopes") or raw.get("yudao_data_scopes") or ()),
        "sensitivity": str(raw.get("sensitivity") or ""),
        "embedding_model": mapping.embedding_model,
        "embedding_dim": mapping.embedding_dim,
        "metadata_schema": mapping.metadata_schema,
        "eval_status": str(raw.get("eval_status") or (raw.get("eval") or {}).get("status") or "missing"),
        "eval": dict(raw.get("eval") or {}),
        "rollout_status": str(raw.get("rollout_status") or (raw.get("rollout") or {}).get("status") or "not_requested"),
        "rollout": dict(raw.get("rollout") or {}),
        "owner": str(raw.get("owner") or ""),
        "lifecycle_status": str(raw.get("lifecycle_status") or raw.get("status") or "draft"),
        "provider_lifecycle": dict(raw.get("provider_lifecycle") or {}),
        "metadata_quality": dict(raw.get("metadata_quality") or {}),
        "display_name": mapping.display_name,
        "description": mapping.description,
        "deep_link": mapping.deep_link,
        "enabled": bool(raw.get("enabled", True)),
        "source": "config",
    }


def _record_from_raw(knowledge_id: str, raw: dict[str, Any]) -> KnowledgeRegistryRecord:
    raw = dict(raw or {})
    return KnowledgeRegistryRecord(
        knowledge_id=str(raw.get("knowledge_id") or knowledge_id),
        provider=str(raw.get("provider") or ALLOWED_PROVIDER),
        provider_dataset_ids=_tuple(raw.get("provider_dataset_ids") or raw.get("dataset_ids") or raw.get("dataset_id")),
        provider_document_ids=_tuple(raw.get("provider_document_ids") or raw.get("document_ids") or raw.get("document_id")),
        project=str(raw.get("project") or ""),
        profile_keys=_tuple(raw.get("profile_keys") or raw.get("profiles")),
        tenant_ids=_tuple(raw.get("tenant_ids") or raw.get("tenants")),
        data_scopes=_tuple(raw.get("data_scopes") or raw.get("yudao_data_scopes")),
        sensitivity=str(raw.get("sensitivity") or ""),
        embedding_model=str(raw.get("embedding_model") or ""),
        embedding_dim=_int_or_none(raw.get("embedding_dim")),
        metadata_schema=dict(raw.get("metadata_schema") or {}),
        eval_status=str(raw.get("eval_status") or (raw.get("eval") or {}).get("status") or "missing"),
        eval=dict(raw.get("eval") or {}),
        rollout_status=str(raw.get("rollout_status") or (raw.get("rollout") or {}).get("status") or "not_requested"),
        rollout=dict(raw.get("rollout") or {}),
        owner=str(raw.get("owner") or ""),
        lifecycle_status=str(raw.get("lifecycle_status") or raw.get("status") or "draft"),
        provider_lifecycle=dict(raw.get("provider_lifecycle") or {}),
        metadata_quality=dict(raw.get("metadata_quality") or {}),
        display_name=str(raw.get("display_name") or raw.get("name") or knowledge_id),
        description=str(raw.get("description") or ""),
        deep_link=str(raw.get("deep_link") or ""),
        enabled=bool(raw.get("enabled", True)),
        source=str(raw.get("source") or "config"),
        version=int(raw.get("version") or 0),
        disabled_reason=str(raw.get("disabled_reason") or ""),
    )


def _record_to_raw(record: KnowledgeRegistryRecord) -> dict[str, Any]:
    return {
        "knowledge_id": record.knowledge_id,
        "provider": record.provider,
        "provider_dataset_ids": list(record.provider_dataset_ids),
        "provider_document_ids": list(record.provider_document_ids),
        "project": record.project,
        "profile_keys": list(record.profile_keys),
        "tenant_ids": list(record.tenant_ids),
        "data_scopes": list(record.data_scopes),
        "sensitivity": record.sensitivity,
        "embedding_model": record.embedding_model,
        "embedding_dim": record.embedding_dim,
        "metadata_schema": record.metadata_schema,
        "eval_status": record.eval_status,
        "eval": record.eval,
        "rollout_status": record.rollout_status,
        "rollout": record.rollout,
        "owner": record.owner,
        "lifecycle_status": record.lifecycle_status,
        "provider_lifecycle": record.provider_lifecycle,
        "metadata_quality": record.metadata_quality,
        "display_name": record.display_name,
        "description": record.description,
        "deep_link": record.deep_link,
        "enabled": record.enabled,
        "source": record.source,
        "version": record.version,
        "disabled_reason": record.disabled_reason,
    }


def _state_snapshot(state: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "version": int(state.get("version") or 0),
        "records": copy.deepcopy(state.get("records") or {}),
        "reason": reason,
        "created_at": _now(),
    }


def _safe_patch(patch: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "provider",
        "provider_dataset_ids",
        "provider_document_ids",
        "project",
        "profile_keys",
        "tenant_ids",
        "data_scopes",
        "sensitivity",
        "embedding_model",
        "embedding_dim",
        "metadata_schema",
        "eval_status",
        "eval",
        "rollout_status",
        "rollout",
        "owner",
        "lifecycle_status",
        "provider_lifecycle",
        "metadata_quality",
        "display_name",
        "description",
        "deep_link",
        "enabled",
        "disabled_reason",
    }
    return {key: copy.deepcopy(value) for key, value in (patch or {}).items() if key in allowed}


def _deep_merge(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(left)
    for key, value in right.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _safe_nested(value: dict[str, Any]) -> dict[str, Any]:
    blocked_keys = {"api_key", "token", "authorization", "secret", "password"}
    out: dict[str, Any] = {}
    for key, item in (value or {}).items():
        if str(key).lower() in blocked_keys:
            out[key] = "<redacted>"
        elif isinstance(item, dict):
            out[key] = _safe_nested(item)
        elif isinstance(item, list):
            out[key] = [_safe_nested(v) if isinstance(v, dict) else v for v in item]
        else:
            out[key] = item
    return out


def _tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(item) for item in value if item not in (None, ""))


def _list(value: Any) -> list[str]:
    return list(_tuple(value))


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_path_label(path: Path) -> str:
    return str(path).replace("\\", "/")
