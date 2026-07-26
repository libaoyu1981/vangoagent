from __future__ import annotations

import asyncio
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..context import RunContext
from ..run_events import SINK_STATE_KEY, USAGE_LEDGER_STATE_KEY, record_run_event
from ..secrets.redaction import redact_text
from .artifacts import collect_output_artifacts

_HEARTBEAT_SECONDS = 10
_TAIL_LIMIT = 8000
_EVENT_CHUNK_LIMIT = 2000


def _now_s() -> float:
    return time.time()


def _tail(text: str, limit: int = _TAIL_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


@dataclass
class BackgroundJob:
    job_id: str
    label: str
    ctx: RunContext
    cmd: list[str]
    cwd: Path
    env: dict[str, str]
    meta: dict[str, Any]
    timeout_s: int
    secret_values: list[str] = field(default_factory=list)
    status: str = "queued"
    created_at: float = field(default_factory=_now_s)
    updated_at: float = field(default_factory=_now_s)
    pid: int | None = None
    returncode: int | None = None
    cancel_requested: bool = False
    stdout_tail: str = ""
    stderr_tail: str = ""
    task: asyncio.Task | None = None
    proc: asyncio.subprocess.Process | None = None

    def public(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "run_id": self.ctx.run_id,
            "thread_id": self.ctx.thread_id,
            "tenant_id": self.ctx.tenant_id,
            "user_id": self.ctx.identity.user_id,
            "project": self.ctx.project,
            "label": self.label,
            "status": self.status,
            "pid": self.pid,
            "returncode": self.returncode,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "meta": dict(self.meta),
        }


class BackgroundJobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, BackgroundJob] = {}
        self._lock = asyncio.Lock()

    def get(self, job_id: str) -> BackgroundJob | None:
        return self._jobs.get(job_id)

    def list_live(self) -> list[BackgroundJob]:
        return list(self._jobs.values())

    async def start_command(
        self,
        *,
        ctx: RunContext,
        cmd: list[str],
        cwd: Path,
        env: dict[str, str],
        label: str,
        meta: dict[str, Any],
        timeout_s: int,
        secret_values: list[str] | None = None,
    ) -> BackgroundJob:
        job_id = str(uuid.uuid4())
        bg_ctx = self._copy_context(ctx)
        job = BackgroundJob(
            job_id=job_id,
            label=label,
            ctx=bg_ctx,
            cmd=list(cmd),
            cwd=cwd,
            env=dict(env),
            meta=dict(meta),
            timeout_s=timeout_s,
            secret_values=list(secret_values or []),
        )
        async with self._lock:
            self._jobs[job_id] = job
        job.task = asyncio.create_task(self._run(job), name=f"vango-background-job:{job_id}")
        return job

    async def cancel(self, job_id: str, *, reason: str = "user_requested") -> dict[str, Any]:
        job = self.get(job_id)
        if job is None:
            return {"ok": False, "reason": "job_not_running"}
        if job.status not in {"queued", "running", "cancel_requested"}:
            return {"ok": False, "reason": f"job_already_{job.status}", "job": job.public()}
        if job.proc is not None and job.proc.returncode is not None and job.status == "running":
            return {"ok": False, "reason": "job_process_already_exited", "job": job.public()}
        job.cancel_requested = True
        job.status = "cancel_requested"
        job.updated_at = _now_s()
        await record_run_event(job.ctx, "background_job_cancel_requested", {
            "job_id": job.job_id,
            "status": job.status,
            "reason": reason,
            **self._safe_meta(job),
        })
        if job.proc is not None and job.proc.returncode is None:
            await self._terminate(job.proc)
        return {"ok": True, "job": job.public()}

    async def wait(self, job_id: str, timeout_s: float | None = None) -> BackgroundJob | None:
        job = self.get(job_id)
        if job is None or job.task is None:
            return job
        await asyncio.wait_for(job.task, timeout=timeout_s)
        return job

    def _copy_context(self, ctx: RunContext) -> RunContext:
        state: dict[str, Any] = {}
        for key in (SINK_STATE_KEY, USAGE_LEDGER_STATE_KEY):
            if key in ctx.state:
                state[key] = ctx.state[key]
        for key in ("agent_profile", "active_skill", "skill_package", "skill_version"):
            if key in ctx.state:
                state[key] = ctx.state[key]
        return ctx.model_copy(update={"state": state}, deep=False)

    async def _run(self, job: BackgroundJob) -> None:
        started = _now_s()
        job.status = "running"
        job.updated_at = started
        await record_run_event(job.ctx, "background_job_started", {
            "job_id": job.job_id,
            "status": job.status,
            "label": job.label,
            "timeout_s": job.timeout_s,
            "cwd": str(job.cwd),
            "env_keys": sorted(job.env.keys()),
            **self._safe_meta(job),
        })
        heartbeat_task: asyncio.Task | None = None
        stdout_task: asyncio.Task | None = None
        stderr_task: asyncio.Task | None = None
        try:
            job.proc = await asyncio.create_subprocess_exec(
                *job.cmd,
                cwd=str(job.cwd),
                env=job.env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            job.pid = job.proc.pid
            await record_run_event(job.ctx, "background_job_process_started", {
                "job_id": job.job_id,
                "pid": job.pid,
                "status": job.status,
                **self._safe_meta(job),
            })
            heartbeat_task = asyncio.create_task(self._heartbeat(job, started))
            stdout_task = asyncio.create_task(self._pump(job, "stdout", job.proc.stdout))
            stderr_task = asyncio.create_task(self._pump(job, "stderr", job.proc.stderr))
            try:
                job.returncode = await asyncio.wait_for(job.proc.wait(), timeout=job.timeout_s)
            except asyncio.TimeoutError:
                job.cancel_requested = True
                await record_run_event(job.ctx, "background_job_timeout", {
                    "job_id": job.job_id,
                    "status": "timeout",
                    "timeout_s": job.timeout_s,
                    "elapsed_s": round(_now_s() - started, 3),
                    **self._safe_meta(job),
                })
                await self._terminate(job.proc)
                job.returncode = await job.proc.wait()
            if stdout_task:
                await stdout_task
            if stderr_task:
                await stderr_task
            job.updated_at = _now_s()
            if job.cancel_requested:
                job.status = "cancelled"
                await record_run_event(job.ctx, "background_job_cancelled", self._finish_payload(job, started))
            elif job.returncode == 0:
                job.status = "succeeded"
                await record_run_event(job.ctx, "background_job_finished", self._finish_payload(job, started))
            else:
                job.status = "failed"
                await record_run_event(job.ctx, "background_job_finished", self._finish_payload(job, started))
        except Exception as exc:  # noqa: BLE001
            job.status = "failed"
            job.updated_at = _now_s()
            await record_run_event(job.ctx, "background_job_failed", {
                "job_id": job.job_id,
                "status": job.status,
                "error_type": type(exc).__name__,
                "message": str(exc)[:1000],
                "elapsed_s": round(_now_s() - started, 3),
                **self._safe_meta(job),
            })
        finally:
            if heartbeat_task:
                heartbeat_task.cancel()
            for task in (heartbeat_task, stdout_task, stderr_task):
                if task:
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
            job.updated_at = _now_s()

    async def _heartbeat(self, job: BackgroundJob, started: float) -> None:
        while True:
            await asyncio.sleep(_HEARTBEAT_SECONDS)
            if job.status not in {"running", "cancel_requested"}:
                return
            await record_run_event(job.ctx, "background_job_heartbeat", {
                "job_id": job.job_id,
                "status": job.status,
                "pid": job.pid,
                "elapsed_s": round(_now_s() - started, 3),
                **self._safe_meta(job),
            })

    async def _pump(self, job: BackgroundJob, stream_name: str, stream) -> None:
        if stream is None:
            return
        while True:
            data = await stream.readline()
            if not data:
                return
            text = redact_text(data.decode("utf-8", "replace"), job.secret_values)
            if stream_name == "stdout":
                job.stdout_tail = _tail(job.stdout_tail + text)
            else:
                job.stderr_tail = _tail(job.stderr_tail + text)
            job.updated_at = _now_s()
            await record_run_event(job.ctx, "background_job_output", {
                "job_id": job.job_id,
                "status": job.status,
                "stream": stream_name,
                "text": text[:_EVENT_CHUNK_LIMIT],
                "truncated": len(text) > _EVENT_CHUNK_LIMIT,
                **self._safe_meta(job),
            })

    async def _terminate(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        if os.name == "nt" and proc.pid:
            killer = None
            try:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=5)
            except Exception:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        else:
            try:
                proc.terminate()
            except ProcessLookupError:
                return
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    def _safe_meta(self, job: BackgroundJob) -> dict[str, Any]:
        return {
            "skill": job.meta.get("skill"),
            "entrypoint": job.meta.get("entrypoint"),
            "entrypoint_path": job.meta.get("entrypoint_path"),
            "entrypoint_type": job.meta.get("entrypoint_type"),
            "argv_count": job.meta.get("argv_count"),
        }

    def _finish_payload(self, job: BackgroundJob, started: float) -> dict[str, Any]:
        payload = {
            "job_id": job.job_id,
            "status": job.status,
            "pid": job.pid,
            "returncode": job.returncode,
            "elapsed_s": round(_now_s() - started, 3),
            "stdout_tail": job.stdout_tail,
            "stderr_tail": job.stderr_tail,
            **self._safe_meta(job),
        }
        if job.status == "succeeded":
            skill_name = str(job.meta.get("skill") or "")
            base_raw = job.env.get("VANGO_SKILL_DIR")
            if skill_name and base_raw:
                try:
                    artifacts = collect_output_artifacts(
                        base_dir=Path(base_raw),
                        cwd=job.cwd,
                        stdout=job.stdout_tail,
                        since_ts=started,
                        run_id=job.ctx.run_id,
                        skill=skill_name,
                    )
                except Exception as exc:  # noqa: BLE001
                    payload["artifact_error"] = f"{type(exc).__name__}: {exc}"
                else:
                    if artifacts:
                        for item in artifacts:
                            item["job_id"] = job.job_id
                        payload["artifacts"] = artifacts
        return payload


def summarize_job_events(rows: list[dict]) -> dict[str, Any]:
    events = [row for row in rows if (row.get("payload") or {}).get("job_id")]
    if not events:
        return {}
    first = events[0]
    latest = events[-1]
    first_payload = first.get("payload") or {}
    payload = latest.get("payload") or {}
    job_id = payload.get("job_id") or (first.get("payload") or {}).get("job_id")
    status = payload.get("status") or "unknown"
    for row in reversed(events):
        event_type = row.get("event_type")
        p = row.get("payload") or {}
        if event_type in {"background_job_finished", "background_job_cancelled", "background_job_failed", "background_job_timeout"}:
            status = p.get("status") or ("cancelled" if event_type == "background_job_cancelled" else "failed")
            break
    return {
        "job_id": job_id,
        "run_id": latest.get("run_id"),
        "thread_id": latest.get("thread_id"),
        "tenant_id": latest.get("tenant_id"),
        "user_id": latest.get("user_id"),
        "project": latest.get("project"),
        "agent_profile": latest.get("agent_profile"),
        "skill": first_payload.get("skill") or payload.get("skill"),
        "entrypoint": first_payload.get("entrypoint") or payload.get("entrypoint"),
        "label": first_payload.get("label") or payload.get("label"),
        "status": status,
        "started_at": first.get("created_at"),
        "updated_at": latest.get("created_at"),
        "event_count": len(events),
        "last_event_type": latest.get("event_type"),
        "last_payload": payload,
        "events": events,
    }


BACKGROUND_JOBS = BackgroundJobManager()
