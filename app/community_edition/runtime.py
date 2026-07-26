"""Community Source Edition runtime policy.

The official community build is restricted to learning, development, testing,
demo and technical evaluation.  It has no production entitlement path: asking
for a production deployment makes startup fail closed instead of looking for a
file or a remote service that could unlock enterprise features.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from fastapi import Request

from vango_harness.context import RunContext
from vango_harness.messages import ToolCall, ToolResult
from vango_harness.middleware.base import Middleware


logger = logging.getLogger(__name__)

_NON_PRODUCTION_PURPOSES = frozenset({"development", "test", "demo"})
_OFFICIAL_SAMPLE_PROFILE_KEYS = ("biao", "crm", "erp", "mall")
_DEFAULT_ENABLED_PROFILE_KEYS = ("biao", "crm", "erp")
_COMMUNITY_FEATURES = frozenset(
    {
        "runtime.agent.run",
        "profile.enabled",
        "workspace.count",
        "skill.use",
        "skill.manage",
        "mcp.manage",
        "automation.run",
        "im.integration",
    }
)
_KNOWN_FEATURES = _COMMUNITY_FEATURES | {"runtime.production", "governance.enterprise"}
_SKILL_TOOLS = frozenset({"activate_skill", "run_skill_script"})
EDITION_STATUS_PATH = "/v1/edition/status"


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
        purpose = str(
            env.get("VANGO_DEPLOYMENT_PURPOSE")
            or deployment.get("purpose")
            or "development"
        ).strip().lower()
        if purpose not in _NON_PRODUCTION_PURPOSES:
            raise ValueError(
                "community source edition refuses production deployment; "
                "use development, test, or demo"
            )
        role = str(
            env.get("VANGO_DEPLOYMENT_ROLE")
            or deployment.get("role")
            or "development-test"
        ).strip().lower()
        if role not in {"development-test", "demo"}:
            raise ValueError(
                "community source edition supports only development-test or demo roles"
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
        if maximum < 1 or maximum > 3:
            raise ValueError(
                "community source edition max_enabled_agent_profiles must be between 1 and 3"
            )
        if not allowed_profile_keys:
            raise ValueError("community source edition needs at least one allowed profile")
        if len(allowed_profile_keys) != len(set(allowed_profile_keys)):
            raise ValueError("community allowed_profile_keys must be unique")
        unknown = set(allowed_profile_keys) - set(_OFFICIAL_SAMPLE_PROFILE_KEYS)
        if unknown:
            raise ValueError(
                "community enabled_profile_keys must be chosen from official samples: "
                + ", ".join(sorted(unknown))
            )
        if len(allowed_profile_keys) > maximum:
            raise ValueError(
                "community allowed_profile_keys cannot exceed max_enabled_agent_profiles"
            )
        return cls(
            purpose=purpose,
            deployment_role=role,
            available_profile_keys=_OFFICIAL_SAMPLE_PROFILE_KEYS,
            allowed_profile_keys=allowed_profile_keys,
            max_enabled_agent_profiles=maximum,
            poll_seconds=max(1.0, float(community.get("poll_seconds", 30))),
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

    def _record_denial(self, feature: str, operation: str) -> None:
        with self._lock:
            key = f"enforce:{feature}"
            self._denials[key] = self._denials.get(key, 0) + 1
        logger.warning("community edition denied feature=%s operation=%s", feature, operation)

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


class CommunityMiddleware(Middleware):
    def __init__(self, entitlements: CommunityService, all_tools: Iterable[str]):
        self.entitlements = entitlements
        self.all_tools = tuple(all_tools)

    @staticmethod
    def _tool_feature(tool_name: str) -> str:
        return "skill.use" if tool_name in _SKILL_TOOLS else "runtime.agent.run"

    async def before_agent(self, ctx: RunContext, messages):
        self.entitlements.require_runtime(operation="agent.before_agent")
        self.entitlements.require("runtime.agent.run", operation="agent.before_agent")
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
        candidates = list(visible) if isinstance(visible, list) else list(self.all_tools)
        ctx.state["allowed_tools"] = [
            name
            for name in candidates
            if self.entitlements.allows(
                self._tool_feature(name), operation=f"agent.tool_schema:{name}"
            )
        ]
        ctx.state["edition"] = "community"
        return None

    async def wrap_tool_call(self, ctx: RunContext, call: ToolCall, call_next):
        feature = self._tool_feature(call.name)
        try:
            self.entitlements.require_runtime(operation=f"agent.tool:{call.name}")
            self.entitlements.require(feature, operation=f"agent.tool:{call.name}")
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
        self.entitlements.require("skill.use", operation="agent.skill_activation")
        return None


def feature_for_http_request(path: str, method: str) -> str | None:
    del method
    if path.startswith("/v1/admin/skills"):
        return "skill.manage"
    if path.startswith("/v1/admin/mcp/"):
        return "mcp.manage"
    if (
        path.startswith("/v1/admin/automation")
        or path.startswith("/v1/tasks")
        or path.startswith("/v1/hooks/")
    ):
        return "automation.run"
    if path.startswith("/v1/admin/im/") or path.startswith("/v1/im/"):
        return "im.integration"
    if path == "/v1/chat":
        return "runtime.agent.run"
    return None


EDITION_REPAIR_PATHS = frozenset(
    {
        "/health",
        "/ready",
        "/metrics",
        "/v1/edition/status",
        "/v1/admin/readiness-summary",
        "/v1/admin/config/runtime/status",
        "/v1/admin/doctor/status",
        "/v1/admin/backup/status",
        "/v1/admin/backup/run",
    }
)


async def watch_edition(service: CommunityService) -> None:
    """Keep the lifecycle shape identical without polling external authority."""

    while True:
        await asyncio.sleep(service.settings.poll_seconds)
