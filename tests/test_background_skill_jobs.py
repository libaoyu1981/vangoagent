from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path

from app.persistence.run_event_repo import RunEventRepository
from vango_harness.context import Identity, RunContext
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.skills.store import SkillStore
from vango_harness.tools.background_jobs import BackgroundJobManager
from vango_harness.tools.builtins.skill_script import RunSkillScriptTool


def _ctx(tmp_path: Path) -> RunContext:
    ctx = RunContext(
        run_id="run-bg",
        thread_id="thread-bg",
        tenant_id="tenant-a",
        project="baixingle",
        identity=Identity(user_id="user-a", permissions=["agent:baixingle:skill:run"]),
    )
    ctx.state[SINK_STATE_KEY] = RunEventRepository(str(tmp_path / "run-events.db"))
    ctx.state["active_skill"] = "bg-entry"
    ctx.state["allowed_tools"] = ["run_skill_script"]
    return ctx


def _skill(tmp_path: Path, script: str, *, timeout_s: int = 5) -> SkillStore:
    skill_dir = tmp_path / "skills" / "custom" / "bg-entry"
    work_dir = skill_dir / ".work"
    work_dir.mkdir(parents=True)
    (work_dir / "run.py").write_text(script, encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        "\n".join([
            "---",
            "schema_version: 2",
            "name: bg-entry",
            "description: Background job entry",
            "version: 1.0.0",
            "project: baixingle",
            "allowed-tools: [run_skill_script]",
            "permission_codes: [agent:baixingle:skill:run]",
            "metadata:",
            "  vango:",
            "    project: baixingle",
            "    runtime:",
            "      entrypoints:",
            "        refresh:",
            "          type: python",
            "          path: .work/run.py",
            "          cwd: .",
            "          background: true",
            f"          timeout_s: {timeout_s}",
            "          default_args:",
            "            - --live",
            "---",
            "body",
        ]),
        encoding="utf-8",
    )
    return SkillStore([str(tmp_path / "skills")]).discover()


def test_run_skill_script_background_entrypoint_records_progress_and_finish(tmp_path):
    store = _skill(
        tmp_path,
        textwrap.dedent(
            """
            import sys, time
            print("args=" + ",".join(sys.argv[1:]), flush=True)
            time.sleep(0.1)
            print("done", flush=True)
            """
        ).strip(),
    )
    ctx = _ctx(tmp_path)
    manager = BackgroundJobManager()

    async def run():
        result = await RunSkillScriptTool(store, background_jobs=manager).invoke(
            {"entrypoint": "refresh", "args": ["--period", "2026-06"]},
            ctx,
        )
        assert result.is_error is False
        assert result.meta["background_job"] is True
        assert result.meta["entrypoint"] == "refresh"
        job_id = result.meta["job_id"]
        await manager.wait(job_id, timeout_s=5)
        return job_id

    job_id = asyncio.run(run())

    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    events = [row["event_type"] for row in rows if row["payload"].get("job_id") == job_id]
    assert "background_job_started" in events
    assert "background_job_output" in events
    assert "background_job_finished" in events
    output = "\n".join(row["payload"].get("text", "") for row in rows if row["event_type"] == "background_job_output")
    assert "--live,--period,2026-06" in output


def test_background_job_can_cancel_running_process(tmp_path):
    store = _skill(
        tmp_path,
        "import time\nprint('started', flush=True)\ntime.sleep(30)\nprint('never', flush=True)\n",
        timeout_s=60,
    )
    ctx = _ctx(tmp_path)
    manager = BackgroundJobManager()

    async def run():
        result = await RunSkillScriptTool(store, background_jobs=manager).invoke({"entrypoint": "refresh"}, ctx)
        job_id = result.meta["job_id"]
        await asyncio.sleep(0.2)
        cancel = await manager.cancel(job_id, reason="test_cancel")
        assert cancel["ok"] is True
        await manager.wait(job_id, timeout_s=5)
        return job_id

    job_id = asyncio.run(run())

    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    events = [row["event_type"] for row in rows if row["payload"].get("job_id") == job_id]
    assert "background_job_cancel_requested" in events
    assert "background_job_cancelled" in events


def test_background_entrypoint_status_args_do_not_start_new_job(tmp_path):
    store = _skill(tmp_path, "print('should-not-run', flush=True)")
    ctx = _ctx(tmp_path)
    manager = BackgroundJobManager()

    async def run():
        result = await RunSkillScriptTool(store, background_jobs=manager).invoke(
            {"entrypoint": "refresh", "args": ["--status", "job-123"]},
            ctx,
        )
        assert result.is_error is False
        assert result.meta["background_job_control"] is True
        assert result.meta["job_id"] == "job-123"
        assert manager.list_live() == []
        assert "no new script process was started" in result.content

    asyncio.run(run())

    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    assert not [row for row in rows if row["event_type"].startswith("background_job_")]


def test_cancel_finished_background_job_does_not_rewrite_terminal_status(tmp_path):
    store = _skill(tmp_path, "print('done', flush=True)")
    ctx = _ctx(tmp_path)
    manager = BackgroundJobManager()

    async def run():
        result = await RunSkillScriptTool(store, background_jobs=manager).invoke({"entrypoint": "refresh"}, ctx)
        job_id = result.meta["job_id"]
        job = await manager.wait(job_id, timeout_s=5)
        assert job is not None
        assert job.status == "succeeded"
        cancel = await manager.cancel(job_id, reason="too_late")
        assert cancel["ok"] is False
        assert cancel["reason"] == "job_already_succeeded"
        return job_id

    job_id = asyncio.run(run())

    rows = ctx.state[SINK_STATE_KEY].list_by_run("tenant-a", ctx.run_id)
    events = [row["event_type"] for row in rows if row["payload"].get("job_id") == job_id]
    assert events.count("background_job_finished") == 1
    assert "background_job_cancel_requested" not in events
