"""P11 repository capability manifest and typed capability failures.

The module is intentionally independent from ``app.gateway.main`` and from any
concrete database driver.  It gives the persistence factory/readiness layer a
small language-neutral contract to distinguish mandatory startup capabilities
from optional query capabilities.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable


P11_REPOSITORY_CONTRACT_VERSION = "p11.cursor-repository.v1"


class RepositoryBackend(StrEnum):
    SQLITE = "sqlite"
    PG = "pg"
    DUAL = "dual"
    FIXED_WINDOW = "fixed_window"


class RepositoryCapability(StrEnum):
    CURSOR_LIST = "cursor_list"
    STABLE_ORDER = "stable_order"
    SCOPE_PREDICATE = "scope_predicate"
    TIE_BREAKER = "tie_breaker"
    SNAPSHOT_AS_OF = "snapshot_as_of"
    BULK_READ = "bulk_read"
    DUAL_STATUS = "dual_status"
    FIXED_WINDOW = "fixed_window"


class RepositoryCapabilityError(RuntimeError):
    """Typed repository capability error.

    The public payload deliberately includes only backend/capability/contract
    metadata and request id.  It must not include DSNs, server paths, SQL text or
    other deployment internals.
    """

    def __init__(
        self,
        *,
        code: str,
        backend_id: str,
        capability: str,
        contract_version: str = P11_REPOSITORY_CONTRACT_VERSION,
        request_id: str | None = None,
        status_code: int = 501,
        detail: str | None = None,
    ) -> None:
        self.code = code
        self.backend_id = backend_id
        self.capability = capability
        self.contract_version = contract_version
        self.request_id = request_id
        self.status_code = status_code
        self.detail = detail or f"repository capability unavailable: {capability}"
        super().__init__(self.detail)

    def public(self) -> dict[str, object]:
        return {
            "type": "about:blank",
            "title": self.code,
            "status": self.status_code,
            "detail": self.detail,
            "backend": self.backend_id,
            "capability": self.capability,
            "contract_version": self.contract_version,
            "request_id": self.request_id,
        }


def _normalize_capabilities(values: Iterable[RepositoryCapability | str]) -> tuple[RepositoryCapability, ...]:
    return tuple(RepositoryCapability(value) for value in values)


@dataclass(frozen=True, slots=True)
class RepositoryCapabilityManifest:
    backend_id: str
    backend: RepositoryBackend
    mandatory_capabilities: tuple[RepositoryCapability | str, ...]
    optional_capabilities: tuple[RepositoryCapability | str, ...] = ()
    contract_version: str = P11_REPOSITORY_CONTRACT_VERSION
    read_source: str = "primary"
    degraded: bool = False
    lag_ms: int | None = None
    diff_count: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "backend", RepositoryBackend(self.backend))
        object.__setattr__(self, "mandatory_capabilities", _normalize_capabilities(self.mandatory_capabilities))
        object.__setattr__(self, "optional_capabilities", _normalize_capabilities(self.optional_capabilities))
        if not self.backend_id:
            raise ValueError("backend_id is required")
        if not self.contract_version:
            raise ValueError("contract_version is required")

    def assert_startup_ready(self, available_capabilities: Iterable[RepositoryCapability | str]) -> None:
        available = set(_normalize_capabilities(available_capabilities))
        missing = [item for item in self.mandatory_capabilities if item not in available]
        if missing:
            raise RepositoryCapabilityError(
                code="MANDATORY_REPOSITORY_CAPABILITY_MISSING",
                backend_id=self.backend_id,
                capability=",".join(item.value for item in missing),
                contract_version=self.contract_version,
                status_code=503,
                detail="mandatory repository capability missing; backend must not become ready",
            )

    def require_optional(
        self,
        capability: RepositoryCapability | str,
        available_capabilities: Iterable[RepositoryCapability | str],
        *,
        request_id: str | None = None,
    ) -> None:
        wanted = RepositoryCapability(capability)
        available = set(_normalize_capabilities(available_capabilities))
        if wanted not in available:
            raise RepositoryCapabilityError(
                code="OPTIONAL_REPOSITORY_CAPABILITY_UNSUPPORTED",
                backend_id=self.backend_id,
                capability=wanted.value,
                contract_version=self.contract_version,
                request_id=request_id,
                status_code=501,
                detail="optional repository capability is unsupported by this backend",
            )

    def public(self) -> dict[str, object]:
        return {
            "backend_id": self.backend_id,
            "backend": self.backend.value,
            "contract_version": self.contract_version,
            "mandatory_capabilities": [item.value for item in self.mandatory_capabilities],
            "optional_capabilities": [item.value for item in self.optional_capabilities],
            "read_source": self.read_source,
            "degraded": self.degraded,
            "lag_ms": self.lag_ms,
            "diff_count": self.diff_count,
        }


CURSOR_MANDATORY_CAPABILITIES: tuple[RepositoryCapability, ...] = (
    RepositoryCapability.CURSOR_LIST,
    RepositoryCapability.STABLE_ORDER,
    RepositoryCapability.SCOPE_PREDICATE,
    RepositoryCapability.TIE_BREAKER,
)


def cursor_manifest(
    *,
    backend_id: str,
    backend: RepositoryBackend | str,
    read_source: str = "primary",
    degraded: bool = False,
    lag_ms: int | None = None,
    diff_count: int | None = None,
    optional_capabilities: tuple[RepositoryCapability | str, ...] = (
        RepositoryCapability.SNAPSHOT_AS_OF,
        RepositoryCapability.BULK_READ,
    ),
) -> RepositoryCapabilityManifest:
    return RepositoryCapabilityManifest(
        backend_id=backend_id,
        backend=RepositoryBackend(backend),
        mandatory_capabilities=CURSOR_MANDATORY_CAPABILITIES,
        optional_capabilities=optional_capabilities,
        read_source=read_source,
        degraded=degraded,
        lag_ms=lag_ms,
        diff_count=diff_count,
    )
