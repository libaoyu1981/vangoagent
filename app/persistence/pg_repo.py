"""PostgreSQL repositories for platform persistence.

The default deployment still uses SQLite. These classes are activated only by
the persistence factory when PG or dual-write is configured.
"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import psycopg2
import psycopg2.extras
import psycopg2.pool

from app.memory.retrieval import bm25_rank, rrf_fuse
from vango_harness.context import RunContext, WorkspaceBindingError
from vango_harness.messages import ToolCall

from .approval_repo import (
    APPROVAL_IDEMPOTENCY_KEY_VERSION_V2,
    APPROVAL_REQUEST_HASH_VERSION_V2,
    APPROVAL_RESOLUTION_HASH_VERSION_V2,
    ApprovalIdempotencyConflict,
    ApprovalPreconditionFailed,
    _digest,
    _scope_hash,
    approval_request_hash_v2,
    approval_resolution_hash_v2,
)
from .audit_crypto import HMAC_VERSION, chain_date_from_ts, chain_hash, finalize_audit_verification, sign_audit_record, verify_audit_signature
from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    WORKSPACE_BINDING_MISMATCH,
    WORKSPACE_BINDING_REQUIRED,
    WORKSPACE_BINDING_UNTRUSTED,
    WORKSPACE_STATE_INTEGRITY_ERROR,
    canonical_run_event_v2,
    hash_run_event_v2,
    require_workspace_state_authority,
    validate_workspace_state_binding_mode,
    workspace_state_build_edition,
    workspace_state_error,
)
from app.persistence.workspace_state_sqlite import normalize_state_access

PG_SCHEMA_SQL = """
create table if not exists conversations(
  tenant_id text not null,
  id text not null,
  user_id text not null,
  title text,
  project text,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  pinned boolean not null default false,
  primary key(tenant_id, id)
);
create index if not exists idx_pg_conv_tenant_user_project
  on conversations(tenant_id, user_id, project, updated_at desc);

create table if not exists messages(
  id bigserial primary key,
  tenant_id text not null,
  conversation_id text not null,
  role text not null,
  content text,
  meta jsonb not null default '{}'::jsonb,
  created_at timestamptz not null
);
create index if not exists idx_pg_msg_tenant_conv on messages(tenant_id, conversation_id, id);

create table if not exists memory(
  id bigserial primary key,
  tenant_id text not null,
  user_id text not null,
  project text not null,
  type text,
  name text not null,
  content text,
  embedding jsonb not null,
  status text not null default 'approved',
  profile_key text,
  sensitivity text not null default 'internal',
  confidence double precision not null default 1.0,
  source_run_id text,
  source_message_id text,
  creator_user_id text,
  approved_by text,
  approved_at timestamptz,
  rejected_by text,
  rejected_at timestamptz,
  deleted_by text,
  deleted_at timestamptz,
  expires_at timestamptz,
  retention_policy text not null default 'user_managed',
  provenance_json jsonb not null default '{}'::jsonb,
  decision_reason text,
  embedding_version text not null default 'legacy',
  dedupe_key text,
  threat_scan_json jsonb not null default '{}'::jsonb,
  last_recalled_at timestamptz,
  recall_count integer not null default 0,
  recall_score_sum double precision not null default 0,
  recall_last_score double precision not null default 0,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  unique(tenant_id, user_id, project, name)
);
create index if not exists idx_pg_mem_tenant_user_project
  on memory(tenant_id, user_id, project, updated_at desc);
create index if not exists idx_pg_mem_tenant_user_status
  on memory(tenant_id, user_id, project, status);

create table if not exists run_events(
  event_id text primary key,
  tenant_id text not null,
  run_id text not null,
  seq integer not null,
  trace_id text,
  request_id text,
  thread_id text,
  user_id text,
  project text,
  agent_profile text,
  event_type text not null,
  payload_json jsonb not null,
  created_at timestamptz not null,
  hash text not null,
  unique(tenant_id, run_id, seq)
);
create index if not exists idx_pg_run_events_run on run_events(tenant_id, run_id, seq);
create index if not exists idx_pg_run_events_thread on run_events(tenant_id, thread_id, created_at, seq);
create index if not exists idx_pg_run_events_tenant_created on run_events(tenant_id, created_at desc);
create index if not exists idx_pg_run_events_request on run_events(request_id);
create index if not exists idx_pg_run_events_trace on run_events(trace_id);

create table if not exists audit(
  id bigserial primary key,
  tenant_id text not null default 'default',
  chain_date date not null,
  ts text,
  run_id text,
  thread_id text,
  "user" text,
  channel_user text,
  roles jsonb not null default '[]'::jsonb,
  project text,
  intent text,
  question text,
  answer_preview text,
  tool_trace jsonb not null default '[]'::jsonb,
  body text,
  prev_hash text,
  hash text,
  signature text,
  signature_version text
);
create index if not exists idx_pg_audit_thread on audit(tenant_id, thread_id);
create index if not exists idx_pg_audit_run on audit(run_id);
create index if not exists idx_pg_audit_tenant_chain_date on audit(tenant_id, chain_date, id);

create table if not exists approval_requests(
  approval_id text primary key,
  tenant_id text not null,
  run_id text not null,
  trace_id text,
  request_id text,
  thread_id text,
  user_id text not null,
  project text not null,
  tool_name text not null,
  tool_call_id text,
  status text not null,
  idempotency_key text not null,
  args_json jsonb not null,
  draft_json jsonb not null,
  result_json jsonb,
  error text,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  decided_at timestamptz,
  decided_by text,
  decision_reason text,
  unique(tenant_id, project, tool_name, idempotency_key)
);
create index if not exists idx_pg_approvals_run on approval_requests(tenant_id, run_id);
create index if not exists idx_pg_approvals_user_status on approval_requests(tenant_id, user_id, status);
"""

P1_CLOSE_PG_MIGRATION_SQL = """
alter table memory add column if not exists status text not null default 'approved';
alter table memory add column if not exists profile_key text;
alter table memory add column if not exists sensitivity text not null default 'internal';
alter table memory add column if not exists confidence double precision not null default 1.0;
alter table memory add column if not exists source_run_id text;
alter table memory add column if not exists source_message_id text;
alter table memory add column if not exists creator_user_id text;
alter table memory add column if not exists approved_by text;
alter table memory add column if not exists approved_at timestamptz;
alter table memory add column if not exists rejected_by text;
alter table memory add column if not exists rejected_at timestamptz;
alter table memory add column if not exists deleted_by text;
alter table memory add column if not exists deleted_at timestamptz;
alter table memory add column if not exists expires_at timestamptz;
alter table memory add column if not exists retention_policy text not null default 'user_managed';
alter table memory add column if not exists provenance_json jsonb not null default '{}'::jsonb;
alter table memory add column if not exists decision_reason text;
alter table memory add column if not exists embedding_version text not null default 'legacy';
alter table memory add column if not exists dedupe_key text;
alter table memory add column if not exists threat_scan_json jsonb not null default '{}'::jsonb;
alter table memory add column if not exists last_recalled_at timestamptz;
alter table memory add column if not exists recall_count integer not null default 0;
alter table memory add column if not exists recall_score_sum double precision not null default 0;
alter table memory add column if not exists recall_last_score double precision not null default 0;
create index if not exists idx_pg_mem_tenant_user_status
  on memory(tenant_id, user_id, project, status);
create index if not exists idx_pg_mem_profile_status
  on memory(tenant_id, user_id, project, profile_key, status);
create index if not exists idx_pg_mem_dedupe
  on memory(tenant_id, user_id, project, dedupe_key);

create table if not exists versioned_configs(
  domain text not null,
  version integer not null,
  status text not null,
  payload_json jsonb not null,
  diff_json jsonb not null,
  payload_hash text not null,
  created_by text,
  approved_by text,
  applied_by text,
  rolled_back_by text,
  reason text,
  audit_hash text,
  previous_active_version integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key(domain, version)
);
create index if not exists idx_pg_versioned_configs_domain_status
  on versioned_configs(domain, status, version);

create table if not exists knowledge_registry_versions(
  tenant_id text not null default 'default',
  version integer not null,
  payload_json jsonb not null,
  payload_hash text not null,
  status text not null,
  actor text,
  reason text,
  audit_hash text,
  created_at timestamptz not null default now(),
  primary key(tenant_id, version)
);

create table if not exists rag_rollout_versions(
  tenant_id text not null default 'default',
  version integer not null,
  payload_json jsonb not null,
  payload_hash text not null,
  status text not null,
  actor text,
  reason text,
  audit_hash text,
  created_at timestamptz not null default now(),
  primary key(tenant_id, version)
);

