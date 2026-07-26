"""P27 in-memory Fleet inventory repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.operate.fleet import FleetInventory


@dataclass
class InMemoryFleetInventoryRepository:
    inventories: dict[str, FleetInventory] = field(default_factory=dict)

    def put(self, key: str, inventory: FleetInventory) -> None:
        self.inventories[key] = inventory

    def get(self, key: str) -> FleetInventory:
        return self.inventories[key]
