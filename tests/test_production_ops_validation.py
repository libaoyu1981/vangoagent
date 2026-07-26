from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = ROOT / "scripts" / "deploy" / "ops" / "lib" / "ops_validation.py"
SPEC = importlib.util.spec_from_file_location("vango_ops_validation", VALIDATOR_PATH)
assert SPEC is not None and SPEC.loader is not None
OPS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(OPS)


def _compose(*, password: str, dsn_password: str, host: str = "postgres") -> dict:
    return {
        "services": {
            "agent": {
                "environment": {
                    "GLM_API_KEY": password,
                    "BIAO_PG_DSN": f"postgresql://app:{dsn_password}@{host}:5432/biaonew",
                    "FEATURE_MODE": "stable",
                },
                "command": ["worker", "--credential", password],
            }
        }
    }


def test_compose_structure_fingerprint_survives_secret_rotation() -> None:
    first, first_keys = OPS.compose_structure_fingerprint(
        _compose(password="a" * 32, dsn_password="b" * 32)
    )
    rotated, rotated_keys = OPS.compose_structure_fingerprint(
        _compose(password="c" * 32, dsn_password="d" * 32)
    )

    assert first == rotated
    assert first_keys == rotated_keys == ["BIAO_PG_DSN", "GLM_API_KEY"]


def test_compose_structure_fingerprint_binds_non_secret_dsn_topology() -> None:
    approved, _ = OPS.compose_structure_fingerprint(
        _compose(password="a" * 32, dsn_password="b" * 32)
    )
    changed, _ = OPS.compose_structure_fingerprint(
        _compose(password="a" * 32, dsn_password="b" * 32, host="unapproved-postgres")
    )

    assert approved != changed


def test_compose_structure_fingerprint_binds_non_secret_settings() -> None:
    approved = _compose(password="a" * 32, dsn_password="b" * 32)
    changed = _compose(password="a" * 32, dsn_password="b" * 32)
    changed["services"]["agent"]["environment"]["FEATURE_MODE"] = "changed"

    assert OPS.compose_structure_fingerprint(approved)[0] != OPS.compose_structure_fingerprint(changed)[0]


def test_listener_gate_rejects_public_udp_and_allows_interface_dhcp(tmp_path: Path) -> None:
    listeners = tmp_path / "listeners.txt"
    listeners.write_text(
        "udp UNCONN 0 0 172.17.16.17%eth0:68 0.0.0.0:*\n"
        "udp UNCONN 0 0 0.0.0.0:443 0.0.0.0:*\n",
        encoding="utf-8",
    )

    with pytest.raises(OPS.GateError, match="UDP listener"):
        OPS.check_ports(SimpleNamespace(path=str(listeners), require_loopback=[]))


def test_listener_gate_accepts_reviewed_tcp_and_loopback_udp(tmp_path: Path) -> None:
    listeners = tmp_path / "listeners.txt"
    listeners.write_text(
        "udp UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:*\n"
        "udp UNCONN 0 0 172.17.16.17%eth0:68 0.0.0.0:*\n"
        "tcp LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\n"
        "tcp LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:*\n"
        "tcp LISTEN 0 4096 [::]:8080 [::]:*\n"
        "tcp LISTEN 0 4096 0.0.0.0:19380 0.0.0.0:*\n"
        "tcp LISTEN 0 4096 127.0.0.1:18000 0.0.0.0:*\n",
        encoding="utf-8",
    )

    OPS.check_ports(SimpleNamespace(path=str(listeners), require_loopback=["18000"]))


def test_listener_gate_rejects_unreviewed_public_tcp_port(tmp_path: Path) -> None:
    listeners = tmp_path / "listeners.txt"
    listeners.write_text(
        "tcp LISTEN 0 4096 0.0.0.0:8081 0.0.0.0:*\n",
        encoding="utf-8",
    )

    with pytest.raises(OPS.GateError, match="unexpected public listener"):
        OPS.check_ports(SimpleNamespace(path=str(listeners), require_loopback=[]))


def test_compose_gate_allows_only_ragflow_to_publish_19380() -> None:
    service = {
        "image": "infiniflow/ragflow@sha256:" + "a" * 64,
        "healthcheck": {"test": ["CMD", "true"]},
        "restart": "unless-stopped",
        "pids_limit": 256,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "mem_limit": "1g",
        "cpus": "1",
        "logging": {
            "driver": "json-file",
            "options": {"max-size": "10m", "max-file": "3"},
        },
        "ports": ["19380:80"],
    }

    assert not [
        error
        for error in OPS.validate_service_security("ragflow", service, "b" * 40, "release")
        if "port" in error
    ]
    assert any(
        "bind loopback" in error
        for error in OPS.validate_service_security("agent", service, "b" * 40, "release")
    )


