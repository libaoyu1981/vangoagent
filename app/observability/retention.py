from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from .evidence import stable_hash

CHECKPOINT_SCHEMA_VERSION = "p1h-2.retention-checkpoint.v1"


def build_retention_checkpoint(
    *,
    tenant_id: str,
    run_events: Sequence[Mapping[str, Any]],
    audit_chain: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rows = [dict(row) for row in run_events]
    hashes = [str(row.get("hash") or "") for row in rows if row.get("hash")]
    checkpoint = {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "tenant_id": tenant_id or "default",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "policy": {
            "mode": "checkpoint_only_no_delete",
            "run_events_delete_performed": False,
            "audit_delete_performed": False,
            **dict(policy or {}),
        },
        "run_events": {
            "event_count": len(rows),
            "first_event_at": rows[0].get("created_at") if rows else None,
            "last_event_at": rows[-1].get("created_at") if rows else None,
            "first_hash": hashes[0] if hashes else None,
            "last_hash": hashes[-1] if hashes else None,
            "hash_count": len(hashes),
            "hashes_digest": stable_hash(hashes),
        },
        "audit": dict(audit_chain or {}),
    }
    checkpoint["checkpoint_hash"] = stable_hash(checkpoint)
    return checkpoint


def write_checkpoint(checkpoint: Mapping[str, Any], output_dir: str | Path = "data/retention_checkpoints") -> dict[str, Any]:
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    tenant = str(checkpoint.get("tenant_id") or "default").replace("/", "_").replace("\\", "_")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = target_dir / f"{tenant}-{stamp}.json"
    path.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return {"path": str(path), "checkpoint_hash": checkpoint.get("checkpoint_hash")}


def latest_checkpoint(output_dir: str | Path = "data/retention_checkpoints") -> dict[str, Any] | None:
    target_dir = Path(output_dir)
    if not target_dir.exists():
        return None
    files = sorted(target_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None
    try:
        return json.loads(files[0].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"schema_version": CHECKPOINT_SCHEMA_VERSION, "path": str(files[0]), "readable": False}
