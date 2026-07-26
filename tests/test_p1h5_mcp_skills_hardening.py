from __future__ import annotations

import asyncio
import base64
import json
import zipfile
from pathlib import Path

import httpx

from app.mcp.manager import McpManager
from app.mcp.live_contract import static_http_mcp_contract
from app.mcp.registry import load_mcp_config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from vango_harness.context import Identity, RunContext
from vango_harness.skills.signing import archive_content_digest
from vango_harness.skills.supply_chain import SkillSupplyChainStore, scan_skill_archive


def _skill_archive(tmp_path: Path, name: str, *, body: str = "body", extra: dict[str, str] | None = None) -> Path:
    path = tmp_path / f"{name}.skill"
    skill_md = "\n".join(
        [
            "---",
            "schema_version: 2",
            f"name: {name}",
            "description: Test skill",
            "version: 1.0.0",
            "project: biao",
            "risk_level: low",
            "security:",
            "  sandbox_profile: read_only",
            "  network_access: none",
            "  signature_status: valid",
            "---",
            body,
        ]
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("SKILL.md", skill_md)
        for key, value in (extra or {}).items():
            z.writestr(key, value)
    return path


def _signed_skill_archive(tmp_path: Path, name: str) -> Path:
    path = _skill_archive(tmp_path, name)
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    digest = archive_content_digest(path)
    signature = private_key.sign(f"vango.skill.archive-sha256.v1:{digest}".encode("ascii"))
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            ".skill/signature.json",
            json.dumps(
                {
                    "algorithm": "ed25519",
                    "key_id": "test-key",
                    "signed_sha256": digest,
                    "signature": base64.b64encode(signature).decode("ascii"),
                    "public_key": base64.b64encode(public_key).decode("ascii"),
                    "signer": "unit-test",
                },
                sort_keys=True,
            ),
        )
    return path


def _store(tmp_path: Path, *, policy: dict | None = None) -> SkillSupplyChainStore:
    return SkillSupplyChainStore(
        state_file=tmp_path / "state.json",
        archive_dir=tmp_path / "archives",
        policy=policy or {},
    )


def _http_spec(*, tools=None, mtls=None, endpoint: str = "https://mcp.example/mcp", allowed_base_url: str = "https://mcp.example"):
    return load_mcp_config(
        {
            "servers": [
                {
                    "name": "beta_http",
                    "display_name": "Beta HTTP MCP",
                    "enabled": True,
                    "project": "biao",
                    "transport": "http",
                    "trust_level": "trusted_beta",
                    "url": endpoint,
                    "allowed_base_urls": [allowed_base_url],
                    "allow_private_base_urls": endpoint.startswith("http://127.0.0.1"),
                    "beta_enabled": True,
                    "beta_scope": {"tenant_ids": ["tenant-a"], "projects": ["biao"], "profile_keys": ["biao"]},
                    "auth": {"type": "none", "oauth2_1": {"flow": "authorization_code_pkce"}},
                    "mtls": mtls or {},
                    "rate_limit_per_minute": 5,
                    "static_tools": tools
                    or [{"name": "lookup", "description": "Lookup", "parameters": {"type": "object"}}],
                    "tool_metadata": {
                        "lookup": {
                            "permission_codes": ["agent:biao:http:lookup"],
                            "risk_level": "low",
                            "side_effect": "read",
                            "sandbox_profile": "network_allowlist",
                            "network_access": "allowlist",
                            "network_allowlist": [allowed_base_url],
                        }
                    },
                }
            ]
        }
    )[0]


def test_skill_scan_uses_real_ed25519_signature_and_ignores_self_attestation(tmp_path):
    unsigned = _skill_archive(tmp_path, "self-attested")
    unsigned_scan = scan_skill_archive(unsigned)
    assert unsigned_scan["signature"]["status"] == "unsigned"
    assert any(item["code"] == "signature_self_attestation_ignored" for item in unsigned_scan["warnings"])

    signed = _signed_skill_archive(tmp_path, "signed-skill")
    signed_scan = scan_skill_archive(signed, require_signature=True)
    assert signed_scan["signature"]["status"] == "verified"
    assert signed_scan["signature"]["verified"] is True
    assert not any(item["code"] == "signature_not_verified" for item in signed_scan["blockers"])


def test_skill_static_scan_has_severity_context_and_does_not_block_os_environ(tmp_path):
    archive = _skill_archive(
        tmp_path,
        "severity-scan",
        extra={"tool.py": "import os\nx = os.environ.get('JIANYAN_DSN')\nimport subprocess\n"},
    )

    scan = scan_skill_archive(archive)

    subprocess_finding = next(item for item in scan["findings"] if item["code"] == "static_process_spawn")
    env_finding = next(item for item in scan["findings"] if item["code"] == "static_secret_environment_access")
    assert subprocess_finding["severity"] == "high"
    assert subprocess_finding["action"] == "block"
    assert env_finding["severity"] == "medium"
    assert env_finding["action"] == "review"
    assert any(item["code"] == "static_process_spawn" for item in scan["blockers"])
    assert not any(item["code"] == "static_secret_environment_access" for item in scan["blockers"])


