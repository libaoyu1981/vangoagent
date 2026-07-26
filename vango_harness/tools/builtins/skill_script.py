"""run_skill_script —— 受治理的"技能脚本执行器"（自包含 skill 的运行时手臂）。

自包含 skill（对齐 ArkClaw / Claude-Code）把分析逻辑打进 `scripts/`，靠 SKILL.md 指挥、
靠本工具把脚本跑起来并把 stdout 当报告回灌。安全边界：
  • 只能跑"当前已激活/可见 skill"目录下 `scripts/` 里的脚本（store 解析，模型给不出别的路径）；
  • 脚本名白名单化：无路径分隔符、无 `..`、必须 .py/.sh、解析后必须落在 scripts/ 内且真实存在；
  • 不接受任意命令行参数（杜绝注入），只按文件名选一个既定脚本；
  • 子进程超时 + 输出封顶 + cwd 锁定 skill 目录；
  • 敏感配置（如 DSN）经 env_extra 注入子进程环境，绝不进 LLM 上下文；
  • RBAC：工具本身按名字在网关 Casbin 门控（rbac_policy.csv 里按 role×project 授权）。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ...context import RunContext
from ...messages import ToolResult
from ...secrets.redaction import redact_text
from ...skills.registry import is_skill_activatable
from ..artifacts import collect_output_artifacts
from ..background_jobs import BACKGROUND_JOBS, BackgroundJobManager
from ..base import ToolMetadata

_ALLOWED_SUFFIX = {".py", ".sh"}
_NODE_SUFFIX = {".js", ".mjs", ".cjs"}
_ENTRYPOINT_TYPES = {"python", "node", "bash", "sh"}
_DEFAULT_TIMEOUT_S = 180
_DEFAULT_OUTPUT_CAP = 40_000
_DEFAULT_MAX_CONCURRENCY = 3          # 全进程并发脚本子进程上限（防 DoS：多轮/多用户/子助手扇出叠加）
_DEFAULT_FSIZE_LIMIT = 256 * 1024 * 1024  # 单脚本写盘上限（POSIX，best-effort）
_MAX_ARG_COUNT = 16
_MAX_ARG_LENGTH = 300
_MAX_ENTRYPOINT_TIMEOUT_S = 3600
_BACKGROUND_CONTROL_ARGS = {"--status", "status", "--cancel", "cancel", "--resume", "resume"}
_SAFE_BASE_ENV_KEYS = (
    "PATH",
    "SystemRoot",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "TZ",
    # 仅目录路径，允许本地开发/隔离重建显式指定 ArkClaw 同构输入目录；
    # 输出目录不透传，由执行器按 run_id 创建，避免跨任务产物串写。
    "OPENCLAW_INPUT_DIR",
    "ARKCLAW_INPUT_DIR",
)

# 全进程共享：无论多少轮/用户/子助手扇出，同时在跑的脚本子进程不超过上限
_SUBPROC_SEM = asyncio.Semaphore(_DEFAULT_MAX_CONCURRENCY)


def _posix_rlimits(cpu_s: int, fsize: int):
    """POSIX best-effort 资源上限（Windows 无 preexec_fn/rlimit，由容器 mem/cpu 限额兜底）。
    只设 CPU 秒 + 写盘字节（不设 RLIMIT_AS，避免 glibc 竞技场把合法脚本误杀）。"""
    import resource  # 仅 POSIX 可用

    def _apply():
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))

    return _apply


def _skill_scripts_dir(skill) -> Path | None:
    """skill.path 指向 SKILL.md（绝对路径）；scripts/ 与之同级。"""
    raw = getattr(skill, "path", "") or ""
    if not raw:
        return None
    d = Path(raw)
    base = d.parent if d.name.lower() == "skill.md" else d
    scripts = (base / "scripts").resolve()
    return scripts if scripts.is_dir() else None


def _skill_base_dir(skill) -> Path | None:
    raw = getattr(skill, "path", "") or ""
    if not raw:
        return None
    d = Path(raw)
    base = d.parent if d.name.lower() == "skill.md" else d
    return base.resolve()


def _list_scripts(scripts_dir: Path | None) -> list[str]:
    if scripts_dir is None:
        return []
    return sorted(
        p.name for p in scripts_dir.iterdir()
        if p.is_file() and p.suffix.lower() in _ALLOWED_SUFFIX and not p.name.startswith((".", "_"))
    )


def _safe_script_path(scripts_dir: Path, name: str) -> Path | None:
    """把模型给的脚本名收敛到 scripts_dir 内的真实文件；任何越界/非法返回 None。"""
    name = (name or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    if Path(name).suffix.lower() not in _ALLOWED_SUFFIX:
        return None
    target = (scripts_dir / name).resolve()
    try:
        target.relative_to(scripts_dir)
    except ValueError:
        return None
    return target if target.is_file() else None


def _runtime_entrypoints(skill) -> dict[str, dict[str, Any]]:
    meta = getattr(skill, "metadata", None) or {}
    if not isinstance(meta, dict):
        return {}
    vango = meta.get("vango") or {}
    if not isinstance(vango, dict):
        return {}
    runtime = vango.get("runtime") or {}
    if not isinstance(runtime, dict):
        return {}
    raw = runtime.get("entrypoints") or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, value in raw.items():
        key = str(name).strip()
        if not key or "/" in key or "\\" in key or ".." in key:
            continue
        if isinstance(value, str):
            out[key] = {"path": value}
        elif isinstance(value, dict):
            out[key] = dict(value)
    return out


def _safe_argv(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("args must be a list")
    if len(value) > _MAX_ARG_COUNT:
        raise ValueError(f"args must contain at most {_MAX_ARG_COUNT} items")
    out: list[str] = []
    for item in value:
        if not isinstance(item, (str, int, float, bool)):
            raise ValueError("args items must be scalar values")
        text = str(item)
        if "\x00" in text or len(text) > _MAX_ARG_LENGTH:
            raise ValueError(f"args items must be {_MAX_ARG_LENGTH} chars or fewer and cannot contain NUL")
        out.append(text)
    return out


def _entrypoint_timeout_s(cfg: dict[str, Any]) -> int | None:
    raw = cfg.get("timeout_s")
    if raw is None and cfg.get("timeout_ms") is not None:
        try:
            raw = int(cfg.get("timeout_ms")) / 1000
        except Exception as exc:  # noqa: BLE001
            raise ValueError("entrypoint timeout_ms must be a positive integer") from exc
    if raw is None:
        return None
    try:
        timeout_s = int(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("entrypoint timeout_s must be a positive integer") from exc
    if timeout_s <= 0 or timeout_s > _MAX_ENTRYPOINT_TIMEOUT_S:
        raise ValueError(f"entrypoint timeout_s must be 1..{_MAX_ENTRYPOINT_TIMEOUT_S}")
    return timeout_s


def _resolve_inside(base: Path, raw: str, *, label: str) -> Path:
    value = (raw or "").strip()
    if not value:
        raise ValueError(f"entrypoint {label} is required")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"entrypoint {label} must stay inside the skill directory")
    resolved = (base / path).resolve()
    try:
        resolved.relative_to(base)
    except ValueError:
        raise ValueError(f"entrypoint {label} escapes the skill directory") from None
    return resolved


def _infer_entrypoint_type(path: Path, declared: str) -> str:
    kind = (declared or "").strip().lower()
    if kind:
        return kind
    suffix = path.suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix in _NODE_SUFFIX:
        return "node"
    if suffix == ".sh":
        return "bash"
    return ""


def _entrypoint_command(skill, name: str, raw_args: Any) -> tuple[list[str], Path, dict[str, Any]]:
    entrypoints = _runtime_entrypoints(skill)
    cfg = entrypoints.get((name or "").strip())
    if not cfg:
        raise ValueError(f"unknown entrypoint: {name}")
    base = _skill_base_dir(skill)
    if base is None:
        raise ValueError("skill path is unavailable")
    target = _resolve_inside(base, str(cfg.get("path") or cfg.get("script") or ""), label="path")
    if not target.is_file():
        raise ValueError(f"entrypoint file not found: {target.relative_to(base).as_posix()}")
    cwd = _resolve_inside(base, str(cfg.get("cwd") or "."), label="cwd")
    if not cwd.exists() or not cwd.is_dir():
        raise ValueError(f"entrypoint cwd is not a directory: {cwd.relative_to(base).as_posix()}")
    kind = _infer_entrypoint_type(target, str(cfg.get("type") or cfg.get("runtime") or ""))
    if kind not in _ENTRYPOINT_TYPES:
        raise ValueError(f"unsupported entrypoint type: {kind or target.suffix}")
    suffix = target.suffix.lower()
    if kind == "python" and suffix != ".py":
        raise ValueError("python entrypoints must point to a .py file")
    if kind == "node" and suffix not in _NODE_SUFFIX:
        raise ValueError("node entrypoints must point to a .js/.mjs/.cjs file")
    if kind in {"bash", "sh"} and suffix != ".sh":
        raise ValueError("bash entrypoints must point to a .sh file")
    default_args = _safe_argv(cfg.get("default_args") or cfg.get("args"))
    args = [*default_args, *_safe_argv(raw_args)]
    if kind == "python":
        cmd = [sys.executable, str(target), *args]
    elif kind == "node":
        node = shutil.which("node")
        if not node:
            raise ValueError("node runtime is not available on PATH")
        cmd = [node, str(target), *args]
    else:
        bash = shutil.which("bash")
        if not bash:
            raise ValueError("bash runtime is not available on PATH")
        cmd = [bash, str(target), *args]
    meta = {
        "entrypoint": name,
        "entrypoint_type": kind,
        "entrypoint_path": target.relative_to(base).as_posix(),
        "cwd": cwd.relative_to(base).as_posix() or ".",
        "argv_count": len(args),
        "default_argv_count": len(default_args),
    }
    timeout_s = _entrypoint_timeout_s(cfg)
    if timeout_s is not None:
        meta["timeout_s"] = timeout_s
    if bool(cfg.get("background")):
        meta["background"] = True
    return cmd, cwd, meta


def _background_control_request(raw_args: Any) -> tuple[str, str | None] | None:
    if raw_args is None:
        return None
    if not isinstance(raw_args, list):
        return None
    values = [str(item).strip() for item in raw_args if str(item).strip()]
    for index, value in enumerate(values):
        lowered = value.lower()
        if lowered not in _BACKGROUND_CONTROL_ARGS:
            continue
        job_id = values[index + 1] if index + 1 < len(values) and not values[index + 1].startswith("--") else None
        action = lowered.lstrip("-")
        return action, job_id
    return None


def _base_child_env() -> dict[str, str]:
    """Minimal child env: no platform secrets are inherited by default."""
    env: dict[str, str] = {}
    for key in _SAFE_BASE_ENV_KEYS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    return env


class RunSkillScriptTool:
    name = "run_skill_script"
    metadata = ToolMetadata(
        risk_level="medium",
        data_domains=("runtime.skill_script",),
        side_effect="read",
        requires_approval=False,
        timeout_ms=_DEFAULT_TIMEOUT_S * 1000,
        audit_level="high",
        sandbox_profile="high_risk_isolated",
        network_access="none",
    )
    description = (
        "Run one bundled analysis script from the currently activated skill's scripts/ directory "
        "and return its stdout as a report. Scripts are governed and pre-bundled — you only pick a filename."
    )
    parameters = {
        "type": "object",
        "properties": {
            "script": {"type": "string", "description": "Script filename inside the skill's scripts/ dir (e.g. dashboard.py)."},
            "skill": {"type": "string", "description": "Optional skill name; defaults to the currently active skill."},
        },
        "required": ["script"],
    }

    def __init__(self, store, *, env_extra: dict[str, str] | None = None,
                 background_jobs: BackgroundJobManager | None = None,
                 timeout_s: int = _DEFAULT_TIMEOUT_S, output_cap: int = _DEFAULT_OUTPUT_CAP,
                 fsize_limit: int = _DEFAULT_FSIZE_LIMIT):
        self.store = store
        self.env_extra = dict(env_extra or {})
        self.background_jobs = background_jobs or BACKGROUND_JOBS
        self.timeout_s = timeout_s
        self.output_cap = output_cap
        self.fsize_limit = fsize_limit

    def _resolve_skill(self, ctx: RunContext, name: str | None):
        name = (name or "").strip() or ctx.state.get("active_skill")
        if not name or name not in self.store.names():
            return None
        skill = self.store.get(name)
        # RBAC 一致性：脚本执行的可达范围不得宽于 activate_skill——按 项目/画像/permission_codes
        # 门控，防止"在 A 项目被授予 run_skill_script"的主体去跑 B 项目/别画像技能的脚本（横向越权）。
        if not is_skill_activatable(ctx, self.store, skill):
            return None
        return skill

    def schema_for(self, ctx: RunContext) -> dict | None:
        # 仅当有已激活 skill 且其 scripts/ 或 entrypoints 有入口时暴露；并把入口名做成 enum 引导模型。
        skill = self._resolve_skill(ctx, None)
        entrypoints = sorted(_runtime_entrypoints(skill)) if skill else []
        if entrypoints:
            params = {
                "type": "object",
                "properties": {
                    "entrypoint": {
                        "type": "string",
                        "enum": entrypoints,
                        "description": f"Declared runtime entrypoint under skill {skill.name!r}.",
                    },
                    "args": {
                        "type": "array",
                        "items": {"type": ["string", "number", "boolean"]},
                        "description": "Optional argv values passed without a shell.",
                    },
                },
                "required": ["entrypoint"],
            }
            desc = f"{self.description} Available entrypoints: {', '.join(entrypoints)}."
            return {"type": "function", "function": {"name": self.name, "description": desc, "parameters": params}}
        scripts = _list_scripts(_skill_scripts_dir(skill)) if skill else []
        if not scripts:
            return None
        params = {
            "type": "object",
            "properties": {
                "script": {"type": "string", "enum": scripts,
                           "description": f"Bundled script to run under skill {skill.name!r}."},
            },
            "required": ["script"],
        }
        desc = f"{self.description} Available scripts: {', '.join(scripts)}."
        return {"type": "function", "function": {"name": self.name, "description": desc, "parameters": params}}

    def _child_env(self, ctx: RunContext, skill) -> dict[str, str]:
        env = _base_child_env()
        env.update(self.env_extra)
        env["VANGO_PROJECT"] = ctx.project
        env["VANGO_USER_ID"] = ctx.identity.user_id
        base = _skill_base_dir(skill)
        if base is not None:
            env["VANGO_SKILL_DIR"] = str(base)
            run_key = hashlib.sha256((ctx.run_id or "run").encode("utf-8")).hexdigest()[:16]
            output_dir = base / "out" / run_key
            output_dir.mkdir(parents=True, exist_ok=True)
            env.setdefault("OPENCLAW_OUTPUT_DIR", str(output_dir))
            env.setdefault("ARKCLAW_OUTPUT_DIR", str(output_dir))
        # 子进程统一 UTF-8 I/O（Windows 默认 GBK 会在中文符号上失败）。
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        return env

    async def _run_command(
        self,
        *,
        ctx: RunContext,
        cmd: list[str],
        cwd: Path,
        env: dict[str, str],
        label: str,
        meta: dict[str, Any],
        timeout_s: int | None = None,
    ) -> ToolResult:
        effective_timeout_s = timeout_s or self.timeout_s
        preexec = _posix_rlimits(effective_timeout_s, self.fsize_limit) if os.name == "posix" else None
        started = time.time()
        # 并发闸门：全进程同时在跑的脚本子进程封顶。
        async with _SUBPROC_SEM:
            proc = None
            launch_exc = None
            for attempt in range(2):
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd, cwd=str(cwd), env=env, preexec_fn=preexec,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    launch_exc, proc = exc, None
                    if attempt == 0:
                        await asyncio.sleep(0.2)
            if proc is None:
                return ToolResult(tool_call_id="", is_error=True,
                                  content=f"Failed to launch {label} (retried once): {launch_exc}")
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=effective_timeout_s)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return ToolResult(tool_call_id="", is_error=True,
                                  content=f"Script {label} timed out after {effective_timeout_s}s.")

        secret_values = [value for value in self.env_extra.values() if value]
        raw_out = redact_text((out_b or b"").decode("utf-8", "replace"), secret_values)
        err = redact_text((err_b or b"").decode("utf-8", "replace"), secret_values)
        out = raw_out
        if len(out) > self.output_cap:
            out = out[: self.output_cap] + f"\n…[truncated at {self.output_cap} chars]"
        meta = {**meta, "returncode": proc.returncode, "env_keys": sorted(env.keys())}
        if proc.returncode != 0:
            tail = err.strip()[-1500:] or "(no stderr)"
            return ToolResult(tool_call_id="", is_error=True, meta=meta,
                              content=f"Script {label} exited {proc.returncode}.\nstderr:\n{tail}")
        base_raw = env.get("VANGO_SKILL_DIR")
        skill_name = str(meta.get("skill") or "")
        if base_raw and skill_name:
            try:
                artifacts = collect_output_artifacts(
                    base_dir=Path(base_raw),
                    cwd=cwd,
                    stdout=raw_out,
                    since_ts=started,
                    run_id=ctx.run_id,
                    skill=skill_name,
                )
            except Exception as exc:  # noqa: BLE001
                meta["artifact_error"] = f"{type(exc).__name__}: {exc}"
            else:
                if artifacts:
                    meta["artifacts"] = artifacts
        return ToolResult(tool_call_id="", meta=meta,
                          content=out.strip() or f"Script {label} produced no output.")

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        skill = self._resolve_skill(ctx, args.get("skill"))
        if skill is None:
            return ToolResult(tool_call_id="", is_error=True,
                              content="No active skill with bundled scripts. Activate a self-contained skill first.")
        entrypoint = (args.get("entrypoint") or "").strip()
        if entrypoint:
            try:
                cmd, cwd, entry_meta = _entrypoint_command(skill, entrypoint, args.get("args"))
            except ValueError as exc:
                available = ", ".join(sorted(_runtime_entrypoints(skill))) or "none"
                return ToolResult(tool_call_id="", is_error=True,
                                  content=f"Invalid entrypoint. Available under {skill.name!r}: {available}. Reason: {exc}")
            env = self._child_env(ctx, skill)
            meta = {"skill": skill.name, **entry_meta}
            if entry_meta.get("background"):
                control = _background_control_request(args.get("args"))
                if control:
                    action, job_id = control
                    status_url = f"/v1/background-jobs/{job_id}" if job_id else "/v1/background-jobs/{job_id}"
                    cancel_url = f"/v1/background-jobs/{job_id}/cancel" if job_id else "/v1/background-jobs/{job_id}/cancel"
                    return ToolResult(
                        tool_call_id="",
                        meta={
                            **meta,
                            "background_job_control": True,
                            "background_job_control_action": action,
                            "job_id": job_id,
                            "status_url": status_url,
                            "cancel_url": cancel_url,
                        },
                        content=(
                            "Background job control is handled by the platform API; no new script process was started.\n"
                            f"- status: GET {status_url}\n"
                            f"- cancel: POST {cancel_url}\n"
                            "- resume/retry: start the background entrypoint again with the original business arguments."
                        ),
                    )
                timeout_s = int(entry_meta.get("timeout_s") or self.timeout_s)
                job = await self.background_jobs.start_command(
                    ctx=ctx,
                    cmd=cmd,
                    cwd=cwd,
                    env=env,
                    label=entrypoint,
                    meta=meta,
                    timeout_s=timeout_s,
                    secret_values=[value for value in self.env_extra.values() if value],
                )
                job_meta = {
                    **meta,
                    "background_job": True,
                    "job_id": job.job_id,
                    "job_status": job.status,
                    "run_id": ctx.run_id,
                    "thread_id": ctx.thread_id,
                    "status_url": f"/v1/background-jobs/{job.job_id}",
                    "cancel_url": f"/v1/background-jobs/{job.job_id}/cancel",
                }
                content = (
                    "后台任务已启动。\n"
                    f"- job_id: {job.job_id}\n"
                    f"- run_id: {ctx.run_id}\n"
                    f"- status: {job.status}\n"
                    f"- 查询: /v1/background-jobs/{job.job_id}\n"
                    f"- 取消: POST /v1/background-jobs/{job.job_id}/cancel"
                )
                return ToolResult(tool_call_id="", meta=job_meta, content=content)
            return await self._run_command(
                ctx=ctx,
                cmd=cmd,
                cwd=cwd,
                env=env,
                label=entrypoint,
                meta=meta,
                timeout_s=entry_meta.get("timeout_s"),
            )

        scripts_dir = _skill_scripts_dir(skill)
        if scripts_dir is None:
            return ToolResult(tool_call_id="", is_error=True,
                              content=f"Skill {skill.name!r} has no scripts/ directory.")
        target = _safe_script_path(scripts_dir, args.get("script", ""))
        if target is None:
            avail = ", ".join(_list_scripts(scripts_dir)) or "none"
            return ToolResult(tool_call_id="", is_error=True,
                              content=f"Invalid or unknown script. Available under {skill.name!r}: {avail}")

        env = self._child_env(ctx, skill)
        cmd = ([sys.executable, str(target)] if target.suffix.lower() == ".py"
               else ["bash", str(target)])
        meta = {
            "skill": skill.name,
            "script": target.name,
        }
        return await self._run_command(ctx=ctx, cmd=cmd, cwd=scripts_dir.parent, env=env, label=target.name, meta=meta)
