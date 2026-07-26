from __future__ import annotations

import subprocess
import sys
from dataclasses import asdict

import pytest

from app.persistence.approval_dual_write import (
    ApprovalDualWriteContract,
    ApprovalMigrationMetadata,
    do_not_replay_executed_approval,
)
from app.persistence.control_object_migration import (
    ControlObjectSnapshot,
    MigrationCheckpoint,
    MigrationDisposition,
    MigrationError,
    MigrationFamily,
    MigrationMode,
    MigrationPlan,
    MigrationTool,
    assert_metadata_only,
    reconcile_by_scoped_digest,
)
from app.persistence.memory_knowledge_migration import (
    MemoryKnowledgeMigrationRecord,
    build_memory_knowledge_migration_preview,
)
from app.persistence.profile_config_migration import (
    ProfileConfigMigrationRecord,
    build_profile_config_migration_preview,
)
from app.persistence.skill_mcp_automation_im_migration import (
    ResourceAliasMigrationRecord,
    build_resource_alias_migration_preview,
)


def _snapshot(legacy_id: str = "legacy-1", *, digest: str = "digest-1") -> ControlObjectSnapshot:
    return ControlObjectSnapshot(
        family=MigrationFamily.APPROVAL,
        legacy_id=legacy_id,
        tenant_id="tenant-a",
        project_id="project-a",
        resource_type="approval",
        resource_id=f"res-{legacy_id}",
        version="1",
        status="pending",
        digest=digest,
        metadata={"source": "fixture", "content_ref": f"content-ref-{legacy_id}"},
        classification="internal",
        residency="fixture",
        content_ref=f"content-ref-{legacy_id}",
    )


def test_p14_generic_migration_is_dry_run_by_default_and_metadata_only() -> None:
    plan = MigrationPlan(
        family=MigrationFamily.APPROVAL,
        source_contract_version="legacy",
        target_contract_version="p14",
        owner="libaoyu",
        max_dual_write_window="fixture-only",
        auto_stop_threshold=0,
    )

    report = MigrationTool(plan).preview([_snapshot()], approved_id_map={"legacy-1": "approval-1"})

    assert report.mode == MigrationMode.DRY_RUN
    assert report.write_performed is False
    assert report.cutover_allowed is False
    assert report.counts()["mappable"] == 1
    assert report.public()["items"][0]["content_included"] is False


def test_p14_fixture_apply_is_guarded_and_production_apply_is_forbidden() -> None:
    plan = MigrationPlan(
        family=MigrationFamily.APPROVAL,
        source_contract_version="legacy",
        target_contract_version="p14",
        owner="libaoyu",
        max_dual_write_window="fixture-only",
        auto_stop_threshold=0,
    )
    tool = MigrationTool(plan)

    with pytest.raises(MigrationError, match="production --apply"):
        tool.preview([_snapshot()], approved_id_map={"legacy-1": "approval-1"}, mode=MigrationMode.FIXTURE_APPLY)

    report = tool.preview(
        [_snapshot()],
        approved_id_map={"legacy-1": "approval-1"},
        mode=MigrationMode.FIXTURE_APPLY,
        allow_fixture_apply=True,
    )

    assert report.write_performed is True


def test_p14_metadata_preview_rejects_raw_body_secret_and_internal_path() -> None:
    with pytest.raises(MigrationError):
        assert_metadata_only({"raw_body": "do-not-copy"})
    with pytest.raises(MigrationError):
        assert_metadata_only({"nested": {"token": "sk-test"}})
    with pytest.raises(MigrationError):
        assert_metadata_only({"internal_path": "C:\\prod\\secret.db"})


def test_p14_checkpoint_is_reentrant_checkpointed_and_pausable_resumable() -> None:
    checkpoint = MigrationCheckpoint(
        checkpoint_id="ckpt-1",
        family=MigrationFamily.PROFILE_CONFIG,
        source_version="legacy",
        target_version="p14",
    )

    advanced = checkpoint.advance(last_seen_source_key="profile-a", cursor="cursor-1")
    paused = advanced.pause()

    assert advanced.last_seen_source_key == "profile-a"
    assert paused.paused is True
    with pytest.raises(MigrationError):
        paused.advance(last_seen_source_key="profile-b")
    assert paused.resume().paused is False


