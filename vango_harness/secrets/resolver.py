from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

from .ref import SecretRef, SecretValue, parse_secret_ref

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")


class EnvSecretBackend:
    """Environment-backed SecretRef backend for the P0a MVP.

    ``secret://tenant/project/name`` maps to
    ``VANGO_SECRET_<TENANT>_<PROJECT>_<NAME>``. The lookup intentionally uses a
    namespaced environment key so config files can carry stable references while
    the runtime keeps real secret material outside control-plane data.
    """

    def __init__(self, environ: Mapping[str, str] | None = None):
        self.environ = environ if environ is not None else os.environ

    def resolve_env(self, name: str) -> str:
        return str(self.environ.get(name, ""))

    def resolve_secret(self, ref: SecretRef) -> str:
        key = "VANGO_SECRET_" + "_".join(
            _safe(part) for part in (ref.tenant_id, ref.project, ref.name) if part
        )
        return str(self.environ.get(key, ""))


class SecretResolver:
    def __init__(self, backend: EnvSecretBackend | None = None):
        self.backend = backend or EnvSecretBackend()

    def resolve_ref(self, ref: SecretRef) -> SecretValue:
        if ref.scheme == "env":
            return SecretValue(ref, self.backend.resolve_env(ref.name), "env")
        if ref.scheme == "secret":
            return SecretValue(ref, self.backend.resolve_secret(ref), "secret")
        raise ValueError(f"unsupported secret ref scheme: {ref.scheme}")

    def resolve_string(self, value: str) -> str:
        exact_ref = parse_secret_ref(value)
        if exact_ref:
            return self.resolve_ref(exact_ref).value

        def repl(match: re.Match[str]) -> str:
            return self.backend.resolve_env(match.group(1))

        return _ENV_RE.sub(repl, value)

    def preview(self, value: str):
        ref = parse_secret_ref(value)
        if ref is None:
            ref = SecretRef(scheme="env", name=value)
        return self.resolve_ref(ref).preview()


def resolve_config_value(value: Any, resolver: SecretResolver | None = None) -> Any:
    resolver = resolver or SecretResolver()
    if isinstance(value, str):
        return resolver.resolve_string(value)
    if isinstance(value, dict):
        return {key: resolve_config_value(item, resolver) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_config_value(item, resolver) for item in value]
    return value


def _safe(value: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(value or "")).strip("_").upper()
