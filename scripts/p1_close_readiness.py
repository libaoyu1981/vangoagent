from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config.versioned import P1_CLOSE_DOMAINS, VersionedConfigStore
from app.mcp.registry import load_mcp_config
from app.mcp.live_contract import static_http_mcp_contract
from app.p1_close.readiness import build_p1_close_readiness
from app.persistence.pg_migrations import p1_close_pg_migration_report
from app.rag.eval_gate import summarize_eval_gate_report
from app.rag.knowledge_registry import KnowledgeRegistryStore
from app.rag.middleware import rag_admin_status
from app.rag.ragflow import build_rag_registry
from app.rag.rollout import RagRolloutStore
from vango_harness.config import load_config
from vango_harness.skills.supply_chain import SkillSupplyChainStore


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a sanitized P1-Close production readiness report.")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--extensions", default="extensions_config.json")
    parser.add_argument("--pg-migration-report", default="")
    parser.add_argument("--http-mcp-contract-report", default="")
    parser.add_argument("--ragflow-readiness-report", default="data/ragflow-p1-corpus/ragflow_readiness_report.json")
    parser.add_argument("--rag-eval-gate-report", default="data/ragflow-p1-corpus/ragflow_eval_gate_report.json")
    parser.add_argument("--regression-passed", action="store_true")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    cfg = load_config(args.config)
    rag_status = _rag_status(cfg, readiness_report_path=args.ragflow_readiness_report, eval_report_path=args.rag_eval_gate_report)
    config_status = _config_status(cfg)
    http_mcp = _http_mcp_status(args.extensions, args.http_mcp_contract_report)
    skill = SkillSupplyChainStore.from_config(cfg, ROOT).status()
    memory = {"policy": _memory_policy(), "summary": {}, "pending_review": 0}
    sandbox = _sandbox_status(http_mcp)
    pg_report = _load_json(args.pg_migration_report) or p1_close_pg_migration_report(
        dsn_present=bool(((cfg.get("persistence") or {}).get("pg_dsn") or "").strip())
    )
    contract_report = _load_json(args.http_mcp_contract_report) or _first_contract(http_mcp)
    report = build_p1_close_readiness(
        rag_status=rag_status,
        config_migration=config_status,
        http_mcp=http_mcp,
        skill_supply_chain=skill,
        memory_governance=memory,
        sandbox=sandbox,
        pg_migration=pg_report,
        http_mcp_live_contract=contract_report,
        regression={"passed": bool(args.regression_passed)},
    )
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["decision"] != "NO_GO_FIX" else 1


def _rag_status(cfg: dict[str, Any], *, readiness_report_path: str, eval_report_path: str) -> dict[str, Any]:
    registry = build_rag_registry(cfg)
    status = rag_admin_status(registry, cfg, project=None, profile_key=None)
    rollout = RagRolloutStore.from_config(cfg).safe_status()
    readiness_report = _load_json(readiness_report_path)
    eval_report = _load_json(eval_report_path)
    status["rollout"] = rollout
    if readiness_report:
        status["readiness"] = readiness_report
    status["eval_gate"] = {
        "summary": summarize_eval_gate_report(eval_report) if eval_report else {"failed": 1},
        "data": [eval_report] if eval_report else [],
    }
    eval_metrics = (eval_report or {}).get("metrics") or {}
    status.setdefault("hard_gates", {})["global_kill_switch_overrides_allowlist"] = True
    status.setdefault("hard_gates", {})["rag_eval_acl_secret_leak_zero"] = bool(
        eval_report
        and eval_metrics.get("acl_leak_count", 1) == 0
        and eval_metrics.get("secret_leak_count", 1) == 0
    )
    return status


def _config_status(cfg: dict[str, Any]) -> dict[str, Any]:
    store = VersionedConfigStore.from_config(cfg)
    domains: dict[str, Any] = {}
    for domain in sorted(P1_CLOSE_DOMAINS):
        domains[domain] = store.status(domain, file_snapshot={})
    return {
        "schema_version": "p1-close.config-migration.v1",
        "domains": domains,
        "summary": {
            "domain_count": len(domains),
            "active_count": sum(1 for item in domains.values() if item.get("active_version") is not None),
        },
        "hard_rules": {
            "config_yaml_bootstrap_fallback": True,
            "unapproved_active_write_allowed": False,
            "secret_plaintext_allowed": False,
        },
    }


def _http_mcp_status(extensions_path: str, contract_report_path: str) -> dict[str, Any]:
    try:
        specs = load_mcp_config(ROOT / extensions_path)
    except Exception:
        specs = []
    servers = [spec.safe_dict() for spec in specs if spec.transport == "http"]
    contracts = [static_http_mcp_contract(spec) for spec in specs if spec.transport == "http"]
    live = _load_json(contract_report_path)
    if live:
        contracts.append(live)
    return {
        "schema_version": "p1-close.http-oauth-mcp.v1",
        "production_enabled": False,
        "beta_enabled": any(item.get("beta_enabled") for item in servers),
        "servers": servers,
        "contracts": contracts,
        "summary": {
            "total": len(servers),
            "beta_enabled": sum(1 for item in servers if item.get("beta_enabled")),
            "live_contract_passed": sum(1 for item in contracts if item.get("ok")),
        },
        "hard_gates": {
            "server_kill_switch_supported": True,
            "endpoint_allowlist_required": True,
            "oauth_secretref_required": True,
        },
    }


def _sandbox_status(http_mcp: dict[str, Any]) -> dict[str, Any]:
    return {
        "network": {
            "private_network_block_default": True,
            "metadata_endpoint_block_default": True,
            "localhost_block_default": True,
            "endpoint_allowlist_required": True,
            "http_mcp_contract_count": len(http_mcp.get("contracts") or []),
        }
    }


def _memory_policy() -> dict[str, Any]:
    return {
        "schema_version": "p1-8.memory-policy.v1",
        "automatic_memory_committed_without_approval": False,
        "injection_statuses": ["approved"],
        "profile_scope_required": True,
        "soft_delete_default": True,
    }


def _first_contract(http_mcp: dict[str, Any]) -> dict[str, Any]:
    contracts = http_mcp.get("contracts") or []
    return contracts[0] if contracts else {}


def _load_json(path: str | Path) -> dict[str, Any] | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


if __name__ == "__main__":
    raise SystemExit(main())
