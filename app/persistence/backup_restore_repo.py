"""P28 in-memory Backup/Restore evidence repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.compliance import BackupRestoreEvidence


@dataclass
class InMemoryBackupRestoreRepository:
    evidence: dict[str, BackupRestoreEvidence] = field(default_factory=dict)

    def put(self, item: BackupRestoreEvidence) -> None:
        self.evidence[item.backup_id] = item

    def get(self, backup_id: str) -> BackupRestoreEvidence:
        return self.evidence[backup_id]
