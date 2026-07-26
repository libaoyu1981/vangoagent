"""P29 in-memory HA state inventory repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.resilience import StateInventoryItem


@dataclass
class InMemoryHAStateRepository:
    items: dict[str, StateInventoryItem] = field(default_factory=dict)

    def put(self, item: StateInventoryItem) -> None:
        self.items[item.name] = item

    def list_all(self) -> tuple[StateInventoryItem, ...]:
        return tuple(self.items.values())