def _network_gate_config() -> dict:
    memberships = {
        "agent": ["agent_ingress", "agent_pg", "agent_auth", "agent_rag", "yudao_data"],
        "postgres": ["agent_pg"],
        "yudao-server": ["yudao_ingress", "agent_auth", "yudao_data"],
        "yudao-mysql": ["yudao_data"],
        "yudao-redis": ["yudao_data"],
        "ragflow": ["ragflow_ingress", "agent_rag", "rag_data"],
        "ragflow-mysql": ["rag_data"],
        "ragflow-es": ["rag_data"],
        "ragflow-minio": ["rag_data"],
        "ragflow-valkey": ["rag_data"],
        "ragflow-tei": ["rag_data"],
    }
    return {
        "services": {name: {"networks": networks} for name, networks in memberships.items()},
        "networks": {
            "agent_ingress": {},
            "yudao_ingress": {},
            "ragflow_ingress": {},
            "agent_pg": {"internal": True},
            "agent_auth": {"internal": True},
            "yudao_data": {"internal": True},
            "agent_rag": {"internal": True},
            "rag_data": {"internal": True},
        },
    }


def test_network_gate_binds_internal_flags_and_exact_membership() -> None:
    config = _network_gate_config()
    assert OPS.validate_required_network_isolation(config) == []

    config["networks"]["agent_pg"]["internal"] = False
    config["services"]["postgres"]["networks"].append("agent_ingress")
    errors = OPS.validate_required_network_isolation(config)

    assert any("internal=true: agent_pg" in error for error in errors)
    assert any("postgres: network membership mismatch" in error for error in errors)


def test_network_gate_rejects_unapproved_service_on_internal_network() -> None:
    config = _network_gate_config()
    config["services"]["debug-exfil"] = {
        "networks": ["agent_ingress", "agent_pg"],
    }

    errors = OPS.validate_required_network_isolation(config)

    assert any("unapproved production service(s): debug-exfil" in error for error in errors)


def test_rollback_surface_is_fixed_and_keeps_maintenance_enabled() -> None:
    script = (ROOT / "scripts" / "deploy" / "ops" / "rollback.sh").read_text(encoding="utf-8")

    assert "--app-services" not in script
    assert "--reopen" not in script
    assert "--base-dir" not in script
    assert "readonly -a app_services=(agent yudao-server ragflow)" in script
    assert 'readonly base_dir="/opt/vangoagent"' in script
    assert 'reopen_result="MAINTENANCE_REMAINS_ENABLED"' in script


def test_dsn_gate_checks_embedded_password_not_whole_url_length() -> None:
    with pytest.raises(OPS.GateError, match="embedded password"):
        OPS.validate_embedded_dsn_password(
            "BIAO_PG_DSN", "postgresql://vangoagent_app:x@postgres:5432/biaonew"
        )

    OPS.validate_embedded_dsn_password(
        "BIAO_PG_DSN",
        "postgresql://vangoagent_app:correct-horse-battery-staple@postgres:5432/biaonew",
    )


def test_release_image_bindings_require_complete_exact_compose_set() -> None:
    compose = {
        "services": {
            "agent": {"image": "vangoagent-agent:" + "a" * 40},
            "ragflow": {"image": "infiniflow/ragflow@sha256:" + "b" * 64},
            "ragflow-tei": {
                "image": "infiniflow/tei@sha256:" + "c" * 64,
                "profiles": ["local-embedding"],
            },
            "web-artifact": {
                "image": "vangoagent-web:" + "a" * 40,
                "profiles": ["artifact"],
            },
        }
    }
    images = {
        name: {"configured_ref": reference}
        for name, reference in OPS.expected_release_image_references(compose).items()
    }
    assert set(OPS.validate_manifest_image_bindings(compose, images)) == {
        "agent",
        "ragflow",
        "web-artifact",
    }

    images.pop("agent")
    with pytest.raises(OPS.GateError, match="service set"):
        OPS.validate_manifest_image_bindings(compose, images)


def test_build_surface_binds_reviewed_services_and_compose_path() -> None:
    script = (ROOT / "scripts" / "deploy" / "ops" / "build-release.sh").read_text(
        encoding="utf-8"
    )

    assert "--build-services" not in script
    assert "--web-service" not in script
    assert "--compose)" not in script
    assert "readonly -a build_services=(agent yudao-server)" in script
    assert 'assert_exact_repo_path "$repo" "$compose_file"' in script
    assert 'config --images "$web_service"' in script
    assert 'docker image inspect --format' in script
    assert 'images -q "$web_service"' not in script


