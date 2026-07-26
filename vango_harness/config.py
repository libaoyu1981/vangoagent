"""配置加载：config.yaml + .env，并做 ${ENV} 替换。"""
from __future__ import annotations

from pathlib import Path

import yaml
from dotenv import load_dotenv

from .secrets.resolver import SecretResolver, resolve_config_value


def _substitute(value):
    return resolve_config_value(value, SecretResolver())


# 内核仅校验框架级必需项；项目/部署相关键（如 biao.pg_dsn、yudao.*、sessions.db）由 app 通过
# load_config(required=[...]) 自行声明 —— 保持 loader 项目中立，不把某个业务键焊进内核。
_REQUIRED = ["default_model", "default_embedding"]


def _get(cfg: dict, dotted: str):
    cur = cfg
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def load_config(path: str | Path = "config.yaml", required: list[str] | None = None) -> dict:
    """加载配置。required：调用方(app)追加的部署/项目必填点路径，缺失/空 → fail-fast。"""
    load_dotenv()  # 读 .env 到环境变量
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cfg = _substitute(raw)
    keys = _REQUIRED + list(required or [])
    missing = [p for p in keys if _get(cfg, p) in (None, "")]
    if missing:
        raise ValueError(f"config.yaml 缺少必填项: {', '.join(missing)}（检查 config.yaml 及 .env 的 ${{}} 替换是否就绪）")
    return cfg
