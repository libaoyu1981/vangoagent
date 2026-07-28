"""Fail-closed policy for script-backed skills.

The current run_skill_script implementation launches a child process in the
Agent container. Metadata such as sandbox_profile documents intent but is not
an OS-level sandbox. Public/production deployments therefore must not register
the tool until a separately isolated executor is implemented.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ScriptExecutionPolicyError(RuntimeError):
    """Raised when configuration requests an unavailable isolation boundary."""


_TRUE = {"1", "true", "yes", "on", "enabled"}
_FALSE = {"0", "false", "no", "off", "disabled", ""}


def _as_bool(value: Any, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in _TRUE:
        return True
    if normalized in _FALSE:
        return False
    raise ScriptExecutionPolicyError(f"invalid script execution boolean: {value!r}")


def resolve_script_execution_enabled(
    config: Mapping[str, Any],
    *,
    environ: Mapping[str, str],
    production_or_public: bool,
    community_edition: bool = False,
) -> bool:
    """Return whether the in-process script tool may be registered."""

    runtime = config.get("runtime") if isinstance(config, Mapping) else None
    runtime = runtime if isinstance(runtime, Mapping) else {}
    requested_raw: Any = environ.get("VANGO_RUN_SKILL_SCRIPT_ENABLED")
    if requested_raw is None:
        requested_raw = runtime.get("run_skill_script_enabled")
    requested = _as_bool(
        requested_raw,
        default=not production_or_public and not community_edition,
    )

    executor_requested = _as_bool(
        environ.get("VANGO_SCRIPT_SKILL_EXECUTOR_ENABLED"),
        default=False,
    )
    if executor_requested:
        raise ScriptExecutionPolicyError(
            "isolated script-skill executor is not implemented; keep "
            "VANGO_SCRIPT_SKILL_EXECUTOR_ENABLED=false"
        )
    if community_edition and requested:
        raise ScriptExecutionPolicyError(
            "community source edition forbids in-process run_skill_script; "
            "set VANGO_RUN_SKILL_SCRIPT_ENABLED=false"
        )
    if production_or_public and requested:
        raise ScriptExecutionPolicyError(
            "public/production deployment forbids in-process run_skill_script; "
            "set VANGO_RUN_SKILL_SCRIPT_ENABLED=false"
        )
    return requested
