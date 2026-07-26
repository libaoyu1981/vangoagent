from __future__ import annotations

import hashlib
import json
import mimetypes
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlencode

ARTIFACT_EXTS = {
    ".csv",
    ".docx",
    ".jpeg",
    ".jpg",
    ".json",
    ".md",
    ".pdf",
    ".png",
    ".txt",
    ".webp",
    ".xls",
    ".xlsx",
    ".zip",
}

COMMON_OUTPUT_DIRS = (
    "out",
    "导出结果",
    "输出结果",
    "涨价分析结果",
    "export",
    "exports",
    "output",
    "outputs",
    "result",
    "results",
    "reports",
)

RESULT_JSON_MARKER = "VANGO_SKILL_RESULT_JSON:"


def normalize_artifact_path(value: Any) -> str | None:
    text = str(value or "").replace("\\", "/").strip()
    if not text:
        return None
    pure = PurePosixPath(text)
    if pure.is_absolute() or ".." in pure.parts:
        return None
    return pure.as_posix()


def artifact_download_url(*, run_id: str, skill: str, path: str) -> str:
    query = urlencode({"run_id": run_id, "skill": skill, "path": path})
    return f"/v1/skill-artifacts/download?{query}"


def add_artifact_download_urls(
    artifacts: list[dict[str, Any]],
    *,
    run_id: str,
    skill: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in artifacts:
        path = normalize_artifact_path(item.get("path"))
        if not path:
            continue
        enriched = dict(item)
        enriched["path"] = path
        enriched.setdefault("skill", skill)
        enriched.setdefault("artifact_id", _artifact_id(run_id, skill, path))
        enriched["download_url"] = artifact_download_url(run_id=run_id, skill=skill, path=path)
        out.append(enriched)
    return out


def collect_output_artifacts(
    *,
    base_dir: Path,
    cwd: Path | None = None,
    stdout: str = "",
    since_ts: float | None = None,
    max_files: int = 50,
    run_id: str = "",
    skill: str = "",
) -> list[dict[str, Any]]:
    base = base_dir.resolve()
    work = cwd.resolve() if cwd else base
    artifacts: dict[str, dict[str, Any]] = {}

    def add_path(path: Path, *, require_recent: bool) -> None:
        try:
            resolved = path.resolve()
            resolved.relative_to(base)
            stat = resolved.stat()
        except (OSError, ValueError):
            return
        if not resolved.is_file() or _skip_artifact_file(resolved):
            return
        if require_recent and since_ts is not None and stat.st_mtime < since_ts - 2:
            return
        rel = resolved.relative_to(base).as_posix()
        if rel in artifacts:
            return
        artifacts[rel] = _artifact_from_path(base, resolved, run_id=run_id, skill=skill)

    for raw in _candidate_strings_from_stdout(stdout):
        path = _candidate_to_path(raw, base=base, cwd=work)
        if path is not None:
            add_path(path, require_recent=False)

    for directory in _common_output_roots(base, work):
        try:
            files = [p for p in directory.rglob("*") if p.is_file()]
        except OSError:
            continue
        for path in sorted(files, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
            add_path(path, require_recent=True)
            if len(artifacts) >= max_files:
                break
        if len(artifacts) >= max_files:
            break

    ordered = sorted(
        artifacts.values(),
        key=lambda item: (item.get("mtime_epoch") or 0, item.get("path") or ""),
        reverse=True,
    )[:max_files]
    for item in ordered:
        item.pop("mtime_epoch", None)
    if run_id and skill:
        ordered = add_artifact_download_urls(ordered, run_id=run_id, skill=skill)
    return ordered


def resolve_declared_artifact(base_dir: Path, rel_path: str) -> Path | None:
    rel = normalize_artifact_path(rel_path)
    if not rel:
        return None
    base = base_dir.resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target if target.is_file() and not _skip_artifact_file(target) else None


def _artifact_from_path(base: Path, path: Path, *, run_id: str = "", skill: str = "") -> dict[str, Any]:
    stat = path.stat()
    rel = path.resolve().relative_to(base).as_posix()
    mime_type, _ = mimetypes.guess_type(path.name)
    ext = path.suffix.lower().lstrip(".")
    item: dict[str, Any] = {
        "name": path.name,
        "path": rel,
        "kind": ext or "file",
        "mime_type": mime_type or "application/octet-stream",
        "size": stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        "mtime_epoch": stat.st_mtime,
    }
    if skill:
        item["skill"] = skill
    if run_id and skill:
        item["artifact_id"] = _artifact_id(run_id, skill, rel)
        item["download_url"] = artifact_download_url(run_id=run_id, skill=skill, path=rel)
    return item


def _artifact_id(run_id: str, skill: str, rel_path: str) -> str:
    digest = hashlib.sha256(f"{run_id}|{skill}|{rel_path}".encode("utf-8")).hexdigest()
    return digest[:24]


def _candidate_to_path(raw: str, *, base: Path, cwd: Path) -> Path | None:
    text = str(raw or "").strip().strip("\"'")
    if not text or "://" in text:
        return None
    suffix = Path(text).suffix.lower()
    if suffix not in ARTIFACT_EXTS:
        return None
    path = Path(text)
    if path.is_absolute():
        return path
    normalized = normalize_artifact_path(text)
    if not normalized:
        return None
    for root in (base, cwd):
        candidate = root / normalized
        if candidate.exists():
            return candidate
    return base / normalized


def _candidate_strings_from_stdout(stdout: str) -> list[str]:
    values: list[str] = []
    for line in (stdout or "").splitlines():
        if RESULT_JSON_MARKER not in line:
            continue
        raw = line.split(RESULT_JSON_MARKER, 1)[1].strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        values.extend(_walk_strings(payload))
    return values


def _walk_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_walk_strings(item))
        return out
    if isinstance(value, dict):
        out: list[str] = []
        for item in value.values():
            out.extend(_walk_strings(item))
        return out
    return []


def _common_output_roots(base: Path, cwd: Path) -> list[Path]:
    roots: list[Path] = []
    for parent in (base, cwd):
        for name in COMMON_OUTPUT_DIRS:
            path = (parent / name).resolve()
            try:
                path.relative_to(base)
            except ValueError:
                continue
            if path.is_dir() and path not in roots:
                roots.append(path)
    return roots


def _skip_artifact_file(path: Path) -> bool:
    name = path.name
    lowered = name.lower()
    parts = {part.lower() for part in path.parts}
    if path.suffix.lower() not in ARTIFACT_EXTS:
        return True
    if "_cancelled" in parts:
        return True
    if name.startswith("~$") or name.startswith("."):
        return True
    if ".part-" in lowered or lowered.startswith("part-") or lowered.endswith(".partial.csv"):
        return True
    return False
