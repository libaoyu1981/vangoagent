"""Persistence repository factory and readiness probe."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .approval_repo import ApprovalRepository
from .dual_write import (
    DualWriteAuditRepository,
    DualWriteDriftLatch,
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
from .workspace_pg_repo import PostgresWorkspaceControlRepository
from .workspace_sqlite_repo import SQLiteWorkspaceControlRepository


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
    workspace_control: Any | None = None
    workspace_control_backend: str = "disabled"
    dual_write_status: Any | None = None


def _core_state_requires_binding(persistence: dict) -> bool | None:
    core_state = persistence.get("core_state", {}) or {}
    value = core_state.get("require_workspace_binding")
    if value is None:
        return None
    if type(value) is not bool:
        raise ValueError("persistence.core_state.require_workspace_binding must be a boolean")
    return value


def _sqlite_repositories(
    cfg: dict,
    *,
    hmac_secret: str | None,
    require_workspace_binding: bool | None,
) -> dict:
    audit_db = cfg["security"]["audit_db"]
    return {
        "audit": SqliteRepository(audit_db, hmac_secret=hmac_secret),
        "run_events": RunEventRepository(
            audit_db,
            require_workspace_binding=require_workspace_binding,
        ),
        "memory": MemoryRepository(
            cfg.get("memory", {}).get("db", "data/memory.db"),
            require_workspace_binding=require_workspace_binding,
        ),
        "sessions": SessionRepository(
            cfg["sessions"]["db"],
            require_workspace_binding=require_workspace_binding,
        ),
        "approvals": ApprovalRepository(
            audit_db,
            require_workspace_binding=require_workspace_binding,
        ),
    }


def _pg_repositories(
    pool: PgConnectionPool,
    *,
    hmac_secret: str | None,
    require_workspace_binding: bool | None,
) -> dict:
    pool.ensure_schema()
    return {
        "audit": PgAuditRepository(
            pool,
            hmac_secret=hmac_secret,
            ensure_schema=False,
            require_workspace_binding=require_workspace_binding,
        ),
        "run_events": PgRunEventRepository(
            pool,
            ensure_schema=False,
            require_workspace_binding=require_workspace_binding,
        ),
        "memory": PgMemoryRepository(
            pool,
            ensure_schema=False,
            require_workspace_binding=require_workspace_binding,
        ),
        "sessions": PgSessionRepository(
            pool,
            ensure_schema=False,
            require_workspace_binding=require_workspace_binding,
        ),
        "approvals": PgApprovalRepository(
            pool,
            ensure_schema=False,
            require_workspace_binding=require_workspace_binding,
        ),
    }


def build_persistence(cfg: dict) -> PersistenceBundle:
    persistence = cfg.get("persistence", {}) or {}
    security = cfg.get("security", {}) or {}
    hmac_secret = security.get("audit_hmac_secret") or None
    backend = (persistence.get("backend") or "sqlite").lower()
    dual_cfg = persistence.get("dual_write", {}) or {}
    dual_enabled = bool(dual_cfg.get("enabled", False))
    require_workspace_binding = _core_state_requires_binding(persistence)
    primary_name = (dual_cfg.get("primary") or "sqlite").lower()
    if primary_name not in {"sqlite", "pg"}:
        raise ValueError("persistence.dual_write.primary must be 'sqlite' or 'pg'")
    require_pg = bool((persistence.get("readiness", {}) or {}).get("require_pg", False))
    pg_dsn = persistence.get("pg_dsn") or ""

    if backend not in {"sqlite", "pg"}:
        raise ValueError("persistence.backend must be 'sqlite' or 'pg'")

    authority_backend = primary_name if dual_enabled else backend
    workspace_cfg = persistence.get("workspace_control", {}) or {}
    if not isinstance(workspace_cfg, dict):
        raise ValueError("persistence.workspace_control must be a mapping")
    workspace_backend = str(workspace_cfg.get("backend") or authority_backend).lower()
    if workspace_backend not in {"sqlite", "pg"}:
        raise ValueError("persistence.workspace_control.backend must be 'sqlite' or 'pg'")
    if workspace_backend != authority_backend:
        raise ValueError(
            "persistence.workspace_control.backend must match the single "
            "authoritative persistence backend"
        )

    pg_needed = backend == "pg" or dual_enabled or require_pg or workspace_backend == "pg"
    pg_pool = PgConnectionPool(pg_dsn) if pg_needed and pg_dsn else None
    if pg_needed and pg_pool is None:
        raise ValueError(
            "persistence.pg_dsn is required when PG backend, dual-write, or require_pg is enabled"
        )

    needs_sqlite_repos = backend == "sqlite" or dual_enabled
    sqlite = (
        _sqlite_repositories(
            cfg,
            hmac_secret=hmac_secret,
            require_workspace_binding=require_workspace_binding,
        )
        if needs_sqlite_repos
        else None
    )
    pg = (
        _pg_repositories(
            pg_pool,
            hmac_secret=hmac_secret,
            require_workspace_binding=require_workspace_binding,
        )
        if pg_pool is not None and (backend == "pg" or dual_enabled)
        else None
    )
    if workspace_backend == "pg":
        assert pg_pool is not None
        workspace_control = PostgresWorkspaceControlRepository(pg_pool)
    else:
        workspace_control = SQLiteWorkspaceControlRepository(
            str(workspace_cfg.get("sqlite_db") or "data/community-control.db")
        )

    if not dual_enabled:
        repos = pg if backend == "pg" and pg is not None else sqlite
        assert repos is not None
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
            workspace_control=workspace_control,
            workspace_control_backend=workspace_backend,
        )

    assert pg is not None
    primary = pg if primary_name == "pg" else sqlite
    secondary = sqlite if primary_name == "pg" else pg
    assert primary is not None and secondary is not None
    strict = bool(dual_cfg.get("strict", True))
    drift_latch = DualWriteDriftLatch()
    return PersistenceBundle(
        audit=DualWriteAuditRepository(
            primary["audit"],
            secondary["audit"],
            strict=strict,
            drift_latch=drift_latch,
        ),
        run_events=DualWriteRunEventRepository(
            primary["run_events"],
            secondary["run_events"],
            strict=strict,
            drift_latch=drift_latch,
        ),
        memory=DualWriteMemoryRepository(
            primary["memory"],
            secondary["memory"],
            strict=strict,
            drift_latch=drift_latch,
        ),
        sessions=DualWriteSessionRepository(
            primary["sessions"],
            secondary["sessions"],
            strict=strict,
            drift_latch=drift_latch,
        ),
        approvals=primary["approvals"],
        backend=primary_name,
        dual_write=True,
        pg_pool=pg_pool,
        pg_required=True,
        approvals_backend=primary_name,
        workspace_control=workspace_control,
        workspace_control_backend=workspace_backend,
        dual_write_status=drift_latch,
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
            "dual_write_status": {
                "enabled": bundle.dual_write,
                "ok": True,
                "state": "disabled",
                "reason": None,
                "subject": None,
                "generation": 0,
            },
        }
    }
    dual_write_ok = True
    if bundle.dual_write:
        snapshot = (
            bundle.dual_write_status.snapshot().as_dict()
            if bundle.dual_write_status is not None
            else {"ok": False, "state": "red", "reason": "status_unavailable", "subject": "dual_write", "generation": 0}
        )
        dual_write_ok = bool(snapshot.get("ok"))
        deps["persistence"]["dual_write_status"].update(
            {
                "enabled": True,
                "primary": bundle.backend,
                "secondary": "pg" if bundle.backend == "sqlite" else "sqlite",
                **snapshot,
            }
        )
    workspace_control_ok = True
    if bundle.workspace_control is None:
        deps["persistence"]["workspace_control"] = {
            "enabled": False,
            "backend": bundle.workspace_control_backend,
            "state": "disabled",
            "schema_ok": True,
            "quota_ok": True,
            "relationships_ok": True,
            "default_workspace_present": False,
            "increase_operations_allowed": False,
            "error_codes": [],
        }
    else:
        try:
            workspace_report = bundle.workspace_control.integrity_report()
            workspace_status = workspace_report.to_public_dict()
            workspace_status.update(
                {
                    "enabled": True,
                    "backend": bundle.workspace_control_backend,
                }
            )
            workspace_control_ok = bool(workspace_report.ok)
        except Exception:
            workspace_control_ok = False
            workspace_status = {
                "enabled": True,
                "backend": bundle.workspace_control_backend,
                "state": "damaged",
                "schema_ok": False,
                "quota_ok": False,
                "relationships_ok": False,
                "default_workspace_present": False,
                "increase_operations_allowed": False,
                "error_codes": ["WORKSPACE_CONTROL_READINESS_FAILED"],
            }
        deps["persistence"]["workspace_control"] = workspace_status

    if bundle.pg_required and not pg_enabled:
        deps["persistence"]["pg"].update(
            {"ok": False, "error": "PG is required but no pool is configured"}
        )
        return {"ok": False, "dependencies": deps}

    if pg_enabled:
        try:
            deps["persistence"]["pg"].update(bundle.pg_pool.check())
        except Exception:
            deps["persistence"]["pg"].update(
                {"ok": False, "error": "PG_READINESS_CHECK_FAILED"}
            )

    ok = bool(
        (deps["persistence"]["pg"]["ok"] or not bundle.pg_required)
        and workspace_control_ok
        and dual_write_ok
    )
    return {"ok": ok, "dependencies": deps}


def ensure_parent(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
