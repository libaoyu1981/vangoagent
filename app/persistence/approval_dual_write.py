"""P14 Approval migration and dual-read/write contract proof.

The approval pending set and content_ref reconciliation here is metadata-only.
Rollback helpers intentionally do_not_replay_executed_approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from app.persistence.control_object_migration import (
    ControlObjectSnapshot,
    DualReadWriteMetrics,
    MigrationCheckpoint,
    MigrationDisposition,
    MigrationError,
    MigrationFamily,
    MigrationMode,
    MigrationReport,
    MigrationResultItem,
    canonical_digest,
)


@dataclass(frozen=True, slots=True)
class ApprovalMigrationMetadata:
    approval_id: str
    tenant_id: str
    project_id: str
    resource_id: str
    operation_id: str
    version: str
    maker: str
    checker: str | None
    status: str
    classification: str
    digest: str
    content_ref: str
    executed_external_effect: bool = False

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "ApprovalMigrationMetadata":
        return cls(
            approval_id=str(data["approval_id"]),
            tenant_id=str(data["tenant_id"]),
            project_id=str(data["project_id"]),
            resource_id=str(data["resource_id"]),
            operation_id=str(data.get("operation_id") or ""),
            version=str(data.get("version") or "1"),
            maker=str(data.get("maker") or ""),
            checker=str(data.get("checker") or "") or None,
            status=str(data.get("status") or "pending"),
            classification=str(data.get("classification") or "unknown"),
            digest=str(data.get("digest") or canonical_digest(data)),
            content_ref=str(data.get("content_ref") or ""),
            executed_external_effect=bool(data.get("executed_external_effect")),
        )

    def snapshot(self) -> ControlObjectSnapshot:
        return ControlObjectSnapshot(
            family=MigrationFamily.APPROVAL,
            legacy_id=self.approval_id,
            tenant_id=self.tenant_id,
            project_id=self.project_id,
            resource_type="approval",
            resource_id=self.resource_id,
            version=self.version,
            status=self.status,
            digest=self.digest,
            metadata={
                "approval_id": self.approval_id,
                "operation_id": self.operation_id,
                "maker": self.maker,
                "checker": self.checker,
                "content_ref": self.content_ref,
            },
            classification=self.classification,
            residency="fixture",
            content_ref=self.content_ref,
            external_effect_executed=self.executed_external_effect,
        )


class ApprovalDualWriteContract:
    """In-memory Approval dual-read/write proof with pending set reconciliation."""

    def __init__(self, *, max_dual_write_window: str = "not_started", auto_stop_threshold: int = 0) -> None:
        self.max_dual_write_window = max_dual_write_window
        self.auto_stop_threshold = auto_stop_threshold

    def reconcile_pending_set(
        self,
        *,
        source: Iterable[ApprovalMigrationMetadata],
        target: Iterable[ApprovalMigrationMetadata],
        checkpoint: MigrationCheckpoint | None = None,
    ) -> MigrationReport:
        source_pending = {item.approval_id: item for item in source if item.status == "pending"}
        target_pending = {item.approval_id: item for item in target if item.status == "pending"}
        items: list[MigrationResultItem] = []
        for approval_id in sorted(set(source_pending) | set(target_pending)):
            source_item = source_pending.get(approval_id)
            target_item = target_pending.get(approval_id)
            item = source_item or target_item
            if item is None:
                continue
            if source_item is None or target_item is None:
                items.append(_approval_result(item, MigrationDisposition.DIFF, "pending set mismatch"))
                continue
            if (
                source_item.maker != target_item.maker
                or source_item.checker != target_item.checker
                or source_item.version != target_item.version
                or source_item.content_ref != target_item.content_ref
                or source_item.digest != target_item.digest
            ):
                items.append(_approval_result(source_item, MigrationDisposition.DIFF, "maker/checker/version/content_ref/digest mismatch"))
                continue
            items.append(_approval_result(source_item, MigrationDisposition.MAPPABLE, "pending set and content_ref match"))
        checkpoint = checkpoint or MigrationCheckpoint(
            checkpoint_id="approval-pending-set",
            family=MigrationFamily.APPROVAL,
            source_version="legacy-approval",
            target_version="p14-approval",
        )
        diff_count = sum(1 for item in items if item.disposition == MigrationDisposition.DIFF)
        return MigrationReport(
            family=MigrationFamily.APPROVAL,
            mode=MigrationMode.DRY_RUN,
            items=tuple(items),
            checkpoint=checkpoint,
            metrics=DualReadWriteMetrics(
                diff_count=diff_count,
                max_dual_write_window=self.max_dual_write_window,
                auto_stop_threshold=self.auto_stop_threshold,
                write_amplification=2.0,
            ),
            write_performed=False,
            cutover_allowed=False,
        )


def _approval_result(item: ApprovalMigrationMetadata, disposition: MigrationDisposition, reason: str) -> MigrationResultItem:
    return MigrationResultItem(
        family=MigrationFamily.APPROVAL,
        source_key=item.approval_id,
        disposition=disposition,
        reason=reason,
        canonical_id=item.approval_id,
        tenant_id=item.tenant_id,
        project_id=item.project_id,
        resource_id=item.resource_id,
        version=item.version,
        status=item.status,
        digest=item.digest,
        content_ref=item.content_ref,
    )


def do_not_replay_executed_approval(item: ApprovalMigrationMetadata) -> None:
    if item.executed_external_effect or item.status in {"executed", "succeeded"}:
        raise MigrationError(
            "P14_APPROVAL_REPLAY_FORBIDDEN",
            "executed Approval must not be replayed during rollback",
            status_code=409,
        )
