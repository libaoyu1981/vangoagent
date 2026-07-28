from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import threading

import pytest

from app.persistence.workspace_migrations import WORKSPACE_CONTROL_MIGRATIONS
from app.persistence.workspace_sqlite_repo import (
    SQLiteWorkspaceControlRepository,
)
from app.workspaces.contracts import (
    ActorContext,
    AgentCatalogEntry,
    AgentCatalogPolicy,
    AgentInstanceStatus,
    CreateWorkspaceCommand,
    DisableAgentCommand,
    EditionQuotaSnapshot,
    EnableAgentCommand,
    UpdateWorkspaceCommand,
    WorkspaceBootstrapCommand,
    WorkspaceControlError,
)


@pytest.fixture
def quota_snapshot() -> EditionQuotaSnapshot:
    return EditionQuotaSnapshot(
        edition="community",
        max_workspaces=1,
        max_enabled_agent_instances=3,
        max_enabled_agents_per_workspace=3,
    )


@pytest.fixture
def catalog() -> AgentCatalogPolicy:
    return AgentCatalogPolicy(
        (
            AgentCatalogEntry("crm", "yudao-crm"),
            AgentCatalogEntry("erp", "yudao-erp"),
            AgentCatalogEntry("mall", "yudao-mall"),
        )
    )


@pytest.fixture
def actor() -> ActorContext:
    return ActorContext(tenant_id="tenant-a", subject_id="user-a")


def _repo(tmp_path: Path) -> SQLiteWorkspaceControlRepository:
    return SQLiteWorkspaceControlRepository(tmp_path / "community-control.db")


def _bootstrap(
    repo: SQLiteWorkspaceControlRepository,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    *,
    key: str = "bootstrap-1",
):
    return repo.bootstrap_default(
        WorkspaceBootstrapCommand(actor=actor, idempotency_key=key),
        quota_snapshot,
        catalog,
    )


