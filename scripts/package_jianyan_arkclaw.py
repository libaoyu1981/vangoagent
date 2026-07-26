"""Build and verify the four specialist jianyan Skill ZIPs for ArkClaw."""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from vango_harness.skills.installer import export_skill_to_archive  # noqa: E402
from vango_harness.skills.parser import parse_skill_md  # noqa: E402

SPECIALISTS = (
    "jianyan-analyst",
    "jianyan-quality",
    "jianyan-price",
    "jianyan-reconcile",
)
FORBIDDEN_PARTS = {"__pycache__", "out", ".git", ".jianyan_dsn"}
FORBIDDEN_SUFFIXES = {".pyc", ".pyo"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_members(skill_dir: Path, skill_name: str) -> dict[str, Path]:
    members: dict[str, Path] = {}
    for path in skill_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(skill_dir)
        if set(relative.parts) & FORBIDDEN_PARTS or path.suffix.lower() in FORBIDDEN_SUFFIXES:
            continue
        members[f"{skill_name}/{relative.as_posix()}"] = path
    return members


def verify_archive(archive: Path, skill_name: str, skill_dir: Path) -> None:
    expected_root = f"{skill_name}/"
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        if not names or any(not name.startswith(expected_root) for name in names):
            raise ValueError(f"{archive.name}: must contain exactly one top-level directory {skill_name}/")
        if names.count(f"{skill_name}/SKILL.md") != 1:
            raise ValueError(f"{archive.name}: missing unique {skill_name}/SKILL.md")
        for name in names:
            parts = set(Path(name).parts)
            if parts & FORBIDDEN_PARTS or Path(name).suffix.lower() in FORBIDDEN_SUFFIXES:
                raise ValueError(f"{archive.name}: forbidden member {name}")
        actual_files = {name for name in names if not name.endswith("/")}
        source_members = _source_members(skill_dir, skill_name)
        expected_files = set(source_members)
        if actual_files != expected_files:
            missing = sorted(expected_files - actual_files)
            extra = sorted(actual_files - expected_files)
            raise ValueError(f"{archive.name}: source drift; missing={missing}, extra={extra}")
        for name, source_path in source_members.items():
            if zf.read(name) != source_path.read_bytes():
                raise ValueError(f"{archive.name}: content drift for {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description="打包佰美基因四个 ArkClaw 专职 Skill")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "skills",
        help="ZIP 输出目录；默认写入仓库 skills/ 下的 canonical 包",
    )
    args = parser.parse_args()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    for skill_name in SPECIALISTS:
        skill_dir = REPO_ROOT / "skills" / skill_name
        manifest = parse_skill_md((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
        if manifest.name != skill_name:
            raise ValueError(f"{skill_dir}: manifest name {manifest.name!r} does not match directory")
        archive = out_dir / f"{skill_name}.zip"
        export_skill_to_archive(str(skill_dir), str(archive), include_root_dir=True)
        verify_archive(archive, skill_name, skill_dir)
        version = str((manifest.metadata.get("vango") or {}).get("version") or "unknown")
        print(f"{archive} | version={version} | sha256={sha256(archive)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
