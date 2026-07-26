"""P24 Annotation Queue contract proof."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.evaluation.dataset import EvaluationExample, P24_EVALUATION_CONTRACT_VERSION


class AnnotationState(StrEnum):
    OPEN = "open"
    CLAIMED = "claimed"
    COMPLETED = "completed"
    CONFLICT = "conflict"
    EXPIRED = "expired"


@dataclass
class AnnotationTask:
    task_id: str
    example: EvaluationExample
    required_reviewers: int
    created_by: str
    state: AnnotationState = AnnotationState.OPEN
    claimed_by: str | None = None
    claim_expires_at: datetime | None = None
    reviews: dict[str, str] | None = None
    contract_version: str = P24_EVALUATION_CONTRACT_VERSION

    def claim(self, *, actor: str, ttl: timedelta, maker: str | None = None) -> None:
        if maker and maker == actor:
            raise ValueError("annotation_sod_violation")
        now = datetime.now(UTC)
        current_claim_reviewed = bool(self.claimed_by and self.reviews and self.claimed_by in self.reviews)
        if (
            self.claim_expires_at
            and self.claim_expires_at > now
            and self.claimed_by
            and self.claimed_by != actor
            and not current_claim_reviewed
        ):
            raise ValueError("annotation_task_already_claimed")
        self.claimed_by = actor
        self.claim_expires_at = now + ttl
        self.state = AnnotationState.CLAIMED

    def submit_review(self, *, actor: str, label: str) -> None:
        if self.claimed_by != actor:
            raise ValueError("annotation_claim_required")
        self.reviews = self.reviews or {}
        self.reviews[actor] = label
        labels = set(self.reviews.values())
        if len(labels) > 1:
            self.state = AnnotationState.CONFLICT
        elif len(self.reviews) >= self.required_reviewers:
            self.state = AnnotationState.COMPLETED

    def effective_state(self, *, now: datetime | None = None) -> AnnotationState:
        """State with claim expiry applied: an expired claim must report EXPIRED."""

        effective_now = now or datetime.now(UTC)
        if (
            self.state == AnnotationState.CLAIMED
            and self.claim_expires_at is not None
            and self.claim_expires_at <= effective_now
        ):
            return AnnotationState.EXPIRED
        return self.state

    def public(self, *, now: datetime | None = None) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "example_ref": {
                "example_id": self.example.example_id,
                "example_version": self.example.example_version,
                "digest": self.example.checksum,
            },
            "required_reviewers": self.required_reviewers,
            "created_by": self.created_by,
            "state": self.effective_state(now=now).value,
            "claimed_by": self.claimed_by,
            "claim_expires_at": self.claim_expires_at.isoformat() if self.claim_expires_at else None,
            "review_count": len(self.reviews or {}),
            "content_included": False,
            "contract_version": self.contract_version,
        }