def _raw_counts(db_path: str) -> dict[str, int]:
    connection = sqlite3.connect(db_path)
    try:
        return {
            table: int(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            for table in (
                "control_edition_quota",
                "control_workspaces",
                "control_agent_instances",
                "control_workspace_operations",
                "control_outbox",
            )
        }
    finally:
        connection.close()


def test_schema_has_six_tables_and_empty_store_is_uninitialized(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
) -> None:
    repo = _repo(tmp_path)
    connection = sqlite3.connect(repo.db_path)
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        ledger = connection.execute(
            """
            SELECT version, name, checksum
            FROM control_schema_migrations
            """
        ).fetchall()
    finally:
        connection.close()

    assert {
        "control_schema_migrations",
        "control_edition_quota",
        "control_workspaces",
        "control_agent_instances",
        "control_workspace_operations",
        "control_outbox",
    }.issubset(tables)
    assert ledger == [
        (
            WORKSPACE_CONTROL_MIGRATIONS[0].version,
            WORKSPACE_CONTROL_MIGRATIONS[0].name,
            WORKSPACE_CONTROL_MIGRATIONS[0].checksum,
        )
    ]
    assert repo.get_quota() is None
    report = repo.integrity_report(quota_snapshot, catalog)
    assert report.state == "uninitialized"
    assert report.ok is True
    assert report.increase_operations_allowed is True


def test_schema_migration_is_idempotent_and_checksum_fails_closed(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    repo.ensure_schema()
    assert _raw_counts(repo.db_path)["control_edition_quota"] == 0

    connection = sqlite3.connect(repo.db_path)
    try:
        connection.execute(
            """
            UPDATE control_schema_migrations
            SET checksum = 'tampered'
            WHERE version = 1
            """
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(WorkspaceControlError) as caught:
        SQLiteWorkspaceControlRepository(repo.db_path)
    assert caught.value.code == "CONTROL_SCHEMA_CHECKSUM_MISMATCH"


def test_readiness_detects_dropped_required_index(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
) -> None:
    repo = _repo(tmp_path)
    connection = sqlite3.connect(repo.db_path)
    try:
        connection.execute("DROP INDEX uq_control_workspace_live_slug")
        connection.commit()
    finally:
        connection.close()

    report = repo.integrity_report(quota_snapshot, catalog)
    assert report.schema_ok is False
    assert report.increase_operations_allowed is False
    assert "CONTROL_SCHEMA_INDEX_INVALID" in report.error_codes
    with pytest.raises(WorkspaceControlError) as caught:
        SQLiteWorkspaceControlRepository(repo.db_path)
    assert caught.value.code == "CONTROL_SCHEMA_INTEGRITY_FAILED"


def test_readiness_detects_rebuilt_table_without_composite_foreign_key(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
) -> None:
    repo = _repo(tmp_path)
    connection = sqlite3.connect(repo.db_path)
    connection.execute("PRAGMA foreign_keys=OFF")
    try:
        connection.executescript(
            """
            DROP INDEX ix_control_outbox_unpublished;
            ALTER TABLE control_outbox RENAME TO control_outbox_original;
            CREATE TABLE control_outbox (
                outbox_id TEXT PRIMARY KEY,
                installation_scope_id TEXT NOT NULL,
                operation_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                aggregate_type TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                published_at TEXT,
                attempt_count INTEGER NOT NULL DEFAULT 0
                    CHECK (attempt_count >= 0),
                last_error_code TEXT,
                UNIQUE (operation_id, event_type, aggregate_id)
            );
            CREATE INDEX ix_control_outbox_unpublished
                ON control_outbox(
                    published_at,
                    created_at,
                    outbox_id
                );
            DROP TABLE control_outbox_original;
            """
        )
    finally:
        connection.close()

    report = repo.integrity_report(quota_snapshot, catalog)
    assert report.schema_ok is False
    assert report.relationships_ok is False
    assert report.increase_operations_allowed is False
    assert "CONTROL_SCHEMA_FOREIGN_KEY_INVALID" in report.error_codes


def test_mutation_hot_path_does_not_run_full_database_integrity_check(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.persistence import workspace_sqlite_repo as sqlite_module

    repo = _repo(tmp_path)
    original = sqlite_module._sqlite_schema_invariant_errors
    deep_calls: list[bool] = []

    def tracked(
        connection: sqlite3.Connection,
        *,
        deep: bool = True,
    ) -> tuple[str, ...]:
        deep_calls.append(deep)
        return original(connection, deep=deep)

    monkeypatch.setattr(
        sqlite_module,
        "_sqlite_schema_invariant_errors",
        tracked,
    )
    _bootstrap(repo, quota_snapshot, catalog, actor)
    assert deep_calls == [False]

    assert repo.integrity_report(quota_snapshot, catalog).state == "ready"
    assert deep_calls == [False, True]


def test_concurrent_first_migration_applies_once(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent-migration.db"
    barrier = threading.Barrier(8)

    def construct(_: int) -> None:
        barrier.wait()
        SQLiteWorkspaceControlRepository(db_path)

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(construct, range(8)))

    connection = sqlite3.connect(db_path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM control_schema_migrations"
        ).fetchone()[0] == len(WORKSPACE_CONTROL_MIGRATIONS)
    finally:
        connection.close()


def test_bootstrap_is_atomic_persistent_and_replay_safe(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    first = _bootstrap(repo, quota_snapshot, catalog, actor)
    replay = _bootstrap(repo, quota_snapshot, catalog, actor)

    assert replay.replayed is True
    assert replay.workspace.workspace_id == first.workspace.workspace_id
    assert tuple(item.profile_key for item in first.agent_instances) == (
        "crm",
        "erp",
        "mall",
    )
    assert {item.status for item in first.agent_instances} == {
        AgentInstanceStatus.ENABLED
    }
    quota = repo.get_quota()
    assert quota is not None
    assert (quota.workspace_count, quota.enabled_agent_count) == (1, 3)
    assert _raw_counts(repo.db_path) == {
        "control_edition_quota": 1,
        "control_workspaces": 1,
        "control_agent_instances": 3,
        "control_workspace_operations": 1,
        "control_outbox": 1,
    }

    reopened = SQLiteWorkspaceControlRepository(repo.db_path)
    assert (
        reopened.get_default_workspace(actor.tenant_id).workspace_id
        == first.workspace.workspace_id
    )
    assert len(reopened.list_agent_instances(first.workspace.workspace_id)) == 3
    assert reopened.integrity_report(quota_snapshot, catalog).state == "ready"


def test_old_operation_replays_its_snapshot_after_later_state_change(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    original = bootstrap.agent_instances[0]
    repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-crm",
            agent_instance_id=original.agent_instance_id,
            expected_version=original.version,
        ),
        quota_snapshot,
    )

    replay = _bootstrap(repo, quota_snapshot, catalog, actor)
    replayed_crm = next(
        item for item in replay.agent_instances if item.profile_key == "crm"
    )
    assert replay.replayed is True
    assert replayed_crm.status is AgentInstanceStatus.ENABLED
    assert (
        repo.get_agent_instance(original.agent_instance_id).status
        is AgentInstanceStatus.DISABLED
    )


def test_new_bootstrap_key_accepts_renamed_workspace_and_user_disabled_agent(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    first = _bootstrap(repo, quota_snapshot, catalog, actor)
    renamed = repo.update_workspace(
        UpdateWorkspaceCommand(
            actor=actor,
            idempotency_key="rename-before-restart",
            workspace_id=first.workspace.workspace_id,
            name="Renamed Community Workspace",
            expected_version=first.workspace.version,
        ),
        quota_snapshot,
    )
    disabled = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-before-restart",
            agent_instance_id=first.agent_instances[0].agent_instance_id,
            expected_version=first.agent_instances[0].version,
        ),
        quota_snapshot,
    )

    current = _bootstrap(
        repo,
        quota_snapshot,
        catalog,
        actor,
        key="bootstrap-after-user-mutations",
    )

    assert current.replayed is False
    assert current.workspace == renamed
    assert (
        next(
            agent
            for agent in current.agent_instances
            if agent.agent_instance_id == disabled.agent_instance_id
        )
        == disabled
    )
    assert {agent.status for agent in current.agent_instances} == {
        AgentInstanceStatus.ENABLED,
        AgentInstanceStatus.DISABLED,
    }

    connection = sqlite3.connect(repo.db_path)
    try:
        connection.execute(
            """
            UPDATE control_agent_instances
            SET status = 'archived', version = version + 1
            WHERE agent_instance_id = ?
            """,
            (disabled.agent_instance_id,),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(WorkspaceControlError) as unsupported:
        _bootstrap(
            repo,
            quota_snapshot,
            catalog,
            actor,
            key="bootstrap-after-unsupported-agent-state",
        )
    assert unsupported.value.code == "COMMUNITY_BOOTSTRAP_INTEGRITY_ERROR"


def test_update_workspace_is_atomic_idempotent_and_noop_audited(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    original = _bootstrap(repo, quota_snapshot, catalog, actor).workspace
    rename = UpdateWorkspaceCommand(
        actor=actor,
        idempotency_key="rename-workspace-v1",
        workspace_id=original.workspace_id,
        name="Customer Operations",
        expected_version=original.version,
    )

    updated = repo.update_workspace(rename, quota_snapshot)
    replayed = repo.update_workspace(rename, quota_snapshot)
    no_change = repo.update_workspace(
        UpdateWorkspaceCommand(
            actor=actor,
            idempotency_key="rename-workspace-noop",
            workspace_id=original.workspace_id,
            name="Customer Operations",
            expected_version=updated.version,
        ),
        quota_snapshot,
    )
    later = repo.update_workspace(
        UpdateWorkspaceCommand(
            actor=actor,
            idempotency_key="rename-workspace-v2",
            workspace_id=original.workspace_id,
            name="Revenue Operations",
            expected_version=updated.version,
        ),
        quota_snapshot,
    )
    historical = repo.update_workspace(rename, quota_snapshot)

    assert updated.name == "Customer Operations"
    assert updated.version == original.version + 1
    assert updated.updated_by == actor.subject_id
    assert updated.slug == original.slug
    assert updated.tenant_id == original.tenant_id
    assert updated.installation_scope_id == original.installation_scope_id
    assert updated.owner_subject_id == original.owner_subject_id
    assert updated.is_default is True
    assert updated.status == original.status
    assert replayed == updated
    assert no_change == updated
    assert later.version == updated.version + 1
    assert historical == updated
    assert repo.get_workspace(original.workspace_id) == later

    with pytest.raises(WorkspaceControlError) as reused:
        repo.update_workspace(
            UpdateWorkspaceCommand(
                actor=actor,
                idempotency_key=rename.idempotency_key,
                workspace_id=original.workspace_id,
                name="Different Request",
                expected_version=original.version,
            ),
            quota_snapshot,
        )
    assert reused.value.code == "IDEMPOTENCY_KEY_REUSED"

    connection = sqlite3.connect(repo.db_path)
    try:
        operation_count = int(
            connection.execute(
                """
                SELECT COUNT(*)
                FROM control_workspace_operations
                WHERE operation_kind = 'update_workspace'
                """
            ).fetchone()[0]
        )
        payloads = [
            json.loads(payload)
            for (payload,) in connection.execute(
                """
                SELECT payload_json
                FROM control_outbox
                WHERE event_type = 'workspace.updated'
                ORDER BY created_at, outbox_id
                """
            ).fetchall()
        ]
    finally:
        connection.close()
    assert operation_count == 3
    assert len(payloads) == 3
    assert all(set(payload) == {"workspace_id", "changed"} for payload in payloads)
    assert [payload["changed"] for payload in payloads] == [True, False, True]


@pytest.mark.parametrize(
    ("guard", "expected_code"),
    (
        ("tenant", "WORKSPACE_TENANT_MISMATCH"),
        ("version", "WORKSPACE_VERSION_CONFLICT"),
        ("default", "COMMUNITY_DEFAULT_WORKSPACE_REQUIRED"),
        ("status", "WORKSPACE_NOT_ACTIVE"),
        ("installation", "WORKSPACE_INSTALLATION_SCOPE_MISMATCH"),
    ),
)
def test_update_workspace_guards_fail_closed_before_resource_change(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    guard: str,
    expected_code: str,
) -> None:
    repo = _repo(tmp_path)
    original = _bootstrap(repo, quota_snapshot, catalog, actor).workspace
    command_actor = actor
    expected_version = original.version
    if guard == "tenant":
        command_actor = ActorContext("tenant-other", "user-other")
    elif guard == "version":
        expected_version += 1
    elif guard in {"default", "status", "installation"}:
        connection = sqlite3.connect(repo.db_path)
        try:
            if guard == "default":
                connection.execute(
                    """
                    UPDATE control_workspaces
                    SET is_default = 0
                    WHERE workspace_id = ?
                    """,
                    (original.workspace_id,),
                )
            elif guard == "status":
                connection.execute(
                    """
                    UPDATE control_workspaces
                    SET status = 'suspended'
                    WHERE workspace_id = ?
                    """,
                    (original.workspace_id,),
                )
            else:
                connection.execute(
                    """
                    UPDATE control_workspaces
                    SET installation_scope_id = 'ins_other'
                    WHERE workspace_id = ?
                    """,
                    (original.workspace_id,),
                )
            connection.commit()
        finally:
            connection.close()

    command = UpdateWorkspaceCommand(
        actor=command_actor,
        idempotency_key=f"rename-guard-{guard}",
        workspace_id=original.workspace_id,
        name="Must Not Persist",
        expected_version=expected_version,
    )
    for _ in range(2):
        with pytest.raises(WorkspaceControlError) as caught:
            repo.update_workspace(command, quota_snapshot)
        assert caught.value.code == expected_code

    persisted = repo.get_workspace(original.workspace_id)
    assert persisted is not None
    assert persisted.name == original.name
    counts = _raw_counts(repo.db_path)
    assert counts["control_workspace_operations"] == 2
    assert counts["control_outbox"] == 1


@pytest.mark.parametrize(
    "fault_stage",
    (
        "after_workspace_update",
        "after_operation_insert",
        "before_outbox_insert",
    ),
)
def test_update_workspace_faults_roll_back_resource_operation_and_outbox(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    fault_stage: str,
) -> None:
    db_path = tmp_path / f"rename-{fault_stage}.db"
    original_repo = SQLiteWorkspaceControlRepository(db_path)
    original = _bootstrap(
        original_repo,
        quota_snapshot,
        catalog,
        actor,
    ).workspace

    def inject(stage: str) -> None:
        if stage == fault_stage:
            raise RuntimeError(f"fault:{stage}")

    failing_repo = SQLiteWorkspaceControlRepository(
        db_path,
        fault_injector=inject,
    )
    command = UpdateWorkspaceCommand(
        actor=actor,
        idempotency_key=f"rename-fault-{fault_stage}",
        workspace_id=original.workspace_id,
        name="Must Roll Back",
        expected_version=original.version,
    )
    with pytest.raises(RuntimeError, match=f"fault:{fault_stage}"):
        failing_repo.update_workspace(command, quota_snapshot)

    persisted = original_repo.get_workspace(original.workspace_id)
    assert persisted == original
    counts = _raw_counts(original_repo.db_path)
    assert counts["control_workspace_operations"] == 1
    assert counts["control_outbox"] == 1

    recovered = original_repo.update_workspace(command, quota_snapshot)
    assert recovered.name == "Must Roll Back"
    assert recovered.version == original.version + 1


def test_new_keys_for_complete_and_noop_mutations_emit_explicit_outbox(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    first = _bootstrap(repo, quota_snapshot, catalog, actor)
    complete = _bootstrap(
        repo,
        quota_snapshot,
        catalog,
        actor,
        key="bootstrap-complete-new-key",
    )
    assert complete.replayed is False
    assert complete.workspace.workspace_id == first.workspace.workspace_id

    crm = first.agent_instances[0]
    enabled_noop = repo.enable_agent(
        EnableAgentCommand(
            actor=actor,
            idempotency_key="enable-already-enabled",
            workspace_id=first.workspace.workspace_id,
            profile_key=crm.profile_key,
            expected_version=crm.version,
        ),
        quota_snapshot,
        catalog,
    )
    assert enabled_noop == crm

    disabled = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-change",
            agent_instance_id=crm.agent_instance_id,
            expected_version=crm.version,
        ),
        quota_snapshot,
    )
    disabled_noop = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-already-disabled",
            agent_instance_id=crm.agent_instance_id,
            expected_version=disabled.version,
        ),
        quota_snapshot,
    )
    assert disabled_noop == disabled

    connection = sqlite3.connect(repo.db_path)
    try:
        payloads = [
            json_payload
            for (json_payload,) in connection.execute(
                "SELECT payload_json FROM control_outbox ORDER BY created_at"
            ).fetchall()
        ]
    finally:
        connection.close()
    assert len(payloads) == 5
    assert any('"changed":false' in payload for payload in payloads)
    assert any('"changed":true' in payload for payload in payloads)


@pytest.mark.parametrize("terminal_status", ("archived", "quarantined"))
def test_disable_rejects_non_consuming_terminal_states(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    terminal_status: str,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    crm = bootstrap.agent_instances[0]
    disabled = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-before-terminal",
            agent_instance_id=crm.agent_instance_id,
            expected_version=crm.version,
        ),
        quota_snapshot,
    )
    connection = sqlite3.connect(repo.db_path)
    try:
        connection.execute(
            """
            UPDATE control_agent_instances
            SET status = ?, version = version + 1
            WHERE agent_instance_id = ?
            """,
            (terminal_status, crm.agent_instance_id),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(WorkspaceControlError) as caught:
        repo.disable_agent(
            DisableAgentCommand(
                actor=actor,
                idempotency_key=f"disable-{terminal_status}",
                agent_instance_id=crm.agent_instance_id,
                expected_version=disabled.version + 1,
            ),
            quota_snapshot,
        )
    assert caught.value.code == "AGENT_STATE_CONFLICT"


def test_same_idempotency_key_with_different_hash_is_rejected_first(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    first = repo.create_workspace(
        CreateWorkspaceCommand(
            actor=actor,
            idempotency_key="create-1",
            slug="one",
            name="One",
        ),
        quota_snapshot,
    )
    with pytest.raises(WorkspaceControlError) as caught:
        repo.create_workspace(
            CreateWorkspaceCommand(
                actor=actor,
                idempotency_key="create-1",
                slug="one",
                name="Changed",
            ),
            quota_snapshot,
        )
    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert repo.get_workspace(first.workspace_id).name == "One"


def test_twenty_concurrent_workspace_creates_consume_only_one_slot(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    barrier = threading.Barrier(20)

    def create(index: int) -> str:
        barrier.wait()
        try:
            repo.create_workspace(
                CreateWorkspaceCommand(
                    actor=actor,
                    idempotency_key=f"create-{index}",
                    slug=f"workspace-{index}",
                    name=f"Workspace {index}",
                ),
                quota_snapshot,
            )
        except WorkspaceControlError as error:
            return error.code
        return "created"

    with ThreadPoolExecutor(max_workers=20) as executor:
        outcomes = list(executor.map(create, range(20)))

    assert outcomes.count("created") == 1
    assert set(outcomes) <= {
        "created",
        "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED",
    }
    quota = repo.get_quota()
    assert quota is not None
    assert quota.workspace_count == 1
    assert len(repo.list_workspaces()) == 1


def test_twenty_concurrent_enables_never_exceed_three(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    disabled = [
        repo.disable_agent(
            DisableAgentCommand(
                actor=actor,
                idempotency_key=f"disable-{item.profile_key}",
                agent_instance_id=item.agent_instance_id,
                expected_version=item.version,
            ),
            quota_snapshot,
        )
        for item in bootstrap.agent_instances
    ]
    assert repo.get_quota().enabled_agent_count == 0
    barrier = threading.Barrier(20)

    def enable(index: int) -> str:
        profile = disabled[index % len(disabled)].profile_key
        barrier.wait()
        try:
            repo.enable_agent(
                EnableAgentCommand(
                    actor=actor,
                    idempotency_key=f"enable-{index}",
                    workspace_id=bootstrap.workspace.workspace_id,
                    profile_key=profile,
                ),
                quota_snapshot,
                catalog,
            )
        except WorkspaceControlError as error:
            return error.code
        return "enabled"

    with ThreadPoolExecutor(max_workers=20) as executor:
        outcomes = list(executor.map(enable, range(20)))

    assert outcomes == ["enabled"] * 20
    quota = repo.get_quota()
    assert quota is not None
    assert quota.enabled_agent_count == 3
    assert (
        sum(
            item.quota_consuming
            for item in repo.list_agent_instances(bootstrap.workspace.workspace_id)
        )
        == 3
    )


def test_integrity_reads_one_snapshot_during_concurrent_mutations(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    crm = bootstrap.agent_instances[0]
    barrier = threading.Barrier(2)

    def mutate() -> None:
        current = crm
        barrier.wait()
        for index in range(15):
            current = repo.disable_agent(
                DisableAgentCommand(
                    actor=actor,
                    idempotency_key=f"snapshot-disable-{index}",
                    agent_instance_id=current.agent_instance_id,
                    expected_version=current.version,
                ),
                quota_snapshot,
            )
            current = repo.enable_agent(
                EnableAgentCommand(
                    actor=actor,
                    idempotency_key=f"snapshot-enable-{index}",
                    workspace_id=bootstrap.workspace.workspace_id,
                    profile_key=current.profile_key,
                    expected_version=current.version,
                ),
                quota_snapshot,
                catalog,
            )

    def inspect() -> list[str]:
        barrier.wait()
        return [repo.integrity_report(quota_snapshot, catalog).state for _ in range(40)]

    with ThreadPoolExecutor(max_workers=2) as executor:
        writer = executor.submit(mutate)
        reader = executor.submit(inspect)
        writer.result()
        states = reader.result()
    assert set(states) == {"ready"}


def test_profile_tenant_and_version_fail_closed(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    crm = bootstrap.agent_instances[0]
    disabled = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-good",
            agent_instance_id=crm.agent_instance_id,
            expected_version=crm.version,
        ),
        quota_snapshot,
    )

    with pytest.raises(WorkspaceControlError) as biao:
        repo.enable_agent(
            EnableAgentCommand(
                actor=actor,
                idempotency_key="enable-biao",
                workspace_id=bootstrap.workspace.workspace_id,
                profile_key="biao",
            ),
            quota_snapshot,
            catalog,
        )
    assert biao.value.code == "COMMUNITY_AGENT_PROFILE_NOT_ALLOWED"

    other_tenant = ActorContext("tenant-b", "user-b")
    with pytest.raises(WorkspaceControlError) as tenant:
        repo.enable_agent(
            EnableAgentCommand(
                actor=other_tenant,
                idempotency_key="enable-cross-tenant",
                workspace_id=bootstrap.workspace.workspace_id,
                profile_key="crm",
                expected_version=disabled.version,
            ),
            quota_snapshot,
            catalog,
        )
    assert tenant.value.code == "WORKSPACE_TENANT_MISMATCH"

    with pytest.raises(WorkspaceControlError) as version:
        repo.enable_agent(
            EnableAgentCommand(
                actor=actor,
                idempotency_key="enable-stale-version",
                workspace_id=bootstrap.workspace.workspace_id,
                profile_key="crm",
                expected_version=crm.version,
            ),
            quota_snapshot,
            catalog,
        )
    assert version.value.code == "AGENT_VERSION_CONFLICT"
    assert repo.get_quota().enabled_agent_count == 2


@pytest.mark.parametrize(
    "fault_stage",
    (
        "after_workspace_insert",
        "after_agent_insert",
        "after_counter_update",
        "after_operation_insert",
        "before_outbox_insert",
    ),
)
def test_bootstrap_fault_injection_rolls_back_everything(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
    fault_stage: str,
) -> None:
    db_path = tmp_path / f"{fault_stage}.db"

    def inject(stage: str) -> None:
        if stage == fault_stage:
            raise RuntimeError(f"fault:{stage}")

    repo = SQLiteWorkspaceControlRepository(
        db_path,
        fault_injector=inject,
    )
    with pytest.raises(RuntimeError, match=f"fault:{fault_stage}"):
        _bootstrap(repo, quota_snapshot, catalog, actor)

    assert _raw_counts(repo.db_path) == {
        "control_edition_quota": 0,
        "control_workspaces": 0,
        "control_agent_instances": 0,
        "control_workspace_operations": 0,
        "control_outbox": 0,
    }


def test_drift_blocks_increase_but_disable_still_reduces_risk(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    connection = sqlite3.connect(repo.db_path)
    try:
        connection.execute(
            """
            UPDATE control_edition_quota
            SET enabled_agent_count = 2
            WHERE quota_key = 'installation'
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = repo.integrity_report(quota_snapshot, catalog)
    assert report.increase_operations_allowed is False
    assert "COMMUNITY_QUOTA_DRIFT" in report.error_codes

    with pytest.raises(WorkspaceControlError) as blocked:
        repo.enable_agent(
            EnableAgentCommand(
                actor=actor,
                idempotency_key="enable-drifted",
                workspace_id=bootstrap.workspace.workspace_id,
                profile_key="crm",
            ),
            quota_snapshot,
            catalog,
        )
    assert blocked.value.code == "COMMUNITY_QUOTA_DRIFT"

    crm = bootstrap.agent_instances[0]
    disabled = repo.disable_agent(
        DisableAgentCommand(
            actor=actor,
            idempotency_key="disable-drifted",
            agent_instance_id=crm.agent_instance_id,
            expected_version=crm.version,
        ),
        quota_snapshot,
    )
    assert disabled.status is AgentInstanceStatus.DISABLED
    assert repo.get_quota().enabled_agent_count == 2
    assert repo.integrity_report(quota_snapshot, catalog).state == "ready"


def test_disable_on_empty_store_does_not_initialize_quota(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    with pytest.raises(WorkspaceControlError) as caught:
        repo.disable_agent(
            DisableAgentCommand(
                actor=actor,
                idempotency_key="disable-before-bootstrap",
                agent_instance_id="agi_missing",
                expected_version=1,
            ),
            quota_snapshot,
        )
    assert caught.value.code == "WORKSPACE_CONTROL_UNINITIALIZED"
    assert repo.get_quota() is None
    assert _raw_counts(repo.db_path) == {
        "control_edition_quota": 0,
        "control_workspaces": 0,
        "control_agent_instances": 0,
        "control_workspace_operations": 0,
        "control_outbox": 0,
    }


def test_domain_rejection_after_partial_apply_rolls_back_to_savepoint(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    class RejectAfterWritesRepository(SQLiteWorkspaceControlRepository):
        @staticmethod
        def _update_quota_counts(
            connection: sqlite3.Connection,
            quota,
            *,
            workspace_delta: int,
            enabled_agent_delta: int,
        ) -> None:
            del connection, quota, workspace_delta, enabled_agent_delta
            raise WorkspaceControlError(
                "SIMULATED_DOMAIN_REJECTION",
                "simulated rejection after aggregate writes",
            )

    repo = RejectAfterWritesRepository(tmp_path / "savepoint.db")
    command = WorkspaceBootstrapCommand(
        actor=actor,
        idempotency_key="bootstrap-savepoint",
    )
    for _ in range(2):
        with pytest.raises(WorkspaceControlError) as caught:
            repo.bootstrap_default(command, quota_snapshot, catalog)
        assert caught.value.code == "SIMULATED_DOMAIN_REJECTION"

    assert _raw_counts(repo.db_path) == {
        "control_edition_quota": 1,
        "control_workspaces": 0,
        "control_agent_instances": 0,
        "control_workspace_operations": 1,
        "control_outbox": 0,
    }
    quota = repo.get_quota()
    assert quota is not None
    assert (quota.workspace_count, quota.enabled_agent_count) == (0, 0)


def test_domain_rejection_is_stable_and_has_no_success_outbox(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    first = repo.create_workspace(
        CreateWorkspaceCommand(
            actor=actor,
            idempotency_key="create-first",
            slug="first",
            name="First",
        ),
        quota_snapshot,
    )
    command = CreateWorkspaceCommand(
        actor=actor,
        idempotency_key="create-second",
        slug="second",
        name="Second",
    )
    for _ in range(2):
        with pytest.raises(WorkspaceControlError) as rejected:
            repo.create_workspace(command, quota_snapshot)
        assert rejected.value.code == "COMMUNITY_WORKSPACE_LIMIT_EXCEEDED"

    counts = _raw_counts(repo.db_path)
    assert counts["control_workspaces"] == 1
    assert counts["control_workspace_operations"] == 2
    assert counts["control_outbox"] == 1
    assert repo.get_workspace(first.workspace_id) == first


def test_schema_constraints_reject_cross_installation_operation_parent(
    tmp_path: Path,
    quota_snapshot: EditionQuotaSnapshot,
    catalog: AgentCatalogPolicy,
    actor: ActorContext,
) -> None:
    repo = _repo(tmp_path)
    bootstrap = _bootstrap(repo, quota_snapshot, catalog, actor)
    connection = sqlite3.connect(repo.db_path)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        operation = connection.execute(
            """
            SELECT *
            FROM control_workspace_operations
            WHERE status = 'succeeded'
            """
        ).fetchone()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                UPDATE control_workspace_operations
                SET installation_scope_id = 'ins_other'
                WHERE operation_id = ?
                """,
                (operation[0],),
            )
    finally:
        connection.rollback()
        connection.close()
    assert repo.get_workspace(bootstrap.workspace.workspace_id) is not None
