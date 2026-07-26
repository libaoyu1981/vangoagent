from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping

RESTORE_DEFAULT_DRY_RUN = True
PRODUCTION_RESTORE_ALLOWED = False


class BackupTargetType(StrEnum):
    USAGE_FACT = "usage_fact"
    USAGE_ROLLUP = "usage_rollup"
    CHECKPOINT = "checkpoint"
    QUARANTINE = "quarantine"
    DLQ = "dlq"


@dataclass(frozen=True)
class UsageBackupTarget:
    target_type: BackupTargetType
    logical_name: str
    schema_version: str
    record_count: int
    checksum: str
    residency: str
    encrypted: bool = True


@dataclass(frozen=True)
class UsageBackupManifest:
    manifest_version: str
    targets: tuple[UsageBackupTarget, ...]
    restore_to_new_target_required: bool
    secret_included: bool
    content_included: bool
    server_path_included: bool

    @property
    def manifest_checksum(self) -> str:
        payload = {
            "manifest_version": self.manifest_version,
            "targets": [target.__dict__ for target in self.targets],
            "restore_to_new_target_required": self.restore_to_new_target_required,
            "secret_included": self.secret_included,
            "content_included": self.content_included,
            "server_path_included": self.server_path_included,
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RestorePlan:
    dry_run: bool
    restore_to_new_target: bool
    production_restore_allowed: bool
    manifest_checksum: str
    target_logical_name: str


@dataclass(frozen=True)
class RestoreVerification:
    passed: bool
    schema_version_matched: bool
    checksum_matched: bool
    scope_reconciled: bool
    readiness_passed: bool
    reason: str


def create_usage_backup_manifest(targets: list[UsageBackupTarget]) -> UsageBackupManifest:
    return UsageBackupManifest(
        manifest_version="cpv2-p20-r0-backup-manifest-v1",
        targets=tuple(targets),
        restore_to_new_target_required=True,
        secret_included=False,
        content_included=False,
        server_path_included=False,
    )


def plan_restore(
    manifest: UsageBackupManifest,
    *,
    target_logical_name: str,
    dry_run: bool = RESTORE_DEFAULT_DRY_RUN,
    restore_to_new_target: bool = True,
) -> RestorePlan:
    if not restore_to_new_target:
        raise ValueError("restore_must_target_new_isolated_destination")
    return RestorePlan(
        dry_run=dry_run,
        restore_to_new_target=restore_to_new_target,
        production_restore_allowed=False,
        manifest_checksum=manifest.manifest_checksum,
        target_logical_name=target_logical_name,
    )


def verify_restore(
    manifest: UsageBackupManifest,
    *,
    restored_counts: Mapping[str, int],
    restored_checksums: Mapping[str, str],
    schema_version: str,
    scope_reconciled: bool,
    readiness_passed: bool,
) -> RestoreVerification:
    schema_version_matched = all(target.schema_version == schema_version for target in manifest.targets)
    checksum_matched = all(
        restored_checksums.get(target.logical_name) == target.checksum
        and restored_counts.get(target.logical_name) == target.record_count
        for target in manifest.targets
    )
    passed = schema_version_matched and checksum_matched and scope_reconciled and readiness_passed
    return RestoreVerification(
        passed=passed,
        schema_version_matched=schema_version_matched,
        checksum_matched=checksum_matched,
        scope_reconciled=scope_reconciled,
        readiness_passed=readiness_passed,
        reason="verified" if passed else "restore_verification_failed",
    )
