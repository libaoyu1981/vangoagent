from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from vango_harness.secrets.redaction import redact_mapping

DOMAIN_RAG_KNOWLEDGE = "rag.knowledge"
DOMAIN_RAG_ROLLOUT = "rag.rollout"
DOMAIN_RAG_EVAL_THRESHOLDS = "rag.eval_thresholds"
DOMAIN_HTTP_MCP_BETA_SERVERS = "http_mcp.beta_servers"
DOMAIN_SKILL_SUPPLY_CHAIN_POLICY = "skill.supply_chain_policy"
DOMAIN_SANDBOX_NETWORK_EXCEPTIONS = "sandbox.network_exceptions"
DOMAIN_MEMORY_POLICY = "memory.policy"
P1_5_DOMAINS = {DOMAIN_RAG_KNOWLEDGE, DOMAIN_RAG_ROLLOUT}
P1_CLOSE_DOMAINS = P1_5_DOMAINS | {
    DOMAIN_RAG_EVAL_THRESHOLDS,
    DOMAIN_HTTP_MCP_BETA_SERVERS,
    DOMAIN_SKILL_SUPPLY_CHAIN_POLICY,
    DOMAIN_SANDBOX_NETWORK_EXCEPTIONS,
    DOMAIN_MEMORY_POLICY,
}
CONFIG_SCHEMA_VERSION = "p1-close.config.v1"
DEFAULT_CONFIG_DB = "data/config_versions.db"
STATUSES = {"proposed", "approved", "active", "rolled_back"}


@dataclass(frozen=True)
class ConfigVersion:
    domain: str
    version: int
    status: str
    payload: dict[str, Any]
    diff: dict[str, Any]
    payload_hash: str
    created_by: str
    approved_by: str = ""
    applied_by: str = ""
    rolled_back_by: str = ""
    reason: str = ""
    audit_hash: str = ""
    created_at: str = ""
    updated_at: str = ""
    previous_active_version: int | None = None

    def safe_dict(self, *, include_payload: bool = False) -> dict[str, Any]:
        out = {
            "schema_version": CONFIG_SCHEMA_VERSION,
            "domain": self.domain,
            "version": self.version,
            "status": self.status,
            "payload_hash": self.payload_hash,
            "diff": self.diff,
            "created_by": self.created_by,
            "approved_by": self.approved_by,
            "applied_by": self.applied_by,
            "rolled_back_by": self.rolled_back_by,
            "reason": self.reason,
            "audit_hash": self.audit_hash,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "previous_active_version": self.previous_active_version,
        }
        if include_payload:
            out["payload"] = copy.deepcopy(self.payload)
        return out