create table if not exists rag_eval_reports(
  report_id text primary key,
  tenant_id text not null default 'default',
  knowledge_id text not null,
  status text not null,
  metrics_json jsonb not null default '{}'::jsonb,
  report_hash text not null,
  content_included boolean not null default false,
  secret_included boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists idx_pg_rag_eval_reports_knowledge
  on rag_eval_reports(tenant_id, knowledge_id, created_at desc);

create table if not exists http_mcp_live_contracts(
  contract_id text primary key,
  tenant_id text not null default 'default',
  server_name text not null,
  status text not null,
  contract_hash text not null,
  payload_json jsonb not null,
  oauth_token_included boolean not null default false,
  request_body_included boolean not null default false,
  response_body_included boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists idx_pg_http_mcp_contract_server
  on http_mcp_live_contracts(tenant_id, server_name, created_at desc);

create table if not exists skill_supply_chain_proposals(
  proposal_id text primary key,
  tenant_id text not null default 'default',
  skill_name text,
  status text not null,
  sha256 text not null,
  manifest_json jsonb not null default '{}'::jsonb,
  scan_json jsonb not null default '{}'::jsonb,
  content_included boolean not null default false,
  secret_included boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists idx_pg_skill_supply_chain_status
  on skill_supply_chain_proposals(tenant_id, status, updated_at desc);

create table if not exists sandbox_network_exceptions(
  exception_id text primary key,
  tenant_id text not null default 'default',
  domain text not null,
  endpoint_origin text not null,
  reason text,
  status text not null,
  approved_by text,
  audit_hash text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists idx_pg_sandbox_network_exceptions_status
  on sandbox_network_exceptions(tenant_id, status, endpoint_origin);

create table if not exists memory_policy_versions(
  tenant_id text not null default 'default',
  version integer not null,
  policy_json jsonb not null,
  status text not null,
  actor text,
  reason text,
  audit_hash text,
  created_at timestamptz not null default now(),
  primary key(tenant_id, version)
);

create index if not exists idx_pg_messages_tenant_content
  on messages(tenant_id, conversation_id, created_at);
"""

CORE_STATE_04C5_PG_MIGRATION_SQL = """
alter table conversations add column if not exists installation_scope_id text;
alter table conversations add column if not exists workspace_id text;
alter table conversations add column if not exists profile_key text;
alter table conversations add column if not exists agent_instance_id text;
alter table conversations add column if not exists workspace_version bigint;
alter table conversations add column if not exists agent_instance_version bigint;
alter table conversations add column if not exists scope_version text;
create index if not exists idx_pg_conv_workspace_scope
  on conversations(installation_scope_id, tenant_id, workspace_id, project, profile_key, agent_instance_id);

alter table messages add column if not exists installation_scope_id text;
alter table messages add column if not exists workspace_id text;
alter table messages add column if not exists project text;
alter table messages add column if not exists profile_key text;
alter table messages add column if not exists agent_instance_id text;
alter table messages add column if not exists workspace_version bigint;
alter table messages add column if not exists agent_instance_version bigint;
alter table messages add column if not exists replication_id text;
alter table messages add column if not exists hash_version text;
alter table messages add column if not exists hash_body text;
create unique index if not exists idx_pg_messages_replication_id
  on messages(replication_id) where replication_id is not null;
create index if not exists idx_pg_messages_workspace_scope
  on messages(installation_scope_id, tenant_id, workspace_id, project, profile_key, agent_instance_id, conversation_id, id);

alter table memory add column if not exists installation_scope_id text;
alter table memory add column if not exists workspace_id text;
alter table memory add column if not exists agent_instance_id text;
alter table memory add column if not exists workspace_version bigint;
alter table memory add column if not exists agent_instance_version bigint;
alter table memory add column if not exists replication_id text;
alter table memory add column if not exists hash_version text;
alter table memory add column if not exists hash_body text;
create unique index if not exists idx_pg_memory_replication_id
  on memory(replication_id) where replication_id is not null;
create index if not exists idx_pg_memory_workspace_scope
  on memory(installation_scope_id, tenant_id, workspace_id, project, profile_key, agent_instance_id, updated_at desc);

alter table run_events add column if not exists installation_scope_id text;
alter table run_events add column if not exists workspace_id text;
alter table run_events add column if not exists profile_key text;
alter table run_events add column if not exists agent_instance_id text;
alter table run_events add column if not exists workspace_version bigint;
alter table run_events add column if not exists agent_instance_version bigint;
alter table run_events add column if not exists hash_version text;
alter table run_events add column if not exists hash_body text;
create index if not exists idx_pg_run_events_workspace_run
  on run_events(installation_scope_id, tenant_id, workspace_id, run_id, seq);
do $$
begin
  if not exists (
    select 1 from pg_constraint where conname = 'run_events_v2_scope_complete'
  ) then
    alter table run_events add constraint run_events_v2_scope_complete
      check (
        hash_version is null
        or (
          hash_version = 'workspace-run-event-v2'
          and installation_scope_id is not null
          and tenant_id is not null
          and workspace_id is not null
          and project is not null
          and profile_key is not null
          and agent_instance_id is not null
          and workspace_version is not null
          and agent_instance_version is not null
          and hash_body is not null
        )
      ) not valid;
  end if;
end $$;

alter table audit add column if not exists scope_kind text;
alter table audit add column if not exists installation_scope_id text;
alter table audit add column if not exists workspace_id text;
alter table audit add column if not exists profile_key text;
alter table audit add column if not exists agent_instance_id text;
alter table audit add column if not exists workspace_version bigint;
alter table audit add column if not exists agent_instance_version bigint;
alter table audit add column if not exists hash_version text;
create index if not exists idx_pg_audit_workspace_chain
  on audit(installation_scope_id, tenant_id, workspace_id, chain_date, id);
do $$
begin
  if not exists (
    select 1 from pg_constraint where conname = 'audit_v2_scope_complete'
  ) then
    alter table audit add constraint audit_v2_scope_complete
      check (
        hash_version is null
        or scope_kind = 'platform'
        or (
          scope_kind = 'workspace'
          and installation_scope_id is not null
          and tenant_id is not null
          and workspace_id is not null
          and profile_key is not null
          and agent_instance_id is not null
          and workspace_version is not null
          and agent_instance_version is not null
        )
      ) not valid;
  end if;
end $$;

alter table approval_requests add column if not exists installation_scope_id text;
alter table approval_requests add column if not exists workspace_id text;
alter table approval_requests add column if not exists profile_key text;
alter table approval_requests add column if not exists agent_instance_id text;
alter table approval_requests add column if not exists workspace_version bigint;
alter table approval_requests add column if not exists agent_instance_version bigint;
alter table approval_requests add column if not exists request_hash_version text;
alter table approval_requests add column if not exists request_hash text;
alter table approval_requests add column if not exists idempotency_key_version text;
alter table approval_requests add column if not exists idempotency_scope_hash text;
alter table approval_requests add column if not exists dispatch_state text;
alter table approval_requests add column if not exists active_operation_id text;
create index if not exists idx_pg_approval_requests_workspace_scope
  on approval_requests(installation_scope_id, tenant_id, workspace_id, project, profile_key, agent_instance_id, status);

create table if not exists approval_content_refs(
  content_ref_id text primary key,
  approval_id text not null references approval_requests(approval_id),
  tenant_id text not null,
  installation_scope_id text,
  workspace_id text,
  project text,
  profile_key text,
  agent_instance_id text,
  workspace_version bigint,
  agent_instance_version bigint,
  content_ref text not null,
  redaction_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null
);
create index if not exists idx_pg_approval_content_refs_request
  on approval_content_refs(approval_id);

create table if not exists approval_operations(
  operation_id text primary key,
  approval_id text not null references approval_requests(approval_id),
  tenant_id text not null,
  installation_scope_id text,
  workspace_id text,
  project text,
  profile_key text,
  agent_instance_id text,
  workspace_version bigint,
  agent_instance_version bigint,
  status text not null,
  dispatch_state text not null,
  commit_fence text,
  idempotency_key text,
  request_hash text,
  request_hash_version text,
  resolution_hash text,
  resolution_hash_version text,
  decided_by text,
  decision_reason text,
  expected_version text,
  ticket text,
  result_json jsonb,
  error text,
  created_at timestamptz not null,
  updated_at timestamptz not null
);
create unique index if not exists idx_pg_approval_operations_request_active
  on approval_operations(approval_id)
  where dispatch_state in ('claimed', 'dispatched');
create index if not exists idx_pg_approval_operations_workspace_scope
  on approval_operations(installation_scope_id, tenant_id, workspace_id, project, profile_key, agent_instance_id, status);
do $$
begin
  if not exists (
    select 1 from pg_constraint where conname = 'approval_operations_v2_scope_complete'
  ) then
    alter table approval_operations add constraint approval_operations_v2_scope_complete
      check (
        request_hash_version is null
        or (
          installation_scope_id is not null
          and tenant_id is not null
          and workspace_id is not null
          and project is not null
          and profile_key is not null
          and agent_instance_id is not null
          and workspace_version is not null
          and agent_instance_version is not null
        )
      ) not valid;
  end if;
end $$;
"""

_PG_CORE_STATE_WORKSPACE_VERSION_V2 = 1
_PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2 = 1


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _json_value(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return value


class PgConnectionPool:
    def __init__(
        self,
        dsn: str,
        *,
        minconn: int = 1,
        maxconn: int = 5,
        checkout_timeout: float = 30.0,
    ):
        if not dsn:
            raise ValueError("PostgreSQL DSN is required when persistence PG backend is enabled")
        if minconn < 1 or maxconn < minconn:
            raise ValueError("PostgreSQL pool sizes must satisfy 1 <= minconn <= maxconn")
        if checkout_timeout <= 0:
            raise ValueError("PostgreSQL checkout_timeout must be positive")
        self.dsn = dsn
        self.minconn = minconn
        self.maxconn = maxconn
        self.checkout_timeout = float(checkout_timeout)
        self._pool: psycopg2.pool.ThreadedConnectionPool | None = None
        self._pool_init_lock = threading.Lock()
        self._checkout_slots = threading.BoundedSemaphore(maxconn)

    def _ensure_pool(self) -> psycopg2.pool.ThreadedConnectionPool:
        if self._pool is not None:
            return self._pool
        with self._pool_init_lock:
            if self._pool is None:
                self._pool = psycopg2.pool.ThreadedConnectionPool(
                    self.minconn,
                    self.maxconn,
                    self.dsn,
                    cursor_factory=psycopg2.extras.RealDictCursor,
                )
        return self._pool

    @contextmanager
    def connection(self):
        if not self._checkout_slots.acquire(timeout=self.checkout_timeout):
            raise psycopg2.pool.PoolError(
                "PostgreSQL connection pool checkout timed out"
            )
        try:
            pool = self._ensure_pool()
            con = pool.getconn()
            try:
                yield con
            except Exception:
                try:
                    con.rollback()
                finally:
                    raise
            finally:
                close_connection = bool(con.closed)
                if not close_connection:
                    try:
                        # A pooled connection must never leak transaction or
                        # autocommit state into the next checkout.
                        con.rollback()
                        con.autocommit = False
                    except psycopg2.Error:
                        close_connection = True
                pool.putconn(con, close=close_connection)
        finally:
            self._checkout_slots.release()

    def ensure_schema(self) -> None:
        with self.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(PG_SCHEMA_SQL)
                cur.execute(P1_CLOSE_PG_MIGRATION_SQL)
                cur.execute(CORE_STATE_04C5_PG_MIGRATION_SQL)

    def check(self) -> dict:
        with self.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute("select 1 as ok")
                row = cur.fetchone()
        return {"ok": bool(row and row["ok"] == 1)}

    def close(self) -> None:
        if self._pool is not None:
            self._pool.closeall()
            self._pool = None


def _coerce_pg_pool(pool: PgConnectionPool | str | Any) -> Any:
    if isinstance(pool, PgConnectionPool) or hasattr(pool, "connection"):
        return pool
    return PgConnectionPool(pool)


def _workspace_binding_mode(require_workspace_binding: bool | None) -> tuple[bool, str]:
    return (
        validate_workspace_state_binding_mode(require_workspace_binding),
        workspace_state_build_edition(),
    )


def _context_scope_or_error(ctx: RunContext, *, required: bool) -> Any:
    try:
        if required:
            return ctx.require_workspace_binding(stage="context")
        return ctx.optional_workspace_binding(stage="context")
    except WorkspaceBindingError as exc:
        code = exc.code
        if code not in {
            WORKSPACE_BINDING_REQUIRED,
            WORKSPACE_BINDING_UNTRUSTED,
            WORKSPACE_BINDING_MISMATCH,
        }:
            code = WORKSPACE_BINDING_UNTRUSTED
        raise workspace_state_error(code) from exc


def _scope_values(scope: Any) -> dict[str, Any]:
    try:
        return {
            "installation_scope_id": scope.installation_scope_id,
            "tenant_id": scope.tenant_id,
            "workspace_id": scope.workspace_id,
            "project": scope.project_id,
            "profile_key": scope.profile_key,
            "agent_instance_id": scope.agent_instance_id,
        }
    except AttributeError as exc:
        raise workspace_state_error(WORKSPACE_BINDING_REQUIRED) from exc


def _authority_or_none(authority: object | None) -> Any | None:
    if authority is None:
        return None
    return require_workspace_state_authority(authority)


class PgApprovalRepository:
    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        ensure_schema: bool = True,
        require_workspace_binding: bool | None = None,
    ):
        self.pool = _coerce_pg_pool(pool)
        self._require_workspace_binding, self._build_edition = _workspace_binding_mode(
            require_workspace_binding
        )
        if ensure_schema:
            self.pool.ensure_schema()

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def create_or_get(
        self,
        ctx: RunContext,
        call: ToolCall,
        *,
        idempotency_key: str,
        draft: dict,
    ) -> dict:
        scope_snapshot = _context_scope_or_error(
            ctx,
            required=self._require_workspace_binding,
        )
        if scope_snapshot is not None:
            return self._create_or_get_v2(
                ctx,
                call,
                idempotency_key=idempotency_key,
                draft=draft,
                scope_snapshot=scope_snapshot,
            )
        tenant_id = ctx.tenant_id or "default"
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and project=%s and tool_name=%s and idempotency_key=%s",
                    (tenant_id, ctx.project, call.name, idempotency_key),
                )
                existing = cur.fetchone()
                if existing:
                    con.commit()
                    return self._decode(existing)
                approval_id = str(uuid.uuid4())
                cur.execute(
                    """
                    insert into approval_requests(
                      approval_id,tenant_id,run_id,trace_id,request_id,thread_id,user_id,
                      project,tool_name,tool_call_id,status,idempotency_key,args_json,draft_json,created_at,updated_at
                    ) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s)
                    """,
                    (
                        approval_id,
                        tenant_id,
                        ctx.run_id,
                        ctx.trace_id,
                        ctx.request_id,
                        ctx.thread_id,
                        ctx.identity.user_id,
                        ctx.project,
                        call.name,
                        call.id,
                        "pending",
                        idempotency_key,
                        _json_dumps(call.arguments),
                        _json_dumps(draft),
                        now,
                        now,
                    ),
                )
                cur.execute("select * from approval_requests where approval_id=%s", (approval_id,))
                row = cur.fetchone()
            con.commit()
        return self._decode(row)

    def _create_or_get_v2(
        self,
        ctx: RunContext,
        call: ToolCall,
        *,
        idempotency_key: str,
        draft: dict,
        scope_snapshot: object,
    ) -> dict:
        scope = _scope_values(scope_snapshot)
        now = _now()
        args_digest = _digest(call.arguments or {})
        draft_digest = _digest(draft or {})
        request_hash = approval_request_hash_v2(
            scope=scope,
            workspace_version=_PG_CORE_STATE_WORKSPACE_VERSION_V2,
            agent_instance_version=_PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2,
            tool_name=call.name,
            args_digest=args_digest,
            draft_digest=draft_digest,
            idempotency_key=idempotency_key,
        )
        idempotency_scope_hash = _scope_hash(scope, idempotency_key)
        content_ref = f"approval-content:{uuid.uuid4()}"
        content_ref_id = str(uuid.uuid4())
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    """
                    select * from approval_requests
                    where tenant_id=%s and project=%s and tool_name=%s and idempotency_key=%s
                    """,
                    (scope["tenant_id"], scope["project"], call.name, idempotency_key),
                )
                existing = cur.fetchone()
                if existing:
                    if existing.get("workspace_id") != scope["workspace_id"]:
                        raise workspace_state_error("WORKSPACE_STATE_LEGACY_UNIQUE_CONFLICT")
                    if existing.get("request_hash") == request_hash:
                        con.commit()
                        return self._decode(existing)
                    raise ApprovalIdempotencyConflict()
                approval_id = str(uuid.uuid4())
                cur.execute(
                    """
                    insert into approval_requests(
                      approval_id,tenant_id,run_id,trace_id,request_id,thread_id,user_id,
                      project,tool_name,tool_call_id,status,idempotency_key,args_json,draft_json,
                      created_at,updated_at,installation_scope_id,workspace_id,profile_key,
                      agent_instance_id,workspace_version,agent_instance_version,
                      request_hash_version,request_hash,idempotency_key_version,
                      idempotency_scope_hash,dispatch_state
                    ) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        approval_id,
                        scope["tenant_id"],
                        ctx.run_id,
                        ctx.trace_id,
                        ctx.request_id,
                        ctx.thread_id,
                        ctx.identity.user_id,
                        scope["project"],
                        call.name,
                        call.id,
                        "pending",
                        idempotency_key,
                        _json_dumps({"digest": args_digest, "raw_recorded": False}),
                        _json_dumps(
                            {
                                "digest": draft_digest,
                                "content_ref": content_ref,
                                "classification": (draft or {}).get(
                                    "classification",
                                    "confidential",
                                ),
                            }
                        ),
                        now,
                        now,
                        scope["installation_scope_id"],
                        scope["workspace_id"],
                        scope["profile_key"],
                        scope["agent_instance_id"],
                        _PG_CORE_STATE_WORKSPACE_VERSION_V2,
                        _PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2,
                        APPROVAL_REQUEST_HASH_VERSION_V2,
                        request_hash,
                        APPROVAL_IDEMPOTENCY_KEY_VERSION_V2,
                        idempotency_scope_hash,
                        "pending",
                    ),
                )
                cur.execute(
                    """
                    insert into approval_content_refs(
                      content_ref_id,approval_id,tenant_id,installation_scope_id,workspace_id,
                      project,profile_key,agent_instance_id,workspace_version,
                      agent_instance_version,content_ref,redaction_json,created_at
                    ) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                    """,
                    (
                        content_ref_id,
                        approval_id,
                        scope["tenant_id"],
                        scope["installation_scope_id"],
                        scope["workspace_id"],
                        scope["project"],
                        scope["profile_key"],
                        scope["agent_instance_id"],
                        _PG_CORE_STATE_WORKSPACE_VERSION_V2,
                        _PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2,
                        content_ref,
                        _json_dumps(
                            {
                                "arguments_digest": args_digest,
                                "draft_digest": draft_digest,
                                "raw_recorded": False,
                            }
                        ),
                        now,
                    ),
                )
                cur.execute("select * from approval_requests where approval_id=%s", (approval_id,))
                row = cur.fetchone()
            con.commit()
        return self._decode(row)

    def get(self, tenant_id: str, approval_id: str) -> dict | None:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s",
                    (tenant_id or "default", approval_id),
                )
                row = cur.fetchone()
        return self._decode(row) if row else None

    def list(
        self,
        tenant_id: str,
        *,
        status: str | None = None,
        project: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        tenant_id = tenant_id or "default"
        try:
            limit = int(limit or 100)
        except (TypeError, ValueError):
            limit = 100
        limit = max(1, min(limit, 500))
        sql = "select * from approval_requests where tenant_id=%s"
        params: list[Any] = [tenant_id]
        if status:
            sql += " and status=%s"
            params.append(status)
        if project:
            sql += " and project=%s"
            params.append(project)
        if user_id:
            sql += " and user_id=%s"
            params.append(user_id)
        sql += " order by updated_at desc, created_at desc limit %s"
        params.append(limit)
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [self._decode(row) for row in rows]

    def status_counts(self, tenant_id: str, *, project: str | None = None) -> dict[str, int]:
        tenant_id = tenant_id or "default"
        sql = "select status, count(*) as count from approval_requests where tenant_id=%s"
        params: list[Any] = [tenant_id]
        if project:
            sql += " and project=%s"
            params.append(project)
        sql += " group by status"
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def reject(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None = None,
        *,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        expected_version: str | None = None,
        ticket: str | None = None,
        authority: object | None = None,
    ) -> dict | None:
        return self._begin_decision(
            tenant_id,
            approval_id,
            decided_by,
            reason,
            decision="reject",
            status="rejected",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            expected_version=expected_version,
            ticket=ticket,
            authority=authority,
        )

    def begin_commit(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None = None,
        *,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        expected_version: str | None = None,
        ticket: str | None = None,
        authority: object | None = None,
    ) -> dict | None:
        return self._begin_decision(
            tenant_id,
            approval_id,
            decided_by,
            reason,
            decision="approve",
            status="committing",
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            expected_version=expected_version,
            ticket=ticket,
            authority=authority,
        )

    def _begin_decision(
        self,
        tenant_id: str,
        approval_id: str,
        decided_by: str,
        reason: str | None,
        *,
        decision: str,
        status: str,
        idempotency_key: str | None,
        request_hash: str | None,
        expected_version: str | None,
        ticket: str | None,
        authority: object | None,
    ) -> dict | None:
        snapshot = _authority_or_none(authority)
        if self._require_workspace_binding and snapshot is None:
            raise workspace_state_error(WORKSPACE_BINDING_REQUIRED)
        tenant_id = tenant_id or "default"
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s for update",
                    (tenant_id, approval_id),
                )
                row = cur.fetchone()
                if row is None:
                    con.commit()
                    return None
                if snapshot is not None and (
                    row.get("installation_scope_id") != snapshot.installation_scope_id
                    or row.get("workspace_id") != snapshot.workspace_id
                    or row.get("agent_instance_id") != snapshot.agent_instance_id
                ):
                    con.commit()
                    return None
                is_v2 = row.get("request_hash_version") == APPROVAL_REQUEST_HASH_VERSION_V2
                if is_v2:
                    if not idempotency_key:
                        raise ApprovalPreconditionFailed(
                            "approval_idempotency_key_required",
                            "Approval resolve idempotency key is required.",
                        )
                    expected_hash = approval_resolution_hash_v2(
                        row,
                        decision=decision,
                        reason=reason or "",
                        ticket=ticket or "",
                        expected_version=expected_version or "",
                        idempotency_key=idempotency_key,
                    )
                    if request_hash != expected_hash:
                        raise ApprovalPreconditionFailed(
                            "approval_request_hash_required",
                            "Approval resolve hash is required.",
                        )
                if row["status"] != "pending":
                    con.commit()
                    return self._decode(row)
                operation_id = str(uuid.uuid4())
                commit_fence = str(uuid.uuid4()) if decision == "approve" else None
                cur.execute(
                    """
                    insert into approval_operations(
                      operation_id,approval_id,tenant_id,installation_scope_id,workspace_id,
                      project,profile_key,agent_instance_id,workspace_version,
                      agent_instance_version,status,dispatch_state,commit_fence,
                      idempotency_key,request_hash,request_hash_version,resolution_hash,
                      resolution_hash_version,decided_by,decision_reason,expected_version,
                      ticket,created_at,updated_at
                    ) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        operation_id,
                        approval_id,
                        tenant_id,
                        row.get("installation_scope_id"),
                        row.get("workspace_id"),
                        row.get("project"),
                        row.get("profile_key"),
                        row.get("agent_instance_id"),
                        row.get("workspace_version"),
                        row.get("agent_instance_version"),
                        status,
                        "claimed" if decision == "approve" else "terminal",
                        commit_fence,
                        idempotency_key,
                        row.get("request_hash"),
                        row.get("request_hash_version"),
                        request_hash,
                        APPROVAL_RESOLUTION_HASH_VERSION_V2 if is_v2 else None,
                        decided_by,
                        reason,
                        expected_version,
                        ticket,
                        now,
                        now,
                    ),
                )
                cur.execute(
                    """
                    update approval_requests
                    set status=%s, decided_by=%s, decision_reason=%s, decided_at=%s,
                      updated_at=%s, active_operation_id=%s, dispatch_state=%s
                    where tenant_id=%s and approval_id=%s
                    """,
                    (
                        status,
                        decided_by,
                        reason,
                        now,
                        now,
                        operation_id,
                        "claimed" if decision == "approve" else "terminal",
                        tenant_id,
                        approval_id,
                    ),
                )
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s",
                    (tenant_id, approval_id),
                )
                out = cur.fetchone()
            con.commit()
        decoded = self._decode(out) if out else None
        if decoded is not None:
            decoded["operation_id"] = operation_id
            decoded["commit_fence"] = commit_fence
        return decoded

    def mark_committed(
        self,
        tenant_id: str,
        approval_id: str,
        result: dict,
        *,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        return self._set_terminal(
            tenant_id,
            approval_id,
            "committed",
            result=result,
            authority=authority,
            commit_fence=commit_fence,
        )

    def mark_failed(
        self,
        tenant_id: str,
        approval_id: str,
        error: str,
        *,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        return self._set_terminal(
            tenant_id,
            approval_id,
            "failed",
            error=error,
            authority=authority,
            commit_fence=commit_fence,
        )

    def _decision_update(
        self,
        tenant_id: str,
        approval_id: str,
        status: str,
        *,
        decided_by: str,
        reason: str | None,
        only_pending: bool,
    ) -> dict | None:
        tenant_id = tenant_id or "default"
        now = _now()
        status_clause = " and status='pending'" if only_pending else ""
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    f"""
                    update approval_requests
                    set status=%s, decided_by=%s, decision_reason=%s, decided_at=%s, updated_at=%s
                    where tenant_id=%s and approval_id=%s{status_clause}
                    """,
                    (status, decided_by, reason, now, now, tenant_id, approval_id),
                )
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s",
                    (tenant_id, approval_id),
                )
                row = cur.fetchone()
            con.commit()
        return self._decode(row) if row else None

    def _set_terminal(
        self,
        tenant_id: str,
        approval_id: str,
        status: str,
        *,
        result: dict | None = None,
        error: str | None = None,
        authority: object | None = None,
        commit_fence: str | None = None,
    ) -> dict | None:
        snapshot = _authority_or_none(authority)
        if self._require_workspace_binding and snapshot is None:
            raise workspace_state_error(WORKSPACE_BINDING_REQUIRED)
        tenant_id = tenant_id or "default"
        now = _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s for update",
                    (tenant_id, approval_id),
                )
                request_row = cur.fetchone()
                if request_row is None:
                    con.commit()
                    return None
                if snapshot is not None and (
                    request_row.get("installation_scope_id") != snapshot.installation_scope_id
                    or request_row.get("workspace_id") != snapshot.workspace_id
                    or request_row.get("agent_instance_id") != snapshot.agent_instance_id
                ):
                    con.commit()
                    return None
                is_v2 = request_row.get("request_hash_version") == APPROVAL_REQUEST_HASH_VERSION_V2
                operation_id = request_row.get("active_operation_id")
                if is_v2:
                    if not operation_id or not commit_fence:
                        con.commit()
                        return None
                    cur.execute(
                        """
                        select * from approval_operations
                        where operation_id=%s and approval_id=%s and commit_fence=%s
                        for update
                        """,
                        (operation_id, approval_id, commit_fence),
                    )
                    operation_row = cur.fetchone()
                    if operation_row is None:
                        con.commit()
                        return None
                cur.execute(
                    """
                    update approval_requests
                    set status=%s, result_json=%s::jsonb, error=%s, updated_at=%s,
                      dispatch_state=%s
                    where tenant_id=%s and approval_id=%s
                    """,
                    (
                        status,
                        _json_dumps(result) if result is not None else None,
                        error,
                        now,
                        "terminal",
                        tenant_id,
                        approval_id,
                    ),
                )
                if is_v2:
                    cur.execute(
                        """
                        update approval_operations
                        set status=%s, result_json=%s::jsonb, error=%s,
                          dispatch_state='terminal', updated_at=%s
                        where operation_id=%s
                        """,
                        (
                            status,
                            _json_dumps(result) if result is not None else None,
                            error,
                            now,
                            operation_id,
                        ),
                    )
                cur.execute(
                    "select * from approval_requests where tenant_id=%s and approval_id=%s",
                    (tenant_id, approval_id),
                )
                row = cur.fetchone()
            con.commit()
        return self._decode(row) if row else None

    @staticmethod
    def _decode(row: dict | Any) -> dict:
        out = dict(row)
        for src, dest in (("args_json", "args"), ("draft_json", "draft"), ("result_json", "result")):
            value = out.get(src)
            if value is None:
                out[dest] = None if src == "result_json" else {}
            else:
                out[dest] = _json_value(value, None if src == "result_json" else {})
        return out


class PgAuditRepository:
    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        hmac_secret: str | None = None,
        ensure_schema: bool = True,
        require_workspace_binding: bool | None = None,
    ):
        self.pool = _coerce_pg_pool(pool)
        self.hmac_secret = hmac_secret or None
        self._require_workspace_binding, self._build_edition = _workspace_binding_mode(
            require_workspace_binding
        )
        if ensure_schema:
            self.pool.ensure_schema()

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    async def append_audit(self, record: dict) -> None:
        tenant_id = record.get("tenant_id", "default") or "default"
        chain_date = record.get("chain_date") or chain_date_from_ts(record.get("ts"))
        signature_version = record.get("signature_version")
        signature = record.get("signature")
        if self.hmac_secret and record.get("body") is not None and record.get("hash"):
            signature_version = signature_version or HMAC_VERSION
            signature = signature or sign_audit_record(
                self.hmac_secret,
                tenant_id=tenant_id,
                chain_date=chain_date,
                body=record.get("body") or "",
                prev_hash=record.get("prev_hash") or "",
                hash_value=record.get("hash") or "",
                signature_version=signature_version,
            )
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    """
                    insert into audit(tenant_id,chain_date,ts,run_id,thread_id,"user",channel_user,roles,
                      project,intent,question,answer_preview,tool_trace,body,prev_hash,hash,signature,signature_version)
                    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        tenant_id, chain_date, record.get("ts"), record.get("run_id"), record.get("thread_id"),
                        record.get("user"), record.get("channel_user"),
                        psycopg2.extras.Json(record.get("roles", [])),
                        record.get("project"), record.get("intent"), record.get("question"),
                        record.get("answer_preview"), psycopg2.extras.Json(record.get("tool_trace", [])),
                        record.get("body"), record.get("prev_hash"), record.get("hash"),
                        signature, signature_version,
                    ),
                )
            con.commit()

    def append_audit_chained(self, fields: dict, body: str) -> str:
        tenant_id = fields.get("tenant_id", "default") or "default"
        chain_date = fields.get("chain_date") or chain_date_from_ts(fields.get("ts"))
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("select pg_advisory_xact_lock(85674001)")
                cur.execute("select hash from audit order by id desc limit 1")
                row = cur.fetchone()
                prev = row["hash"] if row else ""
                h = chain_hash(body, prev)
                signature_version = HMAC_VERSION if self.hmac_secret else None
                signature = sign_audit_record(
                    self.hmac_secret,
                    tenant_id=tenant_id,
                    chain_date=chain_date,
                    body=body,
                    prev_hash=prev,
                    hash_value=h,
                    signature_version=signature_version or HMAC_VERSION,
                )
                cur.execute(
                    """
                    insert into audit(tenant_id,chain_date,ts,run_id,thread_id,"user",channel_user,roles,
                      project,intent,question,answer_preview,tool_trace,body,prev_hash,hash,signature,signature_version)
                    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        tenant_id, chain_date, fields.get("ts"), fields.get("run_id"), fields.get("thread_id"),
                        fields.get("user"), fields.get("channel_user"),
                        psycopg2.extras.Json(fields.get("roles", [])),
                        fields.get("project"), fields.get("intent"), fields.get("question"),
                        fields.get("answer_preview"), psycopg2.extras.Json(fields.get("tool_trace", [])),
                        body, prev, h, signature, signature_version,
                    ),
                )
            con.commit()
        return h

    async def last_audit_hash(self, thread_id: str | None = None) -> str:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                if thread_id is None:
                    cur.execute("select hash from audit order by id desc limit 1")
                else:
                    cur.execute("select hash from audit where thread_id=%s order by id desc limit 1", (thread_id,))
                row = cur.fetchone()
        return row["hash"] if row else ""

    def verify_chain(self) -> dict:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(
                    """
                    select id, tenant_id, chain_date, body, prev_hash, hash, signature,
                      signature_version, scope_kind, hash_version
                    from audit order by id
                    """
                )
                rows = cur.fetchall()
        prev, verified, legacy = "", 0, 0
        workspace_v2, platform_v2 = 0, 0
        signature_verified, signature_legacy = 0, 0
        for row in rows:
            ph = row.get("prev_hash") or ""
            body = row.get("body")
            h = row.get("hash")
            rid = row.get("id")
            if body is None:
                if row.get("scope_kind") == "workspace" and row.get("hash_version") == "workspace-audit-v2":
                    workspace_v2 += 1
                elif row.get("scope_kind") == "platform" and row.get("hash_version") == "workspace-audit-platform-v2":
                    platform_v2 += 1
                else:
                    legacy += 1
                if self.hmac_secret:
                    signature_legacy += 1
                prev = h
                continue
            if ph != prev:
                return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "链断裂：prev_hash 不接续（疑删首行/截断）",
                        "verified": verified, "legacy": legacy, "total": len(rows),
                        "workspace_v2": workspace_v2, "platform_v2": platform_v2,
                        "signature_enabled": bool(self.hmac_secret),
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
            if chain_hash(body, ph) != h:
                return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "内容被篡改：hash 重算不匹配",
                        "verified": verified, "legacy": legacy, "total": len(rows),
                        "workspace_v2": workspace_v2, "platform_v2": platform_v2,
                        "signature_enabled": bool(self.hmac_secret),
                        "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
            if self.hmac_secret:
                if not row.get("signature"):
                    signature_legacy += 1
                else:
                    ok = verify_audit_signature(
                        self.hmac_secret,
                        tenant_id=row.get("tenant_id") or "default",
                        chain_date=str(row.get("chain_date")),
                        body=body,
                        prev_hash=ph,
                        hash_value=h,
                        signature=row.get("signature"),
                        signature_version=row.get("signature_version"),
                    )
                    if not ok:
                        return finalize_audit_verification({"ok": False, "break_at": rid, "reason": "签名被篡改：HMAC 校验不匹配",
                                "verified": verified, "legacy": legacy, "total": len(rows),
                                "workspace_v2": workspace_v2, "platform_v2": platform_v2,
                                "signature_enabled": True,
                                "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)
                    signature_verified += 1
            if row.get("scope_kind") == "workspace" and row.get("hash_version") == "workspace-audit-v2":
                workspace_v2 += 1
            elif row.get("scope_kind") == "platform" and row.get("hash_version") == "workspace-audit-platform-v2":
                platform_v2 += 1
            prev = h
            verified += 1
        return finalize_audit_verification({"ok": True, "verified": verified, "legacy": legacy, "total": len(rows),
                "workspace_v2": workspace_v2, "platform_v2": platform_v2,
                "signature_enabled": bool(self.hmac_secret),
                "signature_verified": signature_verified, "signature_legacy": signature_legacy}, self.hmac_secret)

    def list_authz_shadow_mismatches(
        self,
        limit: int = 100,
        user: str | None = None,
        project: str | None = None,
        tenant_id: str | None = None,
    ) -> list[dict]:
        limit = max(1, min(int(limit or 100), 500))
        params: list[Any] = []
        sql = 'select id, tenant_id, ts, "user", project, body from audit where body is not null'
        if tenant_id:
            sql += " and tenant_id=%s"
            params.append(tenant_id)
        sql += " order by id desc limit %s"
        params.append(limit * 20)
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        out: list[dict] = []
        for row in rows:
            if user and row.get("user") != user:
                continue
            if project and row.get("project") != project:
                continue
            try:
                fields = json.loads(row.get("body") or "{}")
            except json.JSONDecodeError:
                continue
            for mismatch in fields.get("authz_shadow_mismatches") or []:
                if not isinstance(mismatch, dict):
                    continue
                out.append(
                    {
                        "audit_id": row["id"],
                        "tenant_id": row["tenant_id"],
                        "ts": row["ts"],
                        "run_id": fields.get("run_id"),
                        "thread_id": fields.get("thread_id"),
                        "user": row["user"],
                        "project": row["project"],
                        "tool": mismatch.get("tool"),
                        "legacy_allowed": mismatch.get("legacy_allowed"),
                        "permission_allowed": mismatch.get("permission_allowed"),
                        "required_permissions": mismatch.get("required_permissions"),
                        "user_permissions": mismatch.get("user_permissions", fields.get("permissions", [])),
                    }
                )
                if len(out) >= limit:
                    return out
        return out


class PgSessionRepository:
    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        ensure_schema: bool = True,
        require_workspace_binding: bool | None = None,
    ):
        self.pool = _coerce_pg_pool(pool)
        self._require_workspace_binding, self._build_edition = _workspace_binding_mode(
            require_workspace_binding
        )
        if ensure_schema:
            self.pool.ensure_schema()

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def _access(self, operation: str, tenant_id: str, **proofs):
        return normalize_state_access(
            operation=operation,
            require_workspace_binding=self._require_workspace_binding,
            build_edition=self._build_edition,
            tenant_id=tenant_id or "default",
            **proofs,
        )

    def create_conversation(
        self,
        user_id: str,
        title: str,
        project: str,
        conv_id: str,
        tenant_id: str = "default",
        *,
        authority=None,
    ) -> str:
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        if access.mode == "authority":
            scope = access.authority
            if scope.project_id != project:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            with self.pool.connection() as con:
                con.autocommit = False
                with con.cursor() as cur:
                    cur.execute(
                        """
                        insert into conversations(
                          id,tenant_id,user_id,title,project,created_at,updated_at,
                          installation_scope_id,workspace_id,profile_key,agent_instance_id,
                          workspace_version,agent_instance_version,scope_version
                        )
                        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        on conflict(tenant_id, id) do nothing
                        """,
                        (
                            conv_id,
                            scope.tenant_id,
                            user_id,
                            (title or "New conversation")[:40],
                            scope.project_id,
                            now,
                            now,
                            scope.installation_scope_id,
                            scope.workspace_id,
                            scope.profile_key,
                            scope.agent_instance_id,
                            scope.workspace_version,
                            scope.agent_instance_version,
                            "workspace-state-v2",
                        ),
                    )
                con.commit()
            return conv_id
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    """
                    insert into conversations(id,tenant_id,user_id,title,project,created_at,updated_at)
                    values(%s,%s,%s,%s,%s,%s,%s)
                    on conflict(tenant_id, id) do nothing
                    """,
                    (conv_id, tenant_id or "default", user_id, (title or "新会话")[:40], project, now, now),
                )
            con.commit()
        return conv_id

    def get_conversation(self, conv_id: str, tenant_id: str = "default") -> dict | None:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute("select * from conversations where id=%s and tenant_id=%s", (conv_id, tenant_id or "default"))
                row = cur.fetchone()
        if not row:
            return None
        out = dict(row)
        out["pinned"] = 1 if out.get("pinned") else 0
        return out

    def list_conversations(
        self, user_id: str, project: str | None = None, limit: int = 50, tenant_id: str = "default"
    ) -> list[dict]:
        params: list[Any] = [tenant_id or "default", user_id]
        sql = "select id,title,project,created_at,updated_at,pinned,tenant_id from conversations where tenant_id=%s and user_id=%s"
        if project:
            sql += " and project=%s"
            params.append(project)
        sql += " order by pinned desc, updated_at desc limit %s"
        params.append(limit)
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        out = [dict(r) for r in rows]
        for row in out:
            row["pinned"] = 1 if row.get("pinned") else 0
        return out

    def rename_conversation(self, conv_id: str, title: str, tenant_id: str = "default") -> None:
        self._execute(
            "update conversations set title=%s, updated_at=%s where id=%s and tenant_id=%s",
            (title[:40], _now(), conv_id, tenant_id or "default"),
        )

    def set_pinned(self, conv_id: str, pinned: bool, tenant_id: str = "default") -> None:
        self._execute(
            "update conversations set pinned=%s where id=%s and tenant_id=%s",
            (bool(pinned), conv_id, tenant_id or "default"),
        )

    def delete_conversation(self, conv_id: str, tenant_id: str = "default") -> None:
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("delete from messages where conversation_id=%s and tenant_id=%s", (conv_id, tenant_id or "default"))
                cur.execute("delete from conversations where id=%s and tenant_id=%s", (conv_id, tenant_id or "default"))
            con.commit()

    def clear_conversation_history(self, conv_id: str, tenant_id: str = "default") -> int:
        tenant = tenant_id or "default"
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("delete from messages where conversation_id=%s and tenant_id=%s", (conv_id, tenant))
                cleared = cur.rowcount or 0
                cur.execute(
                    "update conversations set updated_at=%s where id=%s and tenant_id=%s",
                    (_now(), conv_id, tenant),
                )
            con.commit()
        return int(cleared)

    def add_message(
        self, conv_id: str, role: str, content: str, meta: dict | None = None, tenant_id: str = "default"
    ) -> None:
        self._execute(
            "insert into messages(tenant_id,conversation_id,role,content,meta,created_at) values(%s,%s,%s,%s,%s,%s)",
            (tenant_id or "default", conv_id, role, content, psycopg2.extras.Json(meta or {}), _now()),
        )

    def list_messages(self, conv_id: str, limit: int = 200, tenant_id: str = "default") -> list[dict]:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(
                    "select role,content,meta,created_at,tenant_id from messages "
                    "where tenant_id=%s and conversation_id=%s order by id limit %s",
                    (tenant_id or "default", conv_id, limit),
                )
                rows = cur.fetchall()
        return [{"role": r["role"], "content": r["content"], "meta": _json_value(r.get("meta"), {}),
                 "created_at": str(r["created_at"])} for r in rows]

    def search_messages(
        self,
        user_id: str,
        query: str,
        *,
        project: str | None = None,
        tenant_id: str = "default",
        limit: int = 20,
    ) -> list[dict]:
        q = (query or "").strip()
        if not q:
            return []
        params: list[Any] = [tenant_id or "default", user_id, f"%{q}%"]
        sql = """
            select m.id, m.conversation_id, m.role, m.content, m.created_at, c.title, c.project, c.tenant_id
            from messages m join conversations c on c.tenant_id=m.tenant_id and c.id=m.conversation_id
            where c.tenant_id=%s and c.user_id=%s and m.content ilike %s
        """
        if project:
            sql += " and c.project=%s"
            params.append(project)
        sql += " order by m.id desc limit %s"
        params.append(max(1, int(limit)))
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [dict(row) | {"retrieval_method": "ilike"} for row in rows]

    def truncate(self, conv_id: str, keep: int, tenant_id: str = "default") -> None:
        keep = max(0, int(keep))
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select id from messages where tenant_id=%s and conversation_id=%s order by id",
                    (tenant_id or "default", conv_id),
                )
                ids = [r["id"] for r in cur.fetchall()]
                drop = ids[keep:]
                if drop:
                    cur.execute("delete from messages where id = any(%s)", (drop,))
            con.commit()

    def touch(self, conv_id: str, tenant_id: str = "default") -> None:
        self._execute(
            "update conversations set updated_at=%s where id=%s and tenant_id=%s",
            (_now(), conv_id, tenant_id or "default"),
        )

    def _execute(self, sql: str, params: tuple[Any, ...]) -> None:
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(sql, params)
            con.commit()


class PgMemoryRepository:
    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        ensure_schema: bool = True,
        require_workspace_binding: bool | None = None,
    ):
        self.pool = _coerce_pg_pool(pool)
        self._require_workspace_binding, self._build_edition = _workspace_binding_mode(
            require_workspace_binding
        )
        if ensure_schema:
            self.pool.ensure_schema()

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def _access(self, operation: str, tenant_id: str, **proofs):
        return normalize_state_access(
            operation=operation,
            require_workspace_binding=self._require_workspace_binding,
            build_edition=self._build_edition,
            tenant_id=tenant_id or "default",
            **proofs,
        )

    def add(
        self,
        user_id: str,
        project: str,
        mtype: str,
        name: str,
        content: str,
        embedding: list[float],
        tenant_id: str = "default",
        *,
        status: str = "approved",
        profile_key: str | None = None,
        sensitivity: str = "internal",
        confidence: float = 1.0,
        source_run_id: str | None = None,
        source_message_id: str | None = None,
        creator_user_id: str | None = None,
        approved_by: str | None = None,
        ttl_days: int | None = None,
        expires_at: str | None = None,
        retention_policy: str = "user_managed",
        provenance: dict[str, Any] | None = None,
        embedding_version: str = "legacy",
        dedupe_key: str | None = None,
        threat_scan: dict[str, Any] | None = None,
        authority=None,
    ) -> int:
        if not project:
            raise ValueError("memory.add: project cannot be empty")
        access = self._access("write", tenant_id, authority=authority)
        now = _now()
        approved_at = now if status == "approved" else None
        expires = expires_at
        if ttl_days is not None and not expires:
            expires = (datetime.now() + timedelta(days=max(0, int(ttl_days)))).isoformat(timespec="seconds")
        if access.mode == "authority":
            scope = access.authority
            if scope.project_id != project:
                raise workspace_state_error(WORKSPACE_BINDING_MISMATCH)
            tenant_id = scope.tenant_id
            profile_key = scope.profile_key
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    """
                    insert into memory(
                      tenant_id,user_id,project,type,name,content,embedding,status,profile_key,sensitivity,confidence,
                      source_run_id,source_message_id,creator_user_id,approved_by,approved_at,expires_at,retention_policy,
                      provenance_json,embedding_version,dedupe_key,threat_scan_json,created_at,updated_at,
                      installation_scope_id,workspace_id,agent_instance_id,workspace_version,agent_instance_version
                    )
                    values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    on conflict(tenant_id,user_id,project,name) do update set
                      type=excluded.type, content=excluded.content, embedding=excluded.embedding, status=excluded.status,
                      profile_key=excluded.profile_key, sensitivity=excluded.sensitivity, confidence=excluded.confidence,
                      source_run_id=excluded.source_run_id, source_message_id=excluded.source_message_id,
                      creator_user_id=excluded.creator_user_id, approved_by=excluded.approved_by, approved_at=excluded.approved_at,
                      rejected_by=null, rejected_at=null, deleted_by=null, deleted_at=null,
                      expires_at=excluded.expires_at, retention_policy=excluded.retention_policy,
                      provenance_json=excluded.provenance_json, embedding_version=excluded.embedding_version,
                      dedupe_key=excluded.dedupe_key, threat_scan_json=excluded.threat_scan_json,
                      decision_reason=null, updated_at=excluded.updated_at
                    returning id
                    """,
                    (
                        tenant_id or "default", user_id, project, mtype, name, content, psycopg2.extras.Json(embedding),
                        status, profile_key, sensitivity, float(confidence), source_run_id, source_message_id,
                        creator_user_id or user_id, approved_by, approved_at, expires, retention_policy,
                        psycopg2.extras.Json(provenance or {}), embedding_version, dedupe_key,
                        psycopg2.extras.Json(threat_scan or {}), now, now,
                        access.authority.installation_scope_id if access.mode == "authority" else None,
                        access.authority.workspace_id if access.mode == "authority" else None,
                        access.authority.agent_instance_id if access.mode == "authority" else None,
                        access.authority.workspace_version if access.mode == "authority" else None,
                        access.authority.agent_instance_version if access.mode == "authority" else None,
                    ),
                )
                row = cur.fetchone()
            con.commit()
        return int(row["id"])

    def propose(self, user_id: str, project: str, mtype: str, name: str, content: str, embedding: list[float], tenant_id: str = "default", **kwargs) -> int:
        return self.add(user_id, project, mtype, name, content, embedding, tenant_id=tenant_id, status="pending_review", **kwargs)

    def count(
        self,
        user_id: str,
        project: str,
        tenant_id: str = "default",
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] = ("approved",),
        include_expired: bool = False,
    ) -> int:
        sql, params = self._visible_sql(
            "select count(*) as n from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
        )
        rows = self._fetch(sql, params)
        return int(rows[0]["n"]) if rows else 0

    def list_memories(
        self,
        user_id: str,
        project: str,
        tenant_id: str = "default",
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] | None = None,
        include_deleted: bool = False,
        include_expired: bool = True,
        limit: int = 200,
    ) -> list[dict]:
        sql, params = self._visible_sql(
            "select * from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_deleted=include_deleted,
            include_expired=include_expired,
        )
        sql += " order by updated_at desc limit %s"
        params.append(max(1, int(limit)))
        return [self._row_dict(row) for row in self._fetch(sql, params)]

    def review_queue(self, tenant_id: str = "default", *, project: str | None = None, user_id: str | None = None, limit: int = 100) -> list[dict]:
        sql = "select * from memory where tenant_id=%s and status='pending_review' and deleted_at is null"
        params: list[Any] = [tenant_id or "default"]
        if project:
            sql += " and project=%s"
            params.append(project)
        if user_id:
            sql += " and user_id=%s"
            params.append(user_id)
        sql += " order by updated_at desc limit %s"
        params.append(max(1, int(limit)))
        return [self._row_dict(row) for row in self._fetch(sql, params)]

    def get(self, user_id: str, mem_id: int, tenant_id: str = "default") -> dict | None:
        rows = self._fetch("select * from memory where id=%s and tenant_id=%s and user_id=%s", [mem_id, tenant_id or "default", user_id])
        return self._row_dict(rows[0]) if rows else None

    def approve(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "") -> bool:
        return self._update_state(
            "status='approved', approved_by=%s, approved_at=%s, rejected_by=null, rejected_at=null, decision_reason=%s, updated_at=%s",
            [actor, _now(), reason, _now(), mem_id, tenant_id or "default", user_id],
        )

    def reject(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str, reason: str = "") -> bool:
        return self._update_state(
            "status='rejected', rejected_by=%s, rejected_at=%s, decision_reason=%s, updated_at=%s",
            [actor, _now(), reason, _now(), mem_id, tenant_id or "default", user_id],
        )

    def delete(self, user_id: str, mem_id: int, tenant_id: str = "default", *, actor: str | None = None, reason: str = "", hard: bool = False) -> bool:
        if hard:
            with self.pool.connection() as con:
                con.autocommit = False
                with con.cursor() as cur:
                    cur.execute("delete from memory where id=%s and user_id=%s and tenant_id=%s", (mem_id, user_id, tenant_id or "default"))
                    changed = cur.rowcount > 0
                con.commit()
            return changed
        return self._update_state(
            "status='deleted', deleted_by=%s, deleted_at=%s, decision_reason=%s, updated_at=%s",
            [actor or user_id, _now(), reason, _now(), mem_id, tenant_id or "default", user_id],
        )

    def expire_due(self, tenant_id: str = "default", *, now: str | None = None) -> int:
        rows = self.expire_due_rows(tenant_id=tenant_id, now=now)
        return len(rows)

    def expire_due_rows(self, tenant_id: str = "default", *, now: str | None = None) -> list[dict]:
        now = now or _now()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "select * from memory where tenant_id=%s and status='approved' "
                    "and deleted_at is null and expires_at is not null and expires_at <= %s",
                    (tenant_id or "default", now),
                )
                rows = [dict(row) for row in cur.fetchall()]
                if not rows:
                    con.commit()
                    return []
                cur.execute(
                    "update memory set status='expired', updated_at=%s where tenant_id=%s and status='approved' "
                    "and deleted_at is null and expires_at is not null and expires_at <= %s",
                    (now, tenant_id or "default", now),
                )
            con.commit()
        return [self._row_dict(dict(row) | {"status": "expired", "updated_at": now}) for row in rows]

    def mark_recalled(self, tenant_id: str, user_id: str, project: str, scores: dict[int, float]) -> int:
        if not scores:
            return 0
        now = _now()
        changed = 0
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                for mem_id, score in scores.items():
                    cur.execute(
                        """
                        update memory
                        set last_recalled_at=%s, recall_count=coalesce(recall_count,0)+1,
                            recall_score_sum=coalesce(recall_score_sum,0)+%s,
                            recall_last_score=%s
                        where id=%s and tenant_id=%s and user_id=%s and project=%s and deleted_at is null
                        """,
                        (now, float(score or 0.0), float(score or 0.0), int(mem_id), tenant_id or "default", user_id, project),
                    )
                    changed += cur.rowcount
            con.commit()
        return changed

    def export_user(self, user_id: str, project: str, tenant_id: str = "default") -> dict:
        rows = self.list_memories(user_id, project, tenant_id=tenant_id, statuses=None, include_deleted=True, include_expired=True, limit=1000)
        return {
            "schema_version": "p1-8.memory-export.v1",
            "tenant_id": tenant_id or "default",
            "user_id": user_id,
            "project": project,
            "memory_count": len(rows),
            "content_included": True,
            "items": rows,
        }

    def admin_search(
        self,
        tenant_id: str = "default",
        *,
        project: str | None = None,
        user_id: str | None = None,
        query: str | None = None,
        statuses: tuple[str, ...] | None = None,
        limit: int = 100,
    ) -> list[dict]:
        clauses = ["tenant_id=%s"]
        params: list[Any] = [tenant_id or "default"]
        if project:
            clauses.append("project=%s")
            params.append(project)
        if user_id:
            clauses.append("user_id=%s")
            params.append(user_id)
        if statuses is not None:
            clauses.append(f"status in ({','.join('%s' for _ in statuses)})")
            params.extend(statuses)
        if query:
            clauses.append("(lower(name) like %s or lower(content) like %s)")
            lowered = f"%{query.lower()}%"
            params.extend([lowered, lowered])
        sql = f"select * from memory where {' and '.join(clauses)} order by updated_at desc limit %s"
        params.append(max(1, int(limit)))
        return [self._row_dict(row) for row in self._fetch(sql, params)]

    def search(
        self,
        user_id: str,
        project: str,
        query_emb: list[float],
        top_k: int = 5,
        tenant_id: str = "default",
        *,
        query_text: str = "",
        profile_key: str | None = None,
        min_score: float = 0.0,
    ) -> list[dict]:
        rows = self._active_rows(user_id, project, tenant_id, profile_key=profile_key)
        dense = self._dense_rank(rows, query_emb, min_score=min_score, top_k=max(top_k, top_k * 4))
        lexical = bm25_rank(query_text, rows, top_k=max(top_k, top_k * 4)) if query_text else []
        fused = rrf_fuse(dense, lexical, top_k=top_k) if lexical else dense[:top_k]
        dense_scores = {idx: score for idx, score in dense}
        lexical_scores = {idx: score for idx, score in lexical}
        out = []
        for idx, fused_score in fused:
            item = dict(rows[idx])
            item["score"] = float(dense_scores.get(idx, fused_score))
            item["lexical_score"] = float(lexical_scores.get(idx, 0.0))
            item["rrf_score"] = float(fused_score)
            item["retrieval_method"] = "hybrid_rrf" if lexical else "vector"
            out.append(self._row_dict(item))
        return out

    def search_text(self, user_id: str, project: str, query: str, tenant_id: str = "default", *, profile_key: str | None = None, statuses: tuple[str, ...] = ("approved",), include_expired: bool = False, limit: int = 20) -> list[dict]:
        rows = self._active_rows(user_id, project, tenant_id, profile_key=profile_key, statuses=statuses, include_expired=include_expired)
        ranked = bm25_rank(query, rows, top_k=max(1, int(limit)))
        if ranked:
            return [self._row_dict(dict(rows[idx]) | {"lexical_score": score, "retrieval_method": "bm25"}) for idx, score in ranked]
        lowered = query.lower()
        return [
            self._row_dict(dict(row) | {"lexical_score": 1.0, "retrieval_method": "ilike"})
            for row in rows
            if lowered in str(row.get("content") or "").lower() or lowered in str(row.get("name") or "").lower()
        ][:limit]

    def _active_rows(self, user_id: str, project: str, tenant_id: str, *, profile_key: str | None = None, statuses: tuple[str, ...] = ("approved",), include_expired: bool = False) -> list[dict]:
        sql, params = self._visible_sql(
            "select * from memory",
            user_id,
            project,
            tenant_id,
            profile_key=profile_key,
            statuses=statuses,
            include_expired=include_expired,
        )
        sql += " order by updated_at desc"
        return [dict(row) for row in self._fetch(sql, params)]

    def _dense_rank(self, rows: list[dict], query_emb: list[float], *, min_score: float, top_k: int) -> list[tuple[int, float]]:
        dim = len(query_emb)
        kept, vecs = [], []
        for idx, row in enumerate(rows):
            v = _json_value(row.get("embedding"), [])
            if isinstance(v, list) and len(v) == dim:
                kept.append(idx)
                vecs.append(v)
        if not kept:
            return []
        mat = np.array(vecs, dtype=np.float32)
        mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
        q = np.array(query_emb, dtype=np.float32)
        q = q / (np.linalg.norm(q) + 1e-9)
        scores = mat @ q
        order = np.argsort(-scores)[:top_k]
        return [(kept[i], float(scores[i])) for i in order if float(scores[i]) >= min_score]

    def _visible_sql(
        self,
        prefix: str,
        user_id: str,
        project: str,
        tenant_id: str,
        *,
        profile_key: str | None = None,
        statuses: tuple[str, ...] | None = ("approved",),
        include_deleted: bool = False,
        include_expired: bool = False,
    ) -> tuple[str, list[Any]]:
        clauses = ["tenant_id=%s", "user_id=%s", "project=%s"]
        params: list[Any] = [tenant_id or "default", user_id, project]
        if statuses is not None:
            clauses.append(f"status in ({','.join('%s' for _ in statuses)})")
            params.extend(statuses)
        if not include_deleted:
            clauses.append("deleted_at is null")
        if not include_expired:
            clauses.append("(expires_at is null or expires_at > %s)")
            params.append(_now())
            clauses.append("status != 'expired'")
        if profile_key:
            clauses.append("(profile_key is null or profile_key='' or profile_key=%s)")
            params.append(profile_key)
        return f"{prefix} where {' and '.join(clauses)}", params

    def _update_state(self, set_sql: str, params: list[Any]) -> bool:
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    f"update memory set {set_sql} where id=%s and tenant_id=%s and user_id=%s and deleted_at is null",
                    params,
                )
                changed = cur.rowcount > 0
            con.commit()
        return changed

    def _fetch(self, sql: str, params: list[Any]) -> list[dict]:
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(sql, params)
                return [dict(row) for row in cur.fetchall()]

    def _row_dict(self, row: dict) -> dict:
        data = dict(row)
        data["provenance"] = _json_value(data.pop("provenance_json", None), {})
        data["threat_scan"] = _json_value(data.pop("threat_scan_json", None), {})
        data["expired"] = bool(data.get("expires_at") and str(data.get("expires_at")) <= _now())
        count = int(data.get("recall_count") or 0)
        data["recall_avg_score"] = (float(data.get("recall_score_sum") or 0.0) / count) if count else 0.0
        data["content_included"] = True
        return data


class PgRunEventRepository:
    def __init__(
        self,
        pool: PgConnectionPool | str,
        *,
        ensure_schema: bool = True,
        require_workspace_binding: bool | None = None,
    ):
        self.pool = _coerce_pg_pool(pool)
        self._require_workspace_binding, self._build_edition = _workspace_binding_mode(
            require_workspace_binding
        )
        if ensure_schema:
            self.pool.ensure_schema()

    @property
    def require_workspace_binding(self) -> bool:
        return self._require_workspace_binding

    @property
    def build_edition(self) -> str:
        return self._build_edition

    def append(self, ctx: RunContext, event_type: str, payload: dict | None = None) -> dict:
        scope_snapshot = _context_scope_or_error(
            ctx,
            required=self._require_workspace_binding,
        )
        if scope_snapshot is not None:
            return self._append_v2(ctx, scope_snapshot, event_type, payload)
        tenant_id = ctx.tenant_id or "default"
        payload_json = _json_dumps(payload or {})
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"{tenant_id}:{ctx.run_id}",))
                cur.execute(
                    "select max(seq) as max_seq from run_events where tenant_id=%s and run_id=%s",
                    (tenant_id, ctx.run_id),
                )
                row = cur.fetchone()
                seq = (row["max_seq"] or 0) + 1
                event_id = str(uuid.uuid4())
                created_at = _now()
                fields = {
                    "event_id": event_id,
                    "tenant_id": tenant_id,
                    "run_id": ctx.run_id,
                    "seq": seq,
                    "trace_id": ctx.trace_id,
                    "request_id": ctx.request_id,
                    "thread_id": ctx.thread_id,
                    "user_id": ctx.identity.user_id,
                    "project": ctx.project,
                    "agent_profile": ctx.state.get("agent_profile"),
                    "event_type": event_type,
                    "payload_json": payload_json,
                    "created_at": created_at,
                }
                h = hashlib.sha256(_json_dumps(fields).encode("utf-8")).hexdigest()
                self._insert_event_cur(cur, fields, h)
            con.commit()
        out = dict(fields)
        out["hash"] = h
        out["payload"] = payload or {}
        return out

    def _append_v2(
        self,
        ctx: RunContext,
        scope_snapshot: object,
        event_type: str,
        payload: dict | None = None,
    ) -> dict:
        scope = _scope_values(scope_snapshot)
        payload_json = json.dumps(
            payload or {},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"{scope['tenant_id']}:{ctx.run_id}",))
                cur.execute(
                    "select max(seq) as max_seq from run_events where tenant_id=%s and run_id=%s",
                    (scope["tenant_id"], ctx.run_id),
                )
                row = cur.fetchone()
                seq = (row["max_seq"] or 0) + 1
                event_id = str(uuid.uuid4())
                created_at = _now()
                fields = {
                    "event_id": event_id,
                    "installation_scope_id": scope["installation_scope_id"],
                    "tenant_id": scope["tenant_id"],
                    "workspace_id": scope["workspace_id"],
                    "run_id": ctx.run_id,
                    "seq": seq,
                    "trace_id": ctx.trace_id,
                    "request_id": ctx.request_id,
                    "thread_id": ctx.thread_id,
                    "user_id": ctx.identity.user_id,
                    "project": scope["project"],
                    "profile_key": scope["profile_key"],
                    "agent_instance_id": scope["agent_instance_id"],
                    "event_type": event_type,
                    "payload_json": payload_json,
                    "created_at": created_at,
                    "hash_version": RUN_EVENT_HASH_VERSION_V2,
                }
                hash_body = canonical_run_event_v2(fields)
                h = hashlib.sha256(hash_body.encode("utf-8")).hexdigest()
                self._insert_event_cur(
                    cur,
                    fields
                    | {
                        "agent_profile": scope["profile_key"],
                        "workspace_version": _PG_CORE_STATE_WORKSPACE_VERSION_V2,
                        "agent_instance_version": _PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2,
                        "hash_body": hash_body,
                    },
                    h,
                )
            con.commit()
        out = dict(fields)
        out["agent_profile"] = scope["profile_key"]
        out["workspace_version"] = _PG_CORE_STATE_WORKSPACE_VERSION_V2
        out["agent_instance_version"] = _PG_CORE_STATE_AGENT_INSTANCE_VERSION_V2
        out["hash_body"] = hash_body
        out["hash"] = h
        out["payload"] = payload or {}
        return out

    def insert_event(self, event: dict) -> dict:
        if event.get("hash_version") == RUN_EVENT_HASH_VERSION_V2:
            return self._insert_event_v2(event)
        payload_json = event.get("payload_json") or _json_dumps(event.get("payload") or {})
        fields = {
            "event_id": event["event_id"],
            "tenant_id": event.get("tenant_id") or "default",
            "run_id": event["run_id"],
            "seq": int(event["seq"]),
            "trace_id": event.get("trace_id"),
            "request_id": event.get("request_id"),
            "thread_id": event.get("thread_id"),
            "user_id": event.get("user_id"),
            "project": event.get("project"),
            "agent_profile": event.get("agent_profile"),
            "event_type": event["event_type"],
            "payload_json": payload_json,
            "created_at": event.get("created_at") or _now(),
        }
        h = event.get("hash") or hashlib.sha256(_json_dumps(fields).encode("utf-8")).hexdigest()
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                self._insert_event_cur(cur, fields, h)
            con.commit()
        out = dict(fields)
        out["hash"] = h
        out["payload"] = _json_value(payload_json, {})
        return out

    def _insert_event_v2(self, event: dict) -> dict:
        fields = {
            "event_id": event.get("event_id"),
            "installation_scope_id": event.get("installation_scope_id"),
            "tenant_id": event.get("tenant_id") or "default",
            "workspace_id": event.get("workspace_id"),
            "run_id": event.get("run_id"),
            "seq": int(event.get("seq") or 0),
            "trace_id": event.get("trace_id"),
            "request_id": event.get("request_id"),
            "thread_id": event.get("thread_id"),
            "user_id": event.get("user_id"),
            "project": event.get("project"),
            "profile_key": event.get("profile_key"),
            "agent_instance_id": event.get("agent_instance_id"),
            "event_type": event.get("event_type"),
            "payload_json": event.get("payload_json")
            or json.dumps(
                event.get("payload") or {},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ),
            "created_at": event.get("created_at"),
            "hash_version": RUN_EVENT_HASH_VERSION_V2,
        }
        hash_body = event.get("hash_body")
        if type(hash_body) is not str or not hash_body:
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        if hash_body != canonical_run_event_v2(fields):
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        if event.get("hash") != hash_run_event_v2(fields):
            raise workspace_state_error(WORKSPACE_STATE_INTEGRITY_ERROR)
        with self.pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                self._insert_event_cur(
                    cur,
                    fields
                    | {
                        "agent_profile": event.get("agent_profile") or event.get("profile_key"),
                        "workspace_version": event.get("workspace_version"),
                        "agent_instance_version": event.get("agent_instance_version"),
                        "hash_body": hash_body,
                    },
                    event["hash"],
                )
            con.commit()
        out = dict(event)
        out["payload"] = _json_value(fields["payload_json"], {})
        return out

    @staticmethod
    def _insert_event_cur(cur, fields: dict, h: str) -> None:
        cur.execute(
            """
            insert into run_events(event_id,tenant_id,run_id,seq,trace_id,request_id,thread_id,
              user_id,project,agent_profile,event_type,payload_json,created_at,hash,
              installation_scope_id,workspace_id,profile_key,agent_instance_id,
              workspace_version,agent_instance_version,hash_version,hash_body)
            values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                fields["event_id"], fields["tenant_id"], fields["run_id"], fields["seq"],
                fields["trace_id"], fields["request_id"], fields["thread_id"], fields["user_id"],
                fields["project"], fields["agent_profile"], fields["event_type"],
                psycopg2.extras.Json(_json_value(fields["payload_json"], {})),
                fields["created_at"], h, fields.get("installation_scope_id"),
                fields.get("workspace_id"), fields.get("profile_key"),
                fields.get("agent_instance_id"), fields.get("workspace_version"),
                fields.get("agent_instance_version"), fields.get("hash_version"),
                fields.get("hash_body"),
            ),
        )

    def list_by_run(self, tenant_id: str, run_id: str, limit: int = 500) -> list[dict]:
        limit = max(1, min(int(limit or 500), 1000))
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(
                    "select * from run_events where tenant_id=%s and run_id=%s order by seq limit %s",
                    (tenant_id or "default", run_id, limit),
                )
                rows = cur.fetchall()
        return [self._decode(r) for r in rows]

    def list_by_thread(self, tenant_id: str, thread_id: str, limit: int = 500) -> list[dict]:
        limit = max(1, min(int(limit or 500), 5000))
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                cur.execute(
                    "select * from run_events where tenant_id=%s and thread_id=%s order by created_at, seq limit %s",
                    (tenant_id or "default", thread_id, limit),
                )
                rows = cur.fetchall()
        return [self._decode(r) for r in rows]

    def list_recent(self, tenant_id: str, *, project: str | None = None, limit: int = 500) -> list[dict]:
        limit = max(1, min(int(limit or 500), 5000))
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                if project:
                    cur.execute(
                        """
                        select * from run_events
                        where tenant_id=%s and project=%s
                        order by created_at desc, seq desc
                        limit %s
                        """,
                        (tenant_id or "default", project, limit),
                    )
                else:
                    cur.execute(
                        """
                        select * from run_events
                        where tenant_id=%s
                        order by created_at desc, seq desc
                        limit %s
                        """,
                        (tenant_id or "default", limit),
                    )
                rows = cur.fetchall()
        return [self._decode(r) for r in reversed(rows)]

    def list_recent_all(self, *, project: str | None = None, limit: int = 1000) -> list[dict]:
        limit = max(1, min(int(limit or 1000), 10000))
        with self.pool.connection() as con:
            con.autocommit = True
            with con.cursor() as cur:
                if project:
                    cur.execute(
                        """
                        select * from run_events
                        where project=%s
                        order by created_at desc, seq desc
                        limit %s
                        """,
                        (project, limit),
                    )
                else:
                    cur.execute(
                        """
                        select * from run_events
                        order by created_at desc, seq desc
                        limit %s
                        """,
                        (limit,),
                    )
                rows = cur.fetchall()
        return [self._decode(r) for r in reversed(rows)]

    @staticmethod
    def _decode(row: dict) -> dict:
        out = dict(row)
        payload = _json_value(out.get("payload_json"), {})
        out["payload"] = payload
        out["payload_json"] = _json_dumps(payload)
        out["created_at"] = str(out.get("created_at"))
        return out
