from __future__ import annotations

from app.gateway.permission_catalog import build_default_tool_permissions


DEFAULT_TOOL_PERMISSIONS: dict[str, list[str]] = build_default_tool_permissions()


def build_tool_permissions(overrides: dict | None = None) -> dict[str, list[str]]:
    """Merge config overrides into the built-in business capability map.

    Missing tools are intentionally not treated as public. In permission-code
    mode, unmapped tools fail closed unless the middleware is configured
    otherwise.
    """
    merged = {name: list(perms) for name, perms in DEFAULT_TOOL_PERMISSIONS.items()}
    for name, perms in (overrides or {}).items():
        if perms is None:
            merged.pop(name, None)
        elif isinstance(perms, str):
            merged[name] = [perms]
        else:
            merged[name] = list(perms)
    return merged
