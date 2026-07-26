from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .evidence import event_family, sanitize_payload

SCHEMA_VERSION = "p1h-2.usage-ledger.v1"

DDL = """
create table if not exists usage_ledger(
  ledger_id integer primary key autoincrement,
  source_event_id text not null unique,
  tenant_id text not null,
  project text,
  profile_key text,
  run_id text not null,
  trace_id text,
  request_id text,
  user_id text,
  event_type text not null,
  family text not null,
  provider text,
  model text,
  tool_name text,
  knowledge_id text,
  input_tokens integer not null default 0,
  output_tokens integer not null default 0,
  total_tokens integer not null default 0,
  model_call_count integer not null default 0,
  tool_call_count integer not null default 0,
  rag_call_count integer not null default 0,
  approval_event_count integer not null default 0,
  budget_blocked_count integer not null default 0,
  cost_usd real not null default 0,
  cost_status text not null,
  cost_source text not null,
  payload_hash text not null,
  created_at text not null
);
create index if not exists idx_usage_ledger_scope on usage_ledger(tenant_id, project, profile_key, created_at);
create index if not exists idx_usage_ledger_run on usage_ledger(tenant_id, run_id, created_at);
create index if not exists idx_usage_ledger_family on usage_ledger(tenant_id, family, created_at);
"""


