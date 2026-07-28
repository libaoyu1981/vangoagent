from __future__ import annotations

import os
import uuid

import pytest

from app.persistence.approval_repo import approval_resolution_hash_v2
from app.persistence.pg_repo import (
    PgApprovalRepository,
    PgConnectionPool,
    PgRunEventRepository,
)
from app.workspaces.state_scope import (
    RUN_EVENT_HASH_VERSION_V2,
    canonical_run_event_v2,
    hash_run_event_v2,
    _trusted_workspace_state_authority,
)
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.messages import ToolCall


def _test_pg_dsn() -> str:
    dsn = os.getenv("VANGO_TEST_PG_DSN", "").strip()
    if dsn:
        return dsn
    if os.getenv("VANGO_REQUIRE_LIVE_CORE_STATE_PG_TESTS") == "1":
        pytest.fail(
            "VANGO_TEST_PG_DSN is required when "
            "VANGO_REQUIRE_LIVE_CORE_STATE_PG_TESTS=1"
        )
    pytest.skip("VANGO_TEST_PG_DSN is not configured")


@pytest.fixture()
def pg_pool():
    pool = PgConnectionPool(_test_pg_dsn(), minconn=1, maxconn=2)
    pool.ensure_schema()
    try:
        yield pool
    finally:
        pool.close()


def test_live_pg_04c5_schema_has_workspace_columns(pg_pool: PgConnectionPool):
    required = {
        "conversations": {
            "installation_scope_id",
            "workspace_id",
            "profile_key",
            "agent_instance_id",
            "workspace_version",
            "agent_instance_version",
        },
        "messages": {"replication_id", "hash_version", "hash_body"},
        "memory": {"replication_id", "hash_version", "hash_body"},
        "run_events": {"hash_version", "hash_body", "workspace_id"},
        "audit": {"scope_kind", "hash_version", "workspace_id"},
        "approval_requests": {"request_hash_version", "dispatch_state", "workspace_id"},
        "approval_content_refs": {"content_ref_id", "workspace_id"},
        "approval_operations": {"operation_id", "commit_fence", "dispatch_state"},
    }
    with pg_pool.connection() as con:
        con.autocommit = True
        with con.cursor() as cur:
            for table, columns in required.items():
                cur.execute(
                    """
                    select column_name from information_schema.columns
                    where table_schema = current_schema() and table_name = %s
                    """,
                    (table,),
                )
                observed = {row["column_name"] for row in cur.fetchall()}
                assert columns <= observed


def test_live_pg_run_event_insert_accepts_materialized_v2(pg_pool: PgConnectionPool):
    repo = PgRunEventRepository(pg_pool, ensure_schema=False)
    suffix = uuid.uuid4().hex
    fields = {
        "event_id": f"pg-event-{suffix}",
        "installation_scope_id": "install-04c5",
        "tenant_id": f"tenant-{suffix}",
        "workspace_id": f"workspace-{suffix}",
        "run_id": f"run-{suffix}",
        "seq": 1,
        "trace_id": None,
        "request_id": None,
        "thread_id": None,
        "user_id": "user-live",
        "project": "crm",
        "profile_key": "crm",
        "agent_instance_id": f"agent-{suffix}",
        "event_type": "started",
        "payload_json": "{}",
        "created_at": "2026-07-27T00:00:00Z",
        "hash_version": RUN_EVENT_HASH_VERSION_V2,
    }
    event = fields | {
        "workspace_version": 7,
        "agent_instance_version": 11,
        "hash_body": canonical_run_event_v2(fields),
        "hash": hash_run_event_v2(fields),
    }

    try:
        inserted = repo.insert_event(event)
        assert inserted["hash_version"] == RUN_EVENT_HASH_VERSION_V2
        assert inserted["hash_body"] == event["hash_body"]
    finally:
        with pg_pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute("delete from run_events where event_id=%s", (fields["event_id"],))
            con.commit()


def test_live_pg_approval_claim_fence_lifecycle(pg_pool: PgConnectionPool):
    repo = PgApprovalRepository(
        pg_pool,
        ensure_schema=False,
        require_workspace_binding=True,
    )
    suffix = uuid.uuid4().hex
    binding = _trusted_workspace_run_binding(
        installation_scope_id="install-04c5",
        tenant_id=f"tenant-{suffix}",
        workspace_id=f"workspace-{suffix}",
        project_id="crm",
        profile_key="crm",
        agent_instance_id=f"agent-{suffix}",
    )
    authority = _trusted_workspace_state_authority(
        binding=binding,
        workspace_version=1,
        agent_instance_version=1,
        agent_enabled=True,
    )
    ctx = RunContext(
        run_id=f"run-{suffix}",
        request_id=f"req-{suffix}",
        trace_id=f"trace-{suffix}",
        thread_id=f"thread-{suffix}",
        tenant_id=f"tenant-{suffix}",
        tenant=TenantContext(tenant_id=f"tenant-{suffix}", source="authenticated"),
        identity=Identity(user_id="maker-live"),
        project="crm",
        workspace_binding=binding,
        state={"agent_profile": "crm"},
    )
    request = repo.create_or_get(
        ctx,
        ToolCall(id=f"call-{suffix}", name="write_plan", arguments={"text": "x"}),
        idempotency_key=f"idem-{suffix}",
        draft={"preview": "x"},
    )
    resolution_hash = approval_resolution_hash_v2(
        request,
        decision="approve",
        reason="reason",
        ticket="CHG-04C5",
        expected_version="",
        idempotency_key=f"resolve-{suffix}",
    )

    try:
        claimed = repo.begin_commit(
            request["tenant_id"],
            request["approval_id"],
            "checker-live",
            "reason",
            idempotency_key=f"resolve-{suffix}",
            request_hash=resolution_hash,
            expected_version="",
            ticket="CHG-04C5",
            authority=authority,
        )
        assert claimed is not None
        assert claimed["status"] == "committing"
        assert claimed["commit_fence"]
        assert (
            repo.mark_committed(
                request["tenant_id"],
                request["approval_id"],
                {"ok": True},
                authority=authority,
                commit_fence="wrong",
            )
            is None
        )
        committed = repo.mark_committed(
            request["tenant_id"],
            request["approval_id"],
            {"ok": True},
            authority=authority,
            commit_fence=claimed["commit_fence"],
        )
        assert committed is not None
        assert committed["status"] == "committed"
    finally:
        with pg_pool.connection() as con:
            con.autocommit = False
            with con.cursor() as cur:
                cur.execute(
                    "delete from approval_operations where approval_id=%s",
                    (request["approval_id"],),
                )
                cur.execute(
                    "delete from approval_content_refs where approval_id=%s",
                    (request["approval_id"],),
                )
                cur.execute(
                    "delete from approval_requests where approval_id=%s",
                    (request["approval_id"],),
                )
            con.commit()
