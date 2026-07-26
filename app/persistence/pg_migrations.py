from __future__ import annotations

import hashlib
import json
from typing import Any

from .pg_repo import P1_CLOSE_PG_MIGRATION_SQL, PG_SCHEMA_SQL, PgConnectionPool

P1_CLOSE_PG_REQUIRED_TOKENS = (
    "alter table memory add column if not exists status",
    "create table if not exists versioned_configs",
    "create table if not exists knowledge_registry_versions",
    "create table if not exists rag_rollout_versions",
    "create table if not exists rag_eval_reports",
    "create table if not exists http_mcp_live_contracts",
    "create table if not exists skill_supply_chain_proposals",
    "create table if not exists sandbox_network_exceptions",
    "create table if not exists memory_policy_versions",
)


def p1_close_pg_migration_report(*, applied: bool = False, dsn_present: bool = False, error: str = "") -> dict[str, Any]:
    sql = P1_CLOSE_PG_MIGRATION_SQL
    verification = verify_p1_close_pg_migration_sql(sql)
    return {
        "schema_version": "p1-close.pg-migration.v1",
        "verified": verification["ok"] and not error and (applied or not dsn_present),
        "dry_run_verified": verification["ok"],
        "applied": bool(applied),
        "dsn_present": bool(dsn_present),
        "error": error,
        "sql_hash": hashlib.sha256(sql.encode("utf-8")).hexdigest(),
        "base_schema_hash": hashlib.sha256(PG_SCHEMA_SQL.encode("utf-8")).hexdigest(),
        "verification": verification,
        "secret_included": False,
        "content_included": False,
        "rollback_strategy": "forward_fix_or_restore_from_backup",
    }


def verify_p1_close_pg_migration_sql(sql: str = P1_CLOSE_PG_MIGRATION_SQL) -> dict[str, Any]:
    normalized = " ".join((sql or "").lower().split())
    missing = [token for token in P1_CLOSE_PG_REQUIRED_TOKENS if token not in normalized]
    return {
        "ok": not missing,
        "missing": missing,
        "required": list(P1_CLOSE_PG_REQUIRED_TOKENS),
        "idempotent": "if not exists" in normalized,
    }


def apply_p1_close_pg_migration(dsn: str) -> dict[str, Any]:
    if not dsn:
        return p1_close_pg_migration_report(applied=False, dsn_present=False, error="pg_dsn_missing")
    pool = PgConnectionPool(dsn)
    try:
        pool.ensure_schema()
        return p1_close_pg_migration_report(applied=True, dsn_present=True)
    except Exception as exc:  # noqa: BLE001
        return p1_close_pg_migration_report(applied=False, dsn_present=True, error=type(exc).__name__)
    finally:
        pool.close()


def report_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
