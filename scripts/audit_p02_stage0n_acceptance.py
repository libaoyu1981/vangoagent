#!/usr/bin/env python
"""Read-only CPv2 P02 Stage 0N acceptance and Stage B prerequisite audit.

This script does not render, deploy, connect to services, or run network probes.
It verifies that the static Stage 0N evidence exists and that any proposed
Stage B signoff packet contains the minimum owner and environment decisions
required before isolated staging implementation can start.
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


SCHEMA = "cpv2-p02-stage0n-acceptance-audit/v1"
DEFAULT_SIGNOFF_REL = "docs/sprints/sprint-37-cpv2-p02-stage0n-design-signoff-packet.md"

REQUIRED_ARTIFACTS = (
    "docs/sprints/sprint-37-cpv2-p02-stage0n-network-boundary.md",
    "docs/sprints/sprint-37-cpv2-p02-stage0n-design-signoff-packet.md",
    "docs/sprints/sprint-37-cpv2-p02-stage0n-completion-audit.md",
    "docs/security/superagent-control-plane-v2-p02-network-boundary-adr-2026-07-11.md",
    "docs/security/superagent-control-plane-v2-p02-port-path-identity-acl-matrix-2026-07-11.md",
    "docs/runbooks/superagent-control-plane-v2-p02-ingress-acl-runbook-2026-07-11.md",
    "docs/runbooks/superagent-control-plane-v2-p02-stage-b-evidence-ledger-template-2026-07-11.md",
    "deploy/agent/p02-stage0n/README.md",
    "deploy/agent/p02-stage0n/nginx.staging.conf.template",
    "deploy/agent/p02-stage0n/docker-compose.staging.yml.template",
    "deploy/agent/p02-stage0n/env.staging.example",
    "scripts/audit_p02_network_boundary.py",
    "scripts/validate_p02_ingress_templates.py",
    "scripts/render_p02_ingress_template.py",
    "scripts/probe_p02_staging_protocols.py",
    "scripts/audit_p02_stage0n_acceptance.py",
    "tests/test_p02_network_boundary_audit.py",
    "tests/test_p02_ingress_templates.py",
    "tests/test_p02_ingress_render.py",
    "tests/test_p02_staging_protocol_probe.py",
    "tests/test_p02_stage0n_acceptance_audit.py",
)

CONTENT_REQUIREMENTS = {
    "docs/sprints/sprint-37-cpv2-p02-stage0n-completion-audit.md": (
        "## 2. 逐项验收审计",
        "Stage B 当前 blocker",
        "P06 / P08 / P17 网络准入当前结论",
        "Stage B：隔离 staging 实现与业务协议验收",
    ),
    "docs/runbooks/superagent-control-plane-v2-p02-ingress-acl-runbook-2026-07-11.md": (
        "audit_p02_stage0n_acceptance.py --check-stage-b-ready",
        "stage-b-evidence-ledger-template",
        "P06 inbound 业务签名/replay/idempotency 准入结论",
    ),
    "docs/runbooks/superagent-control-plane-v2-p02-stage-b-evidence-ledger-template-2026-07-11.md": (
        "Evidence ID",
        "P02-PROBE-HOST-DENY",
        "P02-PROBE-DUPLICATE-ACAO",
        "service identity",
        "on-call owner / escalation path",
        "inbound provider source CIDR",
        "certificate rotation owner / schedule",
        "webhook raw body",
        "无 Authorization/cookie/token 输出",
        "是否回退到 wildcard API CORS",
        "P06 inbound 业务安全",
        "P08 R4/backup/ops",
        "P17 消费结论",
    ),
    "deploy/agent/p02-stage0n/README.md": (
        "inactive templates",
        "audit_p02_stage0n_acceptance.py --check-stage-b-ready",
        "stage-b-evidence-ledger-template",
    ),
}

SECRET_SCAN_ARTIFACTS = tuple(
    rel
    for rel in REQUIRED_ARTIFACTS
    if rel.startswith("docs/") or rel.startswith("deploy/agent/p02-stage0n/")
)

OWNER_FIELDS = (
    "Architecture Owner",
    "Security Owner",
    "Backend Owner",
    "Frontend Owner",
    "Product Owner",
    "SRE Owner",
    "QA Owner",
)

ENVIRONMENT_FIELDS = (
    "staging host / DNS",
    "TLS SecretRef",
    "service identity",
    "WAF/网关 owner",
    "staging 网络区",
    "允许的 origin",
    "允许的 private probe 来源",
    "允许的 inbound provider 来源",
)

REQUIRED_EXPLICIT_NON_APPROVALS = (
    "production exposure",
    "生产流量切换",
    "新生产端口",
    "真实 webhook/治理动作",
    "生产依赖连接",
)

PLACEHOLDER_WORDS = ("待", "暂不批准", "不批准", "<", ">", "TODO", "TBD", "N/A", "n/a")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]+$")
HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
SECRET_VALUE_RE = re.compile(r"(BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|Authorization:|Bearer\s+[A-Za-z0-9._~+/=-]+)", re.IGNORECASE)
SECRET_SCAN_PATTERNS = (
    ("private_key", re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY", re.IGNORECASE)),
    ("authorization_header_value", re.compile(r"Authorization\s*:\s*(?:Bearer\s+)?[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE)),
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{20,}", re.IGNORECASE)),
    ("cookie_header_value", re.compile(r"Cookie\s*:\s*[^<\s][^;\r\n]{16,}", re.IGNORECASE)),
)


@dataclass(frozen=True)
class ArtifactCheck:
    path: str
    exists: bool

    def as_dict(self) -> dict[str, object]:
        return {"path": self.path, "exists": self.exists}


def _field_value(text: str, label: str) -> str | None:
    pattern = re.compile(
        rf"^[^\S\r\n]*(?:>[^\S\r\n]*)?{re.escape(label)}(?:（[^\r\n]*?）)?[^\S\r\n]*[：:][^\S\r\n]*(.*?)[^\S\r\n]*$",
        re.MULTILINE,
    )
    matches = [match.group(1).strip() for match in pattern.finditer(text)]
    for value in reversed(matches):
        if value:
            return value
    return matches[-1] if matches else None


def _missing_or_placeholder(value: str | None) -> bool:
    if value is None or not value.strip():
        return True
    lowered = value.strip()
    return any(word in lowered for word in PLACEHOLDER_WORDS)


def _split_values(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,\n，、]+", value) if part.strip()]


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
    return _valid_origin_host(parsed.hostname)


def _valid_origin_host(hostname: str | None) -> bool:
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


def _valid_bounded_cidr(value: str) -> bool:
    try:
        network = ipaddress.ip_network(value, strict=True)
    except ValueError:
        return False
    return network.prefixlen > 0


def _service_identity_ok(value: str | None) -> bool:
    if _missing_or_placeholder(value):
        return False
    normalized = re.sub(r"\s+", " ", value or "").strip().lower()
    return normalized in {"mtls", "m/tls", "workload identity", "workload-identity"}


def _conclusion_approves_stage_b(text: str) -> bool:
    approved = "P02 子交付 A 结论：批准进入隔离 staging 实现与业务协议验收" in text
    unresolved_choice = "批准进入隔离 staging 实现与业务协议验收 / 不批准" in text
    return approved and not unresolved_choice


def _audit_signoff(text: str) -> tuple[bool, list[dict[str, str]]]:
    blockers: list[dict[str, str]] = []
    if "状态：待签署" in text or "待签署" in (_field_value(text, "状态") or ""):
        blockers.append({"id": "P02-SIGNOFF-STATUS-PENDING", "detail": "signoff packet is still marked 待签署"})
    if not _conclusion_approves_stage_b(text):
        blockers.append(
            {
                "id": "P02-SIGNOFF-CONCLUSION-MISSING",
                "detail": "signoff conclusion must explicitly approve entering isolated staging Stage B",
            }
        )
    for label in OWNER_FIELDS:
        value = _field_value(text, label)
        if _missing_or_placeholder(value):
            blockers.append({"id": f"P02-SIGNOFF-MISSING-{label.upper().replace(' ', '-')}", "detail": f"{label} is missing"})
    for label in ENVIRONMENT_FIELDS:
        value = _field_value(text, label)
        if _missing_or_placeholder(value):
            blockers.append({"id": f"P02-SIGNOFF-MISSING-{label}", "detail": f"{label} is missing or unresolved"})

    host = _field_value(text, "staging host / DNS")
    if host and not _missing_or_placeholder(host) and not HOST_RE.fullmatch(host):
        blockers.append({"id": "P02-SIGNOFF-STAGING-HOST-INVALID", "detail": "staging host must be a host name without scheme/path"})

    identity = _field_value(text, "service identity")
    if not _service_identity_ok(identity):
        blockers.append({"id": "P02-SIGNOFF-SERVICE-IDENTITY-UNAPPROVED", "detail": "service identity must be mTLS or workload identity"})

    tls_ref = _field_value(text, "TLS SecretRef")
    if tls_ref and not _missing_or_placeholder(tls_ref):
        if "secretref" not in tls_ref.lower():
            blockers.append({"id": "P02-SIGNOFF-TLS-NOT-SECRETREF", "detail": "TLS certificate/key must be referenced by SecretRef"})
        if SECRET_VALUE_RE.search(tls_ref):
            blockers.append({"id": "P02-SIGNOFF-TLS-LITERAL-SECRET", "detail": "TLS SecretRef field appears to contain a literal secret"})

    origins = _field_value(text, "允许的 origin")
    if origins and not _missing_or_placeholder(origins):
        invalid = [origin for origin in _split_values(origins) if not _exact_https_origin(origin)]
        if invalid:
            blockers.append({"id": "P02-SIGNOFF-ORIGIN-NOT-EXACT-HTTPS", "detail": ", ".join(invalid)})

    probe_sources = _field_value(text, "允许的 private probe 来源")
    if probe_sources and not _missing_or_placeholder(probe_sources):
        invalid = [source for source in _split_values(probe_sources) if not _valid_bounded_cidr(source)]
        if invalid:
            blockers.append({"id": "P02-SIGNOFF-PRIVATE-PROBE-CIDR-INVALID", "detail": ", ".join(invalid)})

    inbound_sources = _field_value(text, "允许的 inbound provider 来源")
    if inbound_sources and not _missing_or_placeholder(inbound_sources):
        invalid = [source for source in _split_values(inbound_sources) if not _valid_bounded_cidr(source)]
        if invalid:
            blockers.append({"id": "P02-SIGNOFF-INBOUND-PROVIDER-CIDR-INVALID", "detail": ", ".join(invalid)})

    for item in REQUIRED_EXPLICIT_NON_APPROVALS:
        if item not in text:
            blockers.append({"id": "P02-SIGNOFF-MISSING-NON-APPROVAL", "detail": item})

    return not blockers, blockers


def _audit_static_content(root: Path) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    for rel_path, required_phrases in CONTENT_REQUIREMENTS.items():
        path = root / rel_path
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for phrase in required_phrases:
            if phrase not in text:
                failures.append(
                    {
                        "id": "P02-STATIC-CONTENT-MISSING",
                        "file": rel_path,
                        "detail": phrase,
                    }
                )
    return failures


def _audit_static_secrets(root: Path) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    for rel_path in SECRET_SCAN_ARTIFACTS:
        path = root / rel_path
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            for kind, pattern in SECRET_SCAN_PATTERNS:
                if pattern.search(line):
                    failures.append(
                        {
                            "id": "P02-STATIC-SECRET-LITERAL",
                            "file": rel_path,
                            "line": str(line_no),
                            "detail": kind,
                        }
                    )
                    break
    return failures


def audit_repo(root: Path, *, signoff_file: str = DEFAULT_SIGNOFF_REL) -> dict[str, object]:
    root = root.resolve()
    artifact_checks = [ArtifactCheck(rel, (root / rel).exists()) for rel in REQUIRED_ARTIFACTS]
    missing_artifacts = [check.path for check in artifact_checks if not check.exists]
    content_failures = _audit_static_content(root)
    secret_failures = _audit_static_secrets(root)
    signoff_path = (root / signoff_file).resolve() if not Path(signoff_file).is_absolute() else Path(signoff_file).resolve()
    if signoff_path.exists():
        signoff_text = signoff_path.read_text(encoding="utf-8")
        signoff_ready, signoff_blockers = _audit_signoff(signoff_text)
    else:
        signoff_ready = False
        signoff_blockers = [{"id": "P02-SIGNOFF-FILE-MISSING", "detail": str(signoff_path)}]
    static_artifacts_ok = not missing_artifacts and not content_failures and not secret_failures
    stage_b_ready = static_artifacts_ok and signoff_ready
    return {
        "schema": SCHEMA,
        "root": str(root),
        "signoff_file": str(signoff_path),
        "summary": {
            "static_artifacts_ok": static_artifacts_ok,
            "missing_artifact_count": len(missing_artifacts),
            "content_failure_count": len(content_failures),
            "secret_failure_count": len(secret_failures),
            "signoff_ready": signoff_ready,
            "stage_b_ready": stage_b_ready,
            "blocker_count": len(missing_artifacts) + len(content_failures) + len(secret_failures) + len(signoff_blockers),
        },
        "artifacts": [check.as_dict() for check in artifact_checks],
        "missing_artifacts": missing_artifacts,
        "content_failures": content_failures,
        "secret_failures": secret_failures,
        "signoff_blockers": signoff_blockers,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit CPv2 P02 Stage 0N static acceptance and Stage B prerequisites.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    parser.add_argument("--signoff-file", default=DEFAULT_SIGNOFF_REL, help="Signoff packet path, relative to root unless absolute.")
    parser.add_argument("--check-static", action="store_true", help="Exit non-zero when required static Stage 0N artifacts are missing.")
    parser.add_argument("--check-stage-b-ready", action="store_true", help="Exit non-zero unless Stage B prerequisites are fully signed.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON report.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = audit_repo(Path(args.root), signoff_file=args.signoff_file)
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    summary = report["summary"]
    assert isinstance(summary, dict)
    if args.check_static and not summary["static_artifacts_ok"]:
        return 1
    if args.check_stage_b_ready and not summary["stage_b_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
