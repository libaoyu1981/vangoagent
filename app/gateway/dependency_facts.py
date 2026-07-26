"""P15 Dependency Facts gateway policy proof.

Dependency Facts are versioned facts, scoped facts, coverage metadata and as_of
records.  This module proves policy separation only: /health stays minimal
liveness, /ready evaluates mandatory dependency/capability readiness, Doctor is
authorized diagnostic detail, and release gate is stricter than readiness.

It is not a production Dependency Facts collector runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope


P15_DEPENDENCY_FACTS_CONTRACT_VERSION = "p15.dependency-facts.v1"


class DependencyFactsError(RuntimeError):
    def __init__(self, code: str, detail: str, *, status_code: int = 501):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code

    def public(self, *, request_id: str | None = None) -> dict[str, Any]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status_code,
            "detail": self.detail,
            "request_id": request_id,
        }


class DependencyKind(StrEnum):
    REPOSITORY_CAPABILITY = "repository_capability"
    AUDIT_KMS_WORM = "audit_kms_worm"
    REGISTRY = "registry"
    MIGRATION_SNAPSHOT = "migration_snapshot"
    GENERATED_CLIENT = "generated_client"


class DependencyFactState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    STALE = "stale"
    CONFLICT = "conflict"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"


class DependencyPolicySurface(StrEnum):
    HEALTH = "health"
    READY = "ready"
    DOCTOR = "doctor"
    RELEASE_GATE = "release_gate"


@dataclass(frozen=True, slots=True)
class DependencyFact:
    """A single versioned/scoped dependency fact with coverage metadata."""

    fact_id: str
    kind: DependencyKind
    resource_scope: ResourceScope
    state: DependencyFactState
    source: str
    as_of: str
    coverage: Mapping[str, Any]
    freshness_seconds: int
    mandatory: bool
    contract_version: str = P15_DEPENDENCY_FACTS_CONTRACT_VERSION
    detail: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", DependencyKind(self.kind))
        object.__setattr__(self, "state", DependencyFactState(self.state))
        if not self.fact_id or not self.source or not self.as_of:
            raise DependencyFactsError("DEPENDENCY_FACT_IDENTITY_REQUIRED", "fact_id, source and as_of are required", status_code=422)
        _assert_public_detail(self.detail)

    def is_stale(self, *, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        as_of = datetime.fromisoformat(self.as_of)
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=UTC)
        return now - as_of > timedelta(seconds=self.freshness_seconds)

    def public(self, *, include_detail: bool = False) -> dict[str, Any]:
        out = {
            "fact_id": self.fact_id,
            "kind": self.kind.value,
            "resource_scope": self.resource_scope.normalized(),
            "state": self.state.value,
            "source": self.source,
            "as_of": self.as_of,
            "coverage": dict(self.coverage),
            "freshness_seconds": self.freshness_seconds,
            "mandatory": self.mandatory,
            "contract_version": self.contract_version,
        }
        if include_detail:
            out["detail"] = dict(self.detail)
        return out


@dataclass(frozen=True, slots=True)
class DependencyFactsPolicy:
    """Policy evaluator for /health, /ready, Doctor and release gate."""

    release_requires_full_coverage: bool = True
    release_allows_stale: bool = False

    def evaluate(
        self,
        facts: tuple[DependencyFact, ...],
        *,
        surface: DependencyPolicySurface,
        authorized_operator: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        surface = DependencyPolicySurface(surface)
        if surface == DependencyPolicySurface.HEALTH:
            # /health minimal liveness: no dependency detail.
            return {"surface": "/health", "status": "live", "dependency_detail_included": False}
        if surface == DependencyPolicySurface.DOCTOR and not authorized_operator:
            raise DependencyFactsError("DOCTOR_AUTHORIZATION_REQUIRED", "Doctor dependency detail requires operator authorization", status_code=403)
        now = now or datetime.now(UTC)
        public_facts = []
        failures: list[dict[str, str]] = []
        for fact in facts:
            stale = fact.is_stale(now=now)
            state = DependencyFactState.STALE if stale else fact.state
            include_detail = surface == DependencyPolicySurface.DOCTOR
            public_facts.append({**fact.public(include_detail=include_detail), "effective_state": state.value})
            if surface == DependencyPolicySurface.READY:
                if fact.mandatory and state in {
                    DependencyFactState.PARTIAL,
                    DependencyFactState.STALE,
                    DependencyFactState.CONFLICT,
                    DependencyFactState.UNSUPPORTED,
                    DependencyFactState.UNAVAILABLE,
                }:
                    failures.append({"fact_id": fact.fact_id, "state": state.value})
            if surface == DependencyPolicySurface.RELEASE_GATE:
                if state != DependencyFactState.OK:
                    failures.append({"fact_id": fact.fact_id, "state": state.value})
                if self.release_requires_full_coverage and not _coverage_complete(fact.coverage):
                    failures.append({"fact_id": fact.fact_id, "state": "coverage_incomplete"})
        if surface == DependencyPolicySurface.READY:
            return {
                "surface": "/ready",
                "ready": not failures,
                "failures": failures,
                "facts": public_facts,
                "typed_unsupported": any(fact.state == DependencyFactState.UNSUPPORTED for fact in facts),
            }
        if surface == DependencyPolicySurface.DOCTOR:
            return {"surface": "Doctor", "authorized": True, "facts": public_facts}
        return {
            "surface": "release gate",
            "release_allowed": not failures,
            "failures": failures,
            "facts": public_facts,
        }


def optional_typed_unsupported(
    *,
    fact_id: str,
    kind: DependencyKind,
    scope: ResourceScope,
    source: str,
    as_of: str,
    coverage: Mapping[str, Any] | None = None,
) -> DependencyFact:
    """Return optional typed unsupported instead of silent fallback."""

    return DependencyFact(
        fact_id=fact_id,
        kind=kind,
        resource_scope=scope,
        state=DependencyFactState.UNSUPPORTED,
        source=source,
        as_of=as_of,
        coverage=coverage or {"coverage": "unsupported"},
        freshness_seconds=300,
        mandatory=False,
        detail={"reason": "optional dependency/capability unsupported"},
    )


def _coverage_complete(coverage: Mapping[str, Any]) -> bool:
    value = coverage.get("complete")
    if isinstance(value, bool):
        return value
    numerator = coverage.get("covered")
    denominator = coverage.get("total")
    return denominator is not None and numerator == denominator


def _assert_public_detail(detail: Mapping[str, Any]) -> None:
    forbidden_keys = {"tenant", "tenant_id", "pii", "secret", "token", "raw", "body", "content", "dsn", "path"}
    for key, value in detail.items():
        lowered = str(key).casefold()
        if lowered in forbidden_keys or any(item in lowered for item in ("secret", "token", "dsn", "path")):
            raise DependencyFactsError("DEPENDENCY_FACT_DETAIL_FORBIDDEN", "dependency facts must not expose tenant/PII/secret/path detail", status_code=422)
        if isinstance(value, str) and (value.startswith("C:\\") or value.startswith("/") or "sk-" in value):
            raise DependencyFactsError("DEPENDENCY_FACT_VALUE_FORBIDDEN", "dependency facts must not expose sensitive detail values", status_code=422)
