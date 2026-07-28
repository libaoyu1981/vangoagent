"""Dual-write wrappers for SQLite -> PG migration windows."""
from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


class DualWriteError(RuntimeError):
    pass


@dataclass(frozen=True)
class DriftSnapshot:
    ok: bool
    state: str
    reason: str | None = None
    subject: str | None = None
    generation: int = 0

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "state": self.state,
            "reason": self.reason,
            "subject": self.subject,
            "generation": self.generation,
        }


class DualWriteDriftLatch:
    def __init__(self) -> None:
        self._state = "green"
        self._reason: str | None = None
        self._subject: str | None = None
        self._generation = 0

    def snapshot(self) -> DriftSnapshot:
        return DriftSnapshot(
            ok=self._state == "green",
            state=self._state,
            reason=self._reason,
            subject=self._subject,
            generation=self._generation,
        )

    def mark_red(self, *, reason: str, subject: str) -> DriftSnapshot:
        if self._state != "red":
            self._generation += 1
            self._state = "red"
            self._reason = reason
            self._subject = subject
        return self.snapshot()

    def assert_green(self) -> None:
        snapshot = self.snapshot()
        if not snapshot.ok:
            raise DualWriteError(
                f"dual-write drift latch is red: {snapshot.reason}:{snapshot.subject}"
            )


@dataclass
class ConsistencyReport:
    ok: bool
    subject: str
    primary_count: int | None = None
    secondary_count: int | None = None
    reason: str | None = None

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "subject": self.subject,
            "primary_count": self.primary_count,
            "secondary_count": self.secondary_count,
            "reason": self.reason,
        }


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in sorted(value.items()) if k not in {"created_at", "updated_at"}}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    return value


def _resolve_maybe_async(value: Any) -> Any:
    if not inspect.isawaitable(value):
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)
    raise RuntimeError("cannot synchronously resolve coroutine inside a running event loop")


class _DualWriteBase:
    def __init__(
        self,
        primary: Any,
        secondary: Any,
        *,
        strict: bool = True,
        name: str = "repository",
        drift_latch: DualWriteDriftLatch | None = None,
    ):
        self.primary = primary
        self.secondary = secondary
        self.strict = strict
        self.name = name
        self._drift_latch = drift_latch or DualWriteDriftLatch()

    def drift_status(self) -> dict:
        return self._drift_latch.snapshot().as_dict()

    def _assert_green(self) -> None:
        self._drift_latch.assert_green()

    def _mark_red(self, *, reason: str, subject: str) -> None:
        self._drift_latch.mark_red(reason=reason, subject=subject)

    def _secondary_write(self, subject: str, fn: Callable[[], Any]) -> Any:
        self._assert_green()
        try:
            return fn()
        except Exception as exc:
            self._mark_red(reason="secondary_write_failed", subject=subject)
            if self.strict:
                raise DualWriteError(f"{self.name} secondary write failed: {exc}") from exc
            logger.exception("%s secondary write failed", self.name)
            return None

    def _compare(self, subject: str, primary_value: Any, secondary_value: Any) -> ConsistencyReport:
        p = _normalize(primary_value)
        s = _normalize(secondary_value)
        if p == s:
            count = len(p) if isinstance(p, list) else None
            return ConsistencyReport(ok=True, subject=subject, primary_count=count, secondary_count=count)
        return ConsistencyReport(
            ok=False,
            subject=subject,
            primary_count=len(p) if isinstance(p, list) else None,
            secondary_count=len(s) if isinstance(s, list) else None,
            reason="primary and secondary results differ",
        )


