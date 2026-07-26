from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DEFAULT_PATHS = (
    "app",
    "vango_harness",
    "tests",
    "docs",
    "scripts",
    "config.yaml",
    "extensions_config.json",
    "data/backups",
)

SKIP_DIRS = {
    ".git",
    ".venv",
    ".pytest_cache",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
}

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_style_key", re.compile(r"\bsk-[A-Za-z0-9]{16,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("github_token", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("coze_pat", re.compile(r"\bpat_[A-Za-z0-9]{20,}\b")),
    ("fastgpt_key", re.compile(r"\bfastgpt-[A-Za-z0-9]{16,}\b", re.IGNORECASE)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b")),
    ("ragflow_api_key_assignment", re.compile(r"\bRAGFLOW_API_KEY\s*[:=]\s*[A-Za-z0-9_-]{8,}\b")),
)


def _iter_files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            continue
        if path.is_file():
            files.append(path)
            continue
        for child in path.rglob("*"):
            if any(part in SKIP_DIRS for part in child.parts):
                continue
            if child.is_file():
                files.append(child)
    return files


def _read_text(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="ignore")


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan repository and local backup text files for high-risk secret patterns.")
    parser.add_argument("paths", nargs="*", default=list(DEFAULT_PATHS))
    args = parser.parse_args()

    findings: list[tuple[str, Path, int, str]] = []
    for path in _iter_files(args.paths):
        text = _read_text(path)
        if text is None:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for name, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append((name, path, lineno, line[:240]))

    if findings:
        for name, path, lineno, preview in findings:
            print(f"{path}:{lineno}: {name}: {preview}")
        print(f"secret leak scan failed: {len(findings)} finding(s)", file=sys.stderr)
        return 1

    print("secret leak scan passed: no high-risk patterns found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
