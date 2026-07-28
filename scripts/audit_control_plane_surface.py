"""Static, side-effect-free Control Plane execution-surface inventory.

This gate deliberately parses source instead of importing app.gateway.main: importing
the gateway can initialise local persistence. It is a P00 audit input, not an
authorization engine and must not be used to open an action.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "app" / "gateway" / "main.py"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

# Dynamic routes must be explicitly expanded. Adding another dynamic route without
# a family mapping is an audit failure instead of silently treating it as one action.
DYNAMIC_ACTION_FAMILIES = {
    "admin_automation_job_action_ep": "automation.job",
    "admin_automation_webhook_action_ep": "automation.webhook",
    "admin_im_channel_action_ep": "im.channel",
    "admin_im_binding_action_ep": "im.binding",
}

# Updated only through a reviewed P00 inventory refresh. Values are filled after the
# first source extraction rather than derived at import time.
BASELINE_ROUTE_COUNT = 141
BASELINE_ACTION_COUNT = 151
# Reviewed during the v0.0.2 community remediation (2026-07-28).  The
# read-only `/v1/license/status` action remains in the inventory; strict
# workspace authority propagation changes internal execution-surface locations
# without adding writable HTTP actions.
BASELINE_SURFACE_SHA256 = "38bb6426dc7d535291419c33e4cdd5dd4a23d4ba6be8aef5ebd71f72b34b1c81"


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: str
    line: int
    dynamic_actions: tuple[str, ...]
    has_identity_check: bool
    authorization_signals: tuple[str, ...]


@dataclass(frozen=True)
class Action:
    code: str
    method: str
    path: str
    handler: str
    line: int
    write: bool
    auth_subject: str
    current_authorization: str
    scope_review: str
    scope_array_review: str
    permission_catalog_mapping: str
    risk: str
    side_effect: str
    owner: str
    required_controls: str
    default_disposition: str


@dataclass(frozen=True)
class ExecutionSurface:
    kind: str
    name: str
    path: str
    line: int
    notes: str


class SurfaceAuditError(ValueError):
    """Static execution-surface extraction cannot establish a complete inventory."""


def _literal_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _decorated_route(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, str] | None:
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
            continue
        if not isinstance(decorator.func.value, ast.Name) or decorator.func.value.id != "app":
            continue
        if decorator.func.attr not in HTTP_METHODS or not decorator.args:
            continue
        path = _literal_string(decorator.args[0])
        if path is None:
            raise SurfaceAuditError(
                f"{GATEWAY}:{node.lineno}: route path must be a string literal for P00 inventory"
            )
        return decorator.func.attr.upper(), path
    return None


def _string_values(node: ast.AST) -> set[str]:
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        values = {_literal_string(item) for item in node.elts}
        return {value for value in values if value is not None}
    return set()


def _dynamic_actions(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    values: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Compare):
            continue
        operands = [child.left, *child.comparators]
        if len(operands) != 2:
            continue
        left, right = operands
        left_is_action = isinstance(left, ast.Name) and left.id == "action"
        right_is_action = isinstance(right, ast.Name) and right.id == "action"
        if left_is_action:
            values.update(_string_values(right))
        elif right_is_action:
            values.update(_string_values(left))
    return tuple(sorted(values))


def _has_identity_check(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id in {"_identity", "_admin_denied", "_tenant_context"}
        for child in ast.walk(node)
    )


def _authorization_signals(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    signals = {
        child.func.id
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id in {"_identity", "_admin_denied", "_can_use", "_file_permission_denied", "_tenant_context"}
    }
    return tuple(sorted(signals))


def extract_routes_from_source(source: str) -> list[Route]:
    tree = ast.parse(source)
    routes: list[Route] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorated = _decorated_route(node)
        if decorated is None:
            continue
        method, path = decorated
        dynamic = _dynamic_actions(node) if "{action}" in path else ()
        if "{action}" in path:
            if node.name not in DYNAMIC_ACTION_FAMILIES:
                raise SurfaceAuditError(
                    f"{GATEWAY}:{node.lineno}: dynamic route {node.name} lacks a P00 action family mapping"
                )
            if not dynamic:
                raise SurfaceAuditError(
                    f"{GATEWAY}:{node.lineno}: dynamic route {node.name} has no statically extractable action allowlist"
                )
        routes.append(
            Route(
                method=method,
                path=path,
                handler=node.name,
                line=node.lineno,
                dynamic_actions=dynamic,
                has_identity_check=_has_identity_check(node),
                authorization_signals=_authorization_signals(node),
            )
        )
    return sorted(routes, key=lambda item: (item.line, item.method, item.path))


def extract_routes(path: Path = GATEWAY) -> list[Route]:
    return extract_routes_from_source(path.read_text(encoding="utf-8"))


def _normalise_path(path: str) -> str:
    parts: list[str] = []
    for raw in path.strip("/").split("/"):
        if not raw:
            continue
        if raw.startswith("{") and raw.endswith("}"):
            raw = f"by_{raw[1:-1]}"
        raw = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
        parts.append(raw)
    return ".".join(parts) or "root"


def _risk_for(route: Route, action: str | None) -> str:
    lowered = f"{route.path} {route.handler} {action or ''}".lower()
    if "kill-switch" in lowered or "backup" in lowered or "retention/checkpoint" in lowered:
        return "R4_review_required"
    if any(word in lowered for word in ("rollback", "approve", "enable", "disable", "drain", "reload", "delete")):
        return "R3_review_required"
    if route.method in {"POST", "PUT", "PATCH", "DELETE"}:
        return "R2_review_required"
    if any(word in lowered for word in ("events", "evidence", "audit", "export", "download", "inline")):
        return "R1_review_required"
    return "R0_read"


def _scope_review_for(route: Route) -> str:
    if route.path in {"/health", "/ready", "/metrics"}:
        return "deployment_scope_and_exposure_review_required"
    if "/hooks/" in route.path:
        return "inbound_provider_to_tenant_project_resource_review_required"
    if route.path.startswith("/v1/admin/"):
        return "tenant_derived_project_resource_assertion_review_required"
    return "identity_tenant_project_profile_resource_review_required"


def _owner_for(route: Route) -> str:
    path = route.path
    if "/automation/" in path:
        return "薛卫东 (Backend/Security; Automation domain)"
    if "/im/" in path:
        return "薛卫东 (Backend/Security; Enterprise IM domain)"
    if "/rag/" in path or "/knowledge/" in path:
        return "薛卫东 (Backend/Security; RAG domain)"
    if "/memories" in path:
        return "薛卫东 (Backend/Security; Memory domain)"
    if "/mcp/" in path or "/skills/" in path or "/extensions/" in path:
        return "薛卫东 (Backend/Security; Asset Platform domain)"
    if "/backup" in path or "/retention" in path or path in {"/health", "/ready", "/metrics"}:
        return "张静静 (SRE) + 薛卫东 (Security)"
    if "/files" in path or "/file-preview" in path:
        return "薛卫东 (Backend/Security; File Center domain)"
    if "/approvals/" in path:
        return "薛卫东 (Backend/Security; Governance domain)"
    return "薛卫东 (Backend/Security) + 韩莲 (Product)"


def _required_controls(route: Route, risk: str) -> str:
    if route.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return "scope_assertion,capability,redacted_dto,hard_query_budget,negative_tests"
    controls = "scope_assertion,capability,reason_ticket,if_match,idempotency,SoD,audit_intent,effect_journal,negative_tests"
    if risk.startswith("R4"):
        return f"{controls},step_up,quorum_or_break_glass,ttl,tenant_notification,recovery_verification"
    return controls


def actions_for_routes(routes: Iterable[Route]) -> list[Action]:
    actions: list[Action] = []
    for route in routes:
        expanded = route.dynamic_actions or (None,)
        for dynamic_action in expanded:
            if dynamic_action is None:
                code = f"http.{route.method.lower()}.{_normalise_path(route.path)}"
                path = route.path
            else:
                code = f"{DYNAMIC_ACTION_FAMILIES[route.handler]}.{dynamic_action}"
                path = route.path.replace("{action}", dynamic_action)
            write = route.method in {"POST", "PUT", "PATCH", "DELETE"}
            actions.append(
                Action(
                    code=code,
                    method=route.method,
                    path=path,
                    handler=route.handler,
                    line=route.line,
                    write=write,
                    auth_subject="identity_check_detected" if route.has_identity_check else "no_identity_check_detected",
                    current_authorization=",".join(route.authorization_signals) or "no_static_authorization_call_detected",
                    scope_review=_scope_review_for(route),
                    scope_array_review="request_schema_and_service_review_required",
                    permission_catalog_mapping=(
                        "existing_agent_permission_signal_detected; control_plane_action_mapping_review_required"
                        if "_can_use" in route.authorization_signals or "_file_permission_denied" in route.authorization_signals
                        else "control_plane_action_registry_mapping_missing"
                    ),
                    risk=_risk_for(route, dynamic_action),
                    side_effect="potential_persistent_or_external_effect_review_required" if write else "read_only_candidate",
                    owner=_owner_for(route),
                    required_controls=_required_controls(route, _risk_for(route, dynamic_action)),
                    default_disposition="fail_closed_or_unsupported" if write else "read_only_review_required",
                )
            )
    codes = [item.code for item in actions]
    duplicates = sorted({code for code in codes if codes.count(code) > 1})
    if duplicates:
        raise SurfaceAuditError(f"non-unique action code(s): {', '.join(duplicates)}")
    return sorted(actions, key=lambda item: (item.line, item.code))


def extract_execution_surfaces() -> list[ExecutionSurface]:
    targets = [
        (ROOT / "app" / "gateway" / "main.py", "gateway"),
        (ROOT / "app" / "automation", "automation"),
        (ROOT / "app" / "im", "im"),
        (ROOT / "vango_harness" / "tools", "runtime_tools"),
    ]
    surfaces: list[ExecutionSurface] = []
    for target, label in targets:
        paths = [target] if target.is_file() else sorted(target.rglob("*.py"))
        for path in paths:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            relative = path.relative_to(ROOT).as_posix()
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                name = node.name
                lower = name.lower()
                if name == "lifespan":
                    surfaces.append(ExecutionSurface("lifespan", name, relative, node.lineno, "startup/shutdown"))
                elif "ticker" in lower or "scheduler" in lower or "dispatcher" in lower:
                    surfaces.append(ExecutionSurface("scheduler_or_dispatcher", name, relative, node.lineno, label))
                elif "background" in lower or "run_due" in lower:
                    surfaces.append(ExecutionSurface("background_job", name, relative, node.lineno, label))
                if any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "asyncio"
                    and call.func.attr == "create_task"
                    for call in ast.walk(node)
                ):
                    surfaces.append(ExecutionSurface("asyncio_task", name, relative, node.lineno, label))
    cli_paths = [
        *sorted((ROOT / "scripts").glob("*.py")),
        *sorted((ROOT / "app" / "projects").rglob("*.py")),
    ]
    for path in cli_paths:
        source = path.read_text(encoding="utf-8")
        if "argparse.ArgumentParser" not in source:
            continue
        lower = path.name.lower()
        kind = "cli"
        if "migration" in lower:
            kind = "migration_cli"
        elif "backup" in lower or "restore" in lower:
            kind = "backup_restore_cli"
        surfaces.append(ExecutionSurface(kind, path.stem, path.relative_to(ROOT).as_posix(), 1, "argparse entrypoint"))
    return sorted(surfaces, key=lambda item: (item.path, item.line, item.kind, item.name))


def surface_document(routes: list[Route], actions: list[Action], surfaces: list[ExecutionSurface]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "gateway": GATEWAY.relative_to(ROOT).as_posix(),
        "route_count": len(routes),
        "action_count": len(actions),
        "writable_action_count": sum(action.write for action in actions),
        "routes": [asdict(route) for route in routes],
        "actions": [asdict(action) for action in actions],
        "execution_surfaces": [asdict(surface) for surface in surfaces],
    }


def surface_digest(document: dict[str, object]) -> str:
    stable = {
        "routes": document["routes"],
        "actions": document["actions"],
        "execution_surfaces": document["execution_surfaces"],
    }
    payload = json.dumps(stable, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def check_baseline(document: dict[str, object]) -> list[str]:
    errors: list[str] = []
    digest = surface_digest(document)
    if BASELINE_ROUTE_COUNT <= 0 or BASELINE_ACTION_COUNT <= 0 or not BASELINE_SURFACE_SHA256:
        errors.append("P00 baseline constants are not initialised")
        return errors
    if document["route_count"] != BASELINE_ROUTE_COUNT:
        errors.append(f"route count drift: expected {BASELINE_ROUTE_COUNT}, got {document['route_count']}")
    if document["action_count"] != BASELINE_ACTION_COUNT:
        errors.append(f"action count drift: expected {BASELINE_ACTION_COUNT}, got {document['action_count']}")
    if digest != BASELINE_SURFACE_SHA256:
        errors.append(f"execution-surface drift: expected {BASELINE_SURFACE_SHA256}, got {digest}")
    return errors


def build_document() -> dict[str, object]:
    routes = extract_routes()
    return surface_document(routes, actions_for_routes(routes), extract_execution_surfaces())


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract the side-effect-free P00 Control Plane surface inventory.")
    parser.add_argument("--check", action="store_true", help="fail when the reviewed baseline has drifted")
    parser.add_argument("--json", action="store_true", help="emit the complete inventory JSON")
    args = parser.parse_args()
    try:
        document = build_document()
    except (OSError, SyntaxError, SurfaceAuditError) as exc:
        print(f"P00 surface audit failed: {exc}", file=sys.stderr)
        return 2
    digest = surface_digest(document)
    summary = {
        "route_count": document["route_count"],
        "action_count": document["action_count"],
        "writable_action_count": document["writable_action_count"],
        "execution_surface_count": len(document["execution_surfaces"]),
        "surface_sha256": digest,
    }
    if args.json:
        print(json.dumps(document | {"surface_sha256": digest}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    if args.check:
        errors = check_baseline(document)
        if errors:
            print("P00 drift gate failed:", *errors, sep="\n- ", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
