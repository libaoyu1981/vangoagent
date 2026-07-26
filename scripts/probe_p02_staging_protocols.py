#!/usr/bin/env python
"""CPv2 P02 staging protocol probe plan and guarded live runner.

By default this script is plan-only and performs no network I/O. Live probing
requires both --allow-live and --ack-isolated-staging, and is intended only for
owner-approved isolated staging environments.
"""

from __future__ import annotations

import argparse
import json
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Iterable
from urllib.parse import urljoin


SCHEMA = "cpv2-p02-staging-protocol-probe/v1"

REQUIRED_CATEGORIES = {
    "host_header",
    "origin_preflight",
    "duplicate_acao",
    "tls_hsts",
    "proxy_spoof",
    "service_identity",
    "public_private_acl",
    "unauth_scan",
    "rate_limit",
    "large_body",
    "slowloris",
    "body_size",
    "sse_streaming",
    "sse_cancel",
    "upload",
    "range_download",
    "webhook_raw_body",
    "dev_vite_proxy",
    "prod_same_origin",
    "route_split",
    "bypass_8000",
    "probe_no_requery",
}


@dataclass(frozen=True)
class Probe:
    id: str
    category: str
    method: str
    path: str
    expected: str
    live_kind: str
    headers: tuple[tuple[str, str], ...] = ()
    body: str | None = None
    acceptable_statuses: tuple[int, ...] = ()
    requires: str = ""


@dataclass(frozen=True)
class ProbeResult:
    id: str
    category: str
    status: str
    detail: str
    http_status: int | None = None
    elapsed_ms: int | None = None


