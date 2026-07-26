"""P15 Dependency Facts observability proof.

Metrics intentionally use low-cardinality labels only: no tenant/PII/high-cardinality scope labels.
The summary reports coverage, freshness and contract_version without exposing
scope identifiers as metric labels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from app.gateway.dependency_facts import DependencyFact, DependencyFactState


@dataclass(frozen=True, slots=True)
class DependencyFactsMetrics:
    fact_count: int
    state_counts: dict[str, int]
    stale_count: int
    unsupported_count: int
    # None means coverage is unknown (no facts / no coverage evidence).
    # Unknown must never be reported as 0.0.
    coverage_ratio: float | None
    contract_version: str

    @property
    def coverage_state(self) -> str:
        return "unknown" if self.coverage_ratio is None else "measured"

    def public(self) -> dict[str, Any]:
        return {
            "fact_count": self.fact_count,
            "state_counts": dict(self.state_counts),
            "stale_count": self.stale_count,
            "unsupported_count": self.unsupported_count,
            "coverage_ratio": self.coverage_ratio,
            "coverage_state": self.coverage_state,
            "contract_version": self.contract_version,
        }


def summarize_dependency_facts(facts: Iterable[DependencyFact]) -> DependencyFactsMetrics:
    facts = tuple(facts)
    state_counts = {state.value: 0 for state in DependencyFactState}
    covered = 0
    total = 0
    contract_version = facts[0].contract_version if facts else "p15.dependency-facts.v1"
    for fact in facts:
        state_counts[fact.state.value] += 1
        coverage = fact.coverage
        if isinstance(coverage.get("covered"), int) and isinstance(coverage.get("total"), int):
            covered += int(coverage["covered"])
            total += int(coverage["total"])
        elif coverage.get("complete") is True:
            covered += 1
            total += 1
        elif coverage:
            total += 1
    return DependencyFactsMetrics(
        fact_count=len(facts),
        state_counts=state_counts,
        stale_count=state_counts[DependencyFactState.STALE.value],
        unsupported_count=state_counts[DependencyFactState.UNSUPPORTED.value],
        coverage_ratio=(covered / total) if total else None,
        contract_version=contract_version,
    )


def metric_labels_for_fact(fact: DependencyFact) -> dict[str, str]:
    """Return labels safe for dashboards; no tenant/PII/high-cardinality scope labels."""

    return {
        "kind": fact.kind.value,
        "state": fact.state.value,
        "mandatory": str(fact.mandatory).lower(),
        "contract_version": fact.contract_version,
        "coverage": "complete" if fact.coverage.get("complete") is True else "partial",
    }
