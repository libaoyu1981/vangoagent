"""Workspace state legacy census and controlled backfill helpers."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from app.workspaces.contracts import COMMUNITY_PROFILE_KEYS

MIGRATION_SCHEMA_VERSION = "workspace-state-migration-v1"
OPERATION_TABLE = "workspace_state_migration_operations"
CHECKPOINT_TABLE = "workspace_state_migration_checkpoints"
QUARANTINE_TABLE = "workspace_state_migration_quarantine"
WORKSPACE_VERSION = 1
AGENT_INSTANCE_VERSION = 1
APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")

Backend = Literal["sqlite", "pg", "dual"]
Mode = Literal["check", "apply", "enforce_check"]


@dataclass(frozen=True)
class MigrationBinding:
    installation_scope_id: str
    tenant_id: str
    workspace_id: str
    agent_instance_ids: dict[str, str]

    def agent_instance_id(self, profile_key: str) -> str | None:
        return self.agent_instance_ids.get(profile_key)


@dataclass(frozen=True)
class DomainSpec:
    domain: str
    table: str
    identity_columns: tuple[str, ...]
    scope_columns: tuple[str, ...]
    tenant_column: str = "tenant_id"
    project_column: str | None = "project"
    profile_column: str | None = "profile_key"
    parent_table: str | None = None
    parent_key_column: str | None = None
    parent_project_column: str | None = None
    mutable_backfill: bool = True
    immutable_reason: str | None = None
    generated_id_column: str | None = None
    generated_id_prefix: str = "wsmig"


DOMAIN_SPECS: tuple[DomainSpec, ...] = (
    DomainSpec(
        domain="sessions.conversations",
        table="conversations",
        identity_columns=("tenant_id", "id"),
        scope_columns=(
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
        ),
    ),
    DomainSpec(
        domain="sessions.messages",
        table="messages",
        identity_columns=("id",),
        scope_columns=(
            "installation_scope_id",
            "workspace_id",
            "project",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "replication_id",
        ),
        project_column="project",
        parent_table="conversations",
        parent_key_column="conversation_id",
        parent_project_column="project",
        generated_id_column="replication_id",
        generated_id_prefix="wsmig-msg",
    ),
    DomainSpec(
        domain="memory.records",
        table="memory",
        identity_columns=("id",),
        scope_columns=(
            "installation_scope_id",
            "workspace_id",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "record_id",
        ),
        generated_id_column="record_id",
        generated_id_prefix="wsmig-mem",
        mutable_backfill=False,
        immutable_reason="identity_locked",
    ),
    DomainSpec(
        domain="run_events.events",
        table="run_events",
        identity_columns=("event_id",),
        scope_columns=(
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "hash_version",
            "hash_body",
        ),
        profile_column="agent_profile",
        mutable_backfill=False,
        immutable_reason="historical_hash_preserved",
    ),
    DomainSpec(
        domain="audit.chain",
        table="audit",
        identity_columns=("id",),
        scope_columns=(
            "scope_kind",
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "hash_version",
        ),
        mutable_backfill=False,
        immutable_reason="historical_hash_preserved",
    ),
    DomainSpec(
        domain="approval.requests",
        table="approval_requests",
        identity_columns=("approval_id",),
        scope_columns=(
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
            "request_hash_version",
            "idempotency_key_version",
            "idempotency_scope_hash",
            "dispatch_state",
        ),
        mutable_backfill=False,
        immutable_reason="approval_metadata_required",
    ),
)

_DOMAIN_BY_NAME = {spec.domain: spec for spec in DOMAIN_SPECS}


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _manifest_without_digests(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in manifest.items()
        if key not in {"digest", "source_digest", "created_at"}
    }


def manifest_source_digest(manifest: dict[str, Any]) -> str:
    return f"sha256:{sha256_text(canonical_json(_manifest_without_digests(manifest)))}"


def manifest_digest(manifest: dict[str, Any]) -> str:
    body = {key: value for key, value in manifest.items() if key != "digest"}
    return f"sha256:{sha256_text(canonical_json(body))}"


def finalize_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    out = dict(manifest)
    out["source_digest"] = manifest_source_digest(out)
    out["digest"] = manifest_digest(out)
    return out


def verify_manifest_digest(manifest: dict[str, Any]) -> None:
    observed = manifest.get("digest")
    if not isinstance(observed, str) or observed != manifest_digest(manifest):
        raise ValueError("manifest digest mismatch")
    source = manifest.get("source_digest")
    if not isinstance(source, str) or source != manifest_source_digest(manifest):
        raise ValueError("manifest source digest mismatch")


def load_json_file(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON document must be an object")
    return data


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _connect_sqlite(path: str | Path, *, read_only: bool) -> sqlite3.Connection:
    db_path = Path(path)
    if read_only:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=30)
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    if not read_only:
        connection.execute("PRAGMA journal_mode=WAL")
    return connection


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','virtual table') AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(connection, table):
        return set()
    return {str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})")}


def _select_rows(connection: sqlite3.Connection, spec: DomainSpec) -> list[sqlite3.Row]:
    cols = _columns(connection, spec.table)
    if not cols:
        return []
    return list(connection.execute(f"SELECT rowid AS __rowid__, * FROM {spec.table}"))


def _scope_presence(row: sqlite3.Row, spec: DomainSpec, columns: set[str]) -> str:
    fields = [column for column in spec.scope_columns if column in columns]
    if not fields:
        return "schema_missing"
    values = [row[column] for column in fields]
    if all(value is None for value in values):
        return "legacy"
    if all(value is not None for value in values):
        return "scoped"
    return "mixed"


def _safe_row_identity(row: sqlite3.Row, spec: DomainSpec, columns: set[str]) -> dict[str, object]:
    identity: dict[str, object] = {"rowid": row["__rowid__"]}
    for column in spec.identity_columns:
        if column in columns:
            identity[column] = row[column]
    return identity


def _business_key_digest(row: sqlite3.Row, spec: DomainSpec, columns: set[str]) -> str:
    safe: dict[str, object] = {"domain": spec.domain, "rowid": row["__rowid__"]}
    for column in (
        "tenant_id",
        "id",
        "conversation_id",
        "user_id",
        "project",
        "profile_key",
        "agent_profile",
        "run_id",
        "thread_id",
        "approval_id",
        "tool_name",
        "event_id",
    ):
        if column in columns:
            safe[column] = row[column]
    return sha256_text(canonical_json(safe))


def _row_tenant(row: sqlite3.Row, spec: DomainSpec, columns: set[str]) -> str | None:
    if spec.tenant_column not in columns:
        return None
    value = row[spec.tenant_column]
    return str(value).strip() if value is not None else None


def _parent_project(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    spec: DomainSpec,
    columns: set[str],
) -> tuple[str | None, str | None]:
    if not spec.parent_table or not spec.parent_key_column:
        return None, None
    if spec.parent_key_column not in columns:
        return None, "orphan_child"
    parent_cols = _columns(connection, spec.parent_table)
    if not {"tenant_id", "id"} <= parent_cols:
        return None, "orphan_child"
    tenant = _row_tenant(row, spec, columns)
    parent_id = row[spec.parent_key_column]
    parent = connection.execute(
        f"SELECT * FROM {spec.parent_table} WHERE tenant_id=? AND id=?",
        (tenant, parent_id),
    ).fetchone()
    if parent is None:
        return None, "orphan_child"
    project_column = spec.parent_project_column or "project"
    if project_column not in parent_cols:
        return None, "project_unknown"
    return (str(parent[project_column]).strip() if parent[project_column] else None), None


def _project_profile(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    spec: DomainSpec,
    columns: set[str],
) -> tuple[str | None, str | None, str | None]:
    project: str | None = None
    if spec.project_column and spec.project_column in columns and row[spec.project_column]:
        project = str(row[spec.project_column]).strip()
    if not project:
        parent_project, parent_error = _parent_project(connection, row, spec, columns)
        if parent_error:
            return None, None, parent_error
        project = parent_project

    profile: str | None = None
    if spec.profile_column and spec.profile_column in columns and row[spec.profile_column]:
        profile = str(row[spec.profile_column]).strip()
    if not profile:
        profile = project
    return project, profile, None


def _target_binding(project: str, profile: str, binding: MigrationBinding) -> dict[str, object] | None:
    if project not in COMMUNITY_PROFILE_KEYS or profile not in COMMUNITY_PROFILE_KEYS:
        return None
    if project != profile:
        return None
    agent_instance_id = binding.agent_instance_id(profile)
    if not agent_instance_id:
        return None
    return {
        "installation_scope_id": binding.installation_scope_id,
        "tenant_id": binding.tenant_id,
        "workspace_id": binding.workspace_id,
        "project": project,
        "profile_key": profile,
        "agent_instance_id": agent_instance_id,
        "workspace_version": WORKSPACE_VERSION,
        "agent_instance_version": AGENT_INSTANCE_VERSION,
    }


def _candidate_or_quarantine(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    spec: DomainSpec,
    columns: set[str],
    binding: MigrationBinding,
    *,
    legacy_tenants: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    identity = _safe_row_identity(row, spec, columns)
    business_key_digest = _business_key_digest(row, spec, columns)

    def quarantine(reason: str) -> tuple[None, dict[str, Any]]:
        return None, {
            "domain": spec.domain,
            "row_identity": identity,
            "business_key_digest": business_key_digest,
            "reason": reason,
        }

    if not spec.mutable_backfill:
        return quarantine(spec.immutable_reason or "manual_review_required")

    tenant = _row_tenant(row, spec, columns)
    if tenant is None or tenant == "":
        return quarantine("tenant_null")
    if len(legacy_tenants) > 1:
        return quarantine("tenant_ambiguous")
    if tenant != binding.tenant_id:
        return quarantine("tenant_mismatch")
    project, profile, project_error = _project_profile(connection, row, spec, columns)
    if project_error:
        return quarantine(project_error)
    if project == "biao" or profile == "biao":
        return quarantine("project_removed_biao")
    if not project or not profile:
        return quarantine("project_unknown")
    if project not in COMMUNITY_PROFILE_KEYS or profile not in COMMUNITY_PROFILE_KEYS:
        return quarantine("project_unknown")
    if project != profile:
        return quarantine("project_profile_drift")
    target = _target_binding(project, profile, binding)
    if target is None:
        return quarantine("project_unknown")
    return {
        "domain": spec.domain,
        "row_identity": identity,
        "business_key_digest": business_key_digest,
        "target": target,
        "status": "backfillable",
    }, None


def _domain_summary() -> dict[str, int]:
    return {
        "total": 0,
        "scoped": 0,
        "legacy_null_workspace": 0,
        "backfillable": 0,
        "quarantined": 0,
        "mixed_scope": 0,
        "schema_missing": 0,
    }


def _legacy_tenants(connection: sqlite3.Connection, specs: tuple[DomainSpec, ...]) -> set[str]:
    tenants: set[str] = set()
    for spec in specs:
        cols = _columns(connection, spec.table)
        if not cols or spec.tenant_column not in cols:
            continue
        for row in _select_rows(connection, spec):
            if _scope_presence(row, spec, cols) != "legacy":
                continue
            tenant = _row_tenant(row, spec, cols)
            if tenant:
                tenants.add(tenant)
    return tenants


def build_sqlite_check_manifest(
    *,
    state_db: str | Path,
    binding: MigrationBinding,
    backend: Backend = "sqlite",
    created_at: str | None = None,
) -> dict[str, Any]:
    specs = DOMAIN_SPECS
    domains: dict[str, dict[str, int]] = {
        spec.domain: _domain_summary() for spec in specs
    }
    candidate_mappings: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    with _connect_sqlite(state_db, read_only=True) as connection:
        legacy_tenants = _legacy_tenants(connection, specs)
        for spec in specs:
            columns = _columns(connection, spec.table)
            if not columns:
                domains[spec.domain]["schema_missing"] += 1
                continue
            for row in _select_rows(connection, spec):
                summary = domains[spec.domain]
                summary["total"] += 1
                presence = _scope_presence(row, spec, columns)
                if presence == "scoped":
                    summary["scoped"] += 1
                    continue
                if presence == "mixed":
                    summary["mixed_scope"] += 1
                    summary["quarantined"] += 1
                    quarantine.append(
                        {
                            "domain": spec.domain,
                            "row_identity": _safe_row_identity(row, spec, columns),
                            "business_key_digest": _business_key_digest(row, spec, columns),
                            "reason": "mixed_scope",
                        }
                    )
                    continue
                if presence == "schema_missing":
                    summary["schema_missing"] += 1
                    continue
                summary["legacy_null_workspace"] += 1
                candidate, item = _candidate_or_quarantine(
                    connection,
                    row,
                    spec,
                    columns,
                    binding,
                    legacy_tenants=legacy_tenants,
                )
                if candidate is not None:
                    summary["backfillable"] += 1
                    candidate_mappings.append(candidate)
                elif item is not None:
                    summary["quarantined"] += 1
                    quarantine.append(item)
    manifest = {
        "schema_version": MIGRATION_SCHEMA_VERSION,
        "operation": "check",
        "backend": backend,
        "created_at": created_at or utc_now_iso(),
        "expected": {
            "installation_scope_id": binding.installation_scope_id,
            "tenant_id": binding.tenant_id,
            "workspace_id": binding.workspace_id,
            "agent_instance_profile_keys": sorted(binding.agent_instance_ids),
        },
        "domains": domains,
        "candidate_mappings": sorted(
            candidate_mappings,
            key=lambda item: (
                item["domain"],
                str(item["row_identity"]),
                item["business_key_digest"],
            ),
        ),
        "quarantine": sorted(
            quarantine,
            key=lambda item: (
                item["domain"],
                item["reason"],
                str(item["row_identity"]),
                item["business_key_digest"],
            ),
        ),
        "content_policy": {
            "payload_included": False,
            "secrets_included": False,
        },
    }
    return finalize_manifest(manifest)


def _load_binding_from_control_db(
    control_db: str | Path,
    *,
    expected_installation_scope_id: str,
    expected_tenant_id: str,
    expected_workspace_id: str,
) -> MigrationBinding:
    with _connect_sqlite(control_db, read_only=True) as connection:
        workspace = connection.execute(
            """
            SELECT workspace_id, installation_scope_id, tenant_id, status, is_default
            FROM control_workspaces
            WHERE workspace_id=? AND installation_scope_id=? AND tenant_id=?
            """,
            (
                expected_workspace_id,
                expected_installation_scope_id,
                expected_tenant_id,
            ),
        ).fetchone()
        if workspace is None or workspace["status"] != "active" or int(workspace["is_default"]) != 1:
            raise ValueError("expected workspace is not the active default workspace")
        rows = connection.execute(
            """
            SELECT profile_key, project_id, agent_instance_id, status
            FROM control_agent_instances
            WHERE workspace_id=? AND installation_scope_id=? AND tenant_id=?
            """,
            (
                expected_workspace_id,
                expected_installation_scope_id,
                expected_tenant_id,
            ),
        ).fetchall()
    agents = {
        str(row["profile_key"]): str(row["agent_instance_id"])
        for row in rows
        if row["status"] == "enabled" and row["project_id"] == row["profile_key"]
    }
    if set(agents) != set(COMMUNITY_PROFILE_KEYS):
        raise ValueError("expected workspace does not have enabled crm/erp/mall agents")
    return MigrationBinding(
        installation_scope_id=expected_installation_scope_id,
        tenant_id=expected_tenant_id,
        workspace_id=expected_workspace_id,
        agent_instance_ids=agents,
    )


def binding_from_args(args: argparse.Namespace) -> MigrationBinding:
    if getattr(args, "sqlite_control_db", None):
        return _load_binding_from_control_db(
            args.sqlite_control_db,
            expected_installation_scope_id=args.expected_installation_scope_id,
            expected_tenant_id=args.expected_tenant_id,
            expected_workspace_id=args.expected_workspace_id,
        )
    agents = {
        key: getattr(args, f"agent_instance_id_{key}", None) or f"agent-{key}"
        for key in COMMUNITY_PROFILE_KEYS
    }
    return MigrationBinding(
        installation_scope_id=args.expected_installation_scope_id,
        tenant_id=args.expected_tenant_id,
        workspace_id=args.expected_workspace_id,
        agent_instance_ids=agents,
    )


def _require_backup_manifest(path: str | Path) -> str:
    backup = load_json_file(path)
    digest = backup.get("digest") or backup.get("sha256") or backup.get("source_digest")
    if not isinstance(digest, str) or not digest:
        raise ValueError("backup manifest digest is required")
    return digest


def _validate_expected(manifest: dict[str, Any], binding: MigrationBinding) -> None:
    expected = manifest.get("expected")
    if not isinstance(expected, dict):
        raise ValueError("manifest expected binding is missing")
    observed = {
        "installation_scope_id": binding.installation_scope_id,
        "tenant_id": binding.tenant_id,
        "workspace_id": binding.workspace_id,
        "agent_instance_profile_keys": sorted(binding.agent_instance_ids),
    }
    if expected != observed:
        raise ValueError("manifest expected binding mismatch")


def _ensure_apply_tables(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {OPERATION_TABLE} (
            operation_id TEXT PRIMARY KEY,
            manifest_digest TEXT NOT NULL,
            source_digest TEXT NOT NULL,
            backup_digest TEXT NOT NULL,
            approval_id TEXT NOT NULL,
            expected_json TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CHECKPOINT_TABLE} (
            operation_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            row_identity_json TEXT NOT NULL,
            business_key_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            PRIMARY KEY(operation_id, domain, row_identity_json)
        )
        """
    )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {QUARANTINE_TABLE} (
            operation_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            row_identity_json TEXT NOT NULL,
            business_key_digest TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(operation_id, domain, row_identity_json)
        )
        """
    )


def _row_selector(identity: dict[str, Any], spec: DomainSpec) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    for column in spec.identity_columns:
        if column in identity:
            clauses.append(f"{column} IS ?")
            params.append(identity[column])
    if not clauses:
        clauses.append("rowid IS ?")
        params.append(identity["rowid"])
    return " AND ".join(clauses), params


def _generated_id(candidate: dict[str, Any], spec: DomainSpec) -> str:
    digest = sha256_text(
        canonical_json(
            {
                "domain": candidate["domain"],
                "row_identity": candidate["row_identity"],
                "business_key_digest": candidate["business_key_digest"],
            }
        )
    )
    return f"{spec.generated_id_prefix}-{digest[:24]}"


def _update_candidate(connection: sqlite3.Connection, candidate: dict[str, Any]) -> str:
    spec = _DOMAIN_BY_NAME[str(candidate["domain"])]
    columns = _columns(connection, spec.table)
    identity = candidate["row_identity"]
    target = candidate["target"]
    selector_sql, params = _row_selector(identity, spec)
    assignments: dict[str, object] = {
        "installation_scope_id": target["installation_scope_id"],
        "workspace_id": target["workspace_id"],
        "profile_key": target["profile_key"],
        "agent_instance_id": target["agent_instance_id"],
        "workspace_version": target["workspace_version"],
        "agent_instance_version": target["agent_instance_version"],
    }
    if "project" in columns:
        assignments["project"] = target["project"]
    if spec.generated_id_column and spec.generated_id_column in columns:
        assignments[spec.generated_id_column] = _generated_id(candidate, spec)
    writable = {key: value for key, value in assignments.items() if key in columns}
    sql = (
        f"UPDATE {spec.table} SET "
        + ", ".join(f"{column}=?" for column in writable)
        + f" WHERE {selector_sql}"
    )
    cursor = connection.execute(sql, (*writable.values(), *params))
    if cursor.rowcount == 0:
        return "not_found"
    _rebuild_fts_for_candidate(connection, candidate)
    return "applied"


def _rebuild_fts_for_candidate(connection: sqlite3.Connection, candidate: dict[str, Any]) -> None:
    spec = _DOMAIN_BY_NAME[str(candidate["domain"])]
    identity = candidate["row_identity"]
    if spec.domain == "sessions.messages" and _table_exists(connection, "messages_fts_ws_v2"):
        rowid = identity.get("id") or identity.get("rowid")
        row = connection.execute(
            """
            SELECT content, replication_id, installation_scope_id, tenant_id, workspace_id,
                   conversation_id, project, profile_key, agent_instance_id,
                   workspace_version, agent_instance_version, role, created_at
            FROM messages
            WHERE id=?
            """,
            (rowid,),
        ).fetchone()
        if row is None or row["replication_id"] is None:
            return
        connection.execute(
            "DELETE FROM messages_fts_ws_v2 WHERE replication_id=?",
            (row["replication_id"],),
        )
        connection.execute(
            """
            INSERT INTO messages_fts_ws_v2(
                content,replication_id,installation_scope_id,tenant_id,workspace_id,
                conversation_id,project,profile_key,agent_instance_id,workspace_version,
                agent_instance_version,role,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                row["content"] or "",
                row["replication_id"],
                row["installation_scope_id"],
                row["tenant_id"],
                row["workspace_id"],
                row["conversation_id"],
                row["project"],
                row["profile_key"],
                row["agent_instance_id"],
                row["workspace_version"],
                row["agent_instance_version"],
                row["role"],
                row["created_at"],
            ),
        )


