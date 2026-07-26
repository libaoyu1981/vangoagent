from __future__ import annotations

import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .parser import Skill, parse_skill_md

MAX_TOTAL_SIZE = 512 * 1024 * 1024
_EXPORT_IGNORE_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "node_modules", "out"}
_EXPORT_IGNORE_SUFFIX = {".pyc", ".pyo"}
_EXPORT_IGNORE_NAMES = {".DS_Store", "Thumbs.db", ".jianyan_dsn"}
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class ArchiveSkillRoot:
    skill_md: str
    extract_prefix: str
    copy_skill_md_to_root: bool = False
    family: str = "standard"


def is_unsafe_member(name: str) -> bool:
    p = name.replace("\\", "/")
    if p.startswith("/") or (len(p) > 1 and p[1] == ":"):
        return True
    return ".." in Path(p).parts


def is_symlink_member(info: zipfile.ZipInfo) -> bool:
    return (info.external_attr >> 16) & 0o170000 == 0o120000


def _member_name(name: str) -> str:
    return name.replace("\\", "/").lstrip("./")


def select_skill_archive_root(names: list[str] | tuple[str, ...]) -> ArchiveSkillRoot:
    """Choose the install root for standard and arkClaw/OpenClaw skill archives.

    ArkClaw bundles usually contain a top-level agent directory with `.work/` and
    one or more nested `.claude/skills/<name>/SKILL.md` files. The old "first
    SKILL.md wins" rule could install a nested child skill and drop `.work/`.
    """
    files = [_member_name(name).rstrip("/") for name in names if _member_name(name).rstrip("/")]
    skill_mds = sorted(name for name in files if name.split("/")[-1] == "SKILL.md")
    if not skill_mds:
        raise ValueError("skill archive is missing SKILL.md")

    if "SKILL.md" in skill_mds:
        return ArchiveSkillRoot(skill_md="SKILL.md", extract_prefix="", family="standard-root")

    top_levels = {name.split("/", 1)[0] for name in files if not name.startswith("__MACOSX/")}
    if len(top_levels) == 1:
        top = next(iter(top_levels))
        root_alias = f"{top}/SKILL.md"
        if root_alias in skill_mds:
            return ArchiveSkillRoot(skill_md=root_alias, extract_prefix=f"{top}/", family="single-root")
        nested = [
            name for name in skill_mds
            if name.startswith(f"{top}/.claude/skills/") or name.startswith(f"{top}/skills/")
        ]
        if nested:
            nested.sort(key=lambda item: (item.count("/"), item))
            return ArchiveSkillRoot(
                skill_md=nested[0],
                extract_prefix=f"{top}/",
                copy_skill_md_to_root=True,
                family="arkclaw-agent-bundle",
            )

    skill_mds.sort(key=lambda item: (item.count("/"), item))
    selected = skill_mds[0]
    return ArchiveSkillRoot(
        skill_md=selected,
        extract_prefix=selected[: selected.rfind("SKILL.md")],
        family="legacy-prefix",
    )


def normalize_skill_markdown(text: str, overrides: dict[str, Any] | None = None) -> str:
    """Patch only frontmatter fields needed by VangoAgent install/runtime."""
    if not overrides:
        return text
    match = _FRONTMATTER.match(text)
    if not match:
        return text
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        return text

    def _list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if str(item).strip()]
        return [str(value)]

    project = str(overrides.get("project") or "").strip()
    package = str(overrides.get("package") or overrides.get("package_id") or "").strip()
    if project:
        meta["project"] = project
    if package:
        meta["package"] = package
    if overrides.get("scope"):
        meta["scope"] = str(overrides["scope"])
    if overrides.get("version") and not meta.get("version"):
        meta["version"] = str(overrides["version"])
    if overrides.get("risk_level"):
        meta["risk_level"] = str(overrides["risk_level"])
    if overrides.get("enabled") is not None:
        meta["enabled"] = bool(overrides.get("enabled"))
    if overrides.get("allowed_tools") is not None:
        meta["allowed-tools"] = _list(overrides.get("allowed_tools"))
    if overrides.get("permission_codes") is not None:
        meta["permission_codes"] = _list(overrides.get("permission_codes"))
    if overrides.get("data_domains") is not None:
        meta["data_domains"] = _list(overrides.get("data_domains"))

    security = meta.setdefault("security", {})
    if isinstance(security, dict):
        if overrides.get("sandbox_profile"):
            security["sandbox_profile"] = str(overrides["sandbox_profile"])
        if overrides.get("network_access"):
            security["network_access"] = str(overrides["network_access"])

    metadata = meta.setdefault("metadata", {})
    if isinstance(metadata, dict):
        vango = metadata.setdefault("vango", {})
        if isinstance(vango, dict):
            for key in (
                "project",
                "package",
                "scope",
                "version",
                "risk_level",
                "permission_codes",
                "data_domains",
                "sandbox_profile",
                "network_access",
                "source_kind",
            ):
                value = overrides.get(key)
                if value is None and key == "package":
                    value = package
                if value is None:
                    continue
                vango[key] = _list(value) if key in {"permission_codes", "data_domains"} else value
            extra = overrides.get("metadata_vango")
            if isinstance(extra, dict):
                vango.update(extra)

    frontmatter = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{frontmatter}\n---\n{text[match.end():]}"


