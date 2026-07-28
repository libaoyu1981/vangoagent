from __future__ import annotations

from pathlib import Path

import pytest

from app.ops.backup import configured_sqlite_paths
from app.persistence.factory import (
    PersistenceBundle,
    build_persistence,
    persistence_readiness,
)
from app.persistence.workspace_sqlite_repo import (
    SQLiteWorkspaceControlRepository,
)


def _cfg(tmp_path: Path, persistence: dict | None = None) -> dict:
    return {
        "security": {
            "audit_db": str(tmp_path / "audit.db"),
            "audit_hmac_secret": "",
        },
        "sessions": {"db": str(tmp_path / "sessions.db")},
        "memory": {"db": str(tmp_path / "memory.db")},
        "persistence": persistence
        or {
            "backend": "sqlite",
            "workspace_control": {
                "backend": "sqlite",
                "sqlite_db": str(tmp_path / "community-control.db"),
            },
        },
    }


def test_factory_builds_one_sqlite_workspace_control_authority(
    tmp_path: Path,
) -> None:
    cfg = _cfg(tmp_path)

    bundle = build_persistence(cfg)

    assert isinstance(
        bundle.workspace_control,
        SQLiteWorkspaceControlRepository,
    )
    assert bundle.workspace_control_backend == "sqlite"
    assert bundle.workspace_control.db_path == str(tmp_path / "community-control.db")
    assert bundle.workspace_control.get_quota() is None

    readiness = persistence_readiness(bundle, cfg)
    workspace = readiness["dependencies"]["persistence"]["workspace_control"]
    assert readiness["ok"] is True
    assert workspace == {
        "initialized": False,
        "state": "uninitialized",
        "schema_ok": True,
        "quota_ok": True,
        "relationships_ok": True,
        "default_workspace_present": False,
        "increase_operations_allowed": True,
        "error_codes": [],
        "observed_workspace_count": 0,
        "observed_enabled_agent_count": 0,
        "observed_agent_instance_count": 0,
        "catalog_complete": False,
        "enabled": True,
        "backend": "sqlite",
    }


@pytest.mark.parametrize(
    "workspace_control",
    [
        "sqlite",
        {"backend": "memory"},
        {"backend": "pg"},
    ],
)
def test_factory_rejects_invalid_or_second_workspace_authority(
    tmp_path: Path,
    workspace_control,
) -> None:
    cfg = _cfg(
        tmp_path,
        {
            "backend": "sqlite",
            "workspace_control": workspace_control,
        },
    )

    with pytest.raises(ValueError, match="workspace_control"):
        build_persistence(cfg)


def test_workspace_control_sqlite_db_is_in_backup_census_once(
    tmp_path: Path,
) -> None:
    control_db = str(tmp_path / "community-control.db")
    cfg = _cfg(tmp_path)

    paths = configured_sqlite_paths(cfg)

    assert paths.count(control_db) == 1


def test_pg_workspace_control_is_not_added_to_sqlite_backup_census(
    tmp_path: Path,
) -> None:
    cfg = _cfg(
        tmp_path,
        {
            "backend": "pg",
            "pg_dsn": "postgresql://example.invalid/test",
            "workspace_control": {
                "backend": "pg",
                "sqlite_db": str(tmp_path / "must-not-be-backed-up.db"),
            },
        },
    )

    assert str(tmp_path / "must-not-be-backed-up.db") not in (
        configured_sqlite_paths(cfg)
    )


def test_dual_write_pg_primary_does_not_invent_sqlite_control_backup(
    tmp_path: Path,
) -> None:
    cfg = _cfg(
        tmp_path,
        {
            "backend": "sqlite",
            "dual_write": {
                "enabled": True,
                "primary": "pg",
            },
        },
    )

    assert "data/community-control.db" not in configured_sqlite_paths(cfg)


def test_persistence_bundle_manual_construction_remains_compatible() -> None:
    bundle = PersistenceBundle(
        audit=object(),
        run_events=object(),
        memory=object(),
        sessions=object(),
        approvals=object(),
        backend="sqlite",
        dual_write=False,
    )

    assert bundle.workspace_control is None
    assert bundle.workspace_control_backend == "disabled"


def test_pg_readiness_does_not_expose_connection_error_details() -> None:
    secret = "postgresql://user:top-secret@example.invalid/prod"

    class ExplodingPool:
        def check(self) -> dict:
            raise RuntimeError(secret)

    bundle = PersistenceBundle(
        audit=object(),
        run_events=object(),
        memory=object(),
        sessions=object(),
        approvals=object(),
        backend="pg",
        dual_write=False,
        pg_pool=ExplodingPool(),  # type: ignore[arg-type]
        pg_required=True,
    )

    readiness = persistence_readiness(bundle)
    pg_status = readiness["dependencies"]["persistence"]["pg"]

    assert readiness["ok"] is False
    assert pg_status == {
        "enabled": True,
        "required": True,
        "ok": False,
        "error": "PG_READINESS_CHECK_FAILED",
    }
    assert "top-secret" not in repr(readiness)


def test_pg_backend_does_not_construct_sqlite_repositories(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.persistence.factory as factory

    def fail_sqlite(*_args, **_kwargs):
        raise AssertionError("PG-only backend must not construct SQLite repositories")

    class FakePool:
        def __init__(self, _dsn: str):
            return None

        def check(self) -> dict:
            return {"ok": True}

    class FakeWorkspaceControl:
        def __init__(self, _pool):
            return None

        def integrity_report(self):
            class Report:
                ok = True

                def to_public_dict(self):
                    return {
                        "state": "ready",
                        "schema_ok": True,
                        "quota_ok": True,
                        "relationships_ok": True,
                        "default_workspace_present": True,
                        "increase_operations_allowed": False,
                        "error_codes": [],
                    }

            return Report()

    fake_repos = {
        "audit": object(),
        "run_events": object(),
        "memory": object(),
        "sessions": object(),
        "approvals": object(),
    }
    monkeypatch.setattr(factory, "_sqlite_repositories", fail_sqlite)
    monkeypatch.setattr(factory, "PgConnectionPool", FakePool)
    monkeypatch.setattr(factory, "_pg_repositories", lambda *_args, **_kwargs: fake_repos)
    monkeypatch.setattr(factory, "PostgresWorkspaceControlRepository", FakeWorkspaceControl)

    bundle = build_persistence(
        _cfg(
            tmp_path,
            {
                "backend": "pg",
                "pg_dsn": "postgresql://example.invalid/test",
                "workspace_control": {"backend": "pg"},
            },
        )
    )

    assert bundle.backend == "pg"
    assert bundle.workspace_control_backend == "pg"
    assert bundle.sessions is fake_repos["sessions"]


def test_core_state_strict_binding_passes_to_repositories(tmp_path: Path) -> None:
    bundle = build_persistence(
        _cfg(
            tmp_path,
            {
                "backend": "sqlite",
                "workspace_control": {
                    "backend": "sqlite",
                    "sqlite_db": str(tmp_path / "community-control.db"),
                },
                "core_state": {"require_workspace_binding": True},
            },
        )
    )

    assert bundle.sessions.require_workspace_binding is True
    assert bundle.memory.require_workspace_binding is True
    assert bundle.run_events.require_workspace_binding is True
    assert bundle.approvals.require_workspace_binding is True
