"""Fail-closed safety primitives shared by Control Plane endpoints.

The v1 gateway historically used ``ProjectRegistry.resolve`` for both an
omitted selector and an invalid selector.  That conflated a deliberate default
with an untrusted, unknown scope.  Keep the distinction in one small module so
new endpoints cannot silently restore the fallback.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass
class ScopeResolutionError(ValueError):
    """An explicit project/profile selector could not be safely resolved."""

    code: str
    selector: str

    def __str__(self) -> str:
        return self.code


@dataclass
class RepositoryCapabilityError(RuntimeError):
    """A configured repository does not implement a requested safe read."""

    capability: str

    def __str__(self) -> str:
        return f"unsupported_repository_capability:{self.capability}"


@dataclass(frozen=True)
class ResolvedProjectScope:
    project: Any
    source: str
    profile_key: str | None = None


def _clean(value: str | None) -> str:
    return str(value or "").strip()


def resolve_project_scope(
    registry: Any,
    *,
    requested_project: str | None,
    requested_profile: str | None,
    profile_lookup: Callable[[str | None], Any | None],
) -> ResolvedProjectScope:
    """Resolve request scope without treating an invalid explicit input as default.

    A default project is valid only when callers omitted both selectors.  A
    profile always wins, but an explicit mismatching project remains an error.
    ``registry.get`` is deliberately used instead of ``resolve`` so callers
    receive a real project object, never an optional filter or fallback.
    """
    project_key = _clean(requested_project)
    profile_key = _clean(requested_profile)

    if profile_key:
        profile = profile_lookup(profile_key)
        if profile is None:
            raise ScopeResolutionError("unknown_profile", profile_key)
        profile_project = _clean(getattr(profile, "project_code", None))
        project = registry.get(profile_project)
        if project is None:
            raise ScopeResolutionError("unknown_profile_project", profile_project)
        if project_key and project_key != profile_project:
            raise ScopeResolutionError("profile_project_mismatch", project_key)
        return ResolvedProjectScope(project=project, source="profile", profile_key=profile_key)

    if project_key:
        project = registry.get(project_key)
        if project is None:
            raise ScopeResolutionError("unknown_project", project_key)
        return ResolvedProjectScope(project=project, source="project")

    default_key = _clean(getattr(registry, "default_key", None))
    project = registry.get(default_key)
    if project is None:
        raise ScopeResolutionError("default_project_unconfigured", default_key)
    return ResolvedProjectScope(project=project, source="default")


def bounded_limit(value: int | None, *, default: int, maximum: int) -> int:
    """Return a safe bounded query window without trusting route parameters."""
    try:
        candidate = int(default if value is None else value)
    except (TypeError, ValueError):
        candidate = default
    return max(1, min(candidate, maximum))


def require_repository_capability(repository: Any, capability: str):
    method = getattr(repository, capability, None)
    if not callable(method):
        raise RepositoryCapabilityError(capability)
    return method
