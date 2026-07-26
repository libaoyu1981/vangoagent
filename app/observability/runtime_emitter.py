from __future__ import annotations

from dataclasses import dataclass, field

from .telemetry_envelope import TelemetryEnvelope
from .telemetry_schema import (
    CoverageState,
    PRODUCTION_BACKEND_WRITES_ALLOWED,
    PRODUCTION_DOUBLE_SEND_ALLOWED,
    RUN_EVENTS_REMAINS_AUTHORITATIVE,
    SCHEMA_SPIKE_ONLY,
)

AUTHORITY_PATH = "vango_harness.run_events.record_run_event"
BACKEND_KIND = "synthetic_local_only"


@dataclass(frozen=True)
class EmitterConfig:
    feature_flag_enabled: bool = False
    sample_rate: float = 0.0
    queue_limit: int = 128
    timeout_ms: int = 50
    backend_kind: str = BACKEND_KIND
    production_double_send_enabled: bool = False

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not SCHEMA_SPIKE_ONLY:
            errors.append("schema_spike_only_marker_missing")
        if PRODUCTION_BACKEND_WRITES_ALLOWED:
            errors.append("production_backend_write_not_allowed")
        if PRODUCTION_DOUBLE_SEND_ALLOWED or self.production_double_send_enabled:
            errors.append("production_double_send_not_allowed")
        if not RUN_EVENTS_REMAINS_AUTHORITATIVE:
            errors.append("run_events_must_remain_authoritative")
        if self.backend_kind != BACKEND_KIND:
            errors.append("backend_must_be_synthetic_local_only")
        if not 0.0 <= self.sample_rate <= 1.0:
            errors.append("sample_rate_out_of_range")
        if self.queue_limit < 1:
            errors.append("queue_limit_must_be_positive")
        if self.timeout_ms < 1:
            errors.append("timeout_must_be_positive")
        return errors


@dataclass(frozen=True)
class EmitResult:
    accepted: bool
    coverage_state: CoverageState
    reason: str
    queue_depth: int
    dropped: bool = False


@dataclass
class RuntimeEmitterProof:
    config: EmitterConfig = field(default_factory=EmitterConfig)
    _queue: list[TelemetryEnvelope] = field(default_factory=list)
    _dropped_count: int = 0

    def emit(self, envelope: TelemetryEnvelope) -> EmitResult:
        config_errors = self.config.validate()
        if config_errors:
            return self._unsupported(";".join(config_errors))
        envelope_errors = envelope.validate()
        if envelope_errors:
            return self._unsupported(";".join(envelope_errors))
        if not self.config.feature_flag_enabled:
            return EmitResult(
                accepted=False,
                coverage_state=CoverageState.NO_TELEMETRY,
                reason="feature_flag_disabled",
                queue_depth=len(self._queue),
            )
        if self.config.sample_rate <= 0:
            self._dropped_count += 1
            return EmitResult(
                accepted=False,
                coverage_state=CoverageState.DROPPED,
                reason="sampled_out",
                queue_depth=len(self._queue),
                dropped=True,
            )
        if len(self._queue) >= self.config.queue_limit:
            self._dropped_count += 1
            return EmitResult(
                accepted=False,
                coverage_state=CoverageState.DROPPED,
                reason="queue_full",
                queue_depth=len(self._queue),
                dropped=True,
            )
        self._queue.append(envelope)
        return EmitResult(
            accepted=True,
            coverage_state=CoverageState.CAPTURED,
            reason="queued_synthetic_only",
            queue_depth=len(self._queue),
        )

    def flush_synthetic(self) -> list[TelemetryEnvelope]:
        batch = list(self._queue)
        self._queue.clear()
        return batch

    def rollback(self) -> None:
        self._queue.clear()

    def proof_metrics(self) -> dict[str, int | str | bool]:
        return {
            "backend_kind": self.config.backend_kind,
            "feature_flag_enabled": self.config.feature_flag_enabled,
            "queue_depth": len(self._queue),
            "dropped_count": self._dropped_count,
            "run_events_authoritative": RUN_EVENTS_REMAINS_AUTHORITATIVE,
        }

    def _unsupported(self, reason: str) -> EmitResult:
        return EmitResult(
            accepted=False,
            coverage_state=CoverageState.UNSUPPORTED,
            reason=reason,
            queue_depth=len(self._queue),
        )
