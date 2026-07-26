from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .ragflow_ingest import RagFlowDocument, RagFlowIngestError, RagFlowIngestionAdapter
from .provider import KnowledgeMapping
from .readiness import REQUIRED_METADATA_KEYS


FILE_CENTER_MANAGED_BY = "vangoagent_file_center"
TERMINAL_FAILURES = {"FAIL", "CANCEL"}
READY_RUN_STATES = {"DONE"}
RUNNING_RUN_STATES = {"RUNNING", "SCHEDULE"}
RUNTIME_SPACE_STATUSES = {"ready_for_gray", "gray", "production"}


DDL = """
create table if not exists agent_knowledge_spaces(
  space_id text primary key,
  tenant_id text not null,
  project text not null,
  profile_key text not null default '',
  knowledge_id text not null,
  display_name text not null,
  status text not null default 'draft',
  provider text not null default 'ragflow',
  provider_dataset_id text,
  embedding_model text,
  chunk_method text not null default 'naive',
  publish_policy text not null default 'auto',
  metadata_json text not null default '{}',
  created_at text not null,
  updated_at text not null,
  unique(tenant_id, project, profile_key, knowledge_id)
);
create index if not exists idx_agent_spaces_project on agent_knowledge_spaces(tenant_id, project, profile_key);

create table if not exists agent_file_assets(
  asset_id text primary key,
  space_id text not null,
  tenant_id text not null,
  project text not null,
  profile_key text not null default '',
  knowledge_id text not null,
  owner_user_id text not null,
  original_name text not null,
  safe_name text not null,
  storage_path text not null,
  checksum text not null,
  size_bytes integer not null,
  mime_type text not null default '',
  ext text not null default '',
  status text not null default 'uploading',
  provider text not null default 'ragflow',
  provider_dataset_id text,
  provider_document_id text,
  provider_run text not null default '',
  provider_progress real not null default 0,
  provider_progress_msg text not null default '',
  chunk_count integer not null default 0,
  token_count integer not null default 0,
  sensitivity text not null default 'internal',
  acl_scope text not null default '',
  source_id text not null,
  doc_version text not null default 'v1',
  data_scope_version text not null default 'default',
  scan_status text not null default 'skipped',
  error_code text not null default '',
  error_detail text not null default '',
  metadata_json text not null default '{}',
  created_at text not null,
  updated_at text not null,
  disabled_at text,
  deleted_at text
);
create index if not exists idx_agent_assets_space on agent_file_assets(tenant_id, project, profile_key, status, updated_at desc);
create index if not exists idx_agent_assets_provider_doc on agent_file_assets(provider_dataset_id, provider_document_id);
create index if not exists idx_agent_assets_source on agent_file_assets(source_id);
create index if not exists idx_agent_assets_checksum on agent_file_assets(tenant_id, project, profile_key, knowledge_id, checksum);

create table if not exists agent_file_index_jobs(
  job_id text primary key,
  asset_id text not null,
  tenant_id text not null,
  project text not null,
  profile_key text not null default '',
  status text not null default 'queued',
  step text not null default 'queued',
  attempts integer not null default 0,
  max_attempts integer not null default 5,
  idempotency_key text not null,
  provider_job_id text,
  error_code text not null default '',
  error_detail text not null default '',
  next_run_at text not null,
  timeout_at text not null,
  created_at text not null,
  updated_at text not null,
  started_at text,
  finished_at text,
  unique(idempotency_key)
);
create index if not exists idx_agent_jobs_due on agent_file_index_jobs(status, next_run_at);
create index if not exists idx_agent_jobs_asset on agent_file_index_jobs(asset_id, created_at desc);
"""


