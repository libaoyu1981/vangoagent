from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml


def _load_exporter():
    root = Path(__file__).resolve().parents[1]
    path = root / "tools" / "community_release" / "export_community.py"
    spec = importlib.util.spec_from_file_location("community_compose_exporter", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_community_container_is_non_root_read_only_and_has_only_safe_writes(
    tmp_path: Path,
) -> None:
    exporter = _load_exporter()
    exporter._write_community_overlays(tmp_path, legal_dir=None)

    deploy = tmp_path / "deploy" / "community"
    dockerfile = (deploy / "Dockerfile.agent").read_text(encoding="utf-8")
    compose_text = (deploy / "compose.community.yml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_text)
    service = compose["services"]["agent"]

    assert "USER 10001:10001" in dockerfile
    assert dockerfile.rfind("USER 10001:10001") < dockerfile.rfind("CMD ")
    assert "chown 10001:10001 /app/data" in dockerfile
    assert service["user"] == "10001:10001"
    assert service["read_only"] is True
    assert service["ports"] == [
        "127.0.0.1:${VANGO_AGENT_HOST_PORT:-18000}:8000"
    ]
    assert service["volumes"] == ["community-data:/app/data"]
    assert service["tmpfs"] == ["/tmp:size=128m,mode=1777"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["cap_drop"] == ["ALL"]
    assert set(compose["volumes"]) == {"community-data"}

    lowered = compose_text.lower()
    assert "docker.sock" not in lowered
    assert "../:/app" not in lowered
    assert "/:/app" not in lowered
