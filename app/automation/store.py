from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

DDL = """
create table if not exists automation_jobs(
  job_id text primary key,
  tenant_id text not null,
  project text not null,
  profile_key text,
  owner_user_id text not null,
  name text not null,
  status text not null,
  enabled integer not null default 0,
  version integer not null default 1,
  spec_json text not null,
  previous_spec_json text,
  next_run_at text,
  running integer not null default 0,
  created_at text not null,
  updated_at text not null,
  approved_by text,
  approved_at text,
  disabled_by text,
  disabled_at text,
  decision_reason text,
  unique(tenant_id, project, name)
);
create index if not exists idx_automation_jobs_tenant_project on automation_jobs(tenant_id, project, status, enabled);
create index if not exists idx_automation_jobs_due on automation_jobs(tenant_id, enabled, next_run_at, running);

create table if not exists automation_runs(
  run_id text primary key,
  job_id text not null,
  tenant_id text not null,
  project text not null,
  profile_key text,
  status text not null,
  trigger_type text not null,
  started_at text not null,
  finished_at text,
  error text,
  receipt_json text not null default '{}',
  result_json text not null default '{}'
);
create index if not exists idx_automation_runs_job on automation_runs(job_id, started_at desc);

create table if not exists automation_webhooks(
  mapping_id text primary key,
  tenant_id text not null,
  project text not null,
  profile_key text,
  owner_user_id text not null,
  name text not null,
  status text not null,
  enabled integer not null default 0,
  version integer not null default 1,
  spec_json text not null,
  created_at text not null,
  updated_at text not null,
  approved_by text,
  approved_at text,
  disabled_by text,
  disabled_at text,
  decision_reason text,
  unique(tenant_id, project, name)
);
create index if not exists idx_automation_webhooks_tenant_project on automation_webhooks(tenant_id, project, status, enabled);

create table if not exists automation_replay(
  mapping_id text not null,
  delivery_id text not null,
  nonce text,
  created_at text not null,
  expires_at text,
  primary key(mapping_id, delivery_id)
);
create table if not exists automation_rate_limits(
  scope text not null,
  bucket_key text not null,
  count integer not null default 0,
  expires_at text not null,
  primary key(scope, bucket_key)
);
create index if not exists idx_automation_rate_limits_expires on automation_rate_limits(expires_at);

create table if not exists automation_policy(
  key text primary key,
  value_json text not null,
  updated_at text not null,
  updated_by text,
  reason text
);

create table if not exists automation_operations(
  operation_id text primary key,
  tenant_id text not null,
  project text not null,
  resource_type text not null,
  resource_id text not null,
  action_code text not null,
  actor_user_id text not null,
  idempotency_key text not null,
  request_hash text not null,
  expected_version integer,
  status text not null,
  audit_intent_id text not null,
  reason text not null,
  ticket text not null,
  side_effect_class text not null,
  effect_id text,
  remote_effect_id text,
  reversible_until text,
  compensation_status text,
  public_result_json text not null default '{}',
  error text,
  created_at text not null,
  updated_at text not null,
  unique(tenant_id,project,resource_type,resource_id,action_code,idempotency_key)
);
create index if not exists idx_automation_operations_resource on automation_operations(tenant_id, project, resource_type, resource_id, updated_at desc);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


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


class AutomationStore:
    def __init__(self, db_path: str = "data/automation.db"):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(DDL)
            # 增量迁移：连续失败计数（周期任务失败不停摆 + 熔断的依据）
            cols = {row["name"] for row in c.execute("pragma table_info(automation_jobs)").fetchall()}
            if "consecutive_failures" not in cols:
                c.execute("alter table automation_jobs add column consecutive_failures integer not null default 0")
            webhook_cols = {row["name"] for row in c.execute("pragma table_info(automation_webhooks)").fetchall()}
            if "version" not in webhook_cols:
                c.execute("alter table automation_webhooks add column version integer not null default 1")
            replay_cols = {row["name"] for row in c.execute("pragma table_info(automation_replay)").fetchall()}
            if "nonce" not in replay_cols:
                c.execute("alter table automation_replay add column nonce text")
            if "expires_at" not in replay_cols:
                c.execute("alter table automation_replay add column expires_at text")
            c.execute("drop index if exists idx_automation_replay_nonce")
            c.execute(
                "create unique index if not exists idx_automation_replay_nonce on automation_replay(mapping_id, nonce) "
                "where nonce is not null and nonce != ''"
            )
            # 启动 reconcile：进程被 kill/断电遗留的孤儿 running=1 必须复位，
            # 否则该 job 永远不进 due_jobs、begin_run/PATCH/DELETE 全被拒，无 API 级恢复手段
            c.execute(
                "update automation_runs set status='aborted', finished_at=?, error='process_restart' where status='running'",
                (_now(),),
            )
            c.execute(
                "update automation_jobs set running=0, "
                "status=case when status='running' then (case when enabled=1 then 'enabled' else 'failed' end) else status end "
                "where running=1"
            )

    def _conn(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def propose_job(self, *, tenant_id: str, project: str, profile_key: str | None, owner_user_id: str, name: str, spec: dict) -> dict:
        now = _now()
        tenant_key = tenant_id or "default"
        requested_job_id = str(spec.get("job_id") or "").strip()
        job_id = requested_job_id or f"job_{uuid.uuid4().hex[:16]}"
        spec = dict(spec)
        spec["job_id"] = job_id
        with self._conn() as c:
            row = None
            if requested_job_id:
                row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_key, requested_job_id)).fetchone()
            if row is None:
                row = c.execute("select * from automation_jobs where tenant_id=? and project=? and name=?", (tenant_key, project, name)).fetchone()
            if row:
                if int(row["running"] or 0):
                    raise ValueError("job_running")
                # 复用行会改写 owner_user_id：跨属主重名必须在此拒绝（事务内，不依赖
                # 应用层 limit 预检），否则可借同名 propose 劫持他人任务
                if (row["owner_user_id"] or "") != (owner_user_id or ""):
                    raise ValueError("job_name_exists")
                job_id = row["job_id"]
                spec["job_id"] = job_id
                c.execute(
                    """
                    update automation_jobs
                    set project=?, profile_key=?, owner_user_id=?, name=?, status='proposed', enabled=0,
                        version=?, spec_json=?, previous_spec_json=?, next_run_at=?, running=0,
                        updated_at=?, decision_reason=null
                    where tenant_id=? and job_id=?
                    """,
                    (
                        project,
                        profile_key,
                        owner_user_id,
                        name,
                        int(row["version"] or 1) + 1,
                        _json_dumps(spec),
                        row["spec_json"],
                        spec.get("next_run_at"),
                        now,
                        tenant_key,
                        job_id,
                    ),
                )
            else:
                c.execute(
                    """
                    insert into automation_jobs(
                      job_id,tenant_id,project,profile_key,owner_user_id,name,status,enabled,version,
                      spec_json,previous_spec_json,next_run_at,running,created_at,updated_at
                    )
                    values(?,?,?,?,?,?,'proposed',0,1,?,null,?,0,?,?)
                    """,
                    (job_id, tenant_key, project, profile_key, owner_user_id, name, _json_dumps(spec), spec.get("next_run_at"), now, now),
                )
            row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_key, job_id)).fetchone()
        return self._row_job(row)

    def list_jobs(self, tenant_id: str, *, project: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
        sql = "select * from automation_jobs where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if project:
            sql += " and project=?"
            params.append(project)
        if status:
            sql += " and status=?"
            params.append(status)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._conn() as c:
            return [self._row_job(row) for row in c.execute(sql, params).fetchall()]

    def get_job(self, tenant_id: str, job_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id)).fetchone()
        return self._row_job(row) if row else None

    def transition_job(
        self,
        tenant_id: str,
        job_id: str,
        *,
        action: str,
        actor: str,
        reason: str = "",
        expected_version: int | None = None,
    ) -> dict | None:
        now = _now()
        with self._conn() as c:
            row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id)).fetchone()
            if not row:
                return None
            current = self._row_job(row)
            status = current["status"]
            enabled = bool(current["enabled"])
            next_status = status
            next_enabled = enabled
            fields = ""
            params: list[Any] = []
            if action == "approve" and status == "proposed":
                next_status, next_enabled = "approved", False
                fields = ", approved_by=?, approved_at=?"
                params.extend([actor, now])
            elif action == "enable" and status in {"approved", "disabled", "succeeded", "failed", "rolled_back"}:
                next_status, next_enabled = "enabled", True
                # 熔断/失败后重新启用 = 人工复位：清零连续失败计数，否则再失败一次立刻二次熔断
                fields = ", consecutive_failures=0"
            elif action == "disable" and status in {"approved", "enabled", "running", "failed", "succeeded"}:
                next_status, next_enabled = "disabled", False
                fields = ", disabled_by=?, disabled_at=?"
                params.extend([actor, now])
            elif action == "rollback":
                next_status, next_enabled = "rolled_back", False
                prev = current.get("previous_spec") or current.get("spec")
                updated = c.execute(
                    """
                    update automation_jobs
                    set status=?, enabled=?, version=?, spec_json=?, previous_spec_json=?, updated_at=?, decision_reason=?
                    where tenant_id=? and job_id=?
                      and (? is null or version=?)
                    """,
                    (
                        next_status,
                        int(next_enabled),
                        int(current.get("version") or 1) + 1,
                        _json_dumps(prev),
                        _json_dumps(current.get("spec") or {}),
                        now,
                        reason,
                        tenant_id or "default",
                        job_id,
                        expected_version,
                        expected_version,
                    ),
                ).rowcount
                if expected_version is not None and updated != 1:
                    raise ValueError("version_conflict")
                row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id)).fetchone()
                return self._row_job(row)
            else:
                raise ValueError(f"invalid job transition {action} from {status}")
            updated = c.execute(
                f"update automation_jobs set status=?, enabled=?, version=version+1, updated_at=?, decision_reason=?{fields} "
                "where tenant_id=? and job_id=? and (? is null or version=?)",
                [next_status, int(next_enabled), now, reason, *params, tenant_id or "default", job_id, expected_version, expected_version],
            ).rowcount
            if expected_version is not None and updated != 1:
                raise ValueError("version_conflict")
        return self.get_job(tenant_id, job_id)

    def due_jobs(self, tenant_id: str | None = None, *, now: str | None = None, limit: int = 20) -> list[dict]:
        now = now or _now()
        sql = "select * from automation_jobs where enabled=1 and running=0 and status='enabled' and next_run_at is not null and next_run_at <= ?"
        params: list[Any] = [now]
        if tenant_id:
            sql += " and tenant_id=?"
            params.append(tenant_id or "default")
        sql += " order by next_run_at asc limit ?"
        params.append(max(1, int(limit)))
        with self._conn() as c:
            return [self._row_job(row) for row in c.execute(sql, params).fetchall()]

    def begin_run(self, tenant_id: str, job_id: str, *, trigger_type: str) -> dict:
        now = _now()
        run_id = f"auto_{uuid.uuid4().hex[:18]}"
        with self._conn() as c:
            row = c.execute("select * from automation_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id)).fetchone()
            if not row:
                raise ValueError("job_not_found")
            job = self._row_job(row)
            if not job["enabled"] or job["status"] != "enabled":
                raise ValueError("job_not_enabled")
            updated = c.execute(
                """
                update automation_jobs
                set running=1, status='running', updated_at=?
                where tenant_id=? and job_id=? and enabled=1 and status='enabled' and running=0
                """,
                (now, tenant_id or "default", job_id),
            ).rowcount
            if updated != 1:
                raise ValueError("job_already_running")
            c.execute(
                """
                insert into automation_runs(run_id,job_id,tenant_id,project,profile_key,status,trigger_type,started_at)
                values(?,?,?,?,?,'running',?,?)
                """,
                (run_id, job_id, tenant_id or "default", job["project"], job.get("profile_key"), trigger_type, now),
            )
            run = c.execute("select * from automation_runs where run_id=?", (run_id,)).fetchone()
        return self._row_run(run)

    def finish_run(
        self,
        tenant_id: str,
        job_id: str,
        run_id: str,
        *,
        status: str,
        result: dict | None = None,
        error: str = "",
        receipt: dict | None = None,
        next_run_at: str | None = None,
        clear_next_run: bool = False,
        keep_enabled_on_failure: bool = False,
        failure_disable_threshold: int = 5,
    ) -> dict:
        """收尾一次 run 并推进 job 状态。

        - clear_next_run：once 任务成功后必须清空 next_run_at（否则过期时间残留 → 无限重跑）；
        - keep_enabled_on_failure：周期任务（interval/cron）失败不停摆——保持 enabled 并推进
          next_run_at，连续失败计数达到 failure_disable_threshold 时熔断为 disabled。
          默认 False 保持旧语义（manual/once 失败置 'failed'，等人工处理）。
        """
        now = _now()
        with self._conn() as c:
            c.execute(
                "update automation_runs set status=?, finished_at=?, error=?, result_json=?, receipt_json=? where tenant_id=? and job_id=? and run_id=?",
                (status, now, error, _json_dumps(result), _json_dumps(receipt), tenant_id or "default", job_id, run_id),
            )
            nra_sql = "null" if clear_next_run else "coalesce(?, next_run_at)"
            nra_params: list[Any] = [] if clear_next_run else [next_run_at]
            # status 只在仍为 'running' 时改写：运行期间的 disable/rollback 决策
            # （transition_job 允许从 running 状态 disable，且只改 status/enabled 不动 running 列）
            # 不得被收尾覆盖，否则产生 status='enabled' & enabled=0 的非法态，之后 enable 恒 409
            if status == "succeeded":
                c.execute(
                    f"update automation_jobs set running=0, status=case when status='running' then 'enabled' else status end, "
                    f"consecutive_failures=0, next_run_at={nra_sql}, updated_at=? where tenant_id=? and job_id=?",
                    (*nra_params, now, tenant_id or "default", job_id),
                )
            elif keep_enabled_on_failure:
                c.execute(
                    f"update automation_jobs set running=0, status=case when status='running' then 'enabled' else status end, "
                    f"consecutive_failures=consecutive_failures+1, next_run_at={nra_sql}, updated_at=? where tenant_id=? and job_id=?",
                    (*nra_params, now, tenant_id or "default", job_id),
                )
                # 熔断：连续失败达阈值 → disabled（admin/属主可手动 enable 复位）
                c.execute(
                    "update automation_jobs set status='disabled', enabled=0, decision_reason='circuit_breaker_consecutive_failures' "
                    "where tenant_id=? and job_id=? and consecutive_failures>=?",
                    (tenant_id or "default", job_id, max(1, int(failure_disable_threshold))),
                )
            else:
                c.execute(
                    f"update automation_jobs set running=0, status=case when status='running' then 'failed' else status end, "
                    f"consecutive_failures=consecutive_failures+1, next_run_at={nra_sql}, updated_at=? where tenant_id=? and job_id=?",
                    (*nra_params, now, tenant_id or "default", job_id),
                )
            row = c.execute("select * from automation_runs where run_id=?", (run_id,)).fetchone()
        return self._row_run(row)

    def delete_job(self, tenant_id: str, job_id: str) -> bool:
        """硬删 job 行（runs 留档可查）。运行中拒删。"""
        with self._conn() as c:
            row = c.execute(
                "select running from automation_jobs where tenant_id=? and job_id=?",
                (tenant_id or "default", job_id),
            ).fetchone()
            if not row:
                return False
            if int(row["running"] or 0):
                raise ValueError("job_running")
            c.execute("delete from automation_jobs where tenant_id=? and job_id=?", (tenant_id or "default", job_id))
        return True

    def list_runs(self, tenant_id: str, *, job_id: str | None = None, project: str | None = None, limit: int = 100) -> list[dict]:
        sql = "select * from automation_runs where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if job_id:
            sql += " and job_id=?"
            params.append(job_id)
        if project:
            sql += " and project=?"
            params.append(project)
        sql += " order by started_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._conn() as c:
            return [self._row_run(row) for row in c.execute(sql, params).fetchall()]

    def propose_webhook(self, *, tenant_id: str, project: str, profile_key: str | None, owner_user_id: str, name: str, spec: dict) -> dict:
        now = _now()
        tenant_key = tenant_id or "default"
        requested_mapping_id = str(spec.get("mapping_id") or "").strip()
        mapping_id = requested_mapping_id or f"hook_{uuid.uuid4().hex[:16]}"
        spec = dict(spec)
        spec["mapping_id"] = mapping_id
        with self._conn() as c:
            row = None
            if requested_mapping_id:
                row = c.execute("select * from automation_webhooks where tenant_id=? and mapping_id=?", (tenant_key, requested_mapping_id)).fetchone()
            if row is None:
                row = c.execute("select * from automation_webhooks where tenant_id=? and project=? and name=?", (tenant_key, project, name)).fetchone()
            if row:
                if (row["owner_user_id"] or "") != (owner_user_id or ""):
                    raise ValueError("webhook_name_exists")
                mapping_id = row["mapping_id"]
                spec["mapping_id"] = mapping_id
                updated = c.execute(
                    """
                    update automation_webhooks
                    set project=?, profile_key=?, name=?, status='proposed', enabled=0, version=version+1,
                        spec_json=?, updated_at=?, decision_reason=null
                    where tenant_id=? and mapping_id=? and owner_user_id=?
                    """,
                    (project, profile_key, name, _json_dumps(spec), now, tenant_key, mapping_id, owner_user_id),
                ).rowcount
                if updated != 1:
                    raise ValueError("webhook_owner_fence_failed")
            else:
                c.execute(
                    """
                    insert into automation_webhooks(mapping_id,tenant_id,project,profile_key,owner_user_id,name,status,enabled,version,spec_json,created_at,updated_at)
                    values(?,?,?,?,?,?,'proposed',0,1,?,?,?)
                    """,
                    (mapping_id, tenant_key, project, profile_key, owner_user_id, name, _json_dumps(spec), now, now),
                )
            row = c.execute("select * from automation_webhooks where tenant_id=? and mapping_id=?", (tenant_key, mapping_id)).fetchone()
        return self._row_webhook(row)

    def list_webhooks(self, tenant_id: str, *, project: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
        sql = "select * from automation_webhooks where tenant_id=?"
        params: list[Any] = [tenant_id or "default"]
        if project:
            sql += " and project=?"
            params.append(project)
        if status:
            sql += " and status=?"
            params.append(status)
        sql += " order by updated_at desc limit ?"
        params.append(max(1, int(limit)))
        with self._conn() as c:
            return [self._row_webhook(row) for row in c.execute(sql, params).fetchall()]

    def get_webhook(self, mapping_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from automation_webhooks where mapping_id=?", (mapping_id,)).fetchone()
        return self._row_webhook(row) if row else None

    def transition_webhook(
        self,
        tenant_id: str,
        mapping_id: str,
        *,
        action: str,
        actor: str,
        reason: str = "",
        expected_version: int | None = None,
    ) -> dict | None:
        now = _now()
        with self._conn() as c:
            row = c.execute("select * from automation_webhooks where tenant_id=? and mapping_id=?", (tenant_id or "default", mapping_id)).fetchone()
            if not row:
                return None
            current = self._row_webhook(row)
            status = current["status"]
            enabled = bool(current["enabled"])
            fields = ""
            params: list[Any] = []
            if action == "approve" and status == "proposed":
                status, enabled = "approved", False
                fields = ", approved_by=?, approved_at=?"
                params.extend([actor, now])
            elif action == "enable" and status in {"approved", "disabled"}:
                status, enabled = "enabled", True
            elif action == "disable" and status in {"approved", "enabled"}:
                status, enabled = "disabled", False
                fields = ", disabled_by=?, disabled_at=?"
                params.extend([actor, now])
            else:
                raise ValueError(f"invalid webhook transition {action} from {current['status']}")
            updated = c.execute(
                f"update automation_webhooks set status=?, enabled=?, version=version+1, updated_at=?, decision_reason=?{fields} "
                "where tenant_id=? and mapping_id=? and (? is null or version=?)",
                [status, int(enabled), now, reason, *params, tenant_id or "default", mapping_id, expected_version, expected_version],
            ).rowcount
            if expected_version is not None and updated != 1:
                raise ValueError("version_conflict")
        return self.get_webhook(mapping_id)

    def remember_delivery(self, mapping_id: str, delivery_id: str, *, nonce: str = "", ttl_seconds: int = 300) -> bool:
        self.purge_delivery_replay()
        now = _now()
        from datetime import timedelta

        expires = (datetime.fromisoformat(now) + timedelta(seconds=max(30, min(int(ttl_seconds or 300), 3600)))).isoformat(timespec="seconds")
        with self._conn() as c:
            try:
                c.execute(
                    "insert into automation_replay(mapping_id,delivery_id,nonce,created_at,expires_at) values(?,?,?,?,?)",
                    (mapping_id, delivery_id, nonce, now, expires),
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def purge_delivery_replay(self) -> int:
        now = _now()
        with self._conn() as c:
            return c.execute("delete from automation_replay where expires_at is not null and expires_at <= ?", (now,)).rowcount

    def rate_limit_hit(self, *, scope: str, bucket_key: str, limit: int, window_seconds: int = 60) -> bool:
        now_dt = datetime.now()
        now = now_dt.isoformat(timespec="seconds")
        from datetime import timedelta

        expires = (now_dt + timedelta(seconds=max(1, int(window_seconds or 60)))).isoformat(timespec="seconds")
        limit = max(1, int(limit or 1))
        with self._conn() as c:
            c.execute("delete from automation_rate_limits where expires_at <= ?", (now,))
            row = c.execute(
                "select count, expires_at from automation_rate_limits where scope=? and bucket_key=?",
                (scope, bucket_key),
            ).fetchone()
            if not row:
                c.execute(
                    "insert into automation_rate_limits(scope,bucket_key,count,expires_at) values(?,?,1,?)",
                    (scope, bucket_key, expires),
                )
                return False
            if int(row["count"] or 0) >= limit:
                return True
            c.execute(
                "update automation_rate_limits set count=count+1 where scope=? and bucket_key=?",
                (scope, bucket_key),
            )
            return False

    def begin_operation(
        self,
        *,
        tenant_id: str,
        project: str,
        resource_type: str,
        resource_id: str,
        action_code: str,
        actor_user_id: str,
        idempotency_key: str,
        request_hash: str,
        expected_version: int | None,
        reason: str,
        ticket: str,
        side_effect_class: str,
    ) -> tuple[dict, bool]:
        now = _now()
        operation_id = f"op_{uuid.uuid4().hex[:18]}"
        audit_intent_id = f"audint_{uuid.uuid4().hex[:18]}"
        tenant_key = tenant_id or "default"
        with self._conn() as c:
            try:
                c.execute(
                    """
                    insert into automation_operations(
                      operation_id,tenant_id,project,resource_type,resource_id,action_code,actor_user_id,
                      idempotency_key,request_hash,expected_version,status,audit_intent_id,reason,ticket,
                      side_effect_class,compensation_status,created_at,updated_at
                    ) values(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?)
                    """,
                    (
                        operation_id,
                        tenant_key,
                        project,
                        resource_type,
                        resource_id,
                        action_code,
                        actor_user_id,
                        idempotency_key,
                        request_hash,
                        expected_version,
                        audit_intent_id,
                        reason,
                        ticket,
                        side_effect_class,
                        "not_applicable",
                        now,
                        now,
                    ),
                )
                row = c.execute("select * from automation_operations where operation_id=?", (operation_id,)).fetchone()
                return self._row_operation(row), False
            except sqlite3.IntegrityError:
                row = c.execute(
                    """
                    select * from automation_operations
                    where tenant_id=? and project=? and resource_type=? and resource_id=? and action_code=? and idempotency_key=?
                    """,
                    (tenant_key, project, resource_type, resource_id, action_code, idempotency_key),
                ).fetchone()
                if not row:
                    raise
                current = self._row_operation(row)
                if current.get("request_hash") != request_hash:
                    raise ValueError("idempotency_key_conflict")
                if current.get("status") in {"succeeded", "failed", "skipped", "rejected"}:
                    current["idempotent_replay"] = True
                    return current, True
                raise ValueError("idempotency_in_progress")

    def complete_operation(
        self,
        operation_id: str,
        *,
        status: str,
        public_result: dict | None = None,
        effect_id: str = "",
        remote_effect_id: str = "",
        reversible_until: str = "",
        compensation_status: str = "not_applicable",
        error: str = "",
    ) -> dict | None:
        now = _now()
        with self._conn() as c:
            c.execute(
                """
                update automation_operations
                set status=?, public_result_json=?, effect_id=?, remote_effect_id=?, reversible_until=?,
                    compensation_status=?, error=?, updated_at=?
                where operation_id=?
                """,
                (
                    status,
                    _json_dumps(public_result or {}),
                    effect_id,
                    remote_effect_id,
                    reversible_until,
                    compensation_status,
                    error,
                    now,
                    operation_id,
                ),
            )
            row = c.execute("select * from automation_operations where operation_id=?", (operation_id,)).fetchone()
        return self._row_operation(row) if row else None

    def get_operation(self, operation_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from automation_operations where operation_id=?", (operation_id,)).fetchone()
        return self._row_operation(row) if row else None

    def policy(self) -> dict:
        with self._conn() as c:
            row = c.execute("select value_json from automation_policy where key='global'").fetchone()
        return _json_loads(row["value_json"], {}) if row else {"global_kill_switch": False}

    def set_global_kill_switch(self, enabled: bool, *, actor: str, reason: str = "") -> dict:
        now = _now()
        payload = {"global_kill_switch": bool(enabled)}
        with self._conn() as c:
            c.execute(
                """
                insert into automation_policy(key,value_json,updated_at,updated_by,reason) values('global',?,?,?,?)
                on conflict(key) do update set value_json=excluded.value_json, updated_at=excluded.updated_at,
                  updated_by=excluded.updated_by, reason=excluded.reason
                """,
                (_json_dumps(payload), now, actor, reason),
            )
        return self.policy()

    @staticmethod
    def safe_job(job: dict) -> dict:
        out = dict(job)
        spec = dict(out.get("spec") or {})
        if spec.get("webhook_payload_preview"):
            spec["webhook_payload_preview"] = "<redacted>"
        out["spec"] = spec
        return out

    @staticmethod
    def safe_webhook(mapping: dict) -> dict:
        out = dict(mapping)
        spec = dict(out.get("spec") or {})
        for key in ("token_ref", "signing_secret_ref"):
            if spec.get(key):
                spec[key] = {"ref": spec[key], "plaintext_included": False}
        out["spec"] = spec
        return out

    @staticmethod
    def _row_job(row) -> dict:
        data = dict(row)
        data["enabled"] = bool(data.get("enabled"))
        data["running"] = bool(data.get("running"))
        data["spec"] = _json_loads(data.pop("spec_json", None), {})
        data["previous_spec"] = _json_loads(data.pop("previous_spec_json", None), {})
        data["content_included"] = False
        return data

    @staticmethod
    def _row_run(row) -> dict:
        data = dict(row)
        data["receipt"] = _json_loads(data.pop("receipt_json", None), {})
        data["result"] = _json_loads(data.pop("result_json", None), {})
        data["content_included"] = False
        return data

    @staticmethod
    def _row_webhook(row) -> dict:
        data = dict(row)
        data["enabled"] = bool(data.get("enabled"))
        data["spec"] = _json_loads(data.pop("spec_json", None), {})
        data["content_included"] = False
        return data

    @staticmethod
    def _row_operation(row) -> dict:
        data = dict(row)
        data["public_result"] = _json_loads(data.pop("public_result_json", None), {})
        data["content_included"] = False
        return data
