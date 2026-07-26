from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

NoAnswerReason = Literal[
    "acl_filtered",
    "insufficient_citations",
    "low_confidence",
    "no_candidates",
    "rls_denied",
]


@dataclass(frozen=True)
class AclScope:
    tenant_id: str
    project: str
    user_id: str
    region: str | None = None
    data_scope_version: str | None = None
    allowed: bool = True
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Citation:
    source_id: str
    title: str | None = None
    url: str | None = None
    score: float | None = None
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RagTrace:
    query_hash: str
    candidate_count: int
    filtered_count: int
    returned_count: int
    min_score: float | None
    top_score: float | None
    threshold: float
    acl_policy_version: str | None = None
    source_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class NoAnswer:
    reason: NoAnswerReason
    message: str
    trace: RagTrace

    def to_dict(self) -> dict:
        out = asdict(self)
        out["trace"] = self.trace.to_dict()
        return out


@dataclass(frozen=True)
class RagDecision:
    answerable: bool
    trace: RagTrace
    no_answer: NoAnswer | None = None

    def to_dict(self) -> dict:
        return {
            "answerable": self.answerable,
            "trace": self.trace.to_dict(),
            "no_answer": self.no_answer.to_dict() if self.no_answer else None,
        }