def test_release_manifest_and_verifier_render_artifact_profile() -> None:
    manifest_script = (ROOT / "scripts" / "deploy" / "ops" / "release-manifest.sh").read_text(
        encoding="utf-8"
    )
    verify_script = (ROOT / "scripts" / "deploy" / "ops" / "verify-release.sh").read_text(
        encoding="utf-8"
    )

    assert '"${temp_dir}/compose.json" artifact' in manifest_script
    assert '"${temp_dir}/release-compose.json" artifact' in verify_script
    assert '--compose-json "${temp_dir}/release-compose.json"' in verify_script


def test_server_check_accepts_ubuntu_mysql_8_version_shape() -> None:
    script = (ROOT / "scripts" / "deploy" / "ops" / "server-check.sh").read_text(
        encoding="utf-8"
    )

    assert "grep -Eq ' (Distrib|Ver) 8\\.'" in script


def test_agent_image_build_reuses_uv_cache_and_tolerates_slow_links() -> None:
    dockerfile = (ROOT / "deploy" / "production" / "Dockerfile.agent").read_text(
        encoding="utf-8"
    )

    cache_mount = (
        "--mount=type=cache,id=vangoagent-uv,target=/tmp/.cache/uv,sharing=locked"
    )
    assert dockerfile.count(cache_mount) == 2
    assert dockerfile.count("UV_HTTP_TIMEOUT=600") == 2
    assert dockerfile.count("UV_HTTP_RETRIES=8") == 2
    assert dockerfile.count("UV_CONCURRENT_DOWNLOADS=4") == 2
    assert "UV_LINK_MODE=copy" in dockerfile


def test_agent_image_bootstrap_uses_digest_pinned_official_uv_image() -> None:
    dockerfile = (ROOT / "deploy" / "production" / "Dockerfile.agent").read_text(
        encoding="utf-8"
    )
    compose = (ROOT / "deploy" / "production" / "compose.yml").read_text(
        encoding="utf-8"
    )

    assert (
        "ARG UV_IMAGE=ghcr.io/astral-sh/uv@sha256:"
        "e4644cb5bd56fdc2c5ea3ee0525d9d21eed1603bccd6a21f887a938be7e85be1"
        in dockerfile
    )
    assert "FROM ${UV_IMAGE} AS uv" in dockerfile
    assert "COPY --from=uv /uv /uvx /usr/local/bin/" in dockerfile
    assert "pip install" not in dockerfile
    assert (
        "UV_IMAGE: ${UV_IMAGE:-ghcr.io/astral-sh/uv@sha256:"
        "e4644cb5bd56fdc2c5ea3ee0525d9d21eed1603bccd6a21f887a938be7e85be1}"
        in compose
    )


def test_agent_release_sha_label_is_late_bound() -> None:
    dockerfile = (ROOT / "deploy" / "production" / "Dockerfile.agent").read_text(
        encoding="utf-8"
    )

    last_sync = dockerfile.rindex("uv sync")
    assert dockerfile.index("ARG VANGO_RELEASE_SHA=unknown") > last_sync
    assert dockerfile.index("LABEL org.opencontainers.image.title") > last_sync


def test_yudao_image_build_reuses_maven_dependency_cache() -> None:
    dockerfile = (ROOT / "deploy" / "production" / "Dockerfile.yudao").read_text(
        encoding="utf-8"
    )

    assert (
        "--mount=type=cache,id=vangoagent-maven,target=/root/.m2,sharing=locked"
        in dockerfile
    )
    assert "-pl yudao-server -am clean package -DskipTests" in dockerfile


def test_active_frontend_dict_api_source_survives_clean_checkout() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "!web/apps/*/src/api/system/dict/data/" in gitignore
    assert "!web/apps/*/src/api/system/dict/data/**" in gitignore

    # web-antd is the only retained application shell. The other variants
    # were intentionally retired in 89ab3cb6.
    assert {path.name for path in (ROOT / "web" / "apps").iterdir() if path.is_dir()} == {
        "web-antd"
    }
    for variant in ("web-antd",):
        source = (
            ROOT
            / "web"
            / "apps"
            / variant
            / "src"
            / "api"
            / "system"
            / "dict"
            / "data"
            / "index.ts"
        )
        assert source.is_file(), f"missing tracked dict API source: {source}"
        subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", source.relative_to(ROOT).as_posix()],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        assert "export function getSimpleDictDataList()" in source.read_text(
            encoding="utf-8"
        )


def test_production_rag_global_kill_switch_remains_closed() -> None:
    config = yaml.safe_load(
        (ROOT / "deploy" / "production" / "config.production.yaml").read_text(
            encoding="utf-8"
        )
    )

    assert config["rag"]["production_enabled"] is False
