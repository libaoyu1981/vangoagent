"""P27 in-memory showback repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.operate.showback import ShowbackRecord


@dataclass
class InMemoryShowbackRepository:
    records: dict[str, ShowbackRecord] = field(default_factory=dict)

    def put(self, key: str, record: ShowbackRecord) -> None:
        self.records[key] = record

    def list_all(self) -> tuple[ShowbackRecord, ...]:
        return tuple(self.records.values())
