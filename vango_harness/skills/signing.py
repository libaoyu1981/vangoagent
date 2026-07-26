from __future__ import annotations

import base64
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SIGNATURE_MEMBERS = {
    ".skill/signature.json",
    "signature.json",
    "SIGNATURE.json",
    ".vango/signature.json",
}


def archive_file_hashes(archive_path: str | Path, *, include_signature: bool = False) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with zipfile.ZipFile(archive_path) as z:
        for info in sorted(z.infolist(), key=lambda item: item.filename):
            name = info.filename.replace("\\", "/")
            if info.is_dir():
                continue
            if not include_signature and name in SIGNATURE_MEMBERS:
                continue
            content = z.read(info)
            rows.append({
                "path": name,
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": info.file_size,
            })
    return rows


def archive_content_digest(archive_path: str | Path) -> str:
    h = hashlib.sha256()
    for row in archive_file_hashes(archive_path, include_signature=False):
        h.update(row["path"].encode("utf-8"))
        h.update(b"\0")
        h.update(str(row["size"]).encode("ascii"))
        h.update(b"\0")
        h.update(row["sha256"].encode("ascii"))
        h.update(b"\0")
    return h.hexdigest()


def read_signature_manifest(archive_path: str | Path) -> dict[str, Any] | None:
    with zipfile.ZipFile(archive_path) as z:
        for name in SIGNATURE_MEMBERS:
            if name in z.namelist():
                return json.loads(z.read(name).decode("utf-8"))
    return None


def verify_archive_signature(
    archive_path: str | Path,
    *,
    trusted_public_keys: dict[str, str] | None = None,
    require_signature: bool = False,
) -> dict[str, Any]:
    digest = archive_content_digest(archive_path)
    manifest = read_signature_manifest(archive_path)
    if not manifest:
        return {
            "status": "unsigned",
            "verified": False,
            "required": require_signature,
            "archive_content_sha256": digest,
            "signature_included": False,
            "secret_included": False,
        }

    algorithm = str(manifest.get("algorithm") or "").lower()
    key_id = str(manifest.get("key_id") or "").strip()
    signed_sha256 = str(manifest.get("signed_sha256") or "").strip()
    signature = str(manifest.get("signature") or "").strip()
    public_key = str(manifest.get("public_key") or "").strip()
    if trusted_public_keys and key_id in trusted_public_keys:
        public_key = trusted_public_keys[key_id]

    result = {
        "status": "invalid",
        "verified": False,
        "required": require_signature,
        "algorithm": algorithm,
        "key_id": key_id,
        "signer": str(manifest.get("signer") or "")[:120],
        "archive_content_sha256": digest,
        "signed_sha256": signed_sha256,
        "signature_included": True,
        "secret_included": False,
    }
    if algorithm not in {"ed25519", "ed25519-sha256"}:
        result["reason"] = "unsupported_signature_algorithm"
        return result
    if signed_sha256 != digest:
        result["reason"] = "signed_sha256_mismatch"
        return result
    if not signature or not public_key:
        result["reason"] = "missing_signature_or_public_key"
        return result
    try:
        public_bytes = _decode_key(public_key)
        signature_bytes = _decode_key(signature)
        Ed25519PublicKey.from_public_bytes(public_bytes).verify(signature_bytes, _signed_message(digest))
    except (ValueError, InvalidSignature) as exc:
        result["reason"] = type(exc).__name__
        return result
    result["status"] = "verified"
    result["verified"] = True
    result["reason"] = ""
    return result


def _signed_message(digest: str) -> bytes:
    return f"vango.skill.archive-sha256.v1:{digest}".encode("ascii")


def _decode_key(value: str) -> bytes:
    cleaned = value.strip()
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception:
        return bytes.fromhex(cleaned)
