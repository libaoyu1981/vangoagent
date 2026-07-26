"""In-memory P30 legacy traffic observation proof repository."""

from __future__ import annotations

from app.enterprise_rollout import LegacyTrafficObservationRule, LegacyTrafficRecord


class InMemoryLegacyTrafficRepository:
    """Stores metadata-only legacy traffic records and the 90-day rule proof."""

    def __init__(self) -> None:
        self._records: list[LegacyTrafficRecord] = []
        self._rule: LegacyTrafficObservationRule | None = None

    def add_record(self, record: LegacyTrafficRecord) -> None:
        public = record.public()
        if public["no sensitive body"] is not True:
            raise ValueError("legacy_traffic_record_must_be_metadata_only")
        self._records.append(record)

    def set_rule(self, rule: LegacyTrafficObservationRule) -> None:
        if rule.timer_started:
            raise ValueError("p30_r0_must_not_start_90_day_timer")
        self._rule = rule

    def list_records(self) -> list[LegacyTrafficRecord]:
        return list(self._records)

    def get_rule(self) -> LegacyTrafficObservationRule:
        if self._rule is None:
            raise KeyError("legacy_traffic_observation_rule_missing")
        return self._rule