def apply_sqlite_manifest(
    *,
    state_db: str | Path,
    manifest: dict[str, Any],
    backup_manifest: str | Path,
    approval_id: str,
    binding: MigrationBinding,
) -> dict[str, Any]:
    verify_manifest_digest(manifest)
    _validate_expected(manifest, binding)
    if not isinstance(approval_id, str) or APPROVAL_ID_RE.fullmatch(approval_id) is None:
        raise ValueError("approval_id is required")
    backup_digest = _require_backup_manifest(backup_manifest)
    operation_id = sha256_text(
        canonical_json(
            {
                "manifest_digest": manifest["digest"],
                "backup_digest": backup_digest,
                "approval_id": approval_id,
            }
        )
    )
    with _connect_sqlite(state_db, read_only=True) as connection:
        if _table_exists(connection, OPERATION_TABLE):
            existing = connection.execute(
                f"""
                SELECT status FROM {OPERATION_TABLE}
                WHERE operation_id=? AND manifest_digest=? AND backup_digest=?
                  AND approval_id=?
                """,
                (operation_id, manifest["digest"], backup_digest, approval_id),
            ).fetchone()
            if existing is not None and existing["status"] == "completed":
                return {
                    "schema_version": MIGRATION_SCHEMA_VERSION,
                    "operation": "apply",
                    "backend": "sqlite",
                    "operation_id": operation_id,
                    "manifest_digest": manifest["digest"],
                    "source_digest": manifest["source_digest"],
                    "backup_digest": backup_digest,
                    "approval_id": approval_id,
                    "applied": 0,
                    "already_applied": len(manifest.get("candidate_mappings", [])),
                    "quarantined": len(manifest.get("quarantine", [])),
                    "status": "completed",
                }
    current = build_sqlite_check_manifest(state_db=state_db, binding=binding)
    if current["source_digest"] != manifest["source_digest"]:
        raise ValueError("manifest drift")
    now = utc_now_iso()
    applied = 0
    already_applied = 0
    quarantined = 0
    with _connect_sqlite(state_db, read_only=False) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            _ensure_apply_tables(connection)
            connection.execute(
                f"""
                INSERT OR IGNORE INTO {OPERATION_TABLE}(
                    operation_id, manifest_digest, source_digest, backup_digest,
                    approval_id, expected_json, status, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    operation_id,
                    manifest["digest"],
                    manifest["source_digest"],
                    backup_digest,
                    approval_id,
                    canonical_json(manifest["expected"]),
                    "applying",
                    now,
                    now,
                ),
            )
            for candidate in manifest.get("candidate_mappings", []):
                spec = _DOMAIN_BY_NAME[str(candidate["domain"])]
                row_identity_json = canonical_json(candidate["row_identity"])
                existing = connection.execute(
                    f"""
                    SELECT status FROM {CHECKPOINT_TABLE}
                    WHERE operation_id=? AND domain=? AND row_identity_json=?
                    """,
                    (operation_id, spec.domain, row_identity_json),
                ).fetchone()
                if existing is not None and existing["status"] == "applied":
                    already_applied += 1
                    continue
                status = _update_candidate(connection, candidate)
                connection.execute(
                    f"""
                    INSERT OR REPLACE INTO {CHECKPOINT_TABLE}(
                        operation_id, domain, row_identity_json, business_key_digest,
                        status, applied_at
                    ) VALUES (?,?,?,?,?,?)
                    """,
                    (
                        operation_id,
                        spec.domain,
                        row_identity_json,
                        candidate["business_key_digest"],
                        status,
                        utc_now_iso(),
                    ),
                )
                if status == "applied":
                    applied += 1
            for item in manifest.get("quarantine", []):
                quarantined += 1
                connection.execute(
                    f"""
                    INSERT OR IGNORE INTO {QUARANTINE_TABLE}(
                        operation_id, domain, row_identity_json, business_key_digest,
                        reason, created_at
                    ) VALUES (?,?,?,?,?,?)
                    """,
                    (
                        operation_id,
                        item["domain"],
                        canonical_json(item["row_identity"]),
                        item["business_key_digest"],
                        item["reason"],
                        now,
                    ),
                )
            status = "completed"
            connection.execute(
                f"""
                UPDATE {OPERATION_TABLE}
                SET status=?, updated_at=?
                WHERE operation_id=?
                """,
                (status, utc_now_iso(), operation_id),
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
    return {
        "schema_version": MIGRATION_SCHEMA_VERSION,
        "operation": "apply",
        "backend": "sqlite",
        "operation_id": operation_id,
        "manifest_digest": manifest["digest"],
        "source_digest": manifest["source_digest"],
        "backup_digest": backup_digest,
        "approval_id": approval_id,
        "applied": applied,
        "already_applied": already_applied,
        "quarantined": quarantined,
        "status": "completed",
    }


def enforce_check_from_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    verify_manifest_digest(manifest)
    blockers: list[dict[str, Any]] = []
    for domain, summary in manifest.get("domains", {}).items():
        if not isinstance(summary, dict):
            continue
        for key in ("legacy_null_workspace", "backfillable", "quarantined", "mixed_scope"):
            count = int(summary.get(key) or 0)
            if count > 0:
                blockers.append({"domain": domain, "reason": key, "count": count})
    return {
        "schema_version": MIGRATION_SCHEMA_VERSION,
        "operation": "enforce_check",
        "backend": manifest.get("backend", "sqlite"),
        "enforce_ready": not blockers,
        "blockers": blockers,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Workspace state legacy census, backfill, and enforce preflight",
        allow_abbrev=False,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--enforce-check", action="store_true")
    parser.add_argument("--backend", choices=("sqlite", "pg", "dual"), required=True)
    parser.add_argument("--sqlite-state-db")
    parser.add_argument("--sqlite-control-db")
    parser.add_argument("--pg-dsn")
    parser.add_argument("--manifest-out")
    parser.add_argument("--manifest")
    parser.add_argument("--backup-manifest")
    parser.add_argument("--approval-id")
    parser.add_argument("--expected-installation-scope-id")
    parser.add_argument("--expected-tenant-id")
    parser.add_argument("--expected-workspace-id")
    for key in COMMUNITY_PROFILE_KEYS:
        parser.add_argument(f"--agent-instance-id-{key}")
    return parser


def _reject_dangerous_args(argv: list[str] | None) -> None:
    dangerous = {"--force-map-biao-to-crm", "--ignore-tenant", "--skip-quarantine"}
    if argv and any(item.split("=", 1)[0] in dangerous for item in argv):
        raise SystemExit("dangerous migration option is not supported")


def _require_sqlite_backend(args: argparse.Namespace) -> None:
    if args.backend != "sqlite":
        raise SystemExit("only sqlite backend is implemented in this local 04F tool")
    if not args.sqlite_state_db:
        raise SystemExit("--sqlite-state-db is required")


def main(argv: list[str] | None = None) -> int:
    _reject_dangerous_args(argv)
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    _require_sqlite_backend(args)
    if args.check:
        if not args.manifest_out:
            raise SystemExit("--manifest-out is required for --check")
        binding = binding_from_args(args)
        manifest = build_sqlite_check_manifest(
            state_db=args.sqlite_state_db,
            binding=binding,
            backend=args.backend,
        )
        write_manifest(args.manifest_out, manifest)
        print(canonical_json({"status": "checked", "digest": manifest["digest"]}))
        return 0
    if args.apply:
        missing = [
            name
            for name in ("manifest", "backup_manifest", "approval_id")
            if not getattr(args, name)
        ]
        if missing:
            raise SystemExit(f"missing required apply arguments: {', '.join(missing)}")
        binding = binding_from_args(args)
        result = apply_sqlite_manifest(
            state_db=args.sqlite_state_db,
            manifest=load_json_file(args.manifest),
            backup_manifest=args.backup_manifest,
            approval_id=args.approval_id,
            binding=binding,
        )
        print(canonical_json(result))
        return 0
    if args.enforce_check:
        if not args.manifest:
            raise SystemExit("--manifest is required for --enforce-check")
        result = enforce_check_from_manifest(load_json_file(args.manifest))
        print(canonical_json(result))
        return 0 if result["enforce_ready"] else 2
    raise SystemExit("unsupported mode")
