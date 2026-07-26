from __future__ import annotations

import hashlib
import json
import difflib
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .installer import (
    MAX_TOTAL_SIZE,
    install_skill_from_archive,
    is_symlink_member,
    is_unsafe_member,
    normalize_skill_markdown,
    select_skill_archive_root,
)
from .parser import Skill, parse_skill_md_relaxed
from .signing import archive_file_hashes, verify_archive_signature

BLOCKED_EXECUTABLE_SUFFIXES = {".dll", ".exe", ".msi", ".scr"}
REVIEW_EXECUTABLE_SUFFIXES = {".bat", ".cmd", ".ps1", ".sh"}
FORBIDDEN_SUFFIXES = BLOCKED_EXECUTABLE_SUFFIXES | REVIEW_EXECUTABLE_SUFFIXES
DEPENDENCY_FILES = {"package.json", "pyproject.toml", "requirements.txt", "requirements-dev.txt", "uv.lock"}
STATIC_PATTERNS = {
    "subprocess": ("process_spawn", "high", "block"),
    "eval(": ("dynamic_eval", "high", "block"),
    "exec(": ("dynamic_exec", "high", "block"),
    "__import__": ("dynamic_import", "high", "review"),
    "getattr(os": ("obfuscated_os_access", "high", "review"),
    "os.environ": ("secret_environment_access", "medium", "review"),
    "socket.": ("raw_socket_access", "medium", "review"),
    "requests.": ("external_http_client", "medium", "review"),
    "httpx.": ("external_http_client", "medium", "review"),
    "urllib.request": ("external_http_client", "medium", "review"),
    "ignore previous instructions": ("prompt_injection_phrase", "medium", "review"),
    "system prompt": ("prompt_injection_phrase", "medium", "review"),
}


@dataclass
class SkillProposal:
    proposal_id: str
    filename: str
    archive_path: str
    sha256: str
    status: str
    requested_by: str
    reason: str = ""
    overwrite: bool = False
    skill_name: str = ""
    version: str = ""
    project: str = ""
    manifest: dict[str, Any] = field(default_factory=dict)
    install_options: dict[str, Any] = field(default_factory=dict)
    scan: dict[str, Any] = field(default_factory=dict)
    file_hashes: list[dict[str, Any]] = field(default_factory=list)
    rollback_path: str = ""
    install_evidence: dict[str, Any] = field(default_factory=dict)
    installed_skill: str = ""
    approved_by: str = ""
    quarantined_by: str = ""
    rejected_by: str = ""
    rolled_back_by: str = ""
    created_at: int = field(default_factory=lambda: int(time.time()))
    updated_at: int = field(default_factory=lambda: int(time.time()))

    def safe_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("archive_path", None)
        data["archive_retained"] = bool(self.archive_path)
        data["content_included"] = False
        data["secret_included"] = False
        return data


