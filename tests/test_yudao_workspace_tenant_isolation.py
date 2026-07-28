from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import app.projects.yudao_biz.tools as yudao_tools
from app.edition.build import PRODUCT_EDITION
from app.projects.crm.project import CrmProject
from app.projects.erp.project import ErpProject
from app.projects.mall.project import MallProject
from app.projects.yudao_biz.db import YudaoMysqlDB, YudaoMysqlError
from app.projects.yudao_biz.tools import (
    CrmMarketingAnalyzeTool,
    CrmMarketingArgs,
    ErpResourceAnalyzeTool,
    ErpResourceArgs,
    MallOperationAnalyzeTool,
    MallOperationArgs,
)
from vango_harness.command import Command
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.loop import AgentLoop
from vango_harness.messages import Message, Role, ToolCall, ToolResult
from vango_harness.middleware.base import Middleware, Pipeline
from vango_harness.middleware.workspace_binding import (
    WorkspaceBindingIntegrityMiddleware,
)
from vango_harness.models.base import ChatChunk, ToolCallDelta
from vango_harness.run_events import SINK_STATE_KEY
from vango_harness.tools.base import ToolRegistry


_ROOT = Path(__file__).resolve().parents[1]
_YUDAO_SOURCE_ROOT = _ROOT / "app" / "projects" / "yudao_biz"
_TENANT_TEXT = "918273645"
_TENANT_ID = 918273645
_DATE_FROM = "2026-01-02"
_DATE_TO = "2026-03-04"
_DATE_FROM_PARAM = f"{_DATE_FROM} 00:00:00"
_DATE_TO_PARAM = f"{_DATE_TO} 23:59:59"
_LIMIT = 7
_ENTERPRISE_ONLY = pytest.mark.skipif(
    PRODUCT_EDITION != "enterprise",
    reason="Enterprise TenantContext compatibility is unavailable in Community",
)

_SAFE_ARGUMENT_FIELDS = frozenset({"scenario", "date_from", "date_to", "limit"})
_PROTECTED_SCOPE_FIELDS = (
    "tenant_id",
    "workspace_id",
    "installation_scope_id",
    "project_id",
    "profile_key",
    "agent_instance_id",
    "workspace_binding",
)
_INVALID_NUMERIC_TENANTS = (
    "",
    "default",
    "0",
    "-1",
    "+1",
    "01",
    " 1",
    "1 ",
    "1.0",
    "1e0",
    "１",
    "1 OR 1=1",
    "1;select 1",
    "9223372036854775808",
)


@dataclass(frozen=True)
class _ToolSpec:
    project: str
    tool_type: type
    args_type: type
    scenarios: tuple[str, ...]
    query_ids: tuple[tuple[str, ...], ...]
    scope_message: str
    argument_message: str
    query_message: str
    wrong_project: str

    @property
    def default_scenario(self) -> str:
        return self.scenarios[0]


_TOOL_SPECS = (
    _ToolSpec(
        project="crm",
        tool_type=CrmMarketingAnalyzeTool,
        args_type=CrmMarketingArgs,
        scenarios=("funnel", "customer", "receivable", "followup"),
        query_ids=(
            tuple(f"C{index:02d}" for index in range(1, 11)),
            tuple(f"C{index:02d}" for index in range(11, 15)),
            ("C15", "C16"),
            ("C17", "C18", "C19", "C20"),
        ),
        scope_message="CRM 分析不可用：工作空间绑定校验失败。",
        argument_message="CRM 分析请求参数无效。",
        query_message="CRM 分析暂时不可用，请稍后重试。",
        wrong_project="erp",
    ),
    _ToolSpec(
        project="erp",
        tool_type=ErpResourceAnalyzeTool,
        args_type=ErpResourceArgs,
        scenarios=("sales", "purchase", "inventory", "partner"),
        query_ids=(
            ("E01", "E02"),
            ("E03", "E04"),
            ("E05", "E06", "E07"),
            ("E08", "E09", "E10", "E11"),
        ),
        scope_message="ERP 分析不可用：工作空间绑定校验失败。",
        argument_message="ERP 分析请求参数无效。",
        query_message="ERP 分析暂时不可用，请稍后重试。",
        wrong_project="mall",
    ),
    _ToolSpec(
        project="mall",
        tool_type=MallOperationAnalyzeTool,
        args_type=MallOperationArgs,
        scenarios=("sales", "product", "member", "aftersale", "traffic"),
        query_ids=(
            ("M01", "M02", "M03"),
            ("M04", "M05", "M06", "M07", "M08"),
            ("M09", "M10", "M11"),
            ("M12", "M13"),
            ("M14", "M15", "M16", "M17", "M18", "M19"),
        ),
        scope_message="商城分析不可用：工作空间绑定校验失败。",
        argument_message="商城分析请求参数无效。",
        query_message="商城分析暂时不可用，请稍后重试。",
        wrong_project="crm",
    ),
)


@dataclass(frozen=True)
class _RecordedCall:
    kind: str
    sql: str
    params: tuple[Any, ...]


