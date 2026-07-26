from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .parser import Skill, parse_skill_md_relaxed


@dataclass
class SkillRecord:
    id: str
    name: str
    path: str
    relative_path: str
    source: str
    enabled: bool
    disabled_reason: str | None = None
    validation_errors: list[str] | None = None
    skill: Skill | None = None
    override_of: str | None = None

    def to_dict(self, *, admin: bool = False) -> dict[str, Any]:
        if self.skill is not None:
            data = self.skill.to_dict(admin=admin)
        else:
            data = {
                "name": self.name,
                "display_name": self.name,
                "description": "",
                "enabled": self.enabled,
                "available": False,
                "source": self.source,
                "path": self.relative_path,
                "disabled_reason": self.disabled_reason,
            }
        data["id"] = self.id
        data["path"] = self.relative_path
        data["source"] = self.source
        data["enabled"] = self.enabled
        data["available"] = bool(self.enabled and not self.disabled_reason)
        data["disabled_reason"] = self.disabled_reason
        if admin:
            data["validation_errors"] = list(self.validation_errors or [])
            data["override_of"] = self.override_of
        return data


class SkillStore:
    def __init__(self, roots: list[str]):
        self.roots = [Path(r) for r in roots]
        self._skills: dict[str, Skill] = {}
        self._records: list[SkillRecord] = []
        self._package_enabled: dict[str, bool] = {}
        self._package_disabled_reason: dict[str, str] = {}

    def discover(self) -> "SkillStore":
        self._skills = {}
        self._records = []
        files: list[tuple[Path, Path]] = []
        for root in self.roots:
            if root.exists():
                files.extend((root, md) for md in root.rglob("SKILL.md"))
        files.sort(key=lambda item: ("custom" in item[1].parts, str(item[1])))
        seen: dict[str, SkillRecord] = {}
        for root, md in files:
            relative = self._relative(md.parent, root)
            try:
                skill = parse_skill_md_relaxed(md.read_text(encoding="utf-8"), str(md.parent), root=str(root))
                override_of = None
                previous = seen.get(skill.name)
                if previous is not None:
                    override_of = previous.relative_path
                    skill.override_of = override_of
                record = SkillRecord(
                    id=skill.name,
                    name=skill.name,
                    path=str(md.parent),
                    relative_path=skill.relative_path or relative,
                    source=skill.source,
                    enabled=skill.active,
                    disabled_reason=skill.disabled_reason,
                    validation_errors=list(skill.validation_errors),
                    skill=skill,
                    override_of=override_of,
                )
                self._records.append(record)
                seen[skill.name] = record
                if skill.active:
                    self._skills[skill.name] = skill
                elif previous is None:
                    self._skills.pop(skill.name, None)
            except Exception as e:
                record = SkillRecord(
                    id=f"invalid:{relative}",
                    name=md.parent.name or "invalid-skill",
                    path=str(md.parent),
                    relative_path=relative,
                    source="custom" if "custom" in md.parts else "builtin",
                    enabled=False,
                    disabled_reason="parse_error",
                    validation_errors=[f"{type(e).__name__}: {e}"],
                    skill=None,
                )
                self._records.append(record)
        return self

    def set_package_statuses(self, statuses: dict[str, tuple[bool, str | None]]) -> None:
        self._package_enabled = {k: bool(v[0]) for k, v in statuses.items()}
        self._package_disabled_reason = {k: v[1] or "package_disabled" for k, v in statuses.items() if not v[0]}

    def package_enabled(self, package_id: str | None) -> bool:
        if not package_id:
            return True
        return self._package_enabled.get(package_id, True)

    def package_disabled_reason(self, package_id: str | None) -> str | None:
        if not package_id:
            return None
        return self._package_disabled_reason.get(package_id)

    def names(self) -> list[str]:
        return list(self._skills)

    def get(self, name: str) -> Skill:
        return self._skills[name]

    def list(self) -> list[Skill]:
        return list(self._skills.values())

    def records(self) -> list[SkillRecord]:
        return list(self._records)

    def admin_skill_dicts(self) -> list[dict[str, Any]]:
        return [record.to_dict(admin=True) for record in self._records]

    def skills_for_tool(self, tool_name: str) -> list[str]:
        related: list[str] = []
        for skill in self.list():
            if skill.allowed_tools and tool_name in skill.allowed_tools:
                related.append(skill.name)
        return related

    @staticmethod
    def _relative(path: Path, root: Path) -> str:
        try:
            return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
        except ValueError:
            return path.name
