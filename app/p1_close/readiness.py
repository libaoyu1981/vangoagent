from __future__ import annotations

from typing import Any

P1_CLOSE_SCHEMA_VERSION = "p1-close.readiness.v1"
DECISION_GO_PROD_LIMITED = "GO_PROD_LIMITED"
DECISION_GO_GRAY_ONLY = "GO_GRAY_ONLY"
DECISION_NO_GO_FIX = "NO_GO_FIX"


def build_p1_close_readiness(
    *,
    rag_status: dict[str, Any],
    config_migration: dict[str, Any],
    http_mcp: dict[str, Any],
    skill_supply_chain: dict[str, Any],
    memory_governance: dict[str, Any],
    sandbox: dict[str, Any],
    pg_migration: dict[str, Any] | None = None,
    http_mcp_live_contract: dict[str, Any] | None = None,
    regression: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the P1 close production readiness matrix.

    The function is intentionally conservative. Missing production evidence
    yields ``GO_GRAY_ONLY`` rather than silently opening production.
    """
    pg_migration = dict(pg_migration or {})
    http_mcp_live_contract = dict(http_mcp_live_contract or {})
    regression = dict(regression or {})

    eval_summary = (rag_status.get("eval_gate") or {}).get("summary") or {}
    gates = {
        "p0_p1_regression_passed": bool(regression.get("passed", False)),
        "ragflow_readiness_go_gray": (rag_status.get("readiness") or {}).get("decision") in {"GO_GRAY", DECISION_GO_PROD_LIMITED},
        "rag_eval_gate_passed": bool(
            eval_summary.get("passed") is True
            or eval_summary.get("failed") == 0
            or eval_summary.get("failed_gates") == []
        ),
        "rag_acl_secret_leak_zero": bool((rag_status.get("hard_gates") or {}).get("rag_eval_acl_secret_leak_zero", False)),
        "config_versioned_domains_expanded": _domain_coverage_ok(config_migration),
        "config_unapproved_active_blocked": bool((config_migration.get("hard_rules") or {}).get("unapproved_active_write_allowed") is False),
        "http_mcp_production_closed": bool(http_mcp.get("production_enabled") is False),
        "http_mcp_live_contract_passed": bool(http_mcp_live_contract.get("ok", False)),
        "skill_auto_install_closed": bool(skill_supply_chain.get("community_auto_install_open") is False),
        "auto_skill_learning_closed": bool(skill_supply_chain.get("auto_skill_learning_open") is False),
        "memory_auto_commit_closed": bool((memory_governance.get("policy") or {}).get("automatic_memory_committed_without_approval") is False),
        "sandbox_private_metadata_default_block": bool(
            (sandbox.get("network") or {}).get("private_network_block_default")
            and (sandbox.get("network") or {}).get("metadata_endpoint_block_default")
            and (sandbox.get("network") or {}).get("localhost_block_default")
        ),
        "pg_migration_verified": bool(pg_migration.get("verified", False)),
        "global_kill_switch_coverage_declared": _kill_switch_coverage_ok(rag_status, http_mcp, skill_supply_chain, memory_governance),
    }
    hard_failures = [
        key
        for key in (
            "rag_acl_secret_leak_zero",
            "config_unapproved_active_blocked",
            "http_mcp_production_closed",
            "skill_auto_install_closed",
            "auto_skill_learning_closed",
            "memory_auto_commit_closed",
            "sandbox_private_metadata_default_block",
        )
        if not gates.get(key)
    ]
    evidence_gaps = [key for key, value in gates.items() if not value and key not in hard_failures]
    if hard_failures:
        decision = DECISION_NO_GO_FIX
    elif evidence_gaps:
        decision = DECISION_GO_GRAY_ONLY
    else:
        decision = DECISION_GO_PROD_LIMITED

    return {
        "schema_version": P1_CLOSE_SCHEMA_VERSION,
        "decision": decision,
        "decision_reason": _decision_reason(decision, hard_failures, evidence_gaps),
        "failed_gates": hard_failures + evidence_gaps,
        "hard_failures": hard_failures,
        "evidence_gaps": evidence_gaps,
        "gates": gates,
        "matrix": {
            "ragflow": _matrix_row("RAGFlow", gates["ragflow_readiness_go_gray"] and gates["rag_eval_gate_passed"], rag_status.get("readiness")),
            "config": _matrix_row("Versioned Config", gates["config_versioned_domains_expanded"], config_migration.get("summary")),
            "http_mcp": _matrix_row("HTTP MCP Beta", gates["http_mcp_live_contract_passed"], http_mcp_live_contract or http_mcp.get("summary")),
            "skill_supply_chain": _matrix_row("Skill Supply Chain", gates["skill_auto_install_closed"], skill_supply_chain),
            "memory": _matrix_row("Memory Governance", gates["memory_auto_commit_closed"], memory_governance.get("summary")),
            "sandbox": _matrix_row("Sandbox/SSRF", gates["sandbox_private_metadata_default_block"], sandbox.get("network")),
            "pg_migration": _matrix_row("PostgreSQL Migration", gates["pg_migration_verified"], pg_migration),
            "regression": _matrix_row("P0/P1 Regression", gates["p0_p1_regression_passed"], regression),
        },
        "limited_production_allowed": decision == DECISION_GO_PROD_LIMITED,
        "gray_or_beta_only": decision == DECISION_GO_GRAY_ONLY,
        "no_go_fix_required": decision == DECISION_NO_GO_FIX,
    }


def _domain_coverage_ok(config_migration: dict[str, Any]) -> bool:
    domains = set((config_migration.get("domains") or {}).keys())
    required = {
        "rag.knowledge",
        "rag.rollout",
        "rag.eval_thresholds",
        "http_mcp.beta_servers",
        "skill.supply_chain_policy",
        "sandbox.network_exceptions",
        "memory.policy",
    }
    return required.issubset(domains)


def _kill_switch_coverage_ok(
    rag_status: dict[str, Any],
    http_mcp: dict[str, Any],
    skill_supply_chain: dict[str, Any],
    memory_governance: dict[str, Any],
) -> bool:
    return bool(
        (rag_status.get("hard_gates") or {}).get("global_kill_switch_overrides_allowlist")
        and (http_mcp.get("hard_gates") or {}).get("server_kill_switch_supported")
        and skill_supply_chain.get("requires_proposal_approval") is True
        and (memory_governance.get("policy") or {}).get("injection_statuses") == ["approved"]
    )


def _matrix_row(name: str, ok: bool, evidence: Any) -> dict[str, Any]:
    return {
        "name": name,
        "ok": bool(ok),
        "status": "passed" if ok else "blocked_or_pending_evidence",
        "evidence": evidence or {},
    }


def _decision_reason(decision: str, hard_failures: list[str], evidence_gaps: list[str]) -> str:
    if decision == DECISION_GO_PROD_LIMITED:
        return "all_p1_close_gates_passed"
    if hard_failures:
        return "hard_failures: " + ", ".join(hard_failures)
    return "evidence_gaps: " + ", ".join(evidence_gaps)