class _RecordingDB:
    def __init__(self) -> None:
        self.calls: list[_RecordedCall] = []

    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> list[dict[str, Any]]:
        self.calls.append(_RecordedCall("query", sql, tuple(params)))
        return []

    def scalar(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> Any:
        self.calls.append(_RecordedCall("scalar", sql, tuple(params)))
        return 0


class _DenyDB:
    def __init__(self) -> None:
        self.query_count = 0
        self.scalar_count = 0

    @property
    def call_count(self) -> int:
        return self.query_count + self.scalar_count

    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> list[dict[str, Any]]:
        del sql, params
        self.query_count += 1
        raise AssertionError("Yudao DB query ran before the isolation gate")

    def scalar(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> Any:
        del sql, params
        self.scalar_count += 1
        raise AssertionError("Yudao DB scalar ran before the isolation gate")


_QUERY_FAILURE_SENTINEL = (
    "driver-secret host=tenant-db.internal password=never-print "
    "select * from crm_customer tenant=918273645"
)


class _FailingDB:
    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> list[dict[str, Any]]:
        del sql, params
        raise RuntimeError(_QUERY_FAILURE_SENTINEL)

    def scalar(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> Any:
        del sql, params
        raise RuntimeError(_QUERY_FAILURE_SENTINEL)


@dataclass(frozen=True)
class _RecordedRun:
    calls_by_id: dict[str, _RecordedCall]
    call_counts: dict[str, int]
    results: dict[tuple[str, str], ToolResult]


def _trusted_context(
    project: str,
    *,
    tenant_id: str = _TENANT_TEXT,
) -> RunContext:
    """Build runtime trust, then optionally simulate a corrupted numeric locator."""

    binding = _trusted_workspace_run_binding(
        installation_scope_id="ins_yudao_test",
        tenant_id=_TENANT_TEXT,
        workspace_id="wsp_yudao_test",
        project_id=project,
        profile_key=project,
        agent_instance_id=f"agi_{project}_test",
    )
    ctx = RunContext(
        run_id=f"run-{project}",
        thread_id=f"thread-{project}",
        identity=Identity(user_id="yudao-test-user"),
        tenant_id=binding.tenant_id,
        tenant=TenantContext(tenant_id=binding.tenant_id, source="test"),
        project=binding.project_id,
        workspace_binding=binding,
        state={"profile_key": project, "agent_profile": project},
    )
    if tenant_id != _TENANT_TEXT:
        # Test-only corruption simulates a locator restored below normal
        # Pydantic construction. The tool must still normalize the authoritative
        # binding value before any DB access.
        object.__setattr__(binding, "tenant_id", tenant_id)
        object.__setattr__(ctx, "tenant_id", tenant_id)
        ctx.tenant.tenant_id = tenant_id
    return ctx


def _unbound_context(project: str) -> RunContext:
    return RunContext(
        run_id=f"run-unbound-{project}",
        thread_id=f"thread-unbound-{project}",
        identity=Identity(user_id="yudao-test-user"),
        tenant_id=_TENANT_TEXT,
        tenant=TenantContext(tenant_id=_TENANT_TEXT, source="test"),
        project=project,
    )


def test_yudao_tenant_uses_only_validated_binding_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _trusted_context("crm")
    original_require = RunContext.require_workspace_binding

    def mutate_after_require(
        self: RunContext,
        *,
        stage: str = "context",
    ):
        scope = original_require(self, stage=stage)
        object.__setattr__(self, "project", "erp")
        object.__setattr__(self, "profile_key", "erp")
        object.__setattr__(self, "tenant_id", "111")
        self.tenant.tenant_id = "111"
        return scope

    monkeypatch.setattr(
        RunContext,
        "require_workspace_binding",
        mutate_after_require,
    )

    tenant_id = yudao_tools._require_yudao_tenant(
        ctx,
        expected_project="crm",
        expected_profile="crm",
        require_workspace_binding=True,
    )

    assert tenant_id == _TENANT_ID


def _invoke(
    spec: _ToolSpec,
    db: object,
    ctx: RunContext,
    args: dict[str, Any] | None = None,
) -> ToolResult:
    tool = spec.tool_type(db)
    payload = {"scenario": spec.default_scenario} if args is None else args
    return asyncio.run(tool.invoke(payload, ctx))


@pytest.fixture(scope="module")
def recorded_run() -> _RecordedRun:
    calls_by_id: dict[str, _RecordedCall] = {}
    call_counts: dict[str, int] = {}
    results: dict[tuple[str, str], ToolResult] = {}

    async def execute() -> None:
        for spec in _TOOL_SPECS:
            db = _RecordingDB()
            tool = spec.tool_type(db)
            offset = 0
            for scenario, query_ids in zip(spec.scenarios, spec.query_ids):
                result = await tool.invoke(
                    {
                        "scenario": scenario,
                        "date_from": _DATE_FROM,
                        "date_to": _DATE_TO,
                        "limit": _LIMIT,
                    },
                    _trusted_context(spec.project),
                )
                results[(spec.project, scenario)] = result
                scenario_calls = db.calls[offset:]
                assert len(scenario_calls) == len(query_ids), (
                    f"{spec.project}/{scenario} query inventory drifted: "
                    f"expected {len(query_ids)}, got {len(scenario_calls)}"
                )
                calls_by_id.update(zip(query_ids, scenario_calls))
                offset = len(db.calls)
            call_counts[spec.project] = len(db.calls)

    asyncio.run(execute())
    return _RecordedRun(
        calls_by_id=calls_by_id,
        call_counts=call_counts,
        results=results,
    )


def _compact_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().lower()


def _sql_without_space(sql: str) -> str:
    return re.sub(r"\s+", "", sql).lower()


def _placeholder_count(sql: str) -> int:
    return len(re.findall(r"(?<!%)%s", sql))


def _expected_params(call: _RecordedCall) -> tuple[Any, ...]:
    sql = _compact_sql(call.sql)
    expected: list[Any] = [_TENANT_ID]
    if re.search(r"\b[\w.]+\s*>=\s*%s", sql):
        expected.append(_DATE_FROM_PARAM)
    if re.search(r"\b[\w.]+\s*<=\s*%s", sql):
        expected.append(_DATE_TO_PARAM)
    if re.search(r"\blimit\s+%s\b", sql):
        expected.append(_LIMIT)
    return tuple(expected)


def _assert_safe_error(
    result: ToolResult,
    *,
    content: str,
    error_code: str,
    retryable: bool,
    forbidden_values: tuple[str, ...] = (),
) -> None:
    assert result.is_error is True
    assert result.content == content
    assert result.meta == {
        "error_code": error_code,
        "retryable": retryable,
    }
    serialized = json.dumps(result.model_dump(), ensure_ascii=False)
    for value in forbidden_values:
        if value:
            assert value not in serialized


def test_recording_db_runs_exact_13_scenarios_and_50_queries(
    recorded_run: _RecordedRun,
) -> None:
    assert recorded_run.call_counts == {"crm": 20, "erp": 11, "mall": 19}
    assert len(recorded_run.calls_by_id) == 50
    assert set(recorded_run.calls_by_id) == {
        *(f"C{index:02d}" for index in range(1, 21)),
        *(f"E{index:02d}" for index in range(1, 12)),
        *(f"M{index:02d}" for index in range(1, 20)),
    }
    assert len(recorded_run.results) == 13
    assert all(result.is_error is False for result in recorded_run.results.values())


def test_all_50_queries_bind_integer_tenant_first_then_date_and_limit(
    recorded_run: _RecordedRun,
) -> None:
    for query_id, call in recorded_run.calls_by_id.items():
        assert call.params == _expected_params(call), (
            f"{query_id} parameters must be Tenant, from, to, limit"
        )
        assert call.params
        assert type(call.params[0]) is int
        assert call.params[0] == _TENANT_ID
        assert _TENANT_TEXT not in call.sql
        assert _placeholder_count(call.sql) == len(call.params)


def test_all_50_queries_have_one_root_tenant_bind_and_no_sql_literals(
    recorded_run: _RecordedRun,
) -> None:
    root_bind = re.compile(r"\b(?:[a-z]\w*\.)?tenant_id\s*=\s*%s\b", re.I)
    forbidden_numeric = re.compile(r"\b(?:[a-z]\w*\.)?tenant_id\s*=\s*[0-9]+\b", re.I)
    forbidden_interpolation = re.compile(
        r"\b(?:[a-z]\w*\.)?tenant_id\s*=\s*\{",
        re.I,
    )
    for query_id, call in recorded_run.calls_by_id.items():
        sql = _compact_sql(call.sql)
        assert sql.startswith("select "), f"{query_id} is not SELECT"
        assert ";" not in sql, f"{query_id} contains a statement separator"
        assert len(root_bind.findall(sql)) == 1, (
            f"{query_id} must contain exactly one driver-bound root Tenant"
        )
        assert not forbidden_numeric.search(sql), (
            f"{query_id} contains a numeric Tenant literal"
        )
        assert not forbidden_interpolation.search(sql), (
            f"{query_id} contains interpolated Tenant SQL"
        )


_JOIN_CONSTRAINTS = {
    "C10": ("ct", ("c",)),
    "C14": ("cu", ("b", "ct")),
    "C16": ("r", ("c",)),
    "E02": ("o", ("c",)),
    "E04": ("i", ("s",)),
    "E05": ("s", ("p",)),
    "E06": ("s", ("p",)),
    "E07": ("s", ("p",)),
    "M03": ("i", ("o",)),
    "M06": ("s", ("p",)),
    "M14": ("h", ("p",)),
    "M15": ("f", ("p",)),
    "M16": ("c", ("p",)),
}


def test_13_join_queries_constrain_all_27_tenant_owned_aliases(
    recorded_run: _RecordedRun,
) -> None:
    assert len(_JOIN_CONSTRAINTS) == 13
    assert sum(1 + len(joined) for _, joined in _JOIN_CONSTRAINTS.values()) == 27
    assert sum(len(joined) for _, joined in _JOIN_CONSTRAINTS.values()) == 14

    for query_id, (root_alias, joined_aliases) in _JOIN_CONSTRAINTS.items():
        sql = _sql_without_space(recorded_run.calls_by_id[query_id].sql)
        assert f"{root_alias}.tenant_id=%s" in sql
        for joined_alias in joined_aliases:
            assert f"{joined_alias}.tenant_id={root_alias}.tenant_id" in sql, (
                f"{query_id} does not constrain {joined_alias} to {root_alias}"
            )


_JOIN_DATE_ALIASES = {
    "C10": "ct.order_date",
    "C14": "cu.create_time",
    "C16": "r.return_time",
    "E02": "o.out_time",
    "E04": "i.in_time",
    "M03": "o.create_time",
}


def test_six_dated_joins_use_the_fact_root_alias(
    recorded_run: _RecordedRun,
) -> None:
    for query_id, column in _JOIN_DATE_ALIASES.items():
        sql = _compact_sql(recorded_run.calls_by_id[query_id].sql)
        assert f"{column} >= %s" in sql
        assert f"{column} <= %s" in sql
    c14_sql = _compact_sql(recorded_run.calls_by_id["C14"].sql)
    assert not re.search(r"\band\s+create_time\s*(?:>=|<=)", c14_sql)


def test_success_content_and_meta_do_not_expose_tenant(
    recorded_run: _RecordedRun,
) -> None:
    serialized = json.dumps(
        {
            f"{project}/{scenario}": result.model_dump()
            for (project, scenario), result in recorded_run.results.items()
        },
        ensure_ascii=False,
    )
    assert "tenant=1" not in serialized.casefold()
    assert _TENANT_TEXT not in serialized
    assert "tenant_id" not in serialized


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_missing_binding_is_scope_rejected_before_db(spec: _ToolSpec) -> None:
    db = _DenyDB()
    result = _invoke(spec, db, _unbound_context(spec.project))

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=(_TENANT_TEXT, "tenant_id", "select", "AssertionError"),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_tool_rejects_binding_for_another_project_before_db(
    spec: _ToolSpec,
) -> None:
    db = _DenyDB()
    result = _invoke(spec, db, _trusted_context(spec.wrong_project))

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=(spec.wrong_project, _TENANT_TEXT, "tenant_id"),
    )


@pytest.mark.parametrize(
    ("field_name", "forged_value"),
    (
        ("project", "erp"),
        ("profile_key", "erp"),
        ("installation_scope_id", "ins_forged"),
        ("workspace_id", "wsp_forged"),
        ("agent_instance_id", "agi_forged"),
        ("tenant_id", "777"),
    ),
)
def test_formal_projection_mismatch_is_scope_rejected_before_db(
    field_name: str,
    forged_value: str,
) -> None:
    spec = _TOOL_SPECS[0]
    db = _DenyDB()
    ctx = _trusted_context(spec.project)
    object.__setattr__(ctx, field_name, forged_value)
    result = _invoke(spec, db, ctx)

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=(forged_value, _TENANT_TEXT, "tenant_id"),
    )


@pytest.mark.parametrize(
    "state_shadow",
    (
        {"tenant_id": "777"},
        {"workspace_id": "wsp_forged"},
    ),
)
def test_state_scope_shadow_is_rejected_before_db(
    state_shadow: dict[str, str],
) -> None:
    spec = _TOOL_SPECS[0]
    db = _DenyDB()
    ctx = _trusted_context(spec.project)
    ctx.state.update(state_shadow)
    result = _invoke(spec, db, ctx)

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=tuple(state_shadow.values()) + ("tenant_id",),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize("tenant_id", _INVALID_NUMERIC_TENANTS)
def test_invalid_numeric_tenant_is_scope_rejected_before_db(
    spec: _ToolSpec,
    tenant_id: str,
) -> None:
    db = _DenyDB()
    result = _invoke(
        spec,
        db,
        _trusted_context(spec.project, tenant_id=tenant_id),
    )

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=(tenant_id, "tenant_id", "AssertionError"),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize("scope_field", _PROTECTED_SCOPE_FIELDS)
def test_direct_invoke_scope_extra_is_argument_invalid_before_db(
    spec: _ToolSpec,
    scope_field: str,
) -> None:
    db = _DenyDB()
    forged = f"forged-{scope_field}"
    result = _invoke(
        spec,
        db,
        _trusted_context(spec.project),
        {
            "scenario": spec.default_scenario,
            scope_field: forged,
        },
    )

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.argument_message,
        error_code="YUDAO_ARGUMENT_INVALID",
        retryable=False,
        forbidden_values=(forged, scope_field, _TENANT_TEXT, "ValidationError"),
    )