class DualWriteAuditRepository(_DualWriteBase):
    def __init__(
        self,
        primary: Any,
        secondary: Any,
        *,
        strict: bool = True,
        drift_latch: DualWriteDriftLatch | None = None,
    ):
        super().__init__(primary, secondary, strict=strict, name="audit", drift_latch=drift_latch)

    async def append_audit(self, record: dict) -> None:
        self._assert_green()
        await self.primary.append_audit(record)
        await self.secondary.append_audit(record)

    def append_audit_chained(self, fields: dict, body: str) -> str:
        self._assert_green()
        primary_hash = self.primary.append_audit_chained(fields, body)
        secondary_hash = self._secondary_write(
            "audit",
            lambda: self.secondary.append_audit_chained(fields, body),
        )
        if secondary_hash is not None and secondary_hash != primary_hash:
            msg = "audit secondary hash differs from primary"
            self._mark_red(reason="hash_mismatch", subject="audit")
            if self.strict:
                raise DualWriteError(msg)
            logger.error(msg)
        return primary_hash

    async def last_audit_hash(self, thread_id: str | None = None) -> str:
        return await self.primary.last_audit_hash(thread_id)

    def verify_chain(self) -> dict:
        return self.primary.verify_chain()

    def list_authz_shadow_mismatches(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_authz_shadow_mismatches(*args, **kwargs)

    def check_consistency(self) -> dict:
        p = self.primary.verify_chain()
        s = self.secondary.verify_chain()
        p_hash = _resolve_maybe_async(self.primary.last_audit_hash())
        s_hash = _resolve_maybe_async(self.secondary.last_audit_hash())
        ok = p.get("ok") and s.get("ok") and p_hash == s_hash
        return {
            "ok": bool(ok),
            "subject": "audit",
            "primary_hash": p_hash,
            "secondary_hash": s_hash,
            "primary_verify": p,
            "secondary_verify": s,
        }


class DualWriteSessionRepository(_DualWriteBase):
    def __init__(
        self,
        primary: Any,
        secondary: Any,
        *,
        strict: bool = True,
        drift_latch: DualWriteDriftLatch | None = None,
    ):
        super().__init__(primary, secondary, strict=strict, name="session", drift_latch=drift_latch)

    def create_conversation(self, *args, **kwargs) -> str:
        self._assert_green()
        out = self.primary.create_conversation(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.create_conversation(*args, **kwargs))
        return out

    def get_conversation(self, *args, **kwargs) -> dict | None:
        return self.primary.get_conversation(*args, **kwargs)

    def list_conversations(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_conversations(*args, **kwargs)

    def rename_conversation(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.rename_conversation(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.rename_conversation(*args, **kwargs))

    def set_pinned(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.set_pinned(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.set_pinned(*args, **kwargs))

    def delete_conversation(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.delete_conversation(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.delete_conversation(*args, **kwargs))

    def clear_conversation_history(self, *args, **kwargs) -> int:
        self._assert_green()
        out = self.primary.clear_conversation_history(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.clear_conversation_history(*args, **kwargs))
        return out

    def add_message(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.add_message(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.add_message(*args, **kwargs))

    def list_messages(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_messages(*args, **kwargs)

    def search_messages(self, *args, **kwargs) -> list[dict]:
        return self.primary.search_messages(*args, **kwargs)

    def truncate(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.truncate(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.truncate(*args, **kwargs))

    def touch(self, *args, **kwargs) -> None:
        self._assert_green()
        self.primary.touch(*args, **kwargs)
        self._secondary_write("session", lambda: self.secondary.touch(*args, **kwargs))

    def check_conversation(self, conv_id: str, *, tenant_id: str = "default") -> dict:
        p = {
            "conversation": self.primary.get_conversation(conv_id, tenant_id=tenant_id),
            "messages": self.primary.list_messages(conv_id, tenant_id=tenant_id),
        }
        s = {
            "conversation": self.secondary.get_conversation(conv_id, tenant_id=tenant_id),
            "messages": self.secondary.list_messages(conv_id, tenant_id=tenant_id),
        }
        return self._compare(f"session:{tenant_id}:{conv_id}", p, s).as_dict()


class DualWriteMemoryRepository(_DualWriteBase):
    def __init__(
        self,
        primary: Any,
        secondary: Any,
        *,
        strict: bool = True,
        drift_latch: DualWriteDriftLatch | None = None,
    ):
        super().__init__(primary, secondary, strict=strict, name="memory", drift_latch=drift_latch)

    def add(self, *args, **kwargs) -> None:
        self._assert_green()
        out = self.primary.add(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.add(*args, **kwargs))
        return out

    def propose(self, *args, **kwargs) -> int:
        self._assert_green()
        out = self.primary.propose(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.propose(*args, **kwargs))
        return out

    def count(self, *args, **kwargs) -> int:
        return self.primary.count(*args, **kwargs)

    def list_memories(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_memories(*args, **kwargs)

    def review_queue(self, *args, **kwargs) -> list[dict]:
        return self.primary.review_queue(*args, **kwargs)

    def get(self, *args, **kwargs) -> dict | None:
        return self.primary.get(*args, **kwargs)

    def approve(self, *args, **kwargs) -> bool:
        self._assert_green()
        out = self.primary.approve(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.approve(*args, **kwargs))
        return out

    def reject(self, *args, **kwargs) -> bool:
        self._assert_green()
        out = self.primary.reject(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.reject(*args, **kwargs))
        return out

    def delete(self, *args, **kwargs) -> bool:
        self._assert_green()
        out = self.primary.delete(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.delete(*args, **kwargs))
        return out

    def expire_due(self, *args, **kwargs) -> int:
        self._assert_green()
        out = self.primary.expire_due(*args, **kwargs)
        self._secondary_write("memory", lambda: self.secondary.expire_due(*args, **kwargs))
        return out

    def export_user(self, *args, **kwargs) -> dict:
        return self.primary.export_user(*args, **kwargs)

    def search(self, *args, **kwargs) -> list[dict]:
        return self.primary.search(*args, **kwargs)

    def search_text(self, *args, **kwargs) -> list[dict]:
        return self.primary.search_text(*args, **kwargs)

    def check_user_project(self, user_id: str, project: str, *, tenant_id: str = "default") -> dict:
        p = self.primary.list_memories(user_id, project, tenant_id=tenant_id)
        s = self.secondary.list_memories(user_id, project, tenant_id=tenant_id)
        return self._compare(f"memory:{tenant_id}:{user_id}:{project}", p, s).as_dict()


class DualWriteRunEventRepository(_DualWriteBase):
    def __init__(
        self,
        primary: Any,
        secondary: Any,
        *,
        strict: bool = True,
        drift_latch: DualWriteDriftLatch | None = None,
    ):
        super().__init__(primary, secondary, strict=strict, name="run_events", drift_latch=drift_latch)

    def append(self, *args, **kwargs) -> dict:
        self._assert_green()
        event = self.primary.append(*args, **kwargs)
        if hasattr(self.secondary, "insert_event"):
            self._secondary_write("run_events", lambda: self.secondary.insert_event(event))
        else:
            self._secondary_write("run_events", lambda: self.secondary.append(*args, **kwargs))
        return event

    def insert_event(self, event: dict) -> dict:
        self._assert_green()
        if not hasattr(self.primary, "insert_event"):
            raise DualWriteError("run_events primary does not support insert_event")
        out = self.primary.insert_event(event)
        if hasattr(self.secondary, "insert_event"):
            self._secondary_write("run_events", lambda: self.secondary.insert_event(event))
        return out

    def list_by_run(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_by_run(*args, **kwargs)

    def list_by_thread(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_by_thread(*args, **kwargs)

    def list_recent(self, *args, **kwargs) -> list[dict]:
        return self.primary.list_recent(*args, **kwargs)

    def check_run(self, tenant_id: str, run_id: str) -> dict:
        p = self.primary.list_by_run(tenant_id, run_id)
        s = self.secondary.list_by_run(tenant_id, run_id)
        return self._compare(f"run_events:{tenant_id}:{run_id}", p, s).as_dict()
