#!/usr/bin/env python
"""Render the inactive CPv2 P02 Stage 0N nginx ingress template safely.

Default behavior is check-only and writes nothing. Rendering to disk requires
an explicit owner-signoff acknowledgement and is restricted to the template
build directory under deploy/agent/p02-stage0n/build.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit


SCHEMA = "cpv2-p02-ingress-template-render/v1"
TEMPLATE_REL = "deploy/agent/p02-stage0n/nginx.staging.conf.template"
ENV_REL = "deploy/agent/p02-stage0n/env.staging.example"
BUILD_REL = "deploy/agent/p02-stage0n/build"

PLACEHOLDER_TO_ENV = {
    "__P02_PUBLIC_HEALTH_RATE__": "P02_PUBLIC_HEALTH_RATE",
    "__P02_API_SCOPE_RATE__": "P02_API_SCOPE_RATE",
    "__P02_INBOUND_SOURCE_RATE__": "P02_INBOUND_SOURCE_RATE",
    "__P02_YUDAO_UPSTREAM__": "P02_YUDAO_UPSTREAM",
    "__P02_STAGING_HOST__": "P02_STAGING_HOST",
    "__P02_PRIVATE_PROBE_CIDR__": "P02_PRIVATE_PROBE_CIDR",
    "__P02_SERVICE_IDENTITY_REF__": "P02_SERVICE_IDENTITY_REF",
    "__P02_ALLOWED_METHODS__": "P02_ALLOWED_METHODS",
    "__P02_ALLOWED_HEADERS__": "P02_ALLOWED_HEADERS",
    "__P02_FILE_UPLOAD_MAX_BODY__": "P02_FILE_UPLOAD_MAX_BODY",
    "__P02_INBOUND_PROVIDER_CIDR__": "P02_INBOUND_PROVIDER_CIDR",
    "__P02_INBOUND_MAX_BODY__": "P02_INBOUND_MAX_BODY",
}
REQUIRED_ENV_KEYS = tuple(PLACEHOLDER_TO_ENV.values()) + ("P02_ALLOWED_ORIGINS",)

PLACEHOLDER_RE = re.compile(r"__P02_[A-Z0-9_]+__")
SECRET_VALUE_RE = re.compile(r"(BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|Authorization:|Bearer\s+[A-Za-z0-9._~+/=-]+)", re.IGNORECASE)
HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
HEADER_TOKEN_RE = re.compile(r"^[!#$%&'+\-.^_`|~0-9A-Za-z]+$")
ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


@dataclass(frozen=True)
class RenderResult:
    ok: bool
    rendered: str
    unresolved: tuple[str, ...]
    missing_env: tuple[str, ...]
    output_path: str | None
    wrote_file: bool
    error: str | None = None

    def report(self) -> dict[str, object]:
        return {
            "schema": SCHEMA,
            "ok": self.ok,
            "unresolved": list(self.unresolved),
            "missing_env": list(self.missing_env),
            "output_path": self.output_path,
            "wrote_file": self.wrote_file,
            "error": self.error,
            "rendered_bytes": len(self.rendered.encode("utf-8")),
        }


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _safe_rate(value: str) -> bool:
    return bool(re.fullmatch(r"\d+[rR]/[smhd]", value))


def _safe_size(value: str) -> bool:
    return bool(re.fullmatch(r"\d+[kKmMgG]?", value))


def _safe_cidr(value: str) -> bool:
    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError:
        return False
    return network.prefixlen > 0


def _safe_host(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9.-]+", value))


def _safe_exact_https_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        return False
    if parsed.username or parsed.password:
        return False
    if port is not None and not 1 <= port <= 65535:
        return False
    return _safe_origin_host(parsed.hostname)


def _safe_origin_host(hostname: str | None) -> bool:
    if not hostname or "*" in hostname or "_" in hostname:
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    if len(hostname) > 253 or hostname.endswith("."):
        return False
    labels = hostname.split(".")
    return all(HOST_LABEL_RE.fullmatch(label) for label in labels)


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _safe_method_list(value: str) -> bool:
    methods = _split_csv(value)
    return bool(methods) and len(set(methods)) == len(methods) and all(method in ALLOWED_HTTP_METHODS for method in methods)


def _safe_header_list(value: str) -> bool:
    headers = _split_csv(value)
    normalized = [header.lower() for header in headers]
    return (
        bool(headers)
        and len(set(normalized)) == len(normalized)
        and "range" not in normalized
        and all("*" not in header and HEADER_TOKEN_RE.fullmatch(header) for header in headers)
    )


def _origin_map_entries(value: str) -> str:
    return "\n".join(f'    "{origin}" $http_origin;' for origin in _split_csv(value))


def validate_env_values(values: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for key in REQUIRED_ENV_KEYS:
        if not values.get(key):
            errors.append(f"missing required env {key}")
    if "P02_STAGING_HOST" in values and not _safe_host(values["P02_STAGING_HOST"]):
        errors.append("P02_STAGING_HOST must be a host name without scheme/path")
    if "P02_ALLOWED_ORIGINS" in values:
        origins = _split_csv(values["P02_ALLOWED_ORIGINS"])
        invalid = [origin for origin in origins if not _safe_exact_https_origin(origin)]
        if not origins or invalid:
            errors.append("P02_ALLOWED_ORIGINS must be comma-separated exact https:// origins without wildcard/path/query/fragment")
    for key in ("P02_PUBLIC_HEALTH_RATE", "P02_API_SCOPE_RATE", "P02_INBOUND_SOURCE_RATE"):
        if key in values and not _safe_rate(values[key]):
            errors.append(f"{key} must use nginx rate format like 30r/m")
    for key in ("P02_PRIVATE_PROBE_CIDR", "P02_INBOUND_PROVIDER_CIDR"):
        if key in values and not _safe_cidr(values[key]):
            errors.append(f"{key} must be valid CIDR notation and not an unrestricted /0 network")
    for key in ("P02_FILE_UPLOAD_MAX_BODY", "P02_INBOUND_MAX_BODY"):
        if key in values and not _safe_size(values[key]):
            errors.append(f"{key} must use nginx size format like 256k or 25m")
    if "P02_ALLOWED_METHODS" in values and not _safe_method_list(values["P02_ALLOWED_METHODS"]):
        errors.append("P02_ALLOWED_METHODS must be a comma-separated exact method allowlist without wildcard or duplicates")
    if "P02_ALLOWED_HEADERS" in values and not _safe_header_list(values["P02_ALLOWED_HEADERS"]):
        errors.append("P02_ALLOWED_HEADERS must be a comma-separated exact header allowlist without wildcard, duplicates, or range")
        if "range" in [header.lower() for header in _split_csv(values["P02_ALLOWED_HEADERS"])]:
            errors.append("P02_ALLOWED_HEADERS must not include range because /v1/files appends range explicitly")
    for key, value in values.items():
        if SECRET_VALUE_RE.search(value):
            errors.append(f"{key} appears to contain a literal secret; use SecretRef or local fixture path")
    return errors


def render_template(template: str, values: dict[str, str]) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    missing = tuple(sorted(env for env in REQUIRED_ENV_KEYS if not values.get(env)))
    rendered = template
    for placeholder, env_key in PLACEHOLDER_TO_ENV.items():
        rendered = rendered.replace(placeholder, values.get(env_key, placeholder))
    if values.get("P02_ALLOWED_ORIGINS"):
        rendered = rendered.replace("__P02_ALLOWED_ORIGIN_MAP__", _origin_map_entries(values["P02_ALLOWED_ORIGINS"]))
    unresolved = tuple(sorted(set(PLACEHOLDER_RE.findall(rendered))))
    return rendered, unresolved, missing


def _resolve_output(root: Path, output: str | None) -> Path | None:
    if output is None:
        return None
    root = root.resolve()
    build_dir = (root / BUILD_REL).resolve()
    path = (root / output).resolve() if not Path(output).is_absolute() else Path(output).resolve()
    try:
        path.relative_to(build_dir)
    except ValueError as exc:
        raise ValueError(f"output must stay under {BUILD_REL}") from exc
    return path


def render_repo(
    root: Path,
    *,
    env_file: str = ENV_REL,
    output: str | None = None,
    ack_owner_signoff: bool = False,
) -> RenderResult:
    root = root.resolve()
    template = (root / TEMPLATE_REL).read_text(encoding="utf-8")
    values = parse_env((root / env_file).read_text(encoding="utf-8"))
    validation_errors = validate_env_values(values)
    rendered, unresolved, missing = render_template(template, values)
    if validation_errors:
        return RenderResult(
            ok=False,
            rendered=rendered,
            unresolved=unresolved,
            missing_env=missing,
            output_path=None,
            wrote_file=False,
            error="; ".join(validation_errors),
        )
    if unresolved or missing:
        return RenderResult(
            ok=False,
            rendered=rendered,
            unresolved=unresolved,
            missing_env=missing,
            output_path=None,
            wrote_file=False,
            error="template has unresolved placeholders or missing env",
        )
    output_path = _resolve_output(root, output)
    if output_path is not None and not ack_owner_signoff:
        return RenderResult(
            ok=False,
            rendered=rendered,
            unresolved=unresolved,
            missing_env=missing,
            output_path=str(output_path),
            wrote_file=False,
            error="writing rendered ingress requires --ack-owner-signoff",
        )
    wrote_file = False
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
        wrote_file = True
    return RenderResult(
        ok=True,
        rendered=rendered,
        unresolved=unresolved,
        missing_env=missing,
        output_path=str(output_path) if output_path else None,
        wrote_file=wrote_file,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Render inactive CPv2 P02 ingress template safely.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    parser.add_argument("--env-file", default=ENV_REL, help="Env file relative to root. Defaults to env.staging.example.")
    parser.add_argument("--out", help=f"Optional rendered nginx output path. Must be under {BUILD_REL}.")
    parser.add_argument("--ack-owner-signoff", action="store_true", help="Required before writing rendered config to disk.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if rendering validation fails.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON report.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        result = render_repo(
            Path(args.root),
            env_file=args.env_file,
            output=args.out,
            ack_owner_signoff=args.ack_owner_signoff,
        )
    except Exception as exc:
        result = RenderResult(
            ok=False,
            rendered="",
            unresolved=(),
            missing_env=(),
            output_path=None,
            wrote_file=False,
            error=str(exc),
        )
    print(json.dumps(result.report(), ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    if args.check and not result.ok:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
