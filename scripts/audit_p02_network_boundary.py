#!/usr/bin/env python
"""Read-only CPv2 P02 network-boundary baseline audit.

This script intentionally does not change configuration.  It records the
current Stage 0N network-boundary facts that P02 must address before staging or
production exposure can be approved.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


SCHEMA = "cpv2-p02-network-boundary-audit/v1"


@dataclass(frozen=True)
class Finding:
    id: str
    title: str
    file: str
    status: str
    observed: bool
    severity: str
    detail: str
    expected_for_baseline: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "file": self.file,
            "status": self.status,
            "observed": self.observed,
            "severity": self.severity,
            "detail": self.detail,
            "expected_for_baseline": self.expected_for_baseline,
        }


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _read(root: Path, rel_path: str) -> tuple[Path, str | None]:
    path = root / rel_path
    try:
        return path, path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path, path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return path, None


def _finding(
    *,
    root: Path,
    rel_path: str,
    id: str,
    title: str,
    observed: bool,
    severity: str,
    detail: str,
    expected_for_baseline: bool = True,
) -> Finding:
    status = "observed" if observed else "not_observed"
    return Finding(
        id=id,
        title=title,
        file=_rel(root / rel_path, root),
        status=status,
        observed=observed,
        severity=severity,
        detail=detail,
        expected_for_baseline=expected_for_baseline,
    )


def _missing_file(root: Path, rel_path: str, id: str, title: str) -> Finding:
    return Finding(
        id=id,
        title=title,
        file=_rel(root / rel_path, root),
        status="missing_file",
        observed=False,
        severity="high",
        detail=f"Required file not found: {rel_path}",
        expected_for_baseline=True,
    )


def _route_segment(text: str, decorator: str) -> str:
    start = text.find(decorator)
    if start < 0:
        return ""
    rest = text[start:]
    match = re.search(r"\n@app\.(?:get|post|put|delete|patch)\(", rest[len(decorator) :])
    if not match:
        return rest
    return rest[: len(decorator) + match.start()]


def audit_repo(root: Path) -> dict[str, object]:
    root = root.resolve()
    findings: list[Finding] = []

    compose_path, compose = _read(root, "deploy/agent/docker-compose.yml")
    if compose is None:
        findings.append(_missing_file(root, "deploy/agent/docker-compose.yml", "P02-FILE-COMPOSE", "docker compose file exists"))
    else:
        direct_8000 = bool(re.search(r'["\']?8000\s*:\s*8000["\']?', compose))
        findings.append(
            _finding(
                root=root,
                rel_path="deploy/agent/docker-compose.yml",
                id="P02-COMPOSE-DIRECT-8000",
                title="Compose exposes FastAPI 8000 directly",
                observed=direct_8000,
                severity="critical",
                detail="P02 baseline expects current direct host-port 8000:8000 bypass to be present until staging/prod boundary work closes it.",
            )
        )

    dockerfile_path, dockerfile = _read(root, "deploy/agent/Dockerfile")
    if dockerfile is None:
        findings.append(_missing_file(root, "deploy/agent/Dockerfile", "P02-FILE-DOCKERFILE", "agent Dockerfile exists"))
    else:
        single_worker = "--workers\", \"1\"" in dockerfile or "--workers 1" in dockerfile
        findings.append(
            _finding(
                root=root,
                rel_path="deploy/agent/Dockerfile",
                id="P02-GATEWAY-SINGLE-WORKER",
                title="Gateway remains single-worker",
                observed=single_worker,
                severity="medium",
                detail="P02 must record this limitation and must not use worker count increases as a HA substitute.",
            )
        )

    nginx_path, nginx = _read(root, "web/scripts/deploy/nginx.conf")
    if nginx is None:
        findings.append(_missing_file(root, "web/scripts/deploy/nginx.conf", "P02-FILE-NGINX", "static nginx config exists"))
    else:
        no_proxy_pass = "proxy_pass" not in nginx
        wildcard_acao = bool(re.search(r"Access-Control-Allow-Origin['\"]?\s+['\"]\*", nginx))
        findings.append(
            _finding(
                root=root,
                rel_path="web/scripts/deploy/nginx.conf",
                id="P02-NGINX-NO-API-PROXY",
                title="Current nginx has no API proxy_pass",
                observed=no_proxy_pass,
                severity="high",
                detail="Current nginx is static SPA only; P02 must build a management ingress/reverse proxy from scratch.",
            )
        )
        findings.append(
            _finding(
                root=root,
                rel_path="web/scripts/deploy/nginx.conf",
                id="P02-NGINX-WILDCARD-ACAO",
                title="Static nginx emits wildcard ACAO",
                observed=wildcard_acao,
                severity="high",
                detail="Wildcard static CORS is a P02 input; production API CORS needs a single exact-origin execution layer.",
            )
        )

    config_path, config = _read(root, "config.yaml")
    if config is None:
        findings.append(_missing_file(root, "config.yaml", "P02-FILE-CONFIG", "config.yaml exists"))
    else:
        gateway_wildcard_cors = bool(
            re.search(r"origins:\s*\[[^\]]*['\"]?\*['\"]?[^\]]*\]", config)
            or re.search(r"origins:\s*\n\s*-\s*['\"]?\*['\"]?", config)
        )
        findings.append(
            _finding(
                root=root,
                rel_path="config.yaml",
                id="P02-GATEWAY-WILDCARD-CORS",
                title="Gateway config defaults API CORS origins to wildcard",
                observed=gateway_wildcard_cors,
                severity="high",
                detail="P02 production requires exact origin allowlist and one CORS execution layer.",
            )
        )

    main_path, main = _read(root, "app/gateway/main.py")
    if main is None:
        findings.append(_missing_file(root, "app/gateway/main.py", "P02-FILE-GATEWAY", "FastAPI gateway exists"))
    else:
        cors_middleware = "CORSMiddleware" in main and (
            "allow_origins=CFG.get" in main or "allow_origins=_CORS_ORIGINS" in main
        )
        cors_startup_policy = "def validate_cors_startup_policy" in main and "allow_origins=_CORS_ORIGINS" in main
        ready_segment = _route_segment(main, '@app.get("/ready")')
        ready_anonymous = bool(ready_segment) and "_identity(" not in ready_segment and "_admin_denied(" not in ready_segment
        metrics_segment = _route_segment(main, '@app.get("/metrics")')
        metrics_identity_gate = "_identity(" in metrics_segment and "_admin_denied(" in metrics_segment
        im_raw_body = '@app.post("/v1/im/hooks/{channel_id}")' in main and "body = await request.body()" in _route_segment(main, '@app.post("/v1/im/hooks/{channel_id}")')
        automation_raw_body = '@app.post("/v1/hooks/{mapping_id}")' in main and "body = await request.body()" in _route_segment(main, '@app.post("/v1/hooks/{mapping_id}")')
        chat_streaming = '@app.post("/v1/chat")' in main and "StreamingResponse" in _route_segment(main, '@app.post("/v1/chat")')
        findings.extend(
            [
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-GATEWAY-CORS-MIDDLEWARE",
                    title="Gateway CORS middleware is configured from config",
                    observed=cors_middleware,
                    severity="medium",
                    detail="CORS execution layer must be made explicit; this baseline records Gateway-side CORS.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-GATEWAY-CORS-STARTUP-POLICY",
                    title="Gateway validates production/public CORS origins before middleware setup",
                    observed=cors_startup_policy,
                    severity="high",
                    detail="Production/public exposure must fail-fast unless cors.origins is an exact https allowlist.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-READY-ANONYMOUS-DETAIL",
                    title="/ready is anonymous detailed readiness",
                    observed=ready_anonymous,
                    severity="critical",
                    detail="P02 must move detailed readiness to private/service-identity or authorized summary.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-METRICS-IDENTITY-GATE",
                    title="/metrics has identity/admin gate before expensive queries",
                    observed=metrics_identity_gate,
                    severity="medium",
                    detail="Positive baseline control from P01; P02 must still ensure exposure is private/authenticated.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-IM-WEBHOOK-RAW-BODY",
                    title="IM webhook reads raw request body",
                    observed=im_raw_body,
                    severity="medium",
                    detail="P02 proxy must preserve raw body; P06 owns business signature/replay/idempotency.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-AUTOMATION-WEBHOOK-RAW-BODY",
                    title="Automation webhook reads raw request body",
                    observed=automation_raw_body,
                    severity="medium",
                    detail="P02 proxy must preserve raw body; P06 owns business signature/replay/idempotency.",
                ),
                _finding(
                    root=root,
                    rel_path="app/gateway/main.py",
                    id="P02-CHAT-SSE-STREAMING",
                    title="/v1/chat uses StreamingResponse for SSE",
                    observed=chat_streaming,
                    severity="medium",
                    detail="P02 ingress must disable buffering and validate cancel/idle-timeout behavior.",
                ),
            ]
        )

    control_path, control = _read(root, "web/apps/web-antd/src/api/superagent/control.ts")
    if control is None:
        findings.append(_missing_file(root, "web/apps/web-antd/src/api/superagent/control.ts", "P02-FILE-CONTROL-API", "Control API client exists"))
    else:
        public_ready = "publicJson<GatewayReady>('/ready'" in control or 'publicJson<GatewayReady>("/ready"' in control
        authed_ready_summary = (
            "authedJson<GatewayReady>('/admin/readiness-summary'" in control
            or 'authedJson<GatewayReady>("/admin/readiness-summary"' in control
        )
        public_health = "publicJson<GatewayHealth>('/health'" in control or 'publicJson<GatewayHealth>("/health"' in control
        findings.append(
            _finding(
                root=root,
                rel_path="web/apps/web-antd/src/api/superagent/control.ts",
                id="P02-CONTROL-NO-PUBLIC-READY",
                title="Control client no longer anonymously calls /ready",
                observed=not public_ready,
                severity="critical",
                detail="P02 migrates dependency/readiness UI away from public detailed /ready.",
            )
        )
        findings.append(
            _finding(
                root=root,
                rel_path="web/apps/web-antd/src/api/superagent/control.ts",
                id="P02-CONTROL-AUTHED-READY-SUMMARY",
                title="Control client uses authorized readiness summary",
                observed=authed_ready_summary,
                severity="critical",
                detail="Control dependency/readiness UI must use /v1/admin/readiness-summary instead of anonymous /ready.",
            )
        )
        findings.append(
            _finding(
                root=root,
                rel_path="web/apps/web-antd/src/api/superagent/control.ts",
                id="P02-CONTROL-PUBLIC-HEALTH",
                title="Control client anonymously calls /health",
                observed=public_health,
                severity="low",
                detail="Public health is acceptable only as minimal liveness with rate/Host/origin controls.",
            )
        )

    vite_path, vite = _read(root, "web/apps/web-antd/vite.config.ts")
    if vite is None:
        findings.append(_missing_file(root, "web/apps/web-antd/vite.config.ts", "P02-FILE-VITE", "Vite config exists"))
    else:
        dev_ready_proxy = "'/ready'" in vite and "localhost:8000" in vite
        dev_v1_proxy = "'/v1'" in vite and "localhost:8000" in vite
        dev_admin_proxy = "'/admin-api'" in vite and "48081" in vite
        findings.extend(
            [
                _finding(
                    root=root,
                    rel_path="web/apps/web-antd/vite.config.ts",
                    id="P02-VITE-DEV-READY-PROXY",
                    title="Vite dev proxy exposes /ready to local Gateway",
                    observed=dev_ready_proxy,
                    severity="medium",
                    detail="Dev proxy is not a production boundary and must not be used as production evidence.",
                ),
                _finding(
                    root=root,
                    rel_path="web/apps/web-antd/vite.config.ts",
                    id="P02-VITE-DEV-V1-PROXY",
                    title="Vite dev proxy routes /v1 to local Gateway",
                    observed=dev_v1_proxy,
                    severity="low",
                    detail="P02 production same-origin routing must be validated separately from dev proxy.",
                ),
                _finding(
                    root=root,
                    rel_path="web/apps/web-antd/vite.config.ts",
                    id="P02-VITE-DEV-ADMIN-PROXY",
                    title="Vite dev proxy routes /admin-api to local Yudao",
                    observed=dev_admin_proxy,
                    severity="low",
                    detail="P02 production /admin-api and /v1 split must be validated at ingress.",
                ),
            ]
        )

    finding_dicts = [finding.as_dict() for finding in findings]
    baseline_failures = [
        finding
        for finding in finding_dicts
        if finding["expected_for_baseline"] and not finding["observed"]
    ]
    return {
        "schema": SCHEMA,
        "root": str(root),
        "summary": {
            "total_findings": len(finding_dicts),
            "expected_baseline_findings": sum(1 for finding in finding_dicts if finding["expected_for_baseline"]),
            "baseline_failures": len(baseline_failures),
            "baseline_ok": not baseline_failures,
        },
        "findings": finding_dicts,
        "baseline_failures": baseline_failures,
    }


def _emit_report(report: dict[str, object], *, pretty: bool) -> None:
    if pretty:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit CPv2 P02 network-boundary baseline.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    parser.add_argument("--check-baseline", action="store_true", help="Exit non-zero if expected current P02 baseline facts are not observed.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = audit_repo(Path(args.root))
    _emit_report(report, pretty=args.pretty)
    if args.check_baseline and not report["summary"]["baseline_ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