def test_p14_reconciliation_uses_tenant_project_resource_version_status_digest() -> None:
    matching = reconcile_by_scoped_digest(
        family=MigrationFamily.APPROVAL,
        source=[_snapshot("legacy-1", digest="digest-1")],
        target=[_snapshot("legacy-1", digest="digest-1")],
    )
    changed = reconcile_by_scoped_digest(
        family=MigrationFamily.APPROVAL,
        source=[_snapshot("legacy-1", digest="digest-1")],
        target=[_snapshot("legacy-1", digest="digest-2")],
    )

    assert matching.counts()["mappable"] == 1
    assert changed.counts()["diff"] == 1


def test_p14_approval_pending_set_requires_exact_content_ref_and_no_replay() -> None:
    source = ApprovalMigrationMetadata.from_mapping(
        {
            "approval_id": "approval-1",
            "tenant_id": "tenant-a",
            "project_id": "project-a",
            "resource_id": "resource-a",
            "maker": "maker-a",
            "checker": "checker-a",
            "version": "7",
            "status": "pending",
            "classification": "internal",
            "digest": "digest-1",
            "content_ref": "content-ref-1",
        }
    )
    target = ApprovalMigrationMetadata.from_mapping({**asdict(source), "content_ref": "content-ref-2"})

    report = ApprovalDualWriteContract().reconcile_pending_set(source=[source], target=[target])

    assert report.counts()["diff"] == 1
    with pytest.raises(MigrationError, match="must not be replayed"):
        do_not_replay_executed_approval(ApprovalMigrationMetadata.from_mapping({**asdict(source), "status": "executed"}))


def test_p14_profile_config_uses_audited_profile_key_map_only() -> None:
    record = ProfileConfigMigrationRecord(
        profile_key="profile-a",
        tenant_id="tenant-a",
        project_id="project-a",
        config={"model": "fixture-model"},
    )

    blocked = build_profile_config_migration_preview([record], approved_profile_agent_map={})
    mapped = build_profile_config_migration_preview(
        [record],
        approved_profile_agent_map={"profile-a": ("agent-a", "revision-bootstrap-a")},
    )

    assert blocked.counts()["blocked"] == 1
    assert "agent-a:revision-bootstrap-a" == mapped.public()["items"][0]["canonical_id"]


def test_p14_memory_knowledge_quarantines_missing_environment_and_requires_snapshot() -> None:
    missing_env = MemoryKnowledgeMigrationRecord(
        legacy_id="memory-a",
        kind="memory",
        tenant_id="tenant-a",
        project_id="project-a",
        environment_id=None,
        agent_id="agent-a",
        version="1",
    )
    mutable_knowledge = MemoryKnowledgeMigrationRecord(
        legacy_id="knowledge-a",
        kind="knowledge",
        tenant_id="tenant-a",
        project_id="project-a",
        environment_id="env-a",
        agent_id="agent-a",
        version="1",
        immutable_snapshot=False,
    )

    report = build_memory_knowledge_migration_preview([missing_env, mutable_knowledge])

    assert report.counts()["quarantine"] == 1
    assert report.counts()["blocked"] == 1


def test_p14_skill_mcp_automation_im_requires_scope_owner_and_secretref() -> None:
    blocked = ResourceAliasMigrationRecord(
        family_kind="mcp",
        old_external_id="provider-tool-a",
        resource_id="mcp-resource-a",
        tenant_id="tenant-a",
        project_id="project-a",
        owner_subject_id="owner-a",
        version="1",
        status="active",
        dependencies={"endpoint": "provider-a"},
        secret_refs={},
    )
    mapped = ResourceAliasMigrationRecord(
        family_kind="skill",
        old_external_id="skill-old-a",
        resource_id="skill-resource-a",
        tenant_id="tenant-a",
        project_id="project-a",
        owner_subject_id="owner-a",
        version="1",
        status="active",
        dependencies={"endpoint": "provider-a"},
        secret_refs={"provider": "SecretRef/provider-a"},
    )

    report = build_resource_alias_migration_preview([blocked, mapped])

    assert report.counts()["blocked"] == 1
    assert report.counts()["mappable"] == 1
    assert report.metrics.write_amplification == 1.0


def test_p14_cli_rejects_apply_without_fixture_gate() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/migrate_p14_control_objects.py", "approval", "--apply"],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 2
    assert "production --apply" in result.stderr
