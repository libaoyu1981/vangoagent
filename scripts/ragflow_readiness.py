from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.rag.provider import build_metadata_condition
from app.rag.ragflow import RagFlowConfig, RagFlowProviderAdapter
from app.rag.readiness import REQUIRED_METADATA_KEYS, assess_ragflow_readiness
from vango_harness.config import load_config
from vango_harness.context import Identity, RunContext


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a sanitized RAGFlow P1-0 readiness assessment.")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--live", action="store_true", help="Call live RAGFlow health/retrieval if configured.")
    parser.add_argument("--query", default="P1-0 readiness retrieval probe")
    parser.add_argument("--knowledge-id", default="")
    parser.add_argument("--tenant-id", default="tenant-a")
    parser.add_argument("--project", default="biao")
    parser.add_argument("--profile-key", default="biao")
    parser.add_argument("--rag-eval-passed", action="store_true")
    parser.add_argument("--p0-regression-passed", action="store_true")
    parser.add_argument("--secret-leak-count", type=int, default=0)
    parser.add_argument("--acl-leak-count", type=int, default=0)
    parser.add_argument("--force-downgrade-reason", default="")
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    cfg = load_config(
        args.config,
        required=[
            "biao.pg_dsn",
            "security.rbac_model",
            "security.rbac_policy",
            "security.audit_db",
            "yudao.base_url",
            "sessions.db",
        ],
    )
    live_health = None
    live_retrieval = None
    if args.live:
        live_health, live_retrieval = asyncio.run(_run_live(cfg, args))

    report = assess_ragflow_readiness(
        cfg,
        live_health=live_health,
        live_retrieval=live_retrieval,
        rag_eval_passed=args.rag_eval_passed,
        p0_regression_passed=args.p0_regression_passed,
        secret_leak_count=args.secret_leak_count,
        acl_leak_count=args.acl_leak_count,
        force_downgrade_reason=args.force_downgrade_reason,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


async def _run_live(cfg: dict[str, Any], args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any] | None]:
    rag = dict(cfg.get("rag") or {})
    rf_cfg = RagFlowConfig.from_config(rag.get("ragflow"))
    adapter = RagFlowProviderAdapter(rf_cfg)
    health = await adapter.health()
    health = {"status": health.get("status"), "ok": health.get("status") == "ok", "components": _component_status(health)}

    mapping = _select_mapping(rag, args.knowledge_id)
    if mapping is None:
        return health, {"status": "skipped", "ok": False, "reason": "enabled_knowledge_mapping_missing"}
    if health.get("ok") is not True:
        return health, {"status": "skipped", "ok": False, "reason": "health_not_ok"}

    ctx = RunContext(
        run_id="ragflow-readiness",
        thread_id="ragflow-readiness",
        tenant_id=args.tenant_id,
        identity=Identity(user_id="readiness", attrs={"data_scope": "ALL"}),
        project=args.project,
    )
    ctx.state["agent_profile"] = args.profile_key
    condition = build_metadata_condition(ctx, mapping)
    try:
        result = await adapter.retrieve(
            request=_retrieve_request(args.query, mapping, condition),
            ctx=ctx,
        )
    except Exception as exc:
        return health, {"status": "error", "ok": False, "reason": type(exc).__name__, "detail": str(exc)[:160]}
    metadata_coverage = _metadata_coverage(result.chunks)
    ok = result.candidate_count > 0 and metadata_coverage["missing_required_chunks"] == 0
    return health, {
        "status": "ok" if ok else "failed",
        "ok": ok,
        "candidate_count": result.candidate_count,
        "returned_count": len(result.chunks),
        "metadata_coverage": metadata_coverage,
        "provider": result.provider,
    }


def _retrieve_request(query: str, mapping, condition: dict[str, Any]):
    from app.rag.provider import RagRetrieveRequest

    return RagRetrieveRequest(
        query=query,
        knowledge_ids=(mapping.knowledge_id,),
        knowledge_mappings=(mapping,),
        top_k=5,
        score_threshold=0.0,
        metadata_filter=condition,
    )


def _select_mapping(rag: dict[str, Any], knowledge_id: str):
    from app.rag.provider import mapping_from_config

    knowledge = dict(rag.get("knowledge") or {})
    candidates = []
    for key, raw in knowledge.items():
        if not isinstance(raw, dict) or not bool(raw.get("enabled", True)):
            continue
        if knowledge_id and key != knowledge_id:
            continue
        candidates.append(mapping_from_config(str(key), raw))
    return candidates[0] if candidates else None


def _metadata_coverage(chunks) -> dict[str, Any]:
    missing_count = 0
    total = 0
    for chunk in chunks:
        total += 1
        metadata = getattr(chunk, "metadata", {}) or {}
        missing = [key for key in REQUIRED_METADATA_KEYS if key not in metadata]
        if missing:
            missing_count += 1
    return {
        "chunk_count": total,
        "missing_required_chunks": missing_count,
        "required_metadata_keys": list(REQUIRED_METADATA_KEYS),
    }


def _component_status(health: dict[str, Any]) -> dict[str, Any]:
    return {key: health.get(key) for key in ("db", "redis", "doc_engine", "storage") if key in health}


if __name__ == "__main__":
    raise SystemExit(main())
