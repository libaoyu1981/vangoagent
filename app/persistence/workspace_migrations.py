"""Workspace control-plane schema migrations.

The workspace control store has its own migration ledger.  It deliberately does
not share the generic persistence repository's schema version because the two
stores may be backed up, restored, and cut over independently.

Migration checksums cover both backend representations of the same logical
migration.  Changing an already-applied statement therefore fails closed on
both SQLite and PostgreSQL instead of silently mutating an authoritative store.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json


@dataclass(frozen=True, slots=True)
class Migration:
    """One immutable logical workspace-control migration."""

    version: int
    name: str
    sqlite_sql: str
    postgres_sql: str

    @property
    def checksum(self) -> str:
        canonical = json.dumps(
            {
                "name": self.name,
                "postgres_sql": _normalise_sql(self.postgres_sql),
                "sqlite_sql": _normalise_sql(self.sqlite_sql),
                "version": self.version,
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
        return sha256(canonical.encode("utf-8")).hexdigest()


def _normalise_sql(value: str) -> str:
    return "\n".join(line.rstrip() for line in value.strip().splitlines())


_SQLITE_V1 = """
CREATE TABLE IF NOT EXISTS control_schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS control_edition_quota (
    quota_key TEXT PRIMARY KEY CHECK (quota_key = 'installation'),
    installation_scope_id TEXT NOT NULL UNIQUE,
    edition TEXT NOT NULL,
    max_workspaces INTEGER NOT NULL CHECK (max_workspaces >= 0),
    max_enabled_agent_instances INTEGER NOT NULL
        CHECK (max_enabled_agent_instances >= 0),
    max_enabled_agents_per_ws INTEGER NOT NULL
        CHECK (max_enabled_agents_per_ws >= 0),
    workspace_count INTEGER NOT NULL
        CHECK (workspace_count >= 0 AND workspace_count <= max_workspaces),
    enabled_agent_count INTEGER NOT NULL
        CHECK (
            enabled_agent_count >= 0
            AND enabled_agent_count <= max_enabled_agent_instances
        ),
    version INTEGER NOT NULL CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reconciled_at TEXT
);

