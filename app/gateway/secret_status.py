from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from vango_harness.secrets.ref import SecretRef, parse_secret_ref
from vango_harness.secrets.resolver import SecretResolver

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")
_SECRET_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|credential|authorization|dsn)", re.I)


def collect_secret_status(path: str | Path, resolver: SecretResolver | None = None) -> list[dict[str, Any]]:
    resolver = resolver or SecretResolver()
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    rows: list[dict[str, Any]] = []
    _walk(raw, "", rows, resolver)
    return rows


def _walk(value: Any, key_path: str, rows: list[dict[str, Any]], resolver: SecretResolver) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            next_path = f"{key_path}.{key}" if key_path else str(key)
            _walk(item, next_path, rows, resolver)
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _walk(item, f"{key_path}[{idx}]", rows, resolver)
        return
    if not isinstance(value, str):
        return

    refs = _refs_for_value(key_path, value)
    for ref, legacy in refs:
        preview = resolver.resolve_ref(ref).preview()
        rows.append(
            {
                "key_path": key_path,
                "ref": preview.ref,
                "scheme": ref.scheme,
                "source": preview.source,
                "present": preview.present,
                "preview": preview.preview,
                "legacy_placeholder": legacy,
            }
        )


def _refs_for_value(key_path: str, value: str) -> list[tuple[SecretRef, bool]]:
    raw = (value or "").strip()
    parsed = parse_secret_ref(raw)
    if parsed is not None:
        return [(parsed, False)]
    refs = [(SecretRef(scheme="env", name=match.group(1)), True) for match in _ENV_RE.finditer(value)]
    if refs:
        return refs
    if _SECRET_KEY_RE.search(key_path) and raw.startswith(("Bearer ", "sk-", "ak-")):
        return [(SecretRef(scheme="env", name=key_path.upper().replace(".", "_")), True)]
    return []
