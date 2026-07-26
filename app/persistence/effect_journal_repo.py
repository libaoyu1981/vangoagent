"""P26 in-memory Effect Journal repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.release.effect_recovery import EffectJournalEntry


@dataclass
class InMemoryEffectJournalRepository:
    entries: dict[str, EffectJournalEntry] = field(default_factory=dict)

    def put(self, entry: EffectJournalEntry) -> None:
        if entry.effect_id in self.entries:
            raise ValueError("effect_journal_entry_duplicate")
        self.entries[entry.effect_id] = entry

    def get(self, effect_id: str) -> EffectJournalEntry:
        return self.entries[effect_id]

    def list_by_owner(self, owner: str) -> tuple[EffectJournalEntry, ...]:
        return tuple(entry for entry in self.entries.values() if entry.effect_owner == owner)
