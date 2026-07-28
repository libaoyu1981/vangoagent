"""VangoAgent（凡果企业级智能体平台）网关。

提供：
  GET  /health        健康检查
  POST /v1/chat       SSE 流式对话（内网 H5 直连）

身份：P0 从请求体取 user_id（演示）；P1 接 OIDC/JWT 由网关鉴权层填 identity。
公有云 IM connector 一律不做（蓝图 §5.3：全要出公网）。
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import sqlite3
import logging
import os
import shutil
import tempfile
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

from app.gateway.secret_status import collect_secret_status
from app.gateway.auth.yudao import YudaoAuth
from app.gateway.upload import extract_text
from app.gateway.workspace_api import (
    create_workspace_router,
    workspace_error_response,
)

from pathlib import Path
import casbin

from vango_harness.config import load_config
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    WorkspaceBindingError,
    record_workspace_binding_rejection,
    workspace_binding_metrics_snapshot,
)
from vango_harness.budget.policy import BUDGET_POLICY_STATE_KEY, BudgetPolicy
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role, ToolCall
from vango_harness.middleware.audit import AuditMiddleware
from vango_harness.middleware.approval import ApprovalMiddleware
from vango_harness.middleware.base import Pipeline
from vango_harness.middleware.budget import BudgetMiddleware
from vango_harness.middleware.compaction import CompactionMiddleware
from vango_harness.middleware.context_inject import ContextInjectMiddleware
from vango_harness.middleware.model_observability import ModelObservabilityMiddleware
from vango_harness.middleware.rbac import RBACMiddleware
from vango_harness.middleware.sandbox import SandboxMiddleware
from vango_harness.middleware.skill_activation import SkillActivationMiddleware
from vango_harness.middleware.tool_governance import ToolGovernanceMiddleware
from vango_harness.middleware.workspace_binding import (
    WorkspaceBindingIntegrityMiddleware,
)
from vango_harness.models.registry import (
    get_embedding,
    get_model,
    init_embeddings,
    init_models,
)
from vango_harness.observability.logging import configure_logging
from vango_harness.router.intent import route
from vango_harness.run_events import SINK_STATE_KEY, USAGE_LEDGER_STATE_KEY, record_run_event, with_event_meta
from vango_harness.secrets.ref import parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver
from vango_harness.extensions import ExtensionPackageRegistry
from vango_harness.skills.registry import visible_skills
from vango_harness.skills.store import SkillStore
from vango_harness.skills.installer import export_skill_to_archive
from vango_harness.skills.supply_chain import SkillSupplyChainStore
from vango_harness.subagents.executor import SubagentExecutor
from vango_harness.tools.base import ToolRegistry
from vango_harness.tools.artifacts import normalize_artifact_path, resolve_declared_artifact
from vango_harness.tools.builtins.task import TaskTool
from vango_harness.tools.builtins.activate_skill import ActivateSkillTool
from vango_harness.tools.background_jobs import BACKGROUND_JOBS, summarize_job_events
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool
from app.gateway.history import history_to_messages
from app.gateway.server_datetime import (
    ServerDatetimeTool,
    needs_server_datetime,
    runtime_datetime_context,
    server_datetime_payload,
)
from app.gateway.run_access import RUN_WINDOW_MAX, RunAccessDescriptor, content_access_policy, fixed_window
from app.gateway.automation_im_safety import (
    command_controls,
    global_kill_switch_gate,
    public_operation,
    require_project_selector,
)
from app.gateway.tenant import TenantPolicyError, is_real_or_production, tenant_context_from_identity, validate_rls_startup_policy
from app.gateway.control_plane_safety import (
    RepositoryCapabilityError,
    ScopeResolutionError,
    bounded_limit,
    require_repository_capability,
    resolve_project_scope,
)
from app.gateway.agent_profiles import build_agent_profiles, get_agent_profile, list_agent_profiles
from app.gateway.tool_catalog import list_tool_catalog
from app.gateway.tool_permissions import build_tool_permissions
from app.edition import (
    EDITION_NAME,
    EDITION_REPAIR_PATHS,
    EDITION_STATUS_COMPATIBILITY_PATHS,
    EditionDeniedError,
    EditionMiddleware,
    EditionService,
    EditionSkillActivationMiddleware,
    feature_for_http_request,
    watch_edition,
)
from app.automation.policy import validate_agent_turn_spec
from app.automation.scheduler import SchedulerProvider
from app.automation.store import AutomationStore
from app.automation.webhook import WebhookVerifier
from app.im.dispatcher import ImDispatcher
from app.im.identity import ImIdentityResolver
from app.im.models import redact_display, validate_channel_enable, validate_channel_spec
from app.im.platforms.feishu import FeishuWebhookVerifier
from app.im.registry import build_default_registry
from app.im.store import ImStore
from app.memory.middleware import MemoryMiddleware
from app.memory.remember_tool import RememberTool
from app.memory.security import dedupe_key, memory_requires_review, scan_memory_content
from app.mcp.manager import McpManager
from app.mcp.registry import load_mcp_config
from app.config.versioned import (
    DOMAIN_HTTP_MCP_BETA_SERVERS,
    DOMAIN_MEMORY_POLICY,
    DOMAIN_RAG_EVAL_THRESHOLDS,
    DOMAIN_RAG_KNOWLEDGE,
    DOMAIN_RAG_ROLLOUT,
    DOMAIN_SANDBOX_NETWORK_EXCEPTIONS,
    DOMAIN_SKILL_SUPPLY_CHAIN_POLICY,
    P1_CLOSE_DOMAINS,
    P1_5_DOMAINS,
    build_versioned_config_store,
)
from app.mcp.live_contract import static_http_mcp_contract
from app.observability.prometheus import CONTENT_TYPE_LATEST, build_metrics_text
from app.observability.retention import build_retention_checkpoint, latest_checkpoint, write_checkpoint
from app.observability.trace_context import TraceContext, context_from_headers
from app.observability.usage_ledger import UsageLedger
from app.observability.evidence import (
    build_observability_summary,
    build_run_evidence,
    evidence_anchor_payload,
    observer_contract,
    public_run_event_descriptor,
    sanitize_payload,
    stable_hash,
)
from app.ops.backup import backup_status, create_backup
from app.persistence.approval_repo import (
    APPROVAL_REQUEST_HASH_VERSION_V2,
    ApprovalSafetyError,
    approval_resolution_hash,
    approval_resolution_hash_v2,
)
from app.persistence.factory import build_persistence, persistence_readiness
from app.persistence.pg_migrations import p1_close_pg_migration_report
from app.p1_close.readiness import build_p1_close_readiness
from app.rag.middleware import RagRetrievalMiddleware, rag_admin_status
from app.rag.ragflow import build_rag_registry
from app.rag.ragflow_ingest import RagFlowIngestionAdapter
from app.rag.file_center import (
    FileCenterConfig,
    FileCenterService,
    FileCenterStore,
    FileValidationError,
    public_asset,
    public_job,
    public_space,
    validate_upload_blob,
)
from app.rag.provider import set_document_policy_checker
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.eval_gate import (
    DEFAULT_EVAL_CASES_PATH,
    DEFAULT_EVAL_GATE_REPORT_PATH,
    DEFAULT_LIVE_EVAL_REPORT_PATH,
    rollout_scope_eval_gate,
    run_eval_gate,
    summarize_records_eval_gate,
    summarize_eval_gate_report,
)
from app.rag.quality import build_online_rag_metrics, build_ragflow_ops_snapshot
from app.rag.rollout import RagRolloutPolicy, RagRolloutStore
from app.projects.base import Project, ProjectRegistry
from app.projects.baixingle.project import BaixingleProject
from app.projects.crm.project import CrmProject
from app.projects.erp.project import ErpProject
from app.projects.mall.project import MallProject
from app.projects.yanchang.yanchang_tools import RecordPlanTool
from app.projects.yanchang.project import YanchangProject
from app.projects.jianyan.project import JianyanProject, resolve_dsn as resolve_jianyan_dsn
from app.projects.yanchang.vision import FIELDS as WB_FIELDS, coerce, is_image, recognize_weighbill, validate
from app.projects.yanchang.yanchang_db import YanchangDB, resolve_dsn
from app.security.script_execution import (
    ScriptExecutionPolicyError,
    resolve_script_execution_enabled,
)
from app.workspaces.bootstrap import build_community_workspace_runtime
from app.workspaces.contracts import ActorContext, WorkspaceControlError
from app.workspaces.state_scope import WorkspaceStateError, require_workspace_state_authority

# app 声明部署/项目必填项（内核 loader 只校验框架级键，保持中立）
CFG = load_config(required=[
    "security.rbac_model", "security.rbac_policy", "security.audit_db",
    "yudao.base_url", "sessions.db",
])
if os.getenv("VANGO_YUDAO_AUTH_MODE"):
    CFG.setdefault("yudao", {})["auth_mode"] = os.getenv("VANGO_YUDAO_AUTH_MODE")
configure_logging(CFG.get("logging", {}).get("level", "INFO"))
logger = logging.getLogger(__name__)
# Product edition policy is resolved before model/embedding initialization.
# Enterprise verification keys remain internal; community builds contain none.
_LICENSE_SERVICE = EditionService.from_config(CFG)
init_models(CFG)
init_embeddings(CFG)
# RLS：real/production 下 unknown data_scope 必须 fail-close，除非显式危险覆盖。
_RLS_ALLOW_UNSCOPED = validate_rls_startup_policy(CFG)
if _RLS_ALLOW_UNSCOPED:
    logger.warning("DANGEROUS RLS: rls_allow_unscoped=true - unknown data_scope will be allowed.")


def _cfg_bool(config: dict, *path: str) -> bool:
    cur: Any = config
    for key in path:
        if not isinstance(cur, dict):
            return False
        cur = cur.get(key)
    if isinstance(cur, str):
        return cur.strip().lower() in {"1", "true", "yes", "on", "approved"}
    return bool(cur)


def _production_or_public_exposure_requested(config: dict) -> bool:
    env = str(config.get("environment") or (config.get("app") or {}).get("environment") or "").strip().lower()
    if env in {"prod", "production"}:
        return True
    exposure_paths = (
        ("deployment", "public_exposure_approved"),
        ("deployment", "production_exposure_approved"),
        ("ingress", "public_exposure_approved"),
        ("ingress", "production_exposure_approved"),
        ("network", "public_exposure_approved"),
        ("p02", "public_exposure_approved"),
        ("p02", "production_exposure_approved"),
    )
    return any(_cfg_bool(config, *path) for path in exposure_paths)


def _cors_origin_violation(origin: str) -> str | None:
    value = str(origin or "").strip()
    lowered = value.lower()
    if not value:
        return "empty_origin"
    if value in {"*", ".*"} or "*" in value:
        return "wildcard_origin"
    if lowered in {"null", "file://"}:
        return "opaque_or_file_origin"
    if not lowered.startswith("https://"):
        return "non_https_origin"
    authority = value[len("https://") :]
    if not authority:
        return "missing_origin_host"
    if any(separator in authority for separator in ("/", "?", "#")):
        return "origin_must_not_include_path"
    return None


def validate_cors_startup_policy(config: dict) -> list[str]:
    """Enforce P02 exact-origin CORS only for explicit production/public exposure."""
    origins = (config.get("cors") or {}).get("origins") or []
    if isinstance(origins, str):
        origins = [origins]
    origins = [str(origin).strip() for origin in origins if str(origin or "").strip()]
    if not _production_or_public_exposure_requested(config):
        return origins
    if not origins:
        raise TenantPolicyError(
            "Refusing to start: production/public exposure requires cors.origins exact https origin allowlist."
        )
    violations = [(origin, _cors_origin_violation(origin)) for origin in origins]
    violations = [(origin, reason) for origin, reason in violations if reason]
    if violations:
        detail = ", ".join(f"{origin or '<empty>'}:{reason}" for origin, reason in violations)
        raise TenantPolicyError(
            "Refusing to start: production/public exposure forbids wildcard, opaque, path-based, or non-https "
            f"CORS origins ({detail})."
        )
    return origins


_CORS_ORIGINS = validate_cors_startup_policy(CFG)
if EDITION_NAME == "community":
    try:
        _CORS_ORIGINS = _LICENSE_SERVICE.validate_cors_origins(_CORS_ORIGINS)
    except ValueError as exc:
        raise TenantPolicyError(f"Refusing to start: {exc}") from exc
try:
    _RUN_SKILL_SCRIPT_ENABLED = resolve_script_execution_enabled(
        CFG,
        environ=os.environ,
        production_or_public=_production_or_public_exposure_requested(CFG),
        community_edition=EDITION_NAME == "community",
    )
except ScriptExecutionPolicyError as exc:
    raise TenantPolicyError(f"Refusing to start: {exc}") from exc

# 项目束：项目特有的工具/技能/提示/词表收进各自 Project，按请求解析装配（不再硬编码 biao）
def _build_effective_runtime_config(base_cfg: dict, store) -> tuple[dict, dict]:
    effective = copy.deepcopy(base_cfg)
    domains: dict[str, dict] = {}
    errors: list[dict] = []
    for domain in sorted(P1_CLOSE_DOMAINS):
        try:
            payload = store.active_payload(domain)
        except Exception as exc:  # noqa: BLE001 - readiness reports safe class/reason only.
            domains[domain] = {
                "source": "unavailable",
                "active": False,
                "error_type": type(exc).__name__,
                "fail_closed": True,
            }
            errors.append({"domain": domain, "error_type": type(exc).__name__, "message": str(exc)[:200]})
            continue
        if isinstance(payload, dict):
            _apply_runtime_domain(effective, domain, payload)
            domains[domain] = {"source": "versioned_config_db", "active": True}
        else:
            domains[domain] = {"source": "bootstrap_config", "active": False}
    state = {
        "schema_version": "p1h-3.runtime-config.v1",
        "generation": 0,
        "last_reload_at": datetime.now().isoformat(timespec="seconds"),
        "last_reload_ok": not errors,
        "store_backend": getattr(store, "backend", "unknown"),
        "domains": domains,
        "errors": errors,
        "hard_rules": {
            "config_yaml_bootstrap_fallback": True,
            "unapproved_active_write_allowed": False,
            "secret_plaintext_allowed_in_snapshot": False,
            "db_failure_policy": "known_active_or_fail_closed",
        },
    }
    return effective, state


def _apply_runtime_domain(effective: dict, domain: str, payload: dict) -> None:
    if domain == DOMAIN_RAG_EVAL_THRESHOLDS:
        rag = effective.setdefault("rag", {})
        if payload.get("default_score_threshold") is not None:
            rag["default_score_threshold"] = payload.get("default_score_threshold")
            rag["score_threshold"] = payload.get("default_score_threshold")
        if payload.get("min_citations") is not None:
            rag["min_citations"] = payload.get("min_citations")
        rag["eval_thresholds"] = copy.deepcopy(payload.get("thresholds") or {})
        return
    if domain == DOMAIN_HTTP_MCP_BETA_SERVERS:
        effective.setdefault("http_mcp", {})["beta_servers_runtime"] = copy.deepcopy(payload)
        return
    if domain == DOMAIN_SKILL_SUPPLY_CHAIN_POLICY:
        supply_chain = effective.setdefault("skills", {}).setdefault("supply_chain", {})
        supply_chain["runtime_policy"] = copy.deepcopy(payload.get("policy") if isinstance(payload.get("policy"), dict) else payload)
        return
    if domain == DOMAIN_SANDBOX_NETWORK_EXCEPTIONS:
        effective.setdefault("sandbox", {})["network_exceptions"] = copy.deepcopy(payload)
        return
    if domain == DOMAIN_MEMORY_POLICY:
        effective.setdefault("memory", {})["policy"] = copy.deepcopy(payload)
        return
    if domain == DOMAIN_RAG_KNOWLEDGE:
        effective.setdefault("rag", {})["knowledge_runtime_source"] = "versioned_config_db"
        return
    if domain == DOMAIN_RAG_ROLLOUT:
        effective.setdefault("rag", {})["rollout_runtime_source"] = "versioned_config_db"


_ROOT = Path(__file__).resolve().parents[2]
_TOOLS_MODE = CFG.get("tools_mode", "inproc")  # host 级：mcp（可移植）| inproc（进程内，默认稳）
_AUTHZ_CFG = CFG.get("authz", {})
_AUTHZ_SOURCE = _AUTHZ_CFG.get("source", "legacy_csv")
_TOOL_PERMISSIONS = build_tool_permissions(_AUTHZ_CFG.get("tool_permissions"))
_AUTHZ_FAIL_CLOSED = _AUTHZ_CFG.get("fail_closed_without_permissions", True)
_PERSISTENCE = build_persistence(CFG)
if is_real_or_production(CFG) and not (CFG.get("security", {}) or {}).get("audit_hmac_secret"):
    raise TenantPolicyError("Refusing to start: real/production requires security.audit_hmac_secret or KMS-backed signing.")
_CONFIG_STORE = build_versioned_config_store(CFG, pg_pool=_PERSISTENCE.pg_pool)
_EFFECTIVE_CFG, _CONFIG_RUNTIME_STATE = _build_effective_runtime_config(CFG, _CONFIG_STORE)
_RUNTIME_DRAINING = False
_BUDGET_POLICY = BudgetPolicy.from_config(_EFFECTIVE_CFG.get("budget", {}))
_AUTOMATION = AutomationStore(_EFFECTIVE_CFG.get("automation", {}).get("db", "data/automation.db"))
_WEBHOOK_VERIFIER = WebhookVerifier(_AUTOMATION)
_SCHEDULER: SchedulerProvider | None = None
_IM = ImStore(_EFFECTIVE_CFG.get("im", {}).get("db", "data/im.db"))
_IM_REGISTRY = build_default_registry()
_FEISHU_IM_VERIFIER = FeishuWebhookVerifier(_IM)
_IM_DISPATCHER: ImDispatcher | None = None
_RAG_REGISTRY = build_rag_registry(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)
_FILE_CENTER_CFG = FileCenterConfig.from_config(_EFFECTIVE_CFG)
_FILE_CENTER_STORE = FileCenterStore(_FILE_CENTER_CFG)
_FILE_CENTER_SERVICE = FileCenterService(
    _FILE_CENTER_STORE,
    RagFlowIngestionAdapter.from_root_config(_EFFECTIVE_CFG),
    config=_FILE_CENTER_CFG,
)
set_document_policy_checker(_FILE_CENTER_STORE.document_filter_reason)
_KNOWLEDGE_REGISTRY = KnowledgeRegistryStore.from_config(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)
_RAG_ROLLOUT = RagRolloutStore.from_config(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)
_PROJECTS = ProjectRegistry(default_key=CFG.get("default_project", "crm"))
_PROJECTS.register(CrmProject(CFG, _ROOT))  # 客户营销（Yudao CRM 传统行业数据演示）
_PROJECTS.register(ErpProject(CFG, _ROOT))  # 企业资源计划（Yudao ERP 传统行业数据演示）
_PROJECTS.register(MallProject(CFG, _ROOT))  # 电商运营（Yudao Mall 传统行业数据演示）
_AGENT_PROFILES = build_agent_profiles(_PROJECTS.all(), CFG)
_AGENT_PROFILES = {
    key: profile
    for key, profile in _AGENT_PROFILES.items()
    if _LICENSE_SERVICE.is_profile_available(key)
}
try:
    _LICENSE_SERVICE.validate_profile_catalog(_AGENT_PROFILES)
except ValueError as exc:
    raise TenantPolicyError(f"Refusing to start: invalid community profile license config: {exc}") from exc
_COMMUNITY_WORKSPACE_RUNTIME = build_community_workspace_runtime(
    repository=_PERSISTENCE.workspace_control,
    config=CFG,
    edition=EDITION_NAME,
    runtime_profile_projects={
        profile.key: profile.project_code for profile in _AGENT_PROFILES.values()
    },
    runtime_enabled_profile_keys={
        profile.key for profile in _AGENT_PROFILES.values() if profile.enabled
    },
    auth_mode=CFG.get("yudao", {}).get("auth_mode", "mock"),
)


def _licensed_profile(key: str | None):
    """Resolve an enabled Profile through the current immutable license snapshot."""

    profile = get_agent_profile(_AGENT_PROFILES, key)
    if profile is None or not _LICENSE_SERVICE.is_profile_allowed(profile.key):
        return None
    return profile


# 多项目同进程：所有项目工具进同一 registry，RBAC 以 ctx.project 域门控请求级可见性
# 数据工具同时进 lead 与 sub；task 只进 lead（子助手无 task → 无递归）
_REGISTRY = ToolRegistry()
_SUB_REGISTRY = ToolRegistry()


def _register_both(tool):
    _REGISTRY.register(tool)
    _SUB_REGISTRY.register(tool)


def _register_project_tools() -> None:
    """构建并注册所有已注册项目的数据工具（进 lead+sub）。也作 MCP discover 失败时的降级回退。"""
    _register_both(ServerDatetimeTool())
    for proj in _PROJECTS.all():
        for tool in proj.build_tools():
            _register_both(tool)


_ALL_TOOLS: list[str] = []  # lifespan 启动时填充（工具就绪后）

# 治理层：Casbin RBAC + 审计落库
_ENFORCER = casbin.Enforcer(CFG["security"]["rbac_model"], CFG["security"]["rbac_policy"])
_MCP_MANAGER: McpManager | None = None
_REPO = _PERSISTENCE.audit
_RUN_EVENTS = _PERSISTENCE.run_events
_USAGE_LEDGER = UsageLedger.from_config(CFG)
_APPROVALS = _PERSISTENCE.approvals

# 子 Agent：子助手用同一批数据工具（不含 task），继承父身份；sub_prompt 按 ctx.project 解析
def _build_sub_loop(ctx: RunContext) -> AgentLoop:
    proj = _PROJECTS.get(ctx.project)
    sub_prompt = proj.sub_prompt if proj else BASE_PROMPT
    model_name = ctx.state.get("profile_model") or _EFFECTIVE_CFG["default_model"]
    return AgentLoop(
        get_model(model_name),
        Pipeline([
            WorkspaceBindingIntegrityMiddleware(
                required=_COMMUNITY_WORKSPACE_RUNTIME.enabled
            ),
            BudgetMiddleware(_BUDGET_POLICY),
            SandboxMiddleware(_SUB_REGISTRY),
            RBACMiddleware(_ENFORCER, _SUB_REGISTRY.names(), _TOOL_PERMISSIONS, _AUTHZ_SOURCE, _AUTHZ_FAIL_CLOSED),
            EditionMiddleware(_LICENSE_SERVICE, _SUB_REGISTRY),
            ToolGovernanceMiddleware(_SUB_REGISTRY),
            ApprovalMiddleware(_APPROVALS, _SUB_REGISTRY),
            ContextInjectMiddleware(sub_prompt),
            CompactionMiddleware(_EFFECTIVE_CFG.get("compaction", {}).get("max_input_tokens", 24000), 2),
            ModelObservabilityMiddleware(),
        ]),
        registry=_SUB_REGISTRY, max_steps=4,
    )


# 技能仓（.skill，团队可扩展行为）—— activate_skill 工具需引用，先装载（默认技能由各 Project 决定）
_SKILLS_ROOTS = [str(_ROOT / r) for r in CFG.get("skills", {}).get("roots", ["skills"])]
_SKILLS_DEST_ROOT = _SKILLS_ROOTS[0]  # 运行时安装落地根：<root>/custom/<name>/（被 discover 覆盖到）
_SKILLS = SkillStore(_SKILLS_ROOTS).discover()
# 运行时装/卸/重载技能的串行锁：discover() 无 await，同步跑即对其它协程原子（不被切走）。
# 注意：同步 discover 会短暂阻塞整个事件循环（非仅碰 _SKILLS 的协程）——当前技能数极少（<20）、
# rglob+解析为亚毫秒级，可接受；技能树显著变大时应改缓存 mtime 或「构建新 store→原子替换」。
# 锁把「解压落盘 + 重发现」串成一个原子单元，避免两个并发安装互相踩文件系统。
_SKILLS_LOCK = asyncio.Lock()
_SKILLS_INSTALL_SEM = asyncio.Semaphore(2)  # 并发安装上限：bound 上传落盘峰值（≤2×64MB）
_EXTENSIONS = ExtensionPackageRegistry.from_file(
    _ROOT / "extensions_config.json",
    skill_store=_SKILLS,
    project_keys=[p.key for p in _PROJECTS.all()],
    profile_keys=list(_AGENT_PROFILES.keys()),
)
_SKILL_SUPPLY_CHAIN = SkillSupplyChainStore.from_config(CFG, _ROOT)
logger.info(
    "skills loaded: names=%s projects=%s default_project=%s",
    _SKILLS.names(),
    [p.key for p in _PROJECTS.all()],
    _PROJECTS.default_key,
)

# 用户级长期记忆（召回注入 + remember 写入），embedding 复用默认嵌入模型
_EMB = get_embedding(CFG["default_embedding"])
_MEMORY = _PERSISTENCE.memory

# 工具注册（数据工具 + lead 专属 task/activate_skill/remember）与 _ALL_TOOLS 在 lifespan 启动时完成

# yudao opaque token 鉴权（introspection + 短缓存）
_YUDAO_AUTH = YudaoAuth(
    base_url=CFG["yudao"]["base_url"],
    mode=CFG["yudao"].get("auth_mode", "mock"),
    cache_ttl=CFG["yudao"].get("cache_ttl", 60),
    agent_permission_path=CFG["yudao"].get("agent_permission_path", "/system/auth/get-agent-permission"),
    tenant_id=CFG["yudao"].get("tenant_id"),
    allow_legacy_mock_snapshots=bool(
        CFG["yudao"].get("allow_legacy_mock_snapshots", False)
    ),
)
logger.info("yudao auth ready: mode=%s", CFG["yudao"].get("auth_mode"))

# 会话/消息持久化（用户隔离）
_SESSIONS = _PERSISTENCE.sessions

# yanchang 业务库（磅单/计划入库受控写路径；问数工具用只读）
_YANCHANG_DB = None  # Community candidate excludes Yanchang startup resources.

# demo 身份解析（无 token 时的 dev 兜底）：user_id → roles + 数据域 attrs
_DEMO_IDENTITY = {
    "alice": (["admin"], {}),
    "bob": (["analyst"], {}),
    "carol": (["viewer"], {}),                        # 仅 notice_search，无 notice_stats
    "dora": (["analyst"], {"region_scope": "新疆"}),   # analyst + 数据域强制新疆（演示 RLS）
}

# 基础提示：harness 级核心契约（停止纪律/诚实），具体行为由激活技能承载。停止纪律在结构层另有强制兜底（见 loop.py）。
BASE_PROMPT = (
    "你是 Vango 助手，按当前激活技能的指引工作。\n"
    "停止纪律：同一问题最多查证 2–3 次；结果稀少或换关键词无明显改善时立即停止，基于已查到的内容直接作答，"
    "不要反复换词刷工具，也不要把'让我再试'之类的过程独白当答案输出。\n"
    "诚实：答案必须基于工具返回并标注来源/口径；查不到就如实说没有，绝不编造，也不要把不完整说成完成。\n"
    "信息不足时先用一句话澄清，不臆断。"
)


def build_loop(project: Project, profile=None) -> AgentLoop:
    model_name = profile.default_model if profile else _EFFECTIVE_CFG["default_model"]
    model = get_model(model_name)
    default_skill = profile.default_skill if profile else project.default_skill
    system_prompt = BASE_PROMPT
    if profile and profile.persona:
        system_prompt = f"{BASE_PROMPT}\n\nAgent Profile：{profile.name}\n{profile.persona}"
    _comp = _EFFECTIVE_CFG.get("compaction", {})
    pipeline = Pipeline([
        WorkspaceBindingIntegrityMiddleware(
            required=_COMMUNITY_WORKSPACE_RUNTIME.enabled
        ),
        BudgetMiddleware(_BUDGET_POLICY),
        SandboxMiddleware(_REGISTRY),
        RBACMiddleware(_ENFORCER, _ALL_TOOLS, _TOOL_PERMISSIONS, _AUTHZ_SOURCE, _AUTHZ_FAIL_CLOSED),  # 算可用工具集 + 拦越权
        EditionMiddleware(_LICENSE_SERVICE, _REGISTRY),               # 产品权益与 RBAC 求交，调用前再次校验
        ToolGovernanceMiddleware(_REGISTRY),
        ApprovalMiddleware(_APPROVALS, _REGISTRY),                     # 高风险写工具 draft -> approve -> commit
        SkillActivationMiddleware(_SKILLS, default_skill),   # 激活技能：注入正文 + 收窄工具（与 RBAC 求交）
        EditionSkillActivationMiddleware(_LICENSE_SERVICE),   # 默认/斜杠 Skill 激活后的最终产品权益门
        MemoryMiddleware(_MEMORY, _EMB, _EFFECTIVE_CFG.get("memory", {}).get("top_k", 5),
                         _EFFECTIVE_CFG.get("memory", {}).get("min_query_chars", 6),
                         policy=_memory_policy()),  # 召回用户记忆→ctx.state
        RagRetrievalMiddleware(_RAG_REGISTRY, _EFFECTIVE_CFG, rollout_policy=RagRolloutPolicy(_RAG_ROLLOUT)),
        ContextInjectMiddleware(system_prompt),                 # 合并 base + profile + 技能正文 + 记忆 + roster
        CompactionMiddleware(_comp.get("max_input_tokens", 24000),
                             _comp.get("keep_recent_tools", 3)),  # 超阈值折叠旧工具结果
        ModelObservabilityMiddleware(),                           # streaming/complete 模型调用观测
        AuditMiddleware(_REPO),                                 # 落库 + 哈希链
    ])
    return AgentLoop(model, pipeline, registry=_REGISTRY, max_steps=_EFFECTIVE_CFG.get("loop", {}).get("max_steps", 8))


def _automation_policy() -> dict:
    raw = dict((_EFFECTIVE_CFG.get("automation") or {}).get("policy") or {})
    raw.setdefault("global_kill_switch", False)
    raw.setdefault("scheduler_enabled", True)
    raw.setdefault("webhook_enabled", True)
    raw.setdefault("im_enabled", False)
    raw.setdefault("tenant_project_profile_allowlist_required", True)
    raw.setdefault("arbitrary_command_allowed", False)
    raw.setdefault("workflow_engine_open", False)
    return raw


def _scheduler() -> SchedulerProvider:
    global _SCHEDULER
    if _SCHEDULER is None:
        _SCHEDULER = SchedulerProvider(_AUTOMATION, _execute_automation_agent_turn, policy_provider=_automation_policy)
    return _SCHEDULER


def _im_adapter(channel: dict):
    return _IM_REGISTRY.get(str(channel.get("platform") or "feishu")).adapter_factory(channel)


def _im_dispatcher() -> ImDispatcher:
    global _IM_DISPATCHER
    if _IM_DISPATCHER is None:
        resolver = ImIdentityResolver(_IM, _im_identity_provider)
        _IM_DISPATCHER = ImDispatcher(
            _IM,
            identity_resolver=resolver,
            executor=_execute_im_agent_turn,
            adapter_factory=_im_adapter,
            policy_provider=lambda: _automation_policy() | _AUTOMATION.policy(),
        )
    return _IM_DISPATCHER


async def _owner_identity(yudao_user_id: str, tenant_id: str, spec: dict | None = None) -> Identity | None:
    """定时任务以属主真实权限执行（RBAC/RLS/记忆/审计都跟真人走）。

    解析优先级：mock demo 身份表 → 配置的服务 token 实时快照（同 IM 绑定路径）→
    任务创建时缓存的权限快照（spec.owner_identity_snapshot，创建/更新时服务端捕获）。
    全部失败返回 None——本次 run 记失败，绝不降级为零权限身份执行。
    """
    if _YUDAO_AUTH.mode == "mock":
        ident = resolve_identity(yudao_user_id)
        attrs = dict(ident.attrs or {})
        attrs.setdefault("tenant_id", tenant_id)
        attrs["tenant_source"] = "automation"
        return Identity(
            user_id=ident.user_id,
            channel_user_id=f"task:{ident.user_id}",
            roles=ident.roles,
            permissions=ident.permissions,
            attrs=attrs,
        )
    token_ref = str(((_EFFECTIVE_CFG.get("automation") or {}).get("owner_identity") or {}).get("service_token_ref") or "")
    ref = parse_secret_ref(token_ref) if token_ref else None
    if ref is not None:
        token = SecretResolver().resolve_ref(ref).value
        base_url = str((_EFFECTIVE_CFG.get("yudao") or {}).get("base_url") or "").rstrip("/")
        path = str(((_EFFECTIVE_CFG.get("yudao") or {}).get("agent_permission_by_user_path")) or "/system/auth/get-agent-permission-by-user-id")
        if token and base_url:
            import httpx

            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    response = await client.get(
                        f"{base_url}{path}",
                        headers={"Authorization": f"Bearer {token}", "tenant-id": str(tenant_id)},
                        params={"userId": yudao_user_id},
                    )
                    if response.status_code == 200:
                        body = response.json()
                        snap = body.get("data") if isinstance(body, dict) and body.get("code") == 0 else None
                        if isinstance(snap, dict):
                            return YudaoAuth._to_identity(snap)
            except Exception:
                logger.warning("owner identity live snapshot failed for user=%s", yudao_user_id, exc_info=True)
    snapshot = dict((spec or {}).get("owner_identity_snapshot") or {})
    # 快照时效：离职/降权用户的任务不得凭老快照无限期执行。超龄 → 本次 run 失败，
    # 提示重新保存任务（重新保存会以当前登录权限刷新快照）
    max_age_days = int(_user_tasks_cfg().get("snapshot_max_age_days") or 30)
    snapshot_at = str(snapshot.get("snapshot_at") or "")
    if snapshot_at:
        try:
            if (datetime.now() - datetime.fromisoformat(snapshot_at)).days > max_age_days:
                logger.warning("owner identity snapshot expired for user=%s (age > %sd)", yudao_user_id, max_age_days)
                return None
        except ValueError:
            return None
    if snapshot.get("roles") or snapshot.get("permissions"):
        attrs = dict(snapshot.get("attrs") or {})
        attrs.setdefault("tenant_id", tenant_id)
        attrs["tenant_source"] = "automation_snapshot"
        return Identity(
            user_id=yudao_user_id,
            channel_user_id=f"task:{yudao_user_id}",
            roles=list(snapshot.get("roles") or []),
            permissions=list(snapshot.get("permissions") or []),
            attrs=attrs,
        )
    return None


async def _push_task_result_to_im(delivery: dict, job: dict, text: str) -> dict:
    """任务结果主动推送到 IM（飞书）。推送失败不影响 run 成败——结果已落会话，此处只记录送达态。"""
    _LICENSE_SERVICE.refresh_if_changed()
    _LICENSE_SERVICE.require_runtime(operation="automation.im_delivery")
    _LICENSE_SERVICE.require("im.integration", operation="automation.im_delivery")
    channel_id = str(delivery.get("im_channel_id") or "")
    # 双闸门：全局 im_enabled 策略 + 用户任务只能推管理员放行的渠道
    # （共享官方机器人可向任意 chat_id 投递，不设白名单等于开放任意消息伪造面）
    policy = _automation_policy() | _AUTOMATION.policy()
    if not policy.get("im_enabled"):
        return {"ok": False, "error": "im_disabled_by_policy", "channel_id": channel_id}
    if bool((job.get("spec") or {}).get("user_task")):
        allowed = {str(x) for x in (_user_tasks_cfg().get("allowed_im_channels") or [])}
        if channel_id not in allowed:
            return {"ok": False, "error": "im_channel_not_allowed_for_user_tasks", "channel_id": channel_id}
    channel = _IM.get_channel(job.get("tenant_id"), channel_id)
    if not channel:
        return {"ok": False, "error": "im_channel_not_found", "channel_id": channel_id}
    if not channel.get("enabled"):
        return {"ok": False, "error": "im_channel_not_enabled", "channel_id": channel_id}
    chat_id = str(delivery.get("im_chat_id") or (channel.get("spec") or {}).get("default_chat_id") or "")
    if not chat_id:
        return {"ok": False, "error": "im_chat_id_missing", "channel_id": channel_id}
    try:
        adapter = _im_adapter(channel)
        result = await adapter.send_proactive(
            channel=channel,
            target={"approved": True, "chat_id": chat_id},
            text=text,
        )
        return {
            "ok": bool(result.ok),
            "status": result.status,
            "error": result.error or "",
            "platform_message_id": getattr(result, "platform_message_id", "") or "",
            "channel_id": channel_id,
        }
    except Exception as exc:  # noqa: BLE001 —— 推送异常不打断收尾
        logger.exception("task im push failed job=%s", job.get("job_id"))
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "channel_id": channel_id}


async def _execute_automation_agent_turn(job: dict, prompt: str) -> dict:
    _LICENSE_SERVICE.refresh_if_changed()
    _LICENSE_SERVICE.require_runtime(operation="automation.agent_turn")
    _LICENSE_SERVICE.require("automation.run", operation="automation.agent_turn")
    project = _PROJECTS.get(job["project"])
    if project is None:
        raise ValueError("automation_project_not_found")
    _LICENSE_SERVICE.require_project_profile(
        project.key,
        operation=f"automation.project_profile:{project.key}",
    )
    profile_key = job.get("profile_key")
    profile = _licensed_profile(profile_key) if profile_key else None
    if profile_key and profile is None:
        raise ValueError("automation_profile_not_licensed")
    spec = dict(job.get("spec") or {})
    owner_user_id = str(job.get("owner_user_id") or "")
    # 身份：用户任务以属主真实权限快照执行；旧 automation job 保持原零权限占位身份（行为不变）
    identity: Identity | None = None
    if spec.get("run_as_owner") and owner_user_id:
        identity = await _owner_identity(owner_user_id, str(job["tenant_id"]), spec)
        if identity is None:
            raise ValueError("owner_identity_unavailable")
    if identity is None:
        identity = Identity(
            user_id=owner_user_id or "automation",
            channel_user_id=f"automation:{job.get('job_id')}",
            roles=["automation"],
            attrs={"tenant_id": job["tenant_id"], "tenant_source": "automation"},
        )
    tenant = tenant_context_from_identity(identity, CFG, auth_mode=_YUDAO_AUTH.mode)
    # 结果落会话：任务固定会话 task:{job_id}，出现在属主会话列表且可追问
    delivery = dict(spec.get("delivery") or {})
    to_conversation = bool(delivery.get("conversation")) and bool(owner_user_id)
    cid = f"task:{job['job_id']}"
    thread_id = cid if to_conversation else f"automation:{job['job_id']}"
    if to_conversation:
        await asyncio.to_thread(
            _SESSIONS.create_conversation,
            user_id=owner_user_id,
            title=f"📅 {job.get('name') or '定时任务'}",
            project=project.key,
            conv_id=cid,
            tenant_id=tenant.tenant_id,
        )
        await asyncio.to_thread(_SESSIONS.add_message, cid, "user", prompt, {"task_job_id": job["job_id"]}, tenant.tenant_id)
    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=str(uuid.uuid4()),
        trace_id=str(uuid.uuid4()),
        thread_id=thread_id,
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=identity,
        project=project.key,
    )
    _attach_observability(ctx)
    ctx.state["current_message"] = prompt
    ctx.state["automation_job_id"] = job.get("job_id")
    ctx.state["automation_untrusted_payload"] = bool(spec.get("payload_untrusted"))
    ctx.state[BUDGET_POLICY_STATE_KEY] = BudgetPolicy.from_config(spec.get("budget") or {})
    if profile:
        ctx.state["agent_profile"] = profile.key
        ctx.state["profile_model"] = profile.default_model
        ctx.state["knowledge_ids"] = _runtime_knowledge_ids_for_profile(identity, tenant, project.key, profile)
    route(ctx, prompt, project.intent_keywords, project.intent_default)
    await record_run_event(
        ctx,
        "automation_run_started",
        {
            "schema_version": "p1h-7.automation-run.v1",
            "job_id": job.get("job_id"),
            "profile_key": profile_key,
            "content_included": False,
        },
    )
    loop = build_loop(project, profile=profile)
    final_content = ""
    messages = [Message(role=Role.USER, content=prompt)]
    async for ev in loop.run(ctx, messages):
        if ev.type == "final":
            final_content = str(ev.data.get("content") or "")
    await record_run_event(
        ctx,
        "automation_run_completed",
        {
            "schema_version": "p1h-7.automation-run.v1",
            "job_id": job.get("job_id"),
            "final_hash": hashlib.sha256(final_content.encode("utf-8")).hexdigest() if final_content else "",
            "content_included": False,
        },
    )
    if to_conversation:
        await asyncio.to_thread(
            _SESSIONS.add_message,
            cid,
            "assistant",
            final_content,
            {"run_id": ctx.run_id, "task_job_id": job["job_id"]},
            tenant.tenant_id,
        )
    im_delivery: dict | None = None
    if delivery.get("im_channel_id") and final_content:
        im_delivery = await _push_task_result_to_im(delivery, job, final_content)
    return {
        "run_id": ctx.run_id,
        "trace_id": ctx.trace_id,
        "thread_id": ctx.thread_id,
        "final_preview": final_content[:500],
        "conversation_id": cid if to_conversation else None,
        "im_delivery": im_delivery,
        "content_included": False,
    }


async def _im_identity_provider(yudao_user_id: str, channel: dict, binding: dict) -> Identity | None:
    if _YUDAO_AUTH.mode == "mock":
        ident = resolve_identity(yudao_user_id)
        attrs = dict(ident.attrs or {})
        attrs["tenant_id"] = channel["tenant_id"]
        attrs["tenant_source"] = "im"
        return Identity(
            user_id=ident.user_id,
            channel_user_id=ident.channel_user_id,
            roles=ident.roles,
            permissions=ident.permissions,
            attrs=attrs,
        )
    spec = dict(channel.get("spec") or {})
    refs = dict(spec.get("credential_refs") or {})
    service_token_ref = str(refs.get("yudao_permission_service_token_ref") or refs.get("yudao_permission_service_token") or "")
    ref = parse_secret_ref(service_token_ref)
    if ref is None:
        return None
    token = SecretResolver().resolve_ref(ref).value
    if not token:
        return None
    import httpx

    base_url = str((_EFFECTIVE_CFG.get("yudao") or {}).get("base_url") or "").rstrip("/")
    if not base_url:
        return None
    path = str(((_EFFECTIVE_CFG.get("yudao") or {}).get("agent_permission_by_user_path")) or "/system/auth/get-agent-permission-by-user-id")
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(
                f"{base_url}{path}",
                headers={"Authorization": f"Bearer {token}", "tenant-id": str(channel["tenant_id"])},
                params={"userId": yudao_user_id},
            )
            if response.status_code != 200:
                return None
            body = response.json()
            snap = body.get("data") if isinstance(body, dict) and body.get("code") == 0 else None
            if not isinstance(snap, dict):
                return None
            return YudaoAuth._to_identity(snap)
    except Exception:
        return None


async def _execute_im_agent_turn(channel: dict, event: dict, identity: Identity, prompt: str, payload: dict) -> dict:
    _LICENSE_SERVICE.refresh_if_changed()
    _LICENSE_SERVICE.require_runtime(operation="im.agent_turn")
    _LICENSE_SERVICE.require("im.integration", operation="im.agent_turn")
    project = _PROJECTS.get(channel["project"])
    if project is None:
        raise ValueError("im_project_not_found")
    _LICENSE_SERVICE.require_project_profile(
        project.key,
        operation=f"im.project_profile:{project.key}",
    )
    profile_key = channel.get("profile_key")
    profile = _licensed_profile(profile_key) if profile_key else None
    if profile_key and profile is None:
        raise ValueError("im_profile_not_licensed")
    tenant = tenant_context_from_identity(identity, CFG, auth_mode=_YUDAO_AUTH.mode)
    is_group = str(event.get("chat_type") or "").lower() not in {"p2p", "dm", "private", "single"}
    thread_id = (
        f"im:{channel['channel_id']}:group:{event.get('chat_id_hash')}:{event.get('event_id')}"
        if is_group
        else f"im:{channel['channel_id']}:dm:{event.get('platform_user_id_hash')}"
    )
    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=str(uuid.uuid4()),
        trace_id=str(uuid.uuid4()),
        thread_id=thread_id,
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=identity,
        project=project.key,
    )
    _attach_observability(ctx)
    spec = dict(channel.get("spec") or {})
    ctx.state["current_message"] = prompt
    ctx.state["im_channel_id"] = channel.get("channel_id")
    ctx.state["im_event_id"] = event.get("event_id")
    ctx.state["im_untrusted_payload"] = True
    ctx.state[BUDGET_POLICY_STATE_KEY] = BudgetPolicy.from_config(spec.get("budget") or {})
    if profile:
        ctx.state["agent_profile"] = profile.key
        ctx.state["profile_model"] = profile.default_model
        ctx.state["knowledge_ids"] = _runtime_knowledge_ids_for_profile(identity, tenant, project.key, profile)
    route(ctx, prompt, project.intent_keywords, project.intent_default)
    await record_run_event(
        ctx,
        "im_agent_run_started",
        {
            "schema_version": "p1h-7.im-agent-run.v1",
            "channel_id": channel.get("channel_id"),
            "event_id": event.get("event_id"),
            "content_included": False,
        },
    )
    loop = build_loop(project, profile=profile)
    final_content = ""
    messages = [Message(role=Role.USER, content=prompt)]
    async for ev in loop.run(ctx, messages):
        if ev.type == "final":
            final_content = str(ev.data.get("content") or "")
    await record_run_event(
        ctx,
        "im_agent_run_completed",
        {
            "schema_version": "p1h-7.im-agent-run.v1",
            "channel_id": channel.get("channel_id"),
            "event_id": event.get("event_id"),
            "final_hash": hashlib.sha256(final_content.encode("utf-8")).hexdigest() if final_content else "",
            "content_included": False,
        },
    )
    return {
        "run_id": ctx.run_id,
        "trace_id": ctx.trace_id,
        "thread_id": ctx.thread_id,
        "final_preview": final_content[:500],
        "content_included": False,
    }


def resolve_identity(user_id: str) -> Identity:
    roles, attrs = _DEMO_IDENTITY.get(user_id, (["viewer"], {}))
    permissions: list[str] = []
    if "admin" in roles or "super_admin" in roles:
        permissions = ["*"]
    elif "analyst" in roles:
        permissions = [
            "agent:biao:notice:search", "agent:biao:notice:stats", "agent:biao:notice:report",
            "agent:biao:notice:budget", "agent:yanchang:weighbill:read", "agent:yanchang:plan:read",
            "agent:yanchang:weighbill:write", "agent:yanchang:plan:write", "agent:jianyan:analysis:run",
            "agent:baixingle:skill:run", "agent:system:datetime:read", "agent:system:skill:activate",
            "agent:system:memory:write", "agent:system:task:delegate",
        ]
    elif "viewer" in roles:
        permissions = [
            "agent:biao:notice:search", "agent:biao:notice:report", "agent:biao:notice:budget",
            "agent:system:datetime:read", "agent:system:skill:activate", "agent:system:memory:write",
        ]
    return Identity(user_id=user_id, channel_user_id=user_id, roles=roles, permissions=permissions, attrs=attrs)


def _can_use(identity: Identity, project_key: str, capability: str) -> bool:
    ctx = RunContext(run_id="authz-check", thread_id="authz-check", identity=identity, project=project_key)
    gate = RBACMiddleware(_ENFORCER, [], _TOOL_PERMISSIONS, _AUTHZ_SOURCE, _AUTHZ_FAIL_CLOSED)
    return gate.is_allowed(ctx, capability)


def _allowed_tool_names(identity: Identity, project_key: str, tool_names: list[str] | tuple[str, ...]) -> list[str]:
    return [name for name in tool_names if _can_use(identity, project_key, name)]


def _skill_catalog_ctx(ident: Identity, project_key: str, profile=None) -> RunContext:
    ctx = RunContext(run_id="skill-catalog", thread_id="skill-catalog", identity=ident, project=project_key)
    if profile:
        ctx.state["agent_profile"] = profile.key
    ctx.state["allowed_tools"] = _allowed_tool_names(ident, project_key, tuple(_TOOL_PERMISSIONS.keys()))
    return ctx


def _visible_skill_dicts(ident: Identity, project_key: str, profile=None) -> list[dict]:
    ctx = _skill_catalog_ctx(ident, project_key, profile)
    return [skill.to_dict(admin=False) for skill in visible_skills(ctx, _SKILLS)]


def _visible_skill_names(ident: Identity, project_key: str, profile=None) -> set[str]:
    return {item["name"] for item in _visible_skill_dicts(ident, project_key, profile)}


def _visible_package_dicts(ident: Identity, project_key: str, profile=None) -> list[dict]:
    return _EXTENSIONS.user_packages(project=project_key, visible_skill_names=_visible_skill_names(ident, project_key, profile))


def _attach_related_skills(entries: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for entry in entries:
        project_code = str(entry.get("project_code") or "")
        related = []
        for name in _SKILLS.skills_for_tool(entry.get("tool_name", "")):
            try:
                skill = _SKILLS.get(name)
            except KeyError:
                continue
            skill_project = (getattr(skill, "project", "") or "all").strip()
            if skill_project in {"all", "global", "system", project_code}:
                related.append(name)
        rows.append({**entry, "related_skills": related} if related else entry)
    return rows


def _profile_available_knowledge_ids(ident: Identity, tenant, profile) -> list[str]:
    ids = list(
        _KNOWLEDGE_REGISTRY.profile_knowledge_ids(
            project=profile.project_code,
            profile_key=profile.key,
            identity=ident,
            tenant=tenant,
        )
    )
    ids.extend(_file_center_knowledge_ids_for_chat(tenant.tenant_id, profile.project_code, profile.key))
    return _dedupe_strings(ids)


def _register_file_center_runtime_mappings(
    *,
    tenant_id: str | None = None,
    project: str | None = None,
    profile_key: str | None = None,
) -> list:
    mappings = _FILE_CENTER_STORE.runtime_mappings(tenant_id=tenant_id, project=project, profile_key=profile_key)
    for mapping in mappings:
        _RAG_REGISTRY.register_knowledge(mapping)
    return mappings


def _file_center_knowledge_ids_for_chat(tenant_id: str, project_key: str, profile_key: str) -> list[str]:
    try:
        mappings = _register_file_center_runtime_mappings(
            tenant_id=tenant_id,
            project=project_key,
            profile_key="",
        )
    except Exception:  # noqa: BLE001 - RAG should degrade to the static profile mapping.
        logger.exception("file center runtime mapping refresh failed")
        return []
    ids: list[str] = []
    for mapping in mappings:
        availability = _file_center_agent_availability(
            tenant_id=tenant_id,
            project_key=project_key,
            profile_key=profile_key or "",
            knowledge_id=mapping.knowledge_id,
            space_status=mapping.status,
            provider_dataset_bound=bool(mapping.dataset_ids),
        )
        if availability["available"]:
            ids.append(mapping.knowledge_id)
    return _dedupe_strings(ids)


def _runtime_knowledge_ids_for_profile(ident: Identity, tenant, project_key: str, profile) -> list[str]:
    """Return only caller-authorized knowledge mappings for an agent profile.

    Profile bootstrap IDs are metadata, not a final authorization grant.  The
    registry and the File Center both apply their own tenant/project/profile
    gates before an ID reaches the RAG middleware.
    """
    if profile is None or profile.project_code != project_key:
        return []
    return _profile_available_knowledge_ids(ident, tenant, profile)


def _file_center_agent_availability(
    *,
    tenant_id: str,
    project_key: str,
    profile_key: str,
    knowledge_id: str,
    space_status: str,
    provider_dataset_bound: bool,
    asset_status: str | None = None,
) -> dict:
    if asset_status is not None and asset_status != "ready":
        return _availability(False, "file_not_ready", knowledge_id)
    if not provider_dataset_bound:
        return _availability(False, "provider_dataset_pending", knowledge_id)
    if space_status not in {"ready_for_gray", "gray", "production"}:
        return _availability(False, f"space_status:{space_status or 'draft'}", knowledge_id)

    rollout = _RAG_ROLLOUT.safe_status()
    if rollout.get("global_kill_switch"):
        return _availability(False, "global_kill_switch", knowledge_id)
    return _availability(True, "file_center_runtime", knowledge_id)


def _rollout_availability(
    *,
    tenant_id: str,
    project_key: str,
    profile_key: str,
    knowledge_id: str,
) -> dict:
    rollout = _RAG_ROLLOUT.safe_status()
    if rollout.get("global_kill_switch"):
        return _availability(False, "global_kill_switch", knowledge_id)
    if not rollout.get("enabled"):
        return _availability(False, "rollout_not_enabled", knowledge_id)
    scope = rollout.get("active_scope") or {}
    required = ("tenant_ids", "projects", "profile_keys", "knowledge_ids")
    missing = [key for key in required if not scope.get(key)]
    if missing:
        return _availability(False, "rollout_scope_incomplete:" + ",".join(missing), knowledge_id)
    if str(tenant_id or "default") not in {str(item) for item in scope.get("tenant_ids") or []}:
        return _availability(False, "tenant_not_allowlisted", knowledge_id)
    if str(project_key or "") not in {str(item) for item in scope.get("projects") or []}:
        return _availability(False, "project_not_allowlisted", knowledge_id)
    if not profile_key or str(profile_key) not in {str(item) for item in scope.get("profile_keys") or []}:
        return _availability(False, "profile_not_allowlisted", knowledge_id)
    if str(knowledge_id or "") not in {str(item) for item in scope.get("knowledge_ids") or []}:
        return _availability(False, "knowledge_not_allowlisted", knowledge_id)
    return _availability(True, "allowlisted", knowledge_id)


def _availability(available: bool, reason: str, knowledge_id: str) -> dict:
    labels = {
        "allowlisted": "Agent 可用",
        "file_not_ready": "文件未入库",
        "global_kill_switch": "RAG 已全局关闭",
        "file_center_runtime": "可检索",
        "knowledge_not_allowlisted": "知识空间未灰度",
        "profile_not_allowlisted": "Agent 未灰度",
        "project_not_allowlisted": "项目未灰度",
        "provider_dataset_pending": "知识库待绑定",
        "rollout_not_enabled": "RAG 未开启",
        "tenant_not_allowlisted": "租户未灰度",
    }
    label = labels.get(reason.split(":", 1)[0], reason)
    return {
        "available": bool(available),
        "reason": reason,
        "label": label,
        "knowledge_id": knowledge_id,
    }


def _public_file_space(space: dict, *, tenant_id: str, project_key: str, profile_key: str) -> dict:
    out = public_space(space)
    out["agent_availability"] = _file_center_agent_availability(
        tenant_id=tenant_id,
        project_key=project_key,
        profile_key=profile_key,
        knowledge_id=str(space.get("knowledge_id") or ""),
        space_status=str(space.get("status") or ""),
        provider_dataset_bound=bool(space.get("provider_dataset_id")),
    )
    return out


def _public_file_asset(asset: dict, latest_job: dict | None, space: dict | None, *, tenant_id: str, project_key: str, profile_key: str) -> dict:
    out = public_asset(asset, latest_job)
    out["agent_availability"] = _file_center_agent_availability(
        tenant_id=tenant_id,
        project_key=project_key,
        profile_key=profile_key,
        knowledge_id=str(asset.get("knowledge_id") or ""),
        space_status=str((space or {}).get("status") or ""),
        provider_dataset_bound=bool((space or {}).get("provider_dataset_id") or asset.get("provider_dataset_id")),
        asset_status=str(asset.get("status") or ""),
    )
    return out


def _dedupe_strings(values: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        item = str(value or "").strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _authz_denied(capability: str) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "无权访问该 Agent 能力",
            "capability": capability,
            "required_permissions": _TOOL_PERMISSIONS.get(capability),
            "authz_source": _AUTHZ_SOURCE,
        },
        status_code=403,
    )


_ADMIN_ROLES = {"admin", "super_admin"}


def _admin_denied(ident: Identity | None) -> JSONResponse | None:
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    if not (_ADMIN_ROLES & set(ident.roles or [])):
        return JSONResponse({"detail": "需要管理员角色"}, status_code=403)
    return None


async def _identity(request: Request, fallback_user: str = "demo-user") -> Identity | None:
    """有 Bearer token 走 yudao introspection（无效→None）。
    无 token 时：仅 mock/dev 模式允许按 user_id 的 demo 身份兜底；real 模式一律 None（401），
    绝不回退 demo 身份——否则 real 部署下无 token 请求可冒充 admin（治理旁路）。
    """
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return await _YUDAO_AUTH.resolve(auth[7:].strip())
    if _YUDAO_AUTH.mode == "mock" and EDITION_NAME != "community":
        return resolve_identity(fallback_user)
    return None


def _header_or_uuid(request: Request, name: str) -> str:
    value = (request.headers.get(name) or "").strip()
    return value or str(uuid.uuid4())


def _trace_context(request: Request) -> TraceContext:
    return context_from_headers(request.headers.get("traceparent"), request.headers.get("x-trace-id"))


def _attach_observability(ctx: RunContext, trace: TraceContext | None = None) -> RunContext:
    if trace is not None:
        ctx.state["traceparent"] = trace.traceparent
    ctx.state[SINK_STATE_KEY] = _RUN_EVENTS
    ctx.state[USAGE_LEDGER_STATE_KEY] = _USAGE_LEDGER
    return ctx


def _tenant_context(identity: Identity, request: Request | None = None):
    headers = request.headers if request is not None else None
    return tenant_context_from_identity(identity, CFG, headers=headers, auth_mode=_YUDAO_AUTH.mode)


def _session_scope_mismatch() -> WorkspaceBindingError:
    error = WorkspaceBindingError(
        "WORKSPACE_BINDING_MISMATCH",
        "Session scope does not match the trusted Workspace binding",
    )
    record_workspace_binding_rejection(
        stage="session_gate",
        code=error.code,
    )
    return error


def _exact_scope_text_matches(supplied: object, expected: object) -> bool:
    if type(supplied) is not str or type(expected) is not str:
        return False
    try:
        supplied_bytes = supplied.encode("utf-8", errors="strict")
        expected_bytes = expected.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return False
    return supplied_bytes == expected_bytes


async def _session_repository_call(
    operation: str,
    /,
    *args,
    tenant_id: str,
    authority: object | None = None,
    **kwargs,
):
    """Invoke SessionRepository with server-derived Workspace authority only."""

    if authority is not None:
        authority_scope = require_workspace_state_authority(authority)
        if not _exact_scope_text_matches(tenant_id, authority_scope.tenant_id):
            raise _session_scope_mismatch()
        if "authority" in kwargs and kwargs["authority"] is not authority:
            raise _session_scope_mismatch()
        kwargs["authority"] = authority
        kwargs["tenant_id"] = authority_scope.tenant_id
    else:
        kwargs["tenant_id"] = tenant_id
    repository_call = getattr(_SESSIONS, operation)
    return await asyncio.to_thread(repository_call, *args, **kwargs)


async def _workspace_authority_for_profile(
    identity: Identity,
    tenant: TenantContext,
    *,
    project_id: str,
    profile_key: str,
) -> object:
    """Resolve one current Agent authority; request selectors never mint scope."""

    authority = await asyncio.to_thread(
        _COMMUNITY_WORKSPACE_RUNTIME.resolve_enabled_authority,
        ActorContext(tenant_id=tenant.tenant_id, subject_id=identity.user_id),
        project_id=project_id,
        profile_key=profile_key,
    )
    authority_scope = require_workspace_state_authority(authority)
    if (
        not _exact_scope_text_matches(authority_scope.tenant_id, tenant.tenant_id)
        or not _exact_scope_text_matches(authority_scope.project_id, project_id)
        or not _exact_scope_text_matches(authority_scope.profile_key, profile_key)
    ):
        raise _session_scope_mismatch()
    return authority


def _workspace_state_binding(authority: object | None) -> object | None:
    """Return the validated binding proof accepted by scoped repositories."""

    if authority is None:
        return None
    return require_workspace_state_authority(authority).binding_proof


async def _session_request_scope(
    request: Request,
    identity: Identity,
    tenant: TenantContext,
    *,
    explicit_profile: str | None = None,
) -> tuple[str, object | None]:
    """Resolve the project and, in Community, its trusted Session authority."""

    project_id = _project_key(request, explicit_profile)
    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return project_id, None
    requested_profile = _profile_key(request, explicit_profile)
    profile = (
        _licensed_profile(requested_profile)
        if requested_profile is not None
        else _default_profile_for_project(project_id)
    )
    if profile is None:
        raise WorkspaceControlError(
            "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED",
            "the requested Community Agent profile is not allowed",
        )
    return project_id, await _workspace_authority_for_profile(
        identity,
        tenant,
        project_id=project_id,
        profile_key=profile.key,
    )


async def _session_conversation_for_identity(
    conversation_id: str,
    identity: Identity,
    tenant: TenantContext,
) -> tuple[dict | None, object | None]:
    """Find a conversation only through a currently enabled trusted Agent scope."""

    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return (
            await _session_repository_call(
                "get_conversation",
                conversation_id,
                tenant_id=tenant.tenant_id,
            ),
            None,
        )

    actor = ActorContext(tenant_id=tenant.tenant_id, subject_id=identity.user_id)
    instances = await asyncio.to_thread(
        _COMMUNITY_WORKSPACE_RUNTIME.list_profile_instances,
        actor,
    )
    for instance in instances:
        try:
            authority = await _workspace_authority_for_profile(
                identity,
                tenant,
                project_id=instance.project_id,
                profile_key=instance.profile_key,
            )
        except WorkspaceControlError as exc:
            if exc.code == "COMMUNITY_AGENT_INSTANCE_DISABLED":
                continue
            raise
        conversation = await _session_repository_call(
            "get_conversation",
            conversation_id,
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
        if conversation is not None:
            return conversation, authority
    return None, None


async def _session_call(
    ctx: RunContext,
    operation: str,
    /,
    *args,
    **kwargs,
):
    """Guard every Community Chat Session access with the trusted run binding."""

    authority = None
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        scope = ctx.require_workspace_binding(stage="session_gate")
        authority = ctx.state.get("workspace_state_authority")
        authority_scope = require_workspace_state_authority(authority)
        if authority_scope.binding_proof is not scope.binding_proof:
            raise _session_scope_mismatch()
    else:
        scope = ctx.optional_workspace_binding(stage="session_gate")
    if scope is not None:
        for scope_key, expected in (
            ("tenant_id", scope.tenant_id),
            ("installation_scope_id", scope.installation_scope_id),
            ("workspace_id", scope.workspace_id),
            ("project_id", scope.project_id),
            ("profile_key", scope.profile_key),
            ("agent_instance_id", scope.agent_instance_id),
        ):
            if scope_key in kwargs:
                if not _exact_scope_text_matches(kwargs[scope_key], expected):
                    raise _session_scope_mismatch()
                kwargs[scope_key] = expected
        if (
            "workspace_binding" in kwargs
            and kwargs["workspace_binding"] is not scope.binding_proof
        ):
            raise _session_scope_mismatch()
        if "workspace_binding" in kwargs:
            kwargs["workspace_binding"] = scope.binding_proof
        # Session repositories currently key rows by Tenant. Never trust a
        # duplicated caller value when a runtime binding is available.
        kwargs["tenant_id"] = scope.tenant_id
    return await _session_repository_call(
        operation,
        *args,
        tenant_id=kwargs.pop("tenant_id"),
        authority=authority,
        **kwargs,
    )


def _tenant_id(identity: Identity, request: Request | None = None) -> str:
    return _tenant_context(identity, request).tenant_id


def _tenant_error(e: TenantPolicyError) -> JSONResponse:
    return JSONResponse({"detail": str(e)}, status_code=403)


def _approval_tool(tool_name: str):
    try:
        return _REGISTRY.get(tool_name)
    except KeyError:
        if tool_name == "yc_record_plan":
            return RecordPlanTool(_YANCHANG_DB, CFG["default_model"])
        raise


def _approval_authority_locator(row: dict) -> dict[str, Any] | None:
    required = (
        "installation_scope_id",
        "tenant_id",
        "workspace_id",
        "project",
        "profile_key",
        "agent_instance_id",
        "workspace_version",
        "agent_instance_version",
    )
    if not all(row.get(key) is not None and str(row.get(key)).strip() for key in required):
        return None
    return {
        "installation_scope_id": str(row["installation_scope_id"]),
        "tenant_id": str(row["tenant_id"]),
        "workspace_id": str(row["workspace_id"]),
        "project_id": str(row["project"]),
        "profile_key": str(row["profile_key"]),
        "agent_instance_id": str(row["agent_instance_id"]),
        "workspace_version": int(row["workspace_version"]),
        "agent_instance_version": int(row["agent_instance_version"]),
    }


async def _approval_get_for_resolve(
    tenant,
    approval_id: str,
    identity: Identity,
) -> tuple[dict | None, object | None]:
    row = await asyncio.to_thread(_APPROVALS.get, tenant.tenant_id, approval_id)
    if row is not None:
        return row, None
    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return None, None
    actor = ActorContext(tenant_id=tenant.tenant_id, subject_id=identity.user_id)
    try:
        instances = await asyncio.to_thread(
            _COMMUNITY_WORKSPACE_RUNTIME.list_profile_instances,
            actor,
        )
    except WorkspaceControlError:
        return None, None
    for instance in instances:
        try:
            probe_authority = await asyncio.to_thread(
                _COMMUNITY_WORKSPACE_RUNTIME.resolve_enabled_authority,
                actor,
                project_id=instance.project_id,
                profile_key=instance.profile_key,
            )
            probe_scope = require_workspace_state_authority(probe_authority)
            row = await asyncio.to_thread(
                _APPROVALS.get,
                tenant.tenant_id,
                approval_id,
                authority=probe_scope,
            )
            if row is None:
                continue
            locator = _approval_authority_locator(row)
            if locator is None:
                return row, None
            authority = await asyncio.to_thread(
                _COMMUNITY_WORKSPACE_RUNTIME.revalidate_persisted_authority,
                **locator,
            )
            return row, require_workspace_state_authority(authority)
        except (TypeError, ValueError, WorkspaceControlError, WorkspaceStateError):
            continue
    return None, None


def _approval_ctx(row: dict, identity: Identity, tenant, *, authority: object | None = None) -> RunContext:
    state = {"agent_profile": row.get("profile_key")} if authority is not None else {}
    binding = getattr(authority, "binding_proof", None) or getattr(authority, "binding", None)
    authority_proof = getattr(authority, "authority_proof", None) or authority
    ctx = RunContext(
        run_id=row["run_id"],
        request_id=str(row.get("request_id") or ""),
        trace_id=str(row.get("trace_id") or ""),
        thread_id=row.get("thread_id") or row["approval_id"],
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=identity,
        project=row["project"],
        workspace_binding=binding,
        state=state,
    )
    if authority is not None:
        ctx.state["workspace_state_authority"] = authority_proof
    return _attach_observability(ctx)


def _approval_response(row: dict) -> dict:
    """The approval API's public, content-free descriptor.

    Approval rows deliberately retain the prepared draft and commit outcome for
    the internal audit record.  They must never be reflected by an HTTP
    response: MCP arguments, provider output and error strings regularly
    contain credentials, paths, or user supplied data.
    """
    draft = row.get("draft") or {}
    resource_scope = {
        "tenant_id": row.get("tenant_id"),
        "project": row.get("project"),
        "resource_type": row.get("resource_type"),
        "resource_id": row.get("resource_id"),
        "operation": row.get("operation") or row.get("tool_name"),
        "version": row.get("resource_version"),
    }
    receipt = row.get("receipt") or {}
    return {
        "approval_id": row["approval_id"],
        "status": row["status"],
        "tool_name": row["tool_name"],
        "project": row["project"],
        "scope": resource_scope,
        "resource_type": row.get("resource_type"),
        "resource_id": row.get("resource_id"),
        "operation": row.get("operation") or row.get("tool_name"),
        "current_version": row.get("resource_version"),
        "expected_version": row.get("expected_version") or row.get("resource_version"),
        "maker_user_id": row.get("maker_user_id") or row.get("user_id"),
        "checker_user_id": row.get("checker_user_id"),
        "classification": row.get("classification") or "unknown",
        "content_ref_recorded": bool(row.get("content_ref")),
        "args_digest": row.get("args_digest"),
        "draft_digest": row.get("draft_digest"),
        "legacy_quarantined": bool(row.get("legacy_quarantined")),
        "side_effect_class": row.get("side_effect_class") or "external_write",
        "idempotency_recorded": bool(row.get("idempotency_key")),
        "preview": sanitize_payload(draft.get("preview") or {}),
        "outcome": {
            "result_recorded": bool(row.get("public_result") or row.get("result_digest")),
            "error_recorded": bool(row.get("error") or row.get("error_digest")),
            "receipt_recorded": bool(receipt),
            "new_version": receipt.get("new_version"),
            "effect_status": receipt.get("status"),
        },
    }


def _approval_admin_response(row: dict) -> dict:
    # run_id/thread_id are correlation keys (RunTrace deep links), not payload
    # content; only the admin DTO restores them.  user_id/decision_reason/
    # result/error stay narrowed.
    out = _approval_response(row)
    out.update({
        "run_id": row.get("run_id"),
        "thread_id": row.get("thread_id"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "decided_at": row.get("decided_at"),
    })
    return out


async def _append_http_audit(ctx: RunContext, action: str, payload: dict, *, trace: bool = False) -> str:
    # Audit data is retained longer than a request/response.  Apply the same
    # recursive, Unicode-safe content policy as externally visible evidence.
    safe_payload = sanitize_payload(payload)
    if trace:
        _attach_observability(ctx)
        await record_run_event(ctx, action, safe_payload)
    fields = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "tenant_id": ctx.tenant_id,
        "tenant": ctx.tenant.model_dump(),
        "run_id": ctx.run_id,
        "thread_id": ctx.thread_id,
        "user": ctx.identity.user_id,
        "channel_user": ctx.identity.channel_user_id,
        "roles": ctx.identity.roles,
        "permissions": ctx.identity.permissions,
        "project": ctx.project,
        "intent": action,
        "question": "",
        "answer_preview": action,
        "tool_trace": [{"http_action": action, **safe_payload}],
        "pending_approvals": [],
        "authz_shadow_mismatches": [],
    }
    body = json.dumps(fields, ensure_ascii=False, sort_keys=True, default=str)
    return await asyncio.to_thread(_REPO.append_audit_chained, fields, body)


async def _build_evidence_export(ctx: RunContext, rows: list[dict]) -> dict:
    evidence = build_run_evidence(rows)
    anchor_payload = evidence_anchor_payload(evidence)
    audit_hash = await _append_http_audit(ctx, "run_evidence_exported", anchor_payload, trace=True)
    evidence["audit_anchor"] = {
        "audit_chain": "append_audit_chained",
        "audit_hash": audit_hash,
        "audit_intent": "run_evidence_exported",
        "audit_payload_hash": stable_hash(anchor_payload),
        "evidence_hash": evidence.get("evidence_hash"),
        "event_hashes": anchor_payload.get("event_hashes", []),
        "run_events_chain": "none",
        "verifiable": True,
    }
    return evidence


def _problem_response(status: int, title: str, detail: str, *, code: str, extra: dict | None = None) -> JSONResponse:
    body = {
        "type": f"https://vangoagent.local/problems/{code.lower().replace('_', '-')}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
    }
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


async def _record_run_access_integrity_alert(
    request: Request,
    ident: Identity,
    tenant,
    descriptor: RunAccessDescriptor,
    *,
    authority: object | None = None,
) -> bool:
    try:
        ctx = _admin_ctx(
            request,
            ident,
            tenant,
            thread_id=f"http:run-access:{descriptor.run_id}",
            project=descriptor.project or "system",
            authority=authority,
        )
        await _append_http_audit(
            ctx,
            "run_access_integrity_error",
            {
                "run_id": descriptor.run_id,
                "integrity_error": descriptor.integrity_error,
                "scope": {"tenant_id": descriptor.tenant_id},
                "classification": descriptor.classification,
                "event_count": descriptor.event_count,
                "content_included": False,
                "quarantine": True,
            },
            trace=True,
        )
        return True
    except Exception:
        logger.exception("run access integrity alert failed")
        return False


async def _run_event_descriptor_for_identity(
    ident: Identity,
    tenant,
    run_id: str,
    *,
    describe_run,
) -> tuple[dict | None, object | None]:
    """Find a run only through current, enabled Community Agent scopes."""

    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return await asyncio.to_thread(describe_run, tenant.tenant_id, run_id), None

    actor = ActorContext(tenant_id=tenant.tenant_id, subject_id=ident.user_id)
    instances = await asyncio.to_thread(
        _COMMUNITY_WORKSPACE_RUNTIME.list_profile_instances,
        actor,
    )
    for instance in instances:
        try:
            authority = await _workspace_authority_for_profile(
                ident,
                tenant,
                project_id=instance.project_id,
                profile_key=instance.profile_key,
            )
        except WorkspaceControlError as exc:
            if exc.code == "COMMUNITY_AGENT_INSTANCE_DISABLED":
                continue
            raise
        raw = await asyncio.to_thread(
            describe_run,
            tenant.tenant_id,
            run_id,
            authority=_workspace_state_binding(authority),
        )
        if raw is not None:
            return raw, authority
    return None, None


async def _authorized_run_descriptor(
    request: Request,
    ident: Identity,
    tenant,
    run_id: str,
    *,
    project: str | None = None,
    thread_id: str | None = None,
) -> tuple[RunAccessDescriptor | None, object | None, JSONResponse | None]:
    describe_run = require_repository_capability(_RUN_EVENTS, "describe_run")
    try:
        raw, authority = await _run_event_descriptor_for_identity(
            ident,
            tenant,
            run_id,
            describe_run=describe_run,
        )
    except WorkspaceControlError as exc:
        return (
            None,
            None,
            workspace_error_response(
                request,
                exc,
                operation="local.state.read",
                capability="local.state.read",
            ),
        )
    if not raw:
        return None, None, JSONResponse({"detail": "run_events_not_found"}, status_code=404)
    descriptor = RunAccessDescriptor.from_mapping(raw)
    if descriptor.integrity_error:
        recorded = await _record_run_access_integrity_alert(
            request,
            ident,
            tenant,
            descriptor,
            authority=authority,
        )
        return None, authority, _problem_response(
            409,
            "INTEGRITY_ERROR",
            "Run event scope integrity check failed; the run is quarantined and no event payload was returned.",
            code="INTEGRITY_ERROR",
            extra={
                "run_id": descriptor.run_id,
                "scope": {"tenant_id": descriptor.tenant_id},
                "quarantine_recorded": recorded,
                "content_included": False,
            },
        )
    if project and descriptor.project != project:
        return None, authority, JSONResponse({"detail": "run_project_mismatch"}, status_code=404)
    if thread_id and descriptor.thread_id != thread_id:
        return None, authority, JSONResponse({"detail": "run_not_in_conversation"}, status_code=403)
    if descriptor.owner_user_id != ident.user_id and not (_ADMIN_ROLES & set(ident.roles or [])):
        return None, authority, JSONResponse({"detail": "forbidden", "content_included": False}, status_code=403)
    return descriptor, authority, None


async def _authorized_run_window(
    request: Request,
    ident: Identity,
    tenant,
    run_id: str,
    *,
    limit: int = RUN_WINDOW_MAX,
    project: str | None = None,
    thread_id: str | None = None,
) -> tuple[RunAccessDescriptor | None, list[dict], dict, object | None, JSONResponse | None]:
    descriptor, authority, error = await _authorized_run_descriptor(
        request,
        ident,
        tenant,
        run_id,
        project=project,
        thread_id=thread_id,
    )
    if error is not None or descriptor is None:
        return None, [], {}, authority, error
    read_window = require_repository_capability(_RUN_EVENTS, "list_run_window")
    window_limit = bounded_limit(limit, default=RUN_WINDOW_MAX, maximum=RUN_WINDOW_MAX)
    if authority is None:
        rows = await asyncio.to_thread(read_window, tenant.tenant_id, run_id, window_limit)
    else:
        rows = await asyncio.to_thread(
            read_window,
            tenant.tenant_id,
            run_id,
            window_limit,
            authority=_workspace_state_binding(authority),
        )
    return (
        descriptor,
        rows,
        fixed_window(window_limit, len(rows), descriptor.event_count),
        authority,
        None,
    )


def _admin_ctx(
    request: Request,
    ident: Identity,
    tenant,
    *,
    thread_id: str = "http:admin:control",
    project: str = "system",
    authority: object | None = None,
) -> RunContext:
    trace = _trace_context(request)
    workspace_binding = None
    state: dict[str, object] = {}
    if authority is not None:
        authority_scope = require_workspace_state_authority(authority)
        if (
            not _exact_scope_text_matches(authority_scope.tenant_id, tenant.tenant_id)
            or not _exact_scope_text_matches(authority_scope.project_id, project)
        ):
            raise _session_scope_mismatch()
        workspace_binding = authority_scope.binding_proof
        state = {
            "workspace_state_authority": authority,
            "profile_key": authority_scope.profile_key,
            "agent_profile": authority_scope.profile_key,
        }
    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=_header_or_uuid(request, "x-request-id"),
        trace_id=trace.trace_id,
        thread_id=thread_id,
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project=project,
        workspace_binding=workspace_binding,
        state=state,
    )
    return _attach_observability(ctx, trace)


def _budget_status_data(ident: Identity, tenant, *, project: str | None = None, profile_key: str | None = None) -> dict:
    project_key = project or _PROJECTS.default_key
    ctx = RunContext(
        run_id="admin-budget-status",
        thread_id="http:admin:budget",
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project=project_key,
    )
    if profile_key:
        ctx.state["profile_key"] = profile_key
        ctx.state["agent_profile"] = profile_key
    effective = _BUDGET_POLICY.for_context(ctx).to_dict()
    return {
        "scope": {
            "tenant_id": tenant.tenant_id,
            "project": project_key,
            "profile_key": profile_key,
        },
        "hard_gate": True,
        "kill_switch": bool(effective.get("kill_switch")),
        "effective_limits": effective,
        "policy": _BUDGET_POLICY.to_dict(),
        "events": {
            "blocked": "budget_blocked",
            "kill_switch": "budget_kill_switch",
        },
    }


def _secret_status_data(project: str | None = None) -> dict:
    rows = _secret_status_rows_for_project(collect_secret_status(_ROOT / "config.yaml"), project)
    return {
        "data": rows,
        "summary": {
            "total": len(rows),
            "missing": sum(1 for row in rows if not row.get("present")),
            "resolved": sum(1 for row in rows if row.get("present")),
            "legacy_placeholder": sum(1 for row in rows if row.get("legacy_placeholder")),
        },
    }


def _rag_status_data(
    *,
    project: str | None = None,
    profile_key: str | None = None,
    identity: Identity | None = None,
    tenant=None,
) -> dict:
    data = rag_admin_status(_RAG_REGISTRY, _EFFECTIVE_CFG, project=project, profile_key=profile_key, config_store=_CONFIG_STORE)
    rollout = _RAG_ROLLOUT.safe_status()
    registry = _KNOWLEDGE_REGISTRY.list_status(
        identity=identity,
        tenant=tenant,
        project=project,
        profile_key=profile_key,
        include_private=bool(identity is not None and tenant is not None),
    )
    eval_gate = summarize_records_eval_gate(_KNOWLEDGE_REGISTRY.records(), root=_ROOT)
    config_migration = _config_migration_status()
    online_events, online_event_coverage = _recent_rag_events(
        tenant_id=tenant.tenant_id if tenant is not None else None,
        project=project,
        profile_key=profile_key,
    )
    online_metrics = build_online_rag_metrics(online_events)
    ops = build_ragflow_ops_snapshot(_KNOWLEDGE_REGISTRY.records(), data.get("providers") or [])
    data["rollout"] = rollout
    data["knowledge_registry"] = {
        "summary": registry["summary"],
        "state": registry["state"],
    }
    data["eval_gate"] = eval_gate
    data["online_metrics"] = online_metrics
    data["online_metrics_coverage"] = online_event_coverage
    data["ops"] = ops
    data.setdefault("runtime", {})["gray_rollout_enabled"] = bool(rollout.get("enabled"))
    data.setdefault("runtime", {})["global_kill_switch"] = bool(rollout.get("global_kill_switch"))
    data.setdefault("runtime", {})["knowledge_registry_runtime_enabled"] = registry["summary"]["runtime_enabled"]
    data.setdefault("runtime", {})["rag_eval_gate_passed"] = eval_gate["summary"]["failed"] == 0
    data.setdefault("runtime", {})["rag_online_acl_leak_zero"] = online_metrics["hard_gates"]["acl_leak_count_zero"]
    data.setdefault("runtime", {})["rag_prompt_injection_scan_enabled"] = True
    data.setdefault("runtime", {})["rag_answer_citation_validation_enabled"] = True
    data.setdefault("hard_gates", {})["gray_rollout_requires_admin_audit"] = True
    data.setdefault("hard_gates", {})["global_kill_switch_overrides_allowlist"] = True
    data.setdefault("hard_gates", {})["knowledge_registry_metadata_eval_rollout_required"] = True
    data.setdefault("hard_gates", {})["rag_eval_gate_blocks_rollout"] = True
    data.setdefault("hard_gates", {})["rag_eval_acl_secret_leak_zero"] = True
    data.setdefault("hard_gates", {})["rag_online_acl_leak_zero"] = online_metrics["hard_gates"]["acl_leak_count_zero"]
    data.setdefault("hard_gates", {})["rag_prompt_injection_chunks_blocked"] = True
    data.setdefault("hard_gates", {})["rag_generated_answer_citation_validated"] = True
    data.setdefault("hard_gates", {})["config_db_requires_approval_before_active"] = True
    data["config_migration"] = config_migration
    data["runtime_config"] = _runtime_config_status()
    return data


def _recent_rag_events(
    *,
    tenant_id: str | None,
    project: str | None,
    profile_key: str | None,
    limit: int = 1000,
) -> tuple[list[dict], str]:
    if not tenant_id:
        return [], "no_telemetry:caller_scope_missing"
    list_recent = require_repository_capability(_RUN_EVENTS, "list_recent")
    rows = list_recent(tenant_id, project=project, limit=bounded_limit(limit, default=1000, maximum=1000))
    if profile_key:
        rows = [row for row in rows if str(row.get("agent_profile") or "") in {"", str(profile_key)}]
    return (
        [row for row in rows if str(row.get("event_type") or "").startswith("rag_")],
        "available",
    )


def _refresh_rag_runtime() -> None:
    global _KNOWLEDGE_REGISTRY, _RAG_REGISTRY, _RAG_ROLLOUT
    _KNOWLEDGE_REGISTRY = KnowledgeRegistryStore.from_config(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)
    _RAG_ROLLOUT = RagRolloutStore.from_config(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)
    _RAG_REGISTRY = build_rag_registry(_EFFECTIVE_CFG, config_store=_CONFIG_STORE)


def _reload_runtime_config(*, fail_closed: bool = True) -> dict:
    global _EFFECTIVE_CFG, _CONFIG_RUNTIME_STATE, _BUDGET_POLICY, _FILE_CENTER_CFG, _FILE_CENTER_STORE, _FILE_CENTER_SERVICE
    previous_generation = int((_CONFIG_RUNTIME_STATE or {}).get("generation") or 0)
    next_cfg, state = _build_effective_runtime_config(CFG, _CONFIG_STORE)
    state["generation"] = previous_generation + 1
    if state.get("errors") and fail_closed:
        _CONFIG_RUNTIME_STATE = {
            **_CONFIG_RUNTIME_STATE,
            **state,
            "last_reload_ok": False,
            "kept_previous_runtime": True,
        }
        raise RuntimeError("runtime_config_reload_failed")
    _EFFECTIVE_CFG = next_cfg
    _CONFIG_RUNTIME_STATE = {**state, "kept_previous_runtime": False}
    _BUDGET_POLICY = BudgetPolicy.from_config(_EFFECTIVE_CFG.get("budget", {}))
    _FILE_CENTER_CFG = FileCenterConfig.from_config(_EFFECTIVE_CFG)
    _FILE_CENTER_STORE = FileCenterStore(_FILE_CENTER_CFG)
    _FILE_CENTER_SERVICE = FileCenterService(
        _FILE_CENTER_STORE,
        RagFlowIngestionAdapter.from_root_config(_EFFECTIVE_CFG),
        config=_FILE_CENTER_CFG,
    )
    set_document_policy_checker(_FILE_CENTER_STORE.document_filter_reason)
    _refresh_rag_runtime()
    return _runtime_config_status()


def _runtime_config_status() -> dict:
    state = copy.deepcopy(_CONFIG_RUNTIME_STATE)
    state["draining"] = bool(_RUNTIME_DRAINING)
    state["readiness"] = _runtime_config_readiness()
    state["state_backends"] = {
        "versioned_config": getattr(_CONFIG_STORE, "backend", "unknown"),
        "persistence": _PERSISTENCE.backend,
        "approvals": getattr(_PERSISTENCE, "approvals_backend", "sqlite"),
        "rag_knowledge": "versioned_config" if _domain_has_active_config(DOMAIN_RAG_KNOWLEDGE) else "bootstrap_or_state_file",
        "rag_rollout": "versioned_config" if _domain_has_active_config(DOMAIN_RAG_ROLLOUT) else "bootstrap_or_state_file",
        "skill_supply_chain": _skill_supply_chain_backend_status(),
    }
    return state


def _runtime_config_readiness() -> dict:
    errors = list((_CONFIG_RUNTIME_STATE or {}).get("errors") or [])
    production_pg = _PERSISTENCE.backend == "pg"
    approval_pg = getattr(_PERSISTENCE, "approvals_backend", "sqlite") == "pg"
    skill_backend = _skill_supply_chain_backend_status()
    skill_multi_replica_ready = bool(skill_backend.get("multi_replica_ready"))
    failed = []
    if _RUNTIME_DRAINING:
        failed.append("runtime_draining")
    if errors:
        failed.append("runtime_config_reload_errors")
    if production_pg and not approval_pg:
        failed.append("approval_state_not_pg_backed")
    if production_pg and not skill_multi_replica_ready:
        failed.append("skill_supply_chain_state_not_multi_replica_ready")
    return {
        "ok": not failed,
        "production_pg": production_pg,
        "failed_gates": failed,
        "fail_closed": bool(failed),
        "db_failure_policy": "keep_known_active_or_fail_closed",
    }


def _skill_supply_chain_backend_status() -> dict:
    raw = ((CFG.get("skills") or {}).get("supply_chain") or {}) if isinstance(CFG, dict) else {}
    backend = str(raw.get("storage_backend") or "file").lower()
    shared_archive = bool(raw.get("shared_archive_dir") or raw.get("object_store"))
    return {
        "backend": backend,
        "state": "pg" if backend == "pg" else "file",
        "archive": "shared" if shared_archive else "local",
        "multi_replica_ready": backend == "pg" and shared_archive,
        "fail_closed_in_pg_production": backend != "pg" or not shared_archive,
    }


def _config_domain_file_snapshot(domain: str) -> dict:
    if domain == DOMAIN_RAG_KNOWLEDGE:
        return _KNOWLEDGE_REGISTRY.file_state()
    if domain == DOMAIN_RAG_ROLLOUT:
        return _RAG_ROLLOUT.file_state()
    if domain == DOMAIN_RAG_EVAL_THRESHOLDS:
        return _rag_eval_thresholds_snapshot()
    if domain == DOMAIN_HTTP_MCP_BETA_SERVERS:
        return _http_mcp_beta_servers_snapshot()
    if domain == DOMAIN_SKILL_SUPPLY_CHAIN_POLICY:
        return _skill_supply_chain_policy_snapshot()
    if domain == DOMAIN_SANDBOX_NETWORK_EXCEPTIONS:
        return _sandbox_network_exceptions_snapshot()
    if domain == DOMAIN_MEMORY_POLICY:
        return _default_memory_policy()
    raise ValueError("config_domain_not_supported")


def _domain_has_active_config(domain: str) -> bool:
    try:
        return _CONFIG_STORE.active_payload(domain) is not None
    except Exception:
        return False


def _domain_managed_response(domain: str) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "domain_managed_by_versioned_config",
            "domain": domain,
            "required_endpoint": "/v1/admin/config/migration",
            "fail_closed": True,
        },
        status_code=409,
    )


def _rag_eval_thresholds_snapshot() -> dict:
    rag = dict(CFG.get("rag") or {})
    return {
        "schema_version": "p1-close.rag-eval-thresholds.v1",
        "default_score_threshold": rag.get("default_score_threshold"),
        "min_citations": rag.get("min_citations"),
        "thresholds": {
            "acl_leak_count": 0,
            "secret_leak_count": 0,
            "citation_precision_min": 0.95,
            "no_answer_precision_min": 0.90,
            "answerable_accuracy_min": 0.85,
        },
        "approval_required_for_threshold_change": True,
    }


def _http_mcp_beta_servers_snapshot() -> dict:
    try:
        specs = load_mcp_config(_ROOT / "extensions_config.json")
    except Exception:
        specs = []
    servers = [spec.safe_dict() for spec in specs if spec.transport == "http"]
    contracts = [static_http_mcp_contract(spec) for spec in specs if spec.transport == "http"]
    return {
        "schema_version": "p1-close.http-mcp-beta-servers.v1",
        "production_enabled": False,
        "servers": servers,
        "live_contracts": contracts,
        "hard_rules": {
            "endpoint_allowlist_required": True,
            "oauth_secretref_required": True,
            "beta_scope_required": True,
            "arbitrary_url_ingestion_open": False,
        },
    }


def _runtime_http_mcp_specs():
    payload = (_EFFECTIVE_CFG.get("http_mcp") or {}).get("beta_servers_runtime")
    if isinstance(payload, dict):
        return load_mcp_config({"servers": payload.get("servers") or []})
    return load_mcp_config(_ROOT / "extensions_config.json")


def _mcp_registered_names() -> set[str]:
    if _MCP_MANAGER is None:
        return set()
    return {
        item.registration_name
        for item in getattr(_MCP_MANAGER, "descriptors", []) or []
        if getattr(item, "enabled", False)
    }


async def _refresh_mcp_runtime(reason: str = "runtime_reload") -> dict:
    global _ALL_TOOLS, _TOOL_PERMISSIONS
    if _MCP_MANAGER is None:
        return {"loaded": False, "reason": "mcp_manager_not_loaded"}
    old_mcp_names = _mcp_registered_names()
    reserved = (set(_REGISTRY.names()) | set(_SUB_REGISTRY.names())) - old_mcp_names
    try:
        proxies = await _MCP_MANAGER.refresh_specs(_runtime_http_mcp_specs(), existing_tool_names=reserved)
    except Exception as exc:
        return {
            "loaded": True,
            "ok": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "runtime": _MCP_MANAGER.runtime_status(),
        }
    for name in old_mcp_names:
        _REGISTRY.unregister(name)
        _SUB_REGISTRY.unregister(name)
        _TOOL_PERMISSIONS.pop(name, None)
    for proxy in proxies:
        _register_both(proxy)
    _TOOL_PERMISSIONS.update(_MCP_MANAGER.tool_permission_map())
    _ALL_TOOLS = _REGISTRY.names()
    return {
        "loaded": True,
        "ok": True,
        "reason": reason,
        "registered_tools": [tool.name for tool in proxies],
        "runtime": _MCP_MANAGER.runtime_status(),
    }


def _skill_supply_chain_policy_snapshot() -> dict:
    status = _SKILL_SUPPLY_CHAIN.status()
    return {
        "schema_version": "p1-close.skill-supply-chain-policy.v1",
        "policy": {
            "community_auto_install_open": False,
            "auto_skill_learning_open": False,
            "requires_proposal_approval": True,
            "signature_required_for_internal_prod": True,
            "dependencies_auto_installed": False,
        },
        "status": status,
    }


def _sandbox_network_exceptions_snapshot() -> dict:
    ragflow = dict((CFG.get("rag") or {}).get("ragflow") or {})
    return {
        "schema_version": "p1-close.sandbox-network-exceptions.v1",
        "ragflow_private_exception": {
            "allowed_base_urls": list(ragflow.get("allowed_base_urls") or []),
            "allow_private_base_urls": bool(ragflow.get("allow_private_base_urls")),
            "approved": bool(ragflow.get("allow_private_base_urls")),
        },
        "http_mcp_exceptions": _http_mcp_beta_servers_snapshot().get("servers", []),
        "defaults": {
            "private_network_block_default": True,
            "metadata_endpoint_block_default": True,
            "localhost_block_default": True,
            "endpoint_allowlist_required": True,
        },
    }


def _config_migration_status() -> dict:
    domains = {
        domain: _CONFIG_STORE.status(domain, file_snapshot=_config_domain_file_snapshot(domain))
        for domain in sorted(P1_CLOSE_DOMAINS)
    }
    return {
        "schema_version": "p1-close.config-migration.v1",
        "scope": {
            "migrated_domains": sorted(P1_CLOSE_DOMAINS),
            "p1_5_domains": sorted(P1_5_DOMAINS),
            "profile_budget_skill_mcp_migrated": "partial",
            "bootstrap_fallback": True,
        },
        "domains": domains,
        "summary": {
            "domain_count": len(domains),
            "active_count": sum(1 for item in domains.values() if item.get("active_version") is not None),
            "proposed_count": sum(int(item.get("proposed_count") or 0) for item in domains.values()),
            "approved_count": sum(int(item.get("approved_count") or 0) for item in domains.values()),
            "diff_count": sum(int((item.get("file_vs_active_diff") or {}).get("count") or 0) for item in domains.values()),
            "store_backend": getattr(_CONFIG_STORE, "backend", "unknown"),
            "runtime_generation": int((_CONFIG_RUNTIME_STATE or {}).get("generation") or 0),
            "runtime_reload_ok": bool((_CONFIG_RUNTIME_STATE or {}).get("last_reload_ok", True)),
        },
        "hard_rules": {
            "config_yaml_bootstrap_fallback": True,
            "unapproved_active_write_allowed": False,
            "delete_file_config_path_allowed": False,
            "secret_plaintext_allowed": False,
            "db_failure_fallback": "known_active_or_bootstrap",
            "legacy_state_api_bypass_allowed": False,
        },
    }


def _repo_path(value: str | Path | None, default: str) -> Path:
    path = Path(str(value or default))
    return path if path.is_absolute() else _ROOT / path


def _repo_relative(path: Path) -> str:
    try:
        return str(path.relative_to(_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _rollout_request_scope(request_id: str) -> dict | None:
    state = _RAG_ROLLOUT.read()
    for item in state.get("requests") or []:
        if item.get("request_id") == request_id:
            return dict(item.get("scope") or {})
    return None


def _rollout_eval_gate_for_request(request_id: str) -> dict | None:
    scope = _rollout_request_scope(request_id)
    if scope is None:
        return None
    return rollout_scope_eval_gate(
        _KNOWLEDGE_REGISTRY.records(),
        list(scope.get("knowledge_ids") or []),
        root=_ROOT,
    )


def _mcp_governance_data(project: str | None = None) -> dict:
    if _MCP_MANAGER is None:
        return {
            "servers": {"total": 0, "unhealthy": 0, "disabled": 0},
            "tools": {
                "total": 0,
                "enabled": 0,
                "disabled": 0,
                "requires_approval": 0,
                "write_or_high_risk": 0,
                "missing_approval_adapter": 0,
            },
            "adapter_registry": {"registered": []},
        }
    tools = _MCP_MANAGER.safe_tools(project=project, include_disabled=True)
    servers = _MCP_MANAGER.safe_servers()
    adapter_registry = {"registered": []}
    adapters = getattr(_MCP_MANAGER, "approval_adapters", None)
    safe_dict = getattr(adapters, "safe_dict", None)
    if callable(safe_dict):
        adapter_registry = safe_dict()
    return {
        "servers": {
            "total": len(servers),
            "unhealthy": sum(1 for item in servers if item.get("health", {}).get("status") == "unhealthy"),
            "disabled": sum(1 for item in servers if not item.get("enabled")),
        },
        "tools": {
            "total": len(tools),
            "enabled": sum(1 for item in tools if item.get("enabled")),
            "disabled": sum(1 for item in tools if not item.get("enabled")),
            "requires_approval": sum(1 for item in tools if item.get("requires_approval")),
            "write_or_high_risk": sum(
                1 for item in tools
                if item.get("side_effect") == "write" or item.get("risk_level") == "high"
            ),
            "missing_approval_adapter": sum(
                1 for item in tools if item.get("disabled_reason") == "missing_approval_adapter"
            ),
            "missing_sandbox_profile": sum(
                1 for item in tools if item.get("disabled_reason") == "missing_sandbox_profile"
            ),
            "network_allowlist": sum(1 for item in tools if item.get("network_access") == "allowlist"),
            "missing_network_allowlist": sum(
                1 for item in tools if item.get("disabled_reason") == "missing_network_allowlist"
            ),
        },
        "adapter_registry": adapter_registry,
    }


SANDBOX_PROFILES = ("none", "read_only", "workspace_rw", "network_off", "network_allowlist", "high_risk_isolated")


def _sandbox_required(item: dict) -> bool:
    return item.get("risk_level") == "high" or item.get("side_effect") == "write" or item.get("action") == "write"


def _sandbox_governance_data(project: str | None = None) -> dict:
    tools = list_tool_catalog(project, include_system=True, include_disabled=True)
    if _MCP_MANAGER is not None:
        catalog_entries = getattr(_MCP_MANAGER, "catalog_entries", None)
        if callable(catalog_entries):
            tools.extend(catalog_entries(project, include_disabled=True))
        else:
            tools.extend(_MCP_MANAGER.safe_tools(project=project, include_disabled=True))
    skills = _SKILLS.admin_skill_dicts()
    if project:
        skills = [item for item in skills if item.get("project") in {project, "all", "system", "global"}]
    required_tools = [item for item in tools if _sandbox_required(item)]
    missing_tool_sandbox = [item for item in required_tools if not item.get("sandbox_profile")]
    high_skills = [item for item in skills if item.get("risk_level") == "high"]
    missing_skill_sandbox = [item for item in high_skills if not item.get("sandbox_profile")]
    return {
        "schema_version": "p1-6.sandbox.v1",
        "profiles": list(SANDBOX_PROFILES),
        "tools": {
            "total": len(tools),
            "sandbox_required": len(required_tools),
            "missing_sandbox_profile": len(missing_tool_sandbox),
            "network_allowlist": sum(1 for item in tools if item.get("network_access") == "allowlist"),
            "missing_network_allowlist": sum(
                1 for item in tools
                if item.get("network_access") == "allowlist" and not item.get("network_allowlist")
            ),
            "disabled_missing_sandbox_profile": sum(
                1 for item in tools if item.get("disabled_reason") == "missing_sandbox_profile"
            ),
        },
        "skills": {
            "total": len(skills),
            "high_risk": len(high_skills),
            "missing_sandbox_profile": len(missing_skill_sandbox),
            "network_allowlist": sum(1 for item in skills if item.get("network_access") == "allowlist"),
        },
        "network": {
            "private_network_block_default": True,
            "metadata_endpoint_block_default": True,
            "localhost_block_default": True,
            "endpoint_allowlist_required": True,
            "redirect_validation_required": True,
            "dns_resolved_ip_validation_required": True,
            "arbitrary_url_ingestion_open": False,
            "http_oauth_mcp_production_open": False,
            "runtime_exceptions": copy.deepcopy((_EFFECTIVE_CFG.get("sandbox") or {}).get("network_exceptions") or {}),
            "runtime_config_source": "versioned_config_db"
            if (_CONFIG_RUNTIME_STATE.get("domains") or {}).get(DOMAIN_SANDBOX_NETWORK_EXCEPTIONS, {}).get("active")
            else "bootstrap_config",
        },
        "hard_gates": {
            "undeclared_high_risk_tool_fail_closed": not missing_tool_sandbox,
            "undeclared_high_risk_skill_fail_closed": not missing_skill_sandbox,
            "private_network_block_default": True,
            "metadata_endpoint_block_default": True,
            "localhost_block_default": True,
            "community_skills_auto_install_open": False,
            "arbitrary_url_ingestion_open": False,
        },
    }


def _http_oauth_mcp_beta_status(project: str | None = None) -> dict:
    runtime_status_fn = getattr(_MCP_MANAGER, "runtime_status", None) if _MCP_MANAGER is not None else None
    if _MCP_MANAGER is not None:
        servers = _MCP_MANAGER.safe_servers()
        tools = _MCP_MANAGER.safe_tools(project=project, include_disabled=True)
        specs = list(getattr(_MCP_MANAGER, "specs", []) or [])
    else:
        try:
            specs = _runtime_http_mcp_specs()
            servers = [spec.safe_dict() | {"health": {"status": "not_loaded", "tool_count": 0}} for spec in specs]
        except Exception:
            specs = []
            servers = []
        tools = []
    http_servers = [
        item for item in servers
        if item.get("transport") == "http" and (not project or item.get("project") == project)
    ]
    http_tools = [item for item in tools if item.get("mcp_transport") == "http"]
    contracts = [
        static_http_mcp_contract(spec)
        for spec in specs
        if spec.transport == "http" and (not project or spec.project == project)
    ]
    return {
        "schema_version": "p1h-5.http_oauth_mcp_beta.v1",
        "production_enabled": False,
        "beta_enabled": any(item.get("enabled") and item.get("beta_enabled") for item in http_servers),
        "servers": http_servers,
        "contracts": contracts,
        "summary": {
            "total": len(http_servers),
            "enabled": sum(1 for item in http_servers if item.get("enabled")),
            "beta_enabled": sum(1 for item in http_servers if item.get("beta_enabled")),
            "kill_switch": sum(1 for item in http_servers if item.get("kill_switch")),
            "oauth_bearer": sum(1 for item in http_servers if item.get("auth_type") == "oauth_bearer"),
            "loaded_tools": len(http_tools),
            "disabled_tools": sum(1 for item in http_tools if not item.get("enabled")),
            "live_contract_ready": sum(1 for item in contracts if item.get("ok")),
            "missing_approval_adapter": sum(
                1 for item in http_tools if item.get("disabled_reason") == "missing_approval_adapter"
            ),
        },
        "hard_gates": {
            "production_default_closed": True,
            "endpoint_allowlist_required": True,
            "oauth_secretref_required": True,
            "beta_scope_required": True,
            "rate_limit_required": True,
            "timeout_required": True,
            "server_kill_switch_supported": True,
            "write_high_requires_approval_adapter": True,
            "oauth_token_plaintext_allowed": False,
        },
        "runtime_config": {
            "source": "versioned_config_db"
            if (_CONFIG_RUNTIME_STATE.get("domains") or {}).get(DOMAIN_HTTP_MCP_BETA_SERVERS, {}).get("active")
            else "extensions_config_json",
            "requires_process_reload_for_registered_tools": False,
            "hot_refresh_supported": True,
            "runtime_status": runtime_status_fn() if callable(runtime_status_fn) else {"loaded": _MCP_MANAGER is not None},
        },
    }


def _skill_supply_chain_status() -> dict:
    status = _SKILL_SUPPLY_CHAIN.status()
    status["runtime_policy"] = copy.deepcopy(((_EFFECTIVE_CFG.get("skills") or {}).get("supply_chain") or {}).get("runtime_policy") or {})
    status["runtime_config_source"] = (
        "versioned_config_db"
        if (_CONFIG_RUNTIME_STATE.get("domains") or {}).get(DOMAIN_SKILL_SUPPLY_CHAIN_POLICY, {}).get("active")
        else "bootstrap_config"
    )
    status["state_backend"] = _skill_supply_chain_backend_status()
    status["p1h5"] = {
        "real_signature_verification": True,
        "scanner_severity_context": True,
        "per_file_hash_diff": True,
        "skill_md_unified_diff": True,
        "atomic_install": True,
        "true_rollback": True,
        "quarantine_cleanup": True,
    }
    return status


def _p1_close_status_data(
    *,
    project: str | None,
    profile_key: str | None,
    rag: dict | None = None,
    sandbox: dict | None = None,
    http_oauth_mcp_beta: dict | None = None,
    skill_supply_chain: dict | None = None,
    memory_governance: dict | None = None,
) -> dict:
    rag = rag or _rag_status_data(project=project, profile_key=profile_key)
    sandbox = sandbox or _sandbox_governance_data(project)
    http_oauth_mcp_beta = http_oauth_mcp_beta or _http_oauth_mcp_beta_status(project)
    skill_supply_chain = skill_supply_chain or _skill_supply_chain_status()
    memory_governance = memory_governance or {
        "summary": {},
        "pending_review": 0,
        "policy": _memory_policy(),
    }
    rag = _with_rag_evidence_reports(rag)
    pg_dsn = str((CFG.get("persistence") or {}).get("pg_dsn") or "").strip()
    pg_report = _load_json_report("data/p1-close-pg-migration-report.json") or p1_close_pg_migration_report(dsn_present=bool(pg_dsn))
    live_contract = _load_json_report("data/http-mcp-live-contract-report.json")
    contracts = http_oauth_mcp_beta.get("contracts") or []
    regression = {
        "passed": _p1_close_regression_evidence_passed(),
        "source": "data/p1-close-readiness-report.json",
    }
    return build_p1_close_readiness(
        rag_status=rag,
        config_migration=rag.get("config_migration") or _config_migration_status(),
        http_mcp=http_oauth_mcp_beta,
        skill_supply_chain=skill_supply_chain,
        memory_governance=memory_governance,
        sandbox=sandbox,
        pg_migration=pg_report,
        http_mcp_live_contract=live_contract or (contracts[0] if contracts else {}),
        regression=regression,
    )


def _with_rag_evidence_reports(rag: dict) -> dict:
    enriched = dict(rag)
    readiness = _load_json_report("data/ragflow-p1-corpus/ragflow_readiness_report.json")
    if readiness:
        enriched["readiness"] = readiness
    eval_report = _load_json_report("data/ragflow-p1-corpus/ragflow_eval_gate_report.json")
    if eval_report:
        enriched["eval_gate"] = {
            "summary": summarize_eval_gate_report(eval_report),
            "data": [eval_report],
        }
        metrics = eval_report.get("metrics") or {}
        enriched.setdefault("hard_gates", {})["rag_eval_acl_secret_leak_zero"] = bool(
            metrics.get("acl_leak_count", 1) == 0 and metrics.get("secret_leak_count", 1) == 0
        )
    return enriched


def _p1_close_regression_evidence_passed() -> bool:
    report = _load_json_report("data/p1-close-readiness-report.json") or {}
    gates = report.get("gates") or {}
    return bool(gates.get("p0_p1_regression_passed") is True)


def _load_json_report(path: str) -> dict | None:
    report_path = _ROOT / path
    if not report_path.exists():
        return None
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _project_key(request: Request, explicit_profile: str | None = None) -> str:
    """解析本请求的项目 key（会话/记忆命名空间）。

    与 chat 同源的优先级：显式 profile_key（query/body）> X-Vango-Agent-Profile 头 >
    X-Vango-Project 头 > 默认项目。profile 命中时命名空间走 profile.project_code，
    确保 chat 与 /v1/conversations、/v1/memories 落在同一项目桶（避免 body 选 profile 时串桶）。
    """
    return _request_project_key(request, explicit_profile=explicit_profile)


def _request_project_key(
    request: Request,
    *,
    explicit_project: str | None = None,
    explicit_profile: str | None = None,
) -> str:
    header_project = (request.headers.get("x-vango-project") or "").strip()
    requested_project = (explicit_project or header_project or "").strip() or None
    if explicit_project and header_project and explicit_project != header_project:
        raise ScopeResolutionError("project_selector_conflict", explicit_project)
    resolved = resolve_project_scope(
        _PROJECTS,
        requested_project=requested_project,
        requested_profile=_profile_key(request, explicit_profile),
        profile_lookup=_licensed_profile,
    )
    return resolved.project.key


def _profile_key(request: Request, explicit: str | None = None) -> str | None:
    key = (explicit or request.headers.get("x-vango-agent-profile") or "").strip()
    return key or None


def _default_profile_for_project(project_key: str):
    """Resolve the single enabled Agent Profile owned by a project.

    The public workspace route is project-scoped (``/agent/:project``) and may
    omit an explicit profile selector.  Each built-in project currently owns a
    single profile; binding it here keeps persona, knowledge and audit scope
    aligned without treating profile metadata as an authorization grant.
    """
    exact = _licensed_profile(project_key)
    if exact is not None and exact.project_code == project_key:
        return exact
    matches = [
        profile
        for profile in _AGENT_PROFILES.values()
        if profile.enabled
        and _LICENSE_SERVICE.is_profile_allowed(profile.key)
        and profile.project_code == project_key
    ]
    return matches[0] if len(matches) == 1 else None


def _control_plane_read_scope(
    request: Request,
    ident: Identity,
    *,
    project: str | None = None,
    profile_key: str | None = None,
    profile_applicable: bool = True,
) -> dict[str, str | None]:
    """Return the server-resolved scope attached to Control Plane read DTOs.

    A response never echoes an unvalidated selector.  The explicit
    ``profile_scope`` marker distinguishes a project aggregate (for example
    approval counts) from an accidental omission of a profile filter.
    """
    tenant = _tenant_context(ident, request)
    requested_profile = _profile_key(request, profile_key)
    project_key = _request_project_key(
        request,
        explicit_project=project,
        explicit_profile=requested_profile,
    )
    profile = _licensed_profile(requested_profile)
    if requested_profile and profile is None:
        raise ScopeResolutionError("unknown_profile", requested_profile)
    return {
        "tenant_id": tenant.tenant_id,
        "project": project_key,
        "profile_key": profile.key if profile_applicable and profile else None,
        "profile_scope": "exact" if profile_applicable else "not_applicable",
    }


def _file_center_project_key(request: Request) -> str:
    return _file_center_scope(request)[0]


def _file_center_scope(request: Request, explicit_profile: str | None = None) -> tuple[str, str]:
    """Resolve File Center project/profile without silently widening scope."""
    resolved = resolve_project_scope(
        _PROJECTS,
        requested_project=request.headers.get("x-vango-project"),
        requested_profile=_profile_key(request, explicit_profile),
        profile_lookup=_licensed_profile,
    )
    return resolved.project.key, resolved.profile_key or ""


def _file_permission_denied(ident: Identity, project_key: str, action: str) -> JSONResponse | None:
    permissions = set(ident.permissions or [])
    roles = set(ident.roles or [])
    if "*" in permissions or (_ADMIN_ROLES & roles):
        return None
    explicit = {
        f"agent:{project_key}:file:{action}",
        f"agent:{project_key}:file:*",
    }
    if explicit & permissions:
        return None
    if any(str(code).startswith(f"agent:{project_key}:") for code in permissions):
        return None
    return JSONResponse(
        {
            "detail": "no file-center permission",
            "project": project_key,
            "action": action,
            "required_permissions": sorted(explicit),
        },
        status_code=403,
    )


async def _read_upload_file_limited(file: UploadFile, max_bytes: int) -> tuple[bytes, int]:
    data = bytearray()
    size = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > max_bytes:
            raise FileValidationError("file_too_large", f"file too large, limit {max_bytes // 1024 // 1024}MB")
        data.extend(chunk)
    return bytes(data), size


async def _automation_ticker() -> None:
    """定时任务心跳：进程内每 tick_seconds 触发一次 fire_due（到期任务批跑）。

    begin_run 的条件 UPDATE（running 0→1）即互斥锁，天然防重复触发；
    kill-switch / scheduler_enabled 双闸在 fire_due 内生效。单次迭代异常只记日志不退出。
    """
    interval = max(5, int((_EFFECTIVE_CFG.get("automation") or {}).get("tick_seconds") or 30))
    logger.info("automation ticker started: interval=%ss", interval)
    while True:
        await asyncio.sleep(interval)
        try:
            _LICENSE_SERVICE.refresh_if_changed()
            _LICENSE_SERVICE.require_runtime(operation="automation.ticker")
            _LICENSE_SERVICE.require("automation.run", operation="automation.ticker")
            runs = await _scheduler().fire_due(tenant_id=None, limit=20)
            if runs:
                logger.info("automation ticker fired %d run(s)", len(runs))
        except asyncio.CancelledError:
            raise
        except EditionDeniedError:
            # Expected while an enforce-mode production deployment is waiting
            # for a valid license; the watcher can unlock the next iteration.
            continue
        except Exception:
            logger.exception("automation ticker iteration failed")


async def _file_center_ticker() -> None:
    """Process file-center indexing jobs in-process for the current MVP deployment."""
    interval = max(3, int(_FILE_CENTER_CFG.tick_seconds or 10))
    logger.info("file center ticker started: interval=%ss", interval)
    while True:
        await asyncio.sleep(interval)
        try:
            _LICENSE_SERVICE.refresh_if_changed()
            _LICENSE_SERVICE.require_runtime(operation="file_center.ticker")
            jobs = await _FILE_CENTER_SERVICE.run_due_once(limit=5)
            if jobs:
                logger.info("file center ticker processed %d job(s)", len(jobs))
        except asyncio.CancelledError:
            raise
        except EditionDeniedError:
            continue
        except Exception:
            logger.exception("file center ticker iteration failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动期异步装配工具：mcp 用 await discover（不再 asyncio.run，兼容 uvicorn）+ 超时 + 失败降级 inproc。"""
    global _ALL_TOOLS, _MCP_MANAGER, _TOOL_PERMISSIONS
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        try:
            await asyncio.to_thread(_COMMUNITY_WORKSPACE_RUNTIME.bootstrap)
        except Exception as exc:
            error_code = getattr(
                exc,
                "code",
                "COMMUNITY_WORKSPACE_BOOTSTRAP_FAILED",
            )
            logger.error("community workspace bootstrap failed: code=%s", error_code)
            raise TenantPolicyError(
                f"Refusing to start: community workspace bootstrap failed ({error_code})"
            ) from exc
    if _TOOLS_MODE == "mcp":
        try:
            _MCP_MANAGER = McpManager(_runtime_http_mcp_specs(), cwd=str(_ROOT), projects=_PROJECTS)
            reserved = set(_REGISTRY.names()) | {"task", "activate_skill", "remember"}
            tools = await _MCP_MANAGER.discover_enabled_servers(existing_tool_names=reserved)
            for p in tools:
                _register_both(p)
            _TOOL_PERMISSIONS.update(_MCP_MANAGER.tool_permission_map())
            if _SUB_REGISTRY.names():
                logger.info("mcp tools loaded: names=%s", _SUB_REGISTRY.names())
            else:
                raise RuntimeError("MCP discover 返回空工具集")
        except Exception as e:  # 超时/连接失败/空集 → 降级 inproc，不让网关起不来
            logger.warning("mcp discover failed, falling back to inproc: %s: %s", type(e).__name__, e)
            await asyncio.to_thread(_register_project_tools)  # 同步 pkl load 卸到线程池，不阻塞事件循环
            logger.info("inproc tools loaded after fallback: names=%s", _SUB_REGISTRY.names())
    else:
        await asyncio.to_thread(_register_project_tools)  # 同步 pkl load(~57MB)卸到线程池
        logger.info("inproc tools loaded: names=%s", _SUB_REGISTRY.names())
    # lead 专属工具 + 可用工具集（数据工具就绪后）
    _REGISTRY.register(
        TaskTool(
            SubagentExecutor(
                _build_sub_loop,
                workspace_binding_required=_COMMUNITY_WORKSPACE_RUNTIME.enabled,
            )
        )
    )
    _REGISTRY.register(ActivateSkillTool(_SKILLS))  # 模型自主激活技能（仅 lead）
    _REGISTRY.register(RememberTool(_MEMORY, _EMB))  # 长期记忆写入（仅 lead）
    # 现有 run_skill_script 仍与 Agent 同容器/网络/挂载。production/public 必须 fail closed，
    # 直到独立 executor 真正实现并通过隔离负例。
    if _RUN_SKILL_SCRIPT_ENABLED:
        try:
            _jianyan_dsn = resolve_jianyan_dsn(CFG)
        except Exception as exc:  # noqa: BLE001 —— 缺 biao DSN 时不拦启动，仅让脚本自报缺 env
            logger.warning("jianyan dsn unresolved, run_skill_script scripts will report missing env: %s", exc)
            _jianyan_dsn = ""
        _REGISTRY.register(
            RunSkillScriptTool(
                _SKILLS,
                env_extra={"JIANYAN_DSN": _jianyan_dsn} if _jianyan_dsn else {},
            )
        )
    else:
        logger.warning("run_skill_script disabled by production/public fail-closed policy")
    _ALL_TOOLS = _REGISTRY.names()
    logger.info("lead tools ready: names=%s", _ALL_TOOLS)
    # 定时任务心跳（可用 automation.ticker_enabled: false 关闭，测试/多副本 leader 场景用）
    ticker_task: asyncio.Task | None = None
    ticker_requested = bool(
        (_EFFECTIVE_CFG.get("automation") or {}).get("ticker_enabled", True)
    )
    ticker_allowed = _LICENSE_SERVICE.allows(
        "automation.run",
        operation="automation.ticker.start",
    )
    if ticker_requested and ticker_allowed:
        ticker_task = asyncio.create_task(_automation_ticker())
    elif ticker_requested:
        logger.warning("automation ticker disabled by edition policy")
    file_ticker_task: asyncio.Task | None = None
    if bool(_FILE_CENTER_CFG.worker_enabled) and EDITION_NAME != "community":
        file_ticker_task = asyncio.create_task(_file_center_ticker())
    elif bool(_FILE_CENTER_CFG.worker_enabled):
        logger.warning("file-center provider worker disabled by community edition policy")
    license_watcher_task = asyncio.create_task(watch_edition(_LICENSE_SERVICE))
    try:
        yield
    finally:
        license_watcher_task.cancel()
        with suppress(asyncio.CancelledError):
            await license_watcher_task
        if file_ticker_task is not None:
            file_ticker_task.cancel()
            with suppress(asyncio.CancelledError):
                await file_ticker_task
        if ticker_task is not None:
            ticker_task.cancel()
            with suppress(asyncio.CancelledError):
                await ticker_task
        if _MCP_MANAGER is not None:
            await _MCP_MANAGER.close()
        if _PERSISTENCE.pg_pool is not None:
            await asyncio.to_thread(_PERSISTENCE.pg_pool.close)
            logger.info("persistence pg pool closed")


app = FastAPI(title="VangoAgent", version="0.0.2", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_methods=["*"], allow_headers=["*"], allow_credentials=False,
)
if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
    app.include_router(
        create_workspace_router(
            runtime=_COMMUNITY_WORKSPACE_RUNTIME,
            resolve_identity=_identity,
            resolve_tenant=lambda identity: _tenant_context(identity),
        )
    )


@app.middleware("http")
async def product_license_http_gate(request: Request, call_next):
    """Deployment-level fail-close before identity/RBAC and domain handlers."""

    path = request.url.path
    if request.method.upper() == "OPTIONS" or (
        request.method.upper() in {"GET", "HEAD"} and path in EDITION_REPAIR_PATHS
    ):
        return await call_next(request)
    if path.startswith("/v1/"):
        try:
            _LICENSE_SERVICE.refresh_if_changed()
            _LICENSE_SERVICE.require_runtime(operation=f"http:{request.method}:{path}")
            feature = feature_for_http_request(path, request.method)
            if feature is not None:
                _LICENSE_SERVICE.require(
                    feature,
                    operation=f"http:{request.method}:{path}",
                )
        except EditionDeniedError as exc:
            status_code = (
                503
                if _LICENSE_SERVICE.settings.purpose == "production"
                and exc.snapshot.state.value != "ENTERPRISE_VALID"
                else 403
            )
            return JSONResponse(exc.to_public_dict(), status_code=status_code)
    return await call_next(request)


@app.exception_handler(ScopeResolutionError)
async def control_plane_scope_error(_: Request, exc: ScopeResolutionError):
    """Keep invalid explicit selectors fail-closed at every route boundary."""
    return JSONResponse({"detail": exc.code, "scope": "unsupported"}, status_code=400)


@app.exception_handler(RepositoryCapabilityError)
async def repository_capability_error(_: Request, exc: RepositoryCapabilityError):
    return JSONResponse(
        {"detail": str(exc), "disposition": "unsupported", "status": "no_telemetry"},
        status_code=501,
    )


@app.exception_handler(EditionDeniedError)
async def product_license_denied(_: Request, exc: EditionDeniedError):
    status_code = (
        503
        if _LICENSE_SERVICE.settings.purpose == "production"
        and exc.snapshot.state.value != "ENTERPRISE_VALID"
        else 403
    )
    return JSONResponse(exc.to_public_dict(), status_code=status_code)


@app.exception_handler(WorkspaceBindingError)
async def workspace_binding_error(
    _: Request,
    exc: WorkspaceBindingError,
) -> JSONResponse:
    status = (
        422
        if exc.code == "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN"
        else 503
    )
    return _problem_response(
        status,
        exc.code.replace("_", " ").title(),
        "Trusted Workspace binding validation failed.",
        code=exc.code,
    )


@app.exception_handler(WorkspaceStateError)
async def workspace_state_error(
    _: Request,
    exc: WorkspaceStateError,
) -> JSONResponse:
    """Do not expose a raw repository failure when Workspace state rejects access."""

    return _problem_response(
        503,
        exc.code.replace("_", " ").title(),
        "Trusted Workspace state validation failed.",
        code=exc.code,
    )


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    thread_id: str | None = None
    user_id: str = "demo-user"
    profile_key: str | None = None
    truncate_to: int | None = None  # 编辑重发/重生成：处理前把服务端历史截断到此条数
    regenerate: bool = False  # true=历史已含本用户轮，不再追加 user 消息（重生成上一答案）
    attachments: list[dict] | None = None  # 附件元信息 [{name,chars}]，存 meta 供前端显示 chip（正文在 message 内）


_COMMUNITY_CHAT_SCOPE_HEADERS = (
    "x-tenant-id",
    "x-vango-tenant",
    "x-workspace-id",
    "x-agent-instance-id",
    "x-installation-scope-id",
)
_COMMUNITY_CHAT_SCOPE_BODY_FIELDS = frozenset(
    {
        "tenant_id",
        "workspace_id",
        "agent_instance_id",
        "installation_scope_id",
        "project_id",
        "workspace_binding",
    }
)


@app.exception_handler(RequestValidationError)
async def request_validation_error(request: Request, exc: RequestValidationError):
    if (
        _COMMUNITY_WORKSPACE_RUNTIME.enabled
        and request.url.path == "/v1/chat"
        and any(
            error.get("type") == "extra_forbidden"
            and error.get("loc")
            and error["loc"][-1] in _COMMUNITY_CHAT_SCOPE_BODY_FIELDS
            for error in exc.errors()
        )
    ):
        record_workspace_binding_rejection(
            stage="resolve",
            code="WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        )
        return _problem_response(
            422,
            "Workspace Binding Argument Forbidden",
            "Community Chat does not accept client-supplied scope identities.",
            code="WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        )
    return await request_validation_exception_handler(request, exc)


class FileActionIn(BaseModel):
    reason: str = Field("", max_length=500)


@app.get("/health")
async def health():
    # Liveness is intentionally minimal; readiness/doctor carry scoped detail.
    return {"ok": True}


@app.get("/v1/license/status")
async def public_edition_status():
    """Deliberately redacted edition status; never returns sensitive material."""

    _LICENSE_SERVICE.refresh_if_changed()
    status = _LICENSE_SERVICE.status_public()
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        workspace_status = await asyncio.to_thread(
            _COMMUNITY_WORKSPACE_RUNTIME.status_public
        )
        status["workspace_runtime"] = workspace_status
    return status


for _edition_status_compatibility_path in EDITION_STATUS_COMPATIBILITY_PATHS:
    app.add_api_route(
        _edition_status_compatibility_path,
        public_edition_status,
        methods=["GET"],
        deprecated=True,
    )


async def _gateway_readiness_status() -> dict:
    status = await asyncio.to_thread(persistence_readiness, _PERSISTENCE, CFG)
    rejection_counts, state_shadow_counts = workspace_binding_metrics_snapshot()
    status.setdefault("dependencies", {})["workspace_binding_metrics"] = {
        "ok": True,
        "content_included": False,
        "rejection_total": sum(int(value) for value in rejection_counts.values()),
        "state_shadow_total": sum(int(value) for value in state_shadow_counts.values()),
        "rejection_series": len(rejection_counts),
        "state_shadow_series": len(state_shadow_counts),
    }
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        workspace_runtime = await asyncio.to_thread(
            _COMMUNITY_WORKSPACE_RUNTIME.readiness
        )
        status.setdefault("dependencies", {})[
            "community_workspace_runtime"
        ] = workspace_runtime
        status["ok"] = bool(
            status.get("ok", True) and workspace_runtime.get("ok", False)
        )
    signing_configured = bool((CFG.get("security") or {}).get("audit_hmac_secret"))
    signing_required = is_real_or_production(CFG)
    status.setdefault("dependencies", {})["audit_signing"] = {
        "ok": signing_configured or not signing_required,
        "configured": signing_configured,
        "required": signing_required,
        "verification_status": "configured" if signing_configured else "unverifiable",
    }
    status["ok"] = bool(status.get("ok", True) and status["dependencies"]["audit_signing"]["ok"])
    runtime_status = _runtime_config_readiness()
    status.setdefault("dependencies", {})["runtime_config"] = runtime_status
    status["ok"] = bool(status.get("ok", True) and runtime_status.get("ok", True))
    _LICENSE_SERVICE.refresh_if_changed()
    license_status = _LICENSE_SERVICE.readiness()
    status.setdefault("dependencies", {})["license"] = license_status
    status["ok"] = bool(status.get("ok", True) and license_status.get("ok", True))
    mcp_required = bool(CFG.get("mcp", {}).get("readiness_required", False))
    if _MCP_MANAGER is not None:
        mcp_status = _MCP_MANAGER.readiness(required=mcp_required)
        status.setdefault("dependencies", {})["mcp"] = mcp_status
        status["ok"] = bool(status.get("ok", True) and mcp_status.get("ok", True))
    return status


def _readiness_summary_dependencies(status: dict) -> dict[str, dict]:
    summary: dict[str, dict] = {}
    dependencies = status.get("dependencies") or {}
    for name, dep in dependencies.items():
        if not isinstance(dep, dict):
            summary[str(name)] = {"ok": bool(dep), "content_included": False}
            continue
        dep_status = dep.get("status")
        ok_value = dep.get("ok")
        if ok_value is None and dep_status is not None:
            ok_value = str(dep_status).lower() not in {"error", "failed", "unhealthy", "not_ready"}
        row = {
            "ok": bool(ok_value),
            "content_included": False,
        }
        for key in (
            "status",
            "backend",
            "configured",
            "required",
            "verification_status",
            "enabled",
            "state",
            "reason",
            "generation",
            "primary",
            "secondary",
            "rejection_total",
            "state_shadow_total",
            "rejection_series",
            "state_shadow_series",
        ):
            if key in dep:
                row[key] = dep[key]
        failed_gates = dep.get("failed_gates")
        if isinstance(failed_gates, list):
            row["failed_gate_count"] = len(failed_gates)
        summary[str(name)] = row
    return summary


@app.get("/ready")
async def ready():
    status = await _gateway_readiness_status()
    if not status["ok"]:
        return JSONResponse(status, status_code=503)
    return status


@app.get("/v1/admin/readiness-summary")
async def admin_readiness_summary(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    status = await _gateway_readiness_status()
    body = {
        "ok": bool(status.get("ok")),
        "tenant_id": tenant.tenant_id,
        "dependencies": _readiness_summary_dependencies(status),
        "summary": {
            "source": "authorized_admin_summary",
            "content_included": False,
            "dependency_count": len((status.get("dependencies") or {})),
            "public_ready_dependency": False,
        },
    }
    if not status.get("ok"):
        return JSONResponse(body, status_code=503)
    return body


def _workspace_binding_metrics_text() -> str:
    rejection_counts, state_shadow_counts = workspace_binding_metrics_snapshot()
    text = (
        "\n# HELP vango_workspace_binding_rejection_total "
        "Trusted Workspace binding rejections by fixed stage and reason.\n"
        "# TYPE vango_workspace_binding_rejection_total counter\n"
    )
    for (stage, reason), count in sorted(rejection_counts.items()):
        text += (
            "vango_workspace_binding_rejection_total"
            f'{{stage="{stage}",reason="{reason}"}} {count}\n'
        )
    text += (
        "# HELP vango_workspace_binding_state_shadow_total "
        "Workspace binding state shadow attempts by fixed key class.\n"
        "# TYPE vango_workspace_binding_state_shadow_total counter\n"
    )
    for key_class, count in sorted(state_shadow_counts.items()):
        text += (
            "vango_workspace_binding_state_shadow_total"
            f'{{key_class="{key_class}"}} {count}\n'
        )
    return text


@app.get("/metrics")
async def metrics(request: Request, project: str | None = None, limit: int = 1000):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, _, run_authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    window = bounded_limit(limit, default=500, maximum=1000)
    if run_authority is None:
        rows = await asyncio.to_thread(
            _RUN_EVENTS.list_recent,
            tenant.tenant_id,
            project=project_key,
            limit=window,
        )
    else:
        rows = await asyncio.to_thread(
            _RUN_EVENTS.list_recent,
            tenant.tenant_id,
            project=project_key,
            limit=window,
            authority=_workspace_state_binding(run_authority),
        )
    usage_rows = _USAGE_LEDGER.query(tenant.tenant_id, project=project_key, limit=window)["rows"]
    ready_status = await asyncio.to_thread(persistence_readiness, _PERSISTENCE, CFG)
    text = build_metrics_text(rows, usage_rows=usage_rows, readiness_ok=bool(ready_status.get("ok")))
    text += _workspace_binding_metrics_text()
    snapshot = _LICENSE_SERVICE.snapshot()
    text += (
        f'\nvango_license_state{{state="{snapshot.state.value}"}} 1\n'
        f"vango_license_snapshot_age_seconds "
        f"{max(0.0, (datetime.now(timezone.utc) - snapshot.loaded_at).total_seconds()) if snapshot.loaded_at else 0.0}\n"
    )
    for key, count in sorted(_LICENSE_SERVICE.denial_counters().items()):
        mode, feature = key.split(":", 1)
        text += (
            f'vango_license_denials_total{{mode="{mode}",feature="{feature}"}} {count}\n'
        )
    return Response(text, media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat")
async def chat(body: ChatIn, request: Request):
    if _RUNTIME_DRAINING:
        return JSONResponse({"detail": "runtime_draining", "runtime": _runtime_config_status()}, status_code=503)
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled and any(
        header in request.headers for header in _COMMUNITY_CHAT_SCOPE_HEADERS
    ):
        record_workspace_binding_rejection(
            stage="resolve",
            code="WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        )
        return _problem_response(
            422,
            "Workspace Binding Argument Forbidden",
            "Community Chat does not accept client-supplied scope identities.",
            code="WORKSPACE_BINDING_ARGUMENT_FORBIDDEN",
        )
    identity = await _identity(request, body.user_id)
    if identity is None:
        return JSONResponse({"detail": "无效或过期的 token"}, status_code=401)
    try:
        tenant = _tenant_context(identity, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not body.message or not body.message.strip():  # 空消息 fail-fast，避免空 user 消息触发上游 400
        return JSONResponse({"detail": "消息不能为空"}, status_code=400)

    # 项目解析：profile 可声明默认项目；显式 project 与 profile 冲突时拒绝，避免会话串项目。
    header_profile = (
        request.headers.get("x-vango-agent-profile") or ""
    ).strip()
    explicit_profile = (body.profile_key or "").strip()
    if (
        _COMMUNITY_WORKSPACE_RUNTIME.enabled
        and explicit_profile
        and header_profile
        and explicit_profile != header_profile
    ):
        return workspace_error_response(
            request,
            WorkspaceControlError(
                "COMMUNITY_AGENT_SELECTOR_CONFLICT",
                "body and header Agent profile selectors conflict",
            ),
            operation="agent.run.interactive",
            capability="agent.run.interactive",
        )
    profile_name = _profile_key(request, body.profile_key)
    requested_project = request.headers.get("x-vango-project")
    try:
        scope = resolve_project_scope(
            _PROJECTS,
            requested_project=requested_project,
            requested_profile=profile_name,
            profile_lookup=_licensed_profile,
        )
    except ScopeResolutionError as e:
        return JSONResponse({"detail": e.code, "scope": "unsupported"}, status_code=400)
    project = scope.project
    profile = (
        _licensed_profile(profile_name)
        if profile_name
        else _default_profile_for_project(project.key)
    )
    _LICENSE_SERVICE.require_project_profile(
        project.key,
        operation=f"chat.project_profile:{project.key}",
    )
    workspace_authority = None
    workspace_binding = None
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        workspace_actor = ActorContext(
            tenant_id=tenant.tenant_id,
            subject_id=identity.user_id,
        )
        try:
            workspace_authority = await asyncio.to_thread(
                _COMMUNITY_WORKSPACE_RUNTIME.resolve_enabled_authority,
                workspace_actor,
                project_id=project.key,
                profile_key=profile.key if profile is not None else None,
            )
            workspace_binding = require_workspace_state_authority(
                workspace_authority
            ).binding_proof
        except Exception as exc:
            return workspace_error_response(
                request,
                exc,
                operation="agent.run.interactive",
                capability="agent.run.interactive",
            )

    cid = body.thread_id or str(uuid.uuid4())
    request_id = _header_or_uuid(request, "x-request-id")
    trace = _trace_context(request)
    try:
        ctx = RunContext(
            run_id=str(uuid.uuid4()),
            request_id=request_id,
            trace_id=trace.trace_id,
            thread_id=cid,
            tenant_id=tenant.tenant_id,
            tenant=tenant,
            identity=identity,
            project=project.key,
            workspace_binding=workspace_binding,
        )
        _attach_observability(ctx, trace)
        if workspace_authority is not None:
            ctx.state["workspace_state_authority"] = workspace_authority
        if profile:
            ctx.state["profile_key"] = profile.key
            ctx.state["agent_profile"] = profile.key
        if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
            ctx.require_workspace_binding()
    except Exception as exc:
        if isinstance(exc, WorkspaceBindingError):
            return await workspace_binding_error(request, exc)
        return workspace_error_response(
            request,
            exc,
            operation="agent.run.interactive",
            capability="agent.run.interactive",
        )

    # 会话：thread_id 即会话 id；新建则建会话；他人会话 → 403
    # sqlite 为同步调用，统一用 to_thread 卸到线程池，避免阻塞 asyncio 事件循环（并发会话）
    conv = await _session_call(
        ctx,
        "get_conversation",
        cid,
        tenant_id=tenant.tenant_id,
    )
    if conv and conv["user_id"] != identity.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    if not conv:
        await _session_call(
            ctx,
            "create_conversation",
            identity.user_id,
            body.message,
            project.key,
            cid,
            tenant_id=tenant.tenant_id,
        )
    if body.truncate_to is not None:  # 编辑重发/重生成：先截断历史到分叉点，避免重复轮次留库
        await _session_call(
            ctx,
            "truncate",
            cid,
            body.truncate_to,
            tenant_id=tenant.tenant_id,
        )
    if not body.regenerate:  # regenerate=历史已含该用户轮（仅重答），不再追加；否则追加本轮 user 消息
        _att_meta = {"attachments": body.attachments} if body.attachments else None
        await _session_call(
            ctx,
            "add_message",
            cid,
            "user",
            body.message,
            _att_meta,
            tenant_id=tenant.tenant_id,
        )

    # 历史回灌（已含本轮 user，除非 regenerate）。重生成时锚点取库里末条 user，不信任前端传值（防重载后不一致）。
    msg_rows = await _session_call(
        ctx,
        "list_messages",
        cid,
        tenant_id=tenant.tenant_id,
    )
    anchor = body.message
    if body.regenerate:
        anchor = next((m["content"] for m in reversed(msg_rows) if m["role"] == "user"), body.message)

    loop = build_loop(project, profile)
    if profile:
        ctx.state["profile_model"] = profile.default_model
        ctx.state["knowledge_ids"] = _runtime_knowledge_ids_for_profile(identity, tenant, project.key, profile)
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        ctx.require_workspace_binding()
    route(ctx, anchor, project.intent_keywords, project.intent_default)  # 规则打标，写 ctx.state['intent']（仅审计）
    ctx.state["current_message"] = anchor  # 本轮问题锚点（技能激活/审计据此定位本轮）
    if needs_server_datetime(anchor):
        ctx.state["runtime_context"] = runtime_datetime_context(server_datetime_payload())
    messages = history_to_messages(msg_rows)  # 多轮上下文据此重建（按预算截断）
    if not messages:  # 兜底：极端情况下至少带上本轮
        messages = [Message(role=Role.USER, content=body.message)]

    _result: dict[str, str] = {}

    async def gen():
        meta = {
            "conversation_id": cid,
            "project": project.key,
            "run_id": ctx.run_id,
            "request_id": ctx.request_id,
            "trace_id": ctx.trace_id,
            "traceparent": ctx.state.get("traceparent"),
            "tenant_id": tenant.tenant_id,
        }
        if profile:
            meta["profile_key"] = profile.key
        yield f"event: meta\ndata: {json.dumps(meta, ensure_ascii=False)}\n\n"
        try:
            async for ev in loop.run(ctx, messages):
                if ev.type == "final":
                    _result["content"] = ev.data.get("content", "")
                yield f"event: {ev.type}\ndata: {json.dumps(ev.data, ensure_ascii=False, default=str)}\n\n"
        except Exception as e:
            err = (
                f"对话处理出错：{e.code}"
                if isinstance(e, WorkspaceBindingError)
                else f"对话处理出错：{type(e).__name__}: {e}"
            )
            row = None
            if not ctx.state.get("run_error_recorded"):
                row = await record_run_event(ctx, "error", {"message": err, "error_type": type(e).__name__})
            elif ctx.state.get("run_error_seq") is not None:
                row = {"seq": ctx.state["run_error_seq"]}
            data = with_event_meta(ctx, "error", {"message": err}, row)
            yield f"event: error\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if "content" not in _result:
                _result["content"] = f"[错误] {err}"

    async def _save_assistant():
        await _session_call(
            ctx,
            "add_message",
            cid,
            "assistant",
            _result.get("content") or "[无内容]",
            tenant_id=tenant.tenant_id,
        )
        await _session_call(
            ctx,
            "touch",
            cid,
            tenant_id=tenant.tenant_id,
        )

    return StreamingResponse(gen(), media_type="text/event-stream", background=BackgroundTask(_save_assistant))


@app.post("/v1/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    """附件抽取（B 档）：收文件→抽文本→返回；文本由前端拼进本轮消息喂 agent。仅鉴权。"""
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    # 分块读 + 累计早截断：避免恶意超大文件把整请求体读进内存（内存峰值 DoS）。
    # 生产应在 nginx 层再加 client_max_body_size 兜底。
    data, size = b"", 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > 10 * 1024 * 1024:
            return JSONResponse({"detail": "文件过大（上限 10MB）"}, status_code=400)
        data += chunk
    try:
        text, truncated = await asyncio.to_thread(extract_text, file.filename or "", data)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"detail": f"解析失败：{type(e).__name__}"}, status_code=400)
    if not text.strip():
        return JSONResponse({"detail": "未能抽取到文本（可能是扫描件/图片型 PDF）"}, status_code=400)
    return {"name": file.filename, "text": text, "chars": len(text), "truncated": truncated}


@app.get("/v1/files/spaces")
async def list_file_spaces(request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "read")
    if denied:
        return denied
    spaces = await asyncio.to_thread(
        _FILE_CENTER_STORE.list_spaces,
        tenant_id=tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile,
    )
    await asyncio.to_thread(
        _register_file_center_runtime_mappings,
        tenant_id=tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile,
    )
    summary = await asyncio.to_thread(
        _FILE_CENTER_STORE.summary,
        tenant_id=tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile,
    )
    return {
        "data": [
            _public_file_space(item, tenant_id=tenant.tenant_id, project_key=project_key, profile_key=effective_profile)
            for item in spaces
        ],
        "summary": summary,
        "project": project_key,
        "profile_key": effective_profile or None,
    }


@app.get("/v1/files")
async def list_files(
    request: Request,
    profile_key: str | None = None,
    status: str | None = None,
    limit: int = 200,
):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "read")
    if denied:
        return denied

    def _load_rows() -> list[dict]:
        spaces = _FILE_CENTER_STORE.list_spaces(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
        )
        spaces_by_id = {space["space_id"]: space for space in spaces}
        rows = _FILE_CENTER_STORE.list_assets(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
            status=status,
            limit=limit,
        )
        _register_file_center_runtime_mappings(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
        )
        return [
            _public_file_asset(
                row,
                _FILE_CENTER_STORE.get_latest_job(tenant.tenant_id, row["asset_id"]),
                spaces_by_id.get(row.get("space_id")),
                tenant_id=tenant.tenant_id,
                project_key=project_key,
                profile_key=effective_profile,
            )
            for row in rows
        ]

    data = await asyncio.to_thread(_load_rows)
    summary = await asyncio.to_thread(
        _FILE_CENTER_STORE.summary,
        tenant_id=tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile,
    )
    return {
        "data": data,
        "summary": summary,
        "project": project_key,
        "profile_key": effective_profile or None,
    }


@app.post("/v1/files/upload")
async def upload_files_to_center(
    request: Request,
    files: list[UploadFile] = File(...),
    profile_key: str | None = Form(None),
    sensitivity: str = Form("internal"),
):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "write")
    if denied:
        return denied
    if not files:
        return JSONResponse({"detail": "no files"}, status_code=400)
    if len(files) > _FILE_CENTER_CFG.max_batch_files:
        return JSONResponse({"detail": f"too many files, limit {_FILE_CENTER_CFG.max_batch_files}"}, status_code=400)

    data_scope_version = str(tenant.data_scope_version or ident.attrs.get("data_scope_version") or "default")
    results: list[dict] = []
    ok_count = 0
    for file in files:
        filename = file.filename or "upload.bin"
        try:
            blob, _size = await _read_upload_file_limited(file, _FILE_CENTER_CFG.max_file_bytes)
            _safe_name, guessed_mime = validate_upload_blob(filename, blob, _FILE_CENTER_CFG)
            content_type = file.content_type or guessed_mime
            if content_type == "application/octet-stream":
                content_type = guessed_mime
            asset, job, deduped = await asyncio.to_thread(
                _FILE_CENTER_STORE.create_asset,
                tenant_id=tenant.tenant_id,
                project=project_key,
                profile_key=effective_profile,
                owner_user_id=ident.user_id,
                filename=filename,
                blob=blob,
                mime_type=content_type,
                sensitivity=sensitivity or _FILE_CENTER_CFG.default_sensitivity,
                data_scope_version=data_scope_version,
            )
            ok_count += 1
            results.append({
                "ok": True,
                "filename": filename,
                "deduped": deduped,
                "asset": public_asset(asset, job),
            })
        except FileValidationError as exc:
            results.append({
                "ok": False,
                "filename": filename,
                "error_code": exc.code,
                "detail": str(exc),
            })
        except Exception as exc:  # noqa: BLE001 - per-file failure response keeps batch usable.
            logger.exception("file center upload failed")
            results.append({
                "ok": False,
                "filename": filename,
                "error_code": "upload_failed",
                "detail": f"{type(exc).__name__}: {exc}",
            })
    if ok_count:
        await _append_http_audit(
            _admin_ctx(request, ident, tenant, thread_id="http:file-center", project=project_key),
            "file_center_upload",
            {
                "profile_key": effective_profile,
                "file_count": len(files),
                "ok_count": ok_count,
                "failed_count": len(files) - ok_count,
                "content_included": False,
            },
            trace=True,
        )
    return {
        "ok": ok_count == len(files),
        "data": results,
        "project": project_key,
        "profile_key": effective_profile or None,
    }


@app.get("/v1/files/jobs/{job_id}")
async def get_file_job(job_id: str, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "read")
    if denied:
        return denied
    job = await asyncio.to_thread(_FILE_CENTER_STORE.get_job, tenant.tenant_id, job_id)
    if not job or job.get("project") != project_key or (job.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "job not found"}, status_code=404)
    return {"data": public_job(job)}


async def _resolve_file_center_asset_for_request(
    asset_id: str,
    request: Request,
    *,
    access: Literal["read", "write"] = "read",
    profile_key: str | None = None,
) -> tuple[dict | None, JSONResponse | None, str, str, str]:
    ident = await _identity(request)
    if ident is None:
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401), "", "", ""
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return None, _tenant_error(e), "", "", ""
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, access)
    if denied:
        return None, denied, tenant.tenant_id, project_key, effective_profile
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return None, JSONResponse({"detail": "file not found"}, status_code=404), tenant.tenant_id, project_key, effective_profile
    if asset.get("status") == "deleted":
        return None, JSONResponse({"detail": "file not found"}, status_code=404), tenant.tenant_id, project_key, effective_profile
    return asset, None, tenant.tenant_id, project_key, effective_profile


@app.get("/v1/files/{asset_id}")
async def get_file_asset(asset_id: str, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "read")
    if denied:
        return denied
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    latest_job = await asyncio.to_thread(_FILE_CENTER_STORE.get_latest_job, tenant.tenant_id, asset_id)
    space = await asyncio.to_thread(_FILE_CENTER_STORE.get_space, asset.get("space_id"))
    return {
        "data": _public_file_asset(
            asset,
            latest_job,
            space,
            tenant_id=tenant.tenant_id,
            project_key=project_key,
            profile_key=effective_profile,
        )
    }


@app.get("/v1/files/{asset_id}/download")
async def download_file_center_asset(asset_id: str, request: Request, profile_key: str | None = None):
    asset, error, _tenant_id, _project_key, _effective_profile = await _resolve_file_center_asset_for_request(
        asset_id,
        request,
        access="read",
        profile_key=profile_key,
    )
    if error is not None:
        return error
    if not asset:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    return _file_center_content_closed(asset)


@app.get("/v1/files/{asset_id}/inline")
async def inline_file_center_asset(asset_id: str, request: Request, profile_key: str | None = None):
    asset, error, _tenant_id, _project_key, _effective_profile = await _resolve_file_center_asset_for_request(
        asset_id,
        request,
        access="read",
        profile_key=profile_key,
    )
    if error is not None:
        return error
    if not asset:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    return _file_center_content_closed(asset)


@app.get("/v1/file-preview/file-center/{asset_id}")
async def preview_file_center_asset(
    asset_id: str,
    request: Request,
    profile_key: str | None = None,
    sheet: str | None = None,
    offset: int = 0,
    limit: int = 200,
):
    asset, error, _tenant_id, project_key, _effective_profile = await _resolve_file_center_asset_for_request(
        asset_id,
        request,
        access="read",
        profile_key=profile_key,
    )
    if error is not None:
        return error
    if not asset:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    del project_key, sheet, offset, limit
    return _file_center_content_closed(asset)


@app.post("/v1/files/{asset_id}/reindex")
async def reindex_file_asset(asset_id: str, body: FileActionIn, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "write")
    if denied:
        return denied
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    if asset.get("status") == "deleted":
        return JSONResponse({"detail": "file already deleted"}, status_code=400)
    job = await asyncio.to_thread(_FILE_CENTER_STORE.enqueue_reindex, asset)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:file-center", project=project_key),
        "file_center_reindex",
        {"asset_id": asset_id, "job_id": job["job_id"], "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "data": public_job(job)}


@app.post("/v1/files/{asset_id}/publish")
async def publish_file_asset(asset_id: str, body: FileActionIn, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "write")
    if denied:
        return denied
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    updated = await asyncio.to_thread(_FILE_CENTER_STORE.publish_asset, asset_id)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:file-center", project=project_key),
        "file_center_publish",
        {"asset_id": asset_id, "reason": body.reason},
        trace=True,
    )
    latest_job = await asyncio.to_thread(_FILE_CENTER_STORE.get_latest_job, tenant.tenant_id, asset_id)
    return {"ok": True, "data": public_asset(updated, latest_job)}


@app.post("/v1/files/{asset_id}/disable")
async def disable_file_asset(asset_id: str, body: FileActionIn, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "write")
    if denied:
        return denied
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    updated = await _FILE_CENTER_SERVICE.disable_asset(asset)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:file-center", project=project_key),
        "file_center_disable",
        {"asset_id": asset_id, "reason": body.reason},
        trace=True,
    )
    latest_job = await asyncio.to_thread(_FILE_CENTER_STORE.get_latest_job, tenant.tenant_id, asset_id)
    return {"ok": True, "data": public_asset(updated, latest_job)}


@app.delete("/v1/files/{asset_id}")
async def delete_file_asset(asset_id: str, request: Request, profile_key: str | None = None, reason: str = ""):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key, effective_profile = _file_center_scope(request, profile_key)
    denied = _file_permission_denied(ident, project_key, "write")
    if denied:
        return denied
    asset = await asyncio.to_thread(_FILE_CENTER_STORE.get_asset, tenant.tenant_id, asset_id)
    if not asset or asset.get("project") != project_key or (asset.get("profile_key") or "") != effective_profile:
        return JSONResponse({"detail": "file not found"}, status_code=404)
    updated = await _FILE_CENTER_SERVICE.delete_asset(asset)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:file-center", project=project_key),
        "file_center_delete",
        {"asset_id": asset_id, "reason": reason},
        trace=True,
    )
    latest_job = await asyncio.to_thread(_FILE_CENTER_STORE.get_latest_job, tenant.tenant_id, asset_id)
    return {"ok": True, "data": public_asset(updated, latest_job)}


# ---- yanchang 计划入表（能力②：LLM 抽取 + 确定性归一入库）----
class PlanIn(BaseModel):
    text: str = Field(..., max_length=50_000)
    reporter: str | None = Field(None, max_length=128)


class ApprovalResolveIn(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = Field(None, max_length=500)
    expected_version: str | None = Field(None, max_length=128)
    ticket: str | None = Field(None, max_length=256)
    change_id: str | None = Field(None, max_length=256)


@app.post("/v1/yanchang/plan")
async def ingest_plan(body: PlanIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not _can_use(ident, "yanchang", "yc_record_plan"):
        return _authz_denied("yc_record_plan")
    if not body.text or not body.text.strip():
        return JSONResponse({"detail": "计划文本不能为空"}, status_code=400)
    trace = _trace_context(request)
    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=_header_or_uuid(request, "x-request-id"),
        trace_id=trace.trace_id,
        thread_id="http:yanchang:plan",
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project="yanchang",
    )
    _attach_observability(ctx, trace)
    ctx.state["current_message"] = body.text
    tool = RecordPlanTool(_YANCHANG_DB, CFG["default_model"])
    call = ToolCall(id=f"http-{uuid.uuid4()}", name="yc_record_plan", arguments={"text": body.text})
    now = datetime.now().isoformat(timespec="seconds")
    try:
        draft = await tool.prepare_approval({**call.arguments, "reporter": body.reporter or ident.user_id}, ctx)
    except Exception as e:
        return JSONResponse({"detail": f"计划解析失败：{type(e).__name__}"}, status_code=400)
    if not draft or draft.get("blocked"):
        detail = (draft or {}).get("message") or "未从文本解析出计划明细"
        return JSONResponse({"detail": detail}, status_code=400)
    try:
        row = await asyncio.to_thread(
            _APPROVALS.create_or_get,
            ctx,
            call,
            idempotency_key=draft["idempotency_key"],
            draft={**draft, "report_time": now},
        )
    except ApprovalSafetyError as e:
        return JSONResponse({"detail": e.detail, "code": e.code}, status_code=e.status_code)
    payload = _approval_response(row)
    await record_run_event(ctx, "approval_requested", payload)
    await _append_http_audit(ctx, "approval_requested", payload)
    return payload


@app.post("/v1/approvals/{approval_id}/resolve")
async def resolve_approval(approval_id: str, body: ApprovalResolveIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    row, authority = await _approval_get_for_resolve(tenant, approval_id, ident)
    if not row:
        return JSONResponse({"detail": "审批请求不存在"}, status_code=404)
    if row["user_id"] != ident.user_id and not (_ADMIN_ROLES & set(ident.roles or [])):
        return JSONResponse({"detail": "无权处理该审批请求"}, status_code=403)
    if not _can_use(ident, row["project"], row["tool_name"]):
        return _authz_denied(row["tool_name"])

    ctx = _approval_ctx(row, ident, tenant, authority=authority)
    resolve_idempotency_key = (request.headers.get("idempotency-key") or "").strip()
    resolve_reason = (body.reason or "").strip()
    resolve_ticket = (body.ticket or body.change_id or "").strip()
    resolve_expected_version = (body.expected_version or "").strip()
    if row.get("request_hash_version") == APPROVAL_REQUEST_HASH_VERSION_V2:
        resolve_hash = approval_resolution_hash_v2(
            row,
            decision=body.decision,
            reason=resolve_reason,
            ticket=resolve_ticket,
            expected_version=resolve_expected_version,
            idempotency_key=resolve_idempotency_key,
        )
    else:
        resolve_hash = approval_resolution_hash(
            approval_id=approval_id,
            decision=body.decision,
            reason=resolve_reason,
            ticket=resolve_ticket,
            expected_version=resolve_expected_version,
        )
    if body.decision == "reject":
        if row["status"] != "pending":
            return JSONResponse({"detail": f"当前状态不可拒绝：{row['status']}", "status": row["status"]}, status_code=409)
        try:
            rejected = await asyncio.to_thread(
                _APPROVALS.reject,
                tenant.tenant_id,
                approval_id,
                ident.user_id,
                resolve_reason,
                idempotency_key=resolve_idempotency_key,
                request_hash=resolve_hash,
                expected_version=resolve_expected_version,
                ticket=resolve_ticket,
                authority=authority,
            )
        except ApprovalSafetyError as e:
            return JSONResponse({"detail": e.detail, "code": e.code, **_approval_response(row)}, status_code=e.status_code)
        assert rejected is not None
        payload = _approval_response(rejected)
        await record_run_event(ctx, "approval_resolved", {"decision": "reject", **payload})
        await _append_http_audit(ctx, "approval_resolved", {"decision": "reject", **payload})
        return payload

    try:
        committing = await asyncio.to_thread(
            _APPROVALS.begin_commit,
            tenant.tenant_id,
            approval_id,
            ident.user_id,
            resolve_reason,
            idempotency_key=resolve_idempotency_key,
            request_hash=resolve_hash,
            expected_version=resolve_expected_version,
            ticket=resolve_ticket,
            authority=authority,
        )
    except ApprovalSafetyError as e:
        return JSONResponse({"detail": e.detail, "code": e.code, **_approval_response(row)}, status_code=e.status_code)
    if not committing:
        return JSONResponse({"detail": "审批请求不存在"}, status_code=404)
    if committing["status"] == "committed":
        return _approval_response(committing)
    if committing["status"] != "committing":
        return JSONResponse(
            {"detail": f"当前状态不可批准：{committing['status']}", "status": committing["status"]},
            status_code=409,
        )

    intent_payload = {"decision": "approve", **_approval_response(committing)}
    await record_run_event(ctx, "approval_resolved", intent_payload)
    await _append_http_audit(ctx, "approval_resolved", intent_payload)
    tool = _approval_tool(committing["tool_name"])
    commit = getattr(tool, "commit_approval", None)
    commit_fence = committing.get("commit_fence")
    if commit is None:
        failed = await asyncio.to_thread(
            _APPROVALS.mark_failed,
            tenant.tenant_id,
            approval_id,
            "commit_approval_missing",
            authority=authority,
            commit_fence=commit_fence,
        )
        assert failed is not None
        payload = {"decision": "approve", **_approval_response(failed)}
        await record_run_event(ctx, "approval_failed", payload)
        await _append_http_audit(ctx, "approval_failed", payload)
        return JSONResponse({"detail": "该工具未实现审批提交", **payload}, status_code=500)
    result = await commit(committing, ctx)
    if result.is_error:
        failed = await asyncio.to_thread(
            _APPROVALS.mark_failed,
            tenant.tenant_id,
            approval_id,
            result.content,
            authority=authority,
            commit_fence=commit_fence,
        )
        assert failed is not None
        payload = {"decision": "approve", **_approval_response(failed)}
        await record_run_event(ctx, "approval_failed", payload)
        await _append_http_audit(ctx, "approval_failed", payload)
        return JSONResponse({"detail": "approval_commit_failed", **payload}, status_code=500)

    committed = await asyncio.to_thread(
        _APPROVALS.mark_committed,
        tenant.tenant_id,
        approval_id,
        result.meta,
        authority=authority,
        commit_fence=commit_fence,
    )
    assert committed is not None
    payload = {"decision": "approve", **_approval_response(committed)}
    await record_run_event(ctx, "approval_committed", payload)
    await _append_http_audit(ctx, "approval_committed", payload)
    return payload


# ---- yanchang 磅单识别（能力①：VLM-to-JSON → drafts 暂存；人审确认后才入 weighbill，AI 不入账）----
@app.post("/v1/yanchang/weighbill/recognize")
async def recognize_weighbill_ep(request: Request, file: UploadFile = File(...)):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not _can_use(ident, "yanchang", "yc_weighbill_write"):
        return _authz_denied("yc_weighbill_write")
    data, size = b"", 0
    while True:  # 分块读 + 早截断
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > 10 * 1024 * 1024:
            return JSONResponse({"detail": "文件过大（上限 10MB）"}, status_code=400)
        data += chunk
    if not is_image(data):  # 按文件头判定，不信客户端 Content-Type
        return JSONResponse({"detail": "请上传有效的磅单图片（jpg/png/webp）"}, status_code=400)
    content_type = file.content_type or ""
    mime = content_type if content_type.startswith("image/") else "image/jpeg"
    m = get_model(CFG["default_model"])  # 复用文本模型的 base_url/key（智谱同端点）
    base_url = getattr(m, "base_url", None)
    api_key = getattr(m, "api_key", None)
    if not isinstance(base_url, str) or not isinstance(api_key, str):
        return JSONResponse({"detail": "当前模型不支持图片识别"}, status_code=500)
    vmodel = CFG.get("yanchang", {}).get("vision_model", "glm-5v-turbo")
    try:
        rec = coerce(await recognize_weighbill(data, mime, base_url, api_key, vmodel))
    except Exception as e:
        return JSONResponse({"detail": f"识别失败：{type(e).__name__}"}, status_code=400)
    issues = validate(rec)  # 确定性规则校验（净重勾稽等）
    status = "pending" if not issues else "needs_review"
    img_hash = hashlib.sha256(data).hexdigest()

    def _save():
        return _YANCHANG_DB.insert_returning_id(
            "insert into weighbill_drafts(tenant_id,project,source_image,image_hash,uploader,recognized,rule_issues,status) "
            "values('yanchang','yanchang',%s,%s,%s,%s,%s,%s) returning id",
            [os.path.basename(file.filename or "") or "unknown", img_hash, ident.user_id,
             json.dumps(rec, ensure_ascii=False), json.dumps(issues, ensure_ascii=False), status])

    draft_id = await asyncio.to_thread(_save)
    trace = _trace_context(request)
    audit_ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=_header_or_uuid(request, "x-request-id"),
        trace_id=trace.trace_id,
        thread_id=f"http:yanchang:weighbill:{draft_id}",
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project="yanchang",
    )
    _attach_observability(audit_ctx, trace)
    await _append_http_audit(
        audit_ctx,
        "yanchang_weighbill_recognized",
        {"draft_id": draft_id, "status": status, "image_hash": img_hash[:16], "issues": issues},
    )
    return {"draft_id": draft_id, "recognized": rec, "issues": issues, "status": status}


class ConfirmIn(BaseModel):
    draft_id: int
    edits: dict | None = None  # 人工补正字段（覆盖识别值）


@app.post("/v1/yanchang/weighbill/confirm")
async def confirm_weighbill_ep(body: ConfirmIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not _can_use(ident, "yanchang", "yc_weighbill_write"):
        return _authz_denied("yc_weighbill_write")

    def _load():
        rows = _YANCHANG_DB.query(
            "select recognized, status, source_image from weighbill_drafts where id=%s and tenant_id='yanchang'",
            [body.draft_id])
        return rows[0] if rows else None

    row = await asyncio.to_thread(_load)
    if not row:
        return JSONResponse({"detail": "草稿不存在"}, status_code=404)
    if row[1] == "confirmed":
        return JSONResponse({"detail": "该草稿已确认入库"}, status_code=400)
    rec = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    if body.edits:  # 人工补正只接受白名单字段，避免任意键落库
        rec = {**rec, **{k: v for k, v in body.edits.items() if k in WB_FIELDS}}
    clean = coerce(rec)  # 确定性清洗

    def _persist():
        cols = ["tenant_id", "project", "source_image", *WB_FIELDS]
        vals = ["yanchang", "yanchang", row[2], *[clean.get(f) for f in WB_FIELDS]]
        ph = ",".join(["%s"] * len(cols))
        # 单条数据修改 CTE：插 weighbill + 改草稿状态原子完成（autocommit 下单语句即原子）
        sql = (f"with ins as (insert into weighbill({','.join(cols)}) values({ph}) returning id) "
               "update weighbill_drafts set status='confirmed', confirmed_by=%s, confirmed_id=(select id from ins) "
               "where id=%s returning confirmed_id")
        res = _YANCHANG_DB.execute(sql, [*vals, ident.user_id, body.draft_id])
        return res[0][0] if res else None

    try:
        wid = await asyncio.to_thread(_persist)
    except Exception as e:
        dup = "uq_wb" in str(e) or "duplicate" in str(e).lower()
        return JSONResponse({"detail": "该磅单可能已入库（重复）" if dup else "入库失败，请稍后重试或联系管理员"},
                            status_code=409 if dup else 500)
    trace = _trace_context(request)
    audit_ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=_header_or_uuid(request, "x-request-id"),
        trace_id=trace.trace_id,
        thread_id=f"http:yanchang:weighbill:{body.draft_id}",
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project="yanchang",
    )
    _attach_observability(audit_ctx, trace)
    await _append_http_audit(
        audit_ctx,
        "yanchang_weighbill_confirmed",
        {"draft_id": body.draft_id, "weighbill_id": wid},
    )
    return {"weighbill_id": wid, "draft_id": body.draft_id}


# ---- 会话管理（用户隔离：只见/改自己的）----
class ConvIn(BaseModel):
    title: str | None = None
    pinned: bool | None = None


@app.get("/v1/conversations")
async def list_conversations(request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    # 按项目过滤：profile_key（query）/X-Vango-Agent-Profile 头 / X-Vango-Project 头，与 chat 同源，互不串台
    try:
        project_id, authority = await _session_request_scope(
            request,
            ident,
            tenant,
            explicit_profile=profile_key,
        )
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    return {
        "data": await _session_repository_call(
            "list_conversations",
            ident.user_id,
            project_id,
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
    }


@app.get("/v1/conversations/{cid}/messages")
async def get_messages(cid: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    return {
        "data": await _session_repository_call(
            "list_messages",
            cid,
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
    }


@app.get("/v1/runs/{run_id}/events")
async def get_run_events(run_id: str, request: Request, limit: int = RUN_WINDOW_MAX):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    descriptor, rows, window, _, error = await _authorized_run_window(
        request,
        ident,
        tenant,
        run_id,
        limit=limit,
    )
    if error is not None:
        return error
    assert descriptor is not None
    return {
        "data": [public_run_event_descriptor(row) for row in rows],
        "run": descriptor.public_summary(),
        "scope": descriptor.public_scope(),
        "content_access_policy": content_access_policy(),
        "window": window,
    }


@app.get("/v1/runs/{run_id}/evidence")
async def get_run_evidence(run_id: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    descriptor, rows, window, authority, error = await _authorized_run_window(
        request,
        ident,
        tenant,
        run_id,
        limit=RUN_WINDOW_MAX,
    )
    if error is not None:
        return error
    assert descriptor is not None
    ctx = _admin_ctx(
        request,
        ident,
        tenant,
        thread_id=str(descriptor.thread_id or f"http:run:{run_id}"),
        project=descriptor.project,
        authority=authority,
    )
    evidence = await _build_evidence_export(ctx, rows)
    evidence["run_access"] = descriptor.public_summary()
    evidence["content_access_policy"] = content_access_policy()
    evidence["window"] = window
    return {"data": evidence}


def _safe_skill_name(value: str) -> str:
    text = (value or "").strip()
    if not text or "/" in text or "\\" in text or ".." in text:
        return ""
    return text


def _skill_artifact_base(skill_name: str) -> Path | None:
    safe = _safe_skill_name(skill_name)
    if not safe:
        return None
    try:
        if safe in _SKILLS.names():
            skill = _SKILLS.get(safe)
            raw = getattr(skill, "path", "") or ""
            if raw:
                path = Path(raw)
                base = path.parent if path.name.lower() == "skill.md" else path
                return base.resolve()
    except Exception:
        pass
    for root in _SKILLS_ROOTS:
        base_root = Path(root)
        for candidate in (base_root / "custom" / safe, base_root / safe):
            if candidate.is_dir():
                return candidate.resolve()
    return None


def _artifact_payloads(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for container in (payload, payload.get("meta") if isinstance(payload.get("meta"), dict) else None):
        if not isinstance(container, dict):
            continue
        artifacts = container.get("artifacts")
        if not isinstance(artifacts, list):
            continue
        for item in artifacts:
            if isinstance(item, dict):
                out.append(item)
    return out


def _artifact_declared_in_run(rows: list[dict], *, skill: str, rel_path: str) -> bool:
    for row in rows:
        payload = row.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        payload_skill = str(payload.get("skill") or "")
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        meta_skill = str(meta.get("skill") or "") if isinstance(meta, dict) else ""
        for item in _artifact_payloads(payload):
            item_path = normalize_artifact_path(item.get("path"))
            item_skill = str(item.get("skill") or payload_skill or meta_skill or "")
            if item_path == rel_path and item_skill == skill:
                return True
    return False


async def _resolve_skill_artifact_for_request(
    *,
    path: str,
    project: str | None,
    request: Request,
    run_id: str,
    skill: str,
) -> tuple[Path | None, JSONResponse | None]:
    ident = await _identity(request)
    if ident is None:
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return None, _tenant_error(e)
    safe_skill = _safe_skill_name(skill)
    rel_path = normalize_artifact_path(path)
    if not safe_skill or not rel_path:
        return None, JSONResponse({"detail": "invalid_artifact_path"}, status_code=400)
    descriptor, rows, _, _, error = await _authorized_run_window(
        request,
        ident,
        tenant,
        run_id,
        limit=RUN_WINDOW_MAX,
        project=project,
    )
    if error is not None:
        return None, error
    assert descriptor is not None
    if not _artifact_declared_in_run(rows, skill=safe_skill, rel_path=rel_path):
        return None, JSONResponse({"detail": "artifact_not_declared"}, status_code=404)
    base = _skill_artifact_base(safe_skill)
    target = resolve_declared_artifact(base, rel_path) if base else None
    if target is None:
        return None, JSONResponse({"detail": "artifact_file_not_found"}, status_code=404)
    return target, None


def _artifact_metadata_only(target: Path, *, run_id: str, skill: str) -> dict:
    """Safe descriptor used while raw artifact reveal/export is closed."""
    try:
        size = int(target.stat().st_size)
    except OSError:
        size = None
    return {
        "run_id": run_id,
        "skill": skill,
        "name": target.name,
        "suffix": target.suffix.lower(),
        "size_bytes": size,
        "classification": "confidential",
        "digest": stable_hash({"run_id": run_id, "skill": skill, "name": target.name, "suffix": target.suffix.lower(), "size_bytes": size}),
        "digest_source": "metadata",
        "content_included": False,
        "absolute_path_included": False,
    }


def _artifact_content_closed(target: Path, *, run_id: str, skill: str) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "artifact_content_export_unsupported",
            "disposition": "fail_closed",
            "requirement": "S0-PRIV-01",
            "data": _artifact_metadata_only(target, run_id=run_id, skill=skill),
        },
        status_code=501,
    )


def _file_center_content_closed(asset: dict) -> JSONResponse:
    return JSONResponse(
        {
            "detail": "file_content_export_unsupported",
            "disposition": "fail_closed",
            "requirement": "S0-PRIV-01",
            "data": {**public_asset(asset), "content_included": False},
        },
        status_code=501,
    )


@app.get("/v1/skill-artifacts/download")
async def download_skill_artifact(run_id: str, skill: str, path: str, request: Request, project: str | None = None):
    target, error = await _resolve_skill_artifact_for_request(
        path=path,
        project=project,
        request=request,
        run_id=run_id,
        skill=skill,
    )
    if error is not None:
        return error
    if target is None:
        return JSONResponse({"detail": "artifact_file_not_found"}, status_code=404)
    return _artifact_content_closed(target, run_id=run_id, skill=skill)


@app.get("/v1/file-preview/artifact")
async def preview_skill_artifact(
    run_id: str,
    skill: str,
    path: str,
    request: Request,
    project: str | None = None,
    sheet: str | None = None,
    offset: int = 0,
    limit: int = 200,
):
    target, error = await _resolve_skill_artifact_for_request(
        path=path,
        project=project,
        request=request,
        run_id=run_id,
        skill=skill,
    )
    if error is not None:
        return error
    if target is None:
        return JSONResponse({"detail": "artifact_file_not_found"}, status_code=404)
    del path, sheet, offset, limit
    return _artifact_content_closed(target, run_id=run_id, skill=skill)


@app.get("/v1/skill-artifacts/inline")
async def inline_skill_artifact(run_id: str, skill: str, path: str, request: Request, project: str | None = None):
    target, error = await _resolve_skill_artifact_for_request(
        path=path,
        project=project,
        request=request,
        run_id=run_id,
        skill=skill,
    )
    if error is not None:
        return error
    if target is None:
        return JSONResponse({"detail": "artifact_file_not_found"}, status_code=404)
    return _artifact_content_closed(target, run_id=run_id, skill=skill)


def _background_job_rows(
    tenant_id: str,
    job_id: str,
    *,
    project: str | None = None,
    limit: int = 10000,
    authority: object | None = None,
) -> list[dict]:
    kwargs = {"project": project, "limit": limit}
    if authority is not None:
        kwargs["authority"] = authority
    rows = _RUN_EVENTS.list_recent(tenant_id, **kwargs)
    return [row for row in rows if (row.get("payload") or {}).get("job_id") == job_id]


def _background_job_group_rows(
    tenant_id: str,
    *,
    project: str | None = None,
    limit: int = 10000,
    authority: object | None = None,
) -> dict[str, list[dict]]:
    kwargs = {"project": project, "limit": limit}
    if authority is not None:
        kwargs["authority"] = authority
    rows = _RUN_EVENTS.list_recent(tenant_id, **kwargs)
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        job_id = (row.get("payload") or {}).get("job_id")
        if job_id:
            grouped.setdefault(str(job_id), []).append(row)
    return grouped


_BACKGROUND_JOB_ACTIVE_STATUSES = {"queued", "running", "cancel_requested"}
_BACKGROUND_JOB_TERMINAL_EVENTS = {
    "background_job_finished",
    "background_job_cancelled",
    "background_job_failed",
    "background_job_timeout",
}
_BACKGROUND_JOB_ORPHAN_GRACE_SECONDS = int(
    CFG.get("background_jobs", {}).get("orphan_grace_seconds", 45)
    if isinstance(CFG.get("background_jobs"), dict) else 45
)


def _parse_event_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _pid_is_alive(pid: Any) -> bool:
    try:
        pid_int = int(pid)
    except Exception:
        return False
    if pid_int <= 0:
        return False
    try:
        os.kill(pid_int, 0)
        return True
    except OSError:
        return False


def _background_job_latest_pid(rows: list[dict]) -> Any:
    for row in reversed(rows):
        payload = row.get("payload") or {}
        pid = payload.get("pid")
        if pid is not None:
            return pid
    return None


def _background_job_tail(rows: list[dict], stream: str) -> str:
    parts: list[str] = []
    key = f"{stream}_tail"
    for row in rows:
        payload = row.get("payload") or {}
        if isinstance(payload.get(key), str):
            parts.append(payload[key])
        if row.get("event_type") == "background_job_output" and payload.get("stream") == stream:
            parts.append(str(payload.get("text") or ""))
    return "".join(parts)[-4000:]


def _background_job_context_from_rows(
    rows: list[dict],
    *,
    authority: object | None = None,
) -> RunContext | None:
    if not rows:
        return None
    first = rows[0]
    identity = Identity(user_id=str(first.get("user_id") or "system"))
    workspace_binding = None
    state: dict[str, object] = {}
    if authority is not None:
        scope = require_workspace_state_authority(authority)
        expected_scope = (
            ("tenant_id", scope.tenant_id),
            ("project", scope.project_id),
            ("profile_key", scope.profile_key),
            ("installation_scope_id", scope.installation_scope_id),
            ("workspace_id", scope.workspace_id),
            ("agent_instance_id", scope.agent_instance_id),
        )
        if any(
            not _exact_scope_text_matches(first.get(key), expected)
            for key, expected in expected_scope
        ):
            return None
        workspace_binding = scope.binding_proof
        state = {
            "workspace_state_authority": authority,
            "profile_key": scope.profile_key,
            "agent_profile": scope.profile_key,
        }
    tenant_id = str(first.get("tenant_id") or "default")
    ctx = RunContext(
        run_id=str(first.get("run_id") or ""),
        request_id=str(first.get("request_id") or ""),
        trace_id=str(first.get("trace_id") or ""),
        thread_id=str(first.get("thread_id") or ""),
        tenant_id=tenant_id,
        tenant=TenantContext(tenant_id=tenant_id, source="run_event"),
        identity=identity,
        project=str(first.get("project") or "default"),
        workspace_binding=workspace_binding,
        state=state,
    )
    if first.get("agent_profile") and "agent_profile" not in ctx.state:
        ctx.state["agent_profile"] = first.get("agent_profile")
    return ctx


def _should_mark_background_job_interrupted(summary: dict, rows: list[dict], job_id: str) -> tuple[bool, dict]:
    if not summary or summary.get("status") not in _BACKGROUND_JOB_ACTIVE_STATUSES:
        return False, {}
    if BACKGROUND_JOBS.get(job_id):
        return False, {}
    if any(row.get("event_type") in _BACKGROUND_JOB_TERMINAL_EVENTS for row in rows):
        return False, {}
    latest_time = _parse_event_time(summary.get("updated_at"))
    if latest_time is None:
        return False, {}
    age_s = max(0.0, (datetime.now() - latest_time).total_seconds())
    if age_s < _BACKGROUND_JOB_ORPHAN_GRACE_SECONDS:
        return False, {}
    pid = _background_job_latest_pid(rows)
    pid_alive = _pid_is_alive(pid) if pid is not None else False
    return True, {"age_s": round(age_s, 3), "pid": pid, "pid_alive": pid_alive}


def _mark_background_job_interrupted(
    rows: list[dict],
    summary: dict,
    facts: dict,
    *,
    authority: object | None = None,
) -> None:
    ctx = _background_job_context_from_rows(rows, authority=authority)
    if ctx is None:
        return
    first_payload = rows[0].get("payload") or {}
    latest_payload = rows[-1].get("payload") or {}
    job_id = str(summary.get("job_id") or latest_payload.get("job_id") or "")
    if not job_id:
        return
    pid_alive = bool(facts.get("pid_alive"))
    reason = "orphaned_after_backend_restart_process_alive" if pid_alive else "orphaned_after_backend_restart_no_live_process"
    payload = {
        "job_id": job_id,
        "status": "interrupted",
        "reason": reason,
        "message": "Background job supervision was lost; the task is marked interrupted and can be retried.",
        "retryable": True,
        "pid": facts.get("pid"),
        "pid_alive": pid_alive,
        "orphan_age_s": facts.get("age_s"),
        "last_event_type_before_interrupt": rows[-1].get("event_type"),
        "last_heartbeat_at": summary.get("updated_at"),
        "stdout_tail": _background_job_tail(rows, "stdout"),
        "stderr_tail": _background_job_tail(rows, "stderr"),
        "skill": first_payload.get("skill") or latest_payload.get("skill") or summary.get("skill"),
        "entrypoint": first_payload.get("entrypoint") or latest_payload.get("entrypoint") or summary.get("entrypoint"),
        "entrypoint_path": first_payload.get("entrypoint_path") or latest_payload.get("entrypoint_path"),
        "entrypoint_type": first_payload.get("entrypoint_type") or latest_payload.get("entrypoint_type"),
    }
    _RUN_EVENTS.append(ctx, "background_job_failed", payload)


def _reconcile_background_job_rows(
    tenant_id: str,
    job_id: str,
    rows: list[dict],
    *,
    project: str | None = None,
    authority: object | None = None,
    state_authority: object | None = None,
) -> tuple[list[dict], dict]:
    summary = _merge_live_job_summary(summarize_job_events(rows), job_id)
    should_mark, facts = _should_mark_background_job_interrupted(summary, rows, job_id)
    if should_mark:
        _mark_background_job_interrupted(
            rows,
            summary,
            facts,
            authority=state_authority,
        )
        rows = _background_job_rows(
            tenant_id,
            job_id,
            project=project,
            authority=authority,
        )
        summary = _merge_live_job_summary(summarize_job_events(rows), job_id)
    return rows, summary


def _job_forbidden(summary: dict, ident: Identity) -> bool:
    owner = summary.get("user_id")
    return bool(owner and owner != ident.user_id and not (_ADMIN_ROLES & set(ident.roles or [])))


def _merge_live_job_summary(summary: dict, job_id: str) -> dict:
    live = BACKGROUND_JOBS.get(job_id)
    if not live:
        return summary
    live_payload = live.public()
    if not summary:
        return {**live_payload, "events": [], "in_memory": True}
    out = dict(summary)
    out["in_memory"] = True
    out["live_status"] = live_payload.get("status")
    out["pid"] = live_payload.get("pid")
    out["returncode"] = live_payload.get("returncode")
    if live_payload.get("status") in {"queued", "running", "cancel_requested"}:
        out["status"] = live_payload["status"]
    return out


@app.get("/v1/background-jobs")
async def list_background_jobs(request: Request, project: str | None = None, limit: int = 50):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, _, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    run_event_authority = _workspace_state_binding(authority)
    grouped = await asyncio.to_thread(
        _background_job_group_rows,
        tenant.tenant_id,
        project=project_key,
        authority=run_event_authority,
    )
    items: list[dict] = []
    for job_id, rows in grouped.items():
        rows, summary = await asyncio.to_thread(
            _reconcile_background_job_rows,
            tenant.tenant_id,
            job_id,
            rows,
            project=project_key,
            authority=run_event_authority,
            state_authority=authority,
        )
        if _job_forbidden(summary, ident):
            continue
        summary.pop("events", None)
        items.append(summary)
    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        for live in BACKGROUND_JOBS.list_live():
            if live.job_id in grouped:
                continue
            summary = _merge_live_job_summary({}, live.job_id)
            if summary.get("tenant_id") != tenant.tenant_id or _job_forbidden(summary, ident):
                continue
            if project_key and summary.get("project") != project_key:
                continue
            items.append(summary)
    items.sort(key=lambda item: str(item.get("updated_at") or item.get("created_at") or ""), reverse=True)
    limit = max(1, min(int(limit or 50), 200))
    return {"data": items[:limit]}


@app.get("/v1/background-jobs/{job_id}")
async def get_background_job(job_id: str, request: Request, project: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, _, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    run_event_authority = _workspace_state_binding(authority)
    rows = await asyncio.to_thread(
        _background_job_rows,
        tenant.tenant_id,
        job_id,
        project=project_key,
        authority=run_event_authority,
    )
    rows, summary = await asyncio.to_thread(
        _reconcile_background_job_rows,
        tenant.tenant_id,
        job_id,
        rows,
        project=project_key,
        authority=run_event_authority,
        state_authority=authority,
    )
    if not summary or summary.get("tenant_id") != tenant.tenant_id:
        return JSONResponse({"detail": "background_job_not_found"}, status_code=404)
    if _job_forbidden(summary, ident):
        return JSONResponse({"detail": "无权访问该后台任务"}, status_code=403)
    return {"data": summary}


@app.post("/v1/background-jobs/{job_id}/cancel")
async def cancel_background_job(job_id: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, _, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    run_event_authority = _workspace_state_binding(authority)
    job_project = project_key if authority is not None else None
    rows = await asyncio.to_thread(
        _background_job_rows,
        tenant.tenant_id,
        job_id,
        project=job_project,
        authority=run_event_authority,
    )
    rows, summary = await asyncio.to_thread(
        _reconcile_background_job_rows,
        tenant.tenant_id,
        job_id,
        rows,
        project=job_project,
        authority=run_event_authority,
        state_authority=authority,
    )
    if not summary or summary.get("tenant_id") != tenant.tenant_id:
        return JSONResponse({"detail": "background_job_not_found"}, status_code=404)
    if _job_forbidden(summary, ident):
        return JSONResponse({"detail": "无权取消该后台任务"}, status_code=403)
    result = await BACKGROUND_JOBS.cancel(job_id, reason=f"requested_by:{ident.user_id}")
    if not result.get("ok"):
        return JSONResponse({"ok": False, "detail": result.get("reason") or "job_not_running", "job": summary}, status_code=409)
    rows = await asyncio.to_thread(
        _background_job_rows,
        tenant.tenant_id,
        job_id,
        project=job_project,
        authority=run_event_authority,
    )
    return {"ok": True, "data": _merge_live_job_summary(summarize_job_events(rows), job_id)}


@app.get("/v1/conversations/{cid}/events")
async def get_conversation_events(cid: str, request: Request, limit: int = 500):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    window = bounded_limit(limit, default=500, maximum=500)
    if authority is None:
        rows = await asyncio.to_thread(_RUN_EVENTS.list_by_thread, tenant.tenant_id, cid, window)
    else:
        rows = await asyncio.to_thread(
            _RUN_EVENTS.list_by_thread,
            tenant.tenant_id,
            cid,
            window,
            authority=_workspace_state_binding(authority),
        )
    return {
        "data": [public_run_event_descriptor(row) for row in rows],
        "window": {"limit": window, "returned": len(rows), "truncated": len(rows) == window},
    }


@app.get("/v1/conversations/{cid}/evidence")
async def get_conversation_evidence(cid: str, request: Request, limit: int = 1000, run_id: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if run_id:
        project_key = str(conv.get("project") or _project_key(request))
        descriptor, rows, window, run_authority, error = await _authorized_run_window(
            request,
            ident,
            tenant,
            run_id,
            limit=bounded_limit(limit, default=500, maximum=500),
            project=project_key,
            thread_id=cid,
        )
        if error is not None:
            return error
    else:
        window_limit = bounded_limit(limit, default=500, maximum=500)
        if authority is None:
            rows = await asyncio.to_thread(
                _RUN_EVENTS.list_by_thread,
                tenant.tenant_id,
                cid,
                window_limit,
            )
        else:
            rows = await asyncio.to_thread(
                _RUN_EVENTS.list_by_thread,
                tenant.tenant_id,
                cid,
                window_limit,
                authority=_workspace_state_binding(authority),
            )
        window = fixed_window(window_limit, len(rows), len(rows))
        descriptor = None
        run_authority = authority
    ctx = _admin_ctx(
        request,
        ident,
        tenant,
        thread_id=cid,
        project=str(conv.get("project") or _project_key(request)),
        authority=run_authority,
    )
    evidence = await _build_evidence_export(ctx, rows)
    evidence["content_access_policy"] = content_access_policy()
    evidence["window"] = window
    if descriptor is not None:
        evidence["run_access"] = descriptor.public_summary()
    return {"data": evidence}


@app.patch("/v1/conversations/{cid}")
async def update_conversation(cid: str, body: ConvIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    if body.title is not None:
        await _session_repository_call(
            "rename_conversation",
            cid,
            body.title or "新会话",
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
    if body.pinned is not None:
        await _session_repository_call(
            "set_pinned",
            cid,
            body.pinned,
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
    return {"ok": True}


@app.delete("/v1/conversations/{cid}/messages")
async def clear_conversation_history(cid: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    cleared = await _session_repository_call(
        "clear_conversation_history",
        cid,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    return {"ok": True, "data": {"cleared": cleared}}


class FeedbackIn(BaseModel):
    message_ts: str
    rating: str  # "up" | "down"
    categories: list[str] | None = None
    note: str | None = None


@app.post("/v1/conversations/{cid}/feedback")
async def submit_feedback(cid: str, body: FeedbackIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if body.rating not in ("up", "down"):
        return JSONResponse({"detail": "rating 仅支持 up/down"}, status_code=400)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    result = await _session_repository_call(
        "upsert_feedback",
        cid,
        body.message_ts,
        body.rating,
        categories=body.categories,
        note=body.note,
        user_id=ident.user_id,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    return {"ok": True, "data": result}


@app.get("/v1/conversations/{cid}/feedback")
async def get_feedback(cid: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    rows = await _session_repository_call(
        "list_feedback",
        cid,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    return {"data": rows}


@app.delete("/v1/conversations/{cid}")
async def delete_conversation(cid: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        conv, authority = await _session_conversation_for_identity(cid, ident, tenant)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    if not conv or conv["user_id"] != ident.user_id:
        return JSONResponse({"detail": "无权访问该会话"}, status_code=403)
    await _session_repository_call(
        "delete_conversation",
        cid,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    return {"ok": True}


# ---- 审计链校验（管理员）：对外出"链完整/被篡改"证明（等保/H3 验收）----
@app.get("/v1/admin/audit/verify")
async def verify_audit(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return await asyncio.to_thread(_REPO.verify_chain)


@app.get("/v1/admin/authz-shadow-mismatches")
async def list_authz_shadow_mismatches(
    request: Request,
    limit: int = 100,
    user: str | None = None,
    project: str | None = None,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    data = await asyncio.to_thread(
        _REPO.list_authz_shadow_mismatches, limit, user, project, tenant_id=tenant.tenant_id
    )
    return {"data": data}


@app.get("/v1/admin/approvals")
async def admin_approvals(
    request: Request,
    status: str | None = None,
    project: str | None = None,
    user: str | None = None,
    limit: int = 100,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(
            request, ident, project=project, profile_applicable=False,
        )
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant_id = str(scope["tenant_id"])
    project_key = str(scope["project"])
    rows = await asyncio.to_thread(
        _APPROVALS.list,
        tenant_id,
        status=status,
        project=project_key,
        user_id=user,
        limit=limit,
    )
    counts = await asyncio.to_thread(_APPROVALS.status_counts, tenant_id, project=project_key)
    return {
        "data": [_approval_admin_response(row) for row in rows],
        "summary": counts,
        "tenant_id": tenant_id,
        "project": project_key,
        "scope": scope,
    }


@app.get("/v1/admin/budget/status")
async def admin_budget_status(request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    return {
        "data": _budget_status_data(
            ident, tenant, project=str(scope["project"]), profile_key=scope["profile_key"],
        )
    }


@app.get("/v1/admin/secrets/status")
async def admin_secret_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return _scoped_query_response(request, ident, lambda scoped_project: _secret_status_data(project=scoped_project))


class RagRolloutRequestIn(BaseModel):
    tenant_ids: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    profile_keys: list[str] = Field(default_factory=list)
    knowledge_ids: list[str] = Field(default_factory=list)
    reason: str = ""
    ticket: str = ""


class RagRolloutDecisionIn(BaseModel):
    request_id: str
    reason: str = ""


class RagRolloutEnableIn(BaseModel):
    request_id: str
    reason: str = ""
    clear_global_kill_switch: bool = False


class RagRolloutDisableIn(BaseModel):
    reason: str = ""
    global_kill_switch: bool = True


class RagRolloutRollbackIn(BaseModel):
    reason: str = ""


def _validated_rag_rollout_scope(body: RagRolloutRequestIn, ident: Identity, tenant) -> dict[str, list[str]]:
    """Reject caller-supplied rollout collections unless each is provably scoped."""
    tenant_ids = {str(value) for value in body.tenant_ids if str(value)}
    projects = {str(value) for value in body.projects if str(value)}
    profile_keys = {str(value) for value in body.profile_keys if str(value)}
    knowledge_ids = {str(value) for value in body.knowledge_ids if str(value)}
    if any(value in {"*", "all", "global", "default"} for value in tenant_ids | projects | profile_keys | knowledge_ids):
        raise ValueError("rollout_scope_wildcard_or_default_forbidden")
    if tenant_ids != {tenant.tenant_id}:
        raise ValueError("rollout_tenant_scope_outside_caller")
    if len(projects) != 1 or len(profile_keys) != 1 or not knowledge_ids:
        raise ValueError("rollout_scope_requires_one_project_profile_and_knowledge")
    project = next(iter(projects))
    profile_key = next(iter(profile_keys))
    profile = _licensed_profile(profile_key)
    if _PROJECTS.get(project) is None or profile is None or profile.project_code != project:
        raise ValueError("rollout_project_profile_scope_invalid")
    permissions = set(ident.permissions or [])
    if "*" not in permissions and not any(str(code).startswith(f"agent:{project}:") for code in permissions):
        raise ValueError("rollout_project_scope_forbidden")
    allowed = set(
        _KNOWLEDGE_REGISTRY.profile_knowledge_ids(
            project=project,
            profile_key=profile_key,
            identity=ident,
            tenant=tenant,
            require_runtime=False,
        )
    )
    if not knowledge_ids <= allowed:
        raise ValueError("rollout_knowledge_scope_outside_caller")
    return {
        "tenant_ids": sorted(tenant_ids),
        "projects": sorted(projects),
        "profile_keys": sorted(profile_keys),
        "knowledge_ids": sorted(knowledge_ids),
    }


def _validate_existing_rag_rollout_request(request_id: str, ident: Identity, tenant) -> dict[str, list[str]]:
    scope = _rollout_request_scope(request_id)
    if scope is None:
        raise ValueError("unknown_rollout_request")
    return _validated_rag_rollout_scope(
        RagRolloutRequestIn(
            tenant_ids=list(scope.get("tenant_ids") or []),
            projects=list(scope.get("projects") or []),
            profile_keys=list(scope.get("profile_keys") or []),
            knowledge_ids=list(scope.get("knowledge_ids") or []),
        ),
        ident,
        tenant,
    )


class RagEvalRunIn(BaseModel):
    knowledge_id: str = "ragflow_enterprise_kb"
    source_report_path: str = DEFAULT_LIVE_EVAL_REPORT_PATH
    cases_path: str = DEFAULT_EVAL_CASES_PATH
    output_path: str = DEFAULT_EVAL_GATE_REPORT_PATH
    update_registry: bool = True
    reason: str = ""


class KnowledgeRegistryUpdateIn(BaseModel):
    patch: dict = Field(default_factory=dict)
    reason: str = ""


class KnowledgeRegistryRollbackIn(BaseModel):
    version: int | None = None
    reason: str = ""


def _knowledge_private_capability(ident: Identity | None, project: str | None = None) -> bool:
    if ident is None:
        return False
    permissions = set(ident.permissions or [])
    required = {
        "agent:system:knowledge:private:read",
        "agent:platform:knowledge:private:read",
        "agent:knowledge:private:read",
    }
    if project:
        required.add(f"agent:{project}:knowledge:private:read")
    return bool(required & permissions)


class ConfigMigrationProposeIn(BaseModel):
    domain: str
    payload: dict | None = None
    reason: str = ""


class ConfigMigrationVersionIn(BaseModel):
    domain: str
    version: int
    reason: str = ""


class ConfigMigrationRollbackIn(BaseModel):
    domain: str
    version: int | None = None
    reason: str = ""


class RuntimeDrainIn(BaseModel):
    enabled: bool
    reason: str = ""


class McpRuntimeKillSwitchIn(BaseModel):
    enabled: bool
    reason: str = ""


class SkillProposalDecisionIn(BaseModel):
    reason: str = ""


class SkillQuarantineCleanupIn(BaseModel):
    max_age_seconds: int = 604800
    max_items: int = 100
    reason: str = ""


@app.get("/v1/admin/rag/status")
async def admin_rag_status(request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    data = _rag_status_data(
        project=str(scope["project"]), profile_key=scope["profile_key"], identity=ident, tenant=tenant,
    )
    data["scope"] = scope
    return {"data": data}


@app.get("/v1/admin/config/migration/status")
async def admin_config_migration_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _config_migration_status()}


@app.get("/v1/admin/config/runtime/status")
async def admin_config_runtime_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _runtime_config_status()}


@app.post("/v1/admin/config/runtime/reload")
async def admin_config_runtime_reload(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("config.runtime.reload", "R3", "S0-P08-CONFIG-01")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        runtime = _reload_runtime_config(fail_closed=True)
        mcp_refresh = await _refresh_mcp_runtime("config_runtime_reload")
    except TenantPolicyError as e:
        return _tenant_error(e)
    except RuntimeError as e:
        return JSONResponse({"detail": str(e), "runtime": _runtime_config_status()}, status_code=503)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:config-runtime", project="system"),
        "config_runtime_reloaded",
        {"runtime": runtime, "mcp_refresh": mcp_refresh},
        trace=True,
    )
    return {"ok": True, "data": runtime, "mcp_refresh": mcp_refresh}


@app.post("/v1/admin/runtime/drain")
async def admin_runtime_drain(body: RuntimeDrainIn, request: Request):
    global _RUNTIME_DRAINING
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("runtime.drain", "R4", "S0-P08-RUNTIME-01")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _RUNTIME_DRAINING = bool(body.enabled)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:runtime-drain", project="system"),
        "runtime_drain_changed",
        {"enabled": _RUNTIME_DRAINING, "reason": body.reason, "runtime": _runtime_config_status()},
        trace=True,
    )
    return {"ok": True, "data": _runtime_config_status()}


@app.get("/v1/admin/config/migration/diff")
async def admin_config_migration_diff(request: Request, domain: str, version: int | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    try:
        return {"data": _CONFIG_STORE.diff(domain, version=version, file_snapshot=_config_domain_file_snapshot(domain))}
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)


@app.post("/v1/admin/config/migration/propose")
async def admin_config_migration_propose(body: ConfigMigrationProposeIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("config.migration.propose", "R2", "S0-P08-CONFIG-02")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        file_snapshot = _config_domain_file_snapshot(body.domain)
        payload = body.payload if body.payload is not None else file_snapshot
        version = _CONFIG_STORE.propose(
            body.domain,
            payload,
            actor=ident.user_id,
            reason=body.reason,
            file_snapshot=file_snapshot,
        )
    except (TenantPolicyError, ValueError) as e:
        if isinstance(e, TenantPolicyError):
            return _tenant_error(e)
        return JSONResponse({"detail": str(e)}, status_code=400)
    audit_hash = await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
        "config_change_proposed",
        {"version": version.safe_dict(include_payload=False)},
        trace=True,
    )
    version = _CONFIG_STORE.attach_audit_hash(body.domain, version.version, audit_hash)
    return {"ok": True, "data": version.safe_dict(include_payload=True), "status": _config_migration_status()}


@app.post("/v1/admin/config/migration/approve")
async def admin_config_migration_approve(body: ConfigMigrationVersionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("config.migration.approve", "R3", "S0-P08-CONFIG-02")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        version = _CONFIG_STORE.approve(body.domain, body.version, actor=ident.user_id, reason=body.reason)
    except (TenantPolicyError, ValueError) as e:
        if isinstance(e, TenantPolicyError):
            return _tenant_error(e)
        return JSONResponse({"detail": str(e)}, status_code=400)
    audit_hash = await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
        "config_change_approved",
        {"version": version.safe_dict(include_payload=False)},
        trace=True,
    )
    version = _CONFIG_STORE.attach_audit_hash(body.domain, body.version, audit_hash)
    return {"ok": True, "data": version.safe_dict(include_payload=False), "status": _config_migration_status()}


@app.post("/v1/admin/config/migration/apply")
async def admin_config_migration_apply(body: ConfigMigrationVersionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("config.migration.apply", "R3", "S0-P08-CONFIG-02")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        version = _CONFIG_STORE.apply(body.domain, body.version, actor=ident.user_id, reason=body.reason)
    except (TenantPolicyError, ValueError) as e:
        if isinstance(e, TenantPolicyError):
            return _tenant_error(e)
        return JSONResponse({"detail": str(e)}, status_code=400)
    audit_hash = await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
        "config_change_applied",
        {"version": version.safe_dict(include_payload=False)},
        trace=True,
    )
    version = _CONFIG_STORE.attach_audit_hash(body.domain, body.version, audit_hash)
    try:
        runtime = _reload_runtime_config(fail_closed=True)
        mcp_refresh = await _refresh_mcp_runtime(f"config_apply:{body.domain}")
    except RuntimeError as e:
        await _append_http_audit(
            _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
            "config_runtime_reload_failed",
            {"domain": body.domain, "version": body.version, "error": str(e), "runtime": _runtime_config_status()},
            trace=True,
        )
        return JSONResponse({"detail": str(e), "runtime": _runtime_config_status()}, status_code=503)
    return {
        "ok": True,
        "data": version.safe_dict(include_payload=False),
        "status": _config_migration_status(),
        "runtime": runtime,
        "mcp_refresh": mcp_refresh,
    }


@app.post("/v1/admin/config/migration/rollback")
async def admin_config_migration_rollback(body: ConfigMigrationRollbackIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("config.migration.rollback", "R3", "S0-P08-CONFIG-02")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        status = _CONFIG_STORE.rollback(body.domain, version=body.version, actor=ident.user_id, reason=body.reason)
    except (TenantPolicyError, ValueError) as e:
        if isinstance(e, TenantPolicyError):
            return _tenant_error(e)
        return JSONResponse({"detail": str(e)}, status_code=400)
    audit_hash = await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
        "config_change_rollback",
        {"domain": body.domain, "target_version": body.version, "status": status},
        trace=True,
    )
    active_version = status.get("active_version")
    if active_version is not None:
        _CONFIG_STORE.attach_audit_hash(body.domain, int(active_version), audit_hash)
    try:
        runtime = _reload_runtime_config(fail_closed=True)
        mcp_refresh = await _refresh_mcp_runtime(f"config_rollback:{body.domain}")
    except RuntimeError as e:
        await _append_http_audit(
            _admin_ctx(request, ident, tenant, thread_id="http:admin:config-migration", project="system"),
            "config_runtime_reload_failed",
            {"domain": body.domain, "target_version": body.version, "error": str(e), "runtime": _runtime_config_status()},
            trace=True,
        )
        return JSONResponse({"detail": str(e), "runtime": _runtime_config_status()}, status_code=503)
    return {
        "ok": True,
        "data": status,
        "audit_hash": audit_hash,
        "status": _config_migration_status(),
        "runtime": runtime,
        "mcp_refresh": mcp_refresh,
    }


@app.get("/v1/admin/rag/eval/status")
async def admin_rag_eval_status(request: Request, knowledge_id: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    records = _KNOWLEDGE_REGISTRY.records()
    if knowledge_id:
        records = [item for item in records if item.knowledge_id == knowledge_id]
    return {"data": summarize_records_eval_gate(records, root=_ROOT)}


@app.post("/v1/admin/rag/eval/run")
async def admin_rag_eval_run(body: RagEvalRunIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        source_report = _repo_path(body.source_report_path, DEFAULT_LIVE_EVAL_REPORT_PATH)
        cases_path = _repo_path(body.cases_path, DEFAULT_EVAL_CASES_PATH)
        output_path = _repo_path(body.output_path, DEFAULT_EVAL_GATE_REPORT_PATH)
        report = run_eval_gate(
            source_report_path=source_report,
            cases_path=cases_path,
            output_path=output_path,
            knowledge_id=body.knowledge_id,
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as e:
        return JSONResponse({"detail": str(e)}, status_code=400)

    summary = summarize_eval_gate_report(report)
    if body.update_registry:
        patch = {
            "eval_status": "passed" if report["passed"] else "failed",
            "eval": {
                "status": "passed" if report["passed"] else "failed",
                "gate_version": report.get("gate_version"),
                "report_path": _repo_relative(source_report),
                "gate_report_path": _repo_relative(output_path),
                "generated_at": report.get("generated_at"),
                "metrics": summary["metrics"],
                "thresholds": summary["thresholds"],
                "failed_gates": summary["failed_gates"],
                "missing_case_types": summary["missing_case_types"],
                "failed_case_count": summary["evidence_export"].get("failed_case_count", 0),
                "evidence_export": {
                    "sanitized": True,
                    "content_included": False,
                    "query_included": False,
                    "secret_included": False,
                    "failed_case_count": summary["evidence_export"].get("failed_case_count", 0),
                },
            },
        }
        _KNOWLEDGE_REGISTRY.update_record(
            body.knowledge_id,
            patch,
            actor=ident.user_id,
            reason=body.reason or "rag eval gate run",
        )
        _refresh_rag_runtime()

    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-eval", project="system"),
        "rag_eval_gate_run",
        {
            "knowledge_id": body.knowledge_id,
            "update_registry": body.update_registry,
            "summary": summary,
        },
        trace=True,
    )
    return {"ok": True, "data": report, "summary": summary}


@app.get("/v1/admin/knowledge/registry")
async def admin_knowledge_registry(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    result = _KNOWLEDGE_REGISTRY.list_status(
        identity=ident,
        tenant=tenant,
        project=str(scope["project"]),
        profile_key=scope["profile_key"],
        include_private=_knowledge_private_capability(ident, str(scope["project"])),
    )
    result["scope"] = scope
    return result


@app.get("/v1/admin/knowledge/registry/{knowledge_id}")
async def admin_knowledge_registry_detail(knowledge_id: str, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    record = _KNOWLEDGE_REGISTRY.get(knowledge_id)
    if record is None:
        return JSONResponse({"detail": "knowledge_not_found"}, status_code=404)
    data = record.to_status(identity=ident, tenant=tenant, include_private=_knowledge_private_capability(ident, record.project))
    if not data.get("authorization", {}).get("allowed"):
        # Do not reveal whether an inaccessible registry ID, provider dataset,
        # or provider document exists.
        return JSONResponse({"detail": "knowledge_not_found"}, status_code=404)
    return {"data": data}


@app.post("/v1/admin/knowledge/registry/{knowledge_id}/update")
async def admin_knowledge_registry_update(knowledge_id: str, body: KnowledgeRegistryUpdateIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_KNOWLEDGE):
        return _domain_managed_response(DOMAIN_RAG_KNOWLEDGE)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        record = _KNOWLEDGE_REGISTRY.update_record(
            knowledge_id,
            body.patch,
            actor=ident.user_id,
            reason=body.reason,
        )
        _refresh_rag_runtime()
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    if not _knowledge_private_capability(ident, str(record.get("project") or "")):
        record = dict(record)
        record.pop("provider_dataset_ids", None)
        record.pop("provider_document_ids", None)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:knowledge-registry", project="system"),
        "knowledge_registry_updated",
        {"knowledge_id": knowledge_id, "record": record},
        trace=True,
    )
    return {"ok": True, "data": record, "state": _KNOWLEDGE_REGISTRY.safe_state_summary()}


@app.post("/v1/admin/knowledge/registry/rollback")
async def admin_knowledge_registry_rollback(body: KnowledgeRegistryRollbackIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_KNOWLEDGE):
        return _domain_managed_response(DOMAIN_RAG_KNOWLEDGE)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        state = _KNOWLEDGE_REGISTRY.rollback(actor=ident.user_id, version=body.version, reason=body.reason)
        _refresh_rag_runtime()
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:knowledge-registry", project="system"),
        "knowledge_registry_rollback",
        {"state": state},
        trace=True,
    )
    return {"ok": True, "data": state}


@app.get("/v1/admin/rag/rollout/status")
async def admin_rag_rollout_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _RAG_ROLLOUT.safe_status()}


@app.post("/v1/admin/rag/rollout/request")
async def admin_rag_rollout_request(body: RagRolloutRequestIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        scope = _validated_rag_rollout_scope(body, ident, tenant)
        row = _RAG_ROLLOUT.create_request(scope, actor=ident.user_id, reason=body.reason, ticket=body.ticket)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_requested",
        {"request": row},
        trace=True,
    )
    return {"ok": True, "data": row, "rollout": _RAG_ROLLOUT.safe_status()}


@app.post("/v1/admin/rag/rollout/approve")
async def admin_rag_rollout_approve(body: RagRolloutDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        _validate_existing_rag_rollout_request(body.request_id, ident, tenant)
        row = _RAG_ROLLOUT.approve(body.request_id, actor=ident.user_id, reason=body.reason)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_approved",
        {"request": row},
        trace=True,
    )
    return {"ok": True, "data": row, "rollout": _RAG_ROLLOUT.safe_status()}


@app.post("/v1/admin/rag/rollout/reject")
async def admin_rag_rollout_reject(body: RagRolloutDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        _validate_existing_rag_rollout_request(body.request_id, ident, tenant)
        row = _RAG_ROLLOUT.reject(body.request_id, actor=ident.user_id, reason=body.reason)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_rejected",
        {"request": row},
        trace=True,
    )
    return {"ok": True, "data": row, "rollout": _RAG_ROLLOUT.safe_status()}


@app.post("/v1/admin/rag/rollout/enable")
async def admin_rag_rollout_enable(body: RagRolloutEnableIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        _validate_existing_rag_rollout_request(body.request_id, ident, tenant)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    gate = _rollout_eval_gate_for_request(body.request_id)
    if gate is not None and not gate.get("allowed"):
        await _append_http_audit(
            _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
            "rag_rollout_eval_gate_blocked",
            {"request_id": body.request_id, "gate": gate},
            trace=True,
        )
        return JSONResponse(
            {"detail": "rag_eval_gate_failed", "gate": gate},
            status_code=400,
        )
    try:
        status = _RAG_ROLLOUT.enable(
            body.request_id,
            actor=ident.user_id,
            reason=body.reason,
            clear_global_kill_switch=body.clear_global_kill_switch,
        )
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_enabled",
        {"request_id": body.request_id, "status": status},
        trace=True,
    )
    return {"ok": True, "data": status}


@app.post("/v1/admin/rag/rollout/disable")
async def admin_rag_rollout_disable(body: RagRolloutDisableIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    status = _RAG_ROLLOUT.disable(
        actor=ident.user_id,
        reason=body.reason,
        global_kill_switch=body.global_kill_switch,
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_disabled",
        {"status": status},
        trace=True,
    )
    return {"ok": True, "data": status}


@app.post("/v1/admin/rag/rollout/rollback")
async def admin_rag_rollout_rollback(body: RagRolloutRollbackIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    if _domain_has_active_config(DOMAIN_RAG_ROLLOUT):
        return _domain_managed_response(DOMAIN_RAG_ROLLOUT)
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    status = _RAG_ROLLOUT.rollback(actor=ident.user_id, reason=body.reason)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:rag-rollout", project="system"),
        "rag_rollout_rollback",
        {"status": status},
        trace=True,
    )
    return {"ok": True, "data": status}


@app.get("/v1/admin/observability/summary")
async def admin_observability_summary(
    request: Request,
    project: str | None = None,
    limit: int = 500,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_applicable=False)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    try:
        project_key, effective_profile_key, run_authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    tenant_id = tenant.tenant_id
    scope = {
        **scope,
        "project": project_key,
        "profile_key": effective_profile_key,
        "profile_scope": "exact" if effective_profile_key else scope["profile_scope"],
    }
    if run_authority is None:
        rows = await asyncio.to_thread(
            _RUN_EVENTS.list_recent,
            tenant_id,
            project=project_key,
            limit=limit,
        )
    else:
        rows = await asyncio.to_thread(
            _RUN_EVENTS.list_recent,
            tenant_id,
            project=project_key,
            limit=limit,
            authority=_workspace_state_binding(run_authority),
        )
    return {
        "data": {
            "tenant_id": tenant_id,
            "project": project_key,
            "scope": scope,
            "observer_contract": observer_contract(),
            "summary": build_observability_summary(rows),
        }
    }


@app.get("/v1/admin/usage")
async def admin_usage(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
    run_id: str | None = None,
    limit: int = 200,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    data = await asyncio.to_thread(
        _USAGE_LEDGER.query,
        str(scope["tenant_id"]),
        project=str(scope["project"]),
        profile_key=scope["profile_key"],
        run_id=run_id,
        limit=bounded_limit(limit, default=200, maximum=500),
    )
    data["read_model"] = {
        "write_on_read": False,
        "run_event_ingest": "separate_controlled_writer_required",
        "coverage": "ledger_rows_only",
    }
    return {"data": data, "scope": scope}


@app.get("/v1/admin/retention/checkpoint")
async def admin_retention_checkpoint_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    latest = _p08_redact_physical_paths(await asyncio.to_thread(latest_checkpoint))
    return {
        "data": {
            "schema_version": "p1h-2.retention-status.v1",
            "latest_checkpoint": latest,
            "mode": "checkpoint_only_no_delete",
            "run_events_delete_performed": False,
            "audit_delete_performed": False,
        }
    }


@app.post("/v1/admin/retention/checkpoint")
async def admin_retention_checkpoint_create(request: Request, project: str | None = None, limit: int = 5000):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("retention.checkpoint.create", "R4", "S0-P08-RETENTION-01")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    rows = await asyncio.to_thread(_RUN_EVENTS.list_recent, tenant.tenant_id, project=project, limit=limit)
    audit_chain = await asyncio.to_thread(_REPO.verify_chain)
    checkpoint = build_retention_checkpoint(
        tenant_id=tenant.tenant_id,
        run_events=rows,
        audit_chain=audit_chain,
        policy={"project": project, "limit": limit},
    )
    written = await asyncio.to_thread(write_checkpoint, checkpoint)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:retention", project="system"),
        "retention_checkpoint_created",
        {
            "checkpoint_hash": checkpoint.get("checkpoint_hash"),
            "event_count": checkpoint.get("run_events", {}).get("event_count"),
            "path": written.get("path"),
            "content_included": False,
        },
        trace=True,
    )
    return {"data": {**checkpoint, "written": _p08_redact_physical_paths(written)}}


class BackupRunIn(BaseModel):
    reason: str | None = Field(None, max_length=500)


@app.get("/v1/admin/backup/status")
async def admin_backup_status(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    status = await asyncio.to_thread(backup_status, CFG)
    return {"data": _p08_public_backup_status(status)}


@app.post("/v1/admin/backup/run")
async def admin_backup_run(body: BackupRunIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("backup.run", "R4", "S0-P08-BACKUP-01")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _LICENSE_SERVICE.require(
        "governance.enterprise",
        operation="http:POST:/v1/admin/backup/run:before_side_effect",
    )
    report = await asyncio.to_thread(create_backup, CFG)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:backup", project="system"),
        "backup_evidence_created",
        {
            "ok": report.get("ok"),
            "backup_dir": report.get("backup_dir"),
            "reason": body.reason,
            "integrity_ok": (report.get("integrity") or {}).get("ok"),
            "copied_count": len(report.get("copied") or []),
            "secret_included": False,
        },
        trace=True,
    )
    return {"data": _p08_public_backup_status(report)}


@app.get("/v1/admin/runs")
async def admin_runs(
    request: Request,
    project: str | None = None,
    user: str | None = None,
    event_type: str | None = None,
    run_id: str | None = None,
    thread_id: str | None = None,
    limit: int = 100,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_applicable=False)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    try:
        project_key, effective_profile_key, run_authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    tenant_id = tenant.tenant_id
    scope = {
        **scope,
        "project": project_key,
        "profile_key": effective_profile_key,
        "profile_scope": "exact" if effective_profile_key else scope["profile_scope"],
    }
    list_run_summaries = require_repository_capability(_RUN_EVENTS, "list_run_summaries")
    list_kwargs = {
        "project": project_key,
        "user_id": user,
        "event_type": event_type,
        "run_id": run_id,
        "thread_id": thread_id,
        "limit": limit,
    }
    if run_authority is not None:
        list_kwargs["authority"] = _workspace_state_binding(run_authority)
    rows = await asyncio.to_thread(list_run_summaries, tenant_id, **list_kwargs)
    return {
        "data": rows,
        "scope": scope,
        "summary": {
            "schema_version": "p1h-1.admin-run-explorer.v1",
            "tenant_id": tenant_id,
            "project": project_key,
            "user": user,
            "event_type": event_type,
            "run_id": run_id,
            "thread_id": thread_id,
            "run_count": len(rows),
            "payload_included": False,
        },
    }


@app.get("/v1/admin/doctor/status")
async def admin_doctor_status(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    try:
        project_key, effective_profile_key, memory_authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
            profile_key=profile_key,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    scope = {
        **scope,
        "project": project_key,
        "profile_key": effective_profile_key,
        "profile_scope": "exact" if effective_profile_key else scope["profile_scope"],
    }

    ready_status = await asyncio.to_thread(persistence_readiness, _PERSISTENCE, CFG)
    audit_verification = await asyncio.to_thread(_REPO.verify_chain)
    mcp_required = bool(CFG.get("mcp", {}).get("readiness_required", False))
    if _MCP_MANAGER is not None:
        mcp_status = _MCP_MANAGER.readiness(required=mcp_required)
        ready_status.setdefault("dependencies", {})["mcp"] = mcp_status
        ready_status["ok"] = bool(ready_status.get("ok", True) and mcp_status.get("ok", True))

    secrets = _secret_status_data()
    mcp = _mcp_governance_data(project_key)
    rag = _rag_status_data(project=project_key, profile_key=effective_profile_key, identity=ident, tenant=tenant)
    config_migration = rag.get("config_migration") or _config_migration_status()
    sandbox = _sandbox_governance_data(project_key)
    http_mcp = _http_oauth_mcp_beta_status(project_key)
    skill_supply_chain = _skill_supply_chain_status()
    memory_pending = await asyncio.to_thread(
        _MEMORY.review_queue,
        tenant_id=tenant.tenant_id,
        project=project_key,
        limit=200,
        authority=memory_authority,
    )
    memory_governance = {
        "summary": _memory_summary(memory_pending),
        "pending_review": len(memory_pending),
        "policy": _memory_policy(),
    }
    p1_close = _p1_close_status_data(
        project=project_key,
        profile_key=effective_profile_key,
        rag=rag,
        sandbox=sandbox,
        http_oauth_mcp_beta=http_mcp,
        skill_supply_chain=skill_supply_chain,
        memory_governance=memory_governance,
    )
    usage = await asyncio.to_thread(
        _USAGE_LEDGER.query,
        tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile_key,
        limit=200,
    )
    backup = _p08_public_backup_status(await asyncio.to_thread(backup_status, CFG))
    retention = _p08_redact_physical_paths(await asyncio.to_thread(latest_checkpoint))

    findings: list[dict] = []

    def add(code: str, severity: str, title: str, detail: str, action: str) -> None:
        findings.append({
            "code": code,
            "severity": severity,
            "title": title,
            "detail": detail,
            "action": action,
        })

    if not ready_status.get("ok"):
        add("readiness_failed", "high", "Gateway readiness failed", "One or more /ready dependencies are unhealthy.", "Inspect dependencies and block production rollout until /ready is green.")
    if audit_verification.get("verification_status") != "verified":
        add(
            "audit_unverifiable",
            "critical",
            "Audit chain is not independently verifiable",
            str(audit_verification.get("reason") or audit_verification.get("verification_status") or "unverifiable"),
            "Configure HMAC/KMS signing, preserve the failed evidence, and re-run verification before enabling production changes.",
        )
    for name, dep in (ready_status.get("dependencies") or {}).items():
        if isinstance(dep, dict) and dep.get("ok") is False:
            add(f"dependency_{name}_failed", "high", f"Dependency {name} failed", str(dep.get("detail") or dep.get("status") or "dependency_not_ready"), "Fix the dependency or keep the relevant production switch disabled.")

    missing_secrets = int((secrets.get("summary") or {}).get("missing") or 0)
    if missing_secrets:
        add("secretref_missing", "high", "SecretRef is missing", f"{missing_secrets} secret references are unresolved.", "Resolve the SecretRef backend before enabling affected providers or tools.")

    missing_mcp_adapters = int(((mcp.get("tools") or {}).get("missing_approval_adapter") or 0))
    if missing_mcp_adapters:
        add("mcp_missing_approval_adapter", "medium", "MCP approval adapter missing", f"{missing_mcp_adapters} write/high-risk MCP tools are disabled.", "Register an approval adapter or keep those tools disabled.")

    diff_count = int((config_migration.get("summary") or {}).get("diff_count") or 0)
    if diff_count:
        add("config_file_db_diff", "medium", "Versioned config differs from file bootstrap", f"{diff_count} config diff entries detected.", "Review config migration diff and approve/apply or rollback explicitly.")

    rag_failed = list((rag.get("readiness") or {}).get("failed_gates") or [])
    if rag_failed:
        add("rag_readiness_blocked", "high", "RAGFlow readiness is blocked", ", ".join(str(item) for item in rag_failed), "Run RAG readiness/eval and keep RAGFlow production answering closed.")

    p1_failed = list(p1_close.get("failed_gates") or [])
    if p1_failed:
        add("p1_close_gates_open", "medium", "P1 close has remaining gates", ", ".join(str(item) for item in p1_failed[:8]), "Close evidence gaps before expanding from gray/beta scope.")

    if not (backup.get("integrity") or {}).get("ok", True):
        add("backup_integrity_failed", "high", "SQLite integrity check failed", "One or more configured SQLite stores failed integrity_check.", "Block production expansion and run backup/restore diagnostics.")
    if not retention:
        add("retention_checkpoint_missing", "medium", "Retention checkpoint missing", "No run_events/audit checkpoint has been written yet.", "Create a retention checkpoint before enabling longer production retention windows.")

    severity_rank = {"critical": 3, "high": 2, "medium": 1, "low": 0}
    max_severity = max((severity_rank.get(str(item.get("severity")), 0) for item in findings), default=0)
    return {
        "data": {
            "schema_version": "p1h-1.doctor.v1",
            "tenant_id": tenant.tenant_id,
            "project": project_key,
            "profile_key": effective_profile_key,
            "scope": scope,
            "ok": max_severity < 2,
            "summary": {
                "finding_count": len(findings),
                "high_or_critical": sum(1 for item in findings if item.get("severity") in {"critical", "high"}),
                "ready_ok": bool(ready_status.get("ok")),
                "audit_verification_status": audit_verification.get("verification_status"),
                "secret_missing": missing_secrets,
                "config_diff_count": diff_count,
                "rag_decision": (rag.get("readiness") or {}).get("decision"),
                "p1_close_decision": p1_close.get("decision"),
                "usage_ledger_rows": usage.get("summary", {}).get("ledger_row_count", 0),
                "backup_integrity_ok": bool((backup.get("integrity") or {}).get("ok", True)),
                "retention_checkpoint_present": bool(retention),
            },
            "sections": {
                "readiness": ready_status,
                "audit": audit_verification,
                "secrets": secrets.get("summary") or {},
                "mcp": mcp,
                "rag": {
                    "summary": rag.get("summary") or {},
                    "runtime": rag.get("runtime") or {},
                    "readiness": rag.get("readiness") or {},
                    "rollout": rag.get("rollout") or {},
                },
                "config_migration": {
                    "summary": config_migration.get("summary") or {},
                    "domains": config_migration.get("domains") or {},
                },
                "p1_close": {
                    "decision": p1_close.get("decision"),
                    "failed_gates": p1_close.get("failed_gates") or [],
                    "matrix": p1_close.get("matrix") or {},
                },
                "ops": {
                    "usage": usage.get("summary") or {},
                    "backup": {
                        "integrity": backup.get("integrity") or {},
                        "last_report": backup.get("last_report"),
                    },
                    "retention": {
                        "latest_checkpoint": retention,
                        "mode": "checkpoint_only_no_delete",
                    },
                },
            },
            "findings": findings,
        }
    }


@app.get("/v1/admin/p1-close/status")
async def admin_p1_close_status(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _p1_close_status_data(project=project, profile_key=profile_key)}


@app.get("/v1/admin/control-plane/status")
async def admin_control_plane_status(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    try:
        project_key, effective_profile_key, memory_authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
            profile_key=profile_key,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    scope = {
        **scope,
        "project": project_key,
        "profile_key": effective_profile_key,
        "profile_scope": "exact" if effective_profile_key else scope["profile_scope"],
    }
    approvals = await asyncio.to_thread(_APPROVALS.status_counts, tenant.tenant_id, project=project_key)
    secrets = _secret_status_data()["summary"]
    profiles = list_agent_profiles(_AGENT_PROFILES, include_disabled=True)
    for item in profiles:
        item["license_allowed"] = _LICENSE_SERVICE.is_profile_allowed(item["key"])
        item["effective_enabled"] = bool(item.get("enabled") and item["license_allowed"])
    skills = _SKILLS.admin_skill_dicts()
    budget = _budget_status_data(ident, tenant, project=project_key, profile_key=effective_profile_key)
    rag = _rag_status_data(project=project_key, profile_key=effective_profile_key, identity=ident, tenant=tenant)
    sandbox = _sandbox_governance_data(project_key)
    http_oauth_mcp_beta = _http_oauth_mcp_beta_status(project_key)
    skill_supply_chain = _skill_supply_chain_status()
    memory_rows = await asyncio.to_thread(
        _MEMORY.list_memories,
        ident.user_id,
        project_key,
        tenant_id=tenant.tenant_id,
        profile_key=effective_profile_key,
        limit=200,
        authority=memory_authority,
    )
    memory_pending = await asyncio.to_thread(
        _MEMORY.review_queue,
        tenant_id=tenant.tenant_id,
        project=project_key,
        limit=200,
        authority=memory_authority,
    )
    memory_governance = {
        "summary": _memory_summary(memory_rows),
        "pending_review": len(memory_pending),
        "policy": _memory_policy(),
    }
    observability_rows = await asyncio.to_thread(
        _RUN_EVENTS.list_recent,
        tenant.tenant_id,
        project=project_key,
        limit=500,
        authority=_workspace_state_binding(memory_authority),
    )
    observability = build_observability_summary(observability_rows)
    usage = await asyncio.to_thread(
        _USAGE_LEDGER.query,
        tenant.tenant_id,
        project=project_key,
        profile_key=effective_profile_key,
        limit=200,
    )
    backup = _p08_public_backup_status(await asyncio.to_thread(backup_status, CFG))
    retention = _p08_redact_physical_paths(await asyncio.to_thread(latest_checkpoint))
    p1_close = _p1_close_status_data(
        project=project_key,
        profile_key=effective_profile_key,
        rag=rag,
        sandbox=sandbox,
        http_oauth_mcp_beta=http_oauth_mcp_beta,
        skill_supply_chain=skill_supply_chain,
        memory_governance=memory_governance,
    )
    return {
        "data": {
            "scope": scope,
            "tenant_id": tenant.tenant_id,
            "project": project_key,
            "profile_key": effective_profile_key,
            "mcp": _mcp_governance_data(project_key),
            "sandbox": sandbox,
            "http_oauth_mcp_beta": http_oauth_mcp_beta,
            "skill_supply_chain": skill_supply_chain,
            "memory_governance": memory_governance,
            "p1_close": p1_close,
            "skills": {
                "total": len(skills),
                "custom": sum(1 for item in skills if item.get("source") == "custom"),
                "builtin": sum(1 for item in skills if item.get("source") == "builtin"),
                "pending_supply_chain": skill_supply_chain.get("pending_review", 0),
                "quarantined_supply_chain": skill_supply_chain.get("quarantined", 0),
            },
            "profiles": {
                "total": len(profiles),
                "enabled": sum(1 for item in profiles if item.get("effective_enabled")),
                "disabled": sum(1 for item in profiles if not item.get("effective_enabled")),
            },
            "approvals": approvals,
            "budget": {
                "hard_gate": budget["hard_gate"],
                "kill_switch": budget["kill_switch"],
                "effective_limits": budget["effective_limits"],
                "events": budget["events"],
            },
            "secrets": secrets,
            "rag": {
                "summary": rag["summary"],
                "runtime": rag["runtime"],
                "hard_gates": rag["hard_gates"],
                "eval_gate": rag.get("eval_gate", {}),
                "rollout": rag.get("rollout", {}),
                "knowledge_registry": rag.get("knowledge_registry", {}),
                "readiness": {
                    "decision": rag["readiness"]["decision"],
                    "failed_gates": rag["readiness"]["failed_gates"],
                },
            },
            "observability": {
                "observer_contract": observer_contract(),
                "summary": observability,
                "trace_contract": {
                    "traceparent_supported": True,
                    "trace_id_format": "w3c_trace_id_32_hex",
                    "span_export": "contract_only_no_external_sink",
                },
            },
            "ops": {
                "usage": usage.get("summary") or {},
                "cost_contract": {
                    "schema_version": usage.get("schema_version"),
                    "persistent": True,
                    "payload_included": False,
                    "secret_included": False,
                    "cost_status_values": ["reported", "estimated", "unpriced", "not_applicable"],
                },
                "backup": {
                    "integrity": backup.get("integrity") or {},
                    "last_report": backup.get("last_report"),
                    "pg": backup.get("pg"),
                },
                "retention": {
                    "latest_checkpoint": retention,
                    "mode": "checkpoint_only_no_delete",
                    "hash_chain_preserved": True,
                },
            },
            "hard_requirements": {
                "http_oauth_mcp_open": bool(http_oauth_mcp_beta.get("beta_enabled")),
                "http_oauth_mcp_production_open": False,
                "http_oauth_mcp_beta_open": bool(http_oauth_mcp_beta.get("beta_enabled")),
                "community_skills_auto_install_open": False,
                "auto_skill_learning_open": False,
                "automatic_memory_committed_without_approval": False,
                "arbitrary_url_ingestion_open": False,
                "private_network_block_default": True,
                "metadata_endpoint_block_default": True,
                "localhost_block_default": True,
                "sandbox_baseline_enforced": True,
                "multiple_rag_providers_open": False,
                "ragflow_production_open": bool(rag["runtime"].get("production_enabled")),
                "ragflow_gray_rollout_open": bool(rag["runtime"].get("gray_rollout_enabled")),
                "p1_close_limited_prod_allowed": bool(p1_close.get("limited_production_allowed")),
            },
            "p0c_ragflow_readiness": {
                "can_start_design": True,
                "adapter_configured": bool(rag["summary"].get("ragflow_configured")),
                "enabled_knowledge": rag["summary"].get("enabled_knowledge", 0),
                "production_enabled": bool(rag["runtime"].get("production_enabled")),
                "gray_rollout_enabled": bool(rag["runtime"].get("gray_rollout_enabled")),
                "knowledge_registry_runtime_enabled": rag["runtime"].get("knowledge_registry_runtime_enabled", 0),
                "must_rerun_p0a_isolation_and_rag_acl": True,
                "chat_completion_allowed": False,
            },
        }
    }


# ---- Agent Profile / 工具目录（控制面只读）：目录不授予权限，运行时仍由 RBAC/permission code 强制 ----
@app.get("/v1/admin/agent/tool-catalog")
async def admin_agent_tool_catalog(
    request: Request,
    project: str | None = None,
    include_system: bool = False,
    include_disabled: bool = True,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    data = list_tool_catalog(project, include_system=include_system, include_disabled=include_disabled)
    if _MCP_MANAGER is not None:
        data.extend(_MCP_MANAGER.catalog_entries(project, include_disabled=include_disabled))
    data = _attach_related_skills(data)
    return {
        "data": data,
        "authz_source": _AUTHZ_SOURCE,
    }


@app.get("/v1/admin/mcp/servers")
async def admin_mcp_servers(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _MCP_MANAGER.safe_servers() if _MCP_MANAGER is not None else []}


@app.get("/v1/admin/mcp/runtime")
async def admin_mcp_runtime(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {
        "data": _MCP_MANAGER.runtime_status() if _MCP_MANAGER is not None else {"loaded": False},
        "drift": _MCP_MANAGER.drift_status() if _MCP_MANAGER is not None else {},
    }


@app.post("/v1/admin/mcp/runtime/refresh")
async def admin_mcp_runtime_refresh(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("mcp.runtime.refresh", "R3", "S0-P08-MCP-01")
    if blocked is not None:
        return blocked
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    refreshed = await _refresh_mcp_runtime("admin_refresh")
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:mcp-runtime", project="system"),
        "mcp_runtime_refreshed",
        {"refresh": refreshed},
        trace=True,
    )
    return {"ok": bool(refreshed.get("ok", True)), "data": refreshed}


@app.post("/v1/admin/mcp/servers/{server_name}/runtime-kill-switch")
async def admin_mcp_runtime_kill_switch(server_name: str, body: McpRuntimeKillSwitchIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    blocked = _p08_stage0_action_closed("mcp.runtime.kill_switch", "R4", "S0-P08-MCP-02")
    if blocked is not None:
        return blocked
    assert ident is not None
    if _MCP_MANAGER is None:
        return JSONResponse({"detail": "mcp_manager_not_loaded"}, status_code=404)
    try:
        tenant = _tenant_context(ident, request)
        state = _MCP_MANAGER.set_server_kill_switch(server_name, body.enabled, reason=body.reason)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:mcp-kill-switch", project="system"),
        "mcp_runtime_kill_switch_changed",
        {"server_name": server_name, "enabled": body.enabled, "reason": body.reason, "state": state},
        trace=True,
    )
    return {"ok": True, "data": state}


@app.get("/v1/admin/mcp/tools")
async def admin_mcp_tools(request: Request, project: str | None = None, include_disabled: bool = True):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_applicable=False)
    except TenantPolicyError as e:
        return _tenant_error(e)
    return {
        "data": _MCP_MANAGER.safe_tools(project=str(scope["project"]), include_disabled=include_disabled)
        if _MCP_MANAGER is not None
        else [],
        "scope": scope,
    }


@app.get("/v1/admin/agent/profiles")
async def admin_agent_profiles(request: Request, include_disabled: bool = True):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    rows = []
    for item in list_agent_profiles(_AGENT_PROFILES, include_disabled=include_disabled):
        profile = _AGENT_PROFILES.get(item["key"])
        if profile:
            item["license_allowed"] = _LICENSE_SERVICE.is_profile_allowed(profile.key)
            item["effective_enabled"] = bool(profile.enabled and item["license_allowed"])
            item["available_skill_names"] = sorted(_visible_skill_names(ident, profile.project_code, profile))
            item["available_extension_packages"] = [
                package["id"] for package in _visible_package_dicts(ident, profile.project_code, profile)
            ]
            item["available_knowledge_ids"] = _profile_available_knowledge_ids(ident, tenant, profile)
        rows.append(item)
    return {"data": rows}


@app.get("/v1/admin/agent/profiles/{profile_key}")
async def admin_agent_profile(profile_key: str, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    profile = _AGENT_PROFILES.get(profile_key)
    if profile is None:
        return JSONResponse({"detail": "未知 Agent Profile", "profile_key": profile_key}, status_code=404)
    data = profile.to_dict()
    data["license_allowed"] = _LICENSE_SERVICE.is_profile_allowed(profile.key)
    data["effective_enabled"] = bool(profile.enabled and data["license_allowed"])
    data["available_skill_names"] = sorted(_visible_skill_names(ident, profile.project_code, profile))
    data["available_extension_packages"] = [
        package["id"] for package in _visible_package_dicts(ident, profile.project_code, profile)
    ]
    data["available_knowledge_ids"] = _profile_available_knowledge_ids(ident, tenant, profile)
    return {"data": data}


@app.get("/v1/agent/profiles")
async def user_agent_profiles(request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        # The profile catalogue is an identity-filtered cross-project selector,
        # not data belonging to the currently selected project.  Preserve the
        # existing catalogue contract while still validating an explicit
        # selector and labelling the response as profile-not-applicable.
        scope = _control_plane_read_scope(request, ident, project=_explicit_project_query(request), profile_applicable=False)
    except TenantPolicyError as e:
        return _tenant_error(e)
    tenant = _tenant_context(ident, request)
    persistent_instances = None
    if _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        actor = ActorContext(
            tenant_id=tenant.tenant_id,
            subject_id=ident.user_id,
        )
        try:
            persistent_instances = await asyncio.to_thread(
                _COMMUNITY_WORKSPACE_RUNTIME.list_profile_instances,
                actor,
            )
        except Exception as exc:
            return workspace_error_response(
                request,
                exc,
                operation="agent.profile.list",
                capability="workspace.read",
            )

    if persistent_instances is not None:
        rows = []
        for instance in persistent_instances:
            profile = _AGENT_PROFILES.get(instance.profile_key)
            if (
                profile is None
                or profile.project_code != instance.project_id
            ):
                return workspace_error_response(
                    request,
                    WorkspaceControlError(
                        "COMMUNITY_AGENT_RUNTIME_REGISTRY_MISMATCH",
                        "persistent Agent instance is not bound to the runtime catalog",
                    ),
                    operation="agent.profile.list",
                    capability="workspace.read",
                )
            if (
                _explicit_project_query(request) is not None
                and profile.project_code != str(scope["project"])
            ):
                continue
            item = profile.to_dict()
            allowed_tools = _allowed_tool_names(
                ident,
                profile.project_code,
                profile.tool_names,
            )
            item["available_tool_names"] = allowed_tools
            item["available_skill_names"] = sorted(
                _visible_skill_names(ident, profile.project_code, profile)
            )
            item["available_extension_packages"] = [
                package["id"]
                for package in _visible_package_dicts(
                    ident,
                    profile.project_code,
                    profile,
                )
            ]
            item["available_knowledge_ids"] = (
                _profile_available_knowledge_ids(ident, tenant, profile)
            )
            item["agent_instance_id"] = instance.agent_instance_id
            item["workspace_id"] = instance.workspace_id
            item["status"] = instance.status.value
            item["version"] = instance.version
            item["enabled"] = instance.status.value == "enabled"
            item["effective_enabled"] = item["enabled"]
            item["available"] = item["enabled"]
            rows.append(item)
        return JSONResponse(
            {
                "data": rows,
                "authz_source": _AUTHZ_SOURCE,
                "scope": scope,
            },
            headers={"Cache-Control": "no-store"},
        )

    rows = []
    for profile in _AGENT_PROFILES.values():
        if (
            not profile.enabled
            or not _LICENSE_SERVICE.is_profile_allowed(profile.key)
            or (
                _explicit_project_query(request) is not None
                and profile.project_code != str(scope["project"])
            )
        ):
            continue
        item = profile.to_dict()
        allowed_tools = _allowed_tool_names(ident, profile.project_code, profile.tool_names)
        item["available_tool_names"] = allowed_tools
        item["available_skill_names"] = sorted(_visible_skill_names(ident, profile.project_code, profile))
        item["available_extension_packages"] = [
            package["id"] for package in _visible_package_dicts(ident, profile.project_code, profile)
        ]
        item["available_knowledge_ids"] = _profile_available_knowledge_ids(ident, tenant, profile)
        item["available"] = bool(allowed_tools)
        rows.append(item)
    return {
        "data": sorted(rows, key=lambda p: (p["project_code"], p["key"])),
        "authz_source": _AUTHZ_SOURCE,
        "scope": scope,
    }


@app.get("/v1/admin/extensions/packages")
async def admin_extension_packages(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _EXTENSIONS.admin_packages()}


@app.get("/v1/admin/extensions/skills")
async def admin_extension_skills(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return {"data": _SKILLS.admin_skill_dicts()}


# ---- 运行时技能生命周期（管理员）：安装 .skill / 导出迁移 / 卸载 / 热重载 ----
# ClawHub 式"按需加载"：装一个技能 = 部署会被 run_skill_script 执行的代码，故一律管理员门控 + 审计。
# 热重载靠同步 _SKILLS.discover()（无 await→对其它协程原子，就地改 _skills，持引用的工具/中间件即时可见）。

def _builtin_skill_names() -> set[str]:
    """内置（非 custom）技能名——安装上传包时用作影子覆盖保护（禁止自定义包顶替受信内置）。"""
    return {r.name for r in _SKILLS.records() if r.source == "builtin"}


def _skill_dir_any(name: str) -> str | None:
    """任意（含内置）技能目录，用于导出。"""
    try:
        return _SKILLS.get(name).path or None
    except KeyError:
        return None


def _custom_skill_dir(name: str) -> str | None:
    """定位某自定义技能落地目录（必须在某配置根的 custom/ 下），用于卸载；非 custom/越界返回 None。"""
    for r in _SKILLS.records():
        if r.name != name or r.source != "custom":
            continue
        p = Path(r.path).resolve()
        for root in _SKILLS_ROOTS:
            base = (Path(root) / "custom").resolve()
            if base in p.parents:  # 必须真正位于 custom/ 之下（不含 base 本身）
                return str(p)
    return None


def _installed_skill_dict(name: str) -> dict | None:
    for r in _SKILLS.records():
        if r.name == name:
            return r.to_dict(admin=True)
    return None


def _installed_skill_manifest(name: str) -> dict | None:
    for record in _SKILLS.records():
        if record.name == name:
            data = record.to_dict(admin=True)
            data["_absolute_path"] = record.path
            return data
    return None


def _skill_install_options(project: str | None, package_id: str | None = None) -> dict:
    project_key = (project or "").strip()
    if not project_key:
        return {}
    if _PROJECTS.get(project_key) is None:
        raise ValueError(f"unknown project: {project_key}")
    package = (package_id or "").strip() or ("arkclaw-baixingle" if project_key == "baixingle" else f"builtin-{project_key}")
    permission = f"agent:{project_key}:skill:run"
    options = {
        "project": project_key,
        "package": package,
        "scope": "project",
        "version": "1.0.0",
        "risk_level": "medium",
        "allowed_tools": ["run_skill_script"],
        "data_domains": [f"{project_key}.operations"],
        "sandbox_profile": "high_risk_isolated",
        "network_access": "none",
        "source_kind": "arkclaw" if project_key == "baixingle" else "vango",
    }
    options["permission_codes"] = [permission]
    return options


def _admin_skill_ctx(request: Request, ident: Identity, tenant) -> RunContext:
    trace = _trace_context(request)
    ctx = RunContext(
        run_id=str(uuid.uuid4()),
        request_id=_header_or_uuid(request, "x-request-id"),
        trace_id=trace.trace_id,
        thread_id="http:admin:skill",
        tenant_id=tenant.tenant_id,
        tenant=tenant,
        identity=ident,
        project="system",
    )
    return _attach_observability(ctx, trace)


def _require_skill_management(operation: str) -> None:
    """Final transaction guard in addition to the common HTTP early gate."""

    _LICENSE_SERVICE.refresh_if_changed()
    _LICENSE_SERVICE.require_runtime(operation=operation)
    _LICENSE_SERVICE.require("skill.manage", operation=operation)


@app.post("/v1/admin/skills/install")
async def install_skill_ep(
    request: Request,
    file: UploadFile = File(...),
    overwrite: bool = False,
    project: str | None = None,
    package_id: str | None = None,
):
    """上传 .skill（zip）安装到 custom/ 并热重载。仅管理员。装即部署可执行代码→审计留痕。"""
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.install.propose")
    tmp_path = ""
    try:
        async with _SKILLS_INSTALL_SEM:  # 并发安装闸门：bound 上传落盘峰值内存/磁盘
            # 分块流式落盘（不把整包读进内存）+ 早截断（64MB）+ 首块 ZIP 魔数校验
            fd, tmp_path = tempfile.mkstemp(suffix=".skill")
            size, first = 0, True
            with os.fdopen(fd, "wb") as f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    if first:
                        if not chunk.startswith(b"PK\x03\x04"):  # ZIP 魔数，不信扩展名/Content-Type
                            return JSONResponse({"detail": "请上传有效的技能包（.skill / zip）"}, status_code=400)
                        first = False
                    size += len(chunk)
                    if size > 64 * 1024 * 1024:
                        return JSONResponse({"detail": "技能包过大（上限 64MB）"}, status_code=400)
                    f.write(chunk)
            if first:  # 空文件
                return JSONResponse({"detail": "空文件"}, status_code=400)
            async with _SKILLS_LOCK:
                install_options = _skill_install_options(project, package_id)
                proposal = await asyncio.to_thread(
                    _SKILL_SUPPLY_CHAIN.propose,
                    tmp_path,
                    filename=file.filename or "upload.skill",
                    actor=ident.user_id,
                    reason="legacy install endpoint submitted to P1-7 supply chain",
                    overwrite=overwrite,
                    install_options=install_options,
                )
    except (ValueError, FileExistsError) as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    except Exception as e:  # noqa: BLE001
        logger.exception("skill install failed")
        return JSONResponse({"detail": f"安装失败：{type(e).__name__}: {e}"}, status_code=500)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant), "skill_install_proposed",
        {"proposal": proposal.safe_dict(), "overwrite": overwrite, "bytes": size},
        trace=True,
    )
    return JSONResponse(
        {
            "ok": True,
            "requires_approval": True,
            "proposal": proposal.safe_dict(),
            "skill": proposal.manifest,
            "available": False,
        },
        status_code=202,
    )


@app.get("/v1/admin/skills/proposals")
async def list_skill_proposals_ep(request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    return _scoped_query_response(request, ident, _skill_proposals_response)


@app.post("/v1/admin/skills/quarantine/cleanup")
async def cleanup_skill_quarantine_ep(body: SkillQuarantineCleanupIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.quarantine.cleanup")
    report = _SKILL_SUPPLY_CHAIN.cleanup_quarantine(
        max_age_seconds=max(body.max_age_seconds, 0),
        max_items=max(body.max_items, 0),
    )
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant),
        "skill_quarantine_cleanup",
        {"report": report, "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "data": report, "summary": _SKILL_SUPPLY_CHAIN.status()}


@app.get("/v1/admin/skills/proposals/{proposal_id}/diff")
async def skill_proposal_diff_ep(proposal_id: str, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    proposal = _SKILL_SUPPLY_CHAIN.get(proposal_id)
    if proposal is None:
        return JSONResponse({"detail": "unknown proposal"}, status_code=404)
    return {"data": _SKILL_SUPPLY_CHAIN.diff(proposal_id, current=_installed_skill_manifest(proposal.skill_name))}


@app.post("/v1/admin/skills/proposals/{proposal_id}/approve")
async def approve_skill_proposal_ep(proposal_id: str, body: SkillProposalDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.install.commit")
    try:
        async with _SKILLS_LOCK:
            protected = _builtin_skill_names()
            skill = await asyncio.to_thread(
                _SKILL_SUPPLY_CHAIN.approve_and_install,
                proposal_id,
                dest_root=_SKILLS_DEST_ROOT,
                protected_names=protected,
                actor=ident.user_id,
                reason=body.reason,
            )
            _SKILLS.discover()
        info = _installed_skill_dict(skill.name) or {"name": skill.name}
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    proposal = _SKILL_SUPPLY_CHAIN.get(proposal_id)
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant),
        "skill_proposal_approved",
        {"proposal": proposal.safe_dict() if proposal else {"proposal_id": proposal_id}, "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "proposal": proposal.safe_dict() if proposal else None, "skill": info}


@app.post("/v1/admin/skills/proposals/{proposal_id}/quarantine")
async def quarantine_skill_proposal_ep(proposal_id: str, body: SkillProposalDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.quarantine")
    try:
        proposal = _SKILL_SUPPLY_CHAIN.quarantine(proposal_id, actor=ident.user_id, reason=body.reason)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=404)
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant),
        "skill_proposal_quarantined",
        {"proposal": proposal.safe_dict(), "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "proposal": proposal.safe_dict()}


@app.post("/v1/admin/skills/proposals/{proposal_id}/reject")
async def reject_skill_proposal_ep(proposal_id: str, body: SkillProposalDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.proposal.reject")
    try:
        proposal = _SKILL_SUPPLY_CHAIN.reject(proposal_id, actor=ident.user_id, reason=body.reason)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=404)
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant),
        "skill_proposal_rejected",
        {"proposal": proposal.safe_dict(), "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "proposal": proposal.safe_dict()}


@app.post("/v1/admin/skills/proposals/{proposal_id}/rollback")
async def rollback_skill_proposal_ep(proposal_id: str, body: SkillProposalDecisionIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.rollback")
    try:
        async with _SKILLS_LOCK:
            proposal = await asyncio.to_thread(
                _SKILL_SUPPLY_CHAIN.rollback,
                proposal_id,
                custom_dir=Path(_SKILLS_DEST_ROOT) / "custom",
                actor=ident.user_id,
                reason=body.reason,
            )
            _SKILLS.discover()
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant),
        "skill_proposal_rollback",
        {"proposal": proposal.safe_dict(), "reason": body.reason},
        trace=True,
    )
    return {"ok": True, "proposal": proposal.safe_dict(), "remaining": _SKILLS.names()}


@app.get("/v1/admin/skills/{name}/export")
async def export_skill_ep(name: str, request: Request):
    """导出某技能为 .skill（zip）供迁移（vangoagent↔ArkClaw↔另一台）。仅管理员。"""
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    src = _skill_dir_any(name)
    if not src:
        return JSONResponse({"detail": f"未知技能：{name}"}, status_code=404)
    fd, tmp_path = tempfile.mkstemp(suffix=".skill")
    os.close(fd)
    try:
        await asyncio.to_thread(export_skill_to_archive, src, tmp_path)
        payload = await asyncio.to_thread(Path(tmp_path).read_bytes)
    except Exception as e:  # noqa: BLE001
        logger.exception("skill export failed")
        return JSONResponse({"detail": f"导出失败：{type(e).__name__}: {e}"}, status_code=500)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.skill"'},
    )


@app.delete("/v1/admin/skills/{name}")
async def uninstall_skill_ep(name: str, request: Request):
    """卸载自定义技能（仅 custom/，内置不可卸）并热重载。仅管理员。"""
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.uninstall")
    target = _custom_skill_dir(name)
    if not target:
        return JSONResponse({"detail": f"未找到可卸载的自定义技能：{name}（内置技能不可卸载）"}, status_code=404)
    async with _SKILLS_LOCK:
        await asyncio.to_thread(shutil.rmtree, target, True)  # ignore_errors=True
        _SKILLS.discover()
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant), "skill_uninstalled", {"skill": name}, trace=True,
    )
    return {"ok": True, "skill": name, "remaining": _SKILLS.names()}


@app.post("/v1/admin/skills/reload")
async def reload_skills_ep(request: Request):
    """从磁盘重发现技能（手动装/改盘后免重启即时生效）。仅管理员。"""
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    _require_skill_management("skill.reload")
    async with _SKILLS_LOCK:
        _SKILLS.discover()
    await _append_http_audit(
        _admin_skill_ctx(request, ident, tenant), "skill_reloaded", {"skill_count": len(_SKILLS.names())}, trace=True,
    )
    return {"ok": True, "skills": _SKILLS.names()}


@app.get("/v1/extensions/packages")
async def user_extension_packages(request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    requested_profile = _profile_key(request, profile_key)
    profile = _licensed_profile(requested_profile)
    if requested_profile and profile is None:
        return JSONResponse({"detail": "unknown or disabled Agent Profile", "profile_key": requested_profile}, status_code=400)
    project_key = _request_project_key(request, explicit_project=project, explicit_profile=requested_profile)
    try:
        scope = _control_plane_read_scope(
            request, ident, project=project, profile_key=profile_key, profile_applicable=True,
        )
    except TenantPolicyError as e:
        return _tenant_error(e)
    return {
        "data": _visible_package_dicts(ident, project_key, profile),
        "project": project_key,
        "profile_key": profile.key if profile else None,
        "scope": scope,
    }


@app.get("/v1/extensions/skills")
async def user_extension_skills(request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    requested_profile = _profile_key(request, profile_key)
    profile = _licensed_profile(requested_profile)
    if requested_profile and profile is None:
        return JSONResponse({"detail": "unknown or disabled Agent Profile", "profile_key": requested_profile}, status_code=400)
    project_key = _request_project_key(request, explicit_project=project, explicit_profile=requested_profile)
    try:
        scope = _control_plane_read_scope(
            request, ident, project=project, profile_key=profile_key, profile_applicable=True,
        )
    except TenantPolicyError as e:
        return _tenant_error(e)
    return {
        "data": _visible_skill_dicts(ident, project_key, profile),
        "project": project_key,
        "profile_key": profile.key if profile else None,
        "scope": scope,
    }


@app.get("/v1/agent/tool-catalog")
async def user_agent_tool_catalog(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    requested_profile = _profile_key(request, profile_key)
    profile = _licensed_profile(requested_profile)
    if requested_profile and profile is None:
        return JSONResponse({"detail": "未知或已停用的 Agent Profile", "profile_key": requested_profile}, status_code=400)
    project_key = _request_project_key(request, explicit_project=project, explicit_profile=requested_profile)
    try:
        scope = _control_plane_read_scope(
            request, ident, project=project, profile_key=profile_key, profile_applicable=True,
        )
    except TenantPolicyError as e:
        return _tenant_error(e)
    entries = list_tool_catalog(project_key, include_system=True, include_disabled=False)
    if _MCP_MANAGER is not None:
        entries.extend(_MCP_MANAGER.catalog_entries(project_key, include_disabled=False))
    data = []
    for entry in entries:
        runtime_project = project_key if entry["project_code"] == "system" else entry["project_code"]
        if _can_use(ident, runtime_project, entry["tool_name"]):
            data.append({**entry, "allowed": True})
    data = _attach_related_skills(data)
    return {
        "data": data,
        "project": project_key,
        "profile_key": profile.key if profile else None,
        "authz_source": _AUTHZ_SOURCE,
        "scope": scope,
    }


# ---- 用户级长期记忆管理（用户隔离：只见/改自己的）----
@app.get("/v1/mcp/servers")
async def user_mcp_servers(
    request: Request,
    project: str | None = None,
    profile_key: str | None = None,
):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_key=profile_key)
    except TenantPolicyError as e:
        return _tenant_error(e)
    rows = []
    for item in _MCP_MANAGER.safe_servers() if _MCP_MANAGER is not None else []:
        if item.get("project") and item.get("project") != scope["project"]:
            continue
        rows.append({
            "name": item.get("name"),
            "display_name": item.get("display_name"),
            "project": item.get("project"),
            "transport": item.get("transport"),
            "enabled": item.get("enabled"),
            "health": item.get("health"),
        })
    return {"data": rows, "scope": scope}


class MemoryIn(BaseModel):
    content: str
    name: str | None = None
    type: str = "user"
    status: str = "approved"
    sensitivity: str = "internal"
    ttl_days: int | None = None
    profile_key: str | None = None


class MemoryDecisionIn(BaseModel):
    reason: str = ""


def _memory_scope_error(exc: Exception) -> JSONResponse:
    code = getattr(exc, "code", None) or str(exc) or "memory_scope_invalid"
    return JSONResponse({"detail": code, "disposition": "fail_closed", "requirement": "P07-MEMORY-SCOPE"}, status_code=400)


def _memory_resolve_scope(
    request: Request,
    *,
    project: str | None = None,
    profile_key: str | None = None,
) -> tuple[str, str | None]:
    requested_profile = _profile_key(request, profile_key)
    project_key = _request_project_key(
        request,
        explicit_project=project,
        explicit_profile=requested_profile,
    )
    profile = _licensed_profile(requested_profile)
    if requested_profile and profile is None:
        raise ScopeResolutionError("unknown_profile", requested_profile)
    return project_key, profile.key if profile else None


async def _workspace_request_scope(
    request: Request,
    ident: Identity,
    tenant,
    *,
    project: str | None = None,
    profile_key: str | None = None,
) -> tuple[str, str | None, object | None]:
    """Resolve a request namespace and its trusted Community authority."""

    project_key, effective_profile = _memory_resolve_scope(
        request,
        project=project,
        profile_key=profile_key,
    )
    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return project_key, effective_profile, None
    profile = (
        _licensed_profile(effective_profile)
        if effective_profile is not None
        else _default_profile_for_project(project_key)
    )
    if profile is None:
        raise WorkspaceControlError(
            "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED",
            "the requested Community Agent profile is not allowed",
        )
    authority = await _workspace_authority_for_profile(
        ident,
        tenant,
        project_id=project_key,
        profile_key=profile.key,
    )
    return project_key, profile.key, authority


async def _memory_row_for_identity(
    *,
    ident: Identity,
    tenant,
    user_id: str,
    mem_id: int,
) -> tuple[dict | None, object | None]:
    """Find a memory only through each enabled, trusted Community profile."""

    if not _COMMUNITY_WORKSPACE_RUNTIME.enabled:
        return (
            await asyncio.to_thread(
                _MEMORY.get,
                user_id,
                mem_id,
                tenant_id=tenant.tenant_id,
            ),
            None,
        )

    actor = ActorContext(tenant_id=tenant.tenant_id, subject_id=ident.user_id)
    instances = await asyncio.to_thread(
        _COMMUNITY_WORKSPACE_RUNTIME.list_profile_instances,
        actor,
    )
    for instance in instances:
        try:
            authority = await _workspace_authority_for_profile(
                ident,
                tenant,
                project_id=instance.project_id,
                profile_key=instance.profile_key,
            )
        except WorkspaceControlError as exc:
            if exc.code == "COMMUNITY_AGENT_INSTANCE_DISABLED":
                continue
            raise
        row = await asyncio.to_thread(
            _MEMORY.get,
            user_id,
            mem_id,
            tenant_id=tenant.tenant_id,
            authority=authority,
        )
        if row is not None:
            return row, authority
    return None, None


def _redacted_memory_row(row: dict, *, include_content: bool = False) -> dict:
    content = str(row.get("content") or "")
    public = {
        key: copy.deepcopy(value)
        for key, value in row.items()
        if key
        not in {
            "content",
            "embedding",
            "threat_scan",
            "provenance",
            "source_message_id",
        }
    }
    public["content_included"] = bool(include_content)
    public["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest() if content else ""
    public["content_length"] = len(content)
    public["classification"] = row.get("sensitivity") or "internal"
    public["provenance"] = {
        key: value
        for key, value in (row.get("provenance") or {}).items()
        if key in {"source", "profile_key", "automatic", "review_required_reason"}
    }
    public["reveal"] = {
        "supported": False,
        "reason": "B02_DATA_CLASSIFICATION_NOT_SIGNED",
        "required_capability": "R1",
        "ttl_required": True,
        "read_audit_required": True,
    }
    if include_content:
        public["content"] = content
    return public


def _redacted_memory_rows(rows: list[dict]) -> list[dict]:
    return [_redacted_memory_row(row) for row in rows]


def _memory_metadata_export(payload: dict) -> dict:
    rows = list(payload.get("items") or [])
    return {
        "schema_version": "cpv2.p07.memory-export.metadata.v1",
        "tenant_id": payload.get("tenant_id") or "",
        "user_id": payload.get("user_id") or "",
        "project": payload.get("project") or "",
        "memory_count": int(payload.get("memory_count") or len(rows)),
        "content_included": False,
        "export_supported": False,
        "reason": "B02_DATA_CLASSIFICATION_NOT_SIGNED",
        "items": _redacted_memory_rows(rows),
    }


async def _memory_scoped_row(
    *,
    request: Request,
    ident: Identity,
    tenant,
    user_id: str,
    mem_id: int,
    project: str | None = None,
    profile_key: str | None = None,
) -> tuple[dict | None, JSONResponse | None, str, str | None, object | None]:
    selector_explicit = bool(
        project
        or profile_key
        or (request.headers.get("x-vango-project") or "").strip()
        or (request.headers.get("x-vango-agent-profile") or "").strip()
    )
    try:
        project_key, effective_profile = _memory_resolve_scope(request, project=project, profile_key=profile_key)
    except ScopeResolutionError as exc:
        return None, _memory_scope_error(exc), "", None, None
    authority = None
    try:
        if _COMMUNITY_WORKSPACE_RUNTIME.enabled and not selector_explicit:
            row, authority = await _memory_row_for_identity(
                ident=ident,
                tenant=tenant,
                user_id=user_id,
                mem_id=mem_id,
            )
            if authority is not None:
                authority_scope = require_workspace_state_authority(authority)
                project_key = authority_scope.project_id
                effective_profile = authority_scope.profile_key
        elif _COMMUNITY_WORKSPACE_RUNTIME.enabled:
            project_key, effective_profile, authority = await _workspace_request_scope(
                request,
                ident,
                tenant,
                project=project,
                profile_key=profile_key,
            )
            row = await asyncio.to_thread(
                _MEMORY.get,
                user_id,
                mem_id,
                tenant_id=tenant.tenant_id,
                authority=authority,
            )
        else:
            row, authority = await _memory_row_for_identity(
                ident=ident,
                tenant=tenant,
                user_id=user_id,
                mem_id=mem_id,
            )
    except WorkspaceControlError as exc:
        return (
            None,
            workspace_error_response(
                request,
                exc,
                operation="local.state.read",
                capability="local.state.read",
            ),
            project_key,
            effective_profile,
            None,
        )
    if row is None:
        return (
            None,
            JSONResponse({"detail": "memory_not_found"}, status_code=404),
            project_key,
            effective_profile,
            authority,
        )
    row_project = str(row.get("project") or "")
    if not row_project:
        return None, JSONResponse(
            {
                "detail": "memory_scope_integrity_error",
                "code": "MEMORY_SCOPE_INTEGRITY_ERROR",
                "quarantine": True,
                "content_included": False,
                "scope": {"tenant_id": tenant.tenant_id, "project": project_key, "profile_key": effective_profile},
            },
            status_code=409,
        ), project_key, effective_profile, authority
    if not selector_explicit and authority is None:
        project_key = row_project
        effective_profile = str(row.get("profile_key") or "") or None
    if row_project != project_key:
        return (
            None,
            JSONResponse({"detail": "memory_not_found"}, status_code=404),
            project_key,
            effective_profile,
            authority,
        )
    row_profile = str(row.get("profile_key") or "")
    if effective_profile and row_profile and row_profile != effective_profile:
        return (
            None,
            JSONResponse({"detail": "memory_not_found"}, status_code=404),
            project_key,
            effective_profile,
            authority,
        )
    return row, None, project_key, effective_profile, authority


@app.get("/v1/memories")
async def list_memories_ep(request: Request, profile_key: str | None = None, q: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            profile_key=profile_key,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    if q:
        rows = await asyncio.to_thread(
            _MEMORY.search_text,
            ident.user_id,
            project,
            q,
            tenant_id=tenant.tenant_id,
            profile_key=effective_profile,
            authority=authority,
        )
    else:
        rows = await asyncio.to_thread(
            _MEMORY.list_memories,
            ident.user_id,
            project,
            tenant_id=tenant.tenant_id,
            profile_key=effective_profile,
            authority=authority,
        )
    return {"data": _redacted_memory_rows(rows), "summary": _memory_summary(rows), "policy": _memory_policy(), "scope": {"tenant_id": tenant.tenant_id, "project": project, "profile_key": effective_profile}}


@app.post("/v1/memories")
async def add_memory_ep(body: MemoryIn, request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not body.content or not body.content.strip():
        return JSONResponse({"detail": "content cannot be empty"}, status_code=400)
    try:
        project, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            profile_key=body.profile_key or profile_key,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.write",
            capability="local.state.write",
        )
    scan = scan_memory_content(body.content)
    safe_content = str(scan.get("sanitized_content") or body.content)
    emb = (await _EMB.embed([safe_content]))[0]
    name = (body.name or "").strip() or safe_content[:24].strip()
    requires_review = body.status == "pending_review" or memory_requires_review(body.sensitivity, scan)
    status = "pending_review" if requires_review else "approved"
    method = _MEMORY.propose if requires_review else _MEMORY.add
    await asyncio.to_thread(
        method,
        ident.user_id,
        project,
        body.type,
        name,
        safe_content,
        emb,
        tenant_id=tenant.tenant_id,
        profile_key=effective_profile,
        sensitivity=body.sensitivity,
        ttl_days=body.ttl_days,
        source_run_id=_header_or_uuid(request, "x-run-id"),
        creator_user_id=ident.user_id,
        approved_by=ident.user_id if status == "approved" else None,
        provenance={
            "source": "user_memory_api",
            "profile_key": effective_profile,
            "automatic": False,
            "review_required_reason": "sensitivity_or_threat" if requires_review else None,
        },
        embedding_version=_memory_policy().get("embedding_version") or "legacy",
        dedupe_key=dedupe_key(tenant.tenant_id, ident.user_id, project, effective_profile, safe_content),
        threat_scan=scan,
        authority=authority,
    )
    await _append_http_audit(
        _admin_ctx(
            request,
            ident,
            tenant,
            thread_id="http:memory",
            project=project,
            authority=authority,
        ),
        "memory_candidate_proposed" if status == "pending_review" else "memory_approved",
        {
            "memory_name": name,
            "status": status,
            "profile_key": effective_profile,
            "sensitivity": body.sensitivity,
            "threat_finding_count": scan.get("finding_count", 0),
            "content_included": False,
        },
        trace=True,
    )
    return {"ok": True, "name": name, "status": status}


@app.delete("/v1/memories/{mem_id}")
async def delete_memory_ep(mem_id: int, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    row, error, project, effective_profile, authority = await _memory_scoped_row(
        request=request,
        ident=ident,
        tenant=tenant,
        user_id=ident.user_id,
        mem_id=mem_id,
    )
    if error:
        return error
    ok = await asyncio.to_thread(
        _MEMORY.delete,
        ident.user_id,
        mem_id,
        tenant_id=tenant.tenant_id,
        actor=ident.user_id,
        reason="user_delete",
        authority=authority,
    )
    if ok:
        await _append_http_audit(
            _admin_ctx(
                request,
                ident,
                tenant,
                thread_id="http:memory",
                project=project,
                authority=authority,
            ),
            "memory_deleted",
            {"memory_id": mem_id, "actor": ident.user_id, "project": project, "profile_key": effective_profile or (row or {}).get("profile_key"), "content_included": False},
            trace=True,
        )
    return {"ok": ok}


@app.get("/v1/memories/export")
async def export_memories_ep(request: Request, profile_key: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            profile_key=profile_key,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    payload = await asyncio.to_thread(
        _MEMORY.export_user,
        ident.user_id,
        project,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    public_payload = _memory_metadata_export(payload)
    await _append_http_audit(
        _admin_ctx(
            request,
            ident,
            tenant,
            thread_id="http:memory",
            project=project,
            authority=authority,
        ),
        "memory_exported",
        {"memory_count": public_payload.get("memory_count"), "profile_key": effective_profile, "content_included": False, "export_supported": False},
        trace=True,
    )
    return {"data": public_payload}


@app.get("/v1/conversations/search")
async def search_conversations_ep(request: Request, q: str, profile_key: str | None = None, limit: int = 20):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_id, authority = await _session_request_scope(
            request,
            ident,
            tenant,
            explicit_profile=profile_key,
        )
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    rows = await _session_repository_call(
        "search_messages",
        ident.user_id,
        q,
        project=project_id,
        tenant_id=tenant.tenant_id,
        limit=limit,
        authority=authority,
    )
    return {"data": rows, "summary": {"total": len(rows), "content_included": True}}


@app.get("/v1/admin/memories/review")
async def admin_memory_review_ep(request: Request, project: str | None = None, user_id: str | None = None, limit: int = 100):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    rows = await asyncio.to_thread(
        _MEMORY.review_queue,
        tenant_id=tenant.tenant_id,
        project=project_key,
        user_id=user_id,
        limit=limit,
        authority=authority,
    )
    if effective_profile:
        rows = [row for row in rows if not row.get("profile_key") or row.get("profile_key") == effective_profile]
    return {"data": _redacted_memory_rows(rows), "summary": _memory_summary(rows), "policy": _memory_policy(), "scope": {"tenant_id": tenant.tenant_id, "project": project_key, "profile_key": effective_profile}}


@app.get("/v1/admin/memories/search")
async def admin_memory_search_ep(
    request: Request,
    project: str | None = None,
    user_id: str | None = None,
    q: str | None = None,
    status: str | None = None,
    limit: int = 100,
):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    statuses = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
    rows = await asyncio.to_thread(
        _MEMORY.admin_search,
        tenant_id=tenant.tenant_id,
        project=project_key,
        user_id=user_id,
        query=q,
        statuses=statuses,
        limit=limit,
        authority=authority,
    )
    if effective_profile:
        rows = [row for row in rows if not row.get("profile_key") or row.get("profile_key") == effective_profile]
    return {"data": _redacted_memory_rows(rows), "summary": _memory_summary(rows), "policy": _memory_policy(), "scope": {"tenant_id": tenant.tenant_id, "project": project_key, "profile_key": effective_profile}}


@app.get("/v1/admin/memories/export")
async def admin_memory_export_ep(request: Request, project: str, user_id: str):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    try:
        project_key, effective_profile, authority = await _workspace_request_scope(
            request,
            ident,
            tenant,
            project=project,
        )
    except ScopeResolutionError as exc:
        return _memory_scope_error(exc)
    except WorkspaceControlError as exc:
        return workspace_error_response(
            request,
            exc,
            operation="local.state.read",
            capability="local.state.read",
        )
    payload = await asyncio.to_thread(
        _MEMORY.export_user,
        user_id,
        project_key,
        tenant_id=tenant.tenant_id,
        authority=authority,
    )
    public_payload = _memory_metadata_export(payload)
    await _append_http_audit(
        _admin_ctx(
            request,
            ident,
            tenant,
            thread_id="http:admin:memory",
            project=project_key,
            authority=authority,
        ),
        "memory_admin_exported",
        {"target_user_id": user_id, "memory_count": public_payload.get("memory_count"), "profile_key": effective_profile, "content_included": False, "export_supported": False},
        trace=True,
    )
    return {"data": public_payload}


@app.delete("/v1/admin/memories/{mem_id}")
async def admin_memory_delete_ep(mem_id: int, request: Request, user_id: str, project: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    row, error, project_key, effective_profile, authority = await _memory_scoped_row(
        request=request,
        ident=ident,
        tenant=tenant,
        user_id=user_id,
        mem_id=mem_id,
        project=project,
    )
    if error:
        return error
    ok = await asyncio.to_thread(
        _MEMORY.delete,
        user_id,
        mem_id,
        tenant_id=tenant.tenant_id,
        actor=ident.user_id,
        reason="admin_delete",
        authority=authority,
    )
    if ok:
        await _append_http_audit(
            _admin_ctx(
                request,
                ident,
                tenant,
                thread_id="http:admin:memory",
                project=project_key,
                authority=authority,
            ),
            "memory_admin_deleted",
            {"memory_id": mem_id, "target_user_id": user_id, "actor": ident.user_id, "project": project_key, "profile_key": effective_profile or (row or {}).get("profile_key"), "content_included": False},
            trace=True,
        )
    return {"ok": ok}


@app.post("/v1/admin/memories/{mem_id}/approve")
async def admin_memory_approve_ep(mem_id: int, body: MemoryDecisionIn, request: Request, user_id: str):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    row, error, project_key, effective_profile, authority = await _memory_scoped_row(
        request=request,
        ident=ident,
        tenant=tenant,
        user_id=user_id,
        mem_id=mem_id,
    )
    if error:
        return error
    ok = await asyncio.to_thread(
        _MEMORY.approve,
        user_id,
        mem_id,
        tenant_id=tenant.tenant_id,
        actor=ident.user_id,
        reason=body.reason,
        authority=authority,
    )
    if ok:
        await _append_http_audit(
            _admin_ctx(
                request,
                ident,
                tenant,
                thread_id="http:admin:memory",
                project=project_key,
                authority=authority,
            ),
            "memory_approved",
            {"memory_id": mem_id, "user_id": user_id, "project": project_key, "profile_key": effective_profile or (row or {}).get("profile_key"), "reason": body.reason, "content_included": False},
            trace=True,
        )
    return {"ok": ok}


@app.post("/v1/admin/memories/{mem_id}/reject")
async def admin_memory_reject_ep(mem_id: int, body: MemoryDecisionIn, request: Request, user_id: str):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    row, error, project_key, effective_profile, authority = await _memory_scoped_row(
        request=request,
        ident=ident,
        tenant=tenant,
        user_id=user_id,
        mem_id=mem_id,
    )
    if error:
        return error
    ok = await asyncio.to_thread(
        _MEMORY.reject,
        user_id,
        mem_id,
        tenant_id=tenant.tenant_id,
        actor=ident.user_id,
        reason=body.reason,
        authority=authority,
    )
    if ok:
        await _append_http_audit(
            _admin_ctx(
                request,
                ident,
                tenant,
                thread_id="http:admin:memory",
                project=project_key,
                authority=authority,
            ),
            "memory_rejected",
            {"memory_id": mem_id, "user_id": user_id, "project": project_key, "profile_key": effective_profile or (row or {}).get("profile_key"), "reason": body.reason, "content_included": False},
            trace=True,
        )
    return {"ok": ok}


class AutomationDecisionIn(BaseModel):
    reason: str = ""
    ticket: str = ""
    change_id: str = ""
    expected_version: int | None = None


class AutomationKillSwitchIn(BaseModel):
    enabled: bool = True
    reason: str = ""
    ticket: str = ""
    change_id: str = ""
    expected_version: int | None = None
    ttl_seconds: int | None = None
    step_up_verified: bool = False
    quorum_approved: bool = False
    break_glass: bool = False
    notification_ref: str = ""
    recovery_verification: str = ""


class AutomationJobIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    prompt_template: str
    profile_key: str | None = None
    schedule: dict = Field(default_factory=lambda: {"kind": "manual"})
    variables: dict = Field(default_factory=dict)
    allowlist: dict | None = None
    budget: dict = Field(default_factory=dict)
    timeout_seconds: int = 60
    delivery: dict = Field(default_factory=lambda: {"type": "run_events"})
    next_run_at: str | None = None
    spec: dict = Field(default_factory=dict)


class UserTaskIn(BaseModel):
    """用户级定时任务（Agent 页创建，免管理员审批；护栏全部服务端强制）。"""

    name: str
    prompt_template: str
    schedule: dict
    profile_key: str | None = None
    delivery: dict = Field(default_factory=dict)
    jitter_seconds: int = 0
    timeout_seconds: int = 120
    enabled: bool = True


class UserTaskPatchIn(BaseModel):
    name: str | None = None
    prompt_template: str | None = None
    schedule: dict | None = None
    delivery: dict | None = None
    jitter_seconds: int | None = None
    timeout_seconds: int | None = None
    enabled: bool | None = None


class AutomationWebhookIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    job_id: str
    token_ref: str
    signing_secret_ref: str
    profile_key: str | None = None
    replay_window_seconds: int = 300
    allowlist: dict | None = None
    spec: dict = Field(default_factory=dict)


class ImDecisionIn(BaseModel):
    reason: str = ""
    ticket: str = ""
    change_id: str = ""
    expected_version: int | None = None


class ImChannelIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    platform: str = "feishu"
    connection_mode: Literal["websocket", "webhook"] = "websocket"
    profile_key: str | None = None
    credential_refs: dict = Field(default_factory=dict)
    transport: dict = Field(default_factory=dict)
    gating: dict = Field(default_factory=dict)
    approval: dict = Field(default_factory=dict)
    limits: dict = Field(default_factory=dict)
    budget: dict = Field(default_factory=dict)
    allowlist: dict | None = None
    prompt_template: str = "${message}"
    spec: dict = Field(default_factory=dict)


class ImBindingIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    channel_id: str
    platform_user_id_hash: str | None = None
    platform_user_id: str | None = None
    provider_display: str | None = None
    yudao_user_id: str
    yudao_display_name: str = ""
    yudao_dept_id: str = ""
    source: str = "admin_import"


class ImBindingClaimIn(BaseModel):
    channel_id: str
    platform_user_id: str
    provider_display: str | None = None
    claim_code: str


def _automation_summary(jobs: list[dict], webhooks: list[dict], runs: list[dict]) -> dict:
    return {
        "schema_version": "p1h-7.automation-summary.v1",
        "jobs": len(jobs),
        "webhooks": len(webhooks),
        "runs": len(runs),
        "job_statuses": _count_statuses(jobs),
        "webhook_statuses": _count_statuses(webhooks),
        "content_included": False,
    }


def _count_statuses(rows: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        key = str(row.get("status") or "unknown")
        out[key] = out.get(key, 0) + 1
    return out


def _automation_allowlist(tenant_id: str, project: str, profile_key: str | None, explicit: dict | None = None) -> dict:
    """Build an execution allowlist from the canonical request scope only."""
    if not profile_key:
        raise ValueError("profile_scope_required")
    canonical = {
        "tenant_ids": [tenant_id],
        "projects": [project],
        "profile_keys": [profile_key],
    }
    if not explicit:
        return canonical
    supplied = dict(explicit)
    for key, allowed in canonical.items():
        values = supplied.get(key)
        if not isinstance(values, list) or not values:
            raise ValueError(f"allowlist_{key}_required")
        normalized = {str(value) for value in values}
        if not normalized <= set(allowed):
            raise ValueError(f"allowlist_{key}_outside_caller_scope")
    unknown = set(supplied) - set(canonical)
    if unknown:
        raise ValueError("allowlist_unknown_scope_keys")
    return canonical


def _automation_job_spec(body: AutomationJobIn, *, tenant_id: str, project: str, profile_key: str | None) -> dict:
    extra = dict(getattr(body, "model_extra", None) or {})
    spec = {**extra, **dict(body.spec or {})}
    spec.update(
        {
            "target": "agent_turn",
            "prompt_template": body.prompt_template,
            "variables": dict(body.variables or {}),
            "schedule": dict(body.schedule or {"kind": "manual"}),
            "allowlist": _automation_allowlist(tenant_id, project, profile_key, body.allowlist),
            "budget": dict(body.budget or {}),
            "timeout_seconds": body.timeout_seconds,
            "delivery": dict(body.delivery or {"type": "run_events"}),
            "next_run_at": body.next_run_at,
            "payload_untrusted": False,
        }
    )
    return validate_agent_turn_spec(spec, tenant_id=tenant_id, project=project, profile_key=profile_key)


def _automation_webhook_spec(body: AutomationWebhookIn, *, tenant_id: str, project: str, profile_key: str | None) -> dict:
    extra = dict(getattr(body, "model_extra", None) or {})
    spec = {**extra, **dict(body.spec or {})}
    spec.update(
        {
            "job_id": body.job_id,
            "token_ref": body.token_ref,
            "signing_secret_ref": body.signing_secret_ref,
            "provider_contract": str(spec.get("provider_contract") or "vango-hmac-sha256-v2"),
            "replay_window_seconds": min(max(int(body.replay_window_seconds or 300), 30), 3600),
            "max_body_bytes": min(max(int(spec.get("max_body_bytes") or 256 * 1024), 1024), 256 * 1024),
            "max_events_per_minute": min(max(int(spec.get("max_events_per_minute") or 60), 1), 300),
            "allowlist": _automation_allowlist(tenant_id, project, profile_key, body.allowlist),
            "payload_untrusted": True,
        }
    )
    job = _AUTOMATION.get_job(tenant_id, body.job_id)
    if not job or job.get("project") != project:
        raise ValueError("webhook_job_not_found")
    validate_agent_turn_spec(dict(job.get("spec") or {}) | {"payload_untrusted": True}, tenant_id=tenant_id, project=project, profile_key=job.get("profile_key"))
    return spec


def _im_summary(status: dict) -> dict[str, Any]:
    return {
        "schema_version": "p1h-7.im-summary.v1",
        "channels": len(status.get("channels") or []),
        "bindings": len(status.get("bindings") or []),
        "events": len(status.get("events") or []),
        "dispatch_queue": len(status.get("dispatch_queue") or []),
        "delivery_receipts": len(status.get("delivery_receipts") or []),
        "channel_statuses": _count_statuses(status.get("channels") or []),
        "binding_statuses": _count_statuses(status.get("bindings") or []),
        "content_included": False,
    }


def _im_channel_spec(body: ImChannelIn, *, tenant_id: str, project: str, profile_key: str | None) -> dict:
    extra = dict(getattr(body, "model_extra", None) or {})
    spec = {**extra, **dict(body.spec or {})}
    spec.update(
        {
            "platform": body.platform,
            "connection_mode": body.connection_mode,
            "credential_refs": dict(body.credential_refs or {}),
            "transport": dict(body.transport or {}),
            "gating": dict(body.gating or {}),
            "approval": dict(body.approval or {}),
            "limits": dict(body.limits or {}),
            "budget": dict(body.budget or {}),
            "allowlist": _automation_allowlist(tenant_id, project, profile_key, body.allowlist),
            "prompt_template": body.prompt_template or "${message}",
            "payload_untrusted": True,
        }
    )
    return validate_channel_spec(spec, tenant_id=tenant_id, project=project, profile_key=profile_key)


def _im_platform_user_hash(body: ImBindingIn | ImBindingClaimIn) -> str:
    raw_hash = getattr(body, "platform_user_id_hash", None)
    if raw_hash:
        return str(raw_hash)
    raw_id = getattr(body, "platform_user_id", None)
    if not raw_id:
        raise ValueError("platform_user_id_or_hash_required")
    return stable_hash(str(raw_id))


def _im_ack(**payload):
    return {"ok": True, "ack": True, "content_included": False, **payload}


_P06_AUTOMATION_JOB_ACTIONS = {
    "approve": "automation.job.approve",
    "enable": "automation.job.enable",
    "disable": "automation.job.disable",
    "rollback": "automation.job.rollback",
    "run": "automation.job.run",
}
_P06_AUTOMATION_WEBHOOK_ACTIONS = {
    "approve": "automation.webhook.approve",
    "enable": "automation.webhook.enable",
    "disable": "automation.webhook.disable",
}
_P06_IM_CHANNEL_ACTIONS = {
    "approve": "im.channel.approve",
    "enable": "im.channel.enable",
    "disable": "im.channel.disable",
    "rollback": "im.channel.rollback",
}
_P06_IM_BINDING_ACTIONS = {
    "approve": "im.binding.approve",
    "disable": "im.binding.disable",
}


def _p06_scope_error(exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": str(exc), "disposition": "fail_closed", "requirement": "P06-SCOPE"}, status_code=400)


def _p06_command_error(exc: ValueError) -> JSONResponse:
    code = str(exc)
    status = 409 if code in {"version_conflict", "idempotency_key_conflict", "idempotency_in_progress"} else 428
    return JSONResponse({"detail": code, "disposition": "fail_closed", "requirement": "P06-COMMAND"}, status_code=status)


def _p06_prepare_operation(
    *,
    request: Request,
    body: Any,
    ident: Identity,
    tenant: TenantContext,
    resource: dict,
    resource_type: str,
    resource_id: str,
    action_code: str,
    side_effect_class: str,
) -> tuple[Any | None, dict | None, JSONResponse | None]:
    try:
        controls = command_controls(
            request,
            body,
            action_code=action_code,
            resource_type=resource_type,
            resource_id=resource_id,
            project=str(resource.get("project") or ""),
            current_version=int(resource.get("version") or 0),
            extra={},
        )
        op, replay = _AUTOMATION.begin_operation(
            tenant_id=tenant.tenant_id,
            project=controls.project,
            resource_type=resource_type,
            resource_id=resource_id,
            action_code=action_code,
            actor_user_id=ident.user_id,
            idempotency_key=controls.idempotency_key,
            request_hash=controls.request_hash,
            expected_version=controls.expected_version,
            reason=controls.reason,
            ticket=controls.ticket,
            side_effect_class=side_effect_class,
        )
    except ValueError as exc:
        return None, None, _p06_command_error(exc)
    if replay:
        return controls, op, JSONResponse({"data": public_operation(op), "operation": public_operation(op), "idempotent_replay": True}, status_code=200)
    return controls, op, None


def _extract_chat_id_from_body(body: bytes) -> str:
    """从飞书 webhook body 中提取原始 chat_id（内存态透传，不入库）。"""
    try:
        payload = json.loads(body)
        if "encrypt" in payload:
            return ""
        event = payload.get("event") or {}
        message = event.get("message") or {}
        return str(message.get("chat_id") or event.get("chat_id") or "")
    except Exception:
        return ""


@app.get("/v1/admin/automation/status")
async def admin_automation_status_ep(request: Request, project: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    status = _scheduler().safe_status(tenant_id=tenant.tenant_id, project=project_key)
    return {"data": status, "summary": _automation_summary(status["jobs"], status["webhooks"], status["recent_runs"])}


@app.get("/v1/admin/automation/jobs")
async def admin_automation_jobs_ep(request: Request, project: str | None = None, status: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    rows = _AUTOMATION.list_jobs(tenant.tenant_id, project=project_key, status=status)
    return {"data": [_AUTOMATION.safe_job(row) for row in rows], "summary": _automation_summary(rows, [], [])}


@app.post("/v1/admin/automation/jobs/propose")
async def admin_automation_job_propose_ep(body: AutomationJobIn, request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    effective_profile = body.profile_key or profile_key
    try:
        require_project_selector(request, explicit_project=project, explicit_profile=effective_profile)
    except ValueError as exc:
        return _p06_scope_error(exc)
    project_key = _request_project_key(
        request,
        explicit_project=project,
        explicit_profile=effective_profile,
    )
    try:
        spec = _automation_job_spec(body, tenant_id=tenant.tenant_id, project=project_key, profile_key=effective_profile)
        row = _AUTOMATION.propose_job(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
            owner_user_id=ident.user_id,
            name=body.name,
            spec=spec,
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=project_key),
        "automation_job_proposed",
        {"job_id": row["job_id"], "status": row["status"], "content_included": False},
        trace=True,
    )
    return {"data": _AUTOMATION.safe_job(row)}


@app.post("/v1/admin/automation/jobs/{job_id}/{action}")
async def admin_automation_job_action_ep(job_id: str, action: str, body: AutomationDecisionIn, request: Request):
    if action not in {"approve", "enable", "disable", "rollback", "run"}:
        return JSONResponse({"detail": "unsupported_action"}, status_code=404)
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request)
        project_key = _request_project_key(request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    current = _AUTOMATION.get_job(tenant.tenant_id, job_id)
    if not current:
        return JSONResponse({"detail": "job_not_found"}, status_code=404)
    if current.get("project") != project_key:
        return JSONResponse({"detail": "job_not_found"}, status_code=404)
    controls, operation, op_error = _p06_prepare_operation(
        request=request,
        body=body,
        ident=ident,
        tenant=tenant,
        resource=current,
        resource_type="automation_job",
        resource_id=job_id,
        action_code=_P06_AUTOMATION_JOB_ACTIONS[action],
        side_effect_class="internal_agent_run" if action == "run" else "control_state",
    )
    if op_error is not None:
        return op_error
    assert controls is not None and operation is not None
    if action == "run":
        try:
            run = await _scheduler().run_job(tenant.tenant_id, job_id, trigger_type="manual")
        except ValueError as exc:
            _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
            return JSONResponse({"detail": str(exc)}, status_code=409)
        completed_op = _AUTOMATION.complete_operation(
            operation["operation_id"],
            status="succeeded",
            public_result={"run_id": run["run_id"], "status": run["status"]},
            effect_id=f"automation.run:{run['run_id']}",
            remote_effect_id=run["run_id"],
            compensation_status="manual",
        )
        await _append_http_audit(
            _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=run["project"]),
            "automation_job_run",
            {"job_id": job_id, "run_id": run["run_id"], "status": run["status"], "operation_id": operation["operation_id"], "content_included": False},
            trace=True,
        )
        return {"data": run, "operation": public_operation(completed_op)}
    try:
        row = _AUTOMATION.transition_job(
            tenant.tenant_id,
            job_id,
            action=action,
            actor=ident.user_id,
            reason=body.reason,
            expected_version=controls.expected_version,
        )
    except ValueError as exc:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
        return JSONResponse({"detail": str(exc)}, status_code=409)
    if not row:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": "job_not_found"}, error="job_not_found")
        return JSONResponse({"detail": "job_not_found"}, status_code=404)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"job_id": job_id, "status": row["status"], "new_version": row.get("version")},
        effect_id=f"automation.job:{job_id}:v{row.get('version')}",
        remote_effect_id="",
        compensation_status="manual" if action == "rollback" else "not_applicable",
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=row["project"]),
        f"automation_job_{action}",
        {"job_id": job_id, "status": row["status"], "operation_id": operation["operation_id"], "content_included": False},
        trace=True,
    )
    return {"data": _AUTOMATION.safe_job(row), "operation": public_operation(completed_op)}


@app.post("/v1/admin/automation/fire-due")
async def admin_automation_fire_due_ep(request: Request, body: AutomationDecisionIn, limit: int = 20):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request)
        project_key = _request_project_key(request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    pseudo = {"project": project_key, "version": 1, "status": "ready", "enabled": True}
    controls, operation, op_error = _p06_prepare_operation(
        request=request,
        body=body,
        ident=ident,
        tenant=tenant,
        resource=pseudo,
        resource_type="automation_scheduler",
        resource_id=f"fire_due:{project_key}",
        action_code="automation.scheduler.fire_due",
        side_effect_class="internal_agent_run_batch",
    )
    if op_error is not None:
        return op_error
    runs = await _scheduler().fire_due(tenant_id=tenant.tenant_id, limit=limit)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"run_count": len(runs)},
        effect_id=f"automation.fire_due:{operation['operation_id']}",
        compensation_status="manual",
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=project_key),
        "automation_fire_due",
        {"run_count": len(runs), "operation_id": operation["operation_id"], "content_included": False},
        trace=True,
    )
    return {"data": runs, "summary": {"total": len(runs), "content_included": False}, "operation": public_operation(completed_op)}


# ---------------------------------------------------------------------------
# 用户级定时任务（/v1/tasks*）：Agent 全屏页的自助任务，owner 隔离，免管理员审批。
# 护栏（全部服务端强制，不信任客户端）：allowlist 锁定本人租户+本任务项目；run_as_owner
# 以属主真实权限执行；数量/提示词长度/超时/抖动夹紧；schedule 仅 once/interval/cron。
# 管理员在控制台（/v1/admin/automation/*）可见全部任务并可 disable / kill-switch。
# ---------------------------------------------------------------------------

_USER_TASK_SCHEDULE_KINDS = {"once", "interval", "cron"}
_USER_TASK_PROMPT_MAX = 4000


def _user_tasks_cfg() -> dict:
    return dict((_EFFECTIVE_CFG.get("automation") or {}).get("user_tasks") or {})


def _user_tasks_denied() -> JSONResponse | None:
    if not bool(_user_tasks_cfg().get("enabled", True)):
        return JSONResponse({"detail": "user_tasks_disabled"}, status_code=403)
    return None


def _user_task_spec(
    *,
    name: str,
    prompt_template: str,
    schedule: dict,
    delivery: dict,
    jitter_seconds: int,
    timeout_seconds: int,
    tenant_id: str,
    project: str,
    profile_key: str | None,
    ident: Identity,
    require_future_once: bool = False,
) -> dict:
    prompt = str(prompt_template or "").strip()
    if not prompt:
        raise ValueError("prompt_template_required")
    if len(prompt) > _USER_TASK_PROMPT_MAX:
        raise ValueError(f"prompt_template_too_long_max_{_USER_TASK_PROMPT_MAX}")
    schedule = dict(schedule or {})
    if str(schedule.get("kind") or "") not in _USER_TASK_SCHEDULE_KINDS:
        raise ValueError("schedule_kind_must_be_once_interval_or_cron")
    delivery = dict(delivery or {})
    delivery.setdefault("conversation", True)
    delivery["conversation"] = bool(delivery.get("conversation"))
    spec = {
        "target": "agent_turn",
        "user_task": True,
        "run_as_owner": True,
        "prompt_template": prompt,
        "variables": {},
        "schedule": schedule,
        "allowlist": {
            "tenant_ids": [tenant_id],
            "projects": [project],
            "profile_keys": [profile_key or "*"],
        },
        "budget": {},
        "jitter_seconds": jitter_seconds,
        "timeout_seconds": timeout_seconds,
        "delivery": delivery,
        "payload_untrusted": False,
        # 属主权限快照：real 模式且未配服务 token 时的执行身份兜底（创建/更新时刷新；
        # snapshot_at 供 _owner_identity 做时效校验，超龄快照拒绝执行）
        "owner_identity_snapshot": {
            "roles": list(ident.roles or []),
            "permissions": list(ident.permissions or []),
            "attrs": dict(ident.attrs or {}),
            "snapshot_at": datetime.now().isoformat(timespec="seconds"),
        },
    }
    out = validate_agent_turn_spec(spec, tenant_id=tenant_id, project=project, profile_key=profile_key)
    # 用户显式设置/修改 once 排程时，过期时间直接报错（否则任务创建即死，静默不跑）
    if require_future_once and str(schedule.get("kind")) == "once" and out.get("next_run_at") is None:
        raise ValueError("once_run_at_past")
    return out


def _user_task_view(job: dict, last_run: dict | None = None) -> dict:
    spec = dict(job.get("spec") or {})
    delivery = dict(spec.get("delivery") or {})
    result = dict((last_run or {}).get("result") or {})
    return {
        "job_id": job["job_id"],
        "name": job.get("name"),
        "project": job.get("project"),
        "profile_key": job.get("profile_key"),
        "enabled": bool(job.get("enabled")),
        "status": job.get("status"),
        "next_run_at": job.get("next_run_at"),
        "consecutive_failures": int(job.get("consecutive_failures") or 0),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "prompt_template": spec.get("prompt_template"),
        "schedule": dict(spec.get("schedule") or {}),
        "delivery": delivery,
        "jitter_seconds": int(spec.get("jitter_seconds") or 0),
        "timeout_seconds": int(spec.get("timeout_seconds") or 60),
        "conversation_id": f"task:{job['job_id']}" if delivery.get("conversation") else None,
        "last_run": (
            {
                "run_id": last_run.get("run_id"),
                "status": last_run.get("status"),
                "trigger_type": last_run.get("trigger_type"),
                "started_at": last_run.get("started_at"),
                "finished_at": last_run.get("finished_at"),
                "error": last_run.get("error") or "",
                "final_preview": result.get("final_preview") or "",
                "im_delivery": result.get("im_delivery"),
            }
            if last_run
            else None
        ),
    }


def _owned_user_task(tenant_id: str, job_id: str, ident: Identity) -> dict | None:
    job = _AUTOMATION.get_job(tenant_id, job_id)
    if not job:
        return None
    if not (job.get("spec") or {}).get("user_task"):
        return None
    if str(job.get("owner_user_id") or "") != str(ident.user_id):
        return None
    return job


def _list_user_tasks(tenant_id: str, project: str, ident: Identity) -> list[dict]:
    rows = _AUTOMATION.list_jobs(tenant_id, project=project, limit=200)
    return [
        row
        for row in rows
        if (row.get("spec") or {}).get("user_task") and str(row.get("owner_user_id") or "") == str(ident.user_id)
    ]


async def _user_task_enable(tenant_id: str, job_id: str, actor: str) -> dict | None:
    """用户任务免审批：proposed → approved → enabled（actor 记为 auto:{user}，审计可溯）。"""
    job = await asyncio.to_thread(
        _AUTOMATION.transition_job, tenant_id, job_id, action="approve", actor=f"auto:{actor}", reason="user_task_auto_approve"
    )
    if job:
        job = await asyncio.to_thread(
            _AUTOMATION.transition_job, tenant_id, job_id, action="enable", actor=f"auto:{actor}", reason="user_task_auto_enable"
        )
    return job


@app.get("/v1/tasks")
async def user_tasks_list_ep(request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key = _project_key(request)
    jobs = await asyncio.to_thread(_list_user_tasks, tenant.tenant_id, project_key, ident)
    out = []
    for job in jobs:
        runs = await asyncio.to_thread(_AUTOMATION.list_runs, tenant.tenant_id, job_id=job["job_id"], limit=1)
        out.append(_user_task_view(job, runs[0] if runs else None))
    return {"data": out}


@app.post("/v1/tasks")
async def user_tasks_create_ep(body: UserTaskIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    project_key = _project_key(request, body.profile_key)
    if _PROJECTS.get(project_key) is None:
        return JSONResponse({"detail": "unknown_project"}, status_code=400)
    name = str(body.name or "").strip()[:60]
    if not name:
        return JSONResponse({"detail": "name_required"}, status_code=400)
    mine = await asyncio.to_thread(_list_user_tasks, tenant.tenant_id, project_key, ident)
    max_per_user = int(_user_tasks_cfg().get("max_per_user") or 10)
    if len(mine) >= max_per_user:
        return JSONResponse({"detail": f"task_limit_reached_max_{max_per_user}"}, status_code=409)
    # (tenant, project, name) 全局唯一且 propose 会复用同名行——防跨属主劫持，重名一律 409
    existing = await asyncio.to_thread(_AUTOMATION.list_jobs, tenant.tenant_id, project=project_key, limit=200)
    if any(str(row.get("name") or "") == name for row in existing):
        return JSONResponse({"detail": "task_name_exists"}, status_code=409)
    try:
        spec = _user_task_spec(
            name=name,
            prompt_template=body.prompt_template,
            schedule=body.schedule,
            delivery=body.delivery,
            jitter_seconds=body.jitter_seconds,
            timeout_seconds=body.timeout_seconds,
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=body.profile_key,
            ident=ident,
            require_future_once=True,
        )
        job = await asyncio.to_thread(
            _AUTOMATION.propose_job,
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=body.profile_key,
            owner_user_id=ident.user_id,
            name=name,
            spec=spec,
        )
    except ValueError as exc:
        # 同名行属他人（store 事务内兜底，防 TOCTOU 劫持）/ 正在运行 → 409，其余校验错 → 400
        status = 409 if str(exc) in {"job_name_exists", "job_running"} else 400
        return JSONResponse({"detail": str(exc)}, status_code=status)
    if body.enabled:
        job = await _user_task_enable(tenant.tenant_id, job["job_id"], ident.user_id) or job
    else:
        job = await asyncio.to_thread(
            _AUTOMATION.transition_job, tenant.tenant_id, job["job_id"], action="approve", actor=f"auto:{ident.user_id}", reason="user_task_auto_approve"
        ) or job
    return {"data": _user_task_view(job)}


@app.patch("/v1/tasks/{job_id}")
async def user_tasks_patch_ep(job_id: str, body: UserTaskPatchIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    job = await asyncio.to_thread(_owned_user_task, tenant.tenant_id, job_id, ident)
    if not job:
        return JSONResponse({"detail": "task_not_found"}, status_code=404)
    spec = dict(job.get("spec") or {})
    content_fields = (body.name, body.prompt_template, body.schedule, body.delivery, body.jitter_seconds, body.timeout_seconds)
    content_changed = any(v is not None for v in content_fields)
    was_enabled = bool(job.get("enabled"))
    if content_changed:
        try:
            next_spec = _user_task_spec(
                name=str(body.name or job.get("name") or "").strip()[:60],
                prompt_template=body.prompt_template if body.prompt_template is not None else spec.get("prompt_template") or "",
                schedule=body.schedule if body.schedule is not None else dict(spec.get("schedule") or {}),
                delivery=body.delivery if body.delivery is not None else dict(spec.get("delivery") or {}),
                jitter_seconds=body.jitter_seconds if body.jitter_seconds is not None else int(spec.get("jitter_seconds") or 0),
                timeout_seconds=body.timeout_seconds if body.timeout_seconds is not None else int(spec.get("timeout_seconds") or 120),
                tenant_id=tenant.tenant_id,
                project=job["project"],
                profile_key=job.get("profile_key"),
                ident=ident,
                # 只有显式改 schedule 才强制 once 未来时间：仅改提示词时，已执行过的
                # once 任务保持 next_run_at=None（不复活重跑，也不报错）
                require_future_once=body.schedule is not None,
            )
            next_spec["job_id"] = job_id  # 按 job_id 复用行（允许改名，unique 冲突由 DB 拦）
            job = await asyncio.to_thread(
                _AUTOMATION.propose_job,
                tenant_id=tenant.tenant_id,
                project=job["project"],
                profile_key=job.get("profile_key"),
                owner_user_id=ident.user_id,
                name=str(body.name or job.get("name") or "").strip()[:60],
                spec=next_spec,
            )
        except ValueError as exc:
            status = 409 if str(exc) in {"job_name_exists", "job_running"} else 400
            return JSONResponse({"detail": str(exc)}, status_code=status)
        except sqlite3.IntegrityError:
            return JSONResponse({"detail": "task_name_exists"}, status_code=409)
        enable_after = body.enabled if body.enabled is not None else was_enabled
        if enable_after:
            job = await _user_task_enable(tenant.tenant_id, job_id, ident.user_id) or job
        else:
            job = await asyncio.to_thread(
                _AUTOMATION.transition_job, tenant.tenant_id, job_id, action="approve", actor=f"auto:{ident.user_id}", reason="user_task_auto_approve"
            ) or job
    elif body.enabled is not None:
        action = "enable" if body.enabled else "disable"
        try:
            job = await asyncio.to_thread(
                _AUTOMATION.transition_job, tenant.tenant_id, job_id, action=action, actor=ident.user_id, reason="user_toggle"
            ) or job
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
    return {"data": _user_task_view(job)}


@app.delete("/v1/tasks/{job_id}")
async def user_tasks_delete_ep(job_id: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    job = await asyncio.to_thread(_owned_user_task, tenant.tenant_id, job_id, ident)
    if not job:
        return JSONResponse({"detail": "task_not_found"}, status_code=404)
    try:
        await asyncio.to_thread(_AUTOMATION.delete_job, tenant.tenant_id, job_id)
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=409)
    return {"data": {"job_id": job_id, "deleted": True}}


@app.post("/v1/tasks/{job_id}/run")
async def user_tasks_run_ep(job_id: str, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    job = await asyncio.to_thread(_owned_user_task, tenant.tenant_id, job_id, ident)
    if not job:
        return JSONResponse({"detail": "task_not_found"}, status_code=404)
    try:
        run = await _scheduler().run_job(tenant.tenant_id, job_id, trigger_type="manual")
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=409)
    return {"data": run}


@app.get("/v1/tasks/{job_id}/runs")
async def user_tasks_runs_ep(job_id: str, request: Request, limit: int = 20):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    denied = _user_tasks_denied()
    if denied:
        return denied
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    job = await asyncio.to_thread(_owned_user_task, tenant.tenant_id, job_id, ident)
    if not job:
        return JSONResponse({"detail": "task_not_found"}, status_code=404)
    runs = await asyncio.to_thread(_AUTOMATION.list_runs, tenant.tenant_id, job_id=job_id, limit=min(max(1, limit), 100))
    out = []
    for run in runs:
        result = dict(run.get("result") or {})
        out.append(
            {
                "run_id": run.get("run_id"),
                "status": run.get("status"),
                "trigger_type": run.get("trigger_type"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "error": run.get("error") or "",
                "final_preview": result.get("final_preview") or "",
                "im_delivery": result.get("im_delivery"),
            }
        )
    return {"data": out}


@app.post("/v1/admin/automation/kill-switch")
async def admin_automation_kill_switch_ep(body: AutomationKillSwitchIn, request: Request):
    ident = await _identity(request)
    allowed, gate_reason = global_kill_switch_gate(ident, body)
    # This action is global while the current deployment lacks a signed P02/P08
    # production exposure and cross-tenant notification/recovery contract.
    # Even a syntactically complete R4 request remains closed outside a
    # separately approved staging drill.
    return JSONResponse(
        {
            "detail": "unsupported_global_kill_switch",
            "disposition": "fail_closed",
            "requirement": "S0-KILL-01",
            "risk_class": "R4",
            "blast_radius": "all_tenants",
            "gate_reason": "staging_global_action_not_approved" if allowed else gate_reason,
        },
        status_code=501,
    )


@app.get("/v1/admin/automation/webhooks")
async def admin_automation_webhooks_ep(request: Request, project: str | None = None, status: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    rows = _AUTOMATION.list_webhooks(tenant.tenant_id, project=project_key, status=status)
    return {"data": [_AUTOMATION.safe_webhook(row) for row in rows], "summary": _automation_summary([], rows, [])}


@app.post("/v1/admin/automation/webhooks/propose")
async def admin_automation_webhook_propose_ep(body: AutomationWebhookIn, request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    effective_profile = body.profile_key or profile_key
    try:
        require_project_selector(request, explicit_project=project, explicit_profile=effective_profile)
    except ValueError as exc:
        return _p06_scope_error(exc)
    project_key = _request_project_key(
        request,
        explicit_project=project,
        explicit_profile=effective_profile,
    )
    try:
        spec = _automation_webhook_spec(body, tenant_id=tenant.tenant_id, project=project_key, profile_key=effective_profile)
        row = _AUTOMATION.propose_webhook(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
            owner_user_id=ident.user_id,
            name=body.name,
            spec=spec,
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=project_key),
        "automation_webhook_proposed",
        {"mapping_id": row["mapping_id"], "job_id": body.job_id, "content_included": False},
        trace=True,
    )
    return {"data": _AUTOMATION.safe_webhook(row)}


@app.post("/v1/admin/automation/webhooks/{mapping_id}/{action}")
async def admin_automation_webhook_action_ep(mapping_id: str, action: str, body: AutomationDecisionIn, request: Request):
    if action not in {"approve", "enable", "disable"}:
        return JSONResponse({"detail": "unsupported_action"}, status_code=404)
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request)
        project_key = _request_project_key(request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    current = _AUTOMATION.get_webhook(mapping_id)
    if not current or current.get("tenant_id") != tenant.tenant_id:
        return JSONResponse({"detail": "webhook_not_found"}, status_code=404)
    if current.get("project") != project_key:
        return JSONResponse({"detail": "webhook_not_found"}, status_code=404)
    controls, operation, op_error = _p06_prepare_operation(
        request=request,
        body=body,
        ident=ident,
        tenant=tenant,
        resource=current,
        resource_type="automation_webhook",
        resource_id=mapping_id,
        action_code=_P06_AUTOMATION_WEBHOOK_ACTIONS[action],
        side_effect_class="inbound_path_state",
    )
    if op_error is not None:
        return op_error
    assert controls is not None and operation is not None
    try:
        row = _AUTOMATION.transition_webhook(
            tenant.tenant_id,
            mapping_id,
            action=action,
            actor=ident.user_id,
            reason=body.reason,
            expected_version=controls.expected_version,
        )
    except ValueError as exc:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
        return JSONResponse({"detail": str(exc)}, status_code=409)
    if not row:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": "webhook_not_found"}, error="webhook_not_found")
        return JSONResponse({"detail": "webhook_not_found"}, status_code=404)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"mapping_id": mapping_id, "status": row["status"], "new_version": row.get("version")},
        effect_id=f"automation.webhook:{mapping_id}:v{row.get('version')}",
        compensation_status="manual" if action == "disable" else "not_applicable",
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:automation", project=row["project"]),
        f"automation_webhook_{action}",
        {"mapping_id": mapping_id, "status": row["status"], "operation_id": operation["operation_id"], "content_included": False},
        trace=True,
    )
    return {"data": _AUTOMATION.safe_webhook(row), "operation": public_operation(completed_op)}


@app.get("/v1/admin/im/status")
async def admin_im_status_ep(request: Request, project: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    status = _IM.safe_status(tenant_id=tenant.tenant_id, project=project_key)
    policy = _automation_policy() | _AUTOMATION.policy()
    status["global_kill_switch"] = bool(policy.get("global_kill_switch"))
    status["im_enabled"] = bool(policy.get("im_enabled", False))
    return {"data": status, "summary": _im_summary(status)}


@app.post("/v1/admin/im/channels/propose")
async def admin_im_channel_propose_ep(body: ImChannelIn, request: Request, project: str | None = None, profile_key: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    effective_profile = body.profile_key or profile_key
    try:
        require_project_selector(request, explicit_project=project, explicit_profile=effective_profile)
    except ValueError as exc:
        return _p06_scope_error(exc)
    project_key = _request_project_key(
        request,
        explicit_project=project,
        explicit_profile=effective_profile,
    )
    try:
        spec = _im_channel_spec(body, tenant_id=tenant.tenant_id, project=project_key, profile_key=effective_profile)
        row = _IM.propose_channel(
            tenant_id=tenant.tenant_id,
            project=project_key,
            profile_key=effective_profile,
            owner_user_id=ident.user_id,
            name=body.name,
            platform=spec["platform"],
            connection_mode=spec["connection_mode"],
            spec=spec,
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:im", project=project_key),
        "im_channel_proposed",
        {"channel_id": row["channel_id"], "status": row["status"], "content_included": False},
        trace=True,
    )
    return {"data": _IM.safe_channel(row)}


@app.post("/v1/admin/im/channels/{channel_id}/{action}")
async def admin_im_channel_action_ep(channel_id: str, action: str, body: ImDecisionIn, request: Request):
    if action not in {"approve", "enable", "disable", "rollback"}:
        return JSONResponse({"detail": "unsupported_action"}, status_code=404)
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request)
        project_key = _request_project_key(request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    current = _IM.get_channel(tenant.tenant_id, channel_id)
    if not current:
        return JSONResponse({"detail": "im_channel_not_found"}, status_code=404)
    if current.get("project") != project_key:
        return JSONResponse({"detail": "im_channel_not_found"}, status_code=404)
    controls, operation, op_error = _p06_prepare_operation(
        request=request,
        body=body,
        ident=ident,
        tenant=tenant,
        resource=current,
        resource_type="im_channel",
        resource_id=channel_id,
        action_code=_P06_IM_CHANNEL_ACTIONS[action],
        side_effect_class="inbound_outbound_path_state" if action == "enable" else "control_state",
    )
    if op_error is not None:
        return op_error
    assert controls is not None and operation is not None
    if action == "enable":
        try:
            validate_channel_enable(current)
        except ValueError as exc:
            _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
            return JSONResponse({"detail": str(exc)}, status_code=409)
    try:
        row = _IM.transition_channel(
            tenant.tenant_id,
            channel_id,
            action=action,
            actor=ident.user_id,
            reason=body.reason,
            expected_version=controls.expected_version,
        )
    except ValueError as exc:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
        return JSONResponse({"detail": str(exc)}, status_code=409)
    if not row:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": "im_channel_not_found"}, error="im_channel_not_found")
        return JSONResponse({"detail": "im_channel_not_found"}, status_code=404)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"channel_id": channel_id, "status": row["status"], "new_version": row.get("version")},
        effect_id=f"im.channel:{channel_id}:v{row.get('version')}",
        compensation_status="manual" if action in {"disable", "rollback"} else "not_applicable",
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:im", project=row["project"]),
        f"im_channel_{action}",
        {"channel_id": channel_id, "status": row["status"], "operation_id": operation["operation_id"], "content_included": False},
        trace=True,
    )
    return {"data": _IM.safe_channel(row), "operation": public_operation(completed_op)}


@app.get("/v1/admin/im/bindings")
async def admin_im_bindings_ep(request: Request, project: str | None = None, channel_id: str | None = None, status: str | None = None):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    rows = _IM.list_bindings(tenant.tenant_id, project=project_key, channel_id=channel_id, status=status)
    return {"data": [_IM.safe_binding(row) for row in rows], "summary": {"bindings": len(rows), "content_included": False}}


@app.post("/v1/admin/im/bindings/propose")
async def admin_im_binding_propose_ep(body: ImBindingIn, request: Request):
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    channel = _IM.get_channel(tenant.tenant_id, body.channel_id)
    if not channel:
        return JSONResponse({"detail": "im_channel_not_found"}, status_code=404)
    try:
        platform_user_id_hash = _im_platform_user_hash(body)
        row = _IM.propose_binding(
            tenant_id=tenant.tenant_id,
            project=channel["project"],
            platform=channel["platform"],
            channel_id=channel["channel_id"],
            platform_user_id_hash=platform_user_id_hash,
            platform_user_display_hash=stable_hash(body.provider_display or ""),
            yudao_user_id=body.yudao_user_id,
            source=body.source or "admin_import",
            provider_display_redacted=redact_display(body.provider_display or ""),
            yudao_display_name=body.yudao_display_name,
            yudao_dept_id=body.yudao_dept_id,
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:im", project=channel["project"]),
        "im_binding_proposed",
        {"binding_id": row["binding_id"], "channel_id": channel["channel_id"], "content_included": False},
        trace=True,
    )
    return {"data": _IM.safe_binding(row)}


@app.post("/v1/admin/im/bindings/{binding_id}/{action}")
async def admin_im_binding_action_ep(binding_id: str, action: str, body: ImDecisionIn, request: Request):
    if action not in {"approve", "disable"}:
        return JSONResponse({"detail": "unsupported_action"}, status_code=404)
    ident = await _identity(request)
    denied = _admin_denied(ident)
    if denied:
        return denied
    assert ident is not None
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request)
        project_key = _request_project_key(request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    current_rows = _IM.list_bindings(tenant.tenant_id, project=project_key, limit=500)
    current = next((row for row in current_rows if row.get("binding_id") == binding_id), None)
    if not current:
        return JSONResponse({"detail": "im_binding_not_found"}, status_code=404)
    controls, operation, op_error = _p06_prepare_operation(
        request=request,
        body=body,
        ident=ident,
        tenant=tenant,
        resource=current,
        resource_type="im_binding",
        resource_id=binding_id,
        action_code=_P06_IM_BINDING_ACTIONS[action],
        side_effect_class="identity_binding_state",
    )
    if op_error is not None:
        return op_error
    assert controls is not None and operation is not None
    try:
        row = _IM.transition_binding(
            tenant.tenant_id,
            binding_id,
            action=action,
            actor=ident.user_id,
            reason=body.reason,
            expected_version=controls.expected_version,
        )
    except ValueError as exc:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
        return JSONResponse({"detail": str(exc)}, status_code=409)
    if not row:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": "im_binding_not_found"}, error="im_binding_not_found")
        return JSONResponse({"detail": "im_binding_not_found"}, status_code=404)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"binding_id": binding_id, "status": row["status"], "new_version": row.get("version")},
        effect_id=f"im.binding:{binding_id}:v{row.get('version')}",
        compensation_status="manual" if action == "disable" else "not_applicable",
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:admin:im", project=row["project"]),
        f"im_binding_{action}",
        {"binding_id": binding_id, "status": row["status"], "operation_id": operation["operation_id"], "content_included": False},
        trace=True,
    )
    return {"data": _IM.safe_binding(row), "operation": public_operation(completed_op)}


@app.post("/v1/im/bindings/claim")
async def im_binding_claim_ep(body: ImBindingClaimIn, request: Request):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
    except TenantPolicyError as e:
        return _tenant_error(e)
    if not body.claim_code.strip():
        return JSONResponse({"detail": "claim_code_required"}, status_code=400)
    channel = _IM.get_channel(tenant.tenant_id, body.channel_id)
    if not channel:
        return JSONResponse({"detail": "im_channel_not_found"}, status_code=404)
    platform_user_id_hash = stable_hash(body.platform_user_id)
    proof_id = stable_hash(f"{channel['channel_id']}:{platform_user_id_hash}:{ident.user_id}:{body.claim_code}")
    row = _IM.propose_binding(
        tenant_id=tenant.tenant_id,
        project=channel["project"],
        platform=channel["platform"],
        channel_id=channel["channel_id"],
        platform_user_id_hash=platform_user_id_hash,
        platform_user_display_hash=stable_hash(body.provider_display or ""),
        yudao_user_id=ident.user_id,
        source="yudao_verified_claim",
        binding_proof_id=proof_id,
        provider_display_redacted=redact_display(body.provider_display or ""),
        yudao_display_name=ident.user_id,
        yudao_dept_id=str((ident.attrs or {}).get("dept_id") or ""),
    )
    await _append_http_audit(
        _admin_ctx(request, ident, tenant, thread_id="http:im:binding-claim", project=channel["project"]),
        "im_binding_claimed",
        {"binding_id": row["binding_id"], "channel_id": channel["channel_id"], "content_included": False},
        trace=True,
    )
    return {"data": _IM.safe_binding(row)}


@app.get("/v1/im/bindings/me")
async def im_bindings_me_ep(request: Request, project: str | None = None):
    ident = await _identity(request)
    if ident is None:
        return JSONResponse({"detail": "未认证"}, status_code=401)
    try:
        tenant = _tenant_context(ident, request)
        require_project_selector(request, explicit_project=project)
        project_key = _request_project_key(request, explicit_project=project)
    except TenantPolicyError as e:
        return _tenant_error(e)
    except (ScopeResolutionError, ValueError) as e:
        return _p06_scope_error(ValueError(str(e)))
    rows = _IM.list_bindings(tenant.tenant_id, project=project_key, yudao_user_id=ident.user_id)
    return {"data": [_IM.safe_binding(row) for row in rows], "summary": {"bindings": len(rows), "content_included": False}}


@app.get("/v1/im/hooks/{channel_id}")
async def im_hook_get_ep(channel_id: str):
    return _im_ack(channel_id=channel_id, mode="webhook")


@app.post("/v1/im/hooks/{channel_id}")
async def im_hook_post_ep(channel_id: str, request: Request):
    body = await request.body()
    channel = _IM.get_channel(None, channel_id)
    if not channel:
        return _im_ack(dropped=True, reason="channel_unknown")

    def record_rejection(reason: str, *, ingress_status: str = "rejected"):
        try:
            _IM.record_event(
                channel_id=channel["channel_id"],
                tenant_id=channel["tenant_id"],
                platform=channel["platform"],
                ingress_status=ingress_status,
                dispatch_status="not_queued",
                reject_reason=reason,
            )
        except Exception:
            logger.exception("failed to record im rejection: %s", reason)

    policy = _automation_policy() | _AUTOMATION.policy()
    if policy.get("global_kill_switch"):
        record_rejection("global_kill_switch")
        return _im_ack(dropped=True, reason="global_kill_switch")
    if not policy.get("im_enabled", False):
        record_rejection("im_disabled")
        return _im_ack(dropped=True, reason="im_disabled")
    if not channel.get("enabled") or channel.get("status") != "enabled":
        record_rejection("channel_disabled")
        return _im_ack(dropped=True, reason="channel_disabled")
    if channel.get("connection_mode") != "webhook":
        record_rejection("webhook_not_enabled_for_channel")
        return _im_ack(dropped=True, reason="webhook_not_enabled_for_channel")
    if channel.get("platform") != "feishu":
        record_rejection("unsupported_im_platform")
        return _im_ack(dropped=True, reason="unsupported_im_platform")

    event_id = f"imev_{uuid.uuid4().hex[:18]}"
    try:
        verified = _FEISHU_IM_VERIFIER.verify(channel, headers=dict(request.headers), body=body, event_id=event_id)
    except ValueError as exc:
        record_rejection(str(exc))
        return _im_ack(dropped=True, reason=str(exc))

    if verified.kind == "challenge":
        return {"challenge": verified.challenge}
    assert verified.event is not None
    inbound = verified.event
    if verified.duplicate:
        _IM.record_event(
            event_id=event_id,
            channel_id=channel["channel_id"],
            tenant_id=channel["tenant_id"],
            platform=channel["platform"],
            platform_event_id=inbound.platform_event_id,
            platform_user_id_hash=inbound.platform_user_id_hash,
            chat_id_hash=inbound.chat_id_hash,
            chat_type=inbound.chat_type,
            message_type=inbound.message_type,
            ingress_status="duplicate",
            dispatch_status="not_queued",
            duplicate_of_event_id=verified.duplicate_of_event_id,
            content_sha256=inbound.content_sha256,
        )
        return _im_ack(duplicate=True, duplicate_of_event_id=verified.duplicate_of_event_id)

    limits = dict((channel.get("spec") or {}).get("limits") or {})
    if _IM.rate_limit_hit(
        scope="channel",
        bucket_key=channel["channel_id"],
        limit=int(limits.get("max_events_per_minute_per_channel") or 60),
    ):
        _IM.record_event(
            event_id=event_id,
            channel_id=channel["channel_id"],
            tenant_id=channel["tenant_id"],
            platform=channel["platform"],
            platform_event_id=inbound.platform_event_id,
            platform_user_id_hash=inbound.platform_user_id_hash,
            chat_id_hash=inbound.chat_id_hash,
            chat_type=inbound.chat_type,
            message_type=inbound.message_type,
            ingress_status="rejected",
            dispatch_status="not_queued",
            reject_reason="rate_limited_channel",
            content_sha256=inbound.content_sha256,
        )
        return _im_ack(dropped=True, reason="rate_limited_channel")
    if _IM.rate_limit_hit(
        scope="user",
        bucket_key=f"{channel['channel_id']}:{inbound.platform_user_id_hash}",
        limit=int(limits.get("max_events_per_minute_per_user") or 20),
    ):
        _IM.record_event(
            event_id=event_id,
            channel_id=channel["channel_id"],
            tenant_id=channel["tenant_id"],
            platform=channel["platform"],
            platform_event_id=inbound.platform_event_id,
            platform_user_id_hash=inbound.platform_user_id_hash,
            chat_id_hash=inbound.chat_id_hash,
            chat_type=inbound.chat_type,
            message_type=inbound.message_type,
            ingress_status="rejected",
            dispatch_status="not_queued",
            reject_reason="rate_limited_user",
            content_sha256=inbound.content_sha256,
        )
        return _im_ack(dropped=True, reason="rate_limited_user")
    if _IM.queue_depth(channel["channel_id"]) >= int(limits.get("dispatch_queue_max_depth") or 100):
        _IM.record_event(
            event_id=event_id,
            channel_id=channel["channel_id"],
            tenant_id=channel["tenant_id"],
            platform=channel["platform"],
            platform_event_id=inbound.platform_event_id,
            platform_user_id_hash=inbound.platform_user_id_hash,
            chat_id_hash=inbound.chat_id_hash,
            chat_type=inbound.chat_type,
            message_type=inbound.message_type,
            ingress_status="rejected",
            dispatch_status="not_queued",
            reject_reason="queue_full",
            content_sha256=inbound.content_sha256,
        )
        return _im_ack(dropped=True, reason="queue_full")

    request_hash = hashlib.sha256(body or b"").hexdigest()
    try:
        operation, replay = _AUTOMATION.begin_operation(
            tenant_id=channel["tenant_id"],
            project=channel["project"],
            resource_type="im_channel",
            resource_id=channel["channel_id"],
            action_code="im.webhook.inbound",
            actor_user_id=f"provider:{channel['platform']}",
            idempotency_key=inbound.replay_key or inbound.platform_event_id,
            request_hash=request_hash,
            expected_version=int(channel.get("version") or 0) or None,
            reason="provider_delivery",
            ticket=inbound.platform_event_id,
            side_effect_class="inbound_im_event",
        )
    except ValueError as exc:
        reason = "im_operation_conflict" if str(exc) == "idempotency_key_conflict" else str(exc)
        record_rejection(reason)
        return _im_ack(dropped=True, reason=reason)
    if replay:
        return _im_ack(operation=public_operation(operation), idempotent_replay=True)

    try:
        _IM.record_event(
            event_id=event_id,
            channel_id=channel["channel_id"],
            tenant_id=channel["tenant_id"],
            platform=channel["platform"],
            platform_event_id=inbound.platform_event_id,
            platform_user_id_hash=inbound.platform_user_id_hash,
            chat_id_hash=inbound.chat_id_hash,
            chat_type=inbound.chat_type,
            message_type=inbound.message_type,
            ingress_status="accepted",
            dispatch_status="queued",
            content_sha256=inbound.content_sha256,
        )
        _IM.enqueue_event(event_id)
    except Exception as exc:
        completed = _AUTOMATION.complete_operation(
            operation["operation_id"],
            status="failed",
            public_result={"event_id": event_id, "status": "queue_failed"},
            error=f"{type(exc).__name__}: im_queue_failed",
        )
        logger.exception("failed to persist im inbound event: %s", event_id)
        return _im_ack(dropped=True, reason="im_queue_failed", operation=public_operation(completed or operation))
    completed = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"event_id": event_id, "status": "queued", "platform_event_id": inbound.platform_event_id},
        effect_id=f"im.event:{event_id}",
        remote_effect_id=inbound.platform_event_id,
        compensation_status="manual",
    )
    payloads = {
        event_id: {
            "message": inbound.message_text,
            "mentioned_bot": inbound.mentioned_bot,
            "slash_command": inbound.slash_command,
            "platform_event_id": inbound.platform_event_id,
            "_chat_id": inbound._raw_chat_id or _extract_chat_id_from_body(body),
        }
    }
    asyncio.create_task(_im_dispatcher().run_ready(tenant_id=channel["tenant_id"], channel_id=channel["channel_id"], payloads=payloads, limit=1))
    return _im_ack(event_id=event_id, queued=True, operation=public_operation(completed or operation))


@app.post("/v1/hooks/{mapping_id}")
async def automation_hook_ep(mapping_id: str, request: Request):
    body = await request.body()
    if len(body) > 256 * 1024:
        return JSONResponse({"detail": "payload_too_large"}, status_code=413)
    automation_policy = _automation_policy() | _AUTOMATION.policy()
    if automation_policy.get("global_kill_switch"):
        return JSONResponse({"detail": "automation_global_kill_switch"}, status_code=409)
    if not automation_policy.get("webhook_enabled", True):
        return JSONResponse({"detail": "automation_webhook_disabled"}, status_code=409)
    mapping = _AUTOMATION.get_webhook(mapping_id)
    if not mapping:
        return JSONResponse({"detail": "webhook_not_found"}, status_code=404)
    spec = mapping.get("spec") or {}
    if len(body) > int(spec.get("max_body_bytes") or 256 * 1024):
        return JSONResponse({"detail": "payload_too_large"}, status_code=413)
    try:
        verification = _WEBHOOK_VERIFIER.verify(mapping, headers=dict(request.headers), body=body)
    except ValueError as exc:
        logger.warning("automation webhook rejected mapping=%s reason=%s", mapping_id, str(exc))
        return JSONResponse({"detail": "webhook_rejected", "code": "WEBHOOK_AUTH_FAILED"}, status_code=401)
    if _AUTOMATION.rate_limit_hit(
        scope="automation_webhook",
        bucket_key=mapping_id,
        limit=int(spec.get("max_events_per_minute") or 60),
        window_seconds=60,
    ):
        return JSONResponse({"detail": "rate_limited"}, status_code=429)
    job = _AUTOMATION.get_job(mapping["tenant_id"], spec.get("job_id"))
    if not job or job.get("project") != mapping.get("project"):
        return JSONResponse({"detail": "webhook_job_not_found"}, status_code=404)
    request_hash = hashlib.sha256(body or b"").hexdigest()
    try:
        operation, replay = _AUTOMATION.begin_operation(
            tenant_id=mapping["tenant_id"],
            project=mapping["project"],
            resource_type="automation_webhook",
            resource_id=mapping_id,
            action_code="automation.webhook.inbound",
            actor_user_id=f"provider:{mapping_id}",
            idempotency_key=str(verification["delivery_id"]),
            request_hash=request_hash,
            expected_version=int(mapping.get("version") or 1),
            reason="provider_delivery",
            ticket=str(verification["delivery_id"]),
            side_effect_class="internal_agent_run",
        )
    except ValueError as exc:
        if str(exc) == "idempotency_in_progress":
            return JSONResponse({"detail": "delivery_in_progress"}, status_code=409)
        return JSONResponse({"detail": "delivery_conflict"}, status_code=409)
    if replay:
        return {"ok": True, "delivery_id": verification["delivery_id"], "operation": public_operation(operation), "idempotent_replay": True, "content_included": False}
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
    except json.JSONDecodeError:
        payload = {"raw_body_sha256": hashlib.sha256(body).hexdigest()}
    try:
        run = await _scheduler().run_job(mapping["tenant_id"], job["job_id"], trigger_type="webhook", untrusted_payload=payload)
    except ValueError as exc:
        _AUTOMATION.complete_operation(operation["operation_id"], status="failed", public_result={"error": str(exc)}, error=str(exc))
        return JSONResponse({"detail": str(exc)}, status_code=409)
    completed_op = _AUTOMATION.complete_operation(
        operation["operation_id"],
        status="succeeded",
        public_result={"run_id": run["run_id"], "status": run["status"], "delivery_id": verification["delivery_id"]},
        effect_id=f"automation.webhook:{mapping_id}:{verification['delivery_id']}",
        remote_effect_id=run["run_id"],
        compensation_status="manual",
    )
    owner = Identity(user_id=job.get("owner_user_id") or "automation", roles=["automation"], attrs={"tenant_id": mapping["tenant_id"]})
    tenant = tenant_context_from_identity(owner, CFG, auth_mode=_YUDAO_AUTH.mode)
    await _append_http_audit(
        _admin_ctx(request, owner, tenant, thread_id=f"http:hook:{mapping_id}", project=mapping["project"]),
        "automation_webhook_delivered",
        {
            "mapping_id": mapping_id,
            "job_id": job["job_id"],
            "run_id": run["run_id"],
            "delivery_id": verification["delivery_id"],
            "operation_id": operation["operation_id"],
            "payload_untrusted": True,
            "content_included": False,
        },
        trace=True,
    )
    return {
        "ok": True,
        "delivery_id": verification["delivery_id"],
        "run_id": run["run_id"],
        "status": run["status"],
        "operation": public_operation(completed_op),
        "payload_untrusted": True,
        "content_included": False,
    }


def _memory_summary(rows: list[dict]) -> dict:
    statuses: dict[str, int] = {}
    sensitivities: dict[str, int] = {}
    recalled = 0
    for row in rows:
        statuses[str(row.get("status") or "unknown")] = statuses.get(str(row.get("status") or "unknown"), 0) + 1
        sensitivities[str(row.get("sensitivity") or "internal")] = sensitivities.get(str(row.get("sensitivity") or "internal"), 0) + 1
        recalled += int(row.get("recall_count") or 0)
    return {
        "schema_version": "p1h-6.memory-summary.v1",
        "total": len(rows),
        "statuses": statuses,
        "sensitivities": sensitivities,
        "recall_count": recalled,
        "content_included": True,
    }


def _default_memory_policy() -> dict:
    return {
        "schema_version": "p1h-6.memory-policy.v1",
        "automatic_memory_committed_without_approval": False,
        "auto_candidate_enabled": True,
        "max_auto_candidates_per_run": 1,
        "write_requires_review_for_sensitivity": ["sensitive", "restricted"],
        "write_requires_review_for_threat_findings": True,
        "injection_statuses": ["approved"],
        "memory_block": {"max_chars": 1600, "untrusted_marker": True},
        "threat_scan": {"enabled": True, "block_prompt_injection": True, "redact_secret_shapes": True},
        "embedding_version": "legacy",
        "profile_scope_required": True,
        "tenant_user_project_scoped": True,
        "environment_binding": {
            "stage": "stage0_adapter",
            "supported": False,
            "environment_id_required_for_writes": False,
            "empty_environment_id_grants_shared_write": False,
            "p13_migration_required": True,
        },
        "reveal_export": {
            "content_default": "metadata_only",
            "supported": False,
            "reason": "B02_DATA_CLASSIFICATION_NOT_SIGNED",
            "required_capability": "R1",
            "ttl_required": True,
            "read_audit_required": True,
        },
        "soft_delete_default": True,
        "ttl_expiry_events": True,
        "recall_stats": True,
        "retrieval": {
            "vector": True,
            "bm25": True,
            "fts": True,
            "rrf": True,
            "rerank_ready": True,
            "min_score": 0.0,
            "pgvector_ready": False,
        },
    }


def _memory_policy() -> dict:
    configured = copy.deepcopy((_EFFECTIVE_CFG.get("memory") or {}).get("policy") or {})
    policy = _default_memory_policy()
    if isinstance(configured, dict):
        for key, value in configured.items():
            if isinstance(value, dict) and isinstance(policy.get(key), dict):
                policy[key].update(value)
            else:
                policy[key] = value
    policy["schema_version"] = "p1h-6.memory-policy.v1"
    policy["source"] = (
        "versioned_config_db"
        if (_CONFIG_RUNTIME_STATE.get("domains") or {}).get(DOMAIN_MEMORY_POLICY, {}).get("active")
        else "bootstrap_config"
    )
    return policy


_P08_STAGE0_ACTION_FLAGS = {
    "backup.run": ("p08_backup_run_enabled", "backup_run_enabled"),
    "retention.checkpoint.create": ("p08_retention_checkpoint_enabled", "retention_checkpoint_enabled"),
    "runtime.drain": ("p08_runtime_drain_enabled", "runtime_drain_enabled"),
    "config.runtime.reload": ("p08_config_runtime_reload_enabled", "config_runtime_reload_enabled"),
    "config.migration.propose": ("p08_config_migration_enabled", "config_migration_enabled"),
    "config.migration.approve": ("p08_config_migration_enabled", "config_migration_enabled"),
    "config.migration.apply": ("p08_config_migration_enabled", "config_migration_enabled"),
    "config.migration.rollback": ("p08_config_migration_enabled", "config_migration_enabled"),
    "mcp.runtime.refresh": ("p08_mcp_runtime_mutation_enabled", "mcp_runtime_mutation_enabled"),
    "mcp.runtime.kill_switch": ("p08_mcp_runtime_kill_switch_enabled", "mcp_runtime_kill_switch_enabled"),
}


def _p08_gate_flag_enabled(action_code: str) -> bool:
    """Default-closed Stage 0 remaining-action switch.

    P08 does not authorize these actions by code presence. A later signed
    per-action Gate may enable a single action through either
    control_plane.stage0_actions or cpv2.p08, but the default remains closed.
    """
    flag_names = _P08_STAGE0_ACTION_FLAGS.get(action_code, ())
    configured = []
    for container in (
        ((CFG.get("control_plane") or {}).get("stage0_actions") or {}),
        ((CFG.get("cpv2") or {}).get("p08") or {}),
    ):
        if not isinstance(container, dict):
            continue
        configured.extend(bool(container.get(flag)) for flag in flag_names)
    return any(configured)


def _p08_stage0_action_closed(action_code: str, risk_class: str, requirement: str) -> JSONResponse | None:
    if _p08_gate_flag_enabled(action_code):
        return None
    return JSONResponse(
        {
            "detail": "unsupported_stage0_action",
            "disposition": "fail_closed",
            "action_code": action_code,
            "risk_class": risk_class,
            "requirement": requirement,
            "gate": "P08_PER_ACTION_GATE",
            "reason": "owner_signature_and_per_action_controls_required",
            "required_controls": [
                "scope_assertion",
                "capability",
                "reason_ticket",
                "version_or_if_match",
                "idempotency",
                "operation_audit_intent",
                "effect_journal",
                "rollback_or_manual_disposition",
                "negative_tests",
            ],
            "content_included": False,
            "path_included": False,
        },
        status_code=501,
    )


_P08_PATH_KEYS = {
    "path",
    "source",
    "dest",
    "target",
    "backup_dir",
    "previous_copy",
    "report_path",
    "tmp",
    "tmp_path",
}


def _p08_redact_physical_paths(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if str(key) in _P08_PATH_KEYS:
                out[f"{key}_present"] = bool(item)
                out[f"{key}_included"] = False
            else:
                out[key] = _p08_redact_physical_paths(item)
        out.setdefault("path_included", False)
        return out
    if isinstance(value, list):
        return [_p08_redact_physical_paths(item) for item in value]
    return value


def _p08_public_backup_status(status: dict) -> dict:
    public = _p08_redact_physical_paths(status or {})
    public["content_included"] = False
    public["path_included"] = False
    public["restore_supported"] = False
    public["run_supported"] = _p08_gate_flag_enabled("backup.run")
    public["requirement"] = "S0-P08-BACKUP-01"
    return public


def _explicit_project_query(request: Request) -> str | None:
    return request.query_params.get("project") if "project" in request.query_params else None


def _scoped_query_response(request: Request, ident: Identity, build):
    project = _explicit_project_query(request)
    if project is None:
        return build(None)
    try:
        scope = _control_plane_read_scope(request, ident, project=project, profile_applicable=False)
    except TenantPolicyError as e:
        return _tenant_error(e)
    return build(str(scope["project"]))


def _known_project_keys() -> set[str]:
    return {project.key for project in _PROJECTS.all()}


def _prefix_before_path_separator(value: str) -> str:
    head = (value or "").strip()
    for sep in (".", "["):
        if sep in head:
            head = head.split(sep, 1)[0]
    return head


def _secret_status_row_project(row: dict[str, Any], project_keys: set[str]) -> str | None:
    key_path = str(row.get("key_path") or "")
    head = _prefix_before_path_separator(key_path)
    if head in project_keys:
        return head
    ref_name = str(row.get("ref") or "")
    if ref_name.startswith("env://"):
        ref_name = ref_name.removeprefix("env://")
    ref_name_upper = ref_name.upper()
    for project_key in project_keys:
        if ref_name_upper.startswith(f"{project_key.upper()}_"):
            return project_key
    return None


def _secret_status_rows_for_project(rows: list[dict[str, Any]], project: str | None) -> list[dict[str, Any]]:
    project_key = (project or "").strip()
    if not project_key:
        return rows
    project_keys = _known_project_keys()
    filtered = []
    for row in rows:
        row_project = _secret_status_row_project(row, project_keys)
        if row_project is None or row_project == project_key:
            filtered.append(row)
    return filtered


def _proposal_candidate_projects(row: dict[str, Any]) -> set[str]:
    projects: set[str] = set()

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            projects.add(value.strip())

    add(row.get("project"))
    manifest = row.get("manifest") if isinstance(row.get("manifest"), dict) else {}
    add(manifest.get("project"))
    metadata = manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {}
    vango_meta = metadata.get("vango") if isinstance(metadata.get("vango"), dict) else {}
    add(vango_meta.get("project"))
    install_options = row.get("install_options") if isinstance(row.get("install_options"), dict) else {}
    add(install_options.get("project"))
    scan = row.get("scan") if isinstance(row.get("scan"), dict) else {}
    scan_manifest = scan.get("manifest") if isinstance(scan.get("manifest"), dict) else {}
    add(scan_manifest.get("project"))
    scan_metadata = scan_manifest.get("metadata") if isinstance(scan_manifest.get("metadata"), dict) else {}
    scan_vango_meta = scan_metadata.get("vango") if isinstance(scan_metadata.get("vango"), dict) else {}
    add(scan_vango_meta.get("project"))
    scan_install_options = scan.get("install_options") if isinstance(scan.get("install_options"), dict) else {}
    add(scan_install_options.get("project"))
    for container in (install_options, scan_install_options):
        codes = container.get("permission_codes") if isinstance(container, dict) else None
        if isinstance(codes, list):
            for code in codes:
                parts = str(code).split(":")
                if len(parts) >= 2 and parts[0] == "agent":
                    add(parts[1])
    return projects & _known_project_keys()


def _skill_proposals_for_project(rows: list[dict[str, Any]], project: str | None) -> list[dict[str, Any]]:
    project_key = (project or "").strip()
    if not project_key:
        return rows
    return [row for row in rows if project_key in _proposal_candidate_projects(row)]


def _skill_proposal_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {
        "total": len(rows),
        "pending": 0,
        "approved": 0,
        "rejected": 0,
        "installed": 0,
        "quarantined": 0,
        "rolled_back": 0,
    }
    for row in rows:
        status = str(row.get("status") or row.get("state") or "unknown")
        summary[status] = summary.get(status, 0) + 1
    return summary


def _skill_proposals_response(scoped_project: str | None) -> dict:
    rows = _SKILL_SUPPLY_CHAIN.list()
    filtered = _skill_proposals_for_project(rows, scoped_project)
    summary = _skill_proposal_summary(filtered) if scoped_project else _SKILL_SUPPLY_CHAIN.status()
    return {"data": filtered, "summary": summary}