def install_skill_from_archive(
    archive_path: str,
    dest_root: str,
    *,
    overwrite: bool = False,
    protected_names: set[str] | None = None,
    backup_root: str | None = None,
    install_options: dict[str, Any] | None = None,
) -> Skill:
    with zipfile.ZipFile(archive_path) as z:
        infos = z.infolist()
        if sum(item.file_size for item in infos) > MAX_TOTAL_SIZE:
            raise ValueError("skill archive exceeds size limit")
        for item in infos:
            if is_unsafe_member(item.filename):
                raise ValueError(f"unsafe archive member: {item.filename}")
            if is_symlink_member(item):
                raise ValueError(f"symlink archive member rejected: {item.filename}")

        root = select_skill_archive_root(z.namelist())
        skill_md_text = normalize_skill_markdown(
            z.read(root.skill_md).decode("utf-8"),
            install_options,
        )
        skill = parse_skill_md(skill_md_text)
        if protected_names and skill.name in protected_names:
            raise ValueError(f"skill name conflicts with protected builtin skill: {skill.name}")

        custom_root = (Path(dest_root) / "custom").resolve()
        dest = (custom_root / skill.name).resolve()
        if dest == custom_root or custom_root not in dest.parents:
            raise ValueError("skill install target escapes custom dir")
        preexisting = dest.exists() and any(dest.iterdir())
        if preexisting and not overwrite:
            raise FileExistsError(f"skill already exists: {skill.name}; pass overwrite=true to replace")

        custom_root.mkdir(parents=True, exist_ok=True)
        install_id = f"{skill.name}-{int(time.time() * 1000)}"
        tmp_dest = (custom_root / f".installing-{install_id}").resolve()
        backup_dest = (Path(backup_root).resolve() / skill.name) if backup_root else None
        moved_backup = False
        try:
            if tmp_dest.exists():
                shutil.rmtree(tmp_dest, ignore_errors=True)
            tmp_dest.mkdir(parents=True, exist_ok=False)
            prefix = root.extract_prefix
            for item in infos:
                name = _member_name(item.filename)
                if item.is_dir() or (prefix and not name.startswith(prefix)):
                    continue
                rel = name[len(prefix):] if prefix else name
                if not rel:
                    continue
                target = (tmp_dest / rel).resolve()
                if target != tmp_dest and tmp_dest not in target.parents:
                    raise ValueError(f"archive write escapes install temp dir: {item.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                if rel.split("/")[-1] == "SKILL.md":
                    text = skill_md_text if name == root.skill_md else normalize_skill_markdown(
                        z.read(item).decode("utf-8"),
                        {
                            **dict(install_options or {}),
                            "enabled": False,
                            "metadata_vango": {
                                **dict((install_options or {}).get("metadata_vango") or {}),
                                "nested_manifest_preserved_as_asset": True,
                            },
                        },
                    )
                    target.write_text(text, encoding="utf-8")
                else:
                    target.write_bytes(z.read(item))
            root_skill_md = tmp_dest / "SKILL.md"
            if root.copy_skill_md_to_root or not root_skill_md.exists():
                root_skill_md.write_text(skill_md_text, encoding="utf-8")
            if preexisting:
                if backup_dest is None:
                    backup_dest = (custom_root.parent / ".vango_skill_rollbacks" / install_id / skill.name).resolve()
                backup_dest.parent.mkdir(parents=True, exist_ok=True)
                if backup_dest.exists():
                    shutil.rmtree(backup_dest, ignore_errors=True)
                dest.replace(backup_dest)
                moved_backup = True
            tmp_dest.replace(dest)
        except Exception:
            shutil.rmtree(tmp_dest, ignore_errors=True)
            if moved_backup and backup_dest is not None and backup_dest.exists() and not dest.exists():
                backup_dest.replace(dest)
            raise

    skill.path = str(dest)
    skill.security["_install_evidence"] = {
        "atomic_replace": True,
        "overwrite": overwrite,
        "backup_created": bool(preexisting and backup_dest),
        "rollback_path_retained": bool(preexisting and backup_dest),
        "archive_skill_md": root.skill_md,
        "archive_extract_prefix": root.extract_prefix,
        "archive_family": root.family,
        "normalized": bool(install_options),
    }
    if preexisting and backup_dest:
        skill.security["_install_backup_path"] = str(backup_dest)
    return skill


def export_skill_to_archive(skill_dir: str, out_path: str, *, include_root_dir: bool = False) -> str:
    """Export a skill while excluding runtime output and local-only secrets.

    ``include_root_dir`` produces the single top-level directory layout expected by
    ArkClaw uploads (``<skill-name>/SKILL.md``).  The default remains rootless for
    the VangoAgent control-plane download API and backwards compatibility.
    """
    src = Path(skill_dir).resolve()
    if not (src / "SKILL.md").is_file():
        raise ValueError(f"skill directory is missing SKILL.md: {skill_dir}")
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(src.rglob("*")):
            if path.is_symlink():
                continue
            parts = set(path.relative_to(src).parts)
            if parts & _EXPORT_IGNORE_DIRS:
                continue
            if not path.is_file():
                continue
            if path.suffix.lower() in _EXPORT_IGNORE_SUFFIX or path.name in _EXPORT_IGNORE_NAMES:
                continue
            relative = str(path.relative_to(src)).replace("\\", "/")
            arcname = f"{src.name}/{relative}" if include_root_dir else relative
            z.write(path, arcname=arcname)
    return out_path