class UsageLedger:
    def __init__(self, db_path: str, *, model_prices: Mapping[str, Any] | None = None):
        self.db_path = str(db_path)
        self.model_prices = dict(model_prices or {})
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(DDL)

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any]) -> "UsageLedger":
        obs = dict(cfg.get("observability") or {})
        db_path = str(obs.get("usage_ledger_db") or "data/usage_ledger.db")
        prices = obs.get("model_prices") if isinstance(obs.get("model_prices"), Mapping) else {}
        return cls(db_path, model_prices=prices)

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def record_event(self, event: Mapping[str, Any]) -> dict[str, Any] | None:
        row = build_ledger_row(event, self.model_prices)
        if row is None:
            return None
        with self._conn() as con:
            con.execute(
                """
                insert or ignore into usage_ledger(
                  source_event_id, tenant_id, project, profile_key, run_id, trace_id, request_id, user_id,
                  event_type, family, provider, model, tool_name, knowledge_id,
                  input_tokens, output_tokens, total_tokens,
                  model_call_count, tool_call_count, rag_call_count, approval_event_count, budget_blocked_count,
                  cost_usd, cost_status, cost_source, payload_hash, created_at
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    row["source_event_id"],
                    row["tenant_id"],
                    row.get("project"),
                    row.get("profile_key"),
                    row["run_id"],
                    row.get("trace_id"),
                    row.get("request_id"),
                    row.get("user_id"),
                    row["event_type"],
                    row["family"],
                    row.get("provider"),
                    row.get("model"),
                    row.get("tool_name"),
                    row.get("knowledge_id"),
                    row["input_tokens"],
                    row["output_tokens"],
                    row["total_tokens"],
                    row["model_call_count"],
                    row["tool_call_count"],
                    row["rag_call_count"],
                    row["approval_event_count"],
                    row["budget_blocked_count"],
                    row["cost_usd"],
                    row["cost_status"],
                    row["cost_source"],
                    row["payload_hash"],
                    row["created_at"],
                ),
            )
        return row

    def ingest_events(self, events: list[Mapping[str, Any]]) -> int:
        inserted = 0
        for event in events:
            before = self.count()
            self.record_event(event)
            after = self.count()
            if after > before:
                inserted += 1
        return inserted

    def count(self) -> int:
        with self._conn() as con:
            row = con.execute("select count(*) from usage_ledger").fetchone()
        return int(row[0] or 0)

    def query(
        self,
        tenant_id: str,
        *,
        project: str | None = None,
        profile_key: str | None = None,
        run_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        tenant_id = tenant_id or "default"
        limit = max(1, min(int(limit or 200), 1000))
        where = ["tenant_id=?"]
        params: list[Any] = [tenant_id]
        if project:
            where.append("project=?")
            params.append(project)
        if profile_key:
            where.append("profile_key=?")
            params.append(profile_key)
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        where_sql = " and ".join(where)
        with self._conn() as con:
            rows = [
                dict(row)
                for row in con.execute(
                    f"select * from usage_ledger where {where_sql} order by ledger_id desc limit ?",
                    [*params, limit],
                ).fetchall()
            ]
        rows.reverse()
        return {
            "schema_version": SCHEMA_VERSION,
            "scope": {
                "tenant_id": tenant_id,
                "project": project,
                "profile_key": profile_key,
                "run_id": run_id,
            },
            "summary": summarize_rows(rows),
            "rows": rows,
            "payload_included": False,
            "secret_included": False,
        }


def build_ledger_row(event: Mapping[str, Any], model_prices: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    event_type = str(event.get("event_type") or "")
    family = event_family(event_type)
    if family not in {"approval", "budget", "model", "rag", "tool"} and event_type not in {"http_mcp_blocked"}:
        return None
    payload = _payload(event)
    usage = payload.get("usage") if isinstance(payload.get("usage"), Mapping) else {}
    input_tokens = _int(usage.get("input_tokens") or usage.get("prompt_tokens"))
    output_tokens = _int(usage.get("output_tokens") or usage.get("completion_tokens"))
    total_tokens = _int(usage.get("total_tokens") or input_tokens + output_tokens)
    model = _str(payload.get("model"))
    provider = _str(payload.get("provider"))
    if not provider and model:
        provider = _provider_from_model(model)
    cost = _cost_usd(payload, model, input_tokens, output_tokens, model_prices or {})
    sanitized = sanitize_payload(payload)
    return {
        "source_event_id": str(event.get("event_id") or _fallback_event_id(event)),
        "tenant_id": str(event.get("tenant_id") or "default"),
        "project": _str(event.get("project")),
        "profile_key": _str(event.get("agent_profile") or payload.get("profile_key")),
        "run_id": str(event.get("run_id") or ""),
        "trace_id": _str(event.get("trace_id")),
        "request_id": _str(event.get("request_id")),
        "user_id": _str(event.get("user_id")),
        "event_type": event_type,
        "family": family,
        "provider": provider,
        "model": model,
        "tool_name": _str(payload.get("tool_name") or payload.get("name")),
        "knowledge_id": _str(payload.get("knowledge_id")),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "model_call_count": 1 if event_type in {"model_call_finished", "model_request"} else 0,
        "tool_call_count": 1 if event_type == "tool_finished" else 0,
        "rag_call_count": 1 if event_type == "rag_retrieval_completed" else 0,
        "approval_event_count": 1 if family == "approval" else 0,
        "budget_blocked_count": 1 if event_type == "budget_blocked" else 0,
        "cost_usd": cost["cost_usd"],
        "cost_status": cost["cost_status"],
        "cost_source": cost["cost_source"],
        "payload_hash": _stable_hash(sanitized),
        "created_at": str(event.get("created_at") or datetime.now().isoformat(timespec="seconds")),
    }


def summarize_rows(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    totals = defaultdict(float)
    family_counts = defaultdict(int)
    cost_status = defaultdict(int)
    providers = defaultdict(int)
    models = defaultdict(int)
    for row in rows:
        family_counts[str(row.get("family") or "unknown")] += 1
        cost_status[str(row.get("cost_status") or "unknown")] += 1
        if row.get("provider"):
            providers[str(row["provider"])] += 1
        if row.get("model"):
            models[str(row["model"])] += 1
        for key in (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "model_call_count",
            "tool_call_count",
            "rag_call_count",
            "approval_event_count",
            "budget_blocked_count",
            "cost_usd",
        ):
            totals[key] += float(row.get(key) or 0)
    return {
        "ledger_row_count": len(rows),
        "input_tokens": int(totals["input_tokens"]),
        "output_tokens": int(totals["output_tokens"]),
        "total_tokens": int(totals["total_tokens"]),
        "model_call_count": int(totals["model_call_count"]),
        "tool_call_count": int(totals["tool_call_count"]),
        "rag_call_count": int(totals["rag_call_count"]),
        "approval_event_count": int(totals["approval_event_count"]),
        "budget_blocked_count": int(totals["budget_blocked_count"]),
        "cost_usd": round(float(totals["cost_usd"]), 8),
        "cost_status": dict(sorted(cost_status.items())),
        "families": dict(sorted(family_counts.items())),
        "providers": dict(sorted(providers.items())),
        "models": dict(sorted(models.items())),
    }


def _cost_usd(payload: Mapping[str, Any], model: str, input_tokens: int, output_tokens: int, prices: Mapping[str, Any]) -> dict[str, Any]:
    direct = payload.get("cost_usd")
    if direct is not None:
        return {"cost_usd": _float(direct), "cost_status": "reported", "cost_source": "provider_payload"}
    price = prices.get(model) if model else None
    if isinstance(price, Mapping):
        input_price = _float(price.get("input_per_1k") or price.get("input"))
        output_price = _float(price.get("output_per_1k") or price.get("output"))
        cost = input_tokens * input_price / 1000.0 + output_tokens * output_price / 1000.0
        return {"cost_usd": round(cost, 8), "cost_status": "estimated", "cost_source": "configured_model_price"}
    if input_tokens or output_tokens:
        return {"cost_usd": 0.0, "cost_status": "unpriced", "cost_source": "usage_without_price"}
    return {"cost_usd": 0.0, "cost_status": "not_applicable", "cost_source": "non_billable_event"}


def _payload(event: Mapping[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    if isinstance(payload, Mapping):
        return dict(payload)
    raw = event.get("payload_json")
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
            return dict(decoded) if isinstance(decoded, Mapping) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _provider_from_model(model: str) -> str:
    if model.startswith("glm"):
        return "zhipu"
    if model.startswith("gpt"):
        return "openai"
    return "unknown"


def _fallback_event_id(event: Mapping[str, Any]) -> str:
    return _stable_hash(
        {
            "tenant_id": event.get("tenant_id"),
            "run_id": event.get("run_id"),
            "seq": event.get("seq"),
            "event_type": event.get("event_type"),
            "created_at": event.get("created_at"),
        }
    )


def _stable_hash(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