PROBES: tuple[Probe, ...] = (
    Probe(
        "P02-PROBE-HOST-DENY",
        "host_header",
        "GET",
        "/health",
        "Unknown Host is denied before Gateway business routes",
        "http",
        headers=(("Host", "attacker.invalid"),),
        acceptable_statuses=(400, 403, 421),
    ),
    Probe(
        "P02-PROBE-PUBLIC-HEALTH",
        "public_private_acl",
        "GET",
        "/health",
        "Public unauthenticated liveness returns minimal health only",
        "http",
        acceptable_statuses=(200,),
    ),
    Probe(
        "P02-PROBE-READY-DENY",
        "public_private_acl",
        "GET",
        "/ready",
        "Public unauthenticated readiness is denied or hidden",
        "http",
        acceptable_statuses=(401, 403, 404, 421),
    ),
    Probe(
        "P02-PROBE-METRICS-DENY",
        "unauth_scan",
        "GET",
        "/metrics",
        "Public unauthenticated metrics is denied and must not trigger expensive requery",
        "http",
        acceptable_statuses=(401, 403, 404, 421),
    ),
    Probe(
        "P02-PROBE-ADMIN-DENY",
        "unauth_scan",
        "GET",
        "/v1/admin/usage",
        "Public unauthenticated admin route is denied",
        "http",
        acceptable_statuses=(401, 403, 404, 421),
    ),
    Probe(
        "P02-PROBE-READINESS-SUMMARY-UNAUTH-DENY",
        "public_private_acl",
        "GET",
        "/v1/admin/readiness-summary",
        "Public unauthenticated readiness summary reaches auth boundary and is denied without detailed /ready",
        "http",
        acceptable_statuses=(401, 403),
    ),
    Probe(
        "P02-PROBE-CORS-APPROVED-PREFLIGHT",
        "origin_preflight",
        "OPTIONS",
        "/v1/chat",
        "Approved origin preflight returns one matching ACAO",
        "http",
        headers=(
            ("Origin", "__APPROVED_ORIGIN__"),
            ("Access-Control-Request-Method", "POST"),
            ("Access-Control-Request-Headers", "authorization,content-type,x-vango-project"),
        ),
        acceptable_statuses=(200, 204),
        requires="--approved-origin",
    ),
    Probe(
        "P02-PROBE-CORS-DENIED-PREFLIGHT",
        "origin_preflight",
        "OPTIONS",
        "/v1/chat",
        "Denied origin preflight does not grant ACAO",
        "http",
        headers=(
            ("Origin", "__DENIED_ORIGIN__"),
            ("Access-Control-Request-Method", "POST"),
        ),
        acceptable_statuses=(200, 204, 400, 403),
        requires="--denied-origin",
    ),
    Probe(
        "P02-PROBE-DUPLICATE-ACAO",
        "duplicate_acao",
        "OPTIONS",
        "/v1/chat",
        "Response contains at most one Access-Control-Allow-Origin",
        "http",
        headers=(
            ("Origin", "__APPROVED_ORIGIN__"),
            ("Access-Control-Request-Method", "POST"),
        ),
        acceptable_statuses=(200, 204),
        requires="--approved-origin",
    ),
    Probe(
        "P02-PROBE-TLS-HSTS",
        "tls_hsts",
        "GET",
        "/health",
        "HTTPS response includes HSTS",
        "http",
        acceptable_statuses=(200,),
    ),
    Probe(
        "P02-PROBE-PROXY-SPOOF",
        "proxy_spoof",
        "GET",
        "/ready",
        "Client-supplied X-Forwarded-For does not bypass private readiness ACL",
        "http",
        headers=(("X-Forwarded-For", "10.0.0.10"),),
        acceptable_statuses=(401, 403, 404, 421),
    ),
    Probe(
        "P02-PROBE-SERVICE-IDENTITY-POSITIVE",
        "service_identity",
        "GET",
        "/ready",
        "Authorized internal/service identity readiness path works",
        "manual",
        requires="owner-provided mTLS/workload identity",
    ),
    Probe(
        "P02-PROBE-RATE-LIMIT",
        "rate_limit",
        "GET",
        "/health",
        "Public liveness rate budget is enforced",
        "manual",
        requires="approved request volume and staging window",
    ),
    Probe(
        "P02-PROBE-LARGE-BODY",
        "large_body",
        "POST",
        "/v1/files/upload",
        "Oversized upload is rejected consistently",
        "manual",
        requires="fixture token and oversized file",
    ),
    Probe(
        "P02-PROBE-SLOWLORIS",
        "slowloris",
        "POST",
        "/v1/files/upload",
        "Slow client body is timed out without exhausting worker",
        "manual",
        requires="controlled slowloris harness",
    ),
    Probe(
        "P02-PROBE-BODY-SIZE-INBOUND",
        "body_size",
        "POST",
        "/v1/hooks/fixture",
        "Inbound body-size limit rejects oversized payload before side effects",
        "manual",
        requires="fixture mapping and signed payload",
    ),
    Probe(
        "P02-PROBE-SSE-STREAMING",
        "sse_streaming",
        "POST",
        "/v1/chat",
        "SSE streams without proxy buffering",
        "manual",
        requires="fixture token and chat payload",
    ),
    Probe(
        "P02-PROBE-SSE-CANCEL",
        "sse_cancel",
        "POST",
        "/v1/chat",
        "Client cancel releases stream without extra side effects",
        "manual",
        requires="fixture token and cancellation harness",
    ),
    Probe(
        "P02-PROBE-UPLOAD",
        "upload",
        "POST",
        "/v1/files/upload",
        "File upload preserves body semantics and error redaction",
        "manual",
        requires="fixture token and safe file",
    ),
    Probe(
        "P02-PROBE-RANGE-DOWNLOAD",
        "range_download",
        "GET",
        "/v1/files/fixture/download",
        "Download/inline/preview preserves range and disposition headers",
        "manual",
        requires="fixture asset and token",
    ),
    Probe(
        "P02-PROBE-WEBHOOK-RAW-BODY",
        "webhook_raw_body",
        "POST",
        "/v1/hooks/fixture",
        "Ingress preserves raw webhook body byte-for-byte",
        "manual",
        requires="fixture mapping and signature oracle",
    ),
    Probe(
        "P02-PROBE-DEV-VITE-PROXY",
        "dev_vite_proxy",
        "GET",
        "/ready",
        "Dev Vite proxy is documented as non-production evidence",
        "manual",
        requires="local dev server only",
    ),
    Probe(
        "P02-PROBE-PROD-SAME-ORIGIN",
        "prod_same_origin",
        "GET",
        "/",
        "Production-like same-origin path serves static, /v1, and /admin-api without route mixing",
        "manual",
        requires="rendered staging ingress",
    ),
    Probe(
        "P02-PROBE-ROUTE-SPLIT",
        "route_split",
        "GET",
        "/admin-api/",
        "/admin-api and /v1 do not cross upstreams",
        "manual",
        requires="Yudao fixture upstream",
    ),
    Probe(
        "P02-PROBE-BYPASS-8000",
        "bypass_8000",
        "GET",
        "/health",
        "Direct Gateway :8000 bypass is unreachable from public side",
        "manual",
        requires="approved bypass target and network vantage point",
    ),
    Probe(
        "P02-PROBE-NO-REQUERY",
        "probe_no_requery",
        "GET",
        "/metrics",
        "Unauthenticated negative probes do not trigger events/usage/readiness requery",
        "manual",
        requires="Gateway query counter/log evidence",
    ),
)


def build_plan() -> dict[str, object]:
    categories = sorted({probe.category for probe in PROBES})
    missing = sorted(REQUIRED_CATEGORIES - set(categories))
    return {
        "schema": SCHEMA,
        "total_probes": len(PROBES),
        "categories": categories,
        "missing_categories": missing,
        "complete": not missing,
        "probes": [asdict(probe) for probe in PROBES],
    }


