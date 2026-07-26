#!/usr/bin/env python
"""Read-only CPv2 P03 E06 startup/static audit.

This audit performs no frontend build, browser automation, network I/O, or code
generation. It verifies that the P03 startup discipline is represented in the
current worktree before implementation proceeds.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


SCHEMA = "cpv2-p03-control-v2-startup-audit/v1"

SPRINT_DOC = "docs/sprints/sprint-38-cpv2-p03-e06-readonly-shell.md"
I18N_ADR = "docs/security/superagent-control-plane-v2-p03-i18n-adr-2026-07-12.md"
ENV_PRODUCTION = "web/apps/web-antd/.env.production"
CORE_ROUTES = "web/apps/web-antd/src/router/routes/core.ts"
ROUTER_INDEX = "web/apps/web-antd/src/router/index.ts"
CONTROL_ROUTES = "web/apps/web-antd/src/views/superagent/control/controlRoutes.ts"
CONTROL_LABELS = "web/apps/web-antd/src/views/superagent/control/controlLabels.ts"
LEGACY_CONTROL = "web/apps/web-antd/src/views/superagent/control/index.vue"
TABBAR_STORE = "web/packages/stores/src/modules/tabbar.ts"
CONTROL_V2_E2E = "web/e2e/superagent-p03-control-v2.spec.ts"
CONTROL_V2_DIR = "web/apps/web-antd/src/views/superagent/control-v2"

# --- P2x-R0 (sprint-67) additive check targets ---
CONTROL_V2_EXTENDED_REGISTRY = (
    "web/apps/web-antd/src/views/superagent/control-v2/routes/extendedRegistry.ts"
)
CONTROL_V2_OPERATE_ROUTES = (
    "web/apps/web-antd/src/views/superagent/control-v2/routes/operate.ts"
)
CONTROL_V2_OPERATE_SHELL = (
    "web/apps/web-antd/src/views/superagent/control-v2/views/operate/OperateShell.vue"
)
CONTROL_V2_PROJECT_ROUTES = (
    "web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts"
)
CONTROL_V2_WORKSPACE_PORTFOLIO = (
    "web/apps/web-antd/src/views/superagent/control-v2/routes/workspacePortfolio.ts"
)
CONTROL_V2_UNSUPPORTED_VIEW = (
    "web/apps/web-antd/src/views/superagent/control-v2/views/UnsupportedReadOnlyView.vue"
)
P2X_E2E = "web/e2e/superagent-p2x-route-enablement.spec.ts"
CONTROL_V2_REQUIRED_FILES = (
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
)

REQUIRED_VIEWS = (
    "approvals",
    "automation",
    "budget",
    "config",
    "doctor",
    "im",
    "mcp",
    "memory",
    "models",
    "ops",
    "overview",
    "profiles",
    "rag",
    "runs",
    "secrets",
    "skills",
    "tools",
)

SPRINT_REQUIRED_PHRASES = (
    "control_v2_enabled",
    "默认关闭",
    "组件 / route / API 迁移表",
    "首批只读 route：`runs`、`rag`、`memory`",
    "VITE_ROUTER_HISTORY=hash",
    "不删除旧 `index.vue`",
    "P01 安全与真实性修复不得回退",
)

I18N_REQUIRED_PHRASES = (
    "machine_code",
    "display_key",
    "structured `params`",
    "zh-CN",
    "en-US",
    "ICU MessageFormat",
    "缺 key",
    "伪本地化",
    "RTL smoke",
    "时区",
    "货币",
)

WRITE_API_NAMES = (
    "approve",
    "enable",
    "rollback",
    "killSwitch",
    "KillSwitch",
    "reveal",
    "export",
    "delete",
    "setAutomation",
    "setAutomationKillSwitch",
    "setMcpRuntime",
    "setMcpRuntimeKillSwitch",
    "updateKnowledge",
    "updateKnowledgeRegistry",
)


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    status: str
    file: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "file": self.file,
            "detail": self.detail,
        }


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _read(root: Path, rel_path: str) -> str:
    return (root / rel_path).read_text(encoding="utf-8")


def _read_optional(root: Path, rel_path: str) -> str:
    path = root / rel_path
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _check(checks: list[Check], *, root: Path, rel_path: str, id: str, title: str, ok: bool, detail: str) -> None:
    checks.append(
        Check(
            id=id,
            title=title,
            status="pass" if ok else "fail",
            file=_rel(root / rel_path, root),
            detail=detail,
        )
    )


def _env_value(text: str, key: str) -> str | None:
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        candidate, value = line.split("=", 1)
        if candidate.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def _contains_all(text: str, phrases: Iterable[str]) -> bool:
    return all(phrase in text for phrase in phrases)


def _control_v2_files(root: Path) -> list[Path]:
    base = root / CONTROL_V2_DIR
    if not base.exists():
        return []
    return [path for path in base.rglob("*") if path.suffix in {".ts", ".vue"} and path.is_file()]


def _control_v2_imports_write_api(root: Path) -> tuple[str, ...]:
    offenders: list[str] = []
    call_pattern = re.compile(r"\b(" + "|".join(re.escape(name) for name in WRITE_API_NAMES) + r")\s*\(")
    for path in _control_v2_files(root):
        text = path.read_text(encoding="utf-8")
        imports_control_api = "#/api/superagent/control" in text
        calls_known_write = bool(call_pattern.search(text))
        if imports_control_api and calls_known_write:
            offenders.append(_rel(path, root))
    return tuple(sorted(offenders))


def audit_repo(root: Path) -> dict[str, object]:
    root = root.resolve()
    checks: list[Check] = []

    missing_files = [
        rel
        for rel in (
            SPRINT_DOC,
            I18N_ADR,
            ENV_PRODUCTION,
            CORE_ROUTES,
            ROUTER_INDEX,
            CONTROL_ROUTES,
            CONTROL_LABELS,
            LEGACY_CONTROL,
            TABBAR_STORE,
            CONTROL_V2_E2E,
        )
        if not (root / rel).exists()
    ]
    if missing_files:
        for rel in missing_files:
            _check(
                checks,
                root=root,
                rel_path=rel,
                id="P03-REQUIRED-FILE",
                title="Required P03 startup source exists",
                ok=False,
                detail="missing",
            )
        return _report(root, checks)

    sprint_doc = _read(root, SPRINT_DOC)
    i18n_adr = _read(root, I18N_ADR)
    env = _read(root, ENV_PRODUCTION)
    core_routes = _read(root, CORE_ROUTES)
    router_index = _read(root, ROUTER_INDEX)
    control_routes = _read(root, CONTROL_ROUTES)
    control_labels = _read(root, CONTROL_LABELS)
    tabbar_store = _read(root, TABBAR_STORE)
    control_v2_e2e = _read(root, CONTROL_V2_E2E)

    _check(
        checks,
        root=root,
        rel_path=SPRINT_DOC,
        id="P03-SPRINT-DOC-STARTUP",
        title="P03 sprint startup document records scope, rollback, and migration table",
        ok=_contains_all(sprint_doc, SPRINT_REQUIRED_PHRASES),
        detail="Sprint doc must capture feature flag default-off, legacy fallback, migration table, hash mode, and P01 no-regression guard.",
    )
    _check(
        checks,
        root=root,
        rel_path=I18N_ADR,
        id="P03-I18N-ADR",
        title="P03 i18n ADR exists before E06 implementation",
        ok=_contains_all(i18n_adr, I18N_REQUIRED_PHRASES),
        detail="ADR must define machine_code/display_key/params, zh-CN/en-US, ICU, missing-key fallback, pseudo/RTL, timezone and currency coverage.",
    )

    router_history = _env_value(env, "VITE_ROUTER_HISTORY")
    control_v2_flag = _env_value(env, "VITE_CONTROL_V2_ENABLED")
    _check(
        checks,
        root=root,
        rel_path=ENV_PRODUCTION,
        id="P03-HASH-HISTORY-PRESERVED",
        title="Production env keeps hash history",
        ok=router_history == "hash",
        detail=f"VITE_ROUTER_HISTORY={router_history!r}",
    )
    _check(
        checks,
        root=root,
        rel_path=ENV_PRODUCTION,
        id="P03-FLAG-DEFAULT-OFF",
        title="Control v2 flag is absent or explicitly false in production env",
        ok=control_v2_flag in (None, "", "false", "0", "off"),
        detail=f"VITE_CONTROL_V2_ENABLED={control_v2_flag!r}",
    )

    _check(
        checks,
        root=root,
        rel_path=CORE_ROUTES,
        id="P03-CONTROL-V2-FLAGGED-ROUTES",
        title="Core routes switch to Control v2 only through the default-off flag",
        ok="isControlV2Enabled()" in core_routes and "buildControlV2Routes" in core_routes,
        detail="Flagged routing must preserve legacy fallback when control_v2_enabled is false.",
    )
    missing_v2_files = [rel for rel in CONTROL_V2_REQUIRED_FILES if not (root / rel).exists()]
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_DIR,
        id="P03-CONTROL-V2-SKELETON-FILES",
        title="Control v2 shell, components, and first read-only route skeleton files exist",
        ok=not missing_v2_files,
        detail=", ".join(missing_v2_files) if missing_v2_files else "all required skeleton files present",
    )
    if not missing_v2_files:
        route_project = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts")
        route_registry = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/routes/routeRegistry.ts")
        shell = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/shell/ProjectControlShell.vue")
        read_client = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/api/controlReadClient.ts")
        query_layer = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2Query.ts")
        scroll_layer = _read(root, "web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2ScrollRestoration.ts")
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/routes/routeRegistry.ts",
            id="P03-CONTROL-V2-FIRST-ROUTES-LAZY",
            title="First Control v2 read-only routes use dynamic imports",
            ok=all(
                phrase in route_registry
                for phrase in (
                    "memory: () => import('../views/project/memory/MemoryView.vue')",
                    "rag: () => import('../views/project/knowledge/RagView.vue')",
                    "runs: () => import('../views/project/runs/RunsView.vue')",
                )
            )
            and "control/index.vue" not in route_registry,
            detail="memory/rag/runs must be independent route chunks and must not import the legacy mega-view.",
        )
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/shell/ProjectControlShell.vue",
            id="P03-CONTROL-V2-SHELL-BOUNDARY",
            title="Control v2 Shell contains navigation, context, router-view, and error boundary only",
            ok="<RouterView" in shell
            and "RouteErrorBoundary" in shell
            and "useSuperAgentControlData" not in shell
            and "useVbenVxeGrid" not in shell
            and "control/index.vue" not in shell,
            detail="Shell must not become a second mega-view.",
        )
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/routes/project.ts",
            id="P03-CONTROL-V2-SINGLE-TAB-KEY",
            title="Control v2 routes share one explicit stable tab key",
            ok="CONTROL_V2_SINGLE_TAB_KEY" in route_project
            and "singleTabKey: CONTROL_V2_SINGLE_TAB_KEY" in route_project
            and "singleTabKey" in tabbar_store
            and tabbar_store.find("singleTabKey") < tabbar_store.find("pageKey"),
            detail="P03 single-tab behavior must not rely only on hideInTab/activePath or URL pageKey.",
        )
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/api/controlReadClient.ts",
            id="P03-CONTROL-V2-READ-CLIENT",
            title="Control v2 has an isolated read client with timeout, trace, typed error, and single-flight refresh",
            ok=all(
                phrase in read_client
                for phrase in (
                    "SAFE_METHODS",
                    "ControlReadError",
                    "traceparent",
                    "timeoutMs",
                    "refreshInFlight",
                    "parseRetryAfterMs",
                )
            )
            and "POST" not in re.sub(r"SAFE_METHODS.*?\);", "", read_client, flags=re.S),
            detail="Read client must stay separate from Chat SSE and must not support governance write methods.",
        )
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2Query.ts",
            id="P03-CONTROL-V2-SWR-QUERY",
            title="Control v2 query layer supports stale-while-revalidate, jitter, visibility pause, and retry backoff",
            ok=all(
                phrase in query_layer
                for phrase in (
                    "status.value = 'stale'",
                    "visibilitychange",
                    "retryDelayMs",
                    "pollMs",
                    "jitterMs",
                    "AbortController",
                )
            ),
            detail="Query layer must prevent synchronized polling and keep hidden pages from polling.",
        )
        _check(
            checks,
            root=root,
            rel_path="web/apps/web-antd/src/views/superagent/control-v2/composables/useControlV2ScrollRestoration.ts",
            id="P03-CONTROL-V2-SCROLL-RESTORE",
            title="Control v2 Shell has route-key scroll restoration for new navigation and back/forward",
            ok="popstate" in scroll_layer
            and "scrollPositions" in scroll_layer
            and "adapter.write(top)" in scroll_layer
            and "useControlV2ScrollRestoration(route)" in shell,
            detail="New navigation must scroll top; browser history restores by route key without changing hash history.",
        )
    else:
        _check(
            checks,
            root=root,
            rel_path=CONTROL_V2_DIR,
            id="P03-CONTROL-V2-FIRST-ROUTES-LAZY",
            title="First Control v2 read-only routes use dynamic imports",
            ok=False,
            detail="missing skeleton files",
        )
        _check(
            checks,
            root=root,
            rel_path=CONTROL_V2_DIR,
            id="P03-CONTROL-V2-SHELL-BOUNDARY",
            title="Control v2 Shell contains navigation, context, router-view, and error boundary only",
            ok=False,
            detail="missing skeleton files",
        )
        _check(
            checks,
            root=root,
            rel_path=CONTROL_V2_DIR,
            id="P03-CONTROL-V2-SINGLE-TAB-KEY",
            title="Control v2 routes share one explicit stable tab key",
            ok=False,
            detail="missing skeleton files",
        )
        for check_id, title in (
            ("P03-CONTROL-V2-READ-CLIENT", "Control v2 has an isolated read client with timeout, trace, typed error, and single-flight refresh"),
            ("P03-CONTROL-V2-SWR-QUERY", "Control v2 query layer supports stale-while-revalidate, jitter, visibility pause, and retry backoff"),
            ("P03-CONTROL-V2-SCROLL-RESTORE", "Control v2 Shell has route-key scroll restoration for new navigation and back/forward"),
        ):
            _check(
                checks,
                root=root,
                rel_path=CONTROL_V2_DIR,
                id=check_id,
                title=title,
                ok=False,
                detail="missing skeleton files",
            )

    _check(
        checks,
        root=root,
        rel_path=CORE_ROUTES,
        id="P03-LEGACY-CONTROL-PRESERVED",
        title="Legacy Control route remains available for flag rollback",
        ok="SuperAgentControlPage" in core_routes and "views/superagent/control/index.vue" in core_routes,
        detail="P03 must not delete or bypass legacy index.vue before flag rollout proves safe.",
    )
    _check(
        checks,
        root=root,
        rel_path=ROUTER_INDEX,
        id="P03-NO-CLEAN-URL-MIGRATION",
        title="Core router has not switched history mode or canonical clean URLs",
        ok="createWebHashHistory" in router_index and "createWebHistory" in router_index,
        detail="P03 keeps hash history; clean URL migration requires separate ADR.",
    )

    missing_views = [view for view in REQUIRED_VIEWS if f"'{view}'" not in control_labels]
    _check(
        checks,
        root=root,
        rel_path=CONTROL_LABELS,
        id="P03-ALL-LEGACY-VIEWS-KNOWN",
        title="All 17 legacy Control views remain enumerated",
        ok=not missing_views,
        detail=", ".join(missing_views) if missing_views else "all views present",
    )
    missing_in_migration_table = [view for view in REQUIRED_VIEWS if f"| `{view}` |" not in sprint_doc]
    _check(
        checks,
        root=root,
        rel_path=SPRINT_DOC,
        id="P03-MIGRATION-TABLE-COVERS-17-VIEWS",
        title="P03 migration table covers every legacy Control view",
        ok=not missing_in_migration_table,
        detail=", ".join(missing_in_migration_table) if missing_in_migration_table else "all views mapped",
    )

    control_v2_offenders = _control_v2_imports_write_api(root)
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_DIR,
        id="P03-CONTROL-V2-NO-WRITE-API",
        title="Control v2 files do not reference known governance write/reveal/export APIs",
        ok=not control_v2_offenders,
        detail=", ".join(control_v2_offenders) if control_v2_offenders else "no control-v2 files or no offenders",
    )
    _check(
        checks,
        root=root,
        rel_path=CONTROL_ROUTES,
        id="P03-CURRENT-ROUTE-BASELINE",
        title="Current route baseline still maps legacy Control records through CONTROL_ROUTE_RECORDS",
        ok="CONTROL_ROUTE_RECORDS" in core_routes and "CONTROL_VIEW_PATH" in control_routes,
        detail="This is a baseline check; implementation gates will be tightened after control-v2 routes land.",
    )
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_E2E,
        id="P03-CONTROL-V2-E2E-SPEC",
        title="Control v2 has a cold-start Playwright spec for deep link, axe, console, single tab, and scroll",
        ok=all(
            phrase in control_v2_e2e
            for phrase in (
                "AxeBuilder",
                "control-v2-shell",
                "singleTabKey",
                "/control/index.vue",
                "scrollY",
                "consoleFailures",
            )
        ),
        detail="Spec must be run with VITE_CONTROL_V2_ENABLED=true and VANGO_E2E_START_SERVER=1.",
    )

    _p2x_readonly_route_enablement_checks(root, checks, env=env, core_routes=core_routes)

    return _report(root, checks)


def _p2x_readonly_route_enablement_checks(
    root: Path,
    checks: list[Check],
    *,
    env: str,
    core_routes: str,
) -> None:
    """Additive P2x-R0 route-enablement gates (sprint-67).

    These are append-only; they never relax an existing P03 assertion. They keep
    every new route behind a default-off flag, keep platform Operate out of the
    project shell, forbid the legacy mega-view in the new lazy loaders, and record
    the D4 inventory disposition.
    """
    extended_registry = _read_optional(root, CONTROL_V2_EXTENDED_REGISTRY)
    operate_routes = _read_optional(root, CONTROL_V2_OPERATE_ROUTES)
    project_routes = _read_optional(root, CONTROL_V2_PROJECT_ROUTES)
    workspace_portfolio = _read_optional(root, CONTROL_V2_WORKSPACE_PORTFOLIO)
    unsupported_view_removed = not (root / CONTROL_V2_UNSUPPORTED_VIEW).exists()
    operate_flag = _env_value(env, "VITE_CONTROL_V2_OPERATE_ENABLED")

    _check(
        checks,
        root=root,
        rel_path=ENV_PRODUCTION,
        id="P2X-OPERATE-FLAG-DEFAULT-OFF",
        title="Platform Operate flag is absent or explicitly false in production env",
        ok=operate_flag in (None, "", "false", "0", "off"),
        detail=f"VITE_CONTROL_V2_OPERATE_ENABLED={operate_flag!r}",
    )
    _check(
        checks,
        root=root,
        rel_path=CORE_ROUTES,
        id="P2X-OPERATE-NOT-IN-PROJECT-SHELL",
        title="Platform Operate is flag-gated and uses its own OperateShell, not ProjectControlShell",
        ok=(
            "isControlV2OperateEnabled()" in core_routes
            and "buildControlV2OperateRoutes" in core_routes
            and "OperateShell.vue" in operate_routes
            and "ProjectControlShell" not in operate_routes
        ),
        detail="Operate route tree must sit behind the default-off operate flag and must not reuse the project shell.",
    )
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_EXTENDED_REGISTRY,
        id="P2X-EXTENDED-LOADERS-NO-LEGACY",
        title="Extended and operate registries use dynamic imports and never import the legacy mega-view",
        ok=(
            bool(extended_registry)
            and bool(operate_routes)
            and "control/index.vue" not in extended_registry
            and "control/index.vue" not in operate_routes
            and "() => import(" in extended_registry
            and "() => import(" in operate_routes
        ),
        detail="observe/evaluate/release and operate loaders must be dynamic import chunks and must not import control/index.vue.",
    )
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_OPERATE_ROUTES,
        id="P2X-EXTENDED-SINGLE-TAB",
        title="Extended views merge into the control-v2 tab; operate uses its own single tab key",
        ok=(
            "CONTROL_V2_EXTENDED_ROUTE_RECORDS" in project_routes
            and "CONTROL_V2_SINGLE_TAB_KEY" in project_routes
            and "CONTROL_V2_OPERATE_SINGLE_TAB_KEY" in operate_routes
            and "singleTabKey: CONTROL_V2_OPERATE_SINGLE_TAB_KEY" in operate_routes
        ),
        detail="Project extended routes reuse CONTROL_V2_SINGLE_TAB_KEY; operate must not collapse into the same tab.",
    )
    _check(
        checks,
        root=root,
        rel_path=CONTROL_V2_DIR,
        id="P2X-D4-DISPOSITION",
        title="D4 disposition: unsupported view removed, portfolio proof not registered, operate adopts sibling views",
        ok=(
            unsupported_view_removed
            and "P16_WORKSPACE_PORTFOLIO_REGISTERED = false" in workspace_portfolio
            and "PortfolioView.vue" in workspace_portfolio
            and "operate/OverviewView.vue" in operate_routes
            and "operate/FleetAssetsView.vue" in operate_routes
            and "operate/CostQuotaView.vue" in operate_routes
        ),
        detail="UnsupportedReadOnlyView deleted; P16 route kept as unregistered build-proof; sibling operate stubs adopted (no orphans).",
    )
    _check(
        checks,
        root=root,
        rel_path=P2X_E2E,
        id="P2X-E2E-SPEC",
        title="P2x route-enablement Playwright spec covers flag matrix, operate shell, axe, single tab, and truth states",
        ok=all(
            phrase in _read_optional(root, P2X_E2E)
            for phrase in (
                "AxeBuilder",
                "control-v2-operate-shell",
                "superagent-operate-v2",
                "unsupported",
                "forbidden",
                "consoleFailures",
            )
        ),
        detail="Spec must run flag on/off matrix with VITE_CONTROL_V2_ENABLED and VITE_CONTROL_V2_OPERATE_ENABLED.",
    )


def _report(root: Path, checks: list[Check]) -> dict[str, object]:
    check_dicts = [check.as_dict() for check in checks]
    failures = [check for check in check_dicts if check["status"] != "pass"]
    return {
        "schema": SCHEMA,
        "root": str(root),
        "summary": {
            "total_checks": len(check_dicts),
            "failed_checks": len(failures),
            "ok": not failures,
        },
        "checks": check_dicts,
        "failures": failures,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Audit CPv2 P03 Control v2 startup/static requirements.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    parser.add_argument("--check", action="store_true", help="Exit non-zero when any startup audit check fails.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    report = audit_repo(Path(args.root))
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True))
    if args.check and not report["summary"]["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
