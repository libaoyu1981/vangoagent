"""P25 Release/Traffic preflight gate.

This script is read-only. It prevents CPv2 Revision/Deployment/Endpoint
runtime, Traffic Policy execution, production cutover and P26 canary
consumption before P10/P12/P13/P14/P16 and B-05/P25 approvals are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p10_identity_scope_authz as p10
import scripts.audit_p12_operation_outbox as p12
import scripts.audit_p13_registry_identity as p13
import scripts.audit_p14_migration_cutover as p14
import scripts.audit_p16_workspace_portfolio as p16
import scripts.audit_p23_alert_incident as p23
import scripts.audit_p24_evaluation_models as p24


ROOT = Path(__file__).resolve().parents[1]
P25_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p25-release-traffic-adr-2026-07-12.md"
P25_SPRINT = ROOT / "docs" / "sprints" / "sprint-60-cpv2-p25-release-traffic-foundation.md"
AGENT_PROFILES = ROOT / "app" / "gateway" / "agent_profiles.py"
VERSIONED_CONFIG = ROOT / "app" / "config" / "versioned.py"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"

P25_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "release",
    ROOT / "app" / "gateway" / "release.py",
    ROOT / "app" / "persistence" / "revision_repo.py",
    ROOT / "app" / "persistence" / "deployment_repo.py",
    ROOT / "app" / "persistence" / "endpoint_repo.py",
    ROOT / "app" / "persistence" / "traffic_policy_repo.py",
    ROOT / "app" / "runtime" / "traffic_policy.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "DeploymentsView.vue",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "EndpointsView.vue",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "CanaryView.vue",
    ROOT / "scripts" / "p25_bootstrap_deployment.py",
    ROOT / "scripts" / "p25_traffic_policy_probe.py",
)
P25_REQUIRED_PROOF_FILES = P25_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P25_B05_TRAFFIC_POLICY_EXECUTION_APPROVED",
        "P25_B05_TRAFFIC_POLICY_EXECUTION",
        "B-05 Traffic Policy execution layer is not approved",
    ),
    (
        "P25_RELEASE_TRAFFIC_ADR_APPROVED",
        "P25_RELEASE_TRAFFIC_ADR",
        "Release/Traffic ADR is not approved",
    ),
    (
        "P25_REVISION_MANIFEST_POLICY_APPROVED",
        "P25_REVISION_MANIFEST_POLICY",
        "Revision/Manifest policy is not approved",
    ),
    (
        "P25_ENDPOINT_TRAFFIC_EXECUTION_POLICY_APPROVED",
        "P25_ENDPOINT_TRAFFIC_EXECUTION_POLICY",
        "Endpoint/Traffic execution policy is not approved",
    ),
    (
        "P25_VERSION_SELECTOR_STICKINESS_POLICY_APPROVED",
        "P25_VERSION_SELECTOR_STICKINESS_POLICY",
        "VersionSelector/session stickiness policy is not approved",
    ),
    (
        "P25_SECRET_NETWORK_CAPACITY_GATE_APPROVED",
        "P25_SECRET_NETWORK_CAPACITY_GATE",
        "Secret/Network/Capacity gate is not approved",
    ),
    (
        "P25_BOOTSTRAP_CUTOVER_ROLLBACK_APPROVED",
        "P25_BOOTSTRAP_CUTOVER_ROLLBACK",
        "bootstrap/cutover/rollback policy is not approved",
    ),
    (
        "P25_RELEASE_UI_SDK_BOOTSTRAP_POLICY_APPROVED",
        "P25_RELEASE_UI_SDK_BOOTSTRAP_POLICY",
        "Release UI/SDK/bootstrap policy is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire CPv2 Revision/Deployment/Endpoint/Traffic Policy runtime while prerequisites are blocked.",
    "Do not enable `control_v2_release`.",
    "Do not cut over, shadow or probe production Endpoint.",
    "Do not mutate active profile/config in place.",
    "Do not bind Stable Endpoint directly to one Revision.",
    "Do not guess active Deployment/Revision for write commands.",
    "Do not allow in-flight Session to switch Revision or Deployment mid-run.",
    "Do not mark missing SecretRef/Network/Capacity/P24 Eval gate as passed.",
    "Do not claim Endpoint or Traffic Policy rollback reverses external side effects.",
    "Do not wire P26 canary, promotion, traffic rollback or deployment consumption from P25.",
)
REQUIRED_ADR_TERMS = (
    "draft",
    "immutable Revision",
    "prompt version",
    "model version",
    "tool version",
    "MCP version",
    "skill version",
    "Knowledge snapshot",
    "Memory namespace",
    "policy version",
    "provenance",
    "checksum",
    "Deployment binds revision + environment",
    "SecretRef",
    "provider endpoint",
    "network grant",
    "fail-close",
    "Stable Endpoint",
    "authentication",
    "region",
    "rate/quota",
    "schema contract",
    "SDK contract",
    "Versioned Traffic Policy",
    "Deployments with weights",
    "fencing",
    "If-Match",
    "Idempotency-Key",
    "operation/effect/audit intent",
    "rollback target",
    "VersionSelector",
    "409 VERSION_SELECTOR_CONFLICT",
    "Session pins Deployment and Revision",
    "Drain",
    "old-version-complete",
    "audited terminate",
    "dependency",
    "capacity",
    "P24 Evaluation is additive",
    "unsupported/no_telemetry",
    "bootstrap Deployment",
    "100% Traffic Policy",
    "legacy profile mapping",
    "reconciliation",
    "previous Deployment",
    "does not undo external effects",
)
REQUIRED_SPRINT_TERMS = (
    "P25 preflight blocked",
    "P10 scope/identity",
    "P12 operation/effect",
    "P13 registry identity",
    "P14 migration/cutover",
    "P16 Project/Agent Shell",
    "B-05 Traffic Policy execution layer",
    "P24 Eval gate",
    "unsupported/no_telemetry",
    "Revision/Manifest",
    "Endpoint/Traffic execution",
    "Release UI/SDK/bootstrap/cutover",
    "control_v2_release",
    "VERSION_SELECTOR_CONFLICT",
    "in-flight Session",
    "previous Deployment",
    "not CPv2 Release authority",
)


@dataclass(frozen=True)
class P25Blocker:
    id: str
    status: str
    reason: str


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _read_required(path: Path, errors: list[str]) -> str:
    if not path.exists():
        errors.append(f"missing required artifact: {_rel(path)}")
        return ""
    return path.read_text(encoding="utf-8")


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    summary = report.get("summary", {})
    return summary if isinstance(summary, dict) else {}


def _implementation_allowed(report: dict[str, Any]) -> bool:
    return bool(_summary(report).get("implementation_allowed"))


def _approval_confirmed(text: str, marker: str) -> bool:
    return re.search(rf"(?m)^APPROVAL_CONFIRMED::{re.escape(marker)}\s+owner=", text) is not None


def _missing_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term not in text]


def _existing_runtime_files() -> list[str]:
    return [_rel(path) for path in P25_RUNTIME_CANDIDATE_FILES if path.exists()]


def _iter_text_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.exists():
        return []
    return [item for item in path.rglob("*") if item.is_file() and item.suffix in {".py", ".vue", ".ts"}]


def _read_optional(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        return "\n".join(item.read_text(encoding="utf-8") for item in _iter_text_files(path))
    return path.read_text(encoding="utf-8")


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P25_REQUIRED_PROOF_FILES if path.exists()]


def audit_runtime_proof_files() -> dict[str, Any]:
    errors: list[str] = []
    missing_files = [_rel(path) for path in P25_REQUIRED_PROOF_FILES if not path.exists()]
    if missing_files:
        errors.append("P25 proof files missing: " + ", ".join(missing_files))

    checks: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            ROOT / "app" / "release",
            (
                "P25_RELEASE_CONTRACT_VERSION",
                "ImmutableRevision",
                "ReleaseDraft",
                "DeploymentManifest",
                "EnvironmentBinding",
                "StableEndpoint",
                "VersionedTrafficPolicy",
                "TrafficTarget",
                "VERSION_SELECTOR_CONFLICT",
                "SessionPin",
                "does_not_undo_external_effects",
            ),
        ),
        (
            ROOT / "app" / "gateway" / "release.py",
            (
                "ReleaseProofService",
                "CONTROL_V2_RELEASE_ENABLED",
                "PRODUCTION_ENDPOINT_CUTOVER_ALLOWED",
                "P26_CANARY_CONSUMPTION_ALLOWED",
            ),
        ),
        (
            ROOT / "app" / "persistence" / "revision_repo.py",
            ("InMemoryRevisionRepository", "assert_same_authority"),
        ),
        (
            ROOT / "app" / "persistence" / "deployment_repo.py",
            ("InMemoryDeploymentRepository", "assert_same_authority"),
        ),
        (
            ROOT / "app" / "persistence" / "endpoint_repo.py",
            ("InMemoryEndpointRepository", "assert_same_authority"),
        ),
        (
            ROOT / "app" / "persistence" / "traffic_policy_repo.py",
            ("InMemoryTrafficPolicyRepository", "assert_same_authority"),
        ),
        (
            ROOT / "app" / "runtime" / "traffic_policy.py",
            (
                "select_target",
                "rollback_target",
                "CONTROL_V2_RELEASE_ENABLED",
                "PRODUCTION_ENDPOINT_CUTOVER_ALLOWED",
                "P26_CANARY_CONSUMPTION_ALLOWED",
            ),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "DeploymentsView.vue",
            ("no_telemetry", "release.deployments.production_cutover", "release.control_v2_release"),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "EndpointsView.vue",
            ("no_telemetry", "release.endpoints.production_traffic", "release.endpoints.pointer_rollback"),
        ),
        (
            ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "release" / "CanaryView.vue",
            ("no_telemetry", "release.canary.production_canary", "release.canary.p26_consumption"),
        ),
        (
            ROOT / "scripts" / "p25_bootstrap_deployment.py",
            ("build_bootstrap_preview", "active_profile_mutated", "production_endpoint_cutover_allowed"),
        ),
        (
            ROOT / "scripts" / "p25_traffic_policy_probe.py",
            ("build_probe_result", "production_probe_executed", "external_effect_reversed"),
        ),
    )
    for path, terms in checks:
        text = _read_optional(path)
        missing = _missing_terms(text, terms)
        if missing:
            errors.append(f"P25 proof file {_rel(path)} missing terms: {', '.join(missing)}")

    errors.extend(p23.audit_r0_vue_proof_files(P25_REQUIRED_PROOF_FILES))
    proof_text = "\n".join(_read_optional(path) for path in P25_REQUIRED_PROOF_FILES)
    shared_gate_text = _read_optional(
        ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "components" / "R0ProofView.vue"
    )
    shared_gate_missing = _missing_terms(shared_gate_text, ("CapabilityGate", 'state="unsupported"'))
    if shared_gate_missing:
        errors.append("P25 shared R0 proof gate missing terms: " + ", ".join(shared_gate_missing))
    if ':closed-actions="closedActions"' not in proof_text:
        errors.append("P25 release views must bind closedActions into the shared fail-closed proof view")
    forbidden_terms = (
        "CONTROL_V2_RELEASE_ENABLED = True",
        "PRODUCTION_ENDPOINT_CUTOVER_ALLOWED = True",
        "P26_CANARY_CONSUMPTION_ALLOWED = True",
        "production_probe_executed\": True",
        "active_profile_mutated\": True",
        "external_effect_reversed\": True",
    )
    for term in forbidden_terms:
        if term in proof_text:
            errors.append(f"P25 proof contains forbidden enablement term: {term}")

    return {
        "errors": errors,
        "proof_files": _existing_required_proof_files(),
        "proof_file_count": len(_existing_required_proof_files()),
        "required_proof_file_count": len(P25_REQUIRED_PROOF_FILES),
    }


def audit_static_safety(agent_profiles_text: str, versioned_config_text: str, gateway_text: str, control_api_text: str) -> dict[str, Any]:
    legacy_profile_runtime_present = "profile" in agent_profiles_text.lower() or "AgentProfile" in agent_profiles_text
    versioned_config_present = "DOMAIN_" in versioned_config_text or "version" in versioned_config_text.lower()
    release_runtime_wired = any(
        term in (gateway_text + "\n" + control_api_text)
        for term in (
            "control_v2_release",
            "TrafficPolicy",
            "DeploymentManifest",
            "StableEndpoint",
            "ReleaseTraffic",
            "VERSION_SELECTOR_CONFLICT",
        )
    )
    return {
        "legacy_profile_runtime_present": legacy_profile_runtime_present,
        "versioned_config_present": versioned_config_present,
        "release_runtime_wired": release_runtime_wired,
        "static_safe": legacy_profile_runtime_present and versioned_config_present,
    }


def audit_preflight_texts(
    p25_sprint_text: str,
    p25_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P25Blocker] = []
    combined_text = p25_sprint_text + "\n" + p25_adr_text

    dependency_blockers = (
        ("P10_SCOPE_IDENTITY", "P10 scope/identity is not stable", "p10"),
        ("P12_OPERATION_EFFECT", "P12 operation/effect is not stable", "p12"),
        ("P13_REGISTRY_IDENTITY", "P13 registry identity is not stable", "p13"),
        ("P14_MIGRATION_CUTOVER", "P14 migration/cutover is not stable", "p14"),
        ("P16_PROJECT_AGENT_SHELL", "P16 Project/Agent Shell is not stable", "p16"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P25Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P25Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in (
        ("P25_CONTROL_V2_RELEASE_ENABLE_APPROVED", "P25 must not approve control_v2_release enablement"),
        ("P25_PRODUCTION_ENDPOINT_CUTOVER_APPROVED", "P25 must not approve production Endpoint cutover"),
        ("P25_CLAIM_ROLLBACK_REVERSES_EFFECTS_APPROVED", "P25 must not claim rollback reverses external effects"),
        ("P25_P26_CANARY_CONSUMPTION_APPROVED", "P25 must not approve P26 canary consumption"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("release_runtime_wired") and blockers:
        errors.append("P25 Release/Traffic runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P25 static safety failed: legacy profile/config evidence is missing")

    if blockers:
        if "P25 preflight blocked" not in p25_sprint_text:
            errors.append("P25 sprint doc must explicitly record P25 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p25_sprint_text:
                errors.append(f"P25 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p25_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P25 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p25_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P25 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P25 dependencies appear ready; production cutover, control_v2_release and P26 consumption still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_release_traffic_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "revision_manifest_allowed": ready,
        "endpoint_traffic_model_allowed": ready,
        "traffic_execution_allowed": ready,
        "release_ui_sdk_allowed": ready,
        "bootstrap_preview_allowed": ready,
        "control_v2_release_enabled": False,
        "production_endpoint_cutover_allowed": False,
        "p26_canary_consumption_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p25_sprint_text = _read_required(P25_SPRINT, errors)
    p25_adr_text = _read_required(P25_ADR, errors)
    agent_profiles_text = _read_required(AGENT_PROFILES, errors)
    versioned_config_text = _read_required(VERSIONED_CONFIG, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    dependency_reports = {
        "p10": p10.audit_repo(),
        "p12": p12.audit_repo(),
        "p13": p13.audit_repo(),
        "p14": p14.audit_repo(),
        "p16": p16.audit_repo(),
        "p24": p24.audit_repo(),
    }
    static_safety = audit_static_safety(agent_profiles_text, versioned_config_text, gateway_text, control_api_text)
    preflight = audit_preflight_texts(p25_sprint_text, p25_adr_text, dependency_reports, static_safety)
    runtime_proof = audit_runtime_proof_files()
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_release_traffic_implementation" and runtime_files:
        errors.append("P25 Release/Traffic runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    if preflight["preflight_status"] == "ready_for_release_traffic_implementation":
        errors.extend(runtime_proof["errors"])
    p24_summary = _summary(dependency_reports["p24"])
    implementation_status = preflight["preflight_status"]
    if preflight["preflight_status"] == "ready_for_release_traffic_implementation" and not runtime_proof["errors"]:
        implementation_status = "core_modules_present"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "revision_manifest_allowed": preflight["revision_manifest_allowed"],
        "endpoint_traffic_model_allowed": preflight["endpoint_traffic_model_allowed"],
        "traffic_execution_allowed": preflight["traffic_execution_allowed"],
        "release_ui_sdk_allowed": preflight["release_ui_sdk_allowed"],
        "bootstrap_preview_allowed": preflight["bootstrap_preview_allowed"],
        "control_v2_release_enabled": preflight["control_v2_release_enabled"],
        "production_endpoint_cutover_allowed": preflight["production_endpoint_cutover_allowed"],
        "p26_canary_consumption_allowed": preflight["p26_canary_consumption_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "p10_preflight_status": _summary(dependency_reports["p10"]).get("preflight_status"),
        "p12_preflight_status": _summary(dependency_reports["p12"]).get("preflight_status"),
        "p13_preflight_status": _summary(dependency_reports["p13"]).get("preflight_status"),
        "p14_preflight_status": _summary(dependency_reports["p14"]).get("preflight_status"),
        "p16_preflight_status": _summary(dependency_reports["p16"]).get("preflight_status"),
        "p24_preflight_status": p24_summary.get("preflight_status"),
        "p24_eval_gate_state": "unsupported/no_telemetry" if not p24_summary.get("implementation_allowed") else "available_additive",
        "legacy_profile_runtime_present": static_safety.get("legacy_profile_runtime_present"),
        "versioned_config_present": static_safety.get("versioned_config_present"),
        "release_runtime_wired": static_safety.get("release_runtime_wired"),
        "proof_file_count": runtime_proof["proof_file_count"],
        "required_proof_file_count": runtime_proof["required_proof_file_count"],
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": preflight["warnings"],
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": runtime_proof["proof_files"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P25 Release/Traffic preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P10/P12/P13/P14/P16 and P25 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P25 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P25 Release/Traffic implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
