#!/usr/bin/env python3
"""Fail-closed public-release gate for a Community Source Edition tree.

The checker reports only rule identifiers and paths.  It deliberately never
prints matching line contents, because a failed candidate may contain a secret.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


REQUIRED_LEGAL_FILES = (
    "LICENSE",
    "NOTICE",
    "COMMERCIAL-USE.md",
    "TRADEMARKS.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
)

REQUIRED_RELEASE_METADATA = (
    "THIRD-PARTY-NOTICES/README.md",
    "sbom/python.cdx.json",
    "sbom/node.cdx.json",
    "sbom/jvm.cdx.json",
)

# Legal input copied to the root of a public candidate must be a final release
# document, not an internal review draft.  Report only the affected file name;
# never echo legal content from a candidate tree.
LEGAL_REVIEW_MARKERS = (
    b"DRAFT",
    b"NOT APPROVED",
    b"NOT EFFECTIVE",
    "法务待审".encode("utf-8"),
    "法务确认".encode("utf-8"),
    "待确认".encode("utf-8"),
    "待审".encode("utf-8"),
    "待补充".encode("utf-8"),
    b"security-contact@",
)

FORBIDDEN_PATH_PARTS = (
    "app/licensing/",
    "tools/license_authority/",
    "yudao-module-vango-license/",
    "compose.customer-production",
    "compose.internal-license",
    "license-preflight",
    "current.lic",
    "commercialcase/",
    "trialapplication/",
)

TEXT_RULES = {
    "private-key": re.compile(rb"-----BEGIN(?: [A-Z0-9]+)* PRIVATE KEY-----"),
    "github-token": re.compile(rb"gh[pousr]_[A-Za-z0-9_]{20,}"),
    "aws-access-key": re.compile(rb"AKIA[0-9A-Z]{16}"),
    "enterprise-request-code": re.compile(rb"VANGO-REQ-V1\\."),
    "enterprise-license-protocol": re.compile(rb"VANGO-LICENSE-V1\\x00"),
}

SKIP_SUFFIXES = {
    ".7z",
    ".gif",
    ".gz",
    ".ico",
    ".jar",
    ".jpeg",
    ".jpg",
    ".pdf",
    ".png",
    ".tar",
    ".tgz",
    ".webp",
    ".woff",
    ".woff2",
    ".zip",
}

# Large blobs are not silently trusted. They require an explicit release review
# instead of forcing the general text detector to read multi-gigabyte dumps.
MAX_SCANNED_FILE_BYTES = 4 * 1024 * 1024

# A CycloneDX Node.js inventory can legitimately be much larger than ordinary
# source files.  Only the three exact SBOM paths below receive this exception;
# they are bounded and parsed as JSON instead of being silently skipped.
SBOM_PATHS = frozenset(
    {
        "sbom/python.cdx.json",
        "sbom/node.cdx.json",
        "sbom/jvm.cdx.json",
    }
)
MAX_SBOM_BYTES = 32 * 1024 * 1024


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _has_legal_review_marker(relative: str, content: bytes) -> bool:
    return relative in REQUIRED_LEGAL_FILES and any(
        marker in content for marker in LEGAL_REVIEW_MARKERS
    )


def _validate_sbom(path: Path, relative: str, findings: list[tuple[str, str]]) -> None:
    """Validate the narrow large-file exception used for required SBOMs."""
    try:
        content = path.read_bytes()
    except OSError:
        findings.append(("unreadable-file", relative))
        return
    if len(content) > MAX_SBOM_BYTES:
        findings.append(("sbom-exceeds-size-limit", relative))
        return
    try:
        document = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        findings.append(("invalid-cyclonedx-sbom", relative))
        return
    if not isinstance(document, dict) or document.get("bomFormat") != "CycloneDX":
        findings.append(("invalid-cyclonedx-sbom", relative))
        return
    if not isinstance(document.get("specVersion"), str):
        findings.append(("invalid-cyclonedx-sbom", relative))


def verify(
    root: Path, *, require_release_metadata: bool = False
) -> list[tuple[str, str]]:
    root = root.resolve()
    findings: list[tuple[str, str]] = []
    for required in REQUIRED_LEGAL_FILES:
        if not (root / required).is_file():
            findings.append(("missing-required-legal-file", required))
    if require_release_metadata:
        for required in REQUIRED_RELEASE_METADATA:
            if not (root / required).is_file():
                findings.append(("missing-release-metadata", required))
    if (root / "RELEASE-BLOCKED.md").exists():
        findings.append(("legal-review-not-complete", "RELEASE-BLOCKED.md"))
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = _relative(root, path)
        # A local checkout's Git object database is not release content. It is
        # present in CI after checkout and can contain large binary pack files.
        if relative == ".git" or relative.startswith(".git/"):
            continue
        # The public verifier carries its own forbidden-pattern definitions.
        # Scanning those literal detector expressions would be a false positive.
        if relative == "tools/release/verify_public_tree.py":
            continue
        lowered = relative.lower()
        if any(part in lowered for part in FORBIDDEN_PATH_PARTS):
            findings.append(("forbidden-private-path", relative))
            continue
        if relative in SBOM_PATHS:
            _validate_sbom(path, relative, findings)
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        if path.stat().st_size > MAX_SCANNED_FILE_BYTES:
            findings.append(("oversized-file-needs-explicit-review", relative))
            continue
        try:
            content = path.read_bytes()
        except OSError:
            findings.append(("unreadable-file", relative))
            continue
        if _has_legal_review_marker(relative, content):
            findings.append(("legal-file-contains-review-marker", relative))
            continue
        for rule, pattern in TEXT_RULES.items():
            if pattern.search(content):
                findings.append((f"forbidden-content:{rule}", relative))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path("."))
    parser.add_argument(
        "--require-release-metadata",
        action="store_true",
        help="require SBOMs and third-party notice directory for tag/release approval",
    )
    args = parser.parse_args(argv)
    findings = verify(args.root, require_release_metadata=args.require_release_metadata)
    if findings:
        print(f"community public-tree gate failed ({len(findings)} finding(s)):")
        for rule, path in findings:
            print(f"- {rule}: {path}")
        return 2
    print("community public-tree gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
