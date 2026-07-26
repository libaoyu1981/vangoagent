from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.im.models import DEFAULT_IM_MAX_ATTEMPTS, CONNECTION_STATES, state_pair_allowed

DDL = """
create table if not exists im_channels(
  channel_id text primary key,
  tenant_id text not null,
  project text not null,
  profile_key text,
  platform text not null,
  name text not null,
  connection_mode text not null,
  status text not null,
  enabled integer not null default 0,
  spec_json text not null,
  previous_spec_json text,
  version integer not null default 1,
  connection_state text not null default 'disabled',
  leader_instance_id text,
  leader_lease_expires_at text,
  last_connected_at text,
  last_heartbeat_at text,
  last_disconnect_reason text,
  reconnect_count integer not null default 0,
  owner_user_id text not null,
  approved_by text,
  approved_at text,
  disabled_by text,
  disabled_at text,
  decision_reason text,
  created_at text not null,
  updated_at text not null,
  unique(tenant_id, project, name)
);
create index if not exists idx_im_channels_scope on im_channels(tenant_id, project, status, enabled);
create index if not exists idx_im_channels_platform on im_channels(platform, connection_mode, enabled);

create table if not exists im_identity_bindings(
  binding_id text primary key,
  tenant_id text not null,
  project text not null,
  platform text not null,
  channel_id text not null,
  platform_user_id_hash text not null,
  platform_user_display_hash text,
  yudao_user_id text not null,
  status text not null,
  version integer not null default 1,
  source text not null,
  binding_proof_id text,
  provider_display_redacted text,
  yudao_display_name text,
  yudao_dept_id text,
  verified_at text,
  approved_by text,
  approved_at text,
  disabled_by text,
  disabled_at text,
  decision_reason text,
  created_at text not null,
  updated_at text not null,
  unique(channel_id, platform_user_id_hash, yudao_user_id)
);
create index if not exists idx_im_bindings_channel on im_identity_bindings(channel_id, status);
create index if not exists idx_im_bindings_user_hash on im_identity_bindings(channel_id, platform_user_id_hash, status);

create table if not exists im_events(
  event_id text primary key,
  channel_id text not null,
  tenant_id text not null,
  platform text not null,
  platform_event_id text,
  platform_user_id_hash text,
  chat_id_hash text,
  chat_type text,
  message_type text,
  ingress_status text not null,
  ack_status text not null,
  dispatch_status text not null,
  reject_reason text,
  duplicate_of_event_id text,
  run_id text,
  approval_id text,
  content_sha256 text,
  content_included integer not null default 0,
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_im_events_channel_created on im_events(channel_id, created_at desc);
create index if not exists idx_im_events_status on im_events(tenant_id, ingress_status, dispatch_status);
create index if not exists idx_im_events_platform_event on im_events(channel_id, platform_event_id);

create table if not exists im_dispatch_queue(
  dispatch_id text primary key,
  event_id text not null,
  channel_id text not null,
  tenant_id text not null,
  status text not null,
  attempt_count integer not null default 0,
  max_attempts integer not null default 3,
  locked_until text,
  next_attempt_at text,
  last_error text,
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_im_dispatch_ready on im_dispatch_queue(tenant_id, channel_id, status, next_attempt_at);
create index if not exists idx_im_dispatch_event on im_dispatch_queue(event_id);

create table if not exists im_delivery_receipts(
  receipt_id text primary key,
  tenant_id text not null,
  channel_id text not null,
  run_id text,
  approval_id text,
  platform_message_id text,
  platform_thread_id text,
  status text not null,
  error text,
  sent_at text,
  raw_sha256 text,
  effect_id text,
  idempotency_key text,
  side_effect_class text,
  reversible_until text,
  compensation_status text,
  content_included integer not null default 0,
  created_at text not null
);
create index if not exists idx_im_receipts_channel on im_delivery_receipts(channel_id, created_at desc);
create table if not exists im_replay(
  channel_id text not null,
  replay_key text not null,
  event_id text,
  created_at text not null,
  expires_at text not null,
  primary key(channel_id, replay_key)
);
create index if not exists idx_im_replay_expires on im_replay(expires_at);

create table if not exists im_action_tokens(
  token_hash text primary key,
  tenant_id text not null,
  channel_id text not null,
  action_type text not null,
  target_id text not null,
  requester_user_id text not null,
  route text not null,
  approver_user_id text,
  approver_platform_user_id_hash text,
  approver_allowlist_ref text,
  used_by_user_id text,
  used_by_platform_user_id_hash text,
  expires_at text not null,
  used_at text,
  created_at text not null
);
create index if not exists idx_im_action_tokens_target on im_action_tokens(tenant_id, channel_id, target_id);

create table if not exists im_rate_limits(
  scope text not null,
  bucket_key text not null,
  count integer not null default 0,
  expires_at text not null,
  primary key(scope, bucket_key)
);
create index if not exists idx_im_rate_limits_expires on im_rate_limits(expires_at);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _now_dt() -> datetime:
    return datetime.now()


def _json_dumps(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True, default=str)


def _json_loads(value: Any, fallback: Any) -> Any:
    if not value:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return value


def _bool(value: Any) -> bool:
    return bool(int(value or 0)) if isinstance(value, int) else bool(value)


class ImStore:
    def __init__(self, db_path: str = "data/im.db"):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(DDL)
            channel_cols = {row["name"] for row in c.execute("pragma table_info(im_channels)").fetchall()}
            if "version" not in channel_cols:
                c.execute("alter table im_channels add column version integer not null default 1")
            binding_cols = {row["name"] for row in c.execute("pragma table_info(im_identity_bindings)").fetchall()}
            if "version" not in binding_cols:
                c.execute("alter table im_identity_bindings add column version integer not null default 1")
            receipt_cols = {row["name"] for row in c.execute("pragma table_info(im_delivery_receipts)").fetchall()}
            for name in ("effect_id", "idempotency_key", "side_effect_class", "reversible_until", "compensation_status"):
                if name not in receipt_cols:
                    c.execute(f"alter table im_delivery_receipts add column {name} text")
            c.execute("drop index if exists idx_im_receipts_effect")
            c.execute(
                "create unique index if not exists idx_im_receipts_effect on im_delivery_receipts(tenant_id, channel_id, effect_id) "
                "where effect_id is not null and effect_id != ''"
            )

    def _conn(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def propose_channel(
        self,
        *,
        tenant_id: str,
        project: str,
        profile_key: str | None,
        owner_user_id: str,
        name: str,
        platform: str,
        connection_mode: str,
        spec: dict[str, Any],
    ) -> dict[str, Any]:
        now = _now()
        tenant = tenant_id or "default"
        channel_id = str(spec.get("channel_id") or "").strip() or f"imch_{uuid.uuid4().hex[:16]}"
        spec = dict(spec)
        spec["channel_id"] = channel_id
        with self._conn() as c:
            row = c.execute(
                "select * from im_channels where tenant_id=? and project=? and name=?",
                (tenant, project, name),
            ).fetchone()
            if row:
                if (row["owner_user_id"] or "") != (owner_user_id or ""):
                    raise ValueError("im_channel_name_exists")
                channel_id = row["channel_id"]
                spec["channel_id"] = channel_id
                c.execute(
                    """
                    update im_channels
                    set profile_key=?, owner_user_id=?, platform=?, connection_mode=?, status='proposed',
                        enabled=0, spec_json=?, previous_spec_json=?, version=?, connection_state='disabled',
                        updated_at=?, decision_reason=null
                    where tenant_id=? and channel_id=?
                    """,
                    (
                        profile_key,
                        owner_user_id,
                        platform,
                        connection_mode,
                        _json_dumps(spec),
                        row["spec_json"],
                        int(row["version"] or 1) + 1,
                        now,
                        tenant,
                        channel_id,
                    ),
                )
            else:
                c.execute(
                    """
                    insert into im_channels(
                      channel_id,tenant_id,project,profile_key,platform,name,connection_mode,status,enabled,
                      spec_json,version,connection_state,owner_user_id,created_at,updated_at
                    ) values(?,?,?,?,?,?,?,'proposed',0,?,1,'disabled',?,?,?)
                    """,
                    (channel_id, tenant, project, profile_key, platform, name, connection_mode, _json_dumps(spec), owner_user_id, now, now),
                )
            row = c.execute("select * from im_channels where tenant_id=? and channel_id=?", (tenant, channel_id)).fetchone()
        return self._row_channel(row)

    def list_channels(
        self,
        tenant_id: str,
        *,
        project: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = "select * from im_channels where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if project:
            sql += " and project=?"
            params.append(project)
        if status:
            sql += " and status=?"
            params.append(status)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, min(int(limit or 100), 500)))
        with self._conn() as c:
            return [self._row_channel(row) for row in c.execute(sql, params).fetchall()]

    def get_channel(self, tenant_id: str | None, channel_id: str) -> dict[str, Any] | None:
        sql = "select * from im_channels where channel_id=?"
        params: list[Any] = [channel_id]
        if tenant_id:
            sql += " and tenant_id=?"
            params.append(tenant_id or "default")
        with self._conn() as c:
            row = c.execute(sql, params).fetchone()
        return self._row_channel(row) if row else None

    def transition_channel(
        self,
        tenant_id: str,
        channel_id: str,
        *,
        action: str,
        actor: str,
        reason: str = "",
        expected_version: int | None = None,
    ) -> dict[str, Any] | None:
        tenant = tenant_id or "default"
        now = _now()
        with self._conn() as c:
            row = c.execute("select * from im_channels where tenant_id=? and channel_id=?", (tenant, channel_id)).fetchone()
            if not row:
                return None
            current = self._row_channel(row)
            status = current["status"]
            enabled = bool(current["enabled"])
            fields = ""
            params: list[Any] = []
            connection_state = current.get("connection_state") or "disabled"
            if action == "approve" and status == "proposed":
                status, enabled = "approved", False
                fields = ", approved_by=?, approved_at=?"
                params.extend([actor, now])
                connection_state = "disabled"
            elif action == "enable" and status in {"approved", "disabled", "rolled_back"}:
                status, enabled = "enabled", True
                connection_state = "connecting" if current.get("connection_mode") == "websocket" else "disabled"
            elif action == "disable" and status in {"approved", "enabled", "disabled"}:
                status, enabled = "disabled", False
                fields = ", disabled_by=?, disabled_at=?"
                params.extend([actor, now])
                connection_state = "disabled"
            elif action == "rollback":
                prev = current.get("previous_spec") or current.get("spec") or {}
                updated = c.execute(
                    """
                    update im_channels
                    set status='rolled_back', enabled=0, version=?, spec_json=?, previous_spec_json=?,
                        connection_state='disabled', leader_instance_id=null, leader_lease_expires_at=null,
                        updated_at=?, decision_reason=?
                    where tenant_id=? and channel_id=?
                      and (? is null or version=?)
                    """,
                    (
                        int(current.get("version") or 1) + 1,
                        _json_dumps(prev),
                        _json_dumps(current.get("spec") or {}),
                        now,
                        reason,
                        tenant,
                        channel_id,
                        expected_version,
                        expected_version,
                    ),
                ).rowcount
                if expected_version is not None and updated != 1:
                    raise ValueError("version_conflict")
                row = c.execute("select * from im_channels where tenant_id=? and channel_id=?", (tenant, channel_id)).fetchone()
                return self._row_channel(row)
            else:
                raise ValueError(f"invalid im channel transition {action} from {status}")
            updated = c.execute(
                f"""
                update im_channels
                set status=?, enabled=?, version=version+1, connection_state=?, updated_at=?, decision_reason=?{fields},
                    leader_instance_id=case when ?=0 then null else leader_instance_id end,
                    leader_lease_expires_at=case when ?=0 then null else leader_lease_expires_at end
                where tenant_id=? and channel_id=? and (? is null or version=?)
                """,
                [
                    status,
                    int(enabled),
                    connection_state,
                    now,
                    reason,
                    *params,
                    int(enabled),
                    int(enabled),
                    tenant,
                    channel_id,
                    expected_version,
                    expected_version,
                ],
            ).rowcount
            if expected_version is not None and updated != 1:
                raise ValueError("version_conflict")
            row = c.execute("select * from im_channels where tenant_id=? and channel_id=?", (tenant, channel_id)).fetchone()
        return self._row_channel(row)

    def update_connection_state(
        self,
        channel_id: str,
        *,
        state: str,
        instance_id: str | None = None,
        disconnect_reason: str = "",
        reconnect_delta: int = 0,
    ) -> dict[str, Any] | None:
        if state not in CONNECTION_STATES:
            raise ValueError("invalid_connection_state")
        now = _now()
        with self._conn() as c:
            c.execute(
                """
                update im_channels
                set connection_state=?, leader_instance_id=coalesce(?, leader_instance_id),
                    last_connected_at=case when ?='connected' then ? else last_connected_at end,
                    last_heartbeat_at=case when ? in ('connected','degraded') then ? else last_heartbeat_at end,
                    last_disconnect_reason=case when ? in ('disabled','disconnected','degraded') then ? else last_disconnect_reason end,
                    reconnect_count=reconnect_count + ?, updated_at=?
                where channel_id=?
                """,
                (state, instance_id, state, now, state, now, state, disconnect_reason, int(reconnect_delta or 0), now, channel_id),
            )
            row = c.execute("select * from im_channels where channel_id=?", (channel_id,)).fetchone()
        return self._row_channel(row) if row else None

    def acquire_leader(self, channel_id: str, *, instance_id: str, lease_seconds: int = 30) -> bool:
        now = _now_dt()
        expires = (now + timedelta(seconds=max(5, int(lease_seconds or 30)))).isoformat(timespec="seconds")
        now_s = now.isoformat(timespec="seconds")
        with self._conn() as c:
            updated = c.execute(
                """
                update im_channels
                set leader_instance_id=?, leader_lease_expires_at=?, connection_state='connected',
                    last_connected_at=coalesce(last_connected_at, ?), last_heartbeat_at=?, updated_at=?
                where channel_id=? and enabled=1 and status='enabled'
                  and (leader_instance_id is null or leader_instance_id=? or leader_lease_expires_at is null or leader_lease_expires_at <= ?)
                """,
                (instance_id, expires, now_s, now_s, now_s, channel_id, instance_id, now_s),
            ).rowcount
        return updated == 1

    def release_leader(self, channel_id: str, *, instance_id: str, reason: str = "") -> bool:
        now = _now()
        with self._conn() as c:
            updated = c.execute(
                """
                update im_channels
                set leader_instance_id=null, leader_lease_expires_at=null, connection_state='disconnected',
                    last_disconnect_reason=?, updated_at=?
                where channel_id=? and leader_instance_id=?
                """,
                (reason, now, channel_id, instance_id),
            ).rowcount
        return updated == 1

    def propose_binding(
        self,
        *,
        tenant_id: str,
        project: str,
        platform: str,
        channel_id: str,
        platform_user_id_hash: str,
        yudao_user_id: str,
        source: str = "admin_import",
        platform_user_display_hash: str = "",
        provider_display_redacted: str = "",
        yudao_display_name: str = "",
        yudao_dept_id: str = "",
        binding_proof_id: str = "",
    ) -> dict[str, Any]:
        now = _now()
        binding_id = f"imb_{uuid.uuid4().hex[:16]}"
        with self._conn() as c:
            c.execute(
                """
                insert into im_identity_bindings(
                  binding_id,tenant_id,project,platform,channel_id,platform_user_id_hash,platform_user_display_hash,
                  yudao_user_id,status,source,binding_proof_id,provider_display_redacted,yudao_display_name,
                  yudao_dept_id,verified_at,created_at,updated_at
                ) values(?,?,?,?,?,?,?,?,'proposed',?,?,?,?,?,?,?,?)
                on conflict(channel_id, platform_user_id_hash, yudao_user_id) do update set
                  status='proposed', source=excluded.source, binding_proof_id=excluded.binding_proof_id,
                  provider_display_redacted=excluded.provider_display_redacted,
                  yudao_display_name=excluded.yudao_display_name, yudao_dept_id=excluded.yudao_dept_id,
                  verified_at=excluded.verified_at, updated_at=excluded.updated_at
                """,
                (
                    binding_id,
                    tenant_id or "default",
                    project,
                    platform,
                    channel_id,
                    platform_user_id_hash,
                    platform_user_display_hash,
                    yudao_user_id,
                    source,
                    binding_proof_id,
                    provider_display_redacted,
                    yudao_display_name,
                    yudao_dept_id,
                    now if source == "yudao_verified_claim" else None,
                    now,
                    now,
                ),
            )
            row = c.execute(
                "select * from im_identity_bindings where channel_id=? and platform_user_id_hash=? and yudao_user_id=?",
                (channel_id, platform_user_id_hash, yudao_user_id),
            ).fetchone()
        return self._row_binding(row)

    def transition_binding(
        self,
        tenant_id: str,
        binding_id: str,
        *,
        action: str,
        actor: str,
        reason: str = "",
        expected_version: int | None = None,
    ) -> dict[str, Any] | None:
        now = _now()
        with self._conn() as c:
            row = c.execute(
                "select * from im_identity_bindings where tenant_id=? and binding_id=?",
                (tenant_id or "default", binding_id),
            ).fetchone()
            if not row:
                return None
            status = row["status"]
            fields = ""
            params: list[Any] = []
            if action == "approve" and status == "proposed":
                status = "approved"
                fields = ", approved_by=?, approved_at=?"
                params.extend([actor, now])
            elif action == "disable" and status in {"proposed", "approved", "disabled"}:
                status = "disabled"
                fields = ", disabled_by=?, disabled_at=?"
                params.extend([actor, now])
            else:
                raise ValueError(f"invalid im binding transition {action} from {status}")
            updated = c.execute(
                f"update im_identity_bindings set status=?, version=version+1, updated_at=?, decision_reason=?{fields} "
                "where tenant_id=? and binding_id=? and (? is null or version=?)",
                [status, now, reason, *params, tenant_id or "default", binding_id, expected_version, expected_version],
            ).rowcount
            if expected_version is not None and updated != 1:
                raise ValueError("version_conflict")
            row = c.execute("select * from im_identity_bindings where tenant_id=? and binding_id=?", (tenant_id or "default", binding_id)).fetchone()
        return self._row_binding(row)

    def list_bindings(
        self,
        tenant_id: str,
        *,
        channel_id: str | None = None,
        project: str | None = None,
        status: str | None = None,
        yudao_user_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = "select * from im_identity_bindings where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        for clause, value in (
            ("channel_id=?", channel_id),
            ("project=?", project),
            ("status=?", status),
            ("yudao_user_id=?", yudao_user_id),
        ):
            if value:
                sql += f" and {clause}"
                params.append(value)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, min(int(limit or 100), 500)))
        with self._conn() as c:
            return [self._row_binding(row) for row in c.execute(sql, params).fetchall()]

    def approved_binding(self, channel_id: str, platform_user_id_hash: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute(
                """
                select * from im_identity_bindings
                where channel_id=? and platform_user_id_hash=? and status='approved'
                order by updated_at desc limit 1
                """,
                (channel_id, platform_user_id_hash),
            ).fetchone()
        return self._row_binding(row) if row else None

    def remember_replay(self, channel_id: str, replay_key: str, *, event_id: str, ttl_seconds: int = 300) -> tuple[bool, str | None]:
        self.purge_replay()
        now = _now_dt()
        expires = (now + timedelta(seconds=max(30, min(int(ttl_seconds or 300), 3600)))).isoformat(timespec="seconds")
        now_s = now.isoformat(timespec="seconds")
        with self._conn() as c:
            try:
                c.execute(
                    "insert into im_replay(channel_id,replay_key,event_id,created_at,expires_at) values(?,?,?,?,?)",
                    (channel_id, replay_key, event_id, now_s, expires),
                )
                return True, None
            except sqlite3.IntegrityError:
                row = c.execute(
                    "select event_id from im_replay where channel_id=? and replay_key=?",
                    (channel_id, replay_key),
                ).fetchone()
                return False, str(row["event_id"] or "") if row else None

    def purge_replay(self) -> int:
        now = _now()
        with self._conn() as c:
            return c.execute("delete from im_replay where expires_at <= ?", (now,)).rowcount

    def record_event(
        self,
        *,
        event_id: str | None = None,
        channel_id: str,
        tenant_id: str,
        platform: str,
        platform_event_id: str = "",
        platform_user_id_hash: str = "",
        chat_id_hash: str = "",
        chat_type: str = "",
        message_type: str = "",
        ingress_status: str,
        dispatch_status: str,
        ack_status: str = "acknowledged",
        reject_reason: str = "",
        duplicate_of_event_id: str = "",
        content_sha256: str = "",
        approval_id: str = "",
    ) -> dict[str, Any]:
        if not state_pair_allowed(ingress_status, dispatch_status):
            raise ValueError("invalid_im_event_state_pair")
        now = _now()
        event_id = event_id or f"imev_{uuid.uuid4().hex[:18]}"
        with self._conn() as c:
            c.execute(
                """
                insert into im_events(
                  event_id,channel_id,tenant_id,platform,platform_event_id,platform_user_id_hash,chat_id_hash,
                  chat_type,message_type,ingress_status,ack_status,dispatch_status,reject_reason,
                  duplicate_of_event_id,approval_id,content_sha256,content_included,created_at,updated_at
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)
                """,
                (
                    event_id,
                    channel_id,
                    tenant_id or "default",
                    platform,
                    platform_event_id,
                    platform_user_id_hash,
                    chat_id_hash,
                    chat_type,
                    message_type,
                    ingress_status,
                    ack_status,
                    dispatch_status,
                    reject_reason,
                    duplicate_of_event_id,
                    approval_id,
                    content_sha256,
                    now,
                    now,
                ),
            )
            row = c.execute("select * from im_events where event_id=?", (event_id,)).fetchone()
        return self._row_event(row)

    def update_event_dispatch(
        self,
        event_id: str,
        *,
        dispatch_status: str,
        run_id: str = "",
        reject_reason: str = "",
        approval_id: str = "",
    ) -> dict[str, Any] | None:
        now = _now()
        with self._conn() as c:
            row = c.execute("select * from im_events where event_id=?", (event_id,)).fetchone()
            if not row:
                return None
            ingress_status = row["ingress_status"]
            if not state_pair_allowed(ingress_status, dispatch_status):
                raise ValueError("invalid_im_event_state_pair")
            c.execute(
                """
                update im_events
                set dispatch_status=?, run_id=coalesce(nullif(?, ''), run_id),
                    reject_reason=coalesce(nullif(?, ''), reject_reason),
                    approval_id=coalesce(nullif(?, ''), approval_id),
                    updated_at=?
                where event_id=?
                """,
                (dispatch_status, run_id, reject_reason, approval_id, now, event_id),
            )
            row = c.execute("select * from im_events where event_id=?", (event_id,)).fetchone()
        return self._row_event(row) if row else None

    def list_events(self, tenant_id: str, *, channel_id: str | None = None, project: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql = "select * from im_events where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if channel_id:
            sql += " and channel_id=?"
            params.append(channel_id)
        if project:
            sql += " and channel_id in (select channel_id from im_channels where tenant_id=? and project=?)"
            params.extend([tenant_id or "default", project])
        sql += " order by created_at desc limit ?"
        params.append(max(1, min(int(limit or 100), 500)))
        with self._conn() as c:
            return [self._row_event(row) for row in c.execute(sql, params).fetchall()]

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("select * from im_events where event_id=?", (event_id,)).fetchone()
        return self._row_event(row) if row else None

    def queue_depth(self, channel_id: str) -> int:
        with self._conn() as c:
            row = c.execute(
                "select count(*) from im_dispatch_queue where channel_id=? and status in ('queued','running','failed')",
                (channel_id,),
            ).fetchone()
        return int(row[0] if row else 0)

    def enqueue_event(self, event_id: str, *, max_attempts: int = DEFAULT_IM_MAX_ATTEMPTS) -> dict[str, Any]:
        now = _now()
        dispatch_id = f"imdq_{uuid.uuid4().hex[:18]}"
        event = self.get_event(event_id)
        if not event:
            raise ValueError("event_not_found")
        with self._conn() as c:
            c.execute(
                """
                insert into im_dispatch_queue(dispatch_id,event_id,channel_id,tenant_id,status,attempt_count,max_attempts,next_attempt_at,created_at,updated_at)
                values(?,?,?,?, 'queued',0,?,?,?,?)
                """,
                (
                    dispatch_id,
                    event_id,
                    event["channel_id"],
                    event["tenant_id"],
                    max(1, int(max_attempts or DEFAULT_IM_MAX_ATTEMPTS)),
                    now,
                    now,
                    now,
                ),
            )
            row = c.execute("select * from im_dispatch_queue where dispatch_id=?", (dispatch_id,)).fetchone()
        return self._row_dispatch(row)

    def lease_next_dispatch(self, *, tenant_id: str | None = None, channel_id: str | None = None, lease_seconds: int = 60) -> dict[str, Any] | None:
        now = _now_dt()
        now_s = now.isoformat(timespec="seconds")
        locked_until = (now + timedelta(seconds=max(5, int(lease_seconds or 60)))).isoformat(timespec="seconds")
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            con.execute("BEGIN IMMEDIATE")
            clauses = ["q.status in ('queued','failed')", "(q.next_attempt_at is null or q.next_attempt_at <= ?)"]
            params: list[Any] = [now_s]
            if tenant_id:
                clauses.append("q.tenant_id=?")
                params.append(tenant_id or "default")
            if channel_id:
                clauses.append("q.channel_id=?")
                params.append(channel_id)
            sql = (
                "select q.* from im_dispatch_queue q "
                "where " + " and ".join(clauses) + " "
                "and not exists (select 1 from im_dispatch_queue r where r.channel_id=q.channel_id "
                "and r.status='running' and (r.locked_until is null or r.locked_until > ?)) "
                "order by q.created_at asc limit 1"
            )
            params.append(now_s)
            row = con.execute(sql, params).fetchone()
            if not row:
                con.execute("COMMIT")
                return None
            con.execute(
                """
                update im_dispatch_queue
                set status='running', attempt_count=attempt_count+1, locked_until=?, updated_at=?
                where dispatch_id=?
                """,
                (locked_until, now_s, row["dispatch_id"]),
            )
            con.execute("update im_events set dispatch_status='running', updated_at=? where event_id=?", (now_s, row["event_id"]))
            out = con.execute("select * from im_dispatch_queue where dispatch_id=?", (row["dispatch_id"],)).fetchone()
            con.execute("COMMIT")
            return self._row_dispatch(out)
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def finish_dispatch(
        self,
        dispatch_id: str,
        *,
        status: str,
        error: str = "",
        run_id: str = "",
        retry_delay_seconds: int = 1,
    ) -> dict[str, Any] | None:
        now_dt = _now_dt()
        now = now_dt.isoformat(timespec="seconds")
        with self._conn() as c:
            row = c.execute("select * from im_dispatch_queue where dispatch_id=?", (dispatch_id,)).fetchone()
            if not row:
                return None
            event_status = status
            next_attempt_at = None
            if status == "failed":
                if int(row["attempt_count"] or 0) >= int(row["max_attempts"] or DEFAULT_IM_MAX_ATTEMPTS):
                    status = "dead_letter"
                    event_status = "dead_letter"
                else:
                    next_attempt_at = (now_dt + timedelta(seconds=max(0, int(retry_delay_seconds or 0)))).isoformat(timespec="seconds")
                    event_status = "failed"
            c.execute(
                """
                update im_dispatch_queue
                set status=?, locked_until=null, next_attempt_at=coalesce(?, next_attempt_at),
                    last_error=?, updated_at=?
                where dispatch_id=?
                """,
                (status, next_attempt_at, error, now, dispatch_id),
            )
            c.execute(
                """
                update im_events
                set dispatch_status=?, run_id=coalesce(nullif(?, ''), run_id),
                    reject_reason=coalesce(nullif(?, ''), reject_reason), updated_at=?
                where event_id=?
                """,
                (event_status, run_id, error, now, row["event_id"]),
            )
            out = c.execute("select * from im_dispatch_queue where dispatch_id=?", (dispatch_id,)).fetchone()
        return self._row_dispatch(out) if out else None

    def list_dispatches(self, tenant_id: str, *, channel_id: str | None = None, project: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql = "select * from im_dispatch_queue where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if channel_id:
            sql += " and channel_id=?"
            params.append(channel_id)
        if project:
            sql += " and channel_id in (select channel_id from im_channels where tenant_id=? and project=?)"
            params.extend([tenant_id or "default", project])
        sql += " order by updated_at desc limit ?"
        params.append(max(1, min(int(limit or 100), 500)))
        with self._conn() as c:
            return [self._row_dispatch(row) for row in c.execute(sql, params).fetchall()]

    def record_delivery_receipt(
        self,
        *,
        tenant_id: str,
        channel_id: str,
        status: str,
        run_id: str = "",
        approval_id: str = "",
        platform_message_id: str = "",
        platform_thread_id: str = "",
        error: str = "",
        raw_sha256: str = "",
        effect_id: str = "",
        idempotency_key: str = "",
        side_effect_class: str = "external_im_message",
        reversible_until: str = "",
        compensation_status: str = "manual",
    ) -> dict[str, Any]:
        now = _now()
        receipt_id = f"imrc_{uuid.uuid4().hex[:18]}"
        with self._conn() as c:
            c.execute(
                """
                insert into im_delivery_receipts(
                  receipt_id,tenant_id,channel_id,run_id,approval_id,platform_message_id,platform_thread_id,
                  status,error,sent_at,raw_sha256,effect_id,idempotency_key,side_effect_class,reversible_until,
                  compensation_status,content_included,created_at
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)
                """,
                (
                    receipt_id,
                    tenant_id or "default",
                    channel_id,
                    run_id,
                    approval_id,
                    platform_message_id,
                    platform_thread_id,
                    status,
                    error,
                    now,
                    raw_sha256,
                    effect_id,
                    idempotency_key,
                    side_effect_class,
                    reversible_until,
                    compensation_status,
                    now,
                ),
            )
            row = c.execute("select * from im_delivery_receipts where receipt_id=?", (receipt_id,)).fetchone()
        return self._row_receipt(row)

    def get_delivery_receipt_by_effect(self, tenant_id: str, channel_id: str, effect_id: str) -> dict[str, Any] | None:
        if not effect_id:
            return None
        with self._conn() as c:
            row = c.execute(
                "select * from im_delivery_receipts where tenant_id=? and channel_id=? and effect_id=?",
                (tenant_id or "default", channel_id, effect_id),
            ).fetchone()
        return self._row_receipt(row) if row else None

    def list_delivery_receipts(self, tenant_id: str, *, channel_id: str | None = None, project: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql = "select * from im_delivery_receipts where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if channel_id:
            sql += " and channel_id=?"
            params.append(channel_id)
        if project:
            sql += " and channel_id in (select channel_id from im_channels where tenant_id=? and project=?)"
            params.extend([tenant_id or "default", project])
        sql += " order by created_at desc limit ?"
        params.append(max(1, min(int(limit or 100), 500)))
        with self._conn() as c:
            return [self._row_receipt(row) for row in c.execute(sql, params).fetchall()]

    def create_action_token(self, *, token_hash: str, tenant_id: str, channel_id: str, action_type: str, target_id: str, requester_user_id: str, route: str, expires_at: str, approver_user_id: str = "", approver_platform_user_id_hash: str = "", approver_allowlist_ref: str = "") -> dict[str, Any]:
        now = _now()
        with self._conn() as c:
            c.execute(
                """
                insert into im_action_tokens(
                  token_hash,tenant_id,channel_id,action_type,target_id,requester_user_id,route,
                  approver_user_id,approver_platform_user_id_hash,approver_allowlist_ref,expires_at,created_at
                ) values(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    token_hash,
                    tenant_id or "default",
                    channel_id,
                    action_type,
                    target_id,
                    requester_user_id,
                    route,
                    approver_user_id,
                    approver_platform_user_id_hash,
                    approver_allowlist_ref,
                    expires_at,
                    now,
                ),
            )
            row = c.execute("select * from im_action_tokens where token_hash=?", (token_hash,)).fetchone()
        return self._row_action_token(row)

    def get_action_token(self, token_hash: str) -> dict[str, Any] | None:
        with self._conn() as c:
            row = c.execute("select * from im_action_tokens where token_hash=?", (token_hash,)).fetchone()
        return self._row_action_token(row) if row else None

    def consume_action_token(self, token_hash: str, *, used_by_user_id: str, used_by_platform_user_id_hash: str) -> dict[str, Any] | None:
        now = _now()
        with self._conn() as c:
            updated = c.execute(
                """
                update im_action_tokens
                set used_by_user_id=?, used_by_platform_user_id_hash=?, used_at=?
                where token_hash=? and used_at is null and expires_at > ?
                """,
                (used_by_user_id, used_by_platform_user_id_hash, now, token_hash, now),
            ).rowcount
            if updated != 1:
                return None
            row = c.execute("select * from im_action_tokens where token_hash=?", (token_hash,)).fetchone()
        return self._row_action_token(row) if row else None

    def rate_limit_hit(self, *, scope: str, bucket_key: str, limit: int, window_seconds: int = 60) -> bool:
        now = _now_dt()
        now_s = now.isoformat(timespec="seconds")
        expires = (now + timedelta(seconds=max(1, int(window_seconds or 60)))).isoformat(timespec="seconds")
        with self._conn() as c:
            c.execute("delete from im_rate_limits where expires_at <= ?", (now_s,))
            row = c.execute(
                "select count, expires_at from im_rate_limits where scope=? and bucket_key=?",
                (scope, bucket_key),
            ).fetchone()
            if not row:
                c.execute(
                    "insert into im_rate_limits(scope,bucket_key,count,expires_at) values(?,?,1,?)",
                    (scope, bucket_key, expires),
                )
                return False
            count = int(row["count"] or 0) + 1
            c.execute(
                "update im_rate_limits set count=? where scope=? and bucket_key=?",
                (count, scope, bucket_key),
            )
            return count > max(1, int(limit or 1))

    def safe_status(self, *, tenant_id: str, project: str | None = None) -> dict[str, Any]:
        channels = [self.safe_channel(row) for row in self.list_channels(tenant_id, project=project)]
        channel_id = channels[0]["channel_id"] if len(channels) == 1 else None
        bindings = [self.safe_binding(row) for row in self.list_bindings(tenant_id, project=project)]
        events = self.list_events(tenant_id, channel_id=channel_id, project=project, limit=50)
        queue = self.list_dispatches(tenant_id, channel_id=channel_id, project=project, limit=50)
        receipts = self.list_delivery_receipts(tenant_id, channel_id=channel_id, project=project, limit=50)
        return {
            "schema_version": "p1h-7.im-status.v1",
            "channels": channels,
            "bindings": bindings,
            "events": events,
            "dispatch_queue": queue,
            "delivery_receipts": receipts,
            "hard_rules": {
                "im_enabled_default": False,
                "identity_binding_required": True,
                "signature_required": True,
                "replay_guard_enabled": True,
                "async_ack_required": True,
                "maker_checker_required": True,
                "content_included": False,
                "arbitrary_command_allowed": False,
                "websocket_default_internal": True,
            },
            "content_included": False,
        }

    @staticmethod
    def safe_channel(channel: dict[str, Any]) -> dict[str, Any]:
        out = dict(channel)
        spec = dict(out.get("spec") or {})
        refs = dict(spec.get("credential_refs") or {})
        spec["credential_refs"] = {
            key: {"ref": value, "plaintext_included": False}
            for key, value in refs.items()
            if value
        }
        out["spec"] = spec
        out["content_included"] = False
        return out

    @staticmethod
    def safe_binding(binding: dict[str, Any]) -> dict[str, Any]:
        out = dict(binding)
        out.pop("provider_display_plaintext", None)
        out["content_included"] = False
        return out

    @staticmethod
    def _row_channel(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["enabled"] = _bool(data.get("enabled"))
        data["spec"] = _json_loads(data.pop("spec_json", None), {})
        data["previous_spec"] = _json_loads(data.pop("previous_spec_json", None), {})
        data["content_included"] = False
        return data

    @staticmethod
    def _row_binding(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["content_included"] = False
        return data

    @staticmethod
    def _row_event(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["content_included"] = _bool(data.get("content_included"))
        return data

    @staticmethod
    def _row_dispatch(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    @staticmethod
    def _row_receipt(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["content_included"] = _bool(data.get("content_included"))
        return data

    @staticmethod
    def _row_action_token(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)
