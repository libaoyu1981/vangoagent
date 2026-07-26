"""Persistence repository factory and readiness probe."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .approval_repo import ApprovalRepository
from .dual_write import (
    DualWriteAuditRepository,
    DualWriteMemoryRepository,
    DualWriteRunEventRepository,
    DualWriteSessionRepository,
)
from .memory_repo import MemoryRepository
from .pg_repo import (
    PgAuditRepository,
    PgApprovalRepository,
    PgConnectionPool,
    PgMemoryRepository,
    PgRunEventRepository,
    PgSessionRepository,
)
from .run_event_repo import RunEventRepository
from .session_repo import SessionRepository
from .sqlite_repo import SqliteRepository


@dataclass
class PersistenceBundle:
    audit: Any
    run_events: Any
    memory: Any
    sessions: Any
    approvals: Any
    backend: str
    dual_write: bool
    pg_pool: PgConnectionPool | None = None
    pg_required: bool = False
    approvals_backend: str = "sqlite"


def _sqlite_repositories(cfg: dict, *, hmac_secret: str | None) -> dict:
    audit_db = cfg["security"]["audit_db"]
    return {
        "audit": SqliteRepository(audit_db, hmac_secret=hmac_secret),
        "run_events": RunEventRepository(audit_db),
        "memory": MemoryRepository(cfg.get("memory", {}).get("db", "data/memory.db")),
        "sessions": SessionRepository(cfg["sessions"]["db"]),
        "approvals": ApprovalRepository(audit_db),
    }


def _pg_repositories(pool: PgConnectionPool, *, hmac_secret: str | None) -> dict:
    pool.ensure_schema()
    return {
        "audit": PgAuditRepository(pool, hmac_secret=hmac_secret, ensure_schema=False),
        "run_events": PgRunEventRepository(pool, ensure_schema=False),
        "memory": PgMemoryRepository(pool, ensure_schema=False),
        "sessions": PgSessionRepository(pool, ensure_schema=False),
        "approvals": PgApprovalRepository(pool, ensure_schema=False),
    }


def build_persistence(cfg: dict) -> PersistenceBundle:
    persistence = cfg.get("persistence", {}) or {}
    security = cfg.get("security", {}) or {}
    hmac_secret = security.get("audit_hmac_secret") or None
    backend = (persistence.get("backend") or "sqlite").lower()
    dual_cfg = persistence.get("dual_write", {}) or {}
    dual_enabled = bool(dual_cfg.get("enabled", False))
    require_pg = bool((persistence.get("readiness", {}) or {}).get("require_pg", False))
    pg_dsn = persistence.get("pg_dsn") or ""

    if backend not in {"sqlite", "pg"}:
        raise ValueError("persistence.backend must be 'sqlite' or 'pg'")

    pg_needed = backend == "pg" or dual_enabled or require_pg
    pg_pool = PgConnectionPool(pg_dsn) if pg_needed and pg_dsn else None
    if pg_needed and pg_pool is None:
        raise ValueError("persistence.pg_dsn is required when PG backend, dual-write, or require_pg is enabled")

    sqlite = _sqlite_repositories(cfg, hmac_secret=hmac_secret)
    pg = _pg_repositories(pg_pool, hmac_secret=hmac_secret) if pg_pool is not None and (backend == "pg" or dual_enabled) else None

    if not dual_enabled:
        repos = pg if backend == "pg" and pg is not None else sqlite
        return PersistenceBundle(
            audit=repos["audit"],
            run_events=repos["run_events"],
            memory=repos["memory"],
            sessions=repos["sessions"],
            approvals=repos["approvals"] if backend == "pg" and pg is not None else sqlite["approvals"],
            backend=backend,
            dual_write=False,
            pg_pool=pg_pool,
            pg_required=backend == "pg" or require_pg,
            approvals_backend="pg" if backend == "pg" and pg is not None else "sqlite",
        )

    assert pg is not None
    primary_name = (dual_cfg.get("primary") or "sqlite").lower()
    if primary_name not in {"sqlite", "pg"}:
        raise ValueError("persistence.dual_write.primary must be 'sqlite' or 'pg'")
    primary = pg if primary_name == "pg" else sqlite
    secondary = sqlite if primary_name == "pg" else pg
    strict = bool(dual_cfg.get("strict", True))
    return PersistenceBundle(
        audit=DualWriteAuditRepository(primary["audit"], secondary["audit"], strict=strict),
        run_events=DualWriteRunEventRepository(primary["run_events"], secondary["run_events"], strict=strict),
        memory=DualWriteMemoryRepository(primary["memory"], secondary["memory"], strict=strict),
        sessions=DualWriteSessionRepository(primary["sessions"], secondary["sessions"], strict=strict),
        approvals=primary["approvals"],
        backend=primary_name,
        dual_write=True,
        pg_pool=pg_pool,
        pg_required=True,
        approvals_backend=primary_name,
    )


def persistence_readiness(bundle: PersistenceBundle, cfg: dict | None = None) -> dict:
    del cfg
    pg_enabled = bundle.pg_pool is not None
    deps = {
        "persistence": {
            "backend": bundle.backend,
            "dual_write": bundle.dual_write,
            "approvals_backend": bundle.approvals_backend,
            "pg": {"enabled": pg_enabled, "required": bundle.pg_required, "ok": True},
        }
    }

    if bundle.pg_required and not pg_enabled:
        deps["persistence"]["pg"].update({"ok": False, "error": "PG is required but no pool is configured"})
        return {"ok": False, "dependencies": deps}

    if pg_enabled:
        try:
            deps["persistence"]["pg"].update(bundle.pg_pool.check())
        except Exception as exc:
            deps["persistence"]["pg"].update({"ok": False, "error": str(exc)})

    ok = bool(deps["persistence"]["pg"]["ok"] or not bundle.pg_required)
    return {"ok": ok, "dependencies": deps}


def ensure_parent(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