_INVALID_BUSINESS_ARGUMENTS = (
    {"scenario": "not-a-real-scenario"},
    {"date_from": "2026-02-30"},
    {"date_to": ["2026-01-01"]},
    {"limit": {"value": 10}},
)


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize("invalid_args", _INVALID_BUSINESS_ARGUMENTS)
def test_invalid_business_arguments_are_stable_and_db_free(
    spec: _ToolSpec,
    invalid_args: dict[str, Any],
) -> None:
    db = _DenyDB()
    result = _invoke(
        spec,
        db,
        _trusted_context(spec.project),
        invalid_args,
    )

    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.argument_message,
        error_code="YUDAO_ARGUMENT_INVALID",
        retryable=False,
        forbidden_values=(
            json.dumps(invalid_args, ensure_ascii=False),
            _TENANT_TEXT,
            "ValidationError",
            "date must be",
        ),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_query_failure_has_stable_retryable_safe_error(spec: _ToolSpec) -> None:
    result = _invoke(
        spec,
        _FailingDB(),
        _trusted_context(spec.project),
    )

    _assert_safe_error(
        result,
        content=spec.query_message,
        error_code="YUDAO_QUERY_FAILED",
        retryable=True,
        forbidden_values=(
            _QUERY_FAILURE_SENTINEL,
            _TENANT_TEXT,
            "RuntimeError",
            "tenant-db.internal",
            "password",
            "select",
            "crm_customer",
        ),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_tool_schema_is_closed_scope_free_and_has_no_args_model(
    spec: _ToolSpec,
) -> None:
    schema = spec.tool_type.parameters
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == _SAFE_ARGUMENT_FIELDS
    assert not (_SAFE_ARGUMENT_FIELDS & set(_PROTECTED_SCOPE_FIELDS))
    assert not hasattr(spec.tool_type, "args_model")
    assert spec.args_type.model_config.get("extra") == "forbid"


@pytest.mark.parametrize(
    "sql",
    (
        "select 1",
        "\n SELECT name FROM crm_customer WHERE tenant_id=%s",
    ),
)
def test_ensure_select_accepts_single_read_statement(sql: str) -> None:
    YudaoMysqlDB._ensure_select(sql)


@pytest.mark.parametrize(
    "sql",
    (
        "update crm_customer set name='x'",
        "delete from crm_customer",
        "select 1; select 2",
        "select * from crm_customer; drop table crm_customer",
    ),
)
def test_ensure_select_rejects_write_or_multiple_statements(sql: str) -> None:
    with pytest.raises(YudaoMysqlError):
        YudaoMysqlDB._ensure_select(sql)


@pytest.mark.parametrize(
    ("pattern", "description"),
    (
        (r"tenant_id\s*=\s*1\b", "fixed tenant_id=1"),
        (r"tenant_id\s*=\s*[0-9]+\b", "numeric Tenant literal"),
        (r"tenant_id\s*=\s*\{", "interpolated Tenant"),
    ),
)
def test_yudao_source_has_no_fixed_numeric_or_interpolated_tenant(
    pattern: str,
    description: str,
) -> None:
    matches: list[str] = []
    compiled = re.compile(pattern, re.I)
    for path in sorted(_YUDAO_SOURCE_ROOT.glob("*.py")):
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(),
            start=1,
        ):
            if compiled.search(line):
                matches.append(f"{path.name}:{line_number}")
    assert matches == [], f"{description} remains at {matches}"