@dataclass(frozen=True)
class FileCenterConfig:
    db_path: str = "data/files.db"
    storage_dir: str = "data/files"
    max_file_bytes: int = 50 * 1024 * 1024
    max_batch_files: int = 20
    max_attempts: int = 5
    poll_interval_seconds: int = 5
    parse_timeout_seconds: int = 900
    tick_seconds: int = 10
    worker_enabled: bool = True
    default_publish_policy: str = "auto"
    default_sensitivity: str = "internal"
    default_chunk_method: str = "naive"
    default_embedding_model: str = ""
    allowed_extensions: tuple[str, ...] = (".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".json", ".xlsx")

    @classmethod
    def from_config(cls, root: dict[str, Any] | None) -> "FileCenterConfig":
        raw = dict((root or {}).get("file_center") or {})
        allowed = raw.get("allowed_extensions")
        return cls(
            db_path=str(raw.get("db") or raw.get("db_path") or "data/files.db"),
            storage_dir=str(raw.get("storage_dir") or "data/files"),
            max_file_bytes=int(raw.get("max_file_bytes") or raw.get("max_file_mb", 50) * 1024 * 1024),
            max_batch_files=int(raw.get("max_batch_files") or 20),
            max_attempts=int(raw.get("max_attempts") or 5),
            poll_interval_seconds=int(raw.get("poll_interval_seconds") or 5),
            parse_timeout_seconds=int(raw.get("parse_timeout_seconds") or 900),
            tick_seconds=int(raw.get("tick_seconds") or 10),
            worker_enabled=bool(raw.get("worker_enabled", True)),
            default_publish_policy=str(raw.get("default_publish_policy") or "auto"),
            default_sensitivity=str(raw.get("default_sensitivity") or "internal"),
            default_chunk_method=str(raw.get("default_chunk_method") or "naive"),
            default_embedding_model=str(raw.get("default_embedding_model") or ""),
            allowed_extensions=_tuple(allowed) if allowed else cls.allowed_extensions,
        )


class FileValidationError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class FileCenterStore:
    def __init__(self, config: FileCenterConfig | None = None):
        self.config = config or FileCenterConfig()
        Path(self.config.db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.config.storage_dir).mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(DDL)

    @contextmanager
    def _conn(self):
        con = sqlite3.connect(self.config.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        try:
            yield con
        except Exception:
            con.rollback()
            raise
        else:
            con.commit()
        finally:
            con.close()

    def ensure_space(self, *, tenant_id: str, project: str, profile_key: str = "", display_name: str = "") -> dict:
        now = _now()
        profile = profile_key or ""
        knowledge_id = knowledge_id_for(project, profile)
        space_id = f"space_{_stable_hash(f'{tenant_id}:{project}:{profile}:{knowledge_id}')[:18]}"
        with self._conn() as c:
            c.execute(
                """
                insert into agent_knowledge_spaces(
                  space_id,tenant_id,project,profile_key,knowledge_id,display_name,status,provider,
                  embedding_model,chunk_method,publish_policy,metadata_json,created_at,updated_at
                )
                values(?,?,?,?,?,?,'draft','ragflow',?,?,?, '{}',?,?)
                on conflict(tenant_id,project,profile_key,knowledge_id) do update set
                  display_name=case when excluded.display_name<>'' then excluded.display_name else display_name end,
                  updated_at=excluded.updated_at
                """,
                (
                    space_id,
                    tenant_id or "default",
                    project,
                    profile,
                    knowledge_id,
                    display_name or f"{project} 文件知识空间",
                    self.config.default_embedding_model,
                    self.config.default_chunk_method,
                    self.config.default_publish_policy,
                    now,
                    now,
                ),
            )
            row = c.execute(
                "select * from agent_knowledge_spaces where tenant_id=? and project=? and profile_key=? and knowledge_id=?",
                (tenant_id or "default", project, profile, knowledge_id),
            ).fetchone()
        return _row_space(row)

    def list_spaces(self, *, tenant_id: str, project: str, profile_key: str = "") -> list[dict]:
        self.ensure_space(tenant_id=tenant_id, project=project, profile_key=profile_key)
        with self._conn() as c:
            rows = c.execute(
                """
                select s.*,
                  (select count(*) from agent_file_assets a where a.space_id=s.space_id and a.status!='deleted') as asset_count,
                  (select count(*) from agent_file_assets a where a.space_id=s.space_id and a.status='ready') as ready_count,
                  (select count(*) from agent_file_assets a where a.space_id=s.space_id and a.status in ('processing','uploading','pending_review')) as processing_count,
                  (select count(*) from agent_file_assets a where a.space_id=s.space_id and a.status='failed') as failed_count
                from agent_knowledge_spaces s
                where s.tenant_id=? and s.project=? and s.profile_key=?
                order by s.updated_at desc
                """,
                (tenant_id or "default", project, profile_key or ""),
            ).fetchall()
        return [_row_space(row) for row in rows]

    def runtime_mappings(
        self,
        *,
        tenant_id: str | None = None,
        project: str | None = None,
        profile_key: str | None = None,
    ) -> list[KnowledgeMapping]:
        clauses = ["provider_dataset_id is not null", "provider_dataset_id<>''"]
        params: list[str] = []
        if tenant_id:
            clauses.append("tenant_id=?")
            params.append(tenant_id)
        if project:
            clauses.append("project=?")
            params.append(project)
        if profile_key is not None:
            clauses.append("profile_key=?")
            params.append(profile_key or "")
        where = " and ".join(clauses)
        with self._conn() as c:
            rows = c.execute(
                f"""
                select *
                from agent_knowledge_spaces
                where {where}
                order by updated_at desc
                """,
                params,
            ).fetchall()
        return [runtime_mapping_from_space(_row_space(row)) for row in rows]

    def set_space_provider_dataset(self, space_id: str, provider_dataset_id: str, *, status: str = "ready_for_gray") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "update agent_knowledge_spaces set provider_dataset_id=?, status=?, updated_at=? where space_id=?",
                (provider_dataset_id, status, now, space_id),
            )
            row = c.execute("select * from agent_knowledge_spaces where space_id=?", (space_id,)).fetchone()
        return _row_space(row)

    def get_space(self, space_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from agent_knowledge_spaces where space_id=?", (space_id,)).fetchone()
        return _row_space(row) if row else None

    def create_asset(
        self,
        *,
        tenant_id: str,
        project: str,
        profile_key: str,
        owner_user_id: str,
        filename: str,
        blob: bytes,
        mime_type: str = "",
        sensitivity: str = "",
        data_scope_version: str = "",
    ) -> tuple[dict, dict | None, bool]:
        safe_name = safe_filename(filename)
        ext = Path(safe_name).suffix.lower()
        checksum = hashlib.sha256(blob).hexdigest()
        space = self.ensure_space(tenant_id=tenant_id, project=project, profile_key=profile_key)
        duplicate = self.find_duplicate(
            tenant_id=tenant_id,
            project=project,
            profile_key=profile_key,
            knowledge_id=space["knowledge_id"],
            checksum=checksum,
        )
        if duplicate:
            return duplicate, None, True

        now = _now()
        asset_id = f"file_{uuid.uuid4().hex[:18]}"
        storage_path = self._asset_path(tenant_id, project, asset_id, safe_name)
        storage_path.parent.mkdir(parents=True, exist_ok=True)
        storage_path.write_bytes(blob)
        job_id = f"filejob_{uuid.uuid4().hex[:18]}"
        idempotency_key = f"{tenant_id}:{project}:{profile_key}:{space['knowledge_id']}:{checksum}:v1"
        timeout_at = (datetime.now() + timedelta(seconds=max(60, self.config.parse_timeout_seconds))).isoformat(timespec="seconds")
        metadata = {
            "original_name": filename,
            "checksum": checksum,
            "managed_by": FILE_CENTER_MANAGED_BY,
        }
        with self._conn() as c:
            c.execute(
                """
                insert into agent_file_assets(
                  asset_id,space_id,tenant_id,project,profile_key,knowledge_id,owner_user_id,
                  original_name,safe_name,storage_path,checksum,size_bytes,mime_type,ext,status,source_id,
                  sensitivity,acl_scope,doc_version,data_scope_version,metadata_json,created_at,updated_at
                )
                values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'uploading',?,?,?,?,?,?,?,?)
                """,
                (
                    asset_id,
                    space["space_id"],
                    tenant_id or "default",
                    project,
                    profile_key or "",
                    space["knowledge_id"],
                    owner_user_id,
                    filename,
                    safe_name,
                    str(storage_path),
                    checksum,
                    len(blob),
                    mime_type or guess_mime_type(safe_name),
                    ext,
                    asset_id,
                    sensitivity or self.config.default_sensitivity,
                    acl_scope_for(project, profile_key),
                    "v1",
                    data_scope_version or "default",
                    _json_dumps(metadata),
                    now,
                    now,
                ),
            )
            c.execute(
                """
                insert into agent_file_index_jobs(
                  job_id,asset_id,tenant_id,project,profile_key,status,step,attempts,max_attempts,
                  idempotency_key,next_run_at,timeout_at,created_at,updated_at
                )
                values(?,?,?,?,?,'queued','queued',0,?,?,?,?,?,?)
                """,
                (
                    job_id,
                    asset_id,
                    tenant_id or "default",
                    project,
                    profile_key or "",
                    self.config.max_attempts,
                    idempotency_key,
                    now,
                    timeout_at,
                    now,
                    now,
                ),
            )
            asset = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
            job = c.execute("select * from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
        return _row_asset(asset), _row_job(job), False

    def find_duplicate(self, *, tenant_id: str, project: str, profile_key: str, knowledge_id: str, checksum: str) -> dict | None:
        with self._conn() as c:
            row = c.execute(
                """
                select * from agent_file_assets
                where tenant_id=? and project=? and profile_key=? and knowledge_id=? and checksum=? and status!='deleted'
                order by created_at desc limit 1
                """,
                (tenant_id or "default", project, profile_key or "", knowledge_id, checksum),
            ).fetchone()
        return _row_asset(row) if row else None

    def list_assets(
        self,
        *,
        tenant_id: str,
        project: str,
        profile_key: str = "",
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        self.ensure_space(tenant_id=tenant_id, project=project, profile_key=profile_key)
        sql = "select * from agent_file_assets where tenant_id=? and project=? and profile_key=? and status!='deleted'"
        params: list[Any] = [tenant_id or "default", project, profile_key or ""]
        if status:
            sql += " and status=?"
            params.append(status)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, min(int(limit), 500)))
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return [_row_asset(row) for row in rows]

    def get_asset(self, tenant_id: str, asset_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from agent_file_assets where tenant_id=? and asset_id=?", (tenant_id or "default", asset_id)).fetchone()
        return _row_asset(row) if row else None

    def get_asset_any_tenant(self, asset_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row) if row else None

    def get_latest_job(self, tenant_id: str, asset_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute(
                "select * from agent_file_index_jobs where tenant_id=? and asset_id=? order by created_at desc limit 1",
                (tenant_id or "default", asset_id),
            ).fetchone()
        return _row_job(row) if row else None

    def get_job(self, tenant_id: str, job_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from agent_file_index_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id)).fetchone()
        return _row_job(row) if row else None

    def enqueue_reindex(self, asset: dict) -> dict:
        now = _now()
        job_id = f"filejob_{uuid.uuid4().hex[:18]}"
        timeout_at = (datetime.now() + timedelta(seconds=max(60, self.config.parse_timeout_seconds))).isoformat(timespec="seconds")
        idempotency_key = f"reindex:{asset['asset_id']}:{uuid.uuid4().hex[:12]}"
        with self._conn() as c:
            c.execute(
                "update agent_file_assets set status='processing', error_code='', error_detail='', updated_at=? where asset_id=?",
                (now, asset["asset_id"]),
            )
            c.execute(
                """
                insert into agent_file_index_jobs(
                  job_id,asset_id,tenant_id,project,profile_key,status,step,attempts,max_attempts,
                  idempotency_key,next_run_at,timeout_at,created_at,updated_at
                )
                values(?,?,?,?,?,'queued','write_metadata',0,?,?,?,?,?,?)
                """,
                (
                    job_id,
                    asset["asset_id"],
                    asset["tenant_id"],
                    asset["project"],
                    asset.get("profile_key") or "",
                    self.config.max_attempts,
                    idempotency_key,
                    now,
                    timeout_at,
                    now,
                    now,
                ),
            )
            row = c.execute("select * from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
        return _row_job(row)

    def claim_due_jobs(self, *, limit: int = 5) -> list[dict]:
        now = _now()
        with self._conn() as c:
            rows = c.execute(
                """
                select * from agent_file_index_jobs
                where status='queued' and next_run_at<=?
                order by next_run_at asc, created_at asc
                limit ?
                """,
                (now, max(1, min(int(limit), 20))),
            ).fetchall()
            jobs = []
            for row in rows:
                updated = c.execute(
                    """
                    update agent_file_index_jobs set status='running', started_at=coalesce(started_at, ?), updated_at=?
                    where job_id=? and status='queued'
                    """,
                    (now, now, row["job_id"]),
                ).rowcount
                if updated == 1:
                    fresh = c.execute("select * from agent_file_index_jobs where job_id=?", (row["job_id"],)).fetchone()
                    jobs.append(_row_job(fresh))
        return jobs

    def set_job_step(self, job_id: str, step: str, *, asset_status: str | None = "processing") -> None:
        now = _now()
        with self._conn() as c:
            c.execute("update agent_file_index_jobs set step=?, status='running', updated_at=? where job_id=?", (step, now, job_id))
            if asset_status:
                row = c.execute("select asset_id from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
                if row:
                    c.execute("update agent_file_assets set status=?, updated_at=? where asset_id=?", (asset_status, now, row["asset_id"]))

    def update_asset_provider(self, asset_id: str, *, provider_dataset_id: str = "", provider_document_id: str = "") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                """
                update agent_file_assets
                set provider_dataset_id=coalesce(nullif(?, ''), provider_dataset_id),
                    provider_document_id=coalesce(nullif(?, ''), provider_document_id),
                    updated_at=?
                where asset_id=?
                """,
                (provider_dataset_id, provider_document_id, now, asset_id),
            )
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row)

    def update_asset_provider_status(self, asset_id: str, doc: RagFlowDocument, *, status: str | None = None) -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                """
                update agent_file_assets
                set provider_run=?, provider_progress=?, provider_progress_msg=?, chunk_count=?, token_count=?,
                    status=coalesce(?, status), updated_at=?
                where asset_id=?
                """,
                (
                    doc.run,
                    float(doc.progress or 0),
                    doc.progress_msg or "",
                    int(doc.chunk_count or 0),
                    int(doc.token_count or 0),
                    status,
                    now,
                    asset_id,
                ),
            )
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row)

    def reschedule_job(self, job_id: str, *, step: str, delay_seconds: int, detail: str = "") -> None:
        now = datetime.now()
        next_run_at = (now + timedelta(seconds=max(1, int(delay_seconds)))).isoformat(timespec="seconds")
        with self._conn() as c:
            c.execute(
                """
                update agent_file_index_jobs
                set status='queued', step=?, next_run_at=?, error_detail=?, updated_at=?
                where job_id=?
                """,
                (step, next_run_at, detail[:240], now.isoformat(timespec="seconds"), job_id),
            )

    def finish_job(self, job_id: str, *, asset_status: str = "ready") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "update agent_file_index_jobs set status='succeeded', step='done', finished_at=?, updated_at=? where job_id=?",
                (now, now, job_id),
            )
            row = c.execute("select asset_id from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
            if row:
                c.execute(
                    "update agent_file_assets set status=?, error_code='', error_detail='', updated_at=? where asset_id=?",
                    (asset_status, now, row["asset_id"]),
                )
            fresh = c.execute("select * from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
        return _row_job(fresh)

    def fail_or_retry_job(self, job_id: str, *, code: str, detail: str, permanent: bool = False) -> dict:
        now = datetime.now()
        with self._conn() as c:
            row = c.execute("select * from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("job_not_found")
            attempts = int(row["attempts"] or 0) + 1
            max_attempts = int(row["max_attempts"] or self.config.max_attempts)
            terminal = permanent or attempts >= max_attempts
            status = "failed" if terminal else "queued"
            step = row["step"] or "queued"
            next_run_at = (now + timedelta(seconds=min(300, 2 ** min(attempts, 8)))).isoformat(timespec="seconds")
            finished_at = now.isoformat(timespec="seconds") if terminal else None
            c.execute(
                """
                update agent_file_index_jobs
                set status=?, attempts=?, error_code=?, error_detail=?, next_run_at=?, finished_at=?, updated_at=?
                where job_id=?
                """,
                (status, attempts, code, detail[:240], next_run_at, finished_at, now.isoformat(timespec="seconds"), job_id),
            )
            c.execute(
                """
                update agent_file_assets
                set status=?, error_code=?, error_detail=?, updated_at=?
                where asset_id=?
                """,
                ("failed" if terminal else "processing", code, detail[:240], now.isoformat(timespec="seconds"), row["asset_id"]),
            )
            fresh = c.execute("select * from agent_file_index_jobs where job_id=?", (job_id,)).fetchone()
        return _row_job(fresh)

    def mark_asset_disabled(self, asset_id: str, *, code: str = "") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "update agent_file_assets set status='disabled', disabled_at=?, error_code=?, updated_at=? where asset_id=?",
                (now, code, now, asset_id),
            )
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row)

    def mark_asset_deleted(self, asset_id: str, *, code: str = "") -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "update agent_file_assets set status='deleted', deleted_at=?, error_code=?, updated_at=? where asset_id=?",
                (now, code, now, asset_id),
            )
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row)

    def publish_asset(self, asset_id: str) -> dict:
        now = _now()
        with self._conn() as c:
            c.execute(
                "update agent_file_assets set status='ready', error_code='', error_detail='', updated_at=? where asset_id=? and status in ('pending_review','processing','failed')",
                (now, asset_id),
            )
            row = c.execute("select * from agent_file_assets where asset_id=?", (asset_id,)).fetchone()
        return _row_asset(row)

    def document_filter_reason(self, dataset_id: str, document_id: str, metadata: dict[str, Any]) -> str:
        with self._conn() as c:
            row = None
            if dataset_id and document_id:
                row = c.execute(
                    "select * from agent_file_assets where provider_dataset_id=? and provider_document_id=? order by created_at desc limit 1",
                    (dataset_id, document_id),
                ).fetchone()
            source_id = str((metadata or {}).get("source_id") or "")
            if row is None and source_id:
                row = c.execute("select * from agent_file_assets where source_id=? order by created_at desc limit 1", (source_id,)).fetchone()
        if row is None:
            if str((metadata or {}).get("managed_by") or "") == FILE_CENTER_MANAGED_BY:
                return "file_asset_unknown"
            return ""
        asset = _row_asset(row)
        if asset["status"] == "ready":
            return ""
        if asset["status"] == "deleted":
            return "file_asset_deleted"
        if asset["status"] == "disabled":
            return "file_asset_disabled"
        return f"file_asset_not_ready:{asset['status']}"

    def summary(self, *, tenant_id: str, project: str, profile_key: str = "") -> dict:
        with self._conn() as c:
            rows = c.execute(
                """
                select status, count(*) as n from agent_file_assets
                where tenant_id=? and project=? and profile_key=? and status!='deleted'
                group by status
                """,
                (tenant_id or "default", project, profile_key or ""),
            ).fetchall()
            due = c.execute(
                """
                select count(*) as n from agent_file_index_jobs
                where tenant_id=? and project=? and profile_key=? and status in ('queued','running')
                """,
                (tenant_id or "default", project, profile_key or ""),
            ).fetchone()
        counts = {str(row["status"]): int(row["n"] or 0) for row in rows}
        return {
            "total": sum(counts.values()),
            "ready": counts.get("ready", 0),
            "processing": counts.get("processing", 0) + counts.get("uploading", 0) + counts.get("pending_review", 0),
            "failed": counts.get("failed", 0),
            "disabled": counts.get("disabled", 0),
            "queued_jobs": int(due["n"] if due is not None else 0),
        }

    def _asset_path(self, tenant_id: str, project: str, asset_id: str, safe_name: str) -> Path:
        return Path(self.config.storage_dir) / safe_path_part(tenant_id or "default") / safe_path_part(project) / asset_id / safe_name


