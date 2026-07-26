"""P24 Dataset/Experiment/Evaluator preflight gate.

This script is read-only. It prevents online judge runtime, production
sampling and Release Gate enforcement while allowing P24-R0 local/fixture
Dataset, Experiment, Evaluator, Annotation, Online Monitor and Release Gate
model proof after predecessor gates and P24 approvals are ready.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import scripts.audit_p13_registry_identity as p13
import scripts.audit_p18_telemetry as p18
import scripts.audit_p19_telemetry_consumer as p19
import scripts.audit_p20_rollup_retention_backup as p20
import scripts.audit_p21_overview_read_model as p21
import scripts.audit_p22_trace_query_workbench as p22
import scripts.audit_p23_alert_incident as p23


ROOT = Path(__file__).resolve().parents[1]
P24_ADR = ROOT / "docs" / "security" / "superagent-control-plane-v2-p24-evaluation-adr-2026-07-12.md"
P24_SPRINT = ROOT / "docs" / "sprints" / "sprint-59-cpv2-p24-evaluation-models.md"
RAG_EVAL_GATE = ROOT / "app" / "rag" / "eval_gate.py"
GATEWAY_MAIN = ROOT / "app" / "gateway" / "main.py"
EVIDENCE_MODULE = ROOT / "app" / "observability" / "evidence.py"
CONTROL_API = ROOT / "web" / "apps" / "web-antd" / "src" / "api" / "superagent" / "control.ts"

P24_RUNTIME_CANDIDATE_FILES = (
    ROOT / "app" / "evaluation",
    ROOT / "app" / "persistence" / "evaluation_repo.py",
    ROOT / "app" / "persistence" / "dataset_repo.py",
    ROOT / "app" / "persistence" / "experiment_repo.py",
    ROOT / "app" / "persistence" / "annotation_repo.py",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "evaluate" / "DatasetsView.vue",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "evaluate" / "ExperimentsView.vue",
    ROOT / "web" / "apps" / "web-antd" / "src" / "views" / "superagent" / "control-v2" / "views" / "project" / "evaluate" / "OnlineEvaluatorsView.vue",
    ROOT / "scripts" / "p24_online_eval_worker.py",
    ROOT / "scripts" / "p24_release_gate_eval.py",
)
P24_REQUIRED_PROOF_FILES = P24_RUNTIME_CANDIDATE_FILES

REQUIRED_APPROVAL_MARKERS = (
    (
        "P24_B04_EVALUATION_OWNER_ONCALL_BUDGET_RETENTION_APPROVED",
        "P24_B04_EVALUATION_OWNER_ONCALL_BUDGET_RETENTION",
        "B-04 Evaluation owner/on-call/budget/retention is not approved",
    ),
    (
        "P24_EVALUATION_ADR_APPROVED",
        "P24_EVALUATION_ADR",
        "Evaluation ADR is not approved",
    ),
    (
        "P24_DATASET_PROVENANCE_POLICY_APPROVED",
        "P24_DATASET_PROVENANCE_POLICY",
        "Dataset provenance policy is not approved",
    ),
    (
        "P24_EVALUATOR_VERSION_SCORE_POLICY_APPROVED",
        "P24_EVALUATOR_VERSION_SCORE_POLICY",
        "Evaluator version and score policy is not approved",
    ),
    (
        "P24_ANNOTATION_QUEUE_POLICY_APPROVED",
        "P24_ANNOTATION_QUEUE_POLICY",
        "Annotation Queue policy is not approved",
    ),
    (
        "P24_ONLINE_MONITOR_BUDGET_POLICY_APPROVED",
        "P24_ONLINE_MONITOR_BUDGET_POLICY",
        "Online Monitor sampling/budget policy is not approved",
    ),
    (
        "P24_RELEASE_GATE_CONTRACT_APPROVED",
        "P24_RELEASE_GATE_CONTRACT",
        "Release Gate evidence contract is not approved",
    ),
)

REQUIRED_STOP_LINES = (
    "Do not create or wire CPv2 Dataset/Experiment/Evaluator runtime while prerequisites are blocked.",
    "Do not enable online evaluator, online judge, production sampling or monitor writes.",
    "Do not enforce Release Gate or trigger deployment from P24.",
    "Do not create Annotation Queue write/claim runtime while blocked.",
    "Do not copy prompt/response/tool args/RAG chunk/IM/PII/secret/internal path into metrics, logs, URLs or uncontrolled stores.",
    "Do not display no samples/no permission/failure as 0.",
    "Do not add bad Trace to Dataset without P22 scope-safe trace context, P05 reveal controls, capability and audit.",
    "Do not store content body outside controlled content_ref with classification/retention/consent.",
    "Do not import retired external Eval assets without checksum/reconciliation and controlled content boundary.",
    "Do not wire P26 release/deployment consumption from P24.",
)
REQUIRED_ADR_TERMS = (
    "Dataset",
    "Example",
    "stable ID",
    "version",
    "provenance",
    "source Trace",
    "Incident",
    "manual",
    "import",
    "scope",
    "classification",
    "digest",
    "content_ref",
    "consent",
    "retention",
    "capability",
    "audit",
    "Experiment",
    "candidate Revision",
    "baseline Revision",
    "dataset version",
    "evaluator versions",
    "runtime/environment snapshot",
    "seed",
    "config",
    "checksum",
    "reproducible",
    "code evaluator",
    "rule evaluator",
    "LLM-as-judge",
    "human evaluator",
    "input policy",
    "output schema",
    "threshold",
    "cost",
    "task success",
    "tool selection",
    "argument correctness",
    "groundedness",
    "citation",
    "no-answer",
    "safety",
    "latency",
    "sample_count",
    "denominator",
    "coverage",
    "confidence interval",
    "Annotation Queue",
    "claim",
    "TTL",
    "pairwise",
    "conflict",
    "SoD",
    "Online Monitor",
    "endpoint",
    "revision",
    "daily/monthly token budget",
    "currency budget",
    "sampling cap",
    "degrade",
    "kill policy",
    "Release Gate",
    "evidence",
    "decision input",
    "override",
    "reason",
    "ticket",
)
REQUIRED_SPRINT_TERMS = (
    "P24 preflight blocked",
    "P13 Agent/Revision identity",
    "P18 Telemetry",
    "P19 UsageFact",
    "P20 Rollup",
    "P21 Read Model",
    "P22 Trace Workbench",
    "P23 Alert/Incident",
    "B-04 Evaluation owner/on-call/budget/retention",
    "Dataset/Experiment core",
    "Evaluator/Annotation",
    "Online Monitor/Release Gate",
    "online evaluator default off",
    "no samples/no permission/failure",
    "bad Trace to Dataset <=2 primary interactions",
    "P26",
)


@dataclass(frozen=True)
class P24Blocker:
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
    return [_rel(path) for path in P24_RUNTIME_CANDIDATE_FILES if path.exists()]


def _existing_required_proof_files() -> list[str]:
    return [_rel(path) for path in P24_REQUIRED_PROOF_FILES if path.exists()]


def _audit_runtime_proof_files() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    required_terms = {
        ROOT / "app" / "evaluation": ("dataset.py", "experiment.py", "evaluator.py", "annotation.py", "online_monitor.py", "release_gate.py"),
        ROOT / "app" / "persistence" / "evaluation_repo.py": ("InMemoryEvaluationRepository", "EvaluatorDefinition"),
        ROOT / "app" / "persistence" / "dataset_repo.py": ("InMemoryDatasetRepository", "assert_same_authority"),
        ROOT / "app" / "persistence" / "experiment_repo.py": ("InMemoryExperimentRepository", "assert_same_authority"),
        ROOT / "app" / "persistence" / "annotation_repo.py": ("InMemoryAnnotationRepository", "assert_same_authority"),
        ROOT
        / "web"
        / "apps"
        / "web-antd"
        / "src"
        / "views"
        / "superagent"
        / "control-v2"
        / "views"
        / "project"
        / "evaluate"
        / "DatasetsView.vue": (
            "annotationWriteEnabled = false",
            "contentIncluded = false",
            "evaluate.datasets.annotation_write",
        ),
        ROOT
        / "web"
        / "apps"
        / "web-antd"
        / "src"
        / "views"
        / "superagent"
        / "control-v2"
        / "views"
        / "project"
        / "evaluate"
        / "ExperimentsView.vue": (
            "productionSamplingAllowed = false",
            "releaseGateEnforcementAllowed = false",
            "evaluate.experiments.production_sampling",
            "evaluate.experiments.release_gate_enforcement",
        ),
        ROOT
        / "web"
        / "apps"
        / "web-antd"
        / "src"
        / "views"
        / "superagent"
        / "control-v2"
        / "views"
        / "project"
        / "evaluate"
        / "OnlineEvaluatorsView.vue": (
            "onlineJudgeRuntimeAllowed = false",
            "productionSamplingAllowed = false",
            "releaseGateEnforcementAllowed = false",
            "evaluate.online_evaluators.judge_runtime",
            "evaluate.online_evaluators.production_sampling",
            "evaluate.online_evaluators.release_gate_enforcement",
        ),
        ROOT / "scripts" / "p24_online_eval_worker.py": (
            "Read-only P24 Online Monitor budget proof helper",
            "does not call an online judge",
            "production_sampling_enabled",
        ),
        ROOT / "scripts" / "p24_release_gate_eval.py": (
            "Read-only P24 Release Gate evidence helper",
            "does not enforce Release Gate",
            "decision_input",
        ),
    }
    for path, terms in required_terms.items():
        if not path.exists():
            continue
        if path.is_dir():
            child_names = {child.name for child in path.iterdir()}
            missing = [term for term in terms if term not in child_names]
            text = "\n".join(child.read_text(encoding="utf-8") for child in path.glob("*.py"))
        else:
            text = path.read_text(encoding="utf-8")
            missing = [term for term in terms if term not in text]
        if missing:
            errors.append(f"{_rel(path)} missing P24 proof terms: {', '.join(missing)}")
        if "app.gateway.main" in text:
            errors.append(f"{_rel(path)} must not depend on app.gateway.main")
    errors.extend(p23.audit_r0_vue_proof_files(P24_REQUIRED_PROOF_FILES))
    if len(_existing_required_proof_files()) != len(P24_REQUIRED_PROOF_FILES):
        warnings.append("P24 proof modules are not complete yet")
    return errors, warnings


def audit_static_safety(rag_eval_text: str, gateway_text: str, evidence_text: str, control_api_text: str) -> dict[str, Any]:
    legacy_rag_eval_present = "run_eval_gate" in rag_eval_text and "summarize_eval_gate_report" in rag_eval_text
    legacy_rag_eval_route_present = "/v1/admin/rag/eval/status" in gateway_text
    evidence_module_present = "Evidence" in evidence_text or "evidence" in evidence_text.lower()
    evaluation_runtime_wired = any(
        term in (gateway_text + "\n" + control_api_text)
        for term in (
            "control_v2_evaluation",
            "EvaluationDataset",
            "ExperimentRun",
            "AnnotationQueue",
            "OnlineMonitor",
            "ReleaseGateDecisionInput",
        )
    )
    return {
        "legacy_rag_eval_present": legacy_rag_eval_present,
        "legacy_rag_eval_route_present": legacy_rag_eval_route_present,
        "evidence_module_present": evidence_module_present,
        "evaluation_runtime_wired": evaluation_runtime_wired,
        "static_safe": legacy_rag_eval_present and legacy_rag_eval_route_present and evidence_module_present,
    }


def audit_preflight_texts(
    p24_sprint_text: str,
    p24_adr_text: str,
    dependency_reports: dict[str, dict[str, Any]],
    static_safety: dict[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    blockers: list[P24Blocker] = []
    combined_text = p24_sprint_text + "\n" + p24_adr_text

    dependency_blockers = (
        ("P13_AGENT_REVISION_IDENTITY", "P13 Agent/Revision identity is not stable", "p13"),
        ("P18_TELEMETRY", "P18 telemetry is not stable", "p18"),
        ("P19_USAGEFACT_CONSUMER", "P19 UsageFact consumer is not stable", "p19"),
        ("P20_ROLLUP_COST_RETENTION", "P20 rollup/cost/retention is not stable", "p20"),
        ("P21_READ_MODEL", "P21 Read Model is not stable", "p21"),
        ("P22_TRACE_WORKBENCH", "P22 Trace Workbench is not stable", "p22"),
        ("P23_ALERT_INCIDENT", "P23 Alert/Incident chain is not stable", "p23"),
    )
    for blocker_id, reason, key in dependency_blockers:
        report = dependency_reports[key]
        if not _implementation_allowed(report):
            blockers.append(
                P24Blocker(
                    id=blocker_id,
                    status=str(_summary(report).get("preflight_status", "unknown")),
                    reason=reason,
                )
            )

    for marker, blocker_id, reason in REQUIRED_APPROVAL_MARKERS:
        if not _approval_confirmed(combined_text, marker):
            blockers.append(P24Blocker(id=blocker_id, status="missing_signed_marker", reason=reason))

    for invalid_marker, message in (
        ("P24_ONLINE_JUDGE_ENABLE_APPROVED", "P24 must not approve online judge enablement"),
        ("P24_RELEASE_GATE_ENFORCEMENT_APPROVED", "P24 must not approve Release Gate enforcement"),
        ("P24_PRODUCTION_SAMPLING_APPROVED", "P24 must not approve production sampling"),
    ):
        if _approval_confirmed(combined_text, invalid_marker):
            errors.append(message)

    if static_safety.get("evaluation_runtime_wired") and blockers:
        errors.append("P24 Evaluation runtime appears wired while prerequisites are missing")
    if not static_safety.get("static_safe"):
        errors.append("P24 static safety failed: existing RAG eval/evidence references are missing")

    if blockers:
        if "P24 preflight blocked" not in p24_sprint_text:
            errors.append("P24 sprint doc must explicitly record P24 preflight blocked while prerequisites are missing")
        for stop_line in REQUIRED_STOP_LINES:
            if stop_line not in p24_sprint_text:
                errors.append(f"P24 sprint doc missing stop-line constraint: {stop_line}")
        missing_adr = _missing_terms(p24_adr_text, REQUIRED_ADR_TERMS)
        if missing_adr:
            errors.append(f"P24 ADR missing terms: {', '.join(missing_adr)}")
        missing_sprint = _missing_terms(p24_sprint_text, REQUIRED_SPRINT_TERMS)
        if missing_sprint:
            errors.append(f"P24 sprint doc missing terms: {', '.join(missing_sprint)}")
    else:
        warnings.append("P24 dependencies appear ready; online judge, production sampling and Release Gate enforcement still require separate approvals")

    ready = not blockers and not errors
    return {
        "errors": errors,
        "warnings": warnings,
        "blockers": [asdict(item) for item in blockers],
        "preflight_status": "ready_for_evaluation_model_implementation" if ready else "blocked_preflight_only",
        "implementation_allowed": ready,
        "dataset_core_allowed": ready,
        "experiment_core_allowed": ready,
        "evaluator_model_allowed": ready,
        "annotation_write_allowed": ready,
        "online_monitor_model_allowed": ready,
        "online_evaluator_runtime_allowed": False,
        "production_sampling_allowed": False,
        "release_gate_enforcement_allowed": False,
    }


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    p24_sprint_text = _read_required(P24_SPRINT, errors)
    p24_adr_text = _read_required(P24_ADR, errors)
    rag_eval_text = _read_required(RAG_EVAL_GATE, errors)
    gateway_text = _read_required(GATEWAY_MAIN, errors)
    evidence_text = _read_required(EVIDENCE_MODULE, errors)
    control_api_text = _read_required(CONTROL_API, errors)
    dependency_reports = {
        "p13": p13.audit_repo(),
        "p18": p18.audit_repo(),
        "p19": p19.audit_repo(),
        "p20": p20.audit_repo(),
        "p21": p21.audit_repo(),
        "p22": p22.audit_repo(),
        "p23": p23.audit_repo(),
    }
    static_safety = audit_static_safety(rag_eval_text, gateway_text, evidence_text, control_api_text)
    preflight = audit_preflight_texts(p24_sprint_text, p24_adr_text, dependency_reports, static_safety)
    errors.extend(preflight["errors"])
    runtime_files = _existing_runtime_files()
    if preflight["preflight_status"] != "ready_for_evaluation_model_implementation" and runtime_files:
        errors.append("P24 Evaluation runtime files exist while prerequisites are missing: " + ", ".join(runtime_files))
    proof_errors, proof_warnings = _audit_runtime_proof_files()
    errors.extend(proof_errors)
    warnings = list(preflight["warnings"]) + proof_warnings
    proof_files = _existing_required_proof_files()
    implementation_status = "preflight_only"
    if preflight["implementation_allowed"] and len(proof_files) == len(P24_REQUIRED_PROOF_FILES):
        implementation_status = "core_modules_present"
    summary = {
        "ok": not errors,
        "preflight_status": preflight["preflight_status"],
        "implementation_status": implementation_status,
        "implementation_allowed": preflight["implementation_allowed"],
        "dataset_core_allowed": preflight["dataset_core_allowed"],
        "experiment_core_allowed": preflight["experiment_core_allowed"],
        "evaluator_model_allowed": preflight["evaluator_model_allowed"],
        "annotation_write_allowed": preflight["annotation_write_allowed"],
        "online_monitor_model_allowed": preflight["online_monitor_model_allowed"],
        "online_evaluator_runtime_allowed": preflight["online_evaluator_runtime_allowed"],
        "production_sampling_allowed": preflight["production_sampling_allowed"],
        "release_gate_enforcement_allowed": preflight["release_gate_enforcement_allowed"],
        "blocker_count": len(preflight["blockers"]),
        "runtime_file_count": len(runtime_files),
        "proof_file_count": len(proof_files),
        "required_proof_file_count": len(P24_REQUIRED_PROOF_FILES),
        "p13_preflight_status": _summary(dependency_reports["p13"]).get("preflight_status"),
        "p18_preflight_status": _summary(dependency_reports["p18"]).get("preflight_status"),
        "p19_preflight_status": _summary(dependency_reports["p19"]).get("preflight_status"),
        "p20_preflight_status": _summary(dependency_reports["p20"]).get("preflight_status"),
        "p21_preflight_status": _summary(dependency_reports["p21"]).get("preflight_status"),
        "p22_preflight_status": _summary(dependency_reports["p22"]).get("preflight_status"),
        "p23_preflight_status": _summary(dependency_reports["p23"]).get("preflight_status"),
        "legacy_rag_eval_present": static_safety.get("legacy_rag_eval_present"),
        "legacy_rag_eval_route_present": static_safety.get("legacy_rag_eval_route_present"),
        "evidence_module_present": static_safety.get("evidence_module_present"),
        "evaluation_runtime_wired": static_safety.get("evaluation_runtime_wired"),
    }
    return {
        "summary": summary,
        "errors": errors,
        "warnings": warnings,
        "blockers": preflight["blockers"],
        "static_safety": static_safety,
        "runtime_files": runtime_files,
        "proof_files": proof_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P24 Evaluation model preflight state.")
    parser.add_argument("--check", action="store_true", help="fail if the current preflight state is inconsistent")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="fail unless P13/P18-P23 and P24 approvals allow implementation",
    )
    parser.add_argument("--json", action="store_true", help="emit the full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P24 preflight gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    if args.require_ready and not report["summary"]["implementation_allowed"]:
        print("P24 Evaluation implementation is not approved because prerequisites are not ready", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
