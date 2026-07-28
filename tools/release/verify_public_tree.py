#!/usr/bin/env python3
"""Fail-closed public-release gate for a Community Source Edition tree.

The checker reports only rule identifiers and paths.  It deliberately never
prints matching line contents, because a failed candidate may contain a secret.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath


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
    "release/COMMUNITY-EXPORT-MANIFEST.json",
    "release/SBOM-PROVENANCE.json",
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
    "app/enterprise_rollout/",
    "app/projects/biao/",
    "evals/rag/",
    "app/gateway/biao_pilot.py",
    "skills/biao-assistant/",
    "skills/biao-brief/",
    "public/static/imgs/projects/biao-logo.webp",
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
    "biao-project-import": re.compile(rb"(?:BiaoProject|app\.projects\.biao)"),
    "biao-skill-package": re.compile(rb"(?:biao-assistant|biao-brief)"),
    "biao-dsn": re.compile(rb"BIAO_PG_DSN|biao\.pg_dsn"),
}

# Read each release file only once, then use this union as a cheap prefilter
# before applying the individual rule names used in the final report.  This
# preserves the fail-closed checks while keeping a large source tree practical
# to review after local dependency directories have been pruned.
TEXT_RULE_PREFILTER = re.compile(
    b"|".join(b"(?:" + pattern.pattern + b")" for pattern in TEXT_RULES.values())
)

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
MAX_SCAN_WORKERS = 8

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
EXPORT_MANIFEST_PATH = "release/COMMUNITY-EXPORT-MANIFEST.json"
SBOM_PROVENANCE_PATH = "release/SBOM-PROVENANCE.json"
SBOM_PROVENANCE_SCHEMA_VERSION = "community-sbom-provenance-v1"

# These paths are created by normal local development commands and are already
# excluded by the community exporter.  Ignoring them here keeps the verifier a
# release-content gate rather than making `uv sync`, pytest or a local runtime
# startup invalidate an otherwise reviewable checkout.
LOCAL_CHECKOUT_ARTIFACT_PARTS = frozenset(
    {
        ".git",
        ".hypothesis",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".turbo",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "node_modules",
        "target",
    }
)
LOCAL_CHECKOUT_ARTIFACT_ROOT_DIRS = frozenset({"data", "logs", "outputs", "tmp"})
LOCAL_CHECKOUT_ARTIFACT_WEB_ARCHIVE_SUFFIXES = frozenset(
    {"dist.zip", "dist.tar", "dist.war"}
)
LOCAL_CHECKOUT_ARTIFACT_YUDAO_FLATTENED_POM = ".flattened-pom.xml"


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_local_checkout_artifact(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    if any(part in LOCAL_CHECKOUT_ARTIFACT_PARTS for part in parts):
        return True
    if not parts:
        return False
    if parts[0] in LOCAL_CHECKOUT_ARTIFACT_ROOT_DIRS:
        return True
    filename = parts[-1]
    if parts[0] == "web" and (
        filename in LOCAL_CHECKOUT_ARTIFACT_WEB_ARCHIVE_SUFFIXES
        or any(
            filename.endswith(f"-{suffix}")
            for suffix in LOCAL_CHECKOUT_ARTIFACT_WEB_ARCHIVE_SUFFIXES
        )
    ):
        return True
    if (
        len(parts) >= 2
        and parts[0:2] == ("yudao", "ruoyi-vue-pro")
        and filename == LOCAL_CHECKOUT_ARTIFACT_YUDAO_FLATTENED_POM
    ):
        return True
    return len(parts) == 1 and parts[0] == ".env"


def _release_files(root: Path):
    """Yield release-content files without descending into local artifacts."""

    for directory, directories, filenames in os.walk(root, topdown=True):
        current = Path(directory)
        relative_directory = _relative(root, current) if current != root else ""
        directories[:] = sorted(
            name
            for name in directories
            if not _is_local_checkout_artifact(
                f"{relative_directory}/{name}" if relative_directory else name
            )
        )
        for filename in sorted(filenames):
            path = current / filename
            relative = _relative(root, path)
            if _is_local_checkout_artifact(relative):
                continue
            yield path, relative


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _read_json_object(path: Path) -> dict:
    try:
        decoded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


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


def _scan_release_file(path: Path, relative: str) -> list[tuple[str, str]]:
    """Return fail-closed findings for one release-content file.

    Candidate trees contain thousands of small Java and frontend source files.
    Reading them in a bounded worker pool avoids serial filesystem latency while
    preserving the exact scan rules and deterministic caller ordering.
    """

    findings: list[tuple[str, str]] = []
    if not path.is_file() or path.is_symlink():
        return findings
    # The public verifier carries its own forbidden-pattern definitions.
    # Scanning those literal detector expressions would be a false positive.
    if relative == "tools/release/verify_public_tree.py":
        return findings
    # The export manifest is release evidence and intentionally records
    # excluded private/community-ineligible paths. It is not executable
    # product content.
    if relative in {EXPORT_MANIFEST_PATH, SBOM_PROVENANCE_PATH}:
        return findings
    lowered = relative.lower()
    if any(part in lowered for part in FORBIDDEN_PATH_PARTS):
        return [("forbidden-private-path", relative)]
    if relative in SBOM_PATHS:
        _validate_sbom(path, relative, findings)
        return findings
    if path.suffix.lower() in SKIP_SUFFIXES:
        return findings
    try:
        if path.stat().st_size > MAX_SCANNED_FILE_BYTES:
            return [("oversized-file-needs-explicit-review", relative)]
        content = path.read_bytes()
    except OSError:
        return [("unreadable-file", relative)]
    if _has_legal_review_marker(relative, content):
        return [("legal-file-contains-review-marker", relative)]
    if TEXT_RULE_PREFILTER.search(content):
        for rule, pattern in TEXT_RULES.items():
            if pattern.search(content):
                findings.append((f"forbidden-content:{rule}", relative))
    return findings


def _validate_sbom_provenance(root: Path, findings: list[tuple[str, str]]) -> None:
    manifest_path = root / EXPORT_MANIFEST_PATH
    provenance_path = root / SBOM_PROVENANCE_PATH
    manifest = _read_json_object(manifest_path)
    provenance = _read_json_object(provenance_path)
    if not manifest:
        findings.append(("invalid-export-manifest", EXPORT_MANIFEST_PATH))
        return
    if not provenance:
        findings.append(("invalid-sbom-provenance", SBOM_PROVENANCE_PATH))
        return
    source_head = manifest.get("source_head")
    manifest_sha256 = _sha256_file(manifest_path)
    if provenance.get("schema_version") != SBOM_PROVENANCE_SCHEMA_VERSION:
        findings.append(("invalid-sbom-provenance-schema", SBOM_PROVENANCE_PATH))
    if not isinstance(source_head, str) or not source_head:
        findings.append(("export-manifest-source-head-missing", EXPORT_MANIFEST_PATH))
    elif provenance.get("source_head") != source_head:
        findings.append(("sbom-provenance-source-head-mismatch", SBOM_PROVENANCE_PATH))
    if provenance.get("export_manifest_sha256") != manifest_sha256:
        findings.append(("sbom-provenance-manifest-hash-mismatch", SBOM_PROVENANCE_PATH))
    items = provenance.get("items")
    if not isinstance(items, dict):
        findings.append(("invalid-sbom-provenance-items", SBOM_PROVENANCE_PATH))
        return
    for relative in sorted(SBOM_PATHS):
        item = items.get(relative)
        if not isinstance(item, dict):
            findings.append(("sbom-provenance-item-missing", relative))
            continue
        if item.get("source_head") != source_head:
            findings.append(("sbom-provenance-item-source-head-mismatch", relative))
        if item.get("export_manifest_sha256") != manifest_sha256:
            findings.append(("sbom-provenance-item-manifest-hash-mismatch", relative))
        sbom_path = root / relative
        if sbom_path.is_file() and item.get("sha256") != _sha256_file(sbom_path):
            findings.append(("sbom-provenance-item-hash-mismatch", relative))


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
        if (
            (root / EXPORT_MANIFEST_PATH).is_file()
            and (root / SBOM_PROVENANCE_PATH).is_file()
        ):
            _validate_sbom_provenance(root, findings)
    if (root / "RELEASE-BLOCKED.md").exists():
        findings.append(("legal-review-not-complete", "RELEASE-BLOCKED.md"))
    release_files = list(_release_files(root))
    worker_count = min(
        MAX_SCAN_WORKERS,
        max(1, os.cpu_count() or 1),
        max(1, len(release_files)),
    )
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        for file_findings in executor.map(
            lambda item: _scan_release_file(*item), release_files
        ):
            findings.extend(file_findings)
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