@dataclass(frozen=True)
class _LoopRun:
    ctx: RunContext
    messages: list[Message]
    events: list[Any]
    sink_rows: list[dict[str, Any]]
    model_requests: list[dict[str, Any]]
    after_model_responses: list[dict[str, Any]]


class _SingleToolCallModel:
    name = "single-yudao-tool-call"

    def __init__(self, tool_name: str, raw_arguments: str) -> None:
        self._tool_name = tool_name
        self._raw_arguments = raw_arguments
        self.turn = 0
        self.requests: list[dict[str, Any]] = []

    async def stream(self, req: Any) -> Any:
        self.requests.append(req.model_dump())
        self.turn += 1
        if self.turn == 1 and req.tools is not None:
            yield ChatChunk(
                tool_call_deltas=[
                    ToolCallDelta(
                        index=0,
                        id="yudao-call-1",
                        name=self._tool_name,
                        arguments=self._raw_arguments,
                    )
                ],
                finish_reason="tool_calls",
            )
            return
        yield ChatChunk(
            delta_content="已根据安全工具结果完成。",
            finish_reason="stop",
        )


class _LoopEventSink:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def append(
        self,
        ctx: RunContext,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        del ctx
        row = {
            "seq": len(self.rows) + 1,
            "event_type": event_type,
            "payload": payload,
        }
        self.rows.append(row)
        return row


class _AfterModelCapture(Middleware):
    def __init__(self) -> None:
        self.responses: list[dict[str, Any]] = []

    async def after_model(self, ctx: RunContext, resp: Any) -> None:
        del ctx
        self.responses.append(resp.model_dump())


def _run_real_loop(
    spec: _ToolSpec,
    tool: Any,
    raw_arguments: str,
    *,
    after_model_middlewares: tuple[Middleware, ...] = (),
) -> _LoopRun:
    registry = ToolRegistry()
    registry.register(tool)
    ctx = _trusted_context(spec.project)
    sink = _LoopEventSink()
    ctx.state[SINK_STATE_KEY] = sink
    ctx.state["allowed_tools"] = [tool.name]
    messages = [Message(role=Role.USER, content="请运行已授权的业务分析。")]
    model = _SingleToolCallModel(tool.name, raw_arguments)
    after_model_capture = _AfterModelCapture()
    loop = AgentLoop(
        model,
        Pipeline(
            [
                WorkspaceBindingIntegrityMiddleware(required=True),
                after_model_capture,
                *after_model_middlewares,
            ]
        ),
        registry=registry,
        max_steps=4,
    )

    async def consume() -> list[Any]:
        return [event async for event in loop.run(ctx, messages)]

    events = asyncio.run(consume())
    return _LoopRun(
        ctx=ctx,
        messages=messages,
        events=events,
        sink_rows=sink.rows,
        model_requests=model.requests,
        after_model_responses=after_model_capture.responses,
    )


def _serialized_loop_artifacts(run: _LoopRun) -> str:
    return json.dumps(
        {
            "events": [event.model_dump() for event in run.events],
            "sink": run.sink_rows,
            "trace": run.ctx.state.get("tool_trace", []),
            "messages": [message.model_dump() for message in run.messages],
            "model_requests": run.model_requests,
            "after_model_responses": run.after_model_responses,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _assert_loop_denied_before_tool_events(run: _LoopRun) -> None:
    event_types = [row["event_type"] for row in run.sink_rows]
    assert "tool_call_requested" not in event_types
    assert "tool_started" not in event_types
    assert all(event.type != "tool_start" for event in run.events)
    traces = run.ctx.state.get("tool_trace", [])
    assert traces
    assert all(trace.get("args") is None for trace in traces)


def _invalid_loop_payload(spec: _ToolSpec, case: str, sentinel: str) -> dict:
    if case == "unknown":
        return {"scenario": spec.default_scenario, "password": sentinel}
    if case == "date":
        return {
            "scenario": spec.default_scenario,
            "date_from": f"2026-02-30-{sentinel}",
        }
    if case == "scenario":
        return {"scenario": sentinel}
    if case == "list":
        return {"scenario": spec.default_scenario, "limit": [sentinel]}
    if case == "dict":
        return {
            "scenario": spec.default_scenario,
            "date_to": {"secret": sentinel},
        }
    raise AssertionError(f"unknown invalid case: {case}")


def _enterprise_context(
    project: str,
    *,
    tenant_id: str = _TENANT_TEXT,
) -> RunContext:
    return RunContext(
        run_id=f"run-enterprise-{project}",
        thread_id=f"thread-enterprise-{project}",
        identity=Identity(user_id="enterprise-yudao-test-user"),
        tenant_id=tenant_id,
        tenant=TenantContext(tenant_id=tenant_id, source="authenticated"),
        project=project,
    )


def _invoke_tool(
    tool: Any,
    spec: _ToolSpec,
    ctx: RunContext,
) -> ToolResult:
    return asyncio.run(tool.invoke({"scenario": spec.default_scenario}, ctx))


def _assert_enterprise_scope_rejected(
    spec: _ToolSpec,
    tool: Any,
    db: _DenyDB,
    ctx: RunContext,
) -> None:
    result = _invoke_tool(tool, spec, ctx)
    assert db.call_count == 0
    _assert_safe_error(
        result,
        content=spec.scope_message,
        error_code="YUDAO_SCOPE_REJECTED",
        retryable=False,
        forbidden_values=(_TENANT_TEXT,),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_real_loop_scope_field_precedes_argument_hook_and_redacts(
    spec: _ToolSpec,
) -> None:
    sentinel = f"scope-secret-{spec.project}-never-record"
    db = _DenyDB()
    tool = spec.tool_type(db)
    run = _run_real_loop(
        spec,
        tool,
        json.dumps(
            {
                "scenario": spec.default_scenario,
                "tenant_id": _TENANT_TEXT,
                "password": sentinel,
            }
        ),
    )
    serialized = _serialized_loop_artifacts(run)

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert "WORKSPACE_BINDING_ARGUMENT_FORBIDDEN" in serialized
    assert "YUDAO_ARGUMENT_INVALID" not in serialized
    assert sentinel not in serialized


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize(
    "case",
    ("unknown", "date", "scenario", "list", "dict"),
)
def test_real_loop_invalid_yudao_arguments_are_preflight_denied_and_redacted(
    spec: _ToolSpec,
    case: str,
) -> None:
    sentinel = f"argument-secret-{spec.project}-{case}-never-record"
    db = _DenyDB()
    tool = spec.tool_type(db)
    raw_arguments = json.dumps(
        _invalid_loop_payload(spec, case, sentinel),
        ensure_ascii=False,
    )
    run = _run_real_loop(spec, tool, raw_arguments)
    serialized = _serialized_loop_artifacts(run)

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert "YUDAO_ARGUMENT_INVALID" in serialized
    assert spec.argument_message in serialized
    assert sentinel not in serialized


def test_real_loop_malformed_json_is_preflight_denied_without_raw_secret() -> None:
    spec = _TOOL_SPECS[0]
    sentinel = "malformed-json-secret-never-record"
    db = _DenyDB()
    tool = spec.tool_type(db)
    raw_arguments = f'{{"scenario":"funnel","password":"{sentinel}'
    run = _run_real_loop(spec, tool, raw_arguments)
    serialized = _serialized_loop_artifacts(run)

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert '"input_error": true' in serialized
    assert sentinel not in serialized


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_real_loop_valid_yudao_call_emits_events_and_binds_tenant_first(
    spec: _ToolSpec,
) -> None:
    db = _RecordingDB()
    tool = spec.tool_type(db)
    payload = {"scenario": spec.default_scenario, "limit": 2}
    run = _run_real_loop(spec, tool, json.dumps(payload))
    event_types = [row["event_type"] for row in run.sink_rows]

    assert "tool_call_requested" in event_types
    assert "tool_started" in event_types
    assert any(event.type == "tool_start" for event in run.events)
    assert any(event.type == "tool_end" for event in run.events)
    assert db.calls
    assert all(call.params[0] == _TENANT_ID for call in db.calls)
    assert run.ctx.state["tool_trace"][0]["args"] == payload


@pytest.mark.parametrize("injected_key", ("password", "tenant_id"))
def test_after_model_argument_injection_is_rejected_before_events(
    injected_key: str,
) -> None:
    spec = _TOOL_SPECS[0]
    sentinel = f"after-model-{injected_key}-secret-never-record"

    class _ArgumentInjector(Middleware):
        async def after_model(self, ctx: RunContext, resp: Any) -> None:
            del ctx
            if not resp.message.tool_calls:
                return
            resp.message.tool_calls[0].arguments[injected_key] = sentinel

    db = _DenyDB()
    run = _run_real_loop(
        spec,
        spec.tool_type(db),
        json.dumps({"scenario": spec.default_scenario}),
        after_model_middlewares=(_ArgumentInjector(),),
    )
    serialized = _serialized_loop_artifacts(run)

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert sentinel not in serialized
    assert '"input_error": true' in serialized


@pytest.mark.parametrize("mutation", ("id", "name", "list"))
def test_after_model_tool_call_shape_mutation_is_rejected_and_keeps_pairing(
    mutation: str,
) -> None:
    spec = _TOOL_SPECS[0]
    sentinel = f"after-model-{mutation}-secret-never-record"

    class _ShapeMutator(Middleware):
        async def after_model(self, ctx: RunContext, resp: Any) -> None:
            del ctx
            if not resp.message.tool_calls:
                return
            if mutation == "id":
                resp.message.tool_calls[0].id = sentinel
            elif mutation == "name":
                resp.message.tool_calls[0].name = sentinel
            else:
                resp.message.tool_calls.append(
                    ToolCall(
                        id=sentinel,
                        name=spec.tool_type.name,
                        arguments={"scenario": spec.default_scenario},
                    )
                )

    db = _DenyDB()
    run = _run_real_loop(
        spec,
        spec.tool_type(db),
        json.dumps({"scenario": spec.default_scenario}),
        after_model_middlewares=(_ShapeMutator(),),
    )
    serialized = _serialized_loop_artifacts(run)
    tool_messages = [message for message in run.messages if message.role == Role.TOOL]

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert sentinel not in serialized
    assert len(tool_messages) == 1
    assert tool_messages[0].tool_call_id == "yudao-call-1"


def test_after_model_mutation_and_goto_end_still_pairs_safe_tool_result() -> None:
    spec = _TOOL_SPECS[0]
    sentinel = "after-model-goto-end-secret-never-record"

    class _MutateAndStop(Middleware):
        async def after_model(
            self,
            ctx: RunContext,
            resp: Any,
        ) -> Command | None:
            del ctx
            if not resp.message.tool_calls:
                return None
            resp.message.tool_calls[0].arguments["password"] = sentinel
            return Command(goto_end=True)

    db = _DenyDB()
    run = _run_real_loop(
        spec,
        spec.tool_type(db),
        json.dumps({"scenario": spec.default_scenario}),
        after_model_middlewares=(_MutateAndStop(),),
    )
    serialized = _serialized_loop_artifacts(run)
    assistant_calls = [
        call
        for message in run.messages
        if message.role == Role.ASSISTANT
        for call in message.tool_calls
    ]
    tool_messages = [message for message in run.messages if message.role == Role.TOOL]

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert sentinel not in serialized
    assert [call.id for call in assistant_calls] == ["yudao-call-1"]
    assert [call.arguments for call in assistant_calls] == [{}]
    assert [message.tool_call_id for message in tool_messages] == ["yudao-call-1"]


def test_after_model_goto_end_cancels_and_pairs_unmodified_tool_call() -> None:
    spec = _TOOL_SPECS[0]

    class _Stop(Middleware):
        async def after_model(
            self,
            ctx: RunContext,
            resp: Any,
        ) -> Command | None:
            del ctx
            if not resp.message.tool_calls:
                return None
            return Command(goto_end=True)

    db = _DenyDB()
    run = _run_real_loop(
        spec,
        spec.tool_type(db),
        json.dumps({"scenario": spec.default_scenario}),
        after_model_middlewares=(_Stop(),),
    )
    assistant_calls = [
        call
        for message in run.messages
        if message.role == Role.ASSISTANT
        for call in message.tool_calls
    ]
    tool_messages = [message for message in run.messages if message.role == Role.TOOL]

    assert db.call_count == 0
    _assert_loop_denied_before_tool_events(run)
    assert [call.id for call in assistant_calls] == ["yudao-call-1"]
    assert [call.arguments for call in assistant_calls] == [{}]
    assert [message.tool_call_id for message in tool_messages] == ["yudao-call-1"]


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_default_tool_mode_is_community_and_read_only(spec: _ToolSpec) -> None:
    tool = spec.tool_type(_DenyDB())

    assert tool.require_workspace_binding is True
    with pytest.raises(AttributeError):
        tool.require_workspace_binding = False


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_explicit_community_mode_rejects_missing_binding(
    spec: _ToolSpec,
) -> None:
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=True)

    _assert_enterprise_scope_rejected(
        spec,
        tool,
        db,
        _enterprise_context(spec.project),
    )


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatibility_mode_is_locked_to_build(
    spec: _ToolSpec,
) -> None:
    if PRODUCT_EDITION == "enterprise":
        tool = spec.tool_type(
            _DenyDB(),
            require_workspace_binding=False,
        )
        assert tool.require_workspace_binding is False
        return

    with pytest.raises(ValueError, match="enterprise build"):
        spec.tool_type(
            _DenyDB(),
            require_workspace_binding=False,
        )


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatible_mode_accepts_formal_numeric_tenant(
    spec: _ToolSpec,
) -> None:
    db = _RecordingDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    result = _invoke_tool(
        tool,
        spec,
        _enterprise_context(spec.project),
    )

    assert tool.require_workspace_binding is False
    assert result.is_error is False
    assert db.calls
    assert all(call.params[0] == _TENANT_ID for call in db.calls)


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatible_mode_rejects_wrong_project(
    spec: _ToolSpec,
) -> None:
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)

    _assert_enterprise_scope_rejected(
        spec,
        tool,
        db,
        _enterprise_context(spec.wrong_project),
    )


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatible_mode_rejects_tenant_projection_mismatch(
    spec: _ToolSpec,
) -> None:
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    ctx = _enterprise_context(spec.project)
    object.__setattr__(ctx, "tenant_id", "777")

    _assert_enterprise_scope_rejected(spec, tool, db, ctx)


@_ENTERPRISE_ONLY
@pytest.mark.parametrize(
    "field",
    (
        "installation_scope_id",
        "workspace_id",
        "profile_key",
        "agent_instance_id",
    ),
)
def test_enterprise_compatible_mode_rejects_binding_projection_residue(
    field: str,
) -> None:
    spec = _TOOL_SPECS[0]
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    ctx = _enterprise_context(spec.project)
    object.__setattr__(ctx, field, f"forged-{field}")

    _assert_enterprise_scope_rejected(spec, tool, db, ctx)


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("tenant_id", _INVALID_NUMERIC_TENANTS)
def test_enterprise_compatible_mode_rejects_invalid_numeric_tenant(
    tenant_id: str,
) -> None:
    spec = _TOOL_SPECS[0]
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)

    _assert_enterprise_scope_rejected(
        spec,
        tool,
        db,
        _enterprise_context(spec.project, tenant_id=tenant_id),
    )


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatible_mode_ignores_state_tenant_shadow(
    spec: _ToolSpec,
) -> None:
    db = _RecordingDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    ctx = _enterprise_context(spec.project)
    ctx.state["tenant_id"] = "777"

    result = _invoke_tool(tool, spec, ctx)

    assert result.is_error is False
    assert db.calls
    assert all(call.params[0] == _TENANT_ID for call in db.calls)
    assert all(call.params[0] != 777 for call in db.calls)


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_enterprise_compatible_mode_still_enforces_present_binding(
    spec: _ToolSpec,
) -> None:
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    ctx = _trusted_context(spec.wrong_project)
    object.__setattr__(ctx, "project", spec.project)

    _assert_enterprise_scope_rejected(spec, tool, db, ctx)


@_ENTERPRISE_ONLY
@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize(
    "mutation",
    (
        "proof_only",
        "proof_and_projections",
        "same_trusted_replacement",
        "different_trusted_replacement",
    ),
)
def test_enterprise_compatible_mode_rejects_binding_downgrade_before_db(
    spec: _ToolSpec,
    mutation: str,
) -> None:
    db = _DenyDB()
    tool = spec.tool_type(db, require_workspace_binding=False)
    ctx = _trusted_context(spec.project)

    if mutation in {"proof_only", "proof_and_projections"}:
        object.__setattr__(ctx, "workspace_binding", None)
        if mutation == "proof_and_projections":
            for field_name in (
                "installation_scope_id",
                "workspace_id",
                "profile_key",
                "agent_instance_id",
            ):
                object.__setattr__(ctx, field_name, "")
    else:
        workspace_id = (
            "wsp_yudao_test"
            if mutation == "same_trusted_replacement"
            else "wsp_yudao_replacement"
        )
        replacement = _trusted_workspace_run_binding(
            installation_scope_id="ins_yudao_test",
            tenant_id=_TENANT_TEXT,
            workspace_id=workspace_id,
            project_id=spec.project,
            profile_key=spec.project,
            agent_instance_id=f"agi_{spec.project}_test",
        )
        object.__setattr__(ctx, "workspace_binding", replacement)
        object.__setattr__(ctx, "workspace_id", workspace_id)

    _assert_enterprise_scope_rejected(spec, tool, db, ctx)


@pytest.mark.parametrize(
    ("project_type", "tool_type"),
    (
        (CrmProject, CrmMarketingAnalyzeTool),
        (ErpProject, ErpResourceAnalyzeTool),
        (MallProject, MallOperationAnalyzeTool),
    ),
    ids=("crm", "erp", "mall"),
)
def test_enterprise_project_factory_builds_compatible_read_only_mode(
    project_type: type,
    tool_type: type,
) -> None:
    tools = project_type({}, _ROOT).build_tools()
    expected_binding_required = PRODUCT_EDITION != "enterprise"

    assert len(tools) == 1
    assert isinstance(tools[0], tool_type)
    assert tools[0].require_workspace_binding is expected_binding_required
    with pytest.raises(AttributeError):
        tools[0].require_workspace_binding = not expected_binding_required


def test_c14_left_join_tenant_equality_is_in_on_before_where(
    recorded_run: _RecordedRun,
) -> None:
    sql = _compact_sql(recorded_run.calls_by_id["C14"].sql)
    where_index = sql.rindex(" where ")
    business_source = sql.index(" from crm_business ")
    business_join = sql.index(") b on ", business_source)
    contract_source = sql.index(" from crm_contract ")
    contract_join = sql.index(") ct on ", contract_source)
    business_tenant = sql.index("b.tenant_id=cu.tenant_id")
    contract_tenant = sql.index("ct.tenant_id=cu.tenant_id")

    assert business_source < business_join < business_tenant < contract_source
    assert contract_join < contract_tenant < where_index


def test_c14_preaggregates_each_one_to_many_relation_before_join(
    recorded_run: _RecordedRun,
) -> None:
    sql = _compact_sql(recorded_run.calls_by_id["C14"].sql)
    top_select = sql.split(" from crm_customer cu", maxsplit=1)[0]

    assert sql.count("group by tenant_id,customer_id") == 2
    assert (
        "select tenant_id,customer_id,count(*) business_count from crm_business"
    ) in sql
    assert (
        "select tenant_id,customer_id,count(*) contract_count, "
        "coalesce(sum(total_price),0) amount from crm_contract"
    ) in sql
    assert "coalesce(b.business_count,0) business_count" in top_select
    assert "coalesce(ct.contract_count,0) contract_count" in top_select
    assert "coalesce(ct.amount,0) amount" in top_select
    assert "sum(" not in top_select
    assert "count(" not in top_select
    assert "sum(distinct" not in sql


def test_c14_where_keeps_root_customers_without_joined_rows(
    recorded_run: _RecordedRun,
) -> None:
    sql = _compact_sql(recorded_run.calls_by_id["C14"].sql)
    where_clause = sql.rsplit(" where ", maxsplit=1)[1].split(
        " order by ",
        maxsplit=1,
    )[0]

    assert "from crm_customer cu left join (" in sql
    assert "from crm_business" in sql
    assert "from crm_contract" in sql
    assert "cu.tenant_id=%s" in where_clause
    assert not re.search(r"\b(?:b|ct)\.", where_clause)


_SUCCESS_META_KEYS = {
    ("crm", "funnel"): {"intent", "scenario", "top_rows"},
    ("crm", "customer"): {"intent", "scenario", "rows"},
    ("crm", "receivable"): {
        "intent",
        "scenario",
        "monthly",
        "customers",
    },
    ("crm", "followup"): {
        "intent",
        "scenario",
        "monthly",
        "by_type",
    },
    ("erp", "sales"): {"intent", "scenario", "monthly", "customers"},
    ("erp", "purchase"): {
        "intent",
        "scenario",
        "monthly",
        "suppliers",
    },
    ("erp", "inventory"): {"intent", "scenario", "stock", "low"},
    ("erp", "partner"): {
        "intent",
        "scenario",
        "suppliers",
        "customers",
    },
    ("mall", "sales"): {"intent", "scenario", "monthly", "status", "top"},
    ("mall", "product"): {
        "intent",
        "scenario",
        "status",
        "top_stock",
        "sku_stock",
    },
    ("mall", "member"): {"intent", "scenario", "monthly", "level"},
    ("mall", "aftersale"): {"intent", "scenario", "status", "products"},
    ("mall", "traffic"): {
        "intent",
        "scenario",
        "browse",
        "favorite",
        "cart",
    },
}


def test_success_meta_top_level_keys_are_frozen(
    recorded_run: _RecordedRun,
) -> None:
    assert set(recorded_run.results) == set(_SUCCESS_META_KEYS)
    for key, expected_keys in _SUCCESS_META_KEYS.items():
        result = recorded_run.results[key]
        assert result.is_error is False
        assert set(result.meta) == expected_keys
