"""P24 Dataset and Example contract proof.

Local/fixture-only model.  It never stores prompt/response/tool args/RAG
chunks/IM bodies directly; content is represented by controlled content_ref,
classification and digest metadata.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Mapping

from app.gateway.resource_scope import ResourceScope
from app.observability.trace_query import safe_deep_link_params


P24_EVALUATION_CONTRACT_VERSION = "cpv2-p24-r0-evaluation-v1"


class DataClassification(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    SENSITIVE = "sensitive"


class ExampleSourceType(StrEnum):
    TRACE = "trace"
    INCIDENT = "incident"
    MANUAL = "manual"
    IMPORT = "import"


@dataclass(frozen=True)
class ContentReference:
    content_ref: str
    digest: str
    classification: DataClassification
    retention_policy: str
    consent_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.content_ref.startswith("contentref://"):
            raise ValueError("controlled_content_ref_required")
        if len(self.digest) < 16:
            raise ValueError("content_digest_required")

    def public(self) -> dict[str, Any]:
        return {
            "content_ref": self.content_ref,
            "digest": self.digest,
            "classification": self.classification.value,
            "retention_policy": self.retention_policy,
            "consent_ref": self.consent_ref,
            "content_included": False,
        }


@dataclass(frozen=True)
class ExampleProvenance:
    source_type: ExampleSourceType
    source_id: str
    source_trace_id: str | None = None
    source_span_id: str | None = None
    source_incident_id: str | None = None
    imported_checksum: str | None = None
    primary_interactions: int | None = None

    def __post_init__(self) -> None:
        if self.source_type == ExampleSourceType.TRACE:
            if not self.source_trace_id:
                raise ValueError("source_trace_required")
            if self.primary_interactions is not None and self.primary_interactions > 2:
                raise ValueError("bad_trace_to_dataset_must_be_within_two_primary_interactions")
        if self.source_type == ExampleSourceType.IMPORT and not self.imported_checksum:
            raise ValueError("import_checksum_required")

    def public(self) -> dict[str, Any]:
        link = None
        if self.source_trace_id:
            link = safe_deep_link_params(
                {
                    "trace_id": self.source_trace_id,
                    "span_id": self.source_span_id,
                }
            )
        return {
            "source_type": self.source_type.value,
            "source_id": self.source_id,
            "source_trace": link,
            "source_incident_id": self.source_incident_id,
            "imported_checksum": self.imported_checksum,
            "primary_interactions": self.primary_interactions,
        }


@dataclass(frozen=True)
class EvaluationExample:
    example_id: str
    example_version: str
    scope: ResourceScope
    provenance: ExampleProvenance
    content: ContentReference
    created_at: datetime
    audit_ref: str
    metadata: Mapping[str, str] = field(default_factory=dict)
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    @property
    def stable_identity(self) -> tuple[str, str]:
        return (self.example_id, self.example_version)

    @property
    def checksum(self) -> str:
        payload = {
            "example_id": self.example_id,
            "example_version": self.example_version,
            "scope": self.scope.normalized(),
            "provenance": self.provenance.public(),
            "content": self.content.public(),
            "metadata": dict(sorted(self.metadata.items())),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {
            "example_id": self.example_id,
            "example_version": self.example_version,
            "scope": self.scope.normalized(),
            "provenance": self.provenance.public(),
            "content": self.content.public(),
            "created_at": _aware(self.created_at).isoformat(),
            "audit_ref": self.audit_ref,
            "metadata": dict(self.metadata),
            "checksum": self.checksum,
            "content_included": False,
            "contract_version": self.contract_version,
        }


@dataclass(frozen=True)
class EvaluationDataset:
    dataset_id: str
    dataset_version: str
    scope: ResourceScope
    owner: str
    examples: tuple[EvaluationExample, ...]
    created_at: datetime
    allowed_actions: tuple[str, ...] = ()
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for example in self.examples:
            self.scope.assert_same_authority(example.scope)

    @property
    def digest(self) -> str:
        payload = {
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "scope": self.scope.normalized(),
            "examples": [example.checksum for example in self.examples],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "scope": self.scope.normalized(),
            "owner": self.owner,
            "example_count": len(self.examples),
            "digest": self.digest,
            "created_at": _aware(self.created_at).isoformat(),
            "allowed_actions": list(self.allowed_actions),
            "content_included": False,
            "contract_version": self.contract_version,
        }


def content_digest_for_fixture(value: str) -> str:
    """Build a digest for fixture/test content without retaining the content."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
