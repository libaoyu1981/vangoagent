import pytest

from app.persistence.factory import build_persistence, persistence_readiness
from app.persistence.pg_repo import PG_SCHEMA_SQL
from app.persistence.sqlite_repo import SqliteRepository


def _cfg(tmp_path, persistence: dict | None = None):
    return {
        "security": {
            "audit_db": str(tmp_path / "audit.db"),
            "audit_hmac_secret": "",
        },
        "sessions": {"db": str(tmp_path / "sessions.db")},
        "memory": {"db": str(tmp_path / "memory.db")},
        "persistence": persistence or {"backend": "sqlite"},
    }


def test_pg_schema_contains_required_tables_and_constraints():
    sql = PG_SCHEMA_SQL.lower()

    assert "create table if not exists conversations" in sql
    assert "create table if not exists memory" in sql
    assert "create table if not exists run_events" in sql
    assert "create table if not exists audit" in sql
    assert "unique(tenant_id, run_id, seq)" in sql
    assert "signature_version" in sql


def test_factory_default_sqlite_does_not_require_pg(tmp_path):
    bundle = build_persistence(_cfg(tmp_path))

    assert bundle.backend == "sqlite"
    assert bundle.dual_write is False
    assert bundle.pg_pool is None
    assert isinstance(bundle.audit, SqliteRepository)
    assert persistence_readiness(bundle)["ok"] is True


@pytest.mark.parametrize(
    "persistence",
    [
        {"backend": "pg", "pg_dsn": ""},
        {"backend": "sqlite", "pg_dsn": "", "dual_write": {"enabled": True}},
        {"backend": "sqlite", "pg_dsn": "", "readiness": {"require_pg": True}},
    ],
)
def test_factory_requires_pg_dsn_when_pg_is_enabled(tmp_path, persistence):
    with pytest.raises(ValueError, match="pg_dsn"):
        build_persistence(_cfg(tmp_path, persistence))
