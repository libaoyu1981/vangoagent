"""定时任务（P2 用户级 scheduled tasks）测试：

- policy：cron/once/interval 的 next_run_at 语义（含 after_run 修复、时区、jitter、非法输入）
- store：finish_run 的 once 清空 / 周期失败不停摆 / 连续失败熔断 / delete_job
- scheduler：once 不重跑、cron 推进、失败保持 enabled
- /v1/tasks*：创建/列表/owner 隔离/启停/删除/重名 409/非法 schedule 400/数量上限
- 执行器：conversation delivery 落会话（假 loop，全文不截断）
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import app.gateway.main as main
from app.automation.policy import next_run_at_from_schedule, normalize_once_run_at, validate_agent_turn_spec
from app.automation.scheduler import SchedulerProvider
from app.automation.store import AutomationStore
from app.persistence.session_repo import SessionRepository
from vango_harness.context import Identity
from vango_harness.messages import Event

TZ = "Asia/Shanghai"


def _allowlist():
    return {"tenant_ids": ["tenant-a"], "projects": ["biao"], "profile_keys": ["*"]}


def _spec(**overrides):
    spec = {
        "target": "agent_turn",
        "prompt_template": "生成今天的标讯简报",
        "allowlist": _allowlist(),
        "schedule": {"kind": "manual"},
        "timeout_seconds": 5,
        "delivery": {"type": "run_events"},
    }
    spec.update(overrides)
    return spec


def _validated(**overrides):
    return validate_agent_turn_spec(_spec(**overrides), tenant_id="tenant-a", project="biao", profile_key=None)


# ---------------------------------------------------------------------------
# policy：next_run_at 语义
# ---------------------------------------------------------------------------


def test_cron_next_run_matches_expr_in_tz():
    spec = _validated(schedule={"kind": "cron", "expr": "30 9 * * *", "tz": TZ})
    nra = spec["next_run_at"]
    assert nra
    # 落库为本地 naive；换算回业务时区应恰为 09:30
    local = datetime.fromisoformat(nra).astimezone(ZoneInfo(TZ))
    assert (local.hour, local.minute) == (9, 30)
    assert datetime.fromisoformat(nra) > datetime.now() - timedelta(seconds=5)


def test_cron_invalid_expr_and_tz_rejected():
    with pytest.raises(ValueError, match="invalid_cron_expr"):
        _validated(schedule={"kind": "cron", "expr": "99 99 * * *", "tz": TZ})
    with pytest.raises(ValueError, match="cron_expr_required"):
        _validated(schedule={"kind": "cron", "tz": TZ})
    with pytest.raises(ValueError, match="invalid_schedule_tz"):
        _validated(schedule={"kind": "cron", "expr": "0 9 * * *", "tz": "Mars/Olympus"})


def test_cron_jitter_bounded():
    base_spec = _spec(schedule={"kind": "cron", "expr": "*/5 * * * *", "tz": TZ}, jitter_seconds=600)
    no_jitter = dict(base_spec, jitter_seconds=0)
    now = datetime.now()
    base = datetime.fromisoformat(next_run_at_from_schedule(validate_agent_turn_spec(no_jitter, tenant_id="tenant-a", project="biao", profile_key=None), now=now))
    for _ in range(5):
        jittered = datetime.fromisoformat(
            next_run_at_from_schedule(
                validate_agent_turn_spec(dict(base_spec), tenant_id="tenant-a", project="biao", profile_key=None), now=now
            )
        )
        assert base <= jittered <= base + timedelta(seconds=600)


def test_once_after_run_returns_none_but_initial_keeps_run_at():
    run_at = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds")
    spec = _validated(schedule={"kind": "once", "run_at": run_at})
    assert spec["next_run_at"] == run_at
    assert spec["schedule"]["run_at"] == run_at, "once run_at 归一化后回写 schedule"
    assert next_run_at_from_schedule(spec, after_run=True) is None


def test_once_run_at_normalization():
    # 带时区偏移 → 换算到服务器本地 naive
    aware = (datetime.now().astimezone() + timedelta(hours=1)).isoformat(timespec="seconds")
    local = normalize_once_run_at(aware)
    assert local is not None and "+" not in local and "Z" not in local
    # 过期 → None（编辑已执行过的 once 任务不得复活重跑）
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    assert normalize_once_run_at(past) is None
    # 非法/空 → 报错，而非静默"空串立即触发/坏串永不触发"
    with pytest.raises(ValueError, match="invalid_once_run_at"):
        normalize_once_run_at("not-a-date")
    with pytest.raises(ValueError, match="once_run_at_required"):
        normalize_once_run_at("")


def test_interval_after_run_advances():
    spec = _validated(schedule={"kind": "interval", "every_seconds": 120})
    now = datetime.now()
    nxt = next_run_at_from_schedule(spec, now=now, after_run=True)
    assert nxt is not None
    assert datetime.fromisoformat(nxt) >= now + timedelta(seconds=119)


# ---------------------------------------------------------------------------
# store：finish_run 语义 + delete
# ---------------------------------------------------------------------------


def _enabled_job(store: AutomationStore, **spec_overrides) -> dict:
    spec = _validated(**spec_overrides)
    job = store.propose_job(
        tenant_id="tenant-a", project="biao", profile_key=None, owner_user_id="user-a",
        name=f"t-{len(store.list_jobs('tenant-a'))}", spec=spec,
    )
    store.transition_job("tenant-a", job["job_id"], action="approve", actor="t")
    store.transition_job("tenant-a", job["job_id"], action="enable", actor="t")
    return store.get_job("tenant-a", job["job_id"])


def _backdate(store: AutomationStore, job_id: str, when: str) -> None:
    """模拟时间流逝：直接把 next_run_at 拨到过去（过期 run_at 已被 normalize 拒绝，不能用它造到期）。"""
    with store._conn() as c:  # noqa: SLF001
        c.execute("update automation_jobs set next_run_at=? where job_id=?", (when, job_id))


def _future_once():
    return {"kind": "once", "run_at": (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")}


def test_store_clear_next_run_on_once_success(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    job = _enabled_job(store, schedule=_future_once())
    _backdate(store, job["job_id"], past)
    assert store.due_jobs("tenant-a"), "once 到期任务应可触发"
    run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store.finish_run("tenant-a", job["job_id"], run["run_id"], status="succeeded", clear_next_run=True)
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["next_run_at"] is None, "once 成功后 next_run_at 必须清空（修复无限重跑）"
    assert fresh["status"] == "enabled" and not store.due_jobs("tenant-a")


def test_store_failure_keeps_periodic_enabled_and_circuit_breaks(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    nxt = (datetime.now() + timedelta(seconds=60)).isoformat(timespec="seconds")
    for i in range(1, 5):
        run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
        store.finish_run(
            "tenant-a", job["job_id"], run["run_id"], status="failed", error="boom",
            next_run_at=nxt, keep_enabled_on_failure=True, failure_disable_threshold=5,
        )
        fresh = store.get_job("tenant-a", job["job_id"])
        assert fresh["enabled"] is True and fresh["status"] == "enabled", f"第 {i} 次失败不应停摆"
        assert fresh["consecutive_failures"] == i
        assert fresh["next_run_at"] == nxt
    run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store.finish_run(
        "tenant-a", job["job_id"], run["run_id"], status="failed", error="boom",
        next_run_at=nxt, keep_enabled_on_failure=True, failure_disable_threshold=5,
    )
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["enabled"] is False and fresh["status"] == "disabled", "连续 5 次失败应熔断"
    assert fresh["decision_reason"] == "circuit_breaker_consecutive_failures"


def test_store_success_resets_failure_counter(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store.finish_run("tenant-a", job["job_id"], run["run_id"], status="failed", error="x", next_run_at=None, keep_enabled_on_failure=True)
    run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store.finish_run("tenant-a", job["job_id"], run["run_id"], status="succeeded")
    assert store.get_job("tenant-a", job["job_id"])["consecutive_failures"] == 0


def test_store_delete_job(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    assert store.delete_job("tenant-a", job["job_id"]) is True
    assert store.get_job("tenant-a", job["job_id"]) is None
    assert store.delete_job("tenant-a", "job_missing") is False


def test_store_disable_during_run_not_overwritten(tmp_path):
    """运行期间 disable 的决策不得被 finish_run 覆盖（否则 status='enabled'&enabled=0 非法态 → enable 恒 409）。"""
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store.transition_job("tenant-a", job["job_id"], action="disable", actor="u")
    store.finish_run("tenant-a", job["job_id"], run["run_id"], status="succeeded")
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["status"] == "disabled" and fresh["enabled"] is False
    # 再次 enable 必须直接成功，不需要反直觉的"先关再开"
    store.transition_job("tenant-a", job["job_id"], action="enable", actor="u")
    assert store.get_job("tenant-a", job["job_id"])["enabled"] is True


def test_store_enable_resets_failure_counter_after_circuit_break(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    for _ in range(3):
        run = store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
        store.finish_run(
            "tenant-a", job["job_id"], run["run_id"], status="failed", error="x",
            keep_enabled_on_failure=True, failure_disable_threshold=3,
        )
    assert store.get_job("tenant-a", job["job_id"])["status"] == "disabled", "3 次熔断"
    store.transition_job("tenant-a", job["job_id"], action="enable", actor="u")
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["consecutive_failures"] == 0, "人工复位必须清零，否则再失败一次立刻二次熔断"


def test_store_propose_rejects_cross_owner_same_name(tmp_path):
    """(tenant,project,name) 同名行复用会改写 owner——跨属主必须在事务内拒绝，防任务劫持。"""
    store = AutomationStore(str(tmp_path / "a.db"))
    spec = _validated(schedule={"kind": "interval", "every_seconds": 3600})
    store.propose_job(tenant_id="tenant-a", project="biao", profile_key=None, owner_user_id="user-a", name="日报", spec=spec)
    with pytest.raises(ValueError, match="job_name_exists"):
        store.propose_job(tenant_id="tenant-a", project="biao", profile_key=None, owner_user_id="user-b", name="日报", spec=dict(spec))


def test_store_startup_reconcile_orphan_running(tmp_path):
    """进程被 kill/断电遗留 running=1 → 重启（新建 store 实例）必须复位，否则任务永久卡死。"""
    db = str(tmp_path / "a.db")
    store = AutomationStore(db)
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    store.begin_run("tenant-a", job["job_id"], trigger_type="schedule")
    store2 = AutomationStore(db)  # 模拟重启：不 finish_run
    fresh = store2.get_job("tenant-a", job["job_id"])
    assert fresh["status"] == "enabled"
    store2.begin_run("tenant-a", job["job_id"], trigger_type="schedule")  # 不再 job_already_running
    runs = store2.list_runs("tenant-a", job_id=job["job_id"], limit=10)
    assert any(r["status"] == "aborted" and r["error"] == "process_restart" for r in runs)


# ---------------------------------------------------------------------------
# scheduler：端到端语义（假执行器）
# ---------------------------------------------------------------------------


async def _ok_executor(job, prompt):
    return {"ok": True, "final_preview": "done", "content_included": False}


async def _boom_executor(job, prompt):
    raise RuntimeError("boom")


def test_scheduler_once_runs_exactly_once(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    job = _enabled_job(store, schedule=_future_once())
    _backdate(store, job["job_id"], past)
    provider = SchedulerProvider(store, _ok_executor)
    runs = asyncio.run(provider.fire_due(tenant_id="tenant-a"))
    assert len(runs) == 1 and runs[0]["status"] == "succeeded"
    assert asyncio.run(provider.fire_due(tenant_id="tenant-a")) == [], "once 任务不得重跑"
    assert store.get_job("tenant-a", job["job_id"])["next_run_at"] is None


def test_scheduler_cron_advances_next_run(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "cron", "expr": "*/1 * * * *", "tz": TZ})
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    _backdate(store, job["job_id"], past)
    provider = SchedulerProvider(store, _ok_executor)
    runs = asyncio.run(provider.fire_due(tenant_id="tenant-a"))
    assert runs and runs[0]["status"] == "succeeded"
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["next_run_at"] and datetime.fromisoformat(fresh["next_run_at"]) > datetime.now() - timedelta(seconds=2)


def test_scheduler_manual_run_keeps_schedule(tmp_path):
    """手动『立即运行』不得吃掉 once 的预定执行，也不得改写周期任务的相位。"""
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule=_future_once())
    original = store.get_job("tenant-a", job["job_id"])["next_run_at"]
    provider = SchedulerProvider(store, _ok_executor)
    run = asyncio.run(provider.run_job("tenant-a", job["job_id"], trigger_type="manual"))
    assert run["status"] == "succeeded"
    assert store.get_job("tenant-a", job["job_id"])["next_run_at"] == original


def test_scheduler_cancellation_still_finishes_run(tmp_path):
    """取消（部署停机撞上在途 run）不经 except Exception——必须有 BaseException 兜底收尾，防 running=1 泄漏。"""

    async def _cancel_executor(job, prompt):
        raise asyncio.CancelledError()

    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    provider = SchedulerProvider(store, _cancel_executor)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(provider.run_job("tenant-a", job["job_id"], trigger_type="manual"))
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["status"] == "enabled", "周期任务被取消后仍保持 enabled"
    # running 位已复位：能再次 begin_run
    store.begin_run("tenant-a", job["job_id"], trigger_type="manual")


def test_fire_due_isolates_per_job_errors(tmp_path):
    """单个 job 报错（如 spec 损坏）不得中断本批其余到期任务。"""
    import json as _json

    store = AutomationStore(str(tmp_path / "a.db"))
    bad = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    good = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    _backdate(store, bad["job_id"], past)
    _backdate(store, good["job_id"], past)
    spec = dict(bad["spec"])
    spec["schedule"] = {"kind": "cron", "expr": "0 9 * * *", "tz": "Mars/Olympus"}  # 校验期即抛
    with store._conn() as c:  # noqa: SLF001
        c.execute("update automation_jobs set spec_json=? where job_id=?", (_json.dumps(spec), bad["job_id"]))
    provider = SchedulerProvider(store, _ok_executor)
    results = asyncio.run(provider.fire_due(tenant_id="tenant-a"))
    by_id = {r.get("job_id"): r for r in results}
    assert by_id[bad["job_id"]]["status"] == "skipped"
    assert by_id[good["job_id"]]["status"] == "succeeded", "好任务不得被坏任务拖死"


def test_scheduler_periodic_failure_keeps_enabled(tmp_path):
    store = AutomationStore(str(tmp_path / "a.db"))
    job = _enabled_job(store, schedule={"kind": "interval", "every_seconds": 60})
    provider = SchedulerProvider(store, _boom_executor)
    run = asyncio.run(provider.run_job("tenant-a", job["job_id"], trigger_type="manual"))
    assert run["status"] == "failed" and "boom" in (run["error"] or "")
    fresh = store.get_job("tenant-a", job["job_id"])
    assert fresh["enabled"] is True and fresh["status"] == "enabled"
    assert fresh["consecutive_failures"] == 1


# ---------------------------------------------------------------------------
# /v1/tasks* 端点
# ---------------------------------------------------------------------------


def _ident(user="user-a"):
    return Identity(
        user_id=user,
        channel_user_id=user,
        roles=["analyst"],
        permissions=["agent:biao:*"],
        attrs={"tenant_id": "tenant-a", "tenant_source": "test"},
    )


@pytest.fixture()
def tasks_client(tmp_path, monkeypatch):
    store = AutomationStore(str(tmp_path / "tasks.db"))
    monkeypatch.setattr(main, "_AUTOMATION", store)
    monkeypatch.setattr(main, "_SCHEDULER", SchedulerProvider(store, _ok_executor, policy_provider=main._automation_policy))
    ident_box = {"ident": _ident()}

    async def _fake_identity(request, fallback_user="demo-user"):
        return ident_box["ident"]

    monkeypatch.setattr(main, "_identity", _fake_identity)
    client = TestClient(main.app)
    client.headers.update({"X-Vango-Project": "biao"})
    return client, store, ident_box


def _task_body(**overrides):
    body = {
        "name": "标讯日报",
        "prompt_template": "生成一份今天的标讯简报",
        "schedule": {"kind": "cron", "expr": "30 9 * * *", "tz": TZ},
        "delivery": {"conversation": True},
        "timeout_seconds": 60,
    }
    body.update(overrides)
    return body


def test_tasks_crud_and_owner_isolation(tasks_client):
    client, store, ident_box = tasks_client
    # 创建即启用，next_run_at 就绪
    resp = client.post("/v1/tasks", json=_task_body())
    assert resp.status_code == 200, resp.text
    task = resp.json()["data"]
    assert task["enabled"] is True and task["status"] == "enabled"
    assert task["next_run_at"] and task["conversation_id"] == f"task:{task['job_id']}"
    job_id = task["job_id"]
    # spec 服务端强制项
    job = store.get_job("tenant-a", job_id)
    assert job["spec"]["run_as_owner"] is True and job["spec"]["user_task"] is True
    assert job["spec"]["allowlist"]["projects"] == ["biao"]
    assert job["spec"]["owner_identity_snapshot"]["roles"] == ["analyst"]
    # 列表可见
    listing = client.get("/v1/tasks").json()["data"]
    assert [t["job_id"] for t in listing] == [job_id]
    # 重名 409
    assert client.post("/v1/tasks", json=_task_body()).status_code == 409
    # owner 隔离：他人看不到/摸不到
    ident_box["ident"] = _ident("user-b")
    assert client.get("/v1/tasks").json()["data"] == []
    assert client.patch(f"/v1/tasks/{job_id}", json={"enabled": False}).status_code == 404
    assert client.delete(f"/v1/tasks/{job_id}").status_code == 404
    assert client.post(f"/v1/tasks/{job_id}/run").status_code == 404
    ident_box["ident"] = _ident()
    # 启停
    assert client.patch(f"/v1/tasks/{job_id}", json={"enabled": False}).json()["data"]["enabled"] is False
    assert client.patch(f"/v1/tasks/{job_id}", json={"enabled": True}).json()["data"]["enabled"] is True
    # 立即运行（假执行器）+ run 历史
    run = client.post(f"/v1/tasks/{job_id}/run")
    assert run.status_code == 200 and run.json()["data"]["status"] == "succeeded"
    runs = client.get(f"/v1/tasks/{job_id}/runs").json()["data"]
    assert runs and runs[0]["status"] == "succeeded"
    # 内容更新（改 prompt + 改 schedule）后仍 enabled
    patched = client.patch(
        f"/v1/tasks/{job_id}",
        json={"prompt_template": "改后的简报要求", "schedule": {"kind": "interval", "every_seconds": 3600}},
    )
    assert patched.status_code == 200, patched.text
    data = patched.json()["data"]
    assert data["prompt_template"] == "改后的简报要求" and data["enabled"] is True
    assert data["schedule"]["kind"] == "interval"
    # 删除
    assert client.delete(f"/v1/tasks/{job_id}").json()["data"]["deleted"] is True
    assert client.get("/v1/tasks").json()["data"] == []


def test_tasks_validation_and_limits(tasks_client, monkeypatch):
    client, store, ident_box = tasks_client
    # 非法 schedule kind
    resp = client.post("/v1/tasks", json=_task_body(schedule={"kind": "manual"}))
    assert resp.status_code == 400 and "schedule_kind" in resp.text
    # 非法 cron
    resp = client.post("/v1/tasks", json=_task_body(schedule={"kind": "cron", "expr": "bad", "tz": TZ}))
    assert resp.status_code == 400
    # 提示词超长
    resp = client.post("/v1/tasks", json=_task_body(prompt_template="x" * 4001))
    assert resp.status_code == 400 and "too_long" in resp.text
    # 数量上限
    monkeypatch.setattr(main, "_user_tasks_cfg", lambda: {"enabled": True, "max_per_user": 1})
    assert client.post("/v1/tasks", json=_task_body(name="第一个")).status_code == 200
    resp = client.post("/v1/tasks", json=_task_body(name="第二个"))
    assert resp.status_code == 409 and "task_limit_reached" in resp.text
    # 功能门
    monkeypatch.setattr(main, "_user_tasks_cfg", lambda: {"enabled": False})
    assert client.get("/v1/tasks").status_code == 403


def test_tasks_once_past_and_patch_semantics(tasks_client):
    import json as _json

    client, store, ident_box = tasks_client
    past = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    # 创建即过期 → 400（否则任务创建即死、静默不跑）
    resp = client.post("/v1/tasks", json=_task_body(name="过期单次", schedule={"kind": "once", "run_at": past}))
    assert resp.status_code == 400 and "once_run_at_past" in resp.text
    # 正常创建 → 模拟已执行（next_run_at 清空 + run_at 过期）
    future = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    resp = client.post("/v1/tasks", json=_task_body(name="单次任务", schedule={"kind": "once", "run_at": future}))
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["data"]["job_id"]
    job = store.get_job("tenant-a", job_id)
    spec = dict(job["spec"])
    spec["schedule"] = {"kind": "once", "run_at": past}
    with store._conn() as c:  # noqa: SLF001
        c.execute("update automation_jobs set next_run_at=null, spec_json=? where job_id=?", (_json.dumps(spec), job_id))
    # 只改提示词：200 且不复活重跑
    patched = client.patch(f"/v1/tasks/{job_id}", json={"prompt_template": "改后的提示词"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["data"]["next_run_at"] is None, "只改提示词不得把过期 once 复活成立即重跑"
    # 显式把 schedule 改成过期时间 → 400
    resp = client.patch(f"/v1/tasks/{job_id}", json={"schedule": {"kind": "once", "run_at": past}})
    assert resp.status_code == 400 and "once_run_at_past" in resp.text


def test_user_task_im_push_double_gated(tasks_client, monkeypatch):
    client, store, ident_box = tasks_client
    job = {"tenant_id": "tenant-a", "job_id": "job_x", "spec": {"user_task": True}}
    # 闸门一：全局 im_enabled=false（当前 config 默认）
    res = asyncio.run(main._push_task_result_to_im({"im_channel_id": "ch_x"}, job, "hi"))
    assert res["ok"] is False and res["error"] == "im_disabled_by_policy"
    # 闸门二：im_enabled 打开后，用户任务渠道仍需在白名单内
    monkeypatch.setattr(main, "_automation_policy", lambda: {"im_enabled": True})
    res = asyncio.run(main._push_task_result_to_im({"im_channel_id": "ch_x"}, job, "hi"))
    assert res["ok"] is False and res["error"] == "im_channel_not_allowed_for_user_tasks"


# ---------------------------------------------------------------------------
# 执行器：conversation delivery 落会话（假 loop，全文）
# ---------------------------------------------------------------------------


class _FakeLoop:
    def __init__(self, content: str):
        self._content = content

    async def run(self, ctx, messages):
        yield Event(type="final", data={"content": self._content})


def test_executor_conversation_delivery(tmp_path, monkeypatch):
    sessions = SessionRepository(str(tmp_path / "sessions.db"))
    monkeypatch.setattr(main, "_SESSIONS", sessions)
    long_report = "# 标讯日报\n" + ("数据行。" * 500)  # >500 字，验证会话全文不截断
    monkeypatch.setattr(main, "build_loop", lambda project, profile=None: _FakeLoop(long_report))
    monkeypatch.setattr(main, "_attach_observability", lambda ctx, trace=None: ctx)
    job = {
        "job_id": "job_test1",
        "tenant_id": "tenant-a",
        "project": "biao",
        "profile_key": None,
        "owner_user_id": "user-a",
        "name": "标讯日报",
        "spec": {
            "user_task": True,
            "run_as_owner": False,  # 单测不依赖身份快照路径
            "delivery": {"conversation": True},
        },
    }
    result = asyncio.run(main._execute_automation_agent_turn(job, "生成今天的标讯简报"))
    assert result["conversation_id"] == "task:job_test1"
    assert len(result["final_preview"]) <= 500
    conv = sessions.get_conversation("task:job_test1", "tenant-a")
    assert conv and conv["user_id"] == "user-a" and conv["title"].startswith("📅")
    msgs = sessions.list_messages("task:job_test1", tenant_id="tenant-a")
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == long_report, "会话里必须是全文，不得 500 字截断"
