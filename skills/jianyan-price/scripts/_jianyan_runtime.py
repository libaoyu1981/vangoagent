"""Shared runtime helpers for jianyan-analysis scripts."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
INPUT_DIR = Path(os.environ.get("OPENCLAW_INPUT_DIR")
                 or os.environ.get("ARKCLAW_INPUT_DIR")
                 or "/root/.openclaw/workspace/input")
OUTPUT_DIR = Path(os.environ.get("OPENCLAW_OUTPUT_DIR")
                  or os.environ.get("ARKCLAW_OUTPUT_DIR")
                  or "/root/.openclaw/workspace/out")
def dsn() -> str:
    value = (os.environ.get("JIANYAN_DSN") or "").strip()
    if value:
        return value
    value = (os.environ.get("POSTGRES_DSN")
             or os.environ.get("DATABASE_URL")
             or "").strip()
    if value:
        return value
    raise RuntimeError(
        "JIANYAN_DSN, POSTGRES_DSN or DATABASE_URL must be injected by the deployment environment"
    )

def redact_dsn(value: str) -> str:
    if "@" not in value:
        return value
    prefix, suffix = value.rsplit("@", 1)
    scheme_sep = prefix.find("://")
    if scheme_sep < 0:
        return "***@" + suffix
    return prefix[:scheme_sep + 3] + "***@" + suffix


def ensure_package(import_name: str, package_name: str | None = None) -> None:
    try:
        __import__(import_name)
        return
    except ImportError:
        pass
    pkg = package_name or import_name
    pip_probe = subprocess.run([sys.executable, "-m", "pip", "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if pip_probe.returncode != 0:
        if shutil.which("apt-get") and (not hasattr(os, "geteuid") or os.geteuid() == 0):
            print("[依赖] 缺少 pip，尝试 apt-get 安装 python3-pip...", flush=True)
            subprocess.run(["apt-get", "update"], check=True)
            subprocess.run(["apt-get", "install", "-y", "python3-pip"], check=True)
        else:
            raise SystemExit("缺少 pip，且当前环境无法自动安装 python3-pip。")
    print(f"[依赖] 缺少 {pkg}，尝试 pip 安装...", flush=True)
    cmd = [sys.executable, "-m", "pip", "install", "-q", pkg]
    first = subprocess.run(cmd)
    if first.returncode != 0:
        subprocess.run([*cmd[:4], "--break-system-packages", *cmd[4:]], check=True)
    __import__(import_name)
