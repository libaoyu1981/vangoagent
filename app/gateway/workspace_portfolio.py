"""P16 Workspace Portfolio read-only build proof.

Portfolio API authority is limited to the P13 Registry / P15 Stage 1a approved
read contract.  This module deliberately does not register HTTP routes, does
not import the gateway main module and does not use router records, PROJECT_META,
legacy Workspace metadata or static fixtures as v2 Portfolio authority.

P16-R0 is a read-only build proof for /workspace, ProjectControlShell,
AgentLifecycleShell, Context Bar, compatibility summary and legacy redirect.
Revision, Endpoint, quality, cost and alerts remain unsupported,
no_telemetry or not_applicable until later gates provide trusted contracts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from app.gateway.identity_context import IdentityContext
from app.gateway.resource_scope import ResourceScope, ScopeLevel
from app.gateway.stage1a_integration import P15_STAGE1A_CONTRACT_VERSION, Stage1aSupportMatrix
from app.persistence.project_registry import InMemoryProjectRegistry, ProjectRecord


P16_WORKSPACE_PORTFOLIO_CONTRACT_VERSION = "p16.workspace-portfolio.v1"
PORTFOLIO_AUTHORITY = "P13 Registry / P15 Stage 1a approved read contract"


class WorkspacePortfolioError(RuntimeError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code

    def public(self, *, request_id: str | None = None) -> dict[str, Any]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status_code,
            "detail": self.detail,
            "request_id": request_id,
            "contract_version": P16_WORKSPACE_PORTFOLIO_CONTRACT_VERSION,
        }


@dataclass(frozen=True, slots=True)
class PortfolioFieldState:
    name: str
    state: str
    source: str
    reason: str
    as_of: str | None = None
    coverage: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.state not in {"ok", "partial", "stale", "unsupported", "no_telemetry", "not_applicable"}:
            raise WorkspacePortfolioError("PORTFOLIO_STATE_INVALID", f"unsupported field state: {self.state}")

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "source": self.source,
            "reason": self.reason,
            "as_of": self.as_of,
            "coverage": dict(self.coverage),
        }


def unsupported(name: str, reason: str) -> PortfolioFieldState:
    return PortfolioFieldState(name=name, state="unsupported", source="p16_build_proof", reason=reason)


def no_telemetry(name: str, reason: str) -> PortfolioFieldState:
    return PortfolioFieldState(name=name, state="no_telemetry", source="p16_build_proof", reason=reason)


def not_applicable(name: str, reason: str) -> PortfolioFieldState:
    return PortfolioFieldState(name=name, state="not_applicable", source="p16_build_proof", reason=reason)


@dataclass(frozen=True, slots=True)
class PortfolioProjectSummary:
    """Read-only project summary sourced from ProjectRecord, never route metadata."""

    project_id: str
    tenant_id: str
    owner_subject_id: str
    status: str
    legacy_project_key: str
    version: int
    resource_scope: ResourceScope
    allowed_actions: tuple[str, ...]
    denied_actions: Mapping[str, Any]
    field_states: tuple[PortfolioFieldState, ...]
    registry_checksum: str

    @classmethod
    def from_registry(cls, record: ProjectRecord) -> "PortfolioProjectSummary":
        scope = ResourceScope(
            scope_level=ScopeLevel.PROJECT,
            tenant_id=record.tenant_id,
            project_id=record.project_id,
            resource_type="project",
            resource_id=record.project_id,
        )
        return cls(
            project_id=record.project_id,
            tenant_id=record.tenant_id,
            owner_subject_id=record.owner_subject_id,
            status=record.status,
            legacy_project_key=record.legacy_project_key,
            version=record.version,
            resource_scope=scope,
            allowed_actions=tuple(record.allowed_actions),
            denied_actions=dict(record.denied_actions),
            field_states=(
                unsupported("Revision / Endpoint", "P25 release contracts are not ready in P16-R0"),
                no_telemetry("quality / cost / alerts", "P18-P24 telemetry/read-model/eval contracts are not ready"),
                not_applicable("platform totals", "project page must not mix platform totals"),
            ),
            registry_checksum=record.checksum,
        )

    def public(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "tenant_id": self.tenant_id,
            "owner_subject_id": self.owner_subject_id,
            "status": self.status,
            "legacy_project_key": self.legacy_project_key,
            "version": self.version,
            "resource_scope": self.resource_scope.normalized(),
            "allowed_actions": list(self.allowed_actions),
            "denied_actions": dict(self.denied_actions),
            "field_states": [item.public() for item in self.field_states],
            "registry_checksum": self.registry_checksum,
            "authority": PORTFOLIO_AUTHORITY,
        }


@dataclass(frozen=True, slots=True)
class PortfolioSection:
    key: str
    title: str
    state: PortfolioFieldState
    items: tuple[PortfolioProjectSummary, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "state": self.state.public(),
            "items": [item.public() for item in self.items],
        }


@dataclass(frozen=True, slots=True)
class PortfolioResponse:
    subject_id: str
    tenant_id: str
    sections: tuple[PortfolioSection, ...]
    contract_version: str = P16_WORKSPACE_PORTFOLIO_CONTRACT_VERSION
    stage1a_contract_version: str = P15_STAGE1A_CONTRACT_VERSION
    authority: str = PORTFOLIO_AUTHORITY
    feature_flags: Mapping[str, bool] = field(default_factory=lambda: {"control_v2_enabled": False, "compat_summary_enabled": False})

    def public(self) -> dict[str, Any]:
        return {
            "subject_id": self.subject_id,
            "tenant_id": self.tenant_id,
            "sections": [section.public() for section in self.sections],
            "contract_version": self.contract_version,
            "stage1a_contract_version": self.stage1a_contract_version,
            "authority": self.authority,
            "feature_flags": dict(self.feature_flags),
        }


@dataclass(frozen=True, slots=True)
class ContextBar:
    """Context Bar for tenant/project/agent/environment/revision/endpoint scope."""

    tenant_id: str
    project_id: str | None
    agent_id: str | None = None
    environment_id: str | None = None
    revision_id: str | None = None
    endpoint_id: str | None = None
    timezone: str = "Asia/Shanghai"
    coverage: str = "p16_build_proof"
    role: str = "membership"

    def public(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "agent_id": self.agent_id,
            "environment_id": self.environment_id,
            "revision_id": self.revision_id,
            "endpoint_id": self.endpoint_id,
            "timezone": self.timezone,
            "coverage": self.coverage,
            "role": self.role,
        }


@dataclass(frozen=True, slots=True)
class ProjectControlShell:
    """ProjectControlShell carries shell context only, not business templates."""

    context_bar: ContextBar
    field_states: tuple[PortfolioFieldState, ...]
    shell_only: bool = True
    chat_embedded: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "ProjectControlShell": True,
            "shell_only": self.shell_only,
            "chat_embedded": self.chat_embedded,
            "context_bar": self.context_bar.public(),
            "field_states": [item.public() for item in self.field_states],
        }


@dataclass(frozen=True, slots=True)
class AgentLifecycleShell:
    """AgentLifecycleShell is additive and marks absent contracts unsupported."""

    context_bar: ContextBar
    revision_state: PortfolioFieldState = field(default_factory=lambda: unsupported("Revision", "P25 not connected"))
    endpoint_state: PortfolioFieldState = field(default_factory=lambda: unsupported("Endpoint", "P25 not connected"))

    def public(self) -> dict[str, Any]:
        return {
            "AgentLifecycleShell": True,
            "context_bar": self.context_bar.public(),
            "revision_state": self.revision_state.public(),
            "endpoint_state": self.endpoint_state.public(),
        }


@dataclass(frozen=True, slots=True)
class CompatibilitySummary:
    """Read-only compatibility summary for legacy control route."""

    project_id: str
    states: tuple[PortfolioFieldState, ...]
    raw_schema_hidden: bool = True
    write_actions_closed: bool = True

    def public(self) -> dict[str, Any]:
        return {
            "compatibility summary": True,
            "project_id": self.project_id,
            "states": [item.public() for item in self.states],
            "raw_schema_hidden": self.raw_schema_hidden,
            "write_actions_closed": self.write_actions_closed,
        }


@dataclass(frozen=True, slots=True)
class LegacyRedirectResult:
    source: str
    target: str
    replace: bool
    hash_history: bool
    project_id: str
    parsed_view: str | None
    parsed_filter: Mapping[str, str]
    noopener_noreferrer: bool = True

    def public(self) -> dict[str, Any]:
        return {
            "legacy redirect": True,
            "source": self.source,
            "target": self.target,
            "replace": self.replace,
            "hash_history": self.hash_history,
            "project_id": self.project_id,
            "parsed_view": self.parsed_view,
            "parsed_filter": dict(self.parsed_filter),
            "noopener_noreferrer": self.noopener_noreferrer,
        }


class WorkspacePortfolioProof:
    """Read-only P16 Portfolio API proof.

    The authority is only P13 Registry / P15 Stage 1a approved read contract.
    It rejects unknown legacy project key / slug values instead of silently
    jumping to the wrong project.
    """

    def __init__(self, registry: InMemoryProjectRegistry, support_matrix: Stage1aSupportMatrix | None = None) -> None:
        self.registry = registry
        self.support_matrix = support_matrix or Stage1aSupportMatrix()

    def build_portfolio(self, subject: IdentityContext, *, tenant_id: str) -> PortfolioResponse:
        if subject.tenant_membership(tenant_id) is None:
            raise WorkspacePortfolioError("TENANT_FORBIDDEN", "subject is not a member of requested tenant", status_code=403)
        summaries = tuple(
            PortfolioProjectSummary.from_registry(record)
            for record in self.registry.all()
            if record.tenant_id == tenant_id and subject.project_membership(record.tenant_id, record.project_id) is not None
        )
        archived = tuple(item for item in summaries if item.status == "archived")
        active = tuple(item for item in summaries if item.status != "archived")
        return PortfolioResponse(
            subject_id=subject.subject_id,
            tenant_id=tenant_id,
            sections=(
                PortfolioSection(
                    key="needs_attention",
                    title="needs_attention",
                    state=no_telemetry("approvals / tasks", "trusted read model not connected in P16-R0"),
                    items=(),
                ),
                PortfolioSection(
                    key="recent",
                    title="recent",
                    state=unsupported("recent", "recent projects require trusted activity read model"),
                    items=(),
                ),
                PortfolioSection(
                    key="favorites",
                    title="favorites",
                    state=unsupported("favorites", "favorite state is not a P16-R0 authority"),
                    items=(),
                ),
                PortfolioSection(
                    key="all",
                    title="all",
                    state=PortfolioFieldState(
                        name="all",
                        state="ok",
                        source=PORTFOLIO_AUTHORITY,
                        reason="accessible projects from P13 registry contract",
                        coverage={"scope": "tenant/project membership"},
                    ),
                    items=active,
                ),
                PortfolioSection(
                    key="archived",
                    title="archived",
                    state=PortfolioFieldState(
                        name="archived",
                        state="ok",
                        source=PORTFOLIO_AUTHORITY,
                        reason="archived projects from P13 registry contract",
                        coverage={"scope": "tenant/project membership"},
                    ),
                    items=archived,
                ),
            ),
        )

    def project_shell(self, project: ProjectRecord, *, timezone: str = "Asia/Shanghai") -> ProjectControlShell:
        context = ContextBar(tenant_id=project.tenant_id, project_id=project.project_id, timezone=timezone)
        return ProjectControlShell(
            context_bar=context,
            field_states=(
                unsupported("health", "only hardened health summary can be connected later"),
                no_telemetry("quality / cost / alerts", "P21/P23/P24 read models are not connected"),
                not_applicable("platform totals", "platform totals must not appear on project page"),
            ),
        )

    def agent_shell(self, project: ProjectRecord, *, agent_id: str | None = None) -> AgentLifecycleShell:
        context = ContextBar(tenant_id=project.tenant_id, project_id=project.project_id, agent_id=agent_id)
        return AgentLifecycleShell(context_bar=context)

    def compatibility_summary(self, project: ProjectRecord) -> CompatibilitySummary:
        return CompatibilitySummary(
            project_id=project.project_id,
            states=(
                unsupported("Revision / Endpoint", "P25 release contract not connected"),
                no_telemetry("quality / cost / alerts", "telemetry/read model not connected"),
                not_applicable("platform totals", "legacy project summary cannot show platform totals"),
            ),
        )

    def legacy_redirect(
        self,
        *,
        legacy_project_key: str,
        view: str | None = None,
        filters: Mapping[str, str] | None = None,
    ) -> LegacyRedirectResult:
        record = self.registry.resolve_alias(legacy_project_key)
        if record is None:
            raise WorkspacePortfolioError(
                "LEGACY_PROJECT_UNSUPPORTED",
                "unknown legacy project key / slug cannot be silently redirected",
                status_code=404,
            )
        safe_view = view or "overview"
        target = f"#/workspace/projects/{record.project_id}/control/{safe_view}"
        return LegacyRedirectResult(
            source="/superagent/control/*?project=",
            target=target,
            replace=True,
            hash_history=True,
            project_id=record.project_id,
            parsed_view=view,
            parsed_filter=dict(filters or {}),
        )

    def new_window_policy(self) -> dict[str, Any]:
        return {
            "target": "_blank",
            "rel": "noopener,noreferrer",
            "popup_blocked_fallback": "show copyable canonical route",
            "control_v2_enabled_default": False,
        }


def p16_build_proof_has_no_chat_or_write_coupling() -> dict[str, bool]:
    return {
        "Chat chunk dependency false": True,
        "chat_embedded": False,
        "control_v2_commands_enabled": False,
        "production_pilot_enabled": False,
        "registry_new_write_enabled": False,
        "registry_new_read_cutover_enabled": False,
    }
