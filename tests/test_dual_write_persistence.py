import json

import pytest

from app.persistence.dual_write import (
    DualWriteDriftLatch,
    DualWriteError,
    DualWriteAuditRepository,
    DualWriteMemoryRepository,
    DualWriteRunEventRepository,
    DualWriteSessionRepository,
)
from app.persistence.factory import PersistenceBundle, persistence_readiness
from app.persistence.memory_repo import MemoryRepository
from app.persistence.run_event_repo import RunEventRepository
from app.persistence.session_repo import SessionRepository
from app.persistence.sqlite_repo import SqliteRepository
from vango_harness.context import Identity, RunContext


def _audit_fields(q: str) -> dict:
    return {
        "ts": "2026-06-30T10:00:00",
        "tenant_id": "tenant-a",
        "run_id": "run",
        "thread_id": "thread",
        "user": "u",
        "channel_user": "",
        "roles": ["viewer"],
        "project": "biao",
        "intent": None,
        "question": q,
        "answer_preview": "ok",
        "tool_trace": [],
    }


def test_dual_write_audit_keeps_hash_and_verify_consistent(tmp_path):
    primary = SqliteRepository(str(tmp_path / "p.db"), hmac_secret="secret")
    secondary = SqliteRepository(str(tmp_path / "s.db"), hmac_secret="secret")
    repo = DualWriteAuditRepository(primary, secondary)

    fields = _audit_fields("q1")
    h = repo.append_audit_chained(fields, json.dumps(fields, ensure_ascii=False, sort_keys=True))

    report = repo.check_consistency()
    assert report["ok"]
    assert report["primary_hash"] == h
    assert secondary.verify_chain()["signature_verified"] == 1


def test_dual_write_session_writes_both_repositories(tmp_path):
    repo = DualWriteSessionRepository(
        SessionRepository(str(tmp_path / "p.db")),
        SessionRepository(str(tmp_path / "s.db")),
    )

    repo.create_conversation("u1", "hello", "biao", "c1", tenant_id="tenant-a")
    repo.add_message("c1", "user", "hi", tenant_id="tenant-a")
    repo.add_message("c1", "assistant", "ok", tenant_id="tenant-a")

    assert repo.check_conversation("c1", tenant_id="tenant-a")["ok"]


def test_dual_write_memory_writes_both_repositories(tmp_path):
    repo = DualWriteMemoryRepository(
        MemoryRepository(str(tmp_path / "p.db")),
        MemoryRepository(str(tmp_path / "s.db")),
    )

    repo.add("u1", "biao", "user", "pref", "content", [1, 0, 0], tenant_id="tenant-a")

    assert repo.count("u1", "biao", tenant_id="tenant-a") == 1
    assert repo.check_user_project("u1", "biao", tenant_id="tenant-a")["ok"]


def test_dual_write_run_events_copies_materialized_event(tmp_path):
    repo = DualWriteRunEventRepository(
        RunEventRepository(str(tmp_path / "p.db")),
        RunEventRepository(str(tmp_path / "s.db")),
    )
    ctx = RunContext(
        run_id="run",
        thread_id="thread",
        tenant_id="tenant-a",
        identity=Identity(user_id="u1"),
        project="biao",
    )

    event = repo.append(ctx, "run_started", {"x": 1})

    assert repo.check_run("tenant-a", "run")["ok"]
    assert repo.primary.list_by_run("tenant-a", "run")[0]["event_id"] == event["event_id"]
    assert repo.secondary.list_by_run("tenant-a", "run")[0]["event_id"] == event["event_id"]


class _FailingMemory:
    def add(self, *_args, **_kwargs):
        raise RuntimeError("postgresql://user:secret@example.invalid/prod")


def test_dual_write_latches_red_on_secondary_failure_and_blocks_future_writes(tmp_path):
    latch = DualWriteDriftLatch()
    repo = DualWriteMemoryRepository(
        MemoryRepository(str(tmp_path / "p.db")),
        _FailingMemory(),
        strict=False,
        drift_latch=latch,
    )

    repo.add("u1", "biao", "user", "pref", "content", [1, 0, 0], tenant_id="tenant-a")
    status = repo.drift_status()

    assert status["ok"] is False
    assert status["state"] == "red"
    assert status["reason"] == "secondary_write_failed"
    assert status["subject"] == "memory"
    with pytest.raises(DualWriteError, match="drift latch is red"):
        repo.add("u1", "biao", "user", "pref2", "content", [1, 0, 0], tenant_id="tenant-a")


def test_readiness_reports_sanitized_dual_write_drift() -> None:
    latch = DualWriteDriftLatch()
    latch.mark_red(reason="secondary_write_failed", subject="memory")
    bundle = PersistenceBundle(
        audit=object(),
        run_events=object(),
        memory=object(),
        sessions=object(),
        approvals=object(),
        backend="sqlite",
        dual_write=True,
        dual_write_status=latch,
    )

    readiness = persistence_readiness(bundle)
    status = readiness["dependencies"]["persistence"]["dual_write_status"]

    assert readiness["ok"] is False
    assert status["enabled"] is True
    assert status["ok"] is False
    assert status["state"] == "red"
    assert status["reason"] == "secondary_write_failed"
    assert "secret" not in repr(readiness)