def test_skill_proposal_diff_has_file_hashes_and_skill_md_unified_diff(tmp_path):
    current = tmp_path / "skills" / "custom" / "diff-skill"
    current.mkdir(parents=True)
    (current / "SKILL.md").write_text(
        "---\nname: diff-skill\ndescription: Old\n---\nold body\n",
        encoding="utf-8",
    )
    archive = _skill_archive(tmp_path, "diff-skill", body="new body", extra={"asset.txt": "asset"})
    store = _store(tmp_path)
    proposal = store.propose(archive, filename=archive.name, actor="admin-a")

    diff = store.diff(proposal.proposal_id, current={"_absolute_path": str(current), "name": "diff-skill"})

    assert diff["file_hashes"]
    assert any(item["path"] == "asset.txt" and item["change"] == "added" for item in diff["file_changes"])
    assert "--- current/SKILL.md" in diff["skill_md_unified_diff"]
    assert "new body" in diff["skill_md_unified_diff"]


def test_skill_atomic_install_can_restore_previous_version_on_rollback(tmp_path):
    dest_root = tmp_path / "skills"
    current = dest_root / "custom" / "atomic-skill"
    current.mkdir(parents=True)
    (current / "SKILL.md").write_text(
        "---\nname: atomic-skill\ndescription: Old\n---\nold body\n",
        encoding="utf-8",
    )
    archive = _skill_archive(tmp_path, "atomic-skill", body="new body")
    store = _store(tmp_path)
    proposal = store.propose(archive, filename=archive.name, actor="admin-a", overwrite=True)

    store.approve_and_install(proposal.proposal_id, dest_root=str(dest_root), protected_names=set(), actor="admin-a")
    assert "new body" in (current / "SKILL.md").read_text(encoding="utf-8")

    rolled = store.rollback(proposal.proposal_id, custom_dir=dest_root / "custom", actor="admin-a")
    assert rolled.install_evidence["rollback_restored_previous"] is True
    assert "old body" in (current / "SKILL.md").read_text(encoding="utf-8")


def test_http_mcp_session_pool_circuit_breaker_and_runtime_kill_switch(tmp_path):
    manager = McpManager([_http_spec(endpoint="http://127.0.0.1:8765/mcp", allowed_base_url="http://127.0.0.1:8765")])
    proxy = asyncio.run(manager.discover_enabled_servers())[0]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "boom"}})

    proxy.session_pool._clients[proxy.server_name] = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    ctx = RunContext(
        run_id="run-1",
        thread_id="thread-1",
        tenant_id="tenant-a",
        identity=Identity(user_id="u1", attrs={"tenant_id": "tenant-a"}),
        project="biao",
    )
    ctx.state["profile_key"] = "biao"

    for _ in range(3):
        result = asyncio.run(proxy.invoke({}, ctx))
        assert result.is_error
    blocked = asyncio.run(proxy.invoke({}, ctx))
    assert blocked.meta["reason"] == "server_circuit_open"

    state = manager.set_server_kill_switch("beta_http", True, reason="test")
    assert state["runtime_kill_switch"] is True


def test_http_mcp_refresh_rebuilds_catalog_and_contract_redacts_oauth_mtls():
    manager = McpManager([_http_spec()])
    asyncio.run(manager.discover_enabled_servers())
    assert [item.tool_name for item in manager.descriptors] == ["lookup"]

    refreshed_spec = _http_spec(tools=[{"name": "lookup2", "description": "Lookup2", "parameters": {"type": "object"}}])
    refreshed_spec = load_mcp_config(
        {
            "servers": [
                {
                    **refreshed_spec.safe_dict(),
                    "static_tools": [{"name": "lookup2", "description": "Lookup2", "parameters": {"type": "object"}}],
                    "tool_metadata": {
                        "lookup2": {
                            "permission_codes": ["agent:biao:http:lookup"],
                            "risk_level": "low",
                            "side_effect": "read",
                            "sandbox_profile": "network_allowlist",
                            "network_access": "allowlist",
                            "network_allowlist": ["https://mcp.example"],
                        }
                    },
                }
            ]
        }
    )[0]
    asyncio.run(manager.refresh_specs([refreshed_spec]))
    assert [item.tool_name for item in manager.descriptors] == ["lookup2"]

    mtls_spec = _http_spec(mtls={"enabled": True, "client_cert_ref": "env://MCP_CERT", "client_key_ref": "env://MCP_KEY"})
    contract = static_http_mcp_contract(mtls_spec)
    assert contract["mtls_contract"]["client_cert_ref_present"] is True
    assert contract["mtls_contract"]["secret_plaintext_included"] is False
    assert contract["oauth2_1_contract"]["secret_plaintext_included"] is False
