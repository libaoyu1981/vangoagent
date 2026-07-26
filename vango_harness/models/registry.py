"""Model registry.

The runtime still instantiates ordinary Python model classes from ``use:
module:Class`` rows. ``model_registry`` may add rows from the yudao Admin API,
but those rows are normalized into the same shape as ``config.yaml`` rows.
"""
from __future__ import annotations

import importlib
import logging
from copy import deepcopy
from typing import Any

from .base import ChatModel
from .yudao_registry import load_yudao_api_configs

logger = logging.getLogger(__name__)

_MODELS: dict[str, ChatModel] = {}
_EMBEDDINGS: dict[str, Any] = {}
_REGISTRY_STATUS: dict[str, Any] = {"source": "config"}


def _build(cfg: dict) -> ChatModel:
    module_path, cls_name = cfg["use"].split(":")
    cls = getattr(importlib.import_module(module_path), cls_name)
    kwargs = {k: v for k, v in cfg.items() if k != "use"}
    return cls(**kwargs)


def _source(config: dict) -> str:
    source = str((config.get("model_registry") or {}).get("source") or "config").strip()
    return source if source in {"config", "hybrid", "yudao_api"} else "config"


def _truthy(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _names(rows: list[dict]) -> set[str]:
    return {str(row.get("name")) for row in rows if row.get("name")}


def _set_default(config: dict, cfg_key: str, reg_key: str, rows: list[dict], status: dict[str, Any]) -> None:
    names = _names(rows)
    reg_cfg = config.get("model_registry") or {}
    requested = str(reg_cfg.get(reg_key) or "").strip()
    if requested:
        if requested in names:
            config[cfg_key] = requested
        else:
            status.setdefault("warnings", []).append(f"{reg_key}_not_found:{requested}")
    if rows and config.get(cfg_key) not in names:
        config[cfg_key] = rows[0]["name"]
        status.setdefault("warnings", []).append(f"{cfg_key}_auto_selected:{rows[0]['name']}")


def _resolve_registry_rows(config: dict) -> dict[str, list[dict]]:
    global _REGISTRY_STATUS

    cached = config.get("_model_registry_resolved")
    if cached:
        return cached

    source = _source(config)
    reg_cfg = config.get("model_registry") or {}
    allow_config_fallback = _truthy(reg_cfg.get("allow_config_fallback"), True)
    config_models = list(config.get("models") or [])
    config_embeddings = list(config.get("embeddings") or [])
    rows = {"models": [], "embeddings": []}
    status: dict[str, Any] = {
        "source": source,
        "config_models": len(config_models),
        "config_embeddings": len(config_embeddings),
        "fallback_used": False,
    }

    if source == "config":
        rows = {"models": config_models, "embeddings": config_embeddings}
        status["yudao_api"] = {"enabled": False, "source": "config"}
    else:
        if source == "hybrid":
            rows = {"models": list(config_models), "embeddings": list(config_embeddings)}
            used_names = _names(rows["models"]) | _names(rows["embeddings"])
        else:
            used_names = set()

        yudao_models, yudao_embeddings, yudao_status = load_yudao_api_configs(config, used_names=used_names)
        status["yudao_api"] = yudao_status
        if yudao_models or yudao_embeddings:
            rows["models"].extend(yudao_models)
            rows["embeddings"].extend(yudao_embeddings)
        elif source == "yudao_api" and allow_config_fallback:
            rows = {"models": config_models, "embeddings": config_embeddings}
            status["fallback_used"] = True

    _set_default(config, "default_model", "default_model", rows["models"], status)
    _set_default(config, "default_embedding", "default_embedding", rows["embeddings"], status)
    status["loaded_models"] = len(rows["models"])
    status["loaded_embeddings"] = len(rows["embeddings"])
    _REGISTRY_STATUS = status
    config["_model_registry_resolved"] = rows

    yudao = status.get("yudao_api") or {}
    if source != "config":
        logger.info(
            "yudao registry resolved: models=%s embeddings=%s skipped=%s error=%s",
            yudao.get("loaded_models", 0),
            yudao.get("loaded_embeddings", 0),
            yudao.get("skipped", {}),
            yudao.get("error"),
        )
    return rows


def init_models(config: dict) -> None:
    _MODELS.clear()
    rows = _resolve_registry_rows(config)["models"]
    for m in rows:
        _MODELS[m["name"]] = _build(m)
    if config.get("default_model") not in _MODELS:
        raise RuntimeError(f"default_model not loaded: {config.get('default_model')}")


def get_model(name: str) -> ChatModel:
    return _MODELS[name]


def init_embeddings(config: dict) -> None:
    _EMBEDDINGS.clear()
    rows = _resolve_registry_rows(config)["embeddings"]
    for e in rows:
        _EMBEDDINGS[e["name"]] = _build(e)
    if config.get("default_embedding") not in _EMBEDDINGS:
        raise RuntimeError(f"default_embedding not loaded: {config.get('default_embedding')}")


def get_embedding(name: str):
    return _EMBEDDINGS[name]


def registry_status() -> dict[str, Any]:
    return deepcopy(_REGISTRY_STATUS)