CREATE TABLE IF NOT EXISTS control_workspaces (
    workspace_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'provisioning',
            'active',
            'suspended',
            'archived',
            'resetting',
            'deleting',
            'import_failed',
            'error_after_side_effect',
            'purged'
        )
    ),
    is_default INTEGER NOT NULL CHECK (is_default IN (0, 1)),
    quota_consuming INTEGER NOT NULL CHECK (
        quota_consuming IN (0, 1)
        AND quota_consuming = CASE WHEN status = 'purged' THEN 0 ELSE 1 END
    ),
    owner_subject_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT,
    updated_at TEXT NOT NULL,
    archived_at TEXT,
    purged_at TEXT,
    UNIQUE (installation_scope_id, workspace_id),
    UNIQUE (workspace_id, installation_scope_id, tenant_id),
    FOREIGN KEY (installation_scope_id)
        REFERENCES control_edition_quota(installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_control_workspace_live_slug
    ON control_workspaces(tenant_id, slug)
    WHERE status <> 'purged';

CREATE UNIQUE INDEX IF NOT EXISTS uq_control_workspace_live_default
    ON control_workspaces(tenant_id)
    WHERE is_default = 1 AND status <> 'purged';

CREATE INDEX IF NOT EXISTS ix_control_workspace_installation
    ON control_workspaces(installation_scope_id, status);

CREATE TABLE IF NOT EXISTS control_agent_instances (
    agent_instance_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    profile_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'enabling',
            'enabled',
            'disabling',
            'error_after_side_effect',
            'disabled',
            'archived',
            'quarantined'
        )
    ),
    quota_consuming INTEGER NOT NULL CHECK (
        quota_consuming IN (0, 1)
        AND quota_consuming = CASE
            WHEN status IN (
                'enabling',
                'enabled',
                'disabling',
                'error_after_side_effect'
            ) THEN 1
            ELSE 0
        END
    ),
    config_revision_id TEXT,
    disabled_reason TEXT,
    version INTEGER NOT NULL CHECK (version >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, profile_key),
    UNIQUE (installation_scope_id, agent_instance_id),
    UNIQUE (
        agent_instance_id,
        workspace_id,
        installation_scope_id
    ),
    FOREIGN KEY (workspace_id, installation_scope_id, tenant_id)
        REFERENCES control_workspaces(
            workspace_id,
            installation_scope_id,
            tenant_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_agent_workspace_status
    ON control_agent_instances(workspace_id, status);

CREATE INDEX IF NOT EXISTS ix_control_agent_installation_status
    ON control_agent_instances(installation_scope_id, status);

CREATE TABLE IF NOT EXISTS control_workspace_operations (
    operation_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    operation_kind TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    actor_subject_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    agent_instance_id TEXT,
    edition TEXT NOT NULL,
    edition_limits_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('succeeded', 'rejected')
    ),
    result_json TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (
        installation_scope_id,
        operation_kind,
        idempotency_key
    ),
    UNIQUE (operation_id, installation_scope_id),
    FOREIGN KEY (installation_scope_id)
        REFERENCES control_edition_quota(installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, installation_scope_id)
        REFERENCES control_workspaces(workspace_id, installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    FOREIGN KEY (
        agent_instance_id,
        workspace_id,
        installation_scope_id
    )
        REFERENCES control_agent_instances(
            agent_instance_id,
            workspace_id,
            installation_scope_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_operation_created
    ON control_workspace_operations(created_at, operation_id);

CREATE TABLE IF NOT EXISTS control_outbox (
    outbox_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    published_at TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    last_error_code TEXT,
    UNIQUE (operation_id, event_type, aggregate_id),
    FOREIGN KEY (operation_id, installation_scope_id)
        REFERENCES control_workspace_operations(
            operation_id,
            installation_scope_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_outbox_unpublished
    ON control_outbox(published_at, created_at, outbox_id);
"""


_POSTGRES_V1 = """
CREATE TABLE IF NOT EXISTS control_schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS control_edition_quota (
    quota_key TEXT PRIMARY KEY CHECK (quota_key = 'installation'),
    installation_scope_id TEXT NOT NULL UNIQUE,
    edition TEXT NOT NULL,
    max_workspaces INTEGER NOT NULL CHECK (max_workspaces >= 0),
    max_enabled_agent_instances INTEGER NOT NULL
        CHECK (max_enabled_agent_instances >= 0),
    max_enabled_agents_per_ws INTEGER NOT NULL
        CHECK (max_enabled_agents_per_ws >= 0),
    workspace_count INTEGER NOT NULL
        CHECK (workspace_count >= 0 AND workspace_count <= max_workspaces),
    enabled_agent_count INTEGER NOT NULL
        CHECK (
            enabled_agent_count >= 0
            AND enabled_agent_count <= max_enabled_agent_instances
        ),
    version BIGINT NOT NULL CHECK (version >= 1),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    reconciled_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS control_workspaces (
    workspace_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'provisioning',
            'active',
            'suspended',
            'archived',
            'resetting',
            'deleting',
            'import_failed',
            'error_after_side_effect',
            'purged'
        )
    ),
    is_default BOOLEAN NOT NULL,
    quota_consuming BOOLEAN NOT NULL CHECK (
        quota_consuming = (status <> 'purged')
    ),
    owner_subject_id TEXT NOT NULL,
    version BIGINT NOT NULL CHECK (version >= 1),
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL,
    archived_at TIMESTAMPTZ,
    purged_at TIMESTAMPTZ,
    UNIQUE (installation_scope_id, workspace_id),
    UNIQUE (workspace_id, installation_scope_id, tenant_id),
    FOREIGN KEY (installation_scope_id)
        REFERENCES control_edition_quota(installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_control_workspace_live_slug
    ON control_workspaces(tenant_id, slug)
    WHERE status <> 'purged';

CREATE UNIQUE INDEX IF NOT EXISTS uq_control_workspace_live_default
    ON control_workspaces(tenant_id)
    WHERE is_default AND status <> 'purged';

CREATE INDEX IF NOT EXISTS ix_control_workspace_installation
    ON control_workspaces(installation_scope_id, status);

CREATE TABLE IF NOT EXISTS control_agent_instances (
    agent_instance_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    profile_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'enabling',
            'enabled',
            'disabling',
            'error_after_side_effect',
            'disabled',
            'archived',
            'quarantined'
        )
    ),
    quota_consuming BOOLEAN NOT NULL CHECK (
        quota_consuming = (
            status IN (
                'enabling',
                'enabled',
                'disabling',
                'error_after_side_effect'
            )
        )
    ),
    config_revision_id TEXT,
    disabled_reason TEXT,
    version BIGINT NOT NULL CHECK (version >= 1),
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE (workspace_id, profile_key),
    UNIQUE (installation_scope_id, agent_instance_id),
    UNIQUE (
        agent_instance_id,
        workspace_id,
        installation_scope_id
    ),
    FOREIGN KEY (workspace_id, installation_scope_id, tenant_id)
        REFERENCES control_workspaces(
            workspace_id,
            installation_scope_id,
            tenant_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_agent_workspace_status
    ON control_agent_instances(workspace_id, status);

CREATE INDEX IF NOT EXISTS ix_control_agent_installation_status
    ON control_agent_instances(installation_scope_id, status);

CREATE TABLE IF NOT EXISTS control_workspace_operations (
    operation_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    operation_kind TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    actor_subject_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    agent_instance_id TEXT,
    edition TEXT NOT NULL,
    edition_limits_json JSONB NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('succeeded', 'rejected')
    ),
    result_json JSONB,
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    UNIQUE (
        installation_scope_id,
        operation_kind,
        idempotency_key
    ),
    UNIQUE (operation_id, installation_scope_id),
    FOREIGN KEY (installation_scope_id)
        REFERENCES control_edition_quota(installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, installation_scope_id)
        REFERENCES control_workspaces(workspace_id, installation_scope_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    FOREIGN KEY (
        agent_instance_id,
        workspace_id,
        installation_scope_id
    )
        REFERENCES control_agent_instances(
            agent_instance_id,
            workspace_id,
            installation_scope_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_operation_created
    ON control_workspace_operations(created_at, operation_id);

CREATE TABLE IF NOT EXISTS control_outbox (
    outbox_id TEXT PRIMARY KEY,
    installation_scope_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    published_at TIMESTAMPTZ,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    last_error_code TEXT,
    UNIQUE (operation_id, event_type, aggregate_id),
    FOREIGN KEY (operation_id, installation_scope_id)
        REFERENCES control_workspace_operations(
            operation_id,
            installation_scope_id
        )
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS ix_control_outbox_unpublished
    ON control_outbox(published_at, created_at, outbox_id);
"""


WORKSPACE_CONTROL_MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="workspace_control_authority",
        sqlite_sql=_SQLITE_V1,
        postgres_sql=_POSTGRES_V1,
    ),
)
