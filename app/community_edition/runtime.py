"""Community Source Edition runtime policy.

The official community build is restricted to learning, development, testing,
demo and technical evaluation.  It has no production entitlement path: asking
for a production deployment makes startup fail closed instead of looking for a
file or a remote service that could unlock enterprise features.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from vango_harness.context import RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.middleware.base import Middleware
from vango_harness.tools.base import ToolMetadata, has_explicit_tool_metadata


logger = logging.getLogger(__name__)

_WORKSPACE_RESOURCE_PATH_RE = re.compile(r"^/v1/workspaces/[^/:]+$")
_WORKSPACE_AGENTS_PATH_RE = re.compile(r"^/v1/workspaces/[^/:]+/agents$")
_WORKSPACE_AGENT_TOGGLE_PATH_RE = re.compile(
    r"^/v1/workspaces/[^/:]+/agents/(?:crm|erp|mall):(?:enable|disable)$"
)

_NON_PRODUCTION_PURPOSES = frozenset({"development", "test", "demo"})
_OFFICIAL_SAMPLE_PROFILE_KEYS = ("crm", "erp", "mall")
_DEFAULT_ENABLED_PROFILE_KEYS = _OFFICIAL_SAMPLE_PROFILE_KEYS
_COMMUNITY_FEATURES = frozenset(
    {
        "agent.run.interactive",
        "agent.profile.toggle_official",
        "catalog.read",
        "file.local.manage",
        "local.state.read",
        "local.state.write",
        "skill.prompt.activate",
        "status.read",
        "tool.execute.read",
        "workspace.create",
        "workspace.read",
        "workspace.update_current",
    }
)
_DENIED_FEATURES = frozenset(
    {
        "automation.run",
        "community.http.unclassified",
        "community.tool.metadata_missing",
        "community.tool.unclassified",
        "governance.enterprise",
        "im.integration",
        "mcp.manage",
        "runtime.production",
        "skill.manage",
        "skill.script.execute",
        "tool.execute.external_side_effect",
        "tool.execute.high_risk",
        "tool.execute.write_commit",
        "webhook.public",
    }
)
_KNOWN_FEATURES = _COMMUNITY_FEATURES | _DENIED_FEATURES
_TRUSTED_COMMUNITY_TOOL_NAMES = frozenset(
    {
        "activate_skill",
        "crm_marketing_analyze",
        "erp_resource_analyze",
        "mall_operation_analyze",
        "remember",
        "server_datetime",
        "task",
    }
)
_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD"})
_MUTATING_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
EDITION_STATUS_PATH = "/v1/license/status"
EDITION_STATUS_COMPATIBILITY_PATHS = ("/v1/edition/status",)


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on", "enabled", "approved"}:
        return True
    if normalized in {"0", "false", "no", "off", "disabled", ""}:
        return False
    raise ValueError(f"invalid community boolean: {value!r}")


class CommunityState(StrEnum):
    COMMUNITY = "COMMUNITY"


@dataclass(frozen=True, slots=True)
class CommunitySettings:
    purpose: str
    deployment_role: str
    available_profile_keys: tuple[str, ...]
    allowed_profile_keys: tuple[str, ...]
    max_enabled_agent_profiles: int
    poll_seconds: float
    exposure_mode: str
    demo_exposure_ack: bool

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        *,
        environ: Mapping[str, str] | None = None,
    ) -> "CommunitySettings":
        env = os.environ if environ is None else environ
        deployment = dict(config.get("deployment") or {})
        community = dict(config.get("community") or {})
        purpose = (
            str(
                env.get("VANGO_DEPLOYMENT_PURPOSE")
                or deployment.get("purpose")
                or "development"
            )
            .strip()
            .lower()
        )
        if purpose not in _NON_PRODUCTION_PURPOSES:
            raise ValueError(
                "community source edition refuses production deployment; "
                "use development, test, or demo"
            )
        role = (
            str(
                env.get("VANGO_DEPLOYMENT_ROLE")
                or deployment.get("role")
                or "development-test"
            )
            .strip()
            .lower()
        )
        if role not in {"development-test", "demo"}:
            raise ValueError(
                "community source edition supports only development-test or demo roles"
            )
        exposure_mode = (
            str(
                env.get("VANGO_COMMUNITY_EXPOSURE_MODE")
                or community.get("exposure_mode")
                or "loopback"
            )
            .strip()
            .lower()
        )
        if exposure_mode not in {"loopback", "private-lab"}:
            raise ValueError(
                "community source edition supports only loopback or private-lab exposure"
            )
        demo_exposure_ack = _as_bool(
            env.get("VANGO_COMMUNITY_DEMO_EXPOSURE_ACK")
            if env.get("VANGO_COMMUNITY_DEMO_EXPOSURE_ACK") is not None
            else community.get("demo_exposure_ack"),
            default=False,
        )
        if exposure_mode == "private-lab" and (
            purpose != "demo" or role != "demo" or not demo_exposure_ack
        ):
            raise ValueError(
                "community private-lab exposure requires purpose=demo, role=demo, "
                "and demo_exposure_ack=true"
            )
        tools_mode = str(config.get("tools_mode") or "inproc").strip().lower()
        if tools_mode == "mcp":
            raise ValueError(
                "community source edition disables MCP in Batch 01; use tools_mode=inproc"
            )
        raw_keys = (
            community.get("enabled_profile_keys")
            or community.get("allowed_profile_keys")
            or _DEFAULT_ENABLED_PROFILE_KEYS
        )
        if isinstance(raw_keys, str):
            raw_keys = [raw_keys]
        allowed_profile_keys = tuple(
            str(value).strip() for value in raw_keys if str(value).strip()
        )
        maximum = int(community.get("max_enabled_agent_profiles", 3))
        if maximum != 3:
            raise ValueError(
                "community source edition max_enabled_agent_profiles must remain fixed at 3"
            )
        if not allowed_profile_keys:
            raise ValueError(
                "community source edition needs at least one allowed profile"
            )
        if len(allowed_profile_keys) != len(set(allowed_profile_keys)):
            raise ValueError("community allowed_profile_keys must be unique")
        unexpected = set(allowed_profile_keys) - set(_OFFICIAL_SAMPLE_PROFILE_KEYS)
        missing = set(_OFFICIAL_SAMPLE_PROFILE_KEYS) - set(allowed_profile_keys)
        if unexpected or missing or len(allowed_profile_keys) != 3:
            raise ValueError(
                "community enabled_profile_keys must contain exactly crm, erp, and mall"
            )
        return cls(
            purpose=purpose,
            deployment_role=role,
            available_profile_keys=_OFFICIAL_SAMPLE_PROFILE_KEYS,
            allowed_profile_keys=allowed_profile_keys,
            max_enabled_agent_profiles=maximum,
            poll_seconds=max(1.0, float(community.get("poll_seconds", 30))),
            exposure_mode=exposure_mode,
            demo_exposure_ack=demo_exposure_ack,
        )


@dataclass(frozen=True, slots=True)
class CommunitySnapshot:
    state: CommunityState = CommunityState.COMMUNITY
    purpose: str = "development"
    deployment_role: str = "development-test"
    edition: str = "community"
    features: frozenset[str] = _COMMUNITY_FEATURES
    limits: Mapping[str, int | None] = field(
        default_factory=lambda: MappingProxyType(
            {
                "max_enabled_agent_profiles": 3,
                "max_enabled_agent_instances": 3,
                "max_enabled_agents_per_workspace": 3,
                "max_skills": None,
                "max_users": None,
                "max_workspaces": 1,
            }
        )
    )
    available_profile_keys: tuple[str, ...] = ()
    allowed_profile_keys: tuple[str, ...] = ()
    edition_epoch: int = 1
    loaded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    reason_code: str = "COMMUNITY_SOURCE_EDITION"

    # Compatibility aliases keep cross-edition health and metrics callers
    # neutral while exposing no enterprise file or customer identity concepts.
    @property
    def license_epoch(self) -> int:
        return self.edition_epoch

    @property
    def license_sha256(self) -> None:
        return None

    def configured_allows(self, feature: str) -> bool:
        return feature in self.features

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "vango-edition-status/v1",
            "state": self.state.value,
            "edition": self.edition,
            "purpose": self.purpose,
            "deployment_role": self.deployment_role,
            "features": sorted(self.features),
            "limits": dict(self.limits),
            "available_profile_keys": list(self.available_profile_keys),
            "allowed_profile_keys": list(self.allowed_profile_keys),
            "edition_epoch": self.edition_epoch,
            "loaded_at": self.loaded_at.isoformat(),
            "reason_code": self.reason_code,
            "production_capable": False,
        }


class CommunityDeniedError(PermissionError):
    def __init__(
        self,
        *,
        feature: str,
        operation: str,
        snapshot: CommunitySnapshot,
    ) -> None:
        self.feature = feature
        self.operation = operation
        self.snapshot = snapshot
        self.code = "COMMUNITY_EDITION_DENIED"
        super().__init__(f"community edition denies {feature} for {operation}")

    def to_public_dict(self) -> dict[str, Any]:
        messages = {
            "runtime.production": "社区源码版不支持生产运行，请联系官方获取企业项目授权。",
            "profile.enabled": "社区源码版最多启用 3 个 Agent Profile。",
            "workspace.count": "社区源码版仅支持 1 个工作空间。",
            "community.http.unclassified": "该接口未纳入社区源码版允许面，已按默认拒绝策略拦截。",
            "community.tool.metadata_missing": "该工具缺少可信风险元数据，社区源码版已拒绝调用。",
            "community.tool.unclassified": "该工具未纳入社区源码版可信目录，已拒绝调用。",
            "skill.script.execute": "社区源码版不执行同容器脚本 Skill。",
            "tool.execute.write_commit": "社区源码版不提交真实业务写入。",
            "tool.execute.external_side_effect": "社区源码版不允许工具产生外部网络副作用。",
            "tool.execute.high_risk": "社区源码版不允许高风险工具执行。",
            "automation.run": "社区源码版当前不启用无人值守自动化。",
            "im.integration": "社区源码版当前不启用真实 IM 集成。",
            "webhook.public": "社区源码版不接受公网 Webhook 触发。",
            "mcp.manage": "社区源码版当前不启用 MCP。",
            "skill.manage": "社区源码版当前不开放 Skill 安装和管理变更。",
            "governance.enterprise": "该操作属于企业治理能力，不在社区源码版范围内。",
        }
        return {
            "code": self.code,
            "message": messages.get(self.feature, "当前操作不在社区源码版范围内。"),
            "required_entitlement": self.feature,
        }


class CommunityService:
    """A fixed, offline, non-production policy for public source builds."""

    def __init__(self, settings: CommunitySettings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._denials: dict[str, int] = {}
        self._project_profile_keys: dict[str, tuple[str, ...]] = {}
        self._snapshot = CommunitySnapshot(
            purpose=settings.purpose,
            deployment_role=settings.deployment_role,
            available_profile_keys=settings.available_profile_keys,
            allowed_profile_keys=settings.allowed_profile_keys,
            limits=MappingProxyType(
                {
                    "max_enabled_agent_profiles": settings.max_enabled_agent_profiles,
                    "max_enabled_agent_instances": 3,
                    "max_enabled_agents_per_workspace": 3,
                    "max_skills": None,
                    "max_users": None,
                    "max_workspaces": 1,
                }
            ),
        )

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        *,
        environ: Mapping[str, str] | None = None,
    ) -> "CommunityService":
        return cls(CommunitySettings.from_config(config, environ=environ))

    def refresh_if_changed(self) -> CommunitySnapshot:
        return self._snapshot

    def snapshot(self) -> CommunitySnapshot:
        return self._snapshot

    def allows(self, feature: str, *, operation: str = "") -> bool:
        if feature not in _KNOWN_FEATURES:
            return False
        return self._snapshot.configured_allows(feature)

    def require(self, feature: str, *, operation: str) -> None:
        if self.allows(feature, operation=operation):
            return
        self._record_denial(feature, operation)
        raise CommunityDeniedError(
            feature=feature,
            operation=operation,
            snapshot=self._snapshot,
        )

    def require_runtime(self, *, operation: str) -> None:
        # Startup has already refused production.  Runtime remains non-production.
        return None

    def validate_cors_origins(self, origins: Iterable[str]) -> list[str]:
        """Validate exact origins against the build-fixed community posture."""

        validated: list[str] = []
        for raw_origin in origins:
            origin = str(raw_origin or "").strip()
            if not origin:
                continue
            if "*" in origin or origin.lower() in {"null", "file://"}:
                raise ValueError(
                    "community CORS requires exact origins; wildcard, null, and file origins are forbidden"
                )
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(
                    f"community CORS origin must contain only scheme, host, and optional port: {origin!r}"
                )
            host = str(parsed.hostname or "").strip().lower()
            is_loopback = host == "localhost"
            if not is_loopback:
                try:
                    is_loopback = ipaddress.ip_address(host).is_loopback
                except ValueError:
                    is_loopback = False
            if self.settings.exposure_mode == "loopback":
                if not is_loopback:
                    raise ValueError(
                        f"community loopback exposure rejects non-loopback CORS origin: {origin!r}"
                    )
            else:
                is_private = False
                try:
                    address = ipaddress.ip_address(host)
                    is_private = address.is_private or address.is_loopback
                except ValueError:
                    is_private = host == "localhost"
                if parsed.scheme != "https" or not is_private:
                    raise ValueError(
                        "community private-lab CORS requires an exact HTTPS private-address origin"
                    )
            validated.append(origin)
        return validated

    def _record_denial(self, feature: str, operation: str) -> None:
        with self._lock:
            key = f"enforce:{feature}"
            self._denials[key] = self._denials.get(key, 0) + 1
        logger.warning(
            "community edition denied feature=%s operation=%s", feature, operation
        )

    def is_profile_allowed(self, profile_key: str) -> bool:
        return profile_key in self.settings.allowed_profile_keys

    def is_profile_available(self, profile_key: str) -> bool:
        return profile_key in self.settings.available_profile_keys

    def require_profile(self, profile_key: str, *, operation: str) -> None:
        if self.is_profile_allowed(profile_key):
            return
        self._record_denial("profile.enabled", operation)
        raise CommunityDeniedError(
            feature="profile.enabled",
            operation=operation,
            snapshot=self._snapshot,
        )

    def require_workspace_count(self, requested_count: int, *, operation: str) -> None:
        """Guard a workspace create/import operation when that domain is enabled.

        The current product tree has no persistent multi-workspace aggregate;
        this method is intentionally part of the neutral edition interface so a
        future workspace service cannot bypass the community policy.
        """

        if requested_count <= 1:
            return
        self._record_denial("workspace.count", operation)
        raise CommunityDeniedError(
            feature="workspace.count",
            operation=operation,
            snapshot=self._snapshot,
        )

    def is_project_profile_allowed(self, project_key: str) -> bool:
        candidates = self._project_profile_keys.get(project_key, ())
        return any(self.is_profile_allowed(profile_key) for profile_key in candidates)

    def require_project_profile(self, project_key: str, *, operation: str) -> None:
        if self.is_project_profile_allowed(project_key):
            return
        self._record_denial("profile.enabled", operation)
        raise CommunityDeniedError(
            feature="profile.enabled",
            operation=operation,
            snapshot=self._snapshot,
        )

    def validate_profile_catalog(self, profiles: Mapping[str, Any]) -> None:
        unknown = set(self.settings.available_profile_keys) - set(profiles)
        if unknown:
            raise ValueError(
                "community sample profile catalog is missing profiles: "
                + ", ".join(sorted(unknown))
            )
        enabled_allowed = [
            key
            for key in self.settings.allowed_profile_keys
            if bool(getattr(profiles.get(key), "enabled", False))
        ]
        if len(enabled_allowed) > self.settings.max_enabled_agent_profiles:
            raise ValueError("enabled community profiles exceed the community limit")
        project_profiles: dict[str, list[str]] = {}
        for key, profile in profiles.items():
            if not bool(getattr(profile, "enabled", False)):
                continue
            project = str(getattr(profile, "project_code", "") or "")
            if project:
                project_profiles.setdefault(project, []).append(key)
        self._project_profile_keys = {
            project: tuple(sorted(keys)) for project, keys in project_profiles.items()
        }

    def status_public(self) -> dict[str, Any]:
        body = self._snapshot.to_public_dict()
        body.update(
            {
                "ready": True,
                "effective_mode": "community_non_production",
                "commercial_production": "not_permitted",
                "exposure_mode": self.settings.exposure_mode,
            }
        )
        return body

    def readiness(self) -> dict[str, Any]:
        return {
            "ok": True,
            "status": CommunityState.COMMUNITY.value,
            "edition": "community",
            "purpose": self.settings.purpose,
            "deployment_role": self.settings.deployment_role,
            "would_block": False,
            "reason_code": "COMMUNITY_SOURCE_EDITION",
            "production_capable": False,
        }

    def denial_counters(self) -> dict[str, int]:
        with self._lock:
            return dict(self._denials)


@dataclass(frozen=True, slots=True)
class CommunityToolDecision:
    allowed: bool
    feature: str
    reason: str


class CommunityMiddleware(Middleware):
    def __init__(self, entitlements: CommunityService, all_tools: Iterable[str] | Any):
        self.entitlements = entitlements
        names = getattr(all_tools, "names", None)
        get = getattr(all_tools, "get", None)
        self.registry = all_tools if callable(names) and callable(get) else None
        self.all_tools = tuple(names()) if callable(names) else tuple(all_tools)

    def _tool_decision(self, tool_name: str) -> CommunityToolDecision:
        if tool_name == "run_skill_script":
            return CommunityToolDecision(
                False, "skill.script.execute", "script_execution_forbidden"
            )
        if tool_name not in _TRUSTED_COMMUNITY_TOOL_NAMES:
            return CommunityToolDecision(
                False, "community.tool.unclassified", "tool_not_in_trusted_catalog"
            )
        if self.registry is None:
            return CommunityToolDecision(
                False, "community.tool.metadata_missing", "registry_unavailable"
            )
        try:
            tool = self.registry.get(tool_name)
        except (KeyError, TypeError):
            return CommunityToolDecision(
                False, "community.tool.unclassified", "tool_not_registered"
            )
        if not has_explicit_tool_metadata(tool):
            return CommunityToolDecision(
                False, "community.tool.metadata_missing", "metadata_missing"
            )
        metadata = getattr(tool, "metadata")
        assert isinstance(metadata, ToolMetadata)
        if tool_name == "activate_skill":
            return CommunityToolDecision(
                True, "skill.prompt.activate", "trusted_prompt_skill_activation"
            )
        if tool_name == "remember":
            if metadata.network_access != "none" or metadata.risk_level == "high":
                return CommunityToolDecision(
                    False,
                    "tool.execute.external_side_effect",
                    "local_state_tool_declares_network_or_high_risk",
                )
            return CommunityToolDecision(
                True, "local.state.write", "trusted_local_memory_write"
            )
        if metadata.network_access != "none":
            return CommunityToolDecision(
                False,
                "tool.execute.external_side_effect",
                "network_access_forbidden",
            )
        if metadata.risk_level == "high":
            return CommunityToolDecision(
                False, "tool.execute.high_risk", "high_risk_forbidden"
            )
        if metadata.side_effect not in {"none", "read"}:
            return CommunityToolDecision(
                False, "tool.execute.write_commit", "write_side_effect_forbidden"
            )
        return CommunityToolDecision(
            True, "tool.execute.read", "trusted_read_only_tool"
        )

    async def before_agent(self, ctx: RunContext, messages):
        self.entitlements.require_runtime(operation="agent.before_agent")
        self.entitlements.require(
            "agent.run.interactive", operation="agent.before_agent"
        )
        profile_key = str(ctx.state.get("agent_profile") or "")
        if profile_key:
            self.entitlements.require_profile(
                profile_key,
                operation=f"agent.profile:{profile_key}",
            )
        else:
            self.entitlements.require_project_profile(
                ctx.project,
                operation=f"agent.project_profile:{ctx.project}",
            )
        visible = ctx.state.get("allowed_tools")
        candidates = (
            list(visible)
            if isinstance(visible, (list, tuple, set, frozenset))
            else list(self.all_tools)
        )
        allowed_tools: list[str] = []
        for name in candidates:
            decision = self._tool_decision(name)
            if decision.allowed and self.entitlements.allows(
                decision.feature,
                operation=f"agent.tool_schema:{name}",
            ):
                allowed_tools.append(name)
        ctx.state["allowed_tools"] = allowed_tools
        ctx.state["edition"] = "community"
        return None

    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        decision = self._tool_decision(call.name)
        try:
            self.entitlements.require_runtime(operation=f"agent.tool:{call.name}")
            self.entitlements.require(
                decision.feature, operation=f"agent.tool:{call.name}"
            )
            if not decision.allowed:
                raise CommunityDeniedError(
                    feature=decision.feature,
                    operation=f"agent.tool:{call.name}",
                    snapshot=self.entitlements.snapshot(),
                )
        except CommunityDeniedError as exc:
            return ToolResult(
                tool_call_id=call.id,
                content=exc.to_public_dict()["message"],
                is_error=True,
                meta={"edition_denied": True, **exc.to_public_dict()},
            )
        return await call_next()


class CommunitySkillActivationMiddleware(Middleware):
    def __init__(self, entitlements: CommunityService):
        self.entitlements = entitlements

    async def before_agent(self, ctx: RunContext, messages):
        self.entitlements.require(
            "skill.prompt.activate", operation="agent.skill_activation"
        )
        return None


def feature_for_http_request(path: str, method: str) -> str | None:
    method = str(method or "").upper()
    if not path.startswith("/v1/"):
        return None

    if path.startswith("/v1/hooks/"):
        return "webhook.public"
    if path.startswith("/v1/im/hooks/"):
        return "im.integration"
    if path.startswith("/v1/admin/im/") or path.startswith("/v1/im/"):
        if method in _SAFE_HTTP_METHODS and path == "/v1/admin/im/status":
            return "status.read"
        return "im.integration"
    if path.startswith("/v1/admin/automation") or path.startswith("/v1/tasks"):
        if method in _SAFE_HTTP_METHODS:
            return (
                "status.read"
                if path.startswith("/v1/admin/automation")
                else "local.state.read"
            )
        return "automation.run"
    if path.startswith("/v1/admin/skills"):
        return "skill.manage"
    if path.startswith("/v1/admin/mcp/"):
        return "status.read" if method in _SAFE_HTTP_METHODS else "mcp.manage"

    if path == "/v1/chat":
        return (
            "agent.run.interactive"
            if method == "POST"
            else "community.http.unclassified"
        )

    if path == "/v1/workspaces":
        if method in _SAFE_HTTP_METHODS:
            return "workspace.read"
        if method == "POST":
            return "workspace.create"
        return "community.http.unclassified"
    if _WORKSPACE_RESOURCE_PATH_RE.fullmatch(path):
        if method in _SAFE_HTTP_METHODS:
            return "workspace.read"
        if method in {"PATCH", "DELETE"}:
            return "workspace.update_current"
        return "community.http.unclassified"
    if _WORKSPACE_AGENTS_PATH_RE.fullmatch(path):
        return (
            "workspace.read"
            if method in _SAFE_HTTP_METHODS
            else "community.http.unclassified"
        )
    if _WORKSPACE_AGENT_TOGGLE_PATH_RE.fullmatch(path):
        return (
            "agent.profile.toggle_official"
            if method == "POST"
            else "community.http.unclassified"
        )
    if path.startswith("/v1/workspaces/"):
        return "community.http.unclassified"

    if path == "/v1/upload" and method == "POST":
        return "file.local.manage"
    if path.startswith(("/v1/files", "/v1/file-preview/", "/v1/skill-artifacts/")):
        if method in _SAFE_HTTP_METHODS:
            return "local.state.read"
        if method in _MUTATING_HTTP_METHODS:
            return "file.local.manage"

    if path.startswith("/v1/conversations"):
        return (
            "local.state.read" if method in _SAFE_HTTP_METHODS else "local.state.write"
        )
    if path.startswith("/v1/runs/"):
        return (
            "local.state.read"
            if method in _SAFE_HTTP_METHODS
            else "community.http.unclassified"
        )
    if path.startswith("/v1/background-jobs"):
        return (
            "local.state.read" if method in _SAFE_HTTP_METHODS else "local.state.write"
        )
    if path.startswith("/v1/memories"):
        return (
            "local.state.read" if method in _SAFE_HTTP_METHODS else "local.state.write"
        )

    if path.startswith(
        (
            "/v1/admin/agent/",
            "/v1/admin/extensions/",
            "/v1/agent/",
            "/v1/extensions/",
            "/v1/mcp/",
        )
    ):
        return (
            "catalog.read"
            if method in _SAFE_HTTP_METHODS
            else "community.http.unclassified"
        )

    safe_status_paths = {
        "/v1/admin/audit/verify",
        "/v1/admin/authz-shadow-mismatches",
        "/v1/admin/approvals",
        "/v1/admin/backup/status",
        "/v1/admin/budget/status",
        "/v1/admin/config/migration/diff",
        "/v1/admin/config/migration/status",
        "/v1/admin/config/runtime/status",
        "/v1/admin/control-plane/status",
        "/v1/admin/doctor/status",
        "/v1/admin/knowledge/registry",
        "/v1/admin/mcp/runtime",
        "/v1/admin/mcp/servers",
        "/v1/admin/mcp/tools",
        "/v1/admin/observability/summary",
        "/v1/admin/p1-close/status",
        "/v1/admin/rag/eval/status",
        "/v1/admin/rag/rollout/status",
        "/v1/admin/rag/status",
        "/v1/admin/readiness-summary",
        "/v1/admin/runs",
        "/v1/admin/secrets/status",
        "/v1/admin/usage",
        EDITION_STATUS_PATH,
        *EDITION_STATUS_COMPATIBILITY_PATHS,
    }
    safe_status_prefixes = (
        "/v1/admin/knowledge/registry/",
        "/v1/admin/runs/",
    )
    if method in _SAFE_HTTP_METHODS and (
        path in safe_status_paths or path.startswith(safe_status_prefixes)
    ):
        return "status.read"

    enterprise_mutation_prefixes = (
        "/v1/admin/config/",
        "/v1/admin/knowledge/",
        "/v1/admin/rag/",
        "/v1/admin/retention/",
        "/v1/admin/runtime/",
        "/v1/approvals/",
        "/v1/yanchang/",
    )
    if method in _MUTATING_HTTP_METHODS and path.startswith(
        enterprise_mutation_prefixes
    ):
        return "governance.enterprise"
    return "community.http.unclassified"


EDITION_REPAIR_PATHS = frozenset(
    {
        "/health",
        "/ready",
        "/metrics",
        EDITION_STATUS_PATH,
        *EDITION_STATUS_COMPATIBILITY_PATHS,
        "/v1/admin/readiness-summary",
        "/v1/admin/config/runtime/status",
        "/v1/admin/doctor/status",
        "/v1/admin/backup/status",
    }
)


async def watch_edition(service: CommunityService) -> None:
    """Keep the lifecycle shape identical without polling external authority."""

    while True:
        await asyncio.sleep(service.settings.poll_seconds)
