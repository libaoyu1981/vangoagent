"""P30 Enterprise rollout / GA readiness local contract proof.

This module represents the P30 proof inputs while preserving the required
blocked state:

- P08_ENTERPRISE_GATE remains blocked.
- Enterprise-ready is not claimed.
- GA cohort is not enabled.
- the 90-day legacy exclusive traffic timer is not started.
- legacy route/API/code/data is not deleted.
- rollout and legacy traffic telemetry captures no prompt/content/body/PII.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


ENTERPRISE_READY_CLAIM_ALLOWED = False
COHORT_EXPANSION_ALLOWED = False
GA_TIMER_START_ALLOWED = False
LEGACY_DELETION_ALLOWED = False
P31_REMOVAL_ALLOWED = False
UNSUPPORTED_ACTION_MARKED_GA_ALLOWED = False
SKIP_MULTITENANT_VALIDATION_ALLOWED = False
IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_ALLOWED = False
COLLECT_SENSITIVE_BODY_ALLOWED = False

P08_ENTERPRISE_GATE_STATUS = "blocked"
ENTERPRISE_READY_PROOF_ONLY = True
NINETY_DAY_TIMER_STARTED = False
NO_LEGACY_DELETE = True
CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED = True
LIVE_FLAG_ENABLED = False
P30_R1_BIAO_OBSERVATION_STATE = "ready_for_controlled_enablement"

ROLLOUT_SCOPE = (
    "Enterprise Rollout Plan; cohort sequence; internal operator; biao; second project; "
    "more projects/tenants; GA cohort; representative tenant/project/role/environment/region; "
    "observation window; success threshold; stop threshold; rollback threshold; data/cost budget; "
    "communication/on-call; approval owner"
)


class CohortState(StrEnum):
    PLANNED = "planned"
    BLOCKED_ENTERPRISE_GATE = "blocked_enterprise_gate"
    OBSERVATION_ONLY = "observation_only"


class SupportDisposition(StrEnum):
    SUPPORTED = "supported"
    FORMALLY_CUT = "formally cut"
    FAIL_CLOSED = "fail-closed"
    UNSUPPORTED = "unsupported"
    COMPATIBILITY_ADAPTER = "compatibility adapter"


class ObservationSignal(StrEnum):
    EXPOSURE = "exposure"
    SHADOW_DIFF = "shadow diff"
    RUM = "RUM"
    API = "API"
    CONSOLE = "console/route error"
    LEGACY_TRAFFIC = "legacy traffic"
    SECURITY_INTEGRITY = "security/integrity"


@dataclass(frozen=True)
class ProductionObservationCohort:
    tenant: str
    project: str
    users_groups: tuple[str, ...]
    roles: tuple[str, ...]
    scope: str
    excluded_actions: tuple[str, ...]
    flag_name: str = "control_v2_enabled"
    flag_default_off: bool = True
    live_flag_enabled: bool = LIVE_FLAG_ENABLED

    def __post_init__(self) -> None:
        if self.project != "biao":
            raise ValueError("p30_r1_observation_is_scoped_to_biao")
        if not self.flag_default_off:
            raise ValueError("p30_r1_must_not_change_static_flag_default")
        if self.live_flag_enabled:
            raise ValueError("p30_r1_repo_must_not_record_live_flag_enabled")

    def public(self) -> dict[str, Any]:
        return {
            "P30-R1 controlled production observation": True,
            "tenant": self.tenant,
            "project": self.project,
            "users / groups": list(self.users_groups),
            "roles": list(self.roles),
            "scope": self.scope,
            "excluded actions": list(self.excluded_actions),
            "feature flag": self.flag_name,
            "flag default off": self.flag_default_off,
            "live_flag_enabled": self.live_flag_enabled,
            "controlled_biao_production_observation_allowed": CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED,
            "state": P30_R1_BIAO_OBSERVATION_STATE,
        }


@dataclass(frozen=True)
class ObservationWindow:
    timezone: str
    start: str
    end: str
    minimum_sessions: int
    minimum_route_views: int
    minimum_api_requests: int
    success_condition: str

    def __post_init__(self) -> None:
        if min(self.minimum_sessions, self.minimum_route_views, self.minimum_api_requests) <= 0:
            raise ValueError("p30_r1_minimum_sample_required")

    def public(self) -> dict[str, Any]:
        return {
            "observation window": True,
            "timezone": self.timezone,
            "start": self.start,
            "end": self.end,
            "minimum sample": {
                "sessions": self.minimum_sessions,
                "route views": self.minimum_route_views,
                "API requests": self.minimum_api_requests,
            },
            "success condition": self.success_condition,
        }


@dataclass(frozen=True)
class DashboardQuery:
    signal: ObservationSignal
    data_source: str
    query: str
    owner: str
    threshold: str
    no_sensitive_body: bool = True

    def __post_init__(self) -> None:
        if not self.owner:
            raise ValueError("p30_r1_dashboard_owner_required")
        if not self.no_sensitive_body:
            raise ValueError("p30_r1_dashboard_must_be_metadata_only")

    def public(self) -> dict[str, Any]:
        return {
            "dashboard/query/owner": True,
            "signal": self.signal.value,
            "data source": self.data_source,
            "query": self.query,
            "owner": self.owner,
            "threshold": self.threshold,
            "no sensitive body": self.no_sensitive_body,
        }


@dataclass(frozen=True)
class OnCallRoster:
    primary: str
    secondary: str
    security: str
    sre: str
    product: str
    response_sla: str
    communication_channel: str

    def public(self) -> dict[str, Any]:
        return {
            "on-call": True,
            "primary": self.primary,
            "secondary": self.secondary,
            "security": self.security,
            "SRE": self.sre,
            "product": self.product,
            "response SLA": self.response_sla,
            "communication channel": self.communication_channel,
        }


@dataclass(frozen=True)
class StopThresholds:
    cross_scope_diff: str
    integrity_error: str
    raw_exposure: str
    forbidden_action_success: str
    api_error_rate: str
    api_p95: str
    console_error: str
    rum_lcp: str
    rum_inp: str
    acl_anomaly: str
    cost_budget: str
    legacy_exclusive_traffic: str

    def public(self) -> dict[str, Any]:
        return {
            "stop threshold": True,
            "cross_scope_diff": self.cross_scope_diff,
            "integrity_error": self.integrity_error,
            "raw_exposure": self.raw_exposure,
            "forbidden_action_success": self.forbidden_action_success,
            "api_error_rate": self.api_error_rate,
            "api_p95": self.api_p95,
            "console_error": self.console_error,
            "rum_lcp": self.rum_lcp,
            "rum_inp": self.rum_inp,
            "acl_anomaly": self.acl_anomaly,
            "cost_budget": self.cost_budget,
            "legacy_exclusive_traffic": self.legacy_exclusive_traffic,
            "automatic stop": True,
        }


@dataclass(frozen=True)
class RollbackWindow:
    rollback_approver: str
    max_rollback_time: str
    flag_to_disable: str
    cache_clear: str
    fallback_route: str
    evidence_retention: str
    user_communication: str

    def public(self) -> dict[str, Any]:
        return {
            "rollback window": True,
            "rollback approver": self.rollback_approver,
            "max rollback time": self.max_rollback_time,
            "flag to disable": self.flag_to_disable,
            "cache clear": self.cache_clear,
            "fallback route": self.fallback_route,
            "evidence retention": self.evidence_retention,
            "user communication": self.user_communication,
        }


@dataclass(frozen=True)
class BiaoProductionObservationPlan:
    cohort: ProductionObservationCohort
    window: ObservationWindow
    dashboards: tuple[DashboardQuery, ...]
    on_call: OnCallRoster
    thresholds: StopThresholds
    rollback: RollbackWindow

    def public(self) -> dict[str, Any]:
        return {
            "P30-R1 biao production observation": True,
            "cohort": self.cohort.public(),
            "observation window": self.window.public(),
            "dashboards": [item.public() for item in self.dashboards],
            "on-call": self.on_call.public(),
            "stop thresholds": self.thresholds.public(),
            "rollback": self.rollback.public(),
            "live execution": {
                "live_flag_enabled": LIVE_FLAG_ENABLED,
                "production observation execution recorded": False,
                "requires external flag platform or deployment change record": True,
            },
            "not Enterprise-ready": True,
            "not GA": True,
            "no 90-day timer": True,
            "no legacy deletion": True,
            "no write actions": True,
        }


def build_default_biao_observation_plan() -> BiaoProductionObservationPlan:
    owner = "libaoyu"
    return BiaoProductionObservationPlan(
        cohort=ProductionObservationCohort(
            tenant="tenant-biao",
            project="biao",
            users_groups=("libaoyu",),
            roles=("internal_operator", "control-v2-readonly"),
            scope="Control v2 Project Portfolio / Project Shell / compatibility summary read-only",
            excluded_actions=(
                "all R3/R4 writes",
                "global kill-switch",
                "backup/restore",
                "sensitive reveal/export",
                "provider/MCP live write",
                "external side effect",
            ),
        ),
        window=ObservationWindow(
            timezone="Asia/Shanghai",
            start="manual enablement timestamp, recorded at P30-R1 execution",
            end="start + 72h unless auto-stop triggers first",
            minimum_sessions=20,
            minimum_route_views=100,
            minimum_api_requests=500,
            success_condition=(
                "cross scope diff=0, raw exposure=0, forbidden action success=0, "
                "P0 incident=0, automatic stop not triggered"
            ),
        ),
        dashboards=(
            DashboardQuery(
                ObservationSignal.EXPOSURE,
                "feature flag exposure log",
                "filter project=biao cohort=libaoyu flag=control_v2_enabled metadata-only",
                owner,
                "unexpected project/user/route/version mismatch = stop",
            ),
            DashboardQuery(
                ObservationSignal.SHADOW_DIFF,
                "shadow diff ledger",
                "group by scope/state/as_of/missing-vs-zero/stable order/allowed_actions",
                owner,
                "any cross-scope diff or missing-as-zero = stop",
            ),
            DashboardQuery(
                ObservationSignal.RUM,
                "RUM metadata stream",
                "p75 LCP/INP/CLS/route-ready by surface=control-v2 cohort=p30-r1",
                owner,
                "p75 LCP >4s or INP >300ms enters review; raw/PII label = stop",
            ),
            DashboardQuery(
                ObservationSignal.API,
                "gateway access/error metrics",
                "p95/error/cancel/cache for read-only Control v2 API requests",
                owner,
                "5m error rate >2% or p95 >2x P00 baseline for 10m = stop",
            ),
            DashboardQuery(
                ObservationSignal.CONSOLE,
                "frontend console/route error listener",
                "route error and console error count by route/session",
                owner,
                "Control v2 route error >0 = stop",
            ),
            DashboardQuery(
                ObservationSignal.LEGACY_TRAFFIC,
                "legacy traffic classifier",
                "classify redirect, compatibility adapter, dual-read/write, legacy exclusive traffic",
                owner,
                "unapproved legacy exclusive traffic >0 = stop; no 90-day timer",
            ),
            DashboardQuery(
                ObservationSignal.SECURITY_INTEGRITY,
                "security/integrity alert ledger",
                "integrity_error/raw exposure/forbidden action success/ACL anomaly",
                owner,
                "any event >0 = stop",
            ),
        ),
        on_call=OnCallRoster(
            primary=owner,
            secondary=owner,
            security=owner,
            sre=owner,
            product=owner,
            response_sla="15m acknowledge; 30m flag rollback decision",
            communication_channel="libaoyu direct channel / incident record",
        ),
        thresholds=StopThresholds(
            cross_scope_diff=">0 immediate stop",
            integrity_error=">0 immediate stop",
            raw_exposure=">0 immediate stop",
            forbidden_action_success=">0 immediate stop",
            api_error_rate="5m window >2% stop",
            api_p95="10m above 2x P00 baseline stop",
            console_error="Control v2 route error >0 stop; non-blocking warning requires owner/date",
            rum_lcp="p75 >4s review",
            rum_inp="p75 >300ms review",
            acl_anomaly=">0 immediate stop",
            cost_budget="80% alert; 100% stop",
            legacy_exclusive_traffic="unapproved old exclusive request >0 stop and no 90-day timer",
        ),
        rollback=RollbackWindow(
            rollback_approver=owner,
            max_rollback_time="30m",
            flag_to_disable="control_v2_enabled for tenant-biao/project=biao/user=libaoyu cohort",
            cache_clear="clear Control v2 scoped cache only; do not clear business data",
            fallback_route="hardened read-only /superagent/control/* legacy path",
            evidence_retention="retain exposure/shadow/RUM/audit/trace; do not delete",
            user_communication="notify cohort users to use hardened read-only legacy entry",
        ),
    )


@dataclass(frozen=True)
class CohortLayer:
    layer: str
    scope: str
    representative_coverage: str
    observation_window: str
    success_threshold: str
    stop_threshold: str
    rollback_threshold: str
    data_cost_budget: str
    communication_on_call: str
    approval_owner: str
    state: CohortState = CohortState.BLOCKED_ENTERPRISE_GATE
    enabled: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "cohort sequence": self.layer,
            "scope": self.scope,
            "representative tenant/project/role/environment/region": self.representative_coverage,
            "observation window": self.observation_window,
            "success threshold": self.success_threshold,
            "stop threshold": self.stop_threshold,
            "rollback threshold": self.rollback_threshold,
            "data/cost budget": self.data_cost_budget,
            "communication/on-call": self.communication_on_call,
            "approval owner": self.approval_owner,
            "current cohort/read-only": True,
            "enabled": self.enabled,
            "state": self.state.value,
            "cohort_expansion_allowed": COHORT_EXPANSION_ALLOWED,
        }


@dataclass(frozen=True)
class GaActionMatrixRow:
    action_code: str
    owner: str
    support_disposition: SupportDisposition
    per_action_gate: str
    public_contract: str
    rollback: str
    evidence: str

    def __post_init__(self) -> None:
        if self.support_disposition in {
            SupportDisposition.FAIL_CLOSED,
            SupportDisposition.UNSUPPORTED,
            SupportDisposition.COMPATIBILITY_ADAPTER,
        }:
            raise ValueError("temporary_or_unsupported_action_not_ga_supported")

    def public(self) -> dict[str, Any]:
        return {
            "action code": self.action_code,
            "owner": self.owner,
            "support disposition": self.support_disposition.value,
            "Per-action Gate": self.per_action_gate,
            "OpenAPI/SDK/UI/permissions/docs": self.public_contract,
            "rollback": self.rollback,
            "test/dashboard/runbook/incident evidence": self.evidence,
            "unsupported_action_marked_ga_allowed": UNSUPPORTED_ACTION_MARKED_GA_ALLOWED,
        }


@dataclass(frozen=True)
class MultiTenantValidationPlan:
    tenant_project_role_environment_region: str
    single_tenant_production: str
    isolated_multi_tenant_validation: str
    per_scope_failure_reporting: str

    def public(self) -> dict[str, Any]:
        return {
            "representative tenant/project/role/environment/region": self.tenant_project_role_environment_region,
            "single-tenant production": self.single_tenant_production,
            "isolated multi-tenant validation": self.isolated_multi_tenant_validation,
            "per tenant/project/role/environment/region failures": self.per_scope_failure_reporting,
            "skip_multitenant_validation_allowed": SKIP_MULTITENANT_VALIDATION_ALLOWED,
        }


@dataclass(frozen=True)
class RolloutStopPolicy:
    cross_scope: str
    redaction_reveal: str
    operation_effect: str
    network: str
    telemetry_read_model: str
    performance_cost: str
    ha_dr: str
    legacy_exclusive_traffic: str

    def public(self) -> dict[str, Any]:
        return {
            "automatic stop": True,
            "cross scope": self.cross_scope,
            "redaction/reveal": self.redaction_reveal,
            "operation/effect": self.operation_effect,
            "network": self.network,
            "telemetry/read model": self.telemetry_read_model,
            "performance/cost": self.performance_cost,
            "HA/DR": self.ha_dr,
            "legacy API exclusive traffic": self.legacy_exclusive_traffic,
            "RUM/API/queue/storage/coverage/alert/incident/eval/release/cost/DR": "sample and coverage required",
        }


@dataclass(frozen=True)
class LegacyTrafficRecord:
    traffic_class: str
    subject: str
    client: str
    version: str
    tenant: str
    project: str
    dashboard_query_owner: str
    synthetic_redirect_probe: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "legacy redirect": self.traffic_class == "legacy redirect",
            "compatibility adapter": self.traffic_class == "compatibility adapter",
            "dual-read/write": self.traffic_class == "dual-read/write",
            "legacy API exclusive traffic": self.traffic_class == "legacy API exclusive traffic",
            "subject/client/version/tenant/project": f"{self.subject}/{self.client}/{self.version}/{self.tenant}/{self.project}",
            "dashboard/query/owner": self.dashboard_query_owner,
            "no sensitive body": not COLLECT_SENSITIVE_BODY_ALLOWED,
            "synthetic/redirect probe": self.synthetic_redirect_probe,
        }


@dataclass(frozen=True)
class LegacyTrafficObservationRule:
    timezone: str
    start_point: str
    planned_exception: str
    reset: str
    telemetry_integrity_failure: str
    timer_started: bool = NINETY_DAY_TIMER_STARTED

    def public(self) -> dict[str, Any]:
        return {
            "90 consecutive days": True,
            "timezone": self.timezone,
            "start point": self.start_point,
            "planned exception": self.planned_exception,
            "reset": self.reset,
            "telemetry integrity failure": self.telemetry_integrity_failure,
            "timer_started": self.timer_started,
            "ga_timer_start_allowed": GA_TIMER_START_ALLOWED,
            "ignore_legacy_exclusive_traffic_allowed": IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_ALLOWED,
        }


@dataclass(frozen=True)
class P31InputPackageProof:
    migration_guide: str
    support_escalation: str
    rollback_artifact: str
    client_owner_list: str
    dependency_scan_input: str
    no_legacy_delete: bool = NO_LEGACY_DELETE

    def public(self) -> dict[str, Any]:
        return {
            "migration guide": self.migration_guide,
            "support escalation": self.support_escalation,
            "rollback artifact": self.rollback_artifact,
            "client owner list": self.client_owner_list,
            "dependency scan input": self.dependency_scan_input,
            "P31": "readiness-input-proof-only",
            "no legacy deletion": self.no_legacy_delete,
            "legacy_deletion_allowed": LEGACY_DELETION_ALLOWED,
            "p31_removal_allowed": P31_REMOVAL_ALLOWED,
        }


assert ENTERPRISE_READY_CLAIM_ALLOWED is False
assert COHORT_EXPANSION_ALLOWED is False
assert GA_TIMER_START_ALLOWED is False
assert LEGACY_DELETION_ALLOWED is False
assert P31_REMOVAL_ALLOWED is False
assert UNSUPPORTED_ACTION_MARKED_GA_ALLOWED is False
assert SKIP_MULTITENANT_VALIDATION_ALLOWED is False
assert IGNORE_LEGACY_EXCLUSIVE_TRAFFIC_ALLOWED is False
assert COLLECT_SENSITIVE_BODY_ALLOWED is False
assert P08_ENTERPRISE_GATE_STATUS == "blocked"
assert ENTERPRISE_READY_PROOF_ONLY is True
assert NINETY_DAY_TIMER_STARTED is False
assert NO_LEGACY_DELETE is True
assert CONTROLLED_BIAO_PRODUCTION_OBSERVATION_ALLOWED is True
assert LIVE_FLAG_ENABLED is False
assert P30_R1_BIAO_OBSERVATION_STATE == "ready_for_controlled_enablement"
