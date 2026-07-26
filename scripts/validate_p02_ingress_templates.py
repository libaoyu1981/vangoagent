#!/usr/bin/env python
"""Static validation for inactive CPv2 P02 Stage 0N ingress templates."""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit


SCHEMA = "cpv2-p02-ingress-template-validation/v1"
HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
HEADER_TOKEN_RE = re.compile(r"^[!#$%&'+\-.^_`|~0-9A-Za-z]+$")
ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    status: str
    file: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "file": self.file,
            "detail": self.detail,
        }


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _read(root: Path, rel_path: str) -> tuple[Path, str]:
    path = root / rel_path
    return path, path.read_text(encoding="utf-8")


def _check(checks: list[Check], *, root: Path, rel_path: str, id: str, title: str, ok: bool, detail: str) -> None:
    checks.append(
        Check(
            id=id,
            title=title,
            status="pass" if ok else "fail",
            file=_rel(root / rel_path, root),
            detail=detail,
        )
    )


def _block(text: str, marker: str) -> str:
    start = text.find(marker)
    if start < 0:
        return ""
    brace = text.find("{", start)
    if brace < 0:
        return ""
    depth = 0
    for index in range(brace, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return ""


def _contains_all(text: str, values: Iterable[str]) -> bool:
    return all(value in text for value in values)


def _env_value(text: str, key: str) -> str | None:
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        candidate, value = line.split("=", 1)
        if candidate.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def _exact_https_origin(value: str) -> bool:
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
    return _origin_host_ok(parsed.hostname)


def _origin_host_ok(hostname: str | None) -> bool:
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


def _exact_origin_list(value: str | None) -> bool:
    if not value:
        return False
    origins = [part.strip() for part in value.split(",") if part.strip()]
    return bool(origins) and all(_exact_https_origin(origin) for origin in origins)


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _exact_method_list(value: str | None) -> bool:
    methods = _split_csv(value)
    return bool(methods) and len(set(methods)) == len(methods) and all(method in ALLOWED_HTTP_METHODS for method in methods)


def _exact_header_list(value: str | None) -> bool:
    headers = _split_csv(value)
    normalized = [header.lower() for header in headers]
    return (
        bool(headers)
        and len(set(normalized)) == len(normalized)
        and "range" not in normalized
        and all("*" not in header and HEADER_TOKEN_RE.fullmatch(header) for header in headers)
    )


def validate_repo(root: Path) -> dict[str, object]:
    root = root.resolve()
    checks: list[Check] = []
    nginx_rel = "deploy/agent/p02-stage0n/nginx.staging.conf.template"
    compose_rel = "deploy/agent/p02-stage0n/docker-compose.staging.yml.template"
    env_rel = "deploy/agent/p02-stage0n/env.staging.example"
    readme_rel = "deploy/agent/p02-stage0n/README.md"

    try:
        _, nginx = _read(root, nginx_rel)
        _, compose = _read(root, compose_rel)
        _, env = _read(root, env_rel)
        _, readme = _read(root, readme_rel)
    except FileNotFoundError as exc:
        missing = Path(exc.filename or "")
        return {
            "schema": SCHEMA,
            "root": str(root),
            "summary": {"total_checks": 1, "failed_checks": 1, "ok": False},
            "checks": [
                Check(
                    id="P02-TEMPLATE-FILE-MISSING",
                    title="required P02 template file exists",
                    status="fail",
                    file=_rel(missing, root),
                    detail=f"Missing required template file: {missing}",
                ).as_dict()
            ],
        }

    readme_lower = readme.lower()
    _check(
        checks,
        root=root,
        rel_path=readme_rel,
        id="P02-TEMPLATE-INACTIVE-README",
        title="README states templates are inactive and require owner signoff",
        ok="inactive" in readme_lower
        and "owner" in readme_lower
        and "signoff" in readme_lower
        and "disallowed use" in readme_lower,
        detail="Templates must be reviewable without enabling staging or production exposure.",
    )

    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-HOST-DENY",
        title="Nginx template rejects non-allowlisted Host via default server",
        ok="default_server" in nginx and "return 421" in nginx and "server_name __P02_STAGING_HOST__" in nginx,
        detail="Host allowlist must be explicit; unknown hosts must not reach Gateway business routes.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-TLS-HSTS",
        title="Nginx template includes TLS and HSTS controls",
        ok=_contains_all(
            nginx,
            [
                "listen 8443 ssl http2",
                "ssl_certificate /run/secrets/p02_staging_tls_crt",
                "ssl_certificate_key /run/secrets/p02_staging_tls_key",
                "Strict-Transport-Security",
            ],
        ),
        detail="TLS/HSTS must be present before staging protocol acceptance.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-SECURITY-HEADERS",
        title="Nginx template emits security response headers",
        ok=_contains_all(
            nginx,
            [
                "X-Content-Type-Options",
                "X-Frame-Options",
                "Referrer-Policy",
                "Permissions-Policy",
                "Content-Security-Policy",
            ],
        ),
        detail="Security headers are part of P02 ingress hardening.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-NO-WILDCARD-ACAO",
        title="Nginx template does not emit wildcard ACAO",
        ok=not re.search(r"Access-Control-Allow-Origin\s+['\"]?\*", nginx),
        detail="API CORS must use exact-origin allowlist, never wildcard.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-HIDES-UPSTREAM-CORS",
        title="Nginx template hides upstream CORS headers",
        ok=_contains_all(
            nginx,
            [
                "proxy_hide_header Access-Control-Allow-Origin",
                "proxy_hide_header Access-Control-Allow-Headers",
                "proxy_hide_header Access-Control-Allow-Methods",
            ],
        ),
        detail="Ingress must prevent duplicate/conflicting ACAO from downstream Gateway/Yudao.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-EXACT-ORIGIN-MAP",
        title="Nginx template uses an exact allowed-origin map",
        ok="map $http_origin $cpv2_cors_origin" in nginx
        and "__P02_ALLOWED_ORIGIN_MAP__" in nginx
        and "__P02_ALLOWED_ORIGIN_REGEX__" not in nginx
        and "~^https://" not in nginx,
        detail="Allowed origins must render to exact map entries from signed staging/prod inputs, not regex or wildcard rules.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-ROUTE-SPLIT",
        title="Nginx template splits static, /admin-api, /v1, health, readiness, metrics, and inbound routes",
        ok=_contains_all(
            nginx,
            [
                "location / {",
                "location ^~ /admin-api/",
                "location ^~ /v1/",
                "location = /health",
                "location = /ready",
                "location = /metrics",
                "location = /v1/admin/readiness-summary",
                "location ^~ /v1/im/hooks/",
                "location ^~ /v1/hooks/",
            ],
        ),
        detail="Route split must be explicit; current static nginx is not reused as an API proxy.",
    )
    readiness_summary_block = _block(nginx, "location = /v1/admin/readiness-summary")
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-AUTHED-READINESS-SUMMARY",
        title="/v1/admin/readiness-summary is same-origin authenticated, not private-CIDR only",
        ok=_contains_all(
            readiness_summary_block,
            [
                "proxy_pass http://vango_gateway/v1/admin/readiness-summary",
                "Access-Control-Allow-Origin $cpv2_cors_origin",
                "GET,OPTIONS",
            ],
        )
        and "allow __P02_PRIVATE_PROBE_CIDR__;" not in readiness_summary_block
        and "deny all;" not in readiness_summary_block,
        detail="Control UI needs an authorized summary path while detailed /ready stays private.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-PRIVATE-READY-METRICS-ADMIN",
        title="/ready, /metrics, and /v1/admin are private-CIDR gated",
        ok=all(
            "allow __P02_PRIVATE_PROBE_CIDR__;" in _block(nginx, marker)
            and "deny all;" in _block(nginx, marker)
            for marker in ("location = /ready", "location = /metrics", "location ^~ /v1/admin/")
        ),
        detail="Public unauthenticated users must not access detailed readiness, metrics, or admin routes.",
    )
    private_admin_block = _block(nginx, "location ^~ /v1/admin/")
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-PRIVATE-ADMIN-NO-PREFLIGHT-BYPASS",
        title="/v1/admin private route does not return public CORS preflight before ACL",
        ok="if ($request_method = OPTIONS)" not in private_admin_block
        and "Access-Control-Allow-Origin" not in private_admin_block
        and "Access-Control-Allow-Methods" not in private_admin_block
        and "Access-Control-Allow-Headers" not in private_admin_block,
        detail="Private admin routes must not expose an OPTIONS/CORS shortcut that can run before access checks.",
    )
    chat_block = _block(nginx, "location = /v1/chat")
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-SSE-NO-BUFFERING",
        title="/v1/chat disables proxy buffering for SSE",
        ok=_contains_all(chat_block, ["proxy_buffering off", "proxy_read_timeout 3600s", "proxy_http_version 1.1"]),
        detail="SSE acceptance requires streaming and cancel/idle-timeout behavior, not just HTTP 200.",
    )
    files_block = _block(nginx, "location ^~ /v1/files/")
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-FILE-LIMITS-HEADERS",
        title="/v1/files has upload limit and exposes download headers",
        ok=_contains_all(
            files_block,
            ["client_max_body_size __P02_FILE_UPLOAD_MAX_BODY__", "Access-Control-Expose-Headers", "content-disposition", "range"],
        ),
        detail="File upload/download/inline/preview must preserve body and range/header semantics.",
    )
    inbound_ok = True
    for marker in ("location ^~ /v1/im/hooks/", "location ^~ /v1/hooks/"):
        inbound_block = _block(nginx, marker)
        inbound_ok = inbound_ok and _contains_all(
            inbound_block,
            [
                "allow __P02_INBOUND_PROVIDER_CIDR__;",
                "deny all;",
                "client_max_body_size __P02_INBOUND_MAX_BODY__",
                "proxy_request_buffering off",
                "proxy_buffering off",
            ],
        )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-INBOUND-RAW-BODY-LIMITS",
        title="Inbound webhook routes have source ACL, limits, and raw-body-safe proxying",
        ok=inbound_ok,
        detail="P02 owns transport limits and raw body preservation; P06 owns business signature/replay/idempotency.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-RATE-ZONES",
        title="Nginx template defines public, API-scope, and inbound rate zones",
        ok=_contains_all(
            nginx,
            [
                "limit_req_zone $binary_remote_addr zone=cpv2_public_liveness",
                "limit_req_zone $binary_remote_addr zone=cpv2_api_scope",
                "limit_req_zone $binary_remote_addr zone=cpv2_inbound_source",
                "limit_req zone=",
            ],
        )
        and "$http_x_vango_project" not in nginx
        and "$cpv2_api_scope_bucket" not in nginx,
        detail="Ingress rate/resource budget hooks must use trusted source identity, not client-controlled scope headers.",
    )
    _check(
        checks,
        root=root,
        rel_path=nginx_rel,
        id="P02-NGINX-PROXY-CHAIN",
        title="Nginx template sets trusted proxy forwarding headers and strips client service identity",
        ok=_contains_all(
            nginx,
            [
                "proxy_set_header X-Forwarded-For $remote_addr",
                "proxy_set_header X-Forwarded-Proto https",
                'proxy_set_header Forwarded ""',
                'proxy_set_header X-Vango-Service-Identity ""',
            ],
        )
        and "$proxy_add_x_forwarded_for" not in nginx,
        detail="Forwarded headers must be rewritten by ingress; clients must not spoof proxy chain or service identity.",
    )

    _check(
        checks,
        root=root,
        rel_path=compose_rel,
        id="P02-COMPOSE-NO-DIRECT-8000",
        title="Staging compose template does not publish Gateway 8000",
        ok=not re.search(r'["\']?8000\s*:\s*8000["\']?', compose) and "expose:" in compose and '"8000"' in compose,
        detail="Gateway 8000 must be internal-only in staging/prod boundary designs.",
    )
    _check(
        checks,
        root=root,
        rel_path=compose_rel,
        id="P02-COMPOSE-LOOPBACK-INGRESS",
        title="Staging ingress template binds only loopback ports by default",
        ok="127.0.0.1:${P02_STAGING_HTTP_PORT:-18080}:8080" in compose
        and "127.0.0.1:${P02_STAGING_HTTPS_PORT:-18443}:8443" in compose,
        detail="Inactive staging defaults must not create public exposure.",
    )
    _check(
        checks,
        root=root,
        rel_path=compose_rel,
        id="P02-COMPOSE-INTERNAL-NETWORK",
        title="Staging compose template uses an internal gateway network",
        ok="p02_internal:" in compose and "internal: true" in compose and "p02_edge:" in compose,
        detail="Gateway and dependencies should remain behind ingress-controlled boundaries.",
    )
    _check(
        checks,
        root=root,
        rel_path=compose_rel,
        id="P02-COMPOSE-NO-DEV-DATA-MOUNT",
        title="Staging compose template does not mount repository data/logs directories",
        ok="../../data:/app/data" not in compose and "../../logs:/app/logs" not in compose and "p02_gateway_data" in compose,
        detail="Staging templates must protect developer data and avoid importing production-like mutable state.",
    )
    _check(
        checks,
        root=root,
        rel_path=env_rel,
        id="P02-ENV-SECRETREF-PLACEHOLDERS",
        title="Environment example uses SecretRef placeholders and no literal private keys",
        ok="secretref://cpv2-p02/staging/tls" in env
        and "secretref://cpv2-p02/staging/workload-identity" in env
        and "BEGIN PRIVATE KEY" not in env
        and "Authorization:" not in env,
        detail="Secrets must remain external to the repository.",
    )
    _check(
        checks,
        root=root,
        rel_path=env_rel,
        id="P02-ENV-EXACT-ORIGINS",
        title="Environment example uses exact https origins, not regex/wildcard CORS",
        ok=_exact_origin_list(_env_value(env, "P02_ALLOWED_ORIGINS"))
        and "P02_ALLOWED_ORIGIN_REGEX" not in env,
        detail="Signed origins must be exact scheme+host origins without wildcard, path, query, fragment, or regex.",
    )
    _check(
        checks,
        root=root,
        rel_path=env_rel,
        id="P02-ENV-EXACT-METHODS-HEADERS",
        title="Environment example uses exact method/header allowlists without wildcard or file-only range",
        ok=_exact_method_list(_env_value(env, "P02_ALLOWED_METHODS"))
        and _exact_header_list(_env_value(env, "P02_ALLOWED_HEADERS")),
        detail="API CORS methods and headers must be explicit allowlists without wildcard or duplicate values; /v1/files appends range explicitly.",
    )

    check_dicts = [check.as_dict() for check in checks]
    failed = [check for check in check_dicts if check["status"] != "pass"]
    return {
        "schema": SCHEMA,
        "root": str(root),
        "summary": {
            "total_checks": len(check_dicts),
            "failed_checks": len(failed),
            "ok": not failed,
        },
        "checks": check_dicts,
        "failures": failed,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate inactive CPv2 P02 ingress templates.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero when any validation check fails.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = validate_repo(Path(args.root))
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    if args.check and not report["summary"]["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
