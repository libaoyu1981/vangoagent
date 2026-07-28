#!/usr/bin/env python3
"""Write SBOM provenance for a Community Source Edition candidate."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

try:
    # The internal source tree exposes this module as a package.  The public
    # candidate exports this tool next to its verifier, where it is run as a
    # standalone script instead.
    from tools.community_release import verify_public_tree
except ModuleNotFoundError:
    import verify_public_tree  # type: ignore[no-redef]


SCHEMA_VERSION = verify_public_tree.SBOM_PROVENANCE_SCHEMA_VERSION
EXPORT_MANIFEST_PATH = verify_public_tree.EXPORT_MANIFEST_PATH
SBOM_PROVENANCE_PATH = verify_public_tree.SBOM_PROVENANCE_PATH
SBOM_PATHS = tuple(sorted(verify_public_tree.SBOM_PATHS))


class SbomProvenanceError(RuntimeError):
    """Raised when provenance cannot be written from trustworthy inputs."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _utc_now_text() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        decoded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SbomProvenanceError(f"invalid JSON file: {path}") from exc
    if not isinstance(decoded, dict):
        raise SbomProvenanceError(f"JSON root must be an object: {path}")
    return decoded


def _validate_sbom(path: Path, relative: str) -> None:
    findings: list[tuple[str, str]] = []
    verify_public_tree._validate_sbom(path, relative, findings)
    if findings:
        rules = ",".join(rule for rule, _path in findings)
        raise SbomProvenanceError(f"invalid SBOM {relative}: {rules}")


def build_sbom_provenance(
    candidate: str | Path,
    *,
    generator: str,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    candidate_path = Path(candidate).resolve()
    if not candidate_path.is_dir():
        raise SbomProvenanceError(f"candidate directory does not exist: {candidate}")
    manifest_path = candidate_path / EXPORT_MANIFEST_PATH
    if not manifest_path.is_file():
        raise SbomProvenanceError(f"missing export manifest: {EXPORT_MANIFEST_PATH}")
    manifest = _read_json_object(manifest_path)
    source_head = str(manifest.get("source_head") or "")
    if not source_head:
        raise SbomProvenanceError("export manifest source_head is missing")
    generated_at = generated_at_utc or _utc_now_text()
    manifest_sha256 = _sha256_file(manifest_path)
    items: dict[str, Any] = {}
    for relative in SBOM_PATHS:
        sbom_path = candidate_path / relative
        if not sbom_path.is_file():
            raise SbomProvenanceError(f"missing SBOM: {relative}")
        _validate_sbom(sbom_path, relative)
        items[relative] = {
            "source_head": source_head,
            "export_manifest_sha256": manifest_sha256,
            "sha256": _sha256_file(sbom_path),
            "bytes": sbom_path.stat().st_size,
            "generator": generator,
            "generated_at_utc": generated_at,
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "source_head": source_head,
        "source_origin": str(manifest.get("source_origin") or ""),
        "export_manifest_path": EXPORT_MANIFEST_PATH,
        "export_manifest_sha256": manifest_sha256,
        "generator": generator,
        "generated_at_utc": generated_at,
        "items": items,
    }


def write_sbom_provenance(
    candidate: str | Path,
    *,
    generator: str,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    candidate_path = Path(candidate).resolve()
    provenance = build_sbom_provenance(
        candidate_path,
        generator=generator,
        generated_at_utc=generated_at_utc,
    )
    _write_json(candidate_path / SBOM_PROVENANCE_PATH, provenance)
    return provenance


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--generator", default="manual-sbom-review")
    parser.add_argument("--generated-at-utc")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        provenance = write_sbom_provenance(
            args.candidate,
            generator=args.generator,
            generated_at_utc=args.generated_at_utc,
        )
    except SbomProvenanceError as exc:
        print(_canonical_json({"status": "failed", "error": str(exc)}))
        return 2
    print(
        _canonical_json(
            {
                "status": "passed",
                "path": str(args.candidate / SBOM_PROVENANCE_PATH),
                "source_head": provenance["source_head"],
                "item_count": len(provenance["items"]),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
