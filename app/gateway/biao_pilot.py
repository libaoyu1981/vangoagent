"""P17-R0 `biao` read-only pilot execution-preparation proof.

This module is deliberately inert: it does not register routes, does not import
gateway main, does not enable production feature flags, does not create Shadow
diff traffic, does not start RUM, and does not open any write action.

The proof covers:
- flag plan proof with tenant/project/user scope and default off;
- exposure record proof with no content/body capture;
- Shadow diff proof with scope/state/as_of/missing-is-not-zero/stable order/
  allowed_actions checks;
- RUM metadata proof for LCP/INP/CLS/route-ready/bundle/chunk/critical request/
  API p95/error/cancel/cache/console/coverage;
- auto-stop/rollback proof with disable cohort flag, clear incompatible cache,
  legacy hardened read-only path and evidence retention.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping


P17_BIAO_PILOT_PROOF_VERSION = "p17.biao-readonly-pilot.r0"
P17_BIAO_PROJECT_ID = "biao"

FORBIDDEN_CAPTURE_TERMS = (
    "prompt",
    "response",
    "tool_args",
    "tool args",
    "im_body",
    "im body",
    "rag_chunk",
    "rag chunk",
    "secret",
    "token",
    "raw_provider_id",
    "provider_id",
    "pii",
    "body",
    "content",
    "tenant_id",
    "project_id",
    "user_id",
    "session_id",
    "request_id",
    "trace_id",
    "email",
    "phone",
)


class PilotProofError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


class CohortLayer(StrEnum):
    INTERNAL_OPERATOR = "internal_operator"
    LIMITED_BIAO_USERS = "limited_biao_users"
    BROADER_BIAO_READONLY = "broader_biao_readonly"


class StopTrigger(StrEnum):
    CROSS_SCOPE_DIFF = "cross-scope diff"
    INTEGRITY_ERROR = "integrity error"
    RAW_EXPOSURE = "raw exposure"
    FORBIDDEN_ACTION_SUCCESS = "forbidden action success"
    LATENCY_OR_ERROR = "latency/error"
    ACL_ANOMALY = "ACL anomaly"


def _scan_metadata_for_sensitive_capture(metadata: Mapping[str, Any]) -> None:
    for key, value in metadata.items():
        key_lower = str(key).lower()
        value_lower = str(value).lower()
        for term in FORBIDDEN_CAPTURE_TERMS:
            if term in key_lower or term in value_lower:
                raise PilotProofError("P17_SENSITIVE_CAPTURE_FORBIDDEN", f"sensitive capture term is forbidden: {term}")


@dataclass(frozen=True, slots=True)
class FeatureFlagPlan:
    """Feature flag proof: tenant/project/user scoped and default off."""

    tenant_id: str
    project_id: str
    user_scope: tuple[str, ...]
    cohort_layers: tuple[CohortLayer, ...] = (
        CohortLayer.INTERNAL_OPERATOR,
        CohortLayer.LIMITED_BIAO_USERS,
        CohortLayer.BROADER_BIAO_READONLY,
    )
    flag_name: str = "control_v2_enabled"
    default_enabled: bool = False
    production_enabled: bool = False
    write_actions_opened: bool = False

    def __post_init__(self) -> None:
        if self.project_id != P17_BIAO_PROJECT_ID:
            raise PilotProofError("P17_PROJECT_SCOPE_INVALID", "P17-R0 is scoped only to biao")
        if self.default_enabled or self.production_enabled:
            raise PilotProofError("P17_FLAG_MUST_REMAIN_OFF", "production cohort flag must remain default off")
        if self.write_actions_opened:
            raise PilotProofError("P17_WRITE_ACTION_FORBIDDEN", "P17-R0 must not open write actions")
        if not self.tenant_id or not self.user_scope:
            raise PilotProofError("P17_FLAG_SCOPE_REQUIRED", "tenant/project/user scoped flag is required")

    def public(self) -> dict[str, Any]:
        return {
            "flag plan proof": True,
            "flag_name": self.flag_name,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "user_scope": list(self.user_scope),
            "cohort_layers": [item.value for item in self.cohort_layers],
            "default_off": not self.default_enabled,
            "production_enabled": self.production_enabled,
            "write_actions_opened": self.write_actions_opened,
            "contract_version": P17_BIAO_PILOT_PROOF_VERSION,
        }


@dataclass(frozen=True, slots=True)
class ExposureRecordProof:
    """Exposure record proof with no content/body capture."""

    tenant_id: str
    project_id: str
    user_id: str
    frontend_version: str
    backend_version: str
    feature_flag_version: str
    route_id: str
    session_id: str
    request_id: str
    trace_id: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    content_body_capture: bool = False

    def __post_init__(self) -> None:
        if self.project_id != P17_BIAO_PROJECT_ID:
            raise PilotProofError("P17_PROJECT_SCOPE_INVALID", "exposure must be scoped to biao")
        required = (
            self.frontend_version,
            self.backend_version,
            self.feature_flag_version,
            self.route_id,
            self.session_id,
            self.request_id,
            self.trace_id,
        )
        if any(not item for item in required):
            raise PilotProofError("P17_EXPOSURE_ID_REQUIRED", "version, route/session/request/trace IDs are required")
        if self.content_body_capture:
            raise PilotProofError("P17_CONTENT_BODY_CAPTURE_FORBIDDEN", "no content/body capture")
        _scan_metadata_for_sensitive_capture(self.metadata)

    def public(self) -> dict[str, Any]:
        return {
            "exposure record proof": True,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "user_id": self.user_id,
            "frontend version": self.frontend_version,
            "backend version": self.backend_version,
            "feature flag version": self.feature_flag_version,
            "route ID": self.route_id,
            "session ID": self.session_id,
            "request ID": self.request_id,
            "trace ID": self.trace_id,
            "no content/body capture": not self.content_body_capture,
            "metadata_keys": sorted(str(key) for key in self.metadata),
            "contract_version": P17_BIAO_PILOT_PROOF_VERSION,
        }


@dataclass(frozen=True, slots=True)
class ShadowSnapshot:
    scope: Mapping[str, str]
    state: str
    as_of: str
    order: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    values: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.scope.get("tenant_id") or not self.scope.get("project_id"):
            raise PilotProofError("P17_SHADOW_SCOPE_REQUIRED", "Shadow diff scope must include tenant_id and project_id")


@dataclass(frozen=True, slots=True)
class ShadowDiffResult:
    differences: tuple[str, ...]
    auto_stop_required: bool
    side_effect_free: bool = True
    write_amplification: int = 0
    extra_qps_budget: str = "bounded_by_p17_plan"
    extra_storage_budget: str = "metadata_only"

    def public(self) -> dict[str, Any]:
        return {
            "Shadow diff": True,
            "differences": list(self.differences),
            "automatic stop": self.auto_stop_required,
            "side_effect_free": self.side_effect_free,
            "write_amplification": self.write_amplification,
            "extra QPS/storage/write amplification": {
                "extra_qps_budget": self.extra_qps_budget,
                "extra_storage_budget": self.extra_storage_budget,
                "write_amplification": self.write_amplification,
            },
        }


def compare_shadow_snapshots(expected: ShadowSnapshot, observed: ShadowSnapshot) -> ShadowDiffResult:
    """Shadow diff proof: scope/state/as_of/missing is not zero/stable order/allowed_actions."""

    diffs: list[str] = []
    if dict(expected.scope) != dict(observed.scope):
        diffs.append(StopTrigger.CROSS_SCOPE_DIFF.value)
    if expected.state != observed.state:
        diffs.append("state")
    if expected.as_of != observed.as_of:
        diffs.append("as_of")
    if expected.order != observed.order:
        diffs.append("stable order")
    if expected.allowed_actions != observed.allowed_actions:
        diffs.append("allowed_actions")
    for key in set(expected.values) | set(observed.values):
        if key not in expected.values or key not in observed.values:
            diffs.append("missing is not zero")
        elif expected.values[key] != observed.values[key]:
            diffs.append(f"value:{key}")
    return ShadowDiffResult(differences=tuple(sorted(set(diffs))), auto_stop_required=bool(diffs))


ALLOWED_RUM_METRICS = frozenset(
    {
        "LCP",
        "INP",
        "CLS",
        "route-ready",
        "bundle/chunk size",
        "critical request count",
        "API p95/error/cancel/cache",
        "console/route error",
        "coverage/freshness",
        "cold vs warm cache",
    }
)


@dataclass(frozen=True, slots=True)
class RUMMetadataProof:
    """RUM proof metadata; no production RUM collection is started here."""

    metrics: tuple[str, ...]
    labels: Mapping[str, str]
    content_body_capture: bool = False

    def __post_init__(self) -> None:
        unknown = sorted(set(self.metrics) - ALLOWED_RUM_METRICS)
        if unknown:
            raise PilotProofError("P17_RUM_METRIC_UNSUPPORTED", f"unsupported RUM metrics: {', '.join(unknown)}")
        if self.content_body_capture:
            raise PilotProofError("P17_RUM_CONTENT_BODY_FORBIDDEN", "RUM must not capture content/body")
        _scan_metadata_for_sensitive_capture(self.labels)

    def public(self) -> dict[str, Any]:
        return {
            "RUM metadata proof": True,
            "metrics": list(self.metrics),
            "label_keys": sorted(self.labels),
            "no content/body capture": not self.content_body_capture,
            "contract_version": P17_BIAO_PILOT_PROOF_VERSION,
        }


@dataclass(frozen=True, slots=True)
class AutoStopRollbackProof:
    """Auto-stop and rollback proof; no external side effects."""

    triggers: tuple[StopTrigger, ...] = (
        StopTrigger.CROSS_SCOPE_DIFF,
        StopTrigger.INTEGRITY_ERROR,
        StopTrigger.RAW_EXPOSURE,
        StopTrigger.FORBIDDEN_ACTION_SUCCESS,
        StopTrigger.LATENCY_OR_ERROR,
        StopTrigger.ACL_ANOMALY,
    )
    actions: tuple[str, ...] = (
        "disable cohort flag",
        "clear incompatible cache",
        "legacy hardened read-only path",
        "legacy redirect rollback",
        "network deny",
        "adapter/primary rollback",
        "user communication",
        "RUM evidence retention",
    )
    external_side_effects: bool = False

    def __post_init__(self) -> None:
        if self.external_side_effects:
            raise PilotProofError("P17_ROLLBACK_SIDE_EFFECT_FORBIDDEN", "external side effect is forbidden")
        missing = set(StopTrigger) - set(self.triggers)
        if missing:
            raise PilotProofError("P17_STOP_TRIGGER_MISSING", "all required automatic stop triggers must be covered")

    def evaluate(self, observed: tuple[StopTrigger, ...]) -> dict[str, Any]:
        stop = any(item in self.triggers for item in observed)
        return {
            "auto_stop_required": stop,
            "observed": [item.value for item in observed],
            "actions": list(self.actions) if stop else [],
            "external_side_effects": self.external_side_effects,
        }

    def public(self) -> dict[str, Any]:
        return {
            "auto-stop/rollback proof": True,
            "triggers": [item.value for item in self.triggers],
            "actions": list(self.actions),
            "external_side_effects": self.external_side_effects,
            "contract_version": P17_BIAO_PILOT_PROOF_VERSION,
        }


@dataclass(frozen=True, slots=True)
class BiaoPilotReadOnlyProofBundle:
    flag_plan: FeatureFlagPlan
    exposure_record: ExposureRecordProof
    rum_metadata: RUMMetadataProof
    rollback: AutoStopRollbackProof
    enterprise_ready: bool = False
    production_cohort_enabled: bool = False

    def __post_init__(self) -> None:
        if self.enterprise_ready or self.production_cohort_enabled:
            raise PilotProofError("P17_SCOPE_ESCALATION_FORBIDDEN", "P17-R0 is not Enterprise-ready and enables no cohort")

    def public(self) -> dict[str, Any]:
        return {
            "P17-R0 proof": True,
            "project_id": P17_BIAO_PROJECT_ID,
            "flag": self.flag_plan.public(),
            "exposure": self.exposure_record.public(),
            "RUM": self.rum_metadata.public(),
            "rollback": self.rollback.public(),
            "enterprise_ready": self.enterprise_ready,
            "production_cohort_enabled": self.production_cohort_enabled,
            "contract_version": P17_BIAO_PILOT_PROOF_VERSION,
        }


def build_biao_readonly_pilot_proof() -> BiaoPilotReadOnlyProofBundle:
    """Build a safe local proof bundle; it does not enable production traffic."""

    return BiaoPilotReadOnlyProofBundle(
        flag_plan=FeatureFlagPlan(tenant_id="tenant-biao", project_id=P17_BIAO_PROJECT_ID, user_scope=("internal-operator",)),
        exposure_record=ExposureRecordProof(
            tenant_id="tenant-biao",
            project_id=P17_BIAO_PROJECT_ID,
            user_id="internal-operator",
            frontend_version="p17-r0-local-proof",
            backend_version="p17-r0-local-proof",
            feature_flag_version="p17-r0-default-off",
            route_id="workspace-portfolio-v2",
            session_id="session-proof",
            request_id="request-proof",
            trace_id="trace-proof",
            metadata={"capture": "metadata-only"},
        ),
        rum_metadata=RUMMetadataProof(
            metrics=tuple(sorted(ALLOWED_RUM_METRICS)),
            labels={"surface": "control-v2", "cohort": "p17-r0-proof"},
        ),
        rollback=AutoStopRollbackProof(),
    )
