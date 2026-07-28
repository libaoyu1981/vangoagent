from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

SCHEMA_VERSION = "p1h-2.backup-restore.v1"


def configured_sqlite_paths(cfg: Mapping[str, Any]) -> list[str]:
    persistence = cfg.get("persistence") or {}
    workspace_control = persistence.get("workspace_control") or {}
    dual_write = persistence.get("dual_write") or {}
    authority_backend = persistence.get("backend") or "sqlite"
    if bool(dual_write.get("enabled", False)):
        authority_backend = dual_write.get("primary") or "sqlite"
    workspace_control_backend = str(
        workspace_control.get("backend") or authority_backend
    ).lower()
    workspace_control_db = None
    if workspace_control_backend == "sqlite":
        workspace_control_db = (
            workspace_control.get("sqlite_db") or "data/community-control.db"
        )
    paths = [
        (cfg.get("security") or {}).get("audit_db"),
        (cfg.get("sessions") or {}).get("db"),
        (cfg.get("memory") or {}).get("db"),
        ((cfg.get("observability") or {}).get("usage_ledger_db") or "data/usage_ledger.db"),
        ((cfg.get("config_migration") or {}).get("db") or "data/config_versions.db"),
        workspace_control_db,
    ]
    out: list[str] = []
    for path in paths:
        if not path:
            continue
        text = str(path)
        if text not in out:
            out.append(text)
    return out


def sqlite_integrity(path: str | Path) -> dict[str, Any]:
    db_path = Path(path)
    if not db_path.exists():
        return {"path": str(db_path), "exists": False, "ok": True, "status": "missing_optional"}
    try:
        con = sqlite3.connect(str(db_path))
        try:
            row = con.execute("PRAGMA integrity_check").fetchone()
            result = row[0] if row else "no_result"
        finally:
            con.close()
        return {"path": str(db_path), "exists": True, "ok": result == "ok", "status": result}
    except Exception as exc:
        return {"path": str(db_path), "exists": True, "ok": False, "status": type(exc).__name__, "detail": str(exc)}


def sqlite_integrity_report(paths: list[str]) -> dict[str, Any]:
    checks = [sqlite_integrity(path) for path in paths]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ok": all(item.get("ok") for item in checks),
        "checks": checks,
    }


def create_backup(
    cfg: Mapping[str, Any],
    *,
    output_dir: str | Path = "data/backups/p1h2",
    include_missing: bool = False,
) -> dict[str, Any]:
    paths = configured_sqlite_paths(cfg)
    integrity = sqlite_integrity_report(paths)
    backup_dir = Path(output_dir) / datetime.now().strftime("%Y%m%d-%H%M%S")
    copied: list[dict[str, Any]] = []
    if integrity["ok"]:
        backup_dir.mkdir(parents=True, exist_ok=True)
        for path in paths:
            source = Path(path)
            if not source.exists():
                if include_missing:
                    copied.append({"source": str(source), "copied": False, "reason": "missing"})
                continue
            dest = backup_dir / source.name
            with sqlite3.connect(str(source)) as src, sqlite3.connect(str(dest)) as dst:
                src.backup(dst)
            copied.append({"source": str(source), "dest": str(dest), "copied": True})
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "create_backup",
        "ok": bool(integrity["ok"]),
        "backup_dir": str(backup_dir) if integrity["ok"] else None,
        "integrity": integrity,
        "copied": copied,
        "secret_included": False,
        "prompt_included": False,
        "sensitive_body_included": False,
    }
    write_evidence_report(report)
    return report


def restore_sqlite_backup(
    backup_file: str | Path,
    target_file: str | Path,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    source = Path(backup_file)
    target = Path(target_file)
    source_check = sqlite_integrity(source)
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "restore_sqlite_backup",
        "dry_run": dry_run,
        "source": str(source),
        "target": str(target),
        "ok": False,
        "source_integrity": source_check,
        "restored": False,
        "fail_safe": True,
    }
    if not source.exists() or not source_check.get("ok"):
        report["reason"] = "source_backup_invalid"
        write_evidence_report(report)
        return report
    if dry_run:
        report.update({"ok": True, "reason": "dry_run_validated"})
        write_evidence_report(report)
        return report
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".restore.tmp")
    shutil.copy2(source, tmp)
    tmp_check = sqlite_integrity(tmp)
    if not tmp_check.get("ok"):
        tmp.unlink(missing_ok=True)
        report.update({"reason": "restored_tmp_integrity_failed", "tmp_integrity": tmp_check})
        write_evidence_report(report)
        return report
    previous = target.with_suffix(target.suffix + ".pre-restore")
    if target.exists():
        shutil.copy2(target, previous)
    tmp.replace(target)
    report.update({"ok": True, "restored": True, "previous_copy": str(previous) if previous.exists() else None})
    write_evidence_report(report)
    return report


def backup_status(cfg: Mapping[str, Any], *, report_path: str | Path = "data/p1h2-backup-restore-report.json") -> dict[str, Any]:
    path = Path(report_path)
    last_report: dict[str, Any] | None = None
    if path.exists():
        try:
            last_report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            last_report = {"readable": False, "path": str(path)}
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "integrity": sqlite_integrity_report(configured_sqlite_paths(cfg)),
        "last_report": last_report,
        "pg": {
            "dsn_present": bool((cfg.get("persistence") or {}).get("pg_dsn")),
            "integrity_check": "readiness_check_only",
        },
        "secret_included": False,
    }


def write_evidence_report(report: Mapping[str, Any], path: str | Path = "data/p1h2-backup-restore-report.json") -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
