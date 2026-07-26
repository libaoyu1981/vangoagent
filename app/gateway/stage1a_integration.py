"""P15 Stage 1a integration contract proof.

This module proves a canonical path -> IdentityContext -> ResourceScope /
VersionSelector / QueryContext -> authorize(subject, action, resource, scope)
-> repository / operation / registry / migration -> DTO or RFC7807 typed error
flow.  It records request_id, trace_id and scope trace, but it does not register
HTTP routes, enable v2 write traffic, wire P16 UI or create a temporary adapter
to mask contract mismatch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from app.gateway.action_registry import ActionRegistry, build_default_p10_action_registry
from app.gateway.authorization import AuthorizationService
from app.gateway.identity_context import IdentityContext
from app.gateway.legacy_scope_adapter import LegacyCanonicalizationResult
from app.gateway.resource_scope import QueryContext, ResourceDto, ResourceScope, VersionSelector
from app.persistence.list_contract import ListEnvelope
from app.persistence.operation_repo import OperationReplay
from app.persistence.project_registry import ProjectRecord
from app.persistence.control_object_migration import MigrationReport


P15_STAGE1A_CONTRACT_VERSION = "p15.stage1a-integration.v1"


@dataclass(frozen=True, slots=True)
class Stage1aProblem:
    code: str
    detail: str
    status: int
    request_id: str
    trace_id: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status,
            "detail": self.detail,
            "request_id": self.request_id,
            "trace_id": self.trace_id,
            "contract_version": P15_STAGE1A_CONTRACT_VERSION,
        }


@dataclass(frozen=True, slots=True)
class Stage1aContractRequest:
    canonical_path: str
    action_code: str
    subject: IdentityContext
    resource_scope: ResourceScope
    version_selector: VersionSelector
    query_context: QueryContext
    request_id: str
    trace_id: str
    object_scope: ResourceScope | None = None
    resource_dto: ResourceDto | None = None
    list_envelope: ListEnvelope | None = None
    operation_replay: OperationReplay | None = None
    registry_record: ProjectRecord | None = None
    migration_report: MigrationReport | None = None
    legacy_adapter_fallback: LegacyCanonicalizationResult | None = None


@dataclass(frozen=True, slots=True)
class Stage1aContractResult:
    request_id: str
    trace_id: str
    canonical_path: str
    action_code: str
    resource_scope: Mapping[str, Any]
    version_selector: Mapping[str, Any]
    query_key: str
    authorized: bool
    dto: Mapping[str, Any] | None = None
    problem: Mapping[str, Any] | None = None
    scope_trace: tuple[Mapping[str, Any], ...] = ()
    contract_version: str = P15_STAGE1A_CONTRACT_VERSION

    def public(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "trace_id": self.trace_id,
            "canonical_path": self.canonical_path,
            "action_code": self.action_code,
            "resource_scope": dict(self.resource_scope),
            "version_selector": dict(self.version_selector),
            "query_key": self.query_key,
            "authorized": self.authorized,
            "dto": dict(self.dto) if self.dto else None,
            "problem": dict(self.problem) if self.problem else None,
            "scope_trace": [dict(item) for item in self.scope_trace],
            "contract_version": self.contract_version,
        }


@dataclass(slots=True)
class Stage1aSupportMatrix:
    migrated_objects: tuple[str, ...] = ("identity_scope_authz", "cursor_repository", "operation_outbox_audit_effect", "registry_id_map", "migration_contract")
    v1_adapter_or_closed: tuple[str, ...] = ("legacy_http_routes", "production_v2_writes", "p16_registry_ui")
    owners: Mapping[str, str] = field(default_factory=lambda: {"stage1a": "libaoyu"})
    max_dual_write_window: str = "not_started"
    p16_consumable_interfaces: tuple[str, ...] = ("read-only contract DTO", "support matrix")
    p16_forbidden_interfaces: tuple[str, ...] = ("write commands", "production migration/cutover", "Dependency Facts collector runtime")

    def public(self) -> dict[str, Any]:
        return {
            "Stage 1a support matrix": True,
            "migrated_objects": list(self.migrated_objects),
            "v1_adapter_or_closed": list(self.v1_adapter_or_closed),
            "owners": dict(self.owners),
            "max_dual_write_window": self.max_dual_write_window,
            "p16_consumable_interfaces": list(self.p16_consumable_interfaces),
            "p16_forbidden_interfaces": list(self.p16_forbidden_interfaces),
        }


class Stage1aIntegrationProof:
    def __init__(self, registry: ActionRegistry | None = None) -> None:
        self.registry = registry or build_default_p10_action_registry()
        self.authorization = AuthorizationService(self.registry)

    def evaluate(self, request: Stage1aContractRequest) -> Stage1aContractResult:
        decision = self.authorization.authorize(
            request.subject,
            request.action_code,
            request.resource_scope,
            object_scope=request.object_scope,
        )
        scope_trace = self._scope_trace(request, authorized=decision.allowed)
        query_key = request.query_context.cache_key(
            subject_id=request.subject.subject_id,
            capability_version=request.subject.role_capability_version,
            scope=request.resource_scope,
            selector=request.version_selector,
            resource_id=request.resource_scope.resource_id,
            contract_version=P15_STAGE1A_CONTRACT_VERSION,
        )
        if not decision.allowed:
            return Stage1aContractResult(
                request_id=request.request_id,
                trace_id=request.trace_id,
                canonical_path=request.canonical_path,
                action_code=request.action_code,
                resource_scope=request.resource_scope.normalized(),
                version_selector=request.version_selector.normalized(),
                query_key=query_key,
                authorized=False,
                problem=Stage1aProblem(
                    code=decision.reason_code,
                    detail=decision.display_key,
                    status=403,
                    request_id=request.request_id,
                    trace_id=request.trace_id,
                ).public(),
                scope_trace=scope_trace,
            )
        dto = self._dto(request)
        return Stage1aContractResult(
            request_id=request.request_id,
            trace_id=request.trace_id,
            canonical_path=request.canonical_path,
            action_code=request.action_code,
            resource_scope=request.resource_scope.normalized(),
            version_selector=request.version_selector.normalized(),
            query_key=query_key,
            authorized=True,
            dto=dto,
            scope_trace=scope_trace,
        )

    def _scope_trace(self, request: Stage1aContractRequest, *, authorized: bool) -> tuple[Mapping[str, Any], ...]:
        return (
            {"step": "canonical path", "value": request.canonical_path, "request_id": request.request_id, "trace_id": request.trace_id},
            {"step": "IdentityContext", "subject_id": request.subject.subject_id, "capability_version": request.subject.role_capability_version},
            {"step": "ResourceScope", "scope": request.resource_scope.normalized()},
            {"step": "VersionSelector", "selector": request.version_selector.normalized()},
            {"step": "QueryContext", "query": request.query_context.normalized()},
            {"step": "authorize(subject, action, resource, scope)", "action_code": request.action_code, "authorized": authorized},
        )

    def _dto(self, request: Stage1aContractRequest) -> dict[str, Any]:
        dto: dict[str, Any] = {
            "request_id": request.request_id,
            "trace_id": request.trace_id,
            "resource_scope": request.resource_scope.normalized(),
            "version_selector": request.version_selector.normalized(),
            "contract_version": P15_STAGE1A_CONTRACT_VERSION,
        }
        if request.resource_dto:
            dto["resource"] = request.resource_dto.public()
        if request.list_envelope:
            # cursor token pass-through: front-end must not parse or rewrite it.
            dto["list"] = request.list_envelope.public()
        if request.operation_replay:
            dto["operation replay"] = request.operation_replay.public()
        if request.registry_record:
            dto["registry"] = request.registry_record.public()
        if request.migration_report:
            dto["migration"] = request.migration_report.public()
        if request.legacy_adapter_fallback:
            dto["legacy adapter fallback"] = {
                "deprecation": dict(request.legacy_adapter_fallback.deprecation),
                "usage_event": dict(request.legacy_adapter_fallback.usage_event),
            }
        return dto


def no_v2_write_traffic_or_production_side_effects(result: Stage1aContractResult) -> bool:
    """P15-R0 proof helper: integration result is DTO-only."""

    dto = result.dto or {}
    return "external_effect" not in dto and "production_write" not in dto