class VersionedConfigStore:
    backend = "sqlite"

    def __init__(self, db_path: str | Path = DEFAULT_CONFIG_DB):
        self.db_path = Path(db_path)

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "VersionedConfigStore":
        cfg = dict((config or {}).get("config_migration") or {})
        return cls(cfg.get("db") or DEFAULT_CONFIG_DB)

    @staticmethod
    def is_configured(config: dict[str, Any] | None) -> bool:
        cfg = dict((config or {}).get("config_migration") or {})
        return bool(cfg.get("enabled") or cfg.get("db") or cfg.get("backend"))

    def active_payload(self, domain: str) -> dict[str, Any] | None:
        _validate_domain(domain)
        if not self.db_path.exists():
            return None
        row = self._fetch_one(
            "select * from versioned_configs where domain=? and status='active' order by version desc limit 1",
            (domain,),
        )
        if row is None:
            return None
        return _json_loads(row["payload_json"], {})

    def propose(
        self,
        domain: str,
        payload: dict[str, Any],
        *,
        actor: str,
        reason: str = "",
        file_snapshot: dict[str, Any] | None = None,
    ) -> ConfigVersion:
        _validate_domain(domain)
        safe_payload = sanitize_config_payload(payload)
        payload_hash = stable_hash(safe_payload)
        diff = build_config_diff(file_snapshot or {}, safe_payload)
        now = _now()
        with self._conn() as con:
            con.execute("BEGIN IMMEDIATE")
            version = _next_version(con, domain)
            con.execute(
                """
                insert into versioned_configs(
                  domain,version,status,payload_json,diff_json,payload_hash,
                  created_by,reason,created_at,updated_at
                ) values(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    domain,
                    version,
                    "proposed",
                    _json_dumps(safe_payload),
                    _json_dumps(diff),
                    payload_hash,
                    actor,
                    reason,
                    now,
                    now,
                ),
            )
            con.execute("COMMIT")
        return self.get(domain, version)  # type: ignore[return-value]

    def approve(self, domain: str, version: int, *, actor: str, reason: str = "", audit_hash: str = "") -> ConfigVersion:
        row = self._version_row(domain, version)
        if row["status"] != "proposed":
            raise ValueError("config_version_not_proposed")
        self._update_version(
            domain,
            version,
            status="approved",
            approved_by=actor,
            reason=reason or row["reason"],
            audit_hash=audit_hash or row["audit_hash"],
        )
        return self.get(domain, version)  # type: ignore[return-value]

    def apply(self, domain: str, version: int, *, actor: str, reason: str = "", audit_hash: str = "") -> ConfigVersion:
        row = self._version_row(domain, version)
        if row["status"] != "approved":
            raise ValueError("config_version_not_approved")
        now = _now()
        with self._conn() as con:
            con.execute("BEGIN IMMEDIATE")
            active = con.execute(
                "select version from versioned_configs where domain=? and status='active' order by version desc limit 1",
                (domain,),
            ).fetchone()
            previous_version = int(active["version"]) if active else None
            con.execute(
                "update versioned_configs set status='rolled_back', updated_at=? where domain=? and status='active'",
                (now, domain),
            )
            con.execute(
                """
                update versioned_configs
                set status='active', applied_by=?, reason=?, audit_hash=?, updated_at=?, previous_active_version=?
                where domain=? and version=?
                """,
                (actor, reason or row["reason"], audit_hash or row["audit_hash"], now, previous_version, domain, version),
            )
            con.execute("COMMIT")
        return self.get(domain, version)  # type: ignore[return-value]

    def rollback(
        self,
        domain: str,
        *,
        version: int | None = None,
        actor: str,
        reason: str = "",
        audit_hash: str = "",
    ) -> dict[str, Any]:
        _validate_domain(domain)
        now = _now()
        with self._conn() as con:
            con.execute("BEGIN IMMEDIATE")
            current = con.execute(
                "select * from versioned_configs where domain=? and status='active' order by version desc limit 1",
                (domain,),
            ).fetchone()
            if current is None:
                con.execute("COMMIT")
                return {"domain": domain, "active_version": None, "status": "bootstrap_fallback", "rolled_back": False}
            target_version = version
            if target_version is None and current["previous_active_version"] is not None:
                target_version = int(current["previous_active_version"])
            con.execute(
                """
                update versioned_configs
                set status='rolled_back', rolled_back_by=?, reason=?, audit_hash=?, updated_at=?
                where domain=? and version=?
                """,
                (actor, reason or "rollback active config", audit_hash or current["audit_hash"], now, domain, int(current["version"])),
            )
            restored = None
            if target_version is not None:
                restored = con.execute(
                    "select * from versioned_configs where domain=? and version=?",
                    (domain, int(target_version)),
                ).fetchone()
                if restored is None:
                    con.execute("ROLLBACK")
                    raise ValueError("config_version_not_found")
                con.execute(
                    """
                    update versioned_configs
                    set status='active', applied_by=?, reason=?, audit_hash=?, updated_at=?, previous_active_version=?
                    where domain=? and version=?
                    """,
                    (
                        actor,
                        reason or "rollback restore",
                        audit_hash or restored["audit_hash"],
                        now,
                        int(current["version"]),
                        domain,
                        int(target_version),
                    ),
                )
            con.execute("COMMIT")
        return self.status(domain, file_snapshot={})

    def get(self, domain: str, version: int) -> ConfigVersion | None:
        _validate_domain(domain)
        row = self._fetch_one(
            "select * from versioned_configs where domain=? and version=?",
            (domain, int(version)),
        )
        return _row_to_version(row) if row else None

    def attach_audit_hash(self, domain: str, version: int, audit_hash: str) -> ConfigVersion:
        self._update_version(domain, version, audit_hash=audit_hash)
        return self.get(domain, version)  # type: ignore[return-value]

    def status(self, domain: str, *, file_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        _validate_domain(domain)
        rows = self._fetch_all(
            "select * from versioned_configs where domain=? order by version",
            (domain,),
        ) if self.db_path.exists() else []
        versions = [_row_to_version(row).safe_dict(include_payload=False) for row in rows]
        active = next((item for item in reversed(versions) if item["status"] == "active"), None)
        latest = versions[-1] if versions else None
        proposed = [item for item in versions if item["status"] == "proposed"]
        approved = [item for item in versions if item["status"] == "approved"]
        active_payload = self.active_payload(domain) or {}
        file_diff = build_config_diff(file_snapshot or {}, active_payload) if active_payload else {"changed": [], "added": [], "removed": [], "count": 0}
        return {
            "schema_version": CONFIG_SCHEMA_VERSION,
            "domain": domain,
            "backend": self.backend,
            "db_path": _safe_path_label(self.db_path),
            "db_present": self.db_path.exists(),
            "active_version": active["version"] if active else None,
            "latest_version": latest["version"] if latest else None,
            "proposed_count": len(proposed),
            "approved_count": len(approved),
            "version_count": len(versions),
            "bootstrap_fallback": active is None,
            "file_vs_active_diff": file_diff,
            "latest": latest,
            "versions": versions[-20:],
            "hard_rules": {
                "config_yaml_bootstrap_fallback": True,
                "unapproved_active_write_allowed": False,
                "delete_file_config_path_allowed": False,
                "secret_plaintext_allowed": False,
                "runtime_domains": sorted(P1_CLOSE_DOMAINS),
                "p1_5_domains": sorted(P1_5_DOMAINS),
                "p1_close_domains": sorted(P1_CLOSE_DOMAINS),
            },
        }

    def diff(self, domain: str, *, version: int | None = None, file_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        _validate_domain(domain)
        row = None
        if version is not None:
            row = self._version_row(domain, version)
        elif self.db_path.exists():
            row = self._fetch_one(
                "select * from versioned_configs where domain=? order by version desc limit 1",
                (domain,),
            )
        payload = _json_loads(row["payload_json"], {}) if row else {}
        return {
            "domain": domain,
            "version": int(row["version"]) if row else None,
            "status": row["status"] if row else "bootstrap_fallback",
            "diff": build_config_diff(file_snapshot or {}, payload),
            "payload_hash": stable_hash(payload) if payload else "",
        }

    def _version_row(self, domain: str, version: int) -> sqlite3.Row:
        _validate_domain(domain)
        row = self._fetch_one(
            "select * from versioned_configs where domain=? and version=?",
            (domain, int(version)),
        )
        if row is None:
            raise ValueError("config_version_not_found")
        return row

    def _update_version(self, domain: str, version: int, **fields: Any) -> None:
        allowed = {"status", "approved_by", "applied_by", "rolled_back_by", "reason", "audit_hash", "previous_active_version"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        updates["updated_at"] = _now()
        assignments = ", ".join(f"{key}=?" for key in updates)
        params = list(updates.values()) + [domain, int(version)]
        with self._conn() as con:
            con.execute(f"update versioned_configs set {assignments} where domain=? and version=?", params)

    def _fetch_one(self, sql: str, params: tuple[Any, ...]) -> sqlite3.Row | None:
        with self._conn(read_only=not self.db_path.exists()) as con:
            return con.execute(sql, params).fetchone()

    def _fetch_all(self, sql: str, params: tuple[Any, ...]) -> list[sqlite3.Row]:
        with self._conn(read_only=not self.db_path.exists()) as con:
            return con.execute(sql, params).fetchall()

    def _conn(self, *, read_only: bool = False):
        if read_only and not self.db_path.exists():
            con = sqlite3.connect(":memory:")
            con.row_factory = sqlite3.Row
            _apply_schema(con)
            return con
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        _apply_schema(con)
        return con


class PgVersionedConfigStore:
    backend = "pg"

    def __init__(self, pool: Any):
        self.pool = pool
        self.pool.ensure_schema()

    def active_payload(self, domain: str) -> dict[str, Any] | None:
        _validate_domain(domain)
        row = self._fetch_one(
            "select * from versioned_configs where domain=%s and status='active' order by version desc limit 1",
            (domain,),
        )
        if row is None:
            return None
        return _json_value(row.get("payload_json"), {})

    def propose(
        self,
        domain: str,
        payload: dict[str, Any],
        *,
        actor: str,
        reason: str = "",
        file_snapshot: dict[str, Any] | None = None,
    ) -> ConfigVersion:
        _validate_domain(domain)
        safe_payload = sanitize_config_payload(payload)
        payload_hash = stable_hash(safe_payload)
        diff = build_config_diff(file_snapshot or {}, safe_payload)
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("lock table versioned_configs in share row exclusive mode")
                cur.execute("select coalesce(max(version), 0) + 1 as version from versioned_configs where domain=%s", (domain,))
                version = int(cur.fetchone()["version"])
                cur.execute(
                    """
                    insert into versioned_configs(
                      domain,version,status,payload_json,diff_json,payload_hash,
                      created_by,reason,created_at,updated_at
                    ) values(%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)
                    """,
                    (
                        domain,
                        version,
                        "proposed",
                        _json_dumps(safe_payload),
                        _json_dumps(diff),
                        payload_hash,
                        actor,
                        reason,
                        now,
                        now,
                    ),
                )
            con.commit()
        return self.get(domain, version)  # type: ignore[return-value]

    def approve(self, domain: str, version: int, *, actor: str, reason: str = "", audit_hash: str = "") -> ConfigVersion:
        row = self._version_row(domain, version)
        if row["status"] != "proposed":
            raise ValueError("config_version_not_proposed")
        self._update_version(
            domain,
            version,
            status="approved",
            approved_by=actor,
            reason=reason or row.get("reason"),
            audit_hash=audit_hash or row.get("audit_hash"),
        )
        return self.get(domain, version)  # type: ignore[return-value]

    def apply(self, domain: str, version: int, *, actor: str, reason: str = "", audit_hash: str = "") -> ConfigVersion:
        row = self._version_row(domain, version)
        if row["status"] != "approved":
            raise ValueError("config_version_not_approved")
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select version from versioned_configs where domain=%s and status='active' order by version desc limit 1 for update",
                    (domain,),
                )
                active = cur.fetchone()
                previous_version = int(active["version"]) if active else None
                cur.execute(
                    "update versioned_configs set status='rolled_back', updated_at=%s where domain=%s and status='active'",
                    (now, domain),
                )
                cur.execute(
                    """
                    update versioned_configs
                    set status='active', applied_by=%s, reason=%s, audit_hash=%s, updated_at=%s, previous_active_version=%s
                    where domain=%s and version=%s
                    """,
                    (actor, reason or row.get("reason"), audit_hash or row.get("audit_hash"), now, previous_version, domain, version),
                )
            con.commit()
        return self.get(domain, version)  # type: ignore[return-value]

    def rollback(
        self,
        domain: str,
        *,
        version: int | None = None,
        actor: str,
        reason: str = "",
        audit_hash: str = "",
    ) -> dict[str, Any]:
        _validate_domain(domain)
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select * from versioned_configs where domain=%s and status='active' order by version desc limit 1 for update",
                    (domain,),
                )
                current = cur.fetchone()
                if current is None:
                    con.commit()
                    return {"domain": domain, "active_version": None, "status": "bootstrap_fallback", "rolled_back": False}
                target_version = version
                if target_version is None and current.get("previous_active_version") is not None:
                    target_version = int(current["previous_active_version"])
                cur.execute(
                    """
                    update versioned_configs
                    set status='rolled_back', rolled_back_by=%s, reason=%s, audit_hash=%s, updated_at=%s
                    where domain=%s and version=%s
                    """,
                    (
                        actor,
                        reason or "rollback active config",
                        audit_hash or current.get("audit_hash"),
                        now,
                        domain,
                        int(current["version"]),
                    ),
                )
                if target_version is not None:
                    cur.execute(
                        "select * from versioned_configs where domain=%s and version=%s for update",
                        (domain, int(target_version)),
                    )
                    restored = cur.fetchone()
                    if restored is None:
                        con.rollback()
                        raise ValueError("config_version_not_found")
                    cur.execute(
                        """
                        update versioned_configs
                        set status='active', applied_by=%s, reason=%s, audit_hash=%s, updated_at=%s, previous_active_version=%s
                        where domain=%s and version=%s
                        """,
                        (
                            actor,
                            reason or "rollback restore",
                            audit_hash or restored.get("audit_hash"),
                            now,
                            int(current["version"]),
                            domain,
                            int(target_version),
                        ),
                    )
            con.commit()
        return self.status(domain, file_snapshot={})

    def get(self, domain: str, version: int) -> ConfigVersion | None:
        _validate_domain(domain)
        row = self._fetch_one(
            "select * from versioned_configs where domain=%s and version=%s",
            (domain, int(version)),
        )
        return _row_to_version(row) if row else None

    def attach_audit_hash(self, domain: str, version: int, audit_hash: str) -> ConfigVersion:
        self._update_version(domain, version, audit_hash=audit_hash)
        return self.get(domain, version)  # type: ignore[return-value]

    def status(self, domain: str, *, file_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        _validate_domain(domain)
        rows = self._fetch_all(
            "select * from versioned_configs where domain=%s order by version",
            (domain,),
        )
        versions = [_row_to_version(row).safe_dict(include_payload=False) for row in rows]
        active = next((item for item in reversed(versions) if item["status"] == "active"), None)
        latest = versions[-1] if versions else None
        proposed = [item for item in versions if item["status"] == "proposed"]
        approved = [item for item in versions if item["status"] == "approved"]
        active_payload = self.active_payload(domain) or {}
        file_diff = build_config_diff(file_snapshot or {}, active_payload) if active_payload else {"changed": [], "added": [], "removed": [], "count": 0}
        return {
            "schema_version": CONFIG_SCHEMA_VERSION,
            "domain": domain,
            "backend": self.backend,
            "db_path": "postgresql://<configured>",
            "db_present": True,
            "active_version": active["version"] if active else None,
            "latest_version": latest["version"] if latest else None,
            "proposed_count": len(proposed),
            "approved_count": len(approved),
            "version_count": len(versions),
            "bootstrap_fallback": active is None,
            "file_vs_active_diff": file_diff,
            "latest": latest,
            "versions": versions[-20:],
            "hard_rules": {
                "config_yaml_bootstrap_fallback": True,
                "unapproved_active_write_allowed": False,
                "delete_file_config_path_allowed": False,
                "secret_plaintext_allowed": False,
                "runtime_domains": sorted(P1_CLOSE_DOMAINS),
                "p1_5_domains": sorted(P1_5_DOMAINS),
                "p1_close_domains": sorted(P1_CLOSE_DOMAINS),
            },
        }

    def diff(self, domain: str, *, version: int | None = None, file_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        _validate_domain(domain)
        row = None
        if version is not None:
            row = self._version_row(domain, version)
        else:
            row = self._fetch_one(
                "select * from versioned_configs where domain=%s order by version desc limit 1",
                (domain,),
            )
        payload = _json_value(row.get("payload_json"), {}) if row else {}
        return {
            "domain": domain,
            "version": int(row["version"]) if row else None,
            "status": row["status"] if row else "bootstrap_fallback",
            "diff": build_config_diff(file_snapshot or {}, payload),
            "payload_hash": stable_hash(payload) if payload else "",
        }

    def _version_row(self, domain: str, version: int) -> dict[str, Any]:
        _validate_domain(domain)
        row = self._fetch_one(
            "select * from versioned_configs where domain=%s and version=%s",
            (domain, int(version)),
        )
        if row is None:
            raise ValueError("config_version_not_found")
        return row

    def _update_version(self, domain: str, version: int, **fields: Any) -> None:
        allowed = {"status", "approved_by", "applied_by", "rolled_back_by", "reason", "audit_hash", "previous_active_version"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        updates["updated_at"] = _now()
        assignments = ", ".join(f"{key}=%s" for key in updates)
        params = list(updates.values()) + [domain, int(version)]
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(f"update versioned_configs set {assignments} where domain=%s and version=%s", params)
            con.commit()

    def _fetch_one(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
        return dict(row) if row else None

    def _fetch_all(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [dict(row) for row in rows]


def build_versioned_config_store(config: dict[str, Any] | None, *, pg_pool: Any | None = None) -> VersionedConfigStore | PgVersionedConfigStore:
    root = dict(config or {})
    cfg = dict(root.get("config_migration") or {})
    persistence = dict(root.get("persistence") or {})
    backend = str(cfg.get("backend") or "").strip().lower()
    if not backend and str(persistence.get("backend") or "").strip().lower() == "pg":
        backend = "pg"
    if backend == "pg":
        if pg_pool is None:
            raise ValueError("config_migration.backend=pg requires a configured PG persistence pool")
        return PgVersionedConfigStore(pg_pool)
    if backend not in {"", "sqlite"}:
        raise ValueError("config_migration.backend must be 'sqlite' or 'pg'")
    return VersionedConfigStore.from_config(root)


def sanitize_config_payload(payload: dict[str, Any]) -> dict[str, Any]:
    redacted = redact_mapping(copy.deepcopy(payload or {}))
    return _drop_secret_values(redacted)


def stable_hash(value: Any) -> str:
    return hashlib.sha256(_json_dumps(value).encode("utf-8")).hexdigest()


def build_config_diff(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    changed: list[dict[str, Any]] = []
    added: list[str] = []
    removed: list[str] = []
    _diff_values(left or {}, right or {}, "", changed, added, removed)
    return {
        "changed": changed,
        "added": added,
        "removed": removed,
        "count": len(changed) + len(added) + len(removed),
    }


def _diff_values(left: Any, right: Any, path: str, changed: list[dict[str, Any]], added: list[str], removed: list[str]) -> None:
    if isinstance(left, dict) and isinstance(right, dict):
        keys = sorted(set(left) | set(right))
        for key in keys:
            child = f"{path}.{key}" if path else str(key)
            if key not in left:
                added.append(child)
            elif key not in right:
                removed.append(child)
            else:
                _diff_values(left[key], right[key], child, changed, added, removed)
        return
    if left != right:
        changed.append({"path": path or "$", "left_hash": stable_hash(left), "right_hash": stable_hash(right)})


def _drop_secret_values(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            key_l = str(key).lower()
            if any(token in key_l for token in ("api_key", "token", "secret", "password", "authorization", "credential")):
                continue
            out[key] = _drop_secret_values(item)
        return out
    if isinstance(value, list):
        return [_drop_secret_values(item) for item in value]
    if isinstance(value, str):
        if "sk-" in value or value.lower().startswith("bearer "):
            return "<redacted>"
    return value


def _apply_schema(con: sqlite3.Connection) -> None:
    con.execute(
        """
        create table if not exists versioned_configs(
          domain text not null,
          version integer not null,
          status text not null,
          payload_json text not null,
          diff_json text not null,
          payload_hash text not null,
          created_by text,
          approved_by text,
          applied_by text,
          rolled_back_by text,
          reason text,
          audit_hash text,
          created_at text not null,
          updated_at text not null,
          previous_active_version integer,
          primary key(domain, version)
        )
        """
    )
    con.execute("create index if not exists idx_versioned_configs_domain_status on versioned_configs(domain, status, version)")
    con.commit()


def _next_version(con: sqlite3.Connection, domain: str) -> int:
    row = con.execute("select max(version) from versioned_configs where domain=?", (domain,)).fetchone()
    return int(row[0] or 0) + 1


def _row_to_version(row: Any) -> ConfigVersion:
    return ConfigVersion(
        domain=row["domain"],
        version=int(row["version"]),
        status=row["status"],
        payload=_json_value(row["payload_json"], {}),
        diff=_json_value(row["diff_json"], {}),
        payload_hash=row["payload_hash"],
        created_by=row["created_by"] or "",
        approved_by=row["approved_by"] or "",
        applied_by=row["applied_by"] or "",
        rolled_back_by=row["rolled_back_by"] or "",
        reason=row["reason"] or "",
        audit_hash=row["audit_hash"] or "",
        created_at=row["created_at"] or "",
        updated_at=row["updated_at"] or "",
        previous_active_version=row["previous_active_version"],
    )


def _validate_domain(domain: str) -> None:
    if domain not in P1_CLOSE_DOMAINS:
        raise ValueError("config_domain_not_supported")


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _json_loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def _json_value(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        return _json_loads(value, fallback)
    return value


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_path_label(path: Path) -> str:
    return str(path).replace("\\", "/")