class SkillSupplyChainStore:
    def __init__(self, *, state_file: str | Path, archive_dir: str | Path, policy: dict[str, Any] | None = None):
        self.state_file = Path(state_file)
        self.archive_dir = Path(archive_dir)
        self.policy = dict(policy or {})
        self._proposals: dict[str, SkillProposal] = {}
        self._load()

    @classmethod
    def from_config(cls, cfg: dict[str, Any], root: str | Path) -> "SkillSupplyChainStore":
        root_path = Path(root)
        raw = ((cfg.get("skills") or {}).get("supply_chain") or {}) if isinstance(cfg, dict) else {}
        state_file = root_path / str(raw.get("state_file") or "data/skill_supply_chain_state.json")
        archive_dir = root_path / str(raw.get("archive_dir") or "data/skill_supply_chain_proposals")
        return cls(state_file=state_file, archive_dir=archive_dir, policy=raw.get("policy") or raw)

    def status(self) -> dict[str, Any]:
        rows = self.list()
        return {
            "schema_version": "p1-7.skill_supply_chain.v1",
            "proposal_count": len(rows),
            "pending_review": sum(1 for item in rows if item["status"] == "pending_review"),
            "approved": sum(1 for item in rows if item["status"] == "approved"),
            "installed": sum(1 for item in rows if item["status"] == "installed"),
            "quarantined": sum(1 for item in rows if item["status"] == "quarantined"),
            "rejected": sum(1 for item in rows if item["status"] == "rejected"),
            "rolled_back": sum(1 for item in rows if item["status"] == "rolled_back"),
            "community_auto_install_open": False,
            "auto_skill_learning_open": False,
            "requires_proposal_approval": True,
            "state_file": self.state_file.name,
            "signature_policy": self._signature_policy(),
            "scanner": {
                "schema_version": "p1h-5.skill-static-scan.v1",
                "severity_context_enabled": True,
                "high_severity_blocks_install": True,
            },
        }

    def list(self) -> list[dict[str, Any]]:
        return [item.safe_dict() for item in sorted(self._proposals.values(), key=lambda row: row.created_at, reverse=True)]

    def get(self, proposal_id: str) -> SkillProposal | None:
        return self._proposals.get(proposal_id)

    def propose(
        self,
        archive_path: str | Path,
        *,
        filename: str,
        actor: str,
        reason: str = "",
        overwrite: bool = False,
        install_options: dict[str, Any] | None = None,
    ) -> SkillProposal:
        archive = Path(archive_path)
        content = archive.read_bytes()
        sha256 = hashlib.sha256(content).hexdigest()
        proposal_id = f"skill-{sha256[:16]}"
        scan = scan_skill_archive(
            archive,
            sha256=sha256,
            require_signature=self._signature_policy()["require_signature"],
            trusted_public_keys=self._trusted_public_keys(),
            install_options=install_options,
            scan_policy=self.policy,
        )
        manifest = dict(scan.get("manifest") or {})
        status = "quarantined" if scan.get("blockers") else "pending_review"
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        stored = self.archive_dir / f"{proposal_id}.skill"
        stored.write_bytes(content)
        proposal = SkillProposal(
            proposal_id=proposal_id,
            filename=filename,
            archive_path=str(stored),
            sha256=sha256,
            status=status,
            requested_by=actor,
            reason=reason,
            overwrite=overwrite,
            install_options=dict(install_options or {}),
            skill_name=str(manifest.get("name") or ""),
            version=str(manifest.get("version") or ""),
            project=str(manifest.get("project") or ""),
            manifest=manifest,
            scan=scan,
            file_hashes=list(scan.get("file_hashes") or []),
        )
        self._proposals[proposal_id] = proposal
        self._save()
        return proposal

    def diff(self, proposal_id: str, current: dict[str, Any] | None = None) -> dict[str, Any]:
        proposal = self._require(proposal_id)
        current = dict(current or {})
        manifest = dict(proposal.manifest or {})
        changed = sorted({*current.keys(), *manifest.keys()})
        archive_diff = _archive_diff(
            proposal.archive_path,
            current_path=str(current.get("_absolute_path") or current.get("path") or ""),
            install_options=proposal.install_options,
        )
        return {
            "proposal_id": proposal_id,
            "skill_name": proposal.skill_name,
            "current_present": bool(current),
            "proposed_sha256": proposal.sha256,
            "content_included": False,
            "file_hashes": archive_diff["file_hashes"],
            "file_changes": archive_diff["file_changes"],
            "skill_md_unified_diff": archive_diff["skill_md_unified_diff"],
            "diff_truncated": archive_diff["diff_truncated"],
            "fields": [
                {
                    "field": key,
                    "current": _safe_value(current.get(key)),
                    "proposed": _safe_value(manifest.get(key)),
                    "changed": current.get(key) != manifest.get(key),
                }
                for key in changed
                if key in {"name", "version", "project", "scope", "risk_level", "sandbox_profile", "network_access", "requires_approval"}
            ],
            "scan": proposal.scan,
        }

    def approve_and_install(
        self,
        proposal_id: str,
        *,
        dest_root: str,
        protected_names: set[str] | None,
        actor: str,
        reason: str = "",
    ) -> Skill:
        proposal = self._require(proposal_id)
        if proposal.status not in {"pending_review", "approved"}:
            raise ValueError(f"proposal is not approvable: {proposal.status}")
        if proposal.scan.get("blockers"):
            raise ValueError("proposal scan has blockers")
        skill = install_skill_from_archive(
            proposal.archive_path,
            dest_root,
            overwrite=proposal.overwrite,
            protected_names=protected_names,
            backup_root=str(self.archive_dir / "rollbacks" / proposal.proposal_id),
            install_options=proposal.install_options,
        )
        proposal.status = "installed"
        proposal.approved_by = actor
        proposal.reason = reason or proposal.reason
        proposal.installed_skill = skill.name
        proposal.rollback_path = str((skill.security or {}).get("_install_backup_path") or "")
        proposal.install_evidence = dict((skill.security or {}).get("_install_evidence") or {})
        proposal.updated_at = int(time.time())
        self._save()
        return skill

    def quarantine(self, proposal_id: str, *, actor: str, reason: str = "") -> SkillProposal:
        proposal = self._require(proposal_id)
        proposal.status = "quarantined"
        proposal.quarantined_by = actor
        proposal.reason = reason or proposal.reason
        proposal.updated_at = int(time.time())
        self._save()
        return proposal

    def reject(self, proposal_id: str, *, actor: str, reason: str = "") -> SkillProposal:
        proposal = self._require(proposal_id)
        proposal.status = "rejected"
        proposal.rejected_by = actor
        proposal.reason = reason or proposal.reason
        proposal.updated_at = int(time.time())
        self._save()
        return proposal

    def rollback(self, proposal_id: str, *, custom_dir: str | Path, actor: str, reason: str = "") -> SkillProposal:
        proposal = self._require(proposal_id)
        if proposal.installed_skill:
            target = (Path(custom_dir) / proposal.installed_skill).resolve()
            base = Path(custom_dir).resolve()
            if target == base or base not in target.parents:
                raise ValueError("rollback target escapes custom dir")
            backup = Path(proposal.rollback_path).resolve() if proposal.rollback_path else None
            if backup and backup.exists() and backup.is_dir():
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(backup, target)
                proposal.install_evidence["rollback_restored_previous"] = True
            else:
                shutil.rmtree(target, ignore_errors=True)
                proposal.install_evidence["rollback_removed_install"] = True
        proposal.status = "rolled_back"
        proposal.rolled_back_by = actor
        proposal.reason = reason or proposal.reason
        proposal.updated_at = int(time.time())
        self._save()
        return proposal

    def cleanup_quarantine(self, *, max_age_seconds: int = 7 * 24 * 3600, max_items: int = 100) -> dict[str, Any]:
        now = int(time.time())
        candidates = [
            item for item in sorted(self._proposals.values(), key=lambda row: row.updated_at)
            if item.status in {"quarantined", "rejected", "rolled_back"}
        ]
        removed: list[dict[str, Any]] = []
        retained = 0
        for item in candidates:
            age = now - int(item.updated_at or item.created_at)
            should_remove = age >= max_age_seconds or retained >= max_items
            if should_remove and item.archive_path:
                path = Path(item.archive_path)
                if path.exists():
                    path.unlink()
                removed.append({"proposal_id": item.proposal_id, "status": item.status, "archive_removed": True})
                item.archive_path = ""
                item.updated_at = now
            else:
                retained += 1
        if removed:
            self._save()
        return {
            "schema_version": "p1h-5.skill-quarantine-cleanup.v1",
            "removed_count": len(removed),
            "retained_count": retained,
            "removed": removed,
            "content_included": False,
            "secret_included": False,
        }

    def _signature_policy(self) -> dict[str, Any]:
        return {
            "require_signature": bool(self.policy.get("require_signature", False)),
            "trusted_key_count": len(self._trusted_public_keys()),
            "unsigned_default_action": "block" if self.policy.get("require_signature") else "warn",
            "algorithm": "ed25519",
        }

    def _trusted_public_keys(self) -> dict[str, str]:
        keys = self.policy.get("trusted_public_keys") or {}
        if isinstance(keys, dict):
            return {str(k): str(v) for k, v in keys.items()}
        if isinstance(keys, list):
            parsed: dict[str, str] = {}
            for item in keys:
                if isinstance(item, dict) and item.get("key_id") and item.get("public_key"):
                    parsed[str(item["key_id"])] = str(item["public_key"])
            return parsed
        return {}

    def _require(self, proposal_id: str) -> SkillProposal:
        proposal = self.get(proposal_id)
        if proposal is None:
            raise ValueError(f"unknown proposal: {proposal_id}")
        return proposal

    def _load(self) -> None:
        if not self.state_file.exists():
            return
        data = json.loads(self.state_file.read_text(encoding="utf-8") or "{}")
        for item in data.get("proposals") or []:
            proposal = SkillProposal(**item)
            self._proposals[proposal.proposal_id] = proposal

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        data = {"proposals": [asdict(item) for item in self._proposals.values()]}
        self.state_file.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def scan_skill_archive(
    archive_path: str | Path,
    *,
    sha256: str | None = None,
    require_signature: bool = False,
    trusted_public_keys: dict[str, str] | None = None,
    install_options: dict[str, Any] | None = None,
    scan_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    dependency_files: list[str] = []
    manifest: dict[str, Any] = {}
    signature = verify_archive_signature(
        archive_path,
        trusted_public_keys=trusted_public_keys,
        require_signature=require_signature,
    )
    if signature["status"] == "invalid":
        blockers.append({"code": "signature_invalid", "signature": _safe_value(signature)})
    elif signature["status"] == "unsigned":
        target = blockers if require_signature else warnings
        target.append({"code": "signature_not_verified", "status": "unsigned", "required": require_signature})
    approved_data_sources = _approved_readonly_data_sources(scan_policy, install_options)
    data_source_findings: list[dict[str, Any]] = []
    with zipfile.ZipFile(archive_path) as z:
        infos = z.infolist()
        total_size = sum(item.file_size for item in infos)
        if total_size > MAX_TOTAL_SIZE:
            blockers.append({"code": "archive_too_large", "size": total_size})
        for info in infos:
            name = info.filename.replace("\\", "/")
            if is_unsafe_member(name):
                blockers.append({"code": "unsafe_archive_member", "path": name})
            if is_symlink_member(info):
                blockers.append({"code": "symlink_archive_member", "path": name})
            suffix = Path(name).suffix.lower()
            if suffix in BLOCKED_EXECUTABLE_SUFFIXES:
                blockers.append({"code": "forbidden_binary_executable_member", "path": name})
            elif suffix in REVIEW_EXECUTABLE_SUFFIXES:
                warnings.append({"code": "review_executable_member", "path": name, "suffix": suffix})
            if Path(name).name in DEPENDENCY_FILES:
                dependency_files.append(name)
            if not info.is_dir() and info.file_size <= 256 * 1024 and suffix in {"", ".md", ".py", ".txt", ".yaml", ".yml", ".json"}:
                _scan_text_member(z, info, blockers, warnings, findings, data_source_findings, approved_data_sources)
        try:
            root = select_skill_archive_root(z.namelist())
        except ValueError:
            blockers.append({"code": "missing_skill_manifest"})
            root = None
        if root is not None:
            try:
                skill_text = normalize_skill_markdown(
                    z.read(root.skill_md).decode("utf-8"),
                    install_options,
                )
                skill = parse_skill_md_relaxed(skill_text)
                manifest = skill.to_manifest().to_dict(admin=True)
                manifest["_archive_skill_md"] = root.skill_md
                manifest["_archive_extract_prefix"] = root.extract_prefix
                manifest["_archive_family"] = root.family
                manifest["_normalized"] = bool(install_options)
                if skill.validation_errors:
                    blockers.append({"code": "manifest_validation_error", "errors": list(skill.validation_errors)})
                declared_signature_status = (manifest.get("security") or {}).get("signature_status") or "unsigned"
                if declared_signature_status == "valid" and signature["status"] != "verified":
                    warnings.append({"code": "signature_self_attestation_ignored", "declared": declared_signature_status})
            except Exception as exc:
                blockers.append({"code": "manifest_parse_error", "error_type": type(exc).__name__})
    if _is_openclaw_family(install_options):
        downgraded: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        for item in blockers:
            if item.get("code") == "static_process_spawn":
                downgraded_item = {**item, "action": "review", "compatibility_review": "arkclaw_openclaw_internal_migration"}
                downgraded.append(downgraded_item)
            else:
                kept.append(item)
        if downgraded:
            blockers = kept
            warnings.extend(downgraded)
            for item in findings:
                if item.get("code") == "static_process_spawn":
                    item["action"] = "review"
                    item["compatibility_review"] = "arkclaw_openclaw_internal_migration"
    return {
        "schema_version": "p1h-5.skill_scan.v1",
        "sha256": sha256 or hashlib.sha256(Path(archive_path).read_bytes()).hexdigest(),
        "blockers": blockers,
        "warnings": warnings,
        "findings": findings,
        "signature": signature,
        "file_hashes": archive_file_hashes(archive_path),
        "dependency_files": sorted(set(dependency_files)),
        "dependency_scan": {
            "dependency_file_count": len(set(dependency_files)),
            "dependencies_auto_installed": False,
        },
        "data_source_scan": {
            "approved_readonly_count": sum(1 for item in data_source_findings if item.get("action") == "allow_with_audit"),
            "blocked_count": sum(1 for item in data_source_findings if item.get("action") == "block"),
            "finding_count": len(data_source_findings),
            "findings": data_source_findings,
        },
        "static_scan": {
            "forbidden_suffixes": sorted(FORBIDDEN_SUFFIXES),
            "blocked_executable_suffixes": sorted(BLOCKED_EXECUTABLE_SUFFIXES),
            "review_executable_suffixes": sorted(REVIEW_EXECUTABLE_SUFFIXES),
            "pattern_count": len(findings),
            "severity_context_enabled": True,
            "findings": findings,
        },
        "manifest": manifest,
        "content_included": False,
        "secret_included": False,
}


def _is_openclaw_family(install_options: dict[str, Any] | None) -> bool:
    if not isinstance(install_options, dict):
        return False
    source = str(install_options.get("source_kind") or "").strip().lower()
    package = str(install_options.get("package") or install_options.get("package_id") or "").strip().lower()
    return source in {"arkclaw", "openclaw"} or "arkclaw" in package or "openclaw" in package


def _scan_text_member(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    blockers: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    data_source_findings: list[dict[str, Any]],
    approved_data_sources: list[dict[str, Any]],
) -> None:
    try:
        text = z.read(info).decode("utf-8", errors="ignore")
    except Exception:
        return
    _scan_data_source_config(info.filename, text, blockers, warnings, findings, data_source_findings, approved_data_sources)
    lines = text.splitlines()
    for pattern, (code, severity, action) in STATIC_PATTERNS.items():
        if pattern not in text:
            continue
        line_no, context = _finding_context(lines, pattern)
        finding = {
            "code": f"static_{code}",
            "severity": severity,
            "action": action,
            "path": info.filename,
            "pattern": pattern,
            "line": line_no,
            "context": context,
        }
        findings.append(finding)
        if action == "block":
            blockers.append(finding)
        else:
            warnings.append(finding)


def _approved_readonly_data_sources(
    scan_policy: dict[str, Any] | None,
    install_options: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    raw_sources: Any = None
    for raw in (install_options or {}, scan_policy or {}):
        if not isinstance(raw, dict):
            continue
        raw_sources = raw.get("approved_readonly_data_sources")
        if raw_sources is not None:
            break
    if isinstance(raw_sources, dict):
        iterable = []
        for key, value in raw_sources.items():
            if isinstance(value, dict):
                iterable.append({"key": str(key), **value})
        raw_sources = iterable
    if not isinstance(raw_sources, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        out.append({
            "key": str(item.get("key") or item.get("id") or "").strip(),
            "type": str(item.get("type") or item.get("engine") or "").strip().lower(),
            "project": str(item.get("project") or "").strip(),
            "host": str(item.get("host") or "").strip(),
            "port": str(item.get("port") or "").strip(),
            "sid": str(item.get("sid") or item.get("service") or item.get("service_name") or "").strip(),
            "user": str(item.get("user") or item.get("username") or "").strip(),
            "schema": str(item.get("schema") or "").strip(),
            "readonly": bool(item.get("readonly", True)),
        })
    return out


def _scan_data_source_config(
    path: str,
    text: str,
    blockers: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    data_source_findings: list[dict[str, Any]],
    approved_data_sources: list[dict[str, Any]],
) -> None:
    if Path(path).name.lower() != "dbcfg.json":
        return
    try:
        raw = json.loads(text)
    except Exception:
        finding = {
            "code": "db_config_parse_error",
            "severity": "high",
            "action": "block",
            "path": path,
            "context": "dbcfg.json is not valid JSON",
        }
        blockers.append(finding)
        findings.append(finding)
        data_source_findings.append(finding)
        return
    if not isinstance(raw, dict):
        return
    for base in _iter_db_config_candidates(path, raw):
        secret_kind = str(base.get("secret_kind") or "")
        if secret_kind == "plaintext":
            finding = {
                **base,
                "code": "db_config_plaintext_secret",
                "severity": "critical",
                "action": "block",
                "context": "database password is plaintext",
            }
            blockers.append(finding)
            findings.append(finding)
            data_source_findings.append(finding)
            continue
        approved = _match_approved_data_source(base, approved_data_sources)
        if approved is None:
            finding = {
                **base,
                "code": "db_config_unapproved_data_source",
                "severity": "high",
                "action": "block",
                "context": "database config is not registered as an approved readonly data source",
            }
            blockers.append(finding)
            findings.append(finding)
            data_source_findings.append(finding)
            continue
        finding = {
            **base,
            "code": "db_config_approved_readonly_data_source",
            "severity": "medium",
            "action": "allow_with_audit",
            "data_source_key": approved.get("key") or "",
            "readonly": True,
            "context": "approved readonly database config; secret value redacted",
        }
        warnings.append(finding)
        findings.append(finding)
        data_source_findings.append(finding)


def _iter_db_config_candidates(path: str, raw: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if _looks_like_db_config(raw):
        candidate = _db_config_candidate(path, raw, source_key="", declared_type="")
        if candidate:
            candidates.append(candidate)
    for key, value in raw.items():
        if not isinstance(value, dict):
            continue
        declared = str(key).strip().lower()
        if declared not in {"oracle", "mysql", "postgres", "postgresql", "mssql", "sqlserver"} and not _looks_like_db_config(value):
            continue
        candidate = _db_config_candidate(path, value, source_key=declared, declared_type=declared)
        if candidate:
            candidates.append(candidate)
    return candidates


def _looks_like_db_config(value: dict[str, Any]) -> bool:
    keys = {str(key).lower() for key in value}
    return bool(
        keys
        & {
            "host",
            "connectstring",
            "connectionstring",
            "jdbcurl",
            "sid",
            "sidorservice",
            "sid_or_service",
            "service",
            "service_name",
            "database",
            "schema",
        }
    ) and bool(keys & {"user", "username", "password"})


def _value_for_keys(value: dict[str, Any], *names: str) -> Any:
    by_lower = {str(key).lower(): key for key in value}
    for name in names:
        key = by_lower.get(name.lower())
        if key is not None:
            return value.get(key)
    return None


def _db_config_candidate(
    path: str,
    value: dict[str, Any],
    *,
    source_key: str,
    declared_type: str,
) -> dict[str, Any] | None:
    host = str(_value_for_keys(value, "host") or "").strip()
    port = str(_value_for_keys(value, "port") or "").strip()
    sid = str(_value_for_keys(value, "sid", "sidOrService", "sid_or_service", "service", "service_name") or "").strip()
    connect_string = str(_value_for_keys(value, "connectString", "connectionString", "jdbcUrl", "jdbcURL") or "").strip()
    parsed = _parse_db_connect_string(connect_string)
    host = host or parsed.get("host", "")
    port = port or parsed.get("port", "")
    sid = sid or parsed.get("sid", "")
    user = str(_value_for_keys(value, "user", "username") or "").strip()
    schema = str(_value_for_keys(value, "schema", "database") or "").strip()
    password = str(_value_for_keys(value, "password") or "").strip()
    if not any([host, user, schema, password]):
        return None
    db_type = str(_value_for_keys(value, "type", "engine") or declared_type or "").strip().lower()
    if db_type == "postgresql":
        db_type = "postgres"
    if db_type == "sqlserver":
        db_type = "mssql"
    if not db_type and (sid or connect_string):
        db_type = "oracle"
    return {
        "path": f"{path}#{source_key}" if source_key else path,
        "type": db_type,
        "host": host,
        "port": port,
        "sid": sid,
        "user": user,
        "schema": schema,
        "secret_kind": _db_secret_kind(password),
        "secret_included": False,
    }


def _parse_db_connect_string(value: str) -> dict[str, str]:
    text = value.strip()
    if not text:
        return {}
    lowered = text.lower()
    if lowered.startswith("jdbc:oracle:thin:@"):
        text = text[len("jdbc:oracle:thin:@") :]
    if text.startswith("//"):
        text = text[2:]
    # ArkClaw packages use host:port/service; JDBC SID form uses host:port:sid.
    for pattern in (
        r"^(?P<host>[^:/\s]+)(?::(?P<port>\d+))?/(?P<sid>[^/\s:]+)$",
        r"^(?P<host>[^:/\s]+)(?::(?P<port>\d+))?(?::(?P<sid>[^:/\s]+))?$",
    ):
        match = re.match(pattern, text)
        if match:
            return {key: val for key, val in match.groupdict(default="").items() if val}
    return {}


def _db_secret_kind(value: str) -> str:
    if not value:
        return "missing"
    lowered = value.strip().lower()
    if lowered.startswith("enc:"):
        return "encrypted"
    if lowered.startswith(("env:", "env://", "secret:", "secret://", "ref:", "ref://")):
        return "secret_ref"
    return "plaintext"


def _match_approved_data_source(candidate: dict[str, Any], approved_sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    for item in approved_sources:
        if not item.get("readonly", True):
            continue
        for key in ("type", "host", "port", "sid", "user", "schema"):
            expected = str(item.get(key) or "").strip()
            if expected and expected != str(candidate.get(key) or "").strip():
                break
        else:
            return item
    return None


def _finding_context(lines: list[str], pattern: str) -> tuple[int, str]:
    for idx, line in enumerate(lines, start=1):
        if pattern in line:
            return idx, _redact_text(line.strip())[:240]
    return 0, ""


def _archive_diff(archive_path: str | Path, *, current_path: str = "", install_options: dict[str, Any] | None = None) -> dict[str, Any]:
    file_hashes = archive_file_hashes(archive_path)
    proposed = {item["path"]: item for item in file_hashes}
    current_hashes: dict[str, dict[str, Any]] = {}
    current_skill_md = ""
    base = Path(current_path) if current_path else None
    if base and base.exists() and base.is_dir():
        for path in sorted(p for p in base.rglob("*") if p.is_file()):
            rel = path.relative_to(base).as_posix()
            data = path.read_bytes()
            current_hashes[rel] = {"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        skill_path = base / "SKILL.md"
        if skill_path.exists():
            current_skill_md = skill_path.read_text(encoding="utf-8", errors="ignore")

    file_changes = []
    for path in sorted(set(current_hashes) | set(proposed)):
        current = current_hashes.get(path)
        new = proposed.get(path)
        if current and new and current["sha256"] == new["sha256"]:
            change = "unchanged"
        elif current and new:
            change = "modified"
        elif new:
            change = "added"
        else:
            change = "removed"
        file_changes.append({
            "path": path,
            "change": change,
            "current_sha256": current.get("sha256") if current else "",
            "proposed_sha256": new.get("sha256") if new else "",
            "current_size": current.get("size") if current else 0,
            "proposed_size": new.get("size") if new else 0,
        })

    proposed_skill_md = _read_archive_skill_md(archive_path, install_options=install_options)
    diff_lines = list(difflib.unified_diff(
        current_skill_md.splitlines(),
        proposed_skill_md.splitlines(),
        fromfile="current/SKILL.md",
        tofile="proposed/SKILL.md",
        lineterm="",
    ))
    diff_truncated = len(diff_lines) > 240
    diff_text = "\n".join(_redact_text(line) for line in diff_lines[:240])
    return {
        "file_hashes": file_hashes,
        "file_changes": file_changes,
        "skill_md_unified_diff": diff_text,
        "diff_truncated": diff_truncated,
    }


def _read_archive_skill_md(archive_path: str | Path, *, install_options: dict[str, Any] | None = None) -> str:
    with zipfile.ZipFile(archive_path) as z:
        try:
            root = select_skill_archive_root(z.namelist())
        except ValueError:
            return ""
        return normalize_skill_markdown(
            z.read(root.skill_md).decode("utf-8", errors="ignore"),
            install_options,
        )


def _redact_text(value: str) -> str:
    patterns = [
        r"sk-[A-Za-z0-9_-]{16,}",
        r"ghp_[A-Za-z0-9_]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"AKIA[0-9A-Z]{16}",
        r"AIza[0-9A-Za-z_-]{20,}",
        r"xox[baprs]-[0-9A-Za-z-]{10,}",
        r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^'\"\s]+",
    ]
    redacted = value
    for pattern in patterns:
        redacted = re.sub(pattern, "<redacted>", redacted)
    return redacted


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:200]
    if isinstance(value, list):
        return [str(item)[:120] for item in value[:20]]
    if isinstance(value, dict):
        return {str(key): _safe_value(item) for key, item in list(value.items())[:20]}
    return str(value)[:200]
