"""Check local file targets in repository Markdown links.

The checker intentionally does not make network requests and does not validate
heading fragments. It is suitable for a fast local/CI gate that catches file
moves, missing assets and links to files that do not exist in a clean tree.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml


ROOT = Path(__file__).resolve().parents[1]
MARKDOWN_SUFFIXES = {".md", ".markdown", ".mdx"}
GOVERNED_TOP_LEVEL = {"deploy", "docs", "scripts", "skills"}
GOVERNED_EXPLICIT = {
    ROOT / "README.md",
    ROOT / "web" / "README.md",
    ROOT / "web" / "e2e" / "README.md",
}
EXCLUDED_MARKDOWN = {
    ROOT / "tools" / "community_release" / "templates" / "README.md",
}
LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(([^)\n]+)\)")
REFERENCE_DEFINITION_RE = re.compile(r"^\s{0,3}\[([^\]\n]+)\]:\s*(<[^>\n]+>|\S+)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
WINDOWS_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")
FRONT_MATTER_RELATION_RE = re.compile(
    r"^(related|supersedes|superseded_by):(?:\s*(.*))?$"
)
UNMANAGED_WORKTREE_PREFIXES = ((".zcode",), ("docs", "refWebSite"))
ROOT_RELATIVE_RULES = (
    (("web", "docs", "src"), ("web", "docs", "src", "public")),
    (("yudao", "ruoyi-vue-pro"), ("yudao", "ruoyi-vue-pro")),
    (("web",), ("web",)),
    (("yudao",), ("yudao",)),
)


@dataclass(frozen=True)
class LinkFailure:
    line: int
    source: Path
    target: str
    resolved: Path
    reason: str = "missing local target"

    def render(self, root: Path) -> str:
        source = self.source.relative_to(root).as_posix()
        try:
            resolved = self.resolved.relative_to(root).as_posix()
        except ValueError:
            resolved = str(self.resolved)
        return f"{source}:{self.line}: {self.reason} {self.target!r} -> {resolved}"


def _git_paths(*args: str) -> list[Path]:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    return [ROOT / raw.decode("utf-8") for raw in result.stdout.split(b"\0") if raw]


def discover_tracked_markdown(*, include_upstream: bool = False) -> list[Path]:
    files = _git_paths("ls-files", "-z", "--", "*.md", "*.mdx", "*.markdown")
    markdown = sorted(
        path for path in files if path.suffix.lower() in MARKDOWN_SUFFIXES
    )
    markdown = [path for path in markdown if path.resolve() not in EXCLUDED_MARKDOWN]
    if include_upstream:
        return markdown
    return [
        path
        for path in markdown
        if path in GOVERNED_EXPLICIT
        or path.relative_to(ROOT).parts[0] in GOVERNED_TOP_LEVEL
    ]


def _allowed_worktree_targets() -> set[Path]:
    tracked = {path.resolve() for path in _git_paths("ls-files", "-z")}
    untracked = _git_paths("ls-files", "-z", "--others", "--exclude-standard")
    for path in untracked:
        relative_parts = path.relative_to(ROOT).parts
        if any(
            relative_parts[: len(prefix)] == prefix
            for prefix in UNMANAGED_WORKTREE_PREFIXES
        ):
            continue
        tracked.add(path.resolve())
    return tracked


def _without_fenced_code(text: str) -> list[tuple[int, str]]:
    visible: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        match = FENCE_RE.match(line)
        if match:
            marker = match.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            visible.append((number, line))
    return visible


def _front_matter_targets(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []

    targets: list[tuple[int, str]] = []
    active_relation = False
    for number, line in enumerate(lines[1:], start=2):
        if line.strip() == "---":
            break
        relation_match = FRONT_MATTER_RELATION_RE.match(line)
        if relation_match:
            active_relation = True
            inline_value = (relation_match.group(2) or "").strip()
            if inline_value:
                try:
                    parsed_value = yaml.safe_load(inline_value)
                except yaml.YAMLError:
                    parsed_value = inline_value.strip("'\"")
                values = (
                    parsed_value if isinstance(parsed_value, list) else [parsed_value]
                )
                targets.extend(
                    (number, str(value))
                    for value in values
                    if value is not None and str(value).strip()
                )
            continue
        if active_relation:
            item_match = re.match(r"^\s+-\s+(.+?)\s*$", line)
            if item_match:
                targets.append((number, item_match.group(1).strip().strip("'\"")))
                continue
            if line and not line[0].isspace():
                active_relation = False
    return targets


def _clean_target(raw_target: str) -> str:
    target = raw_target.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")]
    return re.split(r"\s+[\"']", target, maxsplit=1)[0]


def _link_path(raw_target: str, source: Path, root: Path) -> Path | None:
    target = _clean_target(raw_target)

    if not target or target.startswith("#") or target.startswith("//"):
        return None
    if WINDOWS_ABSOLUTE_RE.match(target):
        return Path(target)

    parsed = urlsplit(target)
    if parsed.scheme == "file":
        file_path = unquote(parsed.path)
        if re.match(r"^/[A-Za-z]:/", file_path):
            file_path = file_path[1:]
        return Path(file_path)
    if parsed.scheme:
        return None

    path_text = unquote(parsed.path).replace("\\", "/")
    if not path_text:
        return None
    if path_text.startswith("/"):
        # Root-relative URLs belong to the nearest explicit nested project or
        # static-asset root. Rules are longest-prefix-first so VitePress public
        # assets are not accidentally resolved against the broader web root.
        try:
            source_parts = source.resolve().relative_to(root.resolve()).parts
        except ValueError:
            source_parts = ()
        link_root = root
        for source_prefix, target_prefix in ROOT_RELATIVE_RULES:
            if source_parts[: len(source_prefix)] == source_prefix:
                link_root = root.joinpath(*target_prefix)
                break
        return (link_root / path_text.lstrip("/")).resolve()
    return (source.parent / path_text).resolve()


def check_files(
    files: list[Path],
    root: Path = ROOT,
    *,
    allowed_targets: set[Path] | None = None,
) -> list[LinkFailure]:
    failures: list[LinkFailure] = []
    resolved_root = root.resolve()
    if allowed_targets is None and resolved_root == ROOT.resolve():
        allowed_targets = _allowed_worktree_targets()
    resolved_allowed = (
        {path.resolve() for path in allowed_targets}
        if allowed_targets is not None
        else None
    )

    for source in sorted(set(path.resolve() for path in files)):
        if not source.is_file() or source.suffix.lower() not in MARKDOWN_SUFFIXES:
            continue
        text = source.read_text(encoding="utf-8")
        candidates = list(_front_matter_targets(text))
        for line_number, line in _without_fenced_code(text):
            for match in LINK_RE.finditer(line):
                candidates.append((line_number, match.group(1)))
            reference_match = REFERENCE_DEFINITION_RE.match(line)
            if reference_match and not reference_match.group(1).startswith("^"):
                candidates.append((line_number, reference_match.group(2)))
        for line_number, raw_target in candidates:
            cleaned_target = _clean_target(raw_target)
            resolved = _link_path(raw_target, source, resolved_root)
            if resolved is None:
                continue
            resolved = resolved.resolve()
            if WINDOWS_ABSOLUTE_RE.match(
                cleaned_target
            ) or cleaned_target.casefold().startswith("file:"):
                failures.append(
                    LinkFailure(
                        line=line_number,
                        source=source,
                        target=raw_target,
                        resolved=resolved,
                        reason="non-portable absolute/file URI target",
                    )
                )
                continue
            try:
                resolved.relative_to(resolved_root)
            except ValueError:
                failures.append(
                    LinkFailure(
                        line=line_number,
                        source=source,
                        target=raw_target,
                        resolved=resolved,
                        reason="local target escapes repository",
                    )
                )
                continue
            if not resolved.exists():
                failures.append(
                    LinkFailure(
                        line=line_number,
                        source=source,
                        target=raw_target,
                        resolved=resolved,
                    )
                )
                continue
            if resolved_allowed is not None:
                managed = resolved in resolved_allowed or (
                    resolved.is_dir()
                    and any(resolved in path.parents for path in resolved_allowed)
                )
                if not managed:
                    failures.append(
                        LinkFailure(
                            line=line_number,
                            source=source,
                            target=raw_target,
                            resolved=resolved,
                            reason="ignored or unmanaged local target",
                        )
                    )
    return failures


def _selected_files(values: list[str], *, include_upstream: bool = False) -> list[Path]:
    if not values:
        return discover_tracked_markdown(include_upstream=include_upstream)

    tracked = discover_tracked_markdown(include_upstream=include_upstream)
    selected: set[Path] = set()
    for value in values:
        candidate = (ROOT / value).resolve()
        if candidate.is_file():
            selected.add(candidate)
            continue
        if candidate.is_dir():
            selected.update(path for path in tracked if candidate in path.parents)
            continue
        raise FileNotFoundError(f"documentation path does not exist: {value}")
    return sorted(selected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="*",
        help="optional Markdown files or directories; default is governed first-party tracked Markdown",
    )
    parser.add_argument(
        "--all-tracked",
        action="store_true",
        help="also scan inherited web/yudao Markdown (not part of the default product-doc gate)",
    )
    args = parser.parse_args(argv)

    try:
        files = _selected_files(args.paths, include_upstream=args.all_tracked)
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"markdown link check setup failed: {exc}", file=sys.stderr)
        return 2

    failures = check_files(files)
    for failure in failures:
        print(failure.render(ROOT), file=sys.stderr)
    print(f"checked {len(files)} Markdown files; broken local targets: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