class FileCenterService:
    def __init__(self, store: FileCenterStore, adapter: RagFlowIngestionAdapter, *, config: FileCenterConfig | None = None):
        self.store = store
        self.adapter = adapter
        self.config = config or store.config

    async def run_due_once(self, *, limit: int = 5) -> list[dict]:
        jobs = await asyncio.to_thread(self.store.claim_due_jobs, limit=limit)
        results: list[dict] = []
        for job in jobs:
            try:
                result = await self.process_job(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - background worker must survive.
                result = await asyncio.to_thread(
                    self.store.fail_or_retry_job,
                    job["job_id"],
                    code="internal_error",
                    detail=f"{type(exc).__name__}: {exc}",
                )
            results.append(result)
        return results

    async def process_job(self, job: dict) -> dict:
        asset = await asyncio.to_thread(self.store.get_asset, job["tenant_id"], job["asset_id"])
        if not asset:
            return await asyncio.to_thread(
                self.store.fail_or_retry_job,
                job["job_id"],
                code="asset_not_found",
                detail="file asset not found",
                permanent=True,
            )
        if asset["status"] in {"deleted", "disabled"}:
            return await asyncio.to_thread(self.store.finish_job, job["job_id"], asset_status=asset["status"])
        space = await asyncio.to_thread(self.store.get_space, asset["space_id"])
        if not space:
            return await asyncio.to_thread(
                self.store.fail_or_retry_job,
                job["job_id"],
                code="space_not_found",
                detail="knowledge space not found",
                permanent=True,
            )

        provider_dataset_id = space.get("provider_dataset_id") or asset.get("provider_dataset_id") or ""
        if not provider_dataset_id:
            await asyncio.to_thread(self.store.set_job_step, job["job_id"], "ensure_dataset")
            try:
                provider_dataset_id = await self._ensure_provider_dataset(space)
            except RagFlowIngestError as exc:
                return await self._fail_provider(job, exc)
            space = await asyncio.to_thread(self.store.set_space_provider_dataset, space["space_id"], provider_dataset_id)
            asset = await asyncio.to_thread(self.store.update_asset_provider, asset["asset_id"], provider_dataset_id=provider_dataset_id)

        provider_document_id = asset.get("provider_document_id") or ""
        if not provider_document_id:
            await asyncio.to_thread(self.store.set_job_step, job["job_id"], "upload_to_provider")
            try:
                doc = await self.adapter.upload_document(
                    dataset_id=provider_dataset_id,
                    file_path=asset["storage_path"],
                    filename=asset["safe_name"] or asset["original_name"],
                    content_type=asset.get("mime_type") or "",
                )
            except (OSError, RagFlowIngestError) as exc:
                return await self._fail_error(job, exc, code=getattr(exc, "reason", "provider_upload_failed"))
            provider_document_id = doc.id
            asset = await asyncio.to_thread(
                self.store.update_asset_provider,
                asset["asset_id"],
                provider_dataset_id=provider_dataset_id,
                provider_document_id=provider_document_id,
            )

        await asyncio.to_thread(self.store.set_job_step, job["job_id"], "write_metadata")
        metadata = build_file_metadata(asset, space)
        try:
            doc = await self.adapter.update_document_metadata(
                dataset_id=provider_dataset_id,
                document_id=provider_document_id,
                meta_fields=metadata,
            )
            verify_metadata(metadata, doc.meta_fields or {})
        except RagFlowIngestError as exc:
            return await self._fail_provider(job, exc, code="metadata_write_failed")
        except FileValidationError as exc:
            return await asyncio.to_thread(
                self.store.fail_or_retry_job,
                job["job_id"],
                code=exc.code,
                detail=str(exc),
                permanent=True,
            )

        if job.get("step") != "parse":
            await asyncio.to_thread(self.store.set_job_step, job["job_id"], "parse")
            try:
                await self.adapter.trigger_parse(dataset_id=provider_dataset_id, document_id=provider_document_id)
            except RagFlowIngestError as exc:
                return await self._fail_provider(job, exc, code="parse_failed")
            await asyncio.to_thread(
                self.store.reschedule_job,
                job["job_id"],
                step="parse",
                delay_seconds=self.config.poll_interval_seconds,
                detail="parse_started",
            )
            return await asyncio.to_thread(self.store.get_job, job["tenant_id"], job["job_id"]) or job

        try:
            doc = await self.adapter.get_document(dataset_id=provider_dataset_id, document_id=provider_document_id)
        except RagFlowIngestError as exc:
            return await self._fail_provider(job, exc)
        await asyncio.to_thread(self.store.update_asset_provider_status, asset["asset_id"], doc, status="processing")
        run = doc.run.upper()
        if run in READY_RUN_STATES or doc.progress >= 1:
            if int(doc.chunk_count or 0) <= 0:
                return await asyncio.to_thread(
                    self.store.fail_or_retry_job,
                    job["job_id"],
                    code="empty_content",
                    detail="RAGFlow parsed zero chunks",
                    permanent=True,
                )
            publish_policy = space.get("publish_policy") or self.config.default_publish_policy
            return await asyncio.to_thread(
                self.store.finish_job,
                job["job_id"],
                asset_status="pending_review" if publish_policy == "review" else "ready",
            )
        if run in TERMINAL_FAILURES:
            return await asyncio.to_thread(
                self.store.fail_or_retry_job,
                job["job_id"],
                code="parse_failed",
                detail=doc.progress_msg or f"RAGFlow parse state {run}",
            )
        if _past(job.get("timeout_at")):
            return await asyncio.to_thread(
                self.store.fail_or_retry_job,
                job["job_id"],
                code="parse_timeout",
                detail="RAGFlow parse timed out",
                permanent=True,
            )
        await asyncio.to_thread(
            self.store.reschedule_job,
            job["job_id"],
            step="parse",
            delay_seconds=self.config.poll_interval_seconds,
            detail=doc.progress_msg or f"parse {doc.progress:.0%}",
        )
        return await asyncio.to_thread(self.store.get_job, job["tenant_id"], job["job_id"]) or job

    async def disable_asset(self, asset: dict) -> dict:
        updated = await asyncio.to_thread(self.store.mark_asset_disabled, asset["asset_id"])
        if asset.get("provider_dataset_id") and asset.get("provider_document_id"):
            try:
                await self.adapter.set_document_enabled(
                    dataset_id=asset["provider_dataset_id"],
                    document_id=asset["provider_document_id"],
                    enabled=False,
                )
            except RagFlowIngestError:
                pass
        return updated

    async def delete_asset(self, asset: dict) -> dict:
        updated = await asyncio.to_thread(self.store.mark_asset_deleted, asset["asset_id"])
        if asset.get("provider_dataset_id") and asset.get("provider_document_id"):
            try:
                await self.adapter.delete_document(
                    dataset_id=asset["provider_dataset_id"],
                    document_id=asset["provider_document_id"],
                )
            except RagFlowIngestError:
                pass
        return updated

    async def _ensure_provider_dataset(self, space: dict) -> str:
        name = provider_dataset_name(space)
        datasets = await self.adapter.list_datasets(name=name, page_size=50)
        for dataset in datasets:
            if dataset.name == name and dataset.id:
                return dataset.id
        created = await self.adapter.create_dataset(
            name=name,
            description=f"Managed by VangoAgent file center: {space['project']}/{space.get('profile_key') or 'default'}",
            embedding_model=space.get("embedding_model") or self.config.default_embedding_model,
            chunk_method=space.get("chunk_method") or self.config.default_chunk_method,
            permission="me",
        )
        return created.id

    async def _fail_provider(self, job: dict, exc: RagFlowIngestError, *, code: str | None = None) -> dict:
        return await asyncio.to_thread(
            self.store.fail_or_retry_job,
            job["job_id"],
            code=code or exc.reason,
            detail=exc.safe_detail or exc.reason,
        )

    async def _fail_error(self, job: dict, exc: Exception, *, code: str) -> dict:
        return await asyncio.to_thread(
            self.store.fail_or_retry_job,
            job["job_id"],
            code=code,
            detail=f"{type(exc).__name__}: {exc}",
        )


def validate_upload_blob(filename: str, blob: bytes, config: FileCenterConfig) -> tuple[str, str]:
    safe_name = safe_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext == ".doc":
        raise FileValidationError("file_type_not_allowed", "不支持旧版 .doc，请另存为 .docx 或 PDF 后上传")
    if ext not in set(config.allowed_extensions):
        raise FileValidationError("file_type_not_allowed", f"不支持的文件类型：{ext or '未知'}")
    if len(blob) <= 0:
        raise FileValidationError("empty_content", "文件为空")
    if len(blob) > config.max_file_bytes:
        raise FileValidationError("file_too_large", f"文件过大（上限 {config.max_file_bytes // 1024 // 1024}MB）")
    if not _magic_matches(ext, blob):
        raise FileValidationError("file_type_not_allowed", "文件内容与扩展名不匹配或格式不受支持")
    return safe_name, guess_mime_type(safe_name)


def build_file_metadata(asset: dict, space: dict) -> dict[str, Any]:
    metadata = {
        "tenant_id": str(asset.get("tenant_id") or "default"),
        "project": str(asset.get("project") or ""),
        "knowledge_id": str(asset.get("knowledge_id") or space.get("knowledge_id") or ""),
        "profile_key": str(asset.get("profile_key") or "default"),
        "acl_scope": str(asset.get("acl_scope") or acl_scope_for(str(asset.get("project") or ""), str(asset.get("profile_key") or ""))),
        "source_id": str(asset.get("source_id") or asset.get("asset_id") or ""),
        "doc_version": str(asset.get("doc_version") or "v1"),
        "sensitivity": str(asset.get("sensitivity") or "internal"),
        "data_scope_version": str(asset.get("data_scope_version") or "default"),
        "managed_by": FILE_CENTER_MANAGED_BY,
        "asset_id": str(asset.get("asset_id") or ""),
        "original_name": str(asset.get("original_name") or ""),
        "checksum": str(asset.get("checksum") or ""),
    }
    return {key: str(value).lower() if key in {"project", "profile_key", "knowledge_id", "sensitivity", "managed_by"} else value for key, value in metadata.items()}


def verify_metadata(expected: dict[str, Any], actual: dict[str, Any]) -> None:
    missing = [key for key in REQUIRED_METADATA_KEYS if key not in actual]
    if missing:
        raise FileValidationError("metadata_verify_failed", f"RAGFlow metadata missing keys: {', '.join(missing)}")
    mismatched = []
    for key in REQUIRED_METADATA_KEYS:
        if str(actual.get(key)) != str(expected.get(key)):
            mismatched.append(key)
    if mismatched:
        raise FileValidationError("metadata_verify_failed", f"RAGFlow metadata mismatch keys: {', '.join(mismatched)}")


def public_asset(asset: dict, latest_job: dict | None = None) -> dict:
    out = {
        key: asset.get(key)
        for key in (
            "asset_id",
            "project",
            "profile_key",
            "knowledge_id",
            "original_name",
            "safe_name",
            "checksum",
            "size_bytes",
            "mime_type",
            "ext",
            "status",
            "provider_progress",
            "provider_progress_msg",
            "chunk_count",
            "token_count",
            "sensitivity",
            "acl_scope",
            "source_id",
            "doc_version",
            "data_scope_version",
            "scan_status",
            "error_code",
            "created_at",
            "updated_at",
            "disabled_at",
            "deleted_at",
        )
    }
    out["provider"] = {
        "name": asset.get("provider") or "ragflow",
        "dataset_bound": bool(asset.get("provider_dataset_id")),
        "document_bound": bool(asset.get("provider_document_id")),
    }
    if latest_job:
        out["job"] = public_job(latest_job)
    return out


def public_job(job: dict) -> dict:
    return {
        key: job.get(key)
        for key in (
            "job_id",
            "asset_id",
            "status",
            "step",
            "attempts",
            "max_attempts",
            "error_code",
            "error_detail",
            "next_run_at",
            "timeout_at",
            "created_at",
            "updated_at",
            "started_at",
            "finished_at",
        )
    }


def public_space(space: dict) -> dict:
    out = {
        key: space.get(key)
        for key in (
            "space_id",
            "tenant_id",
            "project",
            "profile_key",
            "knowledge_id",
            "display_name",
            "status",
            "provider",
            "embedding_model",
            "chunk_method",
            "publish_policy",
            "created_at",
            "updated_at",
            "asset_count",
            "ready_count",
            "processing_count",
            "failed_count",
        )
    }
    out["provider_dataset_bound"] = bool(space.get("provider_dataset_id"))
    return out


def runtime_mapping_from_space(space: dict) -> KnowledgeMapping:
    status = str(space.get("status") or "")
    dataset_id = str(space.get("provider_dataset_id") or "")
    enabled = bool(dataset_id) and status in RUNTIME_SPACE_STATUSES
    profile_key = str(space.get("profile_key") or "")
    tenant_id = str(space.get("tenant_id") or "default")
    metadata = dict(space.get("metadata") or {})
    return KnowledgeMapping(
        knowledge_id=str(space.get("knowledge_id") or knowledge_id_for(str(space.get("project") or ""), profile_key)),
        provider=str(space.get("provider") or "ragflow"),
        dataset_ids=(dataset_id,) if dataset_id else (),
        document_ids=(),
        project=str(space.get("project") or ""),
        profiles=(profile_key,) if profile_key else (),
        enabled=enabled,
        display_name=str(space.get("display_name") or space.get("knowledge_id") or ""),
        description=str(metadata.get("description") or "Managed file center knowledge space"),
        acl_required=True,
        embedding_model=str(space.get("embedding_model") or ""),
        status=status or "draft",
        metadata_schema={
            "required": list(REQUIRED_METADATA_KEYS),
            "managed_by": FILE_CENTER_MANAGED_BY,
            "source": "file_center_runtime",
        },
        tenant_ids=(tenant_id,) if tenant_id else (),
        data_scopes=(),
        sensitivity=str(metadata.get("sensitivity") or "internal"),
        owner="file-center",
        lifecycle_status=status or "draft",
        eval_status="file_center_runtime",
        rollout_status="requires_allowlist",
        metadata_quality={
            "required_keys": list(REQUIRED_METADATA_KEYS),
            "status": "complete",
        },
        provider_lifecycle={
            "dataset_bound": bool(dataset_id),
            "dataset_status": status or "draft",
            "document_scope": "space",
        },
        disabled_reason="" if enabled else ("provider_dataset_pending" if not dataset_id else f"space_status:{status or 'draft'}"),
    )


def knowledge_id_for(project: str, profile_key: str = "") -> str:
    profile = re.sub(r"[^a-zA-Z0-9_]+", "_", profile_key or "default").strip("_").lower() or "default"
    proj = re.sub(r"[^a-zA-Z0-9_]+", "_", project or "default").strip("_").lower() or "default"
    return f"{proj}_{profile}_files"


def provider_dataset_name(space: dict) -> str:
    profile = space.get("profile_key") or "default"
    return f"vangoagent__{space.get('tenant_id') or 'default'}__{space.get('project') or 'default'}__{profile}__files"


def acl_scope_for(project: str, profile_key: str = "") -> str:
    return f"project:{project or 'default'};profile:{profile_key or 'default'}"


def safe_filename(filename: str) -> str:
    name = os.path.basename(str(filename or "").replace("\\", "/")).strip()
    if not name:
        name = "upload.bin"
    stem = Path(name).stem[:120] or "upload"
    ext = Path(name).suffix.lower()[:16]
    stem = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", stem).strip("._-") or "upload"
    return f"{stem}{ext}"


def safe_path_part(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default")).strip("._-")
    return text or "default"


def guess_mime_type(filename: str) -> str:
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def _magic_matches(ext: str, blob: bytes) -> bool:
    head = blob[:16]
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in {".docx", ".xlsx", ".pptx"}:
        return head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06") or head.startswith(b"PK\x07\x08")
    if ext in {".txt", ".md", ".markdown", ".csv", ".json"}:
        return b"\x00" not in blob[:4096]
    return True


def _row_space(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["metadata"] = _json_loads(data.pop("metadata_json", None), {})
    return data


def _row_asset(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["metadata"] = _json_loads(data.pop("metadata_json", None), {})
    data["provider_progress"] = float(data.get("provider_progress") or 0)
    data["chunk_count"] = int(data.get("chunk_count") or 0)
    data["token_count"] = int(data.get("token_count") or 0)
    return data


def _row_job(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["attempts"] = int(data.get("attempts") or 0)
    data["max_attempts"] = int(data.get("max_attempts") or 0)
    return data


def _json_dumps(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True, default=str)


def _json_loads(value: Any, fallback: Any | None = None) -> Any:
    if not value:
        return {} if fallback is None else fallback
    try:
        return json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError:
        return {} if fallback is None else fallback


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _past(value: Any) -> bool:
    if not value:
        return False
    try:
        return datetime.fromisoformat(str(value)) <= datetime.now()
    except ValueError:
        return False


def _stable_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(item) for item in value if item not in (None, ""))
