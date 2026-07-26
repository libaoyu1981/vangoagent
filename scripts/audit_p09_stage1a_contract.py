"""Side-effect-free P09 Stage 1a ADR/OpenAPI contract gate.

This script validates only design artifacts. It deliberately does not import the
gateway or any repository implementation, because P09 must not change runtime
behavior or initialize local persistence.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
ADR_DECISION_LOG = ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-adr-decision-log-2026-07-12.md"
OBJECT_SCOPE_CONTRACT = (
    ROOT / "docs" / "security" / "superagent-control-plane-v2-p09-stage1a-object-scope-contract-2026-07-12.md"
)
SPRINT_DOC = ROOT / "docs" / "sprints" / "sprint-44-cpv2-p09-stage1a-contract-freeze.md"
OPENAPI_SKELETON = ROOT / "docs" / "openapi" / "superagent-control-plane-v2-stage1a.yaml"

A_DECISIONS = tuple(f"A-{idx:02d}" for idx in range(1, 9))
APPROVED_STATUS = "approved_for_implementation"
P10_APPROVED_A_DECISIONS = {"A-01", "A-02", "A-04"}
P10_APPROVED_B_DECISIONS = {"B-01"}
B_DECISION_STATUS = {
    "B-01": APPROVED_STATUS,
    "B-02": "blocked_pending_data_classification_signoff",
    # These decisions were subsequently signed for non-production proof scope.
    # Production backend, online evaluation and capacity commitments remain
    # separately gated by their owning batches.
    "B-03": APPROVED_STATUS,
    "B-04": APPROVED_STATUS,
    "B-05": "reserved_for_p25",
    "B-06": APPROVED_STATUS,
    "B-07": APPROVED_STATUS,
    "B-08": APPROVED_STATUS,
}
B_LIMITED_SCOPE_TERMS = {
    "B-03": ("non-production", "no production backend write", "production double-send"),
    "B-04": ("schema", "no online judge", "P24"),
    "B-08": ("non-production benchmark", "not production capacity commitments"),
}
P09_SIGNOFF_MARKERS = (
    "approved_for_p10_input",
    "P09 结论：批准 P10 准入",
    "记录人：libaoyu",
)
THREAT_IDS = tuple(f"THR-{idx:02d}" for idx in range(1, 10))
REQUIRED_IDENTITY_TERMS = (
    "subject_id",
    "subject_type",
    "tenant_memberships",
    "project_memberships",
    "roles",
    "capabilities",
    "authn_assurance",
    "session_id",
    "issued_at",
    "expires_at",
    "impersonation_chain",
    "revocation_max_lag_seconds",
    "credential_ref",
    "service account",
    "single-tenant config fallback",
    "claim + membership",
    "fail-close",
)
REQUIRED_OBJECT_SCOPE_TERMS = (
    "ResourceScope",
    "VersionSelector",
    "QueryContext",
    "environment_mode",
    "canonical API path",
    "hash history",
    "/v2/tenants/{tenant_id}/projects/{project_id}",
    "stable action code",
    "command suffix",
    "RFC7807",
    "display_key",
    "legacy_project_key",
    "project_id",
    "profile_key",
    "agent_id",
    "bootstrap_revision_id",
    "thread",
    "session",
    "run",
    "trace",
    "span",
    "Approval",
    "Operation",
    "UsageFact",
    "P10",
    "P11",
    "P12",
    "P13",
    "P14",
    "P15",
)
REQUIRED_SCHEMAS = {
    "ResourceScope",
    "VersionSelector",
    "QueryContext",
    "ResourceDto",
    "ProjectDto",
    "CursorPage",
    "ProjectListResponse",
    "OverviewResponse",
    "RunListResponse",
    "RunEventListResponse",
    "CommandRequest",
    "CreateRevisionRequest",
    "RevealRequest",
    "OperationResponse",
    "PublicContentDto",
    "RedactedContentDto",
    "Problem",
}
REQUIRED_PROBLEM_CODES = {
    "ENVIRONMENT_REQUIRED",
    "ENVIRONMENT_NOT_APPLICABLE",
    "VERSION_SELECTOR_CONFLICT",
    "IDEMPOTENCY_KEY_REUSED",
    "IDEMPOTENCY_IN_PROGRESS",
    "OPERATION_RECONCILIATION_REQUIRED",
    "SCOPE_FORBIDDEN",
    "NOT_AUTHORIZED",
    "UNSUPPORTED",
    "INTEGRITY_ERROR",
}
ALLOWED_SCOPE_LEVELS = {"platform", "tenant", "project", "agent"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
MUTATING_METHODS = {"post", "put", "patch", "delete"}
CANONICAL_PREFIXES = ("/v2/platform", "/v2/tenants/{tenant_id}")


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _read_required_text(path: Path, errors: list[str]) -> str:
    if not path.exists():
        errors.append(f"missing required artifact: {_rel(path)}")
        return ""
    return path.read_text(encoding="utf-8")


def _contains_casefold(text: str, needle: str) -> bool:
    return needle.casefold() in text.casefold()


def _decision_row(text: str, decision_id: str) -> str:
    pattern = re.compile(rf"^\|\s*{re.escape(decision_id)}(?:\s|\|).*", re.MULTILINE)
    match = pattern.search(text)
    return match.group(0) if match else ""


def _decision_status_tokens(row: str) -> set[str]:
    """Return exact code-formatted cells/tokens from one decision table row."""

    return {match.group(1).strip() for match in re.finditer(r"`([^`\n]+)`", row)}


def _walk(value: Any, path: str = "$") -> Iterable[tuple[str, Any]]:
    yield path, value
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield from _walk(child, f"{path}.{key}")
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            yield from _walk(child, f"{path}[{idx}]")


def _normalise_ref(ref: str) -> str | None:
    prefix = "#/components/schemas/"
    if ref.startswith(prefix):
        return ref[len(prefix) :]
    return None


def _resolve_schema(schema: Any, components: Mapping[str, Any], seen: set[str] | None = None) -> Any:
    if not isinstance(schema, Mapping):
        return schema
    seen = set() if seen is None else seen
    ref = schema.get("$ref")
    if isinstance(ref, str):
        name = _normalise_ref(ref)
        if name and name in components and name not in seen:
            seen.add(name)
            return _resolve_schema(components[name], components, seen)
    return schema


def _iter_schema_nodes(schema: Any, components: Mapping[str, Any], path: str = "$") -> Iterable[tuple[str, Any]]:
    schema = _resolve_schema(schema, components)
    yield path, schema
    if isinstance(schema, Mapping):
        for key, child in schema.items():
            if key == "$ref":
                resolved = _resolve_schema(schema, components)
                if resolved is not schema:
                    yield from _iter_schema_nodes(resolved, components, path)
                continue
            if isinstance(child, (Mapping, list)):
                yield from _iter_schema_nodes(child, components, f"{path}.{key}")
    elif isinstance(schema, list):
        for idx, child in enumerate(schema):
            yield from _iter_schema_nodes(child, components, f"{path}[{idx}]")


def _operation_items(openapi_doc: Mapping[str, Any]) -> Iterable[tuple[str, str, Mapping[str, Any]]]:
    paths = openapi_doc.get("paths") or {}
    if not isinstance(paths, Mapping):
        return
    for path, path_item in paths.items():
        if not isinstance(path_item, Mapping):
            continue
        for method, operation in path_item.items():
            if method not in HTTP_METHODS or not isinstance(operation, Mapping):
                continue
            yield str(path), str(method), operation


def _kebab_from_last_action_segment(action_code: str) -> str:
    return action_code.rsplit(".", 1)[-1].replace("_", "-")


def _collect_enums(value: Any) -> set[str]:
    enums: set[str] = set()
    for _, node in _walk(value):
        if isinstance(node, Mapping) and isinstance(node.get("enum"), list):
            enums.update(str(item) for item in node["enum"])
    return enums


def audit_decision_log(text: str) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {
        "a_decisions": {},
        "b_decisions": {},
    }
    if "workspace_id" not in text:
        errors.append("ADR decision log must explicitly freeze the no-workspace_id constraint")
    for decision_id in A_DECISIONS:
        row = _decision_row(text, decision_id)
        present = bool(row)
        expected_status = (
            APPROVED_STATUS if decision_id in P10_APPROVED_A_DECISIONS else "candidate_not_approved_for_implementation"
        )
        status_present = present and expected_status in _decision_status_tokens(row)
        stats["a_decisions"][decision_id] = (
            expected_status if status_present else "missing_or_unapproved"
        )
        if not present:
            errors.append(f"missing {decision_id} row in ADR decision log")
        elif not status_present:
            errors.append(f"{decision_id} must be recorded as {expected_status}")
    for decision_id, status in B_DECISION_STATUS.items():
        row = _decision_row(text, decision_id)
        present = bool(row)
        status_present = present and status in _decision_status_tokens(row)
        stats["b_decisions"][decision_id] = status if present and status_present else "missing_or_unfrozen"
        if not present:
            errors.append(f"missing {decision_id} row in ADR decision log")
        elif not status_present:
            errors.append(f"{decision_id} must be recorded as {status}")
        if present and decision_id in B_LIMITED_SCOPE_TERMS:
            missing_scope = [
                term for term in B_LIMITED_SCOPE_TERMS[decision_id] if not _contains_casefold(row, term)
            ]
            if missing_scope:
                errors.append(
                    f"{decision_id} limited non-production approval scope missing terms: {', '.join(missing_scope)}"
                )
    for term in REQUIRED_IDENTITY_TERMS:
        if not _contains_casefold(text, term):
            errors.append(f"Identity Contract missing term: {term}")
    for threat_id in THREAT_IDS:
        if threat_id not in text:
            errors.append(f"Threat mapping missing {threat_id}")
    if not all(marker in text for marker in P09_SIGNOFF_MARKERS):
        errors.append("ADR decision log missing P09 approved_for_p10_input sign-off markers")
    return errors, warnings, stats


def audit_object_scope_contract(text: str) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {}
    if "workspace_id" not in text:
        errors.append("Object/scope contract must explicitly freeze the no-workspace_id constraint")
    if "/v2/resources/{id}" not in text:
        errors.append("Object/scope contract must explicitly forbid polymorphic /v2/resources/{id}")
    for term in REQUIRED_OBJECT_SCOPE_TERMS:
        if not _contains_casefold(text, term):
            errors.append(f"Object/scope contract missing term: {term}")
    for batch in ("P10", "P11", "P12", "P13", "P14", "P15"):
        stats[f"{batch.lower()}_mentioned"] = batch in text
    return errors, warnings, stats


def load_openapi_doc(path: Path = OPENAPI_SKELETON) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def audit_openapi_document(openapi_doc: Mapping[str, Any], raw_text: str = "") -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {
        "path_count": 0,
        "schema_count": 0,
        "operation_count": 0,
        "action_code_count": 0,
    }
    if not str(openapi_doc.get("openapi", "")).startswith("3.1"):
        errors.append("OpenAPI skeleton must use OpenAPI 3.1.x")
    if "workspace_id" in raw_text or any("workspace_id" in str(node) for _, node in _walk(openapi_doc)):
        errors.append("OpenAPI skeleton must not contain workspace_id")
    paths = openapi_doc.get("paths")
    if not isinstance(paths, Mapping) or not paths:
        errors.append("OpenAPI skeleton must contain paths")
        paths = {}
    stats["path_count"] = len(paths)
    for path in paths:
        if "/v2/resources/{id}" in path or "/resources/{id}" in path:
            errors.append(f"OpenAPI path is forbidden polymorphic resource path: {path}")
        if not any(str(path).startswith(prefix) for prefix in CANONICAL_PREFIXES):
            errors.append(f"OpenAPI path must use canonical v2 root: {path}")
        if str(path).startswith("/v2/tenants/{tenant_id}/") and path != "/v2/tenants/{tenant_id}/projects":
            if "/projects/{project_id}" not in str(path):
                errors.append(f"project resource path must include canonical project segment: {path}")
    components = openapi_doc.get("components") or {}
    schemas = components.get("schemas") or {}
    if not isinstance(schemas, Mapping):
        errors.append("OpenAPI components.schemas must be an object")
        schemas = {}
    stats["schema_count"] = len(schemas)
    missing_schemas = REQUIRED_SCHEMAS.difference(schemas)
    if missing_schemas:
        errors.append(f"OpenAPI missing required schemas: {', '.join(sorted(missing_schemas))}")
    enums = _collect_enums(openapi_doc)
    missing_problem_codes = REQUIRED_PROBLEM_CODES.difference(enums)
    if missing_problem_codes:
        errors.append(f"OpenAPI Problem enum missing codes: {', '.join(sorted(missing_problem_codes))}")
    operation_ids: list[str] = []
    action_codes: list[str] = []
    commands: list[str] = []
    for path, method, operation in _operation_items(openapi_doc):
        stats["operation_count"] += 1
        operation_id = operation.get("operationId")
        if not isinstance(operation_id, str) or not operation_id:
            errors.append(f"{method.upper()} {path} missing operationId")
        else:
            operation_ids.append(operation_id)
        if "responses" not in operation:
            errors.append(f"{method.upper()} {path} missing responses")
        scope_level = operation.get("x-vango-scope-level")
        if scope_level not in ALLOWED_SCOPE_LEVELS:
            errors.append(f"{method.upper()} {path} missing/invalid x-vango-scope-level")
        if method in MUTATING_METHODS:
            action_code = operation.get("x-vango-action-code")
            command = operation.get("x-vango-command")
            if not isinstance(action_code, str) or not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", action_code):
                errors.append(f"{method.upper()} {path} missing stable dot x-vango-action-code")
            else:
                action_codes.append(action_code)
            if not isinstance(command, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", command):
                errors.append(f"{method.upper()} {path} missing kebab x-vango-command")
            else:
                commands.append(command)
                if ":" in path:
                    if not path.endswith(f":{command}"):
                        errors.append(f"{method.upper()} {path} command suffix must match x-vango-command={command}")
                elif command != "create":
                    expected = _kebab_from_last_action_segment(action_code) if isinstance(action_code, str) else "<unknown>"
                    errors.append(
                        f"{method.upper()} {path} collection mutation without command suffix must be create, got {command}; "
                        f"last action segment would be {expected}"
                    )
        request_body = operation.get("requestBody")
        if isinstance(request_body, Mapping):
            content = request_body.get("content") or {}
            if isinstance(content, Mapping):
                for media_type, media in content.items():
                    if not isinstance(media, Mapping):
                        continue
                    schema = media.get("schema")
                    for schema_path, node in _iter_schema_nodes(schema, schemas, f"{method.upper()} {path} {media_type}"):
                        if isinstance(node, Mapping):
                            properties = node.get("properties")
                            if isinstance(properties, Mapping) and "resource_scope" in properties:
                                errors.append(
                                    f"{schema_path} contains request body resource_scope; scope must come from path/identity"
                                )
    duplicate_operation_ids = sorted({item for item in operation_ids if operation_ids.count(item) > 1})
    duplicate_action_codes = sorted({item for item in action_codes if action_codes.count(item) > 1})
    duplicate_commands = sorted({item for item in commands if commands.count(item) > 1})
    if duplicate_operation_ids:
        errors.append(f"OpenAPI duplicate operationId values: {', '.join(duplicate_operation_ids)}")
    if duplicate_action_codes:
        errors.append(f"OpenAPI duplicate action codes: {', '.join(duplicate_action_codes)}")
    if duplicate_commands:
        errors.append(f"OpenAPI duplicate command suffixes: {', '.join(duplicate_commands)}")
    stats["action_code_count"] = len(action_codes)
    return errors, warnings, stats


def audit_sprint_doc(text: str) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {}
    required = (
        "pilot_ready=conditional_owner_review_required",
        "approved_for_p10_input",
        "P10 Identity/Scope/Capability",
        "P11 Cursor/Repository",
        "P12 Operation/Outbox/Audit/Effect",
        "P13 Environment/Binding",
        "P14 Registry/Migration",
        "P15 OpenAPI/client adapter",
    )
    for term in required:
        if term not in text:
            errors.append(f"Sprint P09 doc missing required admission/gate term: {term}")
    if "pending" in text:
        warnings.append("Sprint P09 doc still contains pending gate results")
    return errors, warnings, stats


def audit_repo() -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, Any]] = []
    decision_text = _read_required_text(ADR_DECISION_LOG, errors)
    scope_text = _read_required_text(OBJECT_SCOPE_CONTRACT, errors)
    sprint_text = _read_required_text(SPRINT_DOC, errors)
    openapi_text = _read_required_text(OPENAPI_SKELETON, errors)

    decision_errors, decision_warnings, decision_stats = audit_decision_log(decision_text)
    checks.append({"id": "P09-ADR-DECISIONS", "errors": decision_errors, "warnings": decision_warnings, "stats": decision_stats})
    errors.extend(decision_errors)
    warnings.extend(decision_warnings)

    scope_errors, scope_warnings, scope_stats = audit_object_scope_contract(scope_text)
    checks.append({"id": "P09-OBJECT-SCOPE", "errors": scope_errors, "warnings": scope_warnings, "stats": scope_stats})
    errors.extend(scope_errors)
    warnings.extend(scope_warnings)

    sprint_errors, sprint_warnings, sprint_stats = audit_sprint_doc(sprint_text)
    checks.append({"id": "P09-SPRINT-DOC", "errors": sprint_errors, "warnings": sprint_warnings, "stats": sprint_stats})
    errors.extend(sprint_errors)
    warnings.extend(sprint_warnings)

    openapi_doc: dict[str, Any] = {}
    if openapi_text:
        try:
            loaded = yaml.safe_load(openapi_text)
            if isinstance(loaded, Mapping):
                openapi_doc = dict(loaded)
            else:
                errors.append("OpenAPI skeleton root must be an object")
        except yaml.YAMLError as exc:
            errors.append(f"OpenAPI skeleton YAML parse failed: {exc}")
    openapi_errors, openapi_warnings, openapi_stats = audit_openapi_document(openapi_doc, openapi_text) if openapi_doc else ([], [], {})
    checks.append({"id": "P09-OPENAPI-SKELETON", "errors": openapi_errors, "warnings": openapi_warnings, "stats": openapi_stats})
    errors.extend(openapi_errors)
    warnings.extend(openapi_warnings)

    summary = {
        "ok": not errors,
        "decision_count": len(A_DECISIONS) + len(B_DECISION_STATUS),
        "openapi_path_count": openapi_stats.get("path_count", 0),
        "schema_count": openapi_stats.get("schema_count", 0),
        "workspace_id_allowed": False,
        "implementation_approved": (
            all(
                decision_stats.get("a_decisions", {}).get(decision_id) == APPROVED_STATUS
                for decision_id in P10_APPROVED_A_DECISIONS
            )
            and all(
                decision_stats.get("b_decisions", {}).get(decision_id) == APPROVED_STATUS
                for decision_id in P10_APPROVED_B_DECISIONS
            )
            and all(marker in sprint_text for marker in P09_SIGNOFF_MARKERS)
        ),
        "p10_admission": (
            "approved_for_p10_input"
            if (
                all(
                    decision_stats.get("a_decisions", {}).get(decision_id) == APPROVED_STATUS
                    for decision_id in P10_APPROVED_A_DECISIONS
                )
                and all(
                    decision_stats.get("b_decisions", {}).get(decision_id) == APPROVED_STATUS
                    for decision_id in P10_APPROVED_B_DECISIONS
                )
                and all(marker in sprint_text for marker in P09_SIGNOFF_MARKERS)
            )
            else "owner_review_required"
        ),
        "p11_p15_admission": "design_only_until_p10_p14_signed",
        "errors": len(errors),
        "warnings": len(warnings),
    }
    return {
        "summary": summary,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def clone_openapi_with_path(openapi_doc: Mapping[str, Any], path: str, path_item: Mapping[str, Any]) -> dict[str, Any]:
    """Test helper: return a deep-copied OpenAPI document with one extra path."""

    cloned = copy.deepcopy(dict(openapi_doc))
    cloned.setdefault("paths", {})[path] = copy.deepcopy(dict(path_item))
    return cloned


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate P09 Stage 1a design contract artifacts.")
    parser.add_argument("--check", action="store_true", help="exit non-zero when P09 contract validation fails")
    parser.add_argument("--json", action="store_true", help="emit full JSON report")
    args = parser.parse_args()
    report = audit_repo()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, sort_keys=True))
        if report["errors"]:
            print("P09 contract gate failed:", *report["errors"], sep="\n- ", file=sys.stderr)
    if args.check and report["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
