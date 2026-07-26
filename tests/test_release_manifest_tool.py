from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from tools.release.release_manifest import main


def _create_release_inputs(tmp_path: Path) -> tuple[Path, Path]:
    artifact = tmp_path / "artifact.txt"
    keyring = tmp_path / "keyring.json"
    artifact.write_text("immutable artifact\n", encoding="utf-8")
    keyring.write_text('{"production_ready":false}\n', encoding="utf-8")
    return artifact, keyring


def test_manifest_build_verify_and_detached_signature_round_trip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    artifact, keyring = _create_release_inputs(tmp_path)
    manifest = tmp_path / "release-manifest.json"
    signature = tmp_path / "release-manifest.sig.json"
    private = Ed25519PrivateKey.generate()
    private_path = tmp_path / "release.private.pem"
    public_path = tmp_path / "release.public.pem"
    private_path.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )

    assert main([
        "build", "--repo-root", str(tmp_path), "--release-id", "REL-TEST-0001",
        "--git-sha", "fe92556", "--product-version", "1.0.0",
        "--component", "agent=registry.example/agent@sha256:" + "a" * 64,
        "--artifact", str(artifact), "--license-keyring", "keyring.json=false",
        "--created-at", "2026-07-24T12:00:00Z", "--out", str(manifest),
    ]) == 0
    assert main([
        "sign", "--manifest", str(manifest), "--private-key", str(private_path),
        "--kid", "release-test-01", "--out", str(signature),
    ]) == 0
    assert main([
        "verify", "--repo-root", str(tmp_path), "--manifest", str(manifest),
        "--signature", str(signature), "--public-key", str(public_path),
    ]) == 0
    assert json.loads(manifest.read_text(encoding="utf-8"))["format"] == "vango-release-manifest/v1"
    assert '"signature_verified": true' in capsys.readouterr().out


def test_manifest_verification_rejects_changed_artifact(tmp_path: Path) -> None:
    artifact, _ = _create_release_inputs(tmp_path)
    manifest = tmp_path / "release-manifest.json"
    assert main([
        "build", "--repo-root", str(tmp_path), "--release-id", "REL-TEST-0002",
        "--git-sha", "fe92556", "--product-version", "1.0.0",
        "--component", "agent=registry.example/agent@sha256:" + "b" * 64,
        "--artifact", str(artifact), "--license-keyring", "keyring.json=false",
        "--created-at", "2026-07-24T12:00:00Z", "--out", str(manifest),
    ]) == 0
    artifact.write_text("modified\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="2"):
        main(["verify", "--repo-root", str(tmp_path), "--manifest", str(manifest)])
