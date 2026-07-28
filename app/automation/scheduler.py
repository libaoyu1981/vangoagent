from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from app.automation.policy import next_run_at_from_schedule, render_prompt, validate_agent_turn_spec

AutomationExecutor = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


class SchedulerProvider:
    def __init__(
        self,
        store,
        executor: AutomationExecutor,
        *,
        policy_provider: Callable[[], dict[str, Any]] | None = None,
    ):
        self.store = store
        self.executor = executor
        self.policy_provider = policy_provider or (lambda: {})

    def safe_status(self, *, tenant_id: str = "default", project: str | None = None) -> dict[str, Any]:
        jobs = self.store.list_jobs(tenant_id, project=project)
        webhooks = self.store.list_webhooks(tenant_id, project=project)
        runs = self.store.list_runs(tenant_id, project=project, limit=20)
        policy = self._policy()
        return {
            "schema_version": "p1h-7.automation-status.v1",
            "global_kill_switch": bool(policy.get("global_kill_switch")),
            "scheduler_enabled": bool(policy.get("scheduler_enabled", True)),
            "webhook_enabled": bool(policy.get("webhook_enabled", True)),
            "jobs": [self.store.safe_job(job) for job in jobs],
            "webhooks": [self.store.safe_webhook(mapping) for mapping in webhooks],
            "recent_runs": runs,
            "hard_rules": {
                "arbitrary_command_allowed": False,
                "workflow_engine_open": False,
                "tenant_project_profile_allowlist_required": True,
                "webhook_payload_untrusted": True,
                "secret_plaintext_included": False,
            },
        }

    async def fire_due(self, *, tenant_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        if self._global_kill_switch() or not self._scheduler_enabled():
            return []
        if tenant_id is None and not bool(self._policy().get("scheduler_global_scan_approved", False)):
            return []
        due = await asyncio.to_thread(self.store.due_jobs, tenant_id, limit=limit)
        results = []
        # 逐 job 异常隔离：单个 job 抛错（如并发竞态下 begin_run 报 job_already_running）
        # 不得中断本批剩余到期任务
        for job in due:
            try:
                results.append(await self.run_job(job["tenant_id"], job["job_id"], trigger_type="schedule"))
            except Exception as exc:  # noqa: BLE001
                results.append({"job_id": job["job_id"], "status": "skipped", "error": f"{type(exc).__name__}: {exc}"})
        return results

    async def run_job(
        self,
        tenant_id: str,
        job_id: str,
        *,
        trigger_type: str = "manual",
        untrusted_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._global_kill_switch():
            raise ValueError("automation_global_kill_switch")
        if trigger_type == "schedule" and not self._scheduler_enabled():
            raise ValueError("automation_scheduler_disabled")
        if trigger_type == "webhook" and not self._webhook_enabled():
            raise ValueError("automation_webhook_disabled")
        job = await asyncio.to_thread(self.store.get_job, tenant_id, job_id)
        if not job:
            raise ValueError("job_not_found")
        spec = validate_agent_turn_spec(
            dict(job.get("spec") or {}),
            tenant_id=tenant_id,
            project=job["project"],
            profile_key=job.get("profile_key"),
        )
        run = await asyncio.to_thread(self.store.begin_run, tenant_id, job_id, trigger_type=trigger_type)
        prompt = render_prompt(
            spec["prompt_template"],
            spec.get("variables") or {},
            untrusted_payload=untrusted_payload if spec.get("payload_untrusted") or untrusted_payload is not None else None,
        )
        schedule_kind = str((spec.get("schedule") or {}).get("kind") or "manual")
        periodic = schedule_kind in {"interval", "cron"}
        # 只有 schedule 触发才推进/清空排程：手动『立即运行』不得吃掉 once 的预定执行、
        # 也不得改写 interval/cron 的既定相位
        advance = trigger_type == "schedule"
        try:
            result = await asyncio.wait_for(self.executor(job, prompt), timeout=float(spec.get("timeout_seconds") or 60))
            receipt = {
                "schema_version": "p1h-7.delivery-receipt.v1",
                "status": "delivered",
                "delivery": spec.get("delivery") or {"type": "run_events"},
                "trigger_type": trigger_type,
                "timeout_seconds": spec.get("timeout_seconds"),
                "concurrency": spec.get("concurrency"),
                "budget": spec.get("budget") or {},
                "content_included": False,
            }
            # 跑完再算下一次：执行时长超过间隔的任务按"完成时刻+间隔"推进，避免背靠背连跑；
            # once 推进后为 None → 清空 next_run_at（残留过期时间 → 无限重跑，修复前的存量 bug）
            next_run_at = self._next_run_after(spec) if advance else None
            return await asyncio.to_thread(
                lambda: self.store.finish_run(
                    tenant_id,
                    job_id,
                    run["run_id"],
                    status="succeeded",
                    result=result,
                    receipt=receipt,
                    next_run_at=next_run_at,
                    clear_next_run=advance and next_run_at is None and schedule_kind in {"once", "manual"},
                )
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            receipt = {
                "schema_version": "p1h-7.delivery-receipt.v1",
                "status": "failed",
                "trigger_type": trigger_type,
                "timeout_seconds": spec.get("timeout_seconds"),
                "concurrency": spec.get("concurrency"),
                "budget": spec.get("budget") or {},
                "content_included": False,
            }
            next_run_at = self._next_run_after(spec) if advance and periodic else None
            # 周期任务失败不停摆：推进 next_run_at 保持 enabled，连续失败熔断在 store 内处理
            return await asyncio.to_thread(
                lambda: self.store.finish_run(
                    tenant_id,
                    job_id,
                    run["run_id"],
                    status="failed",
                    error=error,
                    receipt=receipt,
                    next_run_at=next_run_at if periodic else None,
                    keep_enabled_on_failure=periodic,
                    failure_disable_threshold=int(self._policy().get("failure_disable_threshold") or 5),
                )
            )
        except BaseException as exc:
            # CancelledError（部署停机撞上在途 run）等不经 except Exception，若不收尾
            # running=1 永久泄漏、任务卡死。同步调用 finish_run（已取消的任务里再 await 会立刻再抛），
            # 收尾后原样重抛保持取消语义。
            with suppress(Exception):
                self.store.finish_run(
                    tenant_id,
                    job_id,
                    run["run_id"],
                    status="failed",
                    error=f"{type(exc).__name__}: run interrupted",
                    receipt={"schema_version": "p1h-7.delivery-receipt.v1", "status": "failed", "trigger_type": trigger_type, "content_included": False},
                    next_run_at=self._next_run_after(spec) if advance and periodic else None,
                    keep_enabled_on_failure=periodic,
                    failure_disable_threshold=int(self._policy().get("failure_disable_threshold") or 5),
                )
            raise

    def _next_run_after(self, spec: dict[str, Any]) -> str | None:
        """执行结束时刻推进排程；spec 异常时返回 None 而非让收尾流程崩掉。"""
        try:
            return next_run_at_from_schedule(spec, now=datetime.now(), after_run=True)
        except Exception:  # noqa: BLE001
            return None

    def _global_kill_switch(self) -> bool:
        return bool(self._policy().get("global_kill_switch"))

    def _scheduler_enabled(self) -> bool:
        return bool(self._policy().get("scheduler_enabled", True))

    def _webhook_enabled(self) -> bool:
        return bool(self._policy().get("webhook_enabled", True))

    def _policy(self) -> dict[str, Any]:
        return self.policy_provider() | self.store.policy()
