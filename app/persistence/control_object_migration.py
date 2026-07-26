"""P14 control-object migration dry-run contract proof.

P14 is limited to dry-run, metadata-only previews, scoped reconciliation,
checkpointing and fixture/test apply proofs.  It does not authorize production
``--apply``, cutover, primary switch, real dual-write, body copy or UsageFact
authority migration.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Iterable, Mapping


P14_MIGRATION_CONTRACT_VERSION = "p14.control-object-migration.v1"


class MigrationError(RuntimeError):
    def __init__(self, code: str, detail: str, *, status_code: int = 400):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class MigrationFamily(StrEnum):
    APPROVAL = "approval"
    PROFILE_CONFIG = "profile_config"
    MEMORY_KNOWLEDGE = "memory_knowledge"
    SKILL_MCP_AUTOMATION_IM = "skill_mcp_automation_im"
    USAGE = "usage"


class MigrationDisposition(StrEnum):
    MAPPABLE = "mappable"
    DIFF = "diff"
    CONFLICT = "conflict"
    QUARANTINE = "quarantine"
    BLOCKED = "blocked"


class MigrationMode(StrEnum):
    DRY_RUN = "dry_run"
    FIXTURE_APPLY = "fixture_apply"


_FORBIDDEN_METADATA_KEYS = {
    "args",
    "body",
    "content_plaintext",
    "error",
    "internal_path",
    "payload",
    "plaintext",
    "raw_body",
    "raw_content",
    "result",
    "secret",
    "server_path",
    "token",
}
_ALLOWED_REF_KEYS = {"content_ref", "secret_ref", "secret_refs"}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def canonical_digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def assert_metadata_only(metadata: Mapping[str, Any]) -> None:
    """Reject raw body/content/secret/internal path fields in metadata-only previews."""

    def walk(value: Any, path: str = "$") -> Iterable[tuple[str, Any]]:
        yield path, value
        if isinstance(value, Mapping):
            for key, child in value.items():
                yield from walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for idx, child in enumerate(value):
                yield from walk(child, f"{path}[{idx}]")

    for path, value in walk(metadata):
        key = path.rsplit(".", 1)[-1].split("[", 1)[0].casefold()
        if key in _ALLOWED_REF_KEYS:
            continue
        if key in _FORBIDDEN_METADATA_KEYS:
            raise MigrationError(
                "P14_METADATA_ONLY_VIOLATION",
                f"metadata-only migration preview cannot include raw field {path}",
                status_code=422,
            )
        if isinstance(value, str) and (
            value.startswith("C:\\")
            or value.startswith("/")
            or "-----BEGIN " in value
            or "sk-" in value
        ):
            raise MigrationError(
                "P14_METADATA_VALUE_LEAK",
                f"metadata-only migration preview cannot include secret/path-shaped value at {path}",
                status_code=422,
            )


@dataclass(frozen=True, slots=True)
class ControlObjectSnapshot:
    family: MigrationFamily
    legacy_id: str
    tenant_id: str | None
    project_id: str | None
    resource_type: str
    resource_id: str | None
    version: str
    status: str
    digest: str
    metadata: Mapping[str, Any]
    environment_id: str | None = None
    agent_id: str | None = None
    classification: str | None = None
    residency: str | None = None
    legal_hold: bool = False
    content_ref: str | None = None
    external_effect_executed: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "family", MigrationFamily(self.family))
        if not self.legacy_id or not self.resource_type or not self.version or not self.status or not self.digest:
            raise MigrationError("P14_SNAPSHOT_IDENTITY_REQUIRED", "legacy_id/resource/version/status/digest are required")
        assert_metadata_only(self.metadata)

    def scoped_key(self, *, include_digest: bool = True) -> tuple[str, ...]:
        # tenant/project/resource/version/status/digest scoped reconciliation key
        key = (
            self.tenant_id or "",
            self.project_id or "",
            self.resource_type,
            self.resource_id or "",
            self.version,
            self.status,
        )
        return (*key, self.digest) if include_digest else key

    def public_metadata(self) -> dict[str, Any]:
        return {
            "family": self.family.value,
            "legacy_id": self.legacy_id,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "environment_id": self.environment_id,
            "agent_id": self.agent_id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "version": self.version,
            "status": self.status,
            "digest": self.digest,
            "classification": self.classification,
            "residency": self.residency,
            "legal_hold": self.legal_hold,
            "content_ref": self.content_ref,
            "metadata": dict(self.metadata),
            "content_included": False,
        }


@dataclass(frozen=True, slots=True)
class MigrationCheckpoint:
    checkpoint_id: str
    family: MigrationFamily
    source_version: str
    target_version: str
    last_seen_source_key: str | None = None
    cursor: str | None = None
    paused: bool = False
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "family", MigrationFamily(self.family))
        if not self.created_at:
            object.__setattr__(self, "created_at", _now())
        if not self.updated_at:
            object.__setattr__(self, "updated_at", self.created_at)

    def advance(self, *, last_seen_source_key: str, cursor: str | None = None) -> "MigrationCheckpoint":
        if self.paused:
            raise MigrationError("P14_CHECKPOINT_PAUSED", "checkpoint is paused")
        return replace(self, last_seen_source_key=last_seen_source_key, cursor=cursor, updated_at=_now())

    def pause(self) -> "MigrationCheckpoint":
        return replace(self, paused=True, updated_at=_now())

    def resume(self) -> "MigrationCheckpoint":
        return replace(self, paused=False, updated_at=_now())

    def public(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "family": self.family.value,
            "source_version": self.source_version,
            "target_version": self.target_version,
            "last_seen_source_key": self.last_seen_source_key,
            "cursor": self.cursor,
            "paused": self.paused,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class MigrationResultItem:
    family: MigrationFamily
    source_key: str
    disposition: MigrationDisposition
    reason: str
    canonical_id: str | None = None
    tenant_id: str | None = None
    project_id: str | None = None
    environment_id: str | None = None
    resource_id: str | None = None
    version: str | None = None
    status: str | None = None
    digest: str | None = None
    content_ref: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "family", MigrationFamily(self.family))
        object.__setattr__(self, "disposition", MigrationDisposition(self.disposition))

    def public(self) -> dict[str, Any]:
        return {
            "family": self.family.value,
            "source_key": self.source_key,
            "disposition": self.disposition.value,
            "reason": self.reason,
            "canonical_id": self.canonical_id,
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "environment_id": self.environment_id,
            "resource_id": self.resource_id,
            "version": self.version,
            "status": self.status,
            "digest": self.digest,
            "content_ref": self.content_ref,
            "content_included": False,
        }


@dataclass(frozen=True, slots=True)
class DualReadWriteMetrics:
    lag_ms: int = 0
    diff_count: int = 0
    target_failure_count: int = 0
    unmapped_count: int = 0
    extra_qps: float = 0.0
    extra_storage_bytes: int = 0
    write_amplification: float = 1.0
    max_dual_write_window: str = "not_started"
    auto_stop_threshold: int = 0

    def public(self) -> dict[str, Any]:
        return {
            "lag_ms": self.lag_ms,
            "diff_count": self.diff_count,
            "target_failure_count": self.target_failure_count,
            "unmapped_count": self.unmapped_count,
            "extra_qps": self.extra_qps,
            "extra_storage_bytes": self.extra_storage_bytes,
            "write_amplification": self.write_amplification,
            "max_dual_write_window": self.max_dual_write_window,
            "auto_stop_threshold": self.auto_stop_threshold,
        }


@dataclass(frozen=True, slots=True)
class MigrationReport:
    family: MigrationFamily
    mode: MigrationMode
    items: tuple[MigrationResultItem, ...]
    checkpoint: MigrationCheckpoint
    metrics: DualReadWriteMetrics = DualReadWriteMetrics()
    write_performed: bool = False
    cutover_allowed: bool = False
    contract_version: str = P14_MIGRATION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "family", MigrationFamily(self.family))
        object.__setattr__(self, "mode", MigrationMode(self.mode))
        if self.mode == MigrationMode.DRY_RUN and self.write_performed:
            raise MigrationError("P14_DRY_RUN_WROTE_STATE", "dry-run must not write authoritative state")
        if self.cutover_allowed and self.counts().get(MigrationDisposition.DIFF.value, 0):
            raise MigrationError("P14_CUTOVER_WITH_DIFF", "diff must be zero before cutover")

    def counts(self) -> dict[str, int]:
        out = {item.value: 0 for item in MigrationDisposition}
        for item in self.items:
            out[item.disposition.value] += 1
        return out

    def public(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "family": self.family.value,
            "mode": self.mode.value,
            "write_performed": self.write_performed,
            "cutover_allowed": self.cutover_allowed,
            "counts": self.counts(),
            "checkpoint": self.checkpoint.public(),
            "metrics": self.metrics.public(),
            "items": [item.public() for item in self.items],
        }


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    family: MigrationFamily
    source_contract_version: str
    target_contract_version: str
    owner: str
    max_dual_write_window: str
    auto_stop_threshold: int
    dry_run_by_default: bool = True
    reentrant: bool = True
    checkpointed: bool = True
    pausable_resumable: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "family", MigrationFamily(self.family))
        if not (
            self.dry_run_by_default
            and self.reentrant
            and self.checkpointed
            and self.pausable_resumable
        ):
            raise MigrationError("P14_MIGRATION_PLAN_UNSAFE", "plan must be dry-run by default, reentrant, checkpointed and pausable/resumable")


class MigrationTool:
    """Generic in-memory dry-run by default migration tool."""

    def __init__(self, plan: MigrationPlan) -> None:
        self.plan = plan

    def preview(
        self,
        snapshots: Iterable[ControlObjectSnapshot],
        *,
        approved_id_map: Mapping[str, str],
        checkpoint: MigrationCheckpoint | None = None,
        mode: MigrationMode = MigrationMode.DRY_RUN,
        allow_fixture_apply: bool = False,
    ) -> MigrationReport:
        mode = MigrationMode(mode)
        if mode != MigrationMode.DRY_RUN and not allow_fixture_apply:
            raise MigrationError("P14_PRODUCTION_APPLY_FORBIDDEN", "production --apply, cutover and primary switch are not authorized in P14-R0")
        checkpoint = checkpoint or MigrationCheckpoint(
            checkpoint_id=f"ckpt-{self.plan.family.value}",
            family=self.plan.family,
            source_version=self.plan.source_contract_version,
            target_version=self.plan.target_contract_version,
        )
        items: list[MigrationResultItem] = []
        seen_canonical_ids: dict[str, str] = {}
        for snapshot in snapshots:
            if snapshot.family != self.plan.family:
                items.append(_result(snapshot, MigrationDisposition.BLOCKED, "wrong object family for migration plan"))
                continue
            if not snapshot.tenant_id or not snapshot.project_id or not snapshot.resource_id:
                items.append(_result(snapshot, MigrationDisposition.QUARANTINE, "unknown owner/scope/environment"))
                continue
            if not snapshot.classification or not snapshot.residency:
                items.append(_result(snapshot, MigrationDisposition.QUARANTINE, "unknown residency/classification"))
                continue
            canonical_id = approved_id_map.get(snapshot.legacy_id)
            if not canonical_id:
                items.append(_result(snapshot, MigrationDisposition.BLOCKED, "missing approved ID map"))
                continue
            previous = seen_canonical_ids.get(canonical_id)
            if previous and previous != snapshot.legacy_id:
                items.append(_result(snapshot, MigrationDisposition.CONFLICT, "duplicate canonical ID mapping", canonical_id=canonical_id))
                continue
            seen_canonical_ids[canonical_id] = snapshot.legacy_id
            items.append(_result(snapshot, MigrationDisposition.MAPPABLE, "metadata-only ID map proof", canonical_id=canonical_id))
        counts = {item.value: 0 for item in MigrationDisposition}
        for item in items:
            counts[item.disposition.value] += 1
        metrics = DualReadWriteMetrics(
            diff_count=counts[MigrationDisposition.DIFF.value],
            unmapped_count=counts[MigrationDisposition.BLOCKED.value],
            max_dual_write_window=self.plan.max_dual_write_window,
            auto_stop_threshold=self.plan.auto_stop_threshold,
            write_amplification=2.0 if mode == MigrationMode.FIXTURE_APPLY else 1.0,
        )
        return MigrationReport(
            family=self.plan.family,
            mode=mode,
            items=tuple(items),
            checkpoint=checkpoint,
            metrics=metrics,
            write_performed=mode == MigrationMode.FIXTURE_APPLY and allow_fixture_apply,
            cutover_allowed=False,
        )


def _result(
    snapshot: ControlObjectSnapshot,
    disposition: MigrationDisposition,
    reason: str,
    *,
    canonical_id: str | None = None,
) -> MigrationResultItem:
    return MigrationResultItem(
        family=snapshot.family,
        source_key=snapshot.legacy_id,
        disposition=disposition,
        reason=reason,
        canonical_id=canonical_id,
        tenant_id=snapshot.tenant_id,
        project_id=snapshot.project_id,
        environment_id=snapshot.environment_id,
        resource_id=snapshot.resource_id,
        version=snapshot.version,
        status=snapshot.status,
        digest=snapshot.digest,
        content_ref=snapshot.content_ref,
    )


def reconcile_by_scoped_digest(
    *,
    family: MigrationFamily,
    source: Iterable[ControlObjectSnapshot],
    target: Iterable[ControlObjectSnapshot],
    checkpoint: MigrationCheckpoint | None = None,
) -> MigrationReport:
    """Compare source/target by tenant/project/resource/version/status/digest."""

    source_by_key = {item.scoped_key(include_digest=False): item for item in source}
    target_by_key = {item.scoped_key(include_digest=False): item for item in target}
    all_keys = sorted(set(source_by_key) | set(target_by_key))
    items: list[MigrationResultItem] = []
    for key in all_keys:
        source_item = source_by_key.get(key)
        target_item = target_by_key.get(key)
        item = source_item or target_item
        if item is None:
            continue
        if source_item is None or target_item is None:
            items.append(_result(item, MigrationDisposition.DIFF, "source/target missing counterpart"))
        elif source_item.digest != target_item.digest or source_item.status != target_item.status:
            items.append(_result(source_item, MigrationDisposition.DIFF, "tenant/project/resource/version/status/digest mismatch"))
        else:
            items.append(_result(source_item, MigrationDisposition.MAPPABLE, "source and target match"))
    checkpoint = checkpoint or MigrationCheckpoint(
        checkpoint_id=f"reconcile-{MigrationFamily(family).value}",
        family=family,
        source_version=P14_MIGRATION_CONTRACT_VERSION,
        target_version=P14_MIGRATION_CONTRACT_VERSION,
    )
    metrics = DualReadWriteMetrics(
        diff_count=sum(1 for item in items if item.disposition == MigrationDisposition.DIFF),
        max_dual_write_window="not_started",
        auto_stop_threshold=0,
    )
    return MigrationReport(
        family=family,
        mode=MigrationMode.DRY_RUN,
        items=tuple(items),
        checkpoint=checkpoint,
        metrics=metrics,
        write_performed=False,
        cutover_allowed=False,
    )
