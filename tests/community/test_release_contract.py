from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import pytest


os.environ.setdefault("VANGO_COMMUNITY_BOOTSTRAP_TOKEN", secrets.token_urlsafe(48))

from app.edition import EDITION_NAME  # noqa: E402


if EDITION_NAME != "community":
    pytest.skip(
        "community release contracts execute in an exported Community candidate",
        allow_module_level=True,
    )


from app.community_edition import (  # noqa: E402
    EDITION_REPAIR_PATHS,
    EDITION_STATUS_COMPATIBILITY_PATHS,
    EDITION_STATUS_PATH,
    feature_for_http_request,
)
from tools.release import verify_public_tree  # noqa: E402


ROOT = Path(__file__).resolve().parents[2]


def _missing_local_links(document: Path) -> list[str]:
    local_links = re.findall(
        r"(?<!!)\[[^\]]+\]\(([^)]+)\)",
        document.read_text(encoding="utf-8"),
    )
    missing = []
    for link in local_links:
        target = link.split("#", 1)[0].strip("<>")
        if not target or "://" in target or target.startswith("mailto:"):
            continue
        if not (document.parent / target).exists():
            missing.append(link)
    return missing


def test_community_http_policy_status_contract_is_default_deny() -> None:
    assert EDITION_STATUS_PATH == "/v1/license/status"
    assert EDITION_STATUS_COMPATIBILITY_PATHS == ("/v1/edition/status",)
    for path in (EDITION_STATUS_PATH, *EDITION_STATUS_COMPATIBILITY_PATHS):
        assert feature_for_http_request(path, "GET") == "status.read"
        assert path in EDITION_REPAIR_PATHS
    assert (
        feature_for_http_request("/v1/not-an-exported-community-route", "GET")
        == "community.http.unclassified"
    )


def test_community_startup_rejects_low_entropy_bootstrap_token() -> None:
    environment = dict(os.environ)
    environment["VANGO_COMMUNITY_BOOTSTRAP_TOKEN"] = "short"
    result = subprocess.run(
        [sys.executable, "-c", "import app.gateway.main"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "VANGO_COMMUNITY_BOOTSTRAP_TOKEN" in output
    assert "secrets.token_urlsafe(48)" in output


def test_exported_readme_links_and_independent_user_paths_are_valid() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    required = (
        "## 最快开始",
        "## 完整源码构建",
        "## Docker 本地评估（可选）",
        "## 本地集成边界",
        "VANGO_COMMUNITY_BOOTSTRAP_TOKEN",
        "uv run python -m uvicorn app.gateway.main:app",
        "/v1/license/status",
        "/v1/edition/status",
        "http://127.0.0.1:8000/docs",
        "corepack pnpm run build:agent-web",
        "mvn -DskipTests package",
    )
    assert all(item in readme for item in required)
    assert readme.count("uv sync --extra dev") >= 2
    for document in (
        ROOT / "README.md",
        ROOT / "deploy" / "community" / "README.md",
        ROOT / "web" / "README.md",
    ):
        assert _missing_local_links(document) == []


def test_exported_tree_passes_its_release_gate_after_local_setup() -> None:
    assert verify_public_tree.verify(ROOT, require_release_metadata=True) == []