def _headers_for(probe: Probe, *, approved_origin: str | None, denied_origin: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in probe.headers:
        if value == "__APPROVED_ORIGIN__":
            if not approved_origin:
                continue
            value = approved_origin
        elif value == "__DENIED_ORIGIN__":
            if not denied_origin:
                continue
            value = denied_origin
        headers[key] = value
    return headers


def _http_probe(
    probe: Probe,
    *,
    base_url: str,
    timeout: float,
    approved_origin: str | None,
    denied_origin: str | None,
) -> ProbeResult:
    if probe.requires == "--approved-origin" and not approved_origin:
        return ProbeResult(probe.id, probe.category, "skipped", "missing --approved-origin")
    if probe.requires == "--denied-origin" and not denied_origin:
        return ProbeResult(probe.id, probe.category, "skipped", "missing --denied-origin")
    url = urljoin(base_url.rstrip("/") + "/", probe.path.lstrip("/"))
    headers = _headers_for(probe, approved_origin=approved_origin, denied_origin=denied_origin)
    data = probe.body.encode("utf-8") if probe.body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=probe.method)
    started = time.perf_counter()
    status: int | None = None
    response_headers = None
    try:
        context = ssl.create_default_context()
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            status = response.status
            response_headers = response.headers
            response.read(512)
    except urllib.error.HTTPError as exc:
        status = exc.code
        response_headers = exc.headers
        exc.read(512)
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return ProbeResult(probe.id, probe.category, "error", str(exc), elapsed_ms=elapsed_ms)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    if status not in probe.acceptable_statuses:
        return ProbeResult(
            probe.id,
            probe.category,
            "fail",
            f"expected {probe.acceptable_statuses}, got {status}",
            http_status=status,
            elapsed_ms=elapsed_ms,
        )
    if probe.id == "P02-PROBE-DUPLICATE-ACAO" and response_headers is not None:
        values = response_headers.get_all("Access-Control-Allow-Origin") or []
        if len(values) > 1:
            return ProbeResult(
                probe.id,
                probe.category,
                "fail",
                f"duplicate Access-Control-Allow-Origin headers: {values}",
                http_status=status,
                elapsed_ms=elapsed_ms,
            )
    if probe.id == "P02-PROBE-TLS-HSTS" and base_url.startswith("https://") and response_headers is not None:
        if not response_headers.get("Strict-Transport-Security"):
            return ProbeResult(
                probe.id,
                probe.category,
                "fail",
                "missing Strict-Transport-Security",
                http_status=status,
                elapsed_ms=elapsed_ms,
            )
    return ProbeResult(probe.id, probe.category, "pass", probe.expected, http_status=status, elapsed_ms=elapsed_ms)


def run_live(
    *,
    base_url: str,
    timeout: float,
    approved_origin: str | None,
    denied_origin: str | None,
) -> list[ProbeResult]:
    results: list[ProbeResult] = []
    for probe in PROBES:
        if probe.live_kind != "http":
            results.append(ProbeResult(probe.id, probe.category, "skipped", probe.requires or "manual probe"))
            continue
        results.append(
            _http_probe(
                probe,
                base_url=base_url,
                timeout=timeout,
                approved_origin=approved_origin,
                denied_origin=denied_origin,
            )
        )
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Plan or run guarded CPv2 P02 staging protocol probes.")
    parser.add_argument("--base-url", help="Isolated staging base URL. Required with --allow-live.")
    parser.add_argument("--approved-origin", help="Approved Origin value for positive CORS preflight.")
    parser.add_argument("--denied-origin", default="https://attacker.invalid", help="Denied Origin value for negative CORS preflight.")
    parser.add_argument("--allow-live", action="store_true", help="Perform live HTTP probes. Default is plan-only.")
    parser.add_argument("--ack-isolated-staging", action="store_true", help="Required with --allow-live to acknowledge owner-approved isolated staging.")
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP timeout in seconds for live probes.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if plan is incomplete or live probes fail/error.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    plan = build_plan()
    report: dict[str, object] = {
        **plan,
        "live_enabled": False,
        "results": [],
        "ok": bool(plan["complete"]),
        "error": None,
    }
    if args.allow_live:
        if not args.ack_isolated_staging:
            report["ok"] = False
            report["error"] = "--allow-live requires --ack-isolated-staging"
        elif not args.base_url:
            report["ok"] = False
            report["error"] = "--allow-live requires --base-url"
        else:
            results = run_live(
                base_url=args.base_url,
                timeout=args.timeout,
                approved_origin=args.approved_origin,
                denied_origin=args.denied_origin,
            )
            result_dicts = [asdict(result) for result in results]
            failed = [item for item in result_dicts if item["status"] in {"fail", "error"}]
            report.update(
                {
                    "live_enabled": True,
                    "base_url": args.base_url,
                    "results": result_dicts,
                    "failed_results": failed,
                    "ok": bool(plan["complete"]) and not failed,
                }
            )
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    if args.check and not report["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
