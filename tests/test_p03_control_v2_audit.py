from __future__ import annotations

import shutil
from pathlib import Path

from scripts.audit_p03_control_v2 import audit_repo, main


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _copy_required_tree(tmp_path: Path) -> Path:
    root = _repo_root()
    for rel in (
        "docs/sprints/sprint-38-cpv2-p03-e06-readonly-shell.md",
        "docs/security/superagent-control-plane-v2-p03-i18n-adr-2026-07-12.md",
        "web/apps/web-antd/.env.production",
        "web/apps/web-antd/src/router/routes/core.ts",
        "web/apps/web-antd/src/router/index.ts",
        "web/e2e/superagent-p03-control-v2.spec.ts",
        "web/apps/web-antd/src/views/superagent/control/controlRoutes.ts",
        "web/apps/web-antd/src/views/superagent/control/controlLabels.ts",
        "web/apps/web-antd/src/views/superagent/control/index.vue",
        "web/packages/stores/src/modules/tabbar.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/featureFlag.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/routes/routeRegistry.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/shell/ProjectControlShell.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/shell/RouteErrorBoundary.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/api/controlReadClient.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2Query.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2ScrollRestoration.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/components/AsyncState.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/components/CapabilityGate.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/components/FreshnessIndicator.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/components/StatusBadge.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/views/project/memory/MemoryView.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/views/project/knowledge/RagView.vue",
        "web/apps/web-antd/src/views/superagent/control-v2/views/project/runs/RunsView.vue",
        # P2x-R0 (sprint-67) additive targets
        "web/apps/web-antd/src/views/superagent/control-v2/routes/extendedRegistry.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/routes/operate.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/routes/workspacePortfolio.ts",
        "web/apps/web-antd/src/views/superagent/control-v2/views/operate/OperateShell.vue",
        "web/e2e/superagent-p2x-route-enablement.spec.ts",
    ):
        source = root / rel
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return tmp_path


def _check(report: dict[str, object], check_id: str) -> dict[str, str]:
    checks = report["checks"]
    assert isinstance(checks, list)
    for check in checks:
        assert isinstance(check, dict)
        if check["id"] == check_id:
            return check  # type: ignore[return-value]
    raise AssertionError(f"missing check {check_id}")


def test_current_p03_startup_audit_passes() -> None:
    report = audit_repo(_repo_root())

    assert report["summary"]["ok"] is True
    assert _check(report, "P03-SPRINT-DOC-STARTUP")["status"] == "pass"
    assert _check(report, "P03-I18N-ADR")["status"] == "pass"
    assert _check(report, "P03-HASH-HISTORY-PRESERVED")["status"] == "pass"
    assert _check(report, "P03-FLAG-DEFAULT-OFF")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-SKELETON-FILES")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-FIRST-ROUTES-LAZY")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-SHELL-BOUNDARY")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-SINGLE-TAB-KEY")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-READ-CLIENT")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-SWR-QUERY")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-SCROLL-RESTORE")["status"] == "pass"
    assert _check(report, "P03-CONTROL-V2-E2E-SPEC")["status"] == "pass"
    # P2x-R0 additive gates (sprint-67) — append-only, never relax an existing P03 assertion.
    assert _check(report, "P2X-OPERATE-FLAG-DEFAULT-OFF")["status"] == "pass"
    assert _check(report, "P2X-OPERATE-NOT-IN-PROJECT-SHELL")["status"] == "pass"
    assert _check(report, "P2X-EXTENDED-LOADERS-NO-LEGACY")["status"] == "pass"
    assert _check(report, "P2X-EXTENDED-SINGLE-TAB")["status"] == "pass"
    assert _check(report, "P2X-D4-DISPOSITION")["status"] == "pass"
    assert _check(report, "P2X-E2E-SPEC")["status"] == "pass"
    assert main(["--root", str(_repo_root()), "--check"]) == 0


def test_clean_url_or_enabled_flag_fails(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    env = root / "web/apps/web-antd/.env.production"
    env.write_text(
        env.read_text(encoding="utf-8")
        .replace("VITE_ROUTER_HISTORY=hash", "VITE_ROUTER_HISTORY=history")
        .replace("VITE_CONTROL_V2_ENABLED=false", "VITE_CONTROL_V2_ENABLED=true"),
        encoding="utf-8",
    )

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-HASH-HISTORY-PRESERVED")["status"] == "fail"
    assert _check(report, "P03-FLAG-DEFAULT-OFF")["status"] == "fail"


def test_missing_i18n_adr_contract_fails(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    adr = root / "docs/security/superagent-control-plane-v2-p03-i18n-adr-2026-07-12.md"
    adr.write_text("machine_code only\n", encoding="utf-8")

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-I18N-ADR")["status"] == "fail"


def test_migration_table_must_cover_all_legacy_views(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    sprint = root / "docs/sprints/sprint-38-cpv2-p03-e06-readonly-shell.md"
    sprint.write_text(sprint.read_text(encoding="utf-8").replace("| `memory` |", "| `memory-omitted` |"), encoding="utf-8")

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-MIGRATION-TABLE-COVERS-17-VIEWS")["status"] == "fail"


def test_control_v2_write_api_reference_fails(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    view = root / "web/apps/web-antd/src/views/superagent/control-v2/views/project/memory/MemoryView.vue"
    view.parent.mkdir(parents=True, exist_ok=True)
    view.write_text(
        "<script setup lang=\"ts\">\n"
        "import { setAutomationKillSwitch } from '#/api/superagent/control'\n"
        "setAutomationKillSwitch(true)\n"
        "</script>\n",
        encoding="utf-8",
    )

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-CONTROL-V2-NO-WRITE-API")["status"] == "fail"


def test_control_v2_single_tab_key_fails_when_removed(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    route_project = root / "web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts"
    route_project.write_text(
        route_project.read_text(encoding="utf-8").replace(
            "singleTabKey: CONTROL_V2_SINGLE_TAB_KEY,",
            "",
        ),
        encoding="utf-8",
    )

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-CONTROL-V2-SINGLE-TAB-KEY")["status"] == "fail"


def test_control_v2_read_client_gate_fails_without_single_flight(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    client = root / "web/apps/web-antd/src/views/superagent/control-v2/api/controlReadClient.ts"
    client.write_text(client.read_text(encoding="utf-8").replace("refreshInFlight", "refreshPerRequest"), encoding="utf-8")

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P03-CONTROL-V2-READ-CLIENT")["status"] == "fail"


def test_p2x_operate_flag_enabled_in_production_fails(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    env = root / "web/apps/web-antd/.env.production"
    env.write_text(
        env.read_text(encoding="utf-8").replace(
            "VITE_CONTROL_V2_OPERATE_ENABLED=false",
            "VITE_CONTROL_V2_OPERATE_ENABLED=true",
        ),
        encoding="utf-8",
    )

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P2X-OPERATE-FLAG-DEFAULT-OFF")["status"] == "fail"


def test_p2x_d4_disposition_fails_when_unsupported_view_returns(tmp_path: Path) -> None:
    root = _copy_required_tree(tmp_path)
    view = (
        root
        / "web/apps/web-antd/src/views/superagent/control-v2/views/UnsupportedReadOnlyView.vue"
    )
    view.parent.mkdir(parents=True, exist_ok=True)
    view.write_text("<template><div /></template>\n", encoding="utf-8")

    report = audit_repo(root)

    assert report["summary"]["ok"] is False
    assert _check(report, "P2X-D4-DISPOSITION")["status"] == "fail"
