from __future__ import annotations

import pytest

from app.security.script_execution import (
    ScriptExecutionPolicyError,
    resolve_script_execution_enabled,
)


def test_development_keeps_script_tool_enabled_by_default():
    assert resolve_script_execution_enabled({}, environ={}, production_or_public=False) is True


def test_production_disables_script_tool_by_default():
    assert resolve_script_execution_enabled({}, environ={}, production_or_public=True) is False


def test_production_accepts_explicit_false():
    assert (
        resolve_script_execution_enabled(
            {"runtime": {"run_skill_script_enabled": True}},
            environ={"VANGO_RUN_SKILL_SCRIPT_ENABLED": "false"},
            production_or_public=True,
        )
        is False
    )


def test_production_rejects_in_process_script_tool():
    with pytest.raises(ScriptExecutionPolicyError, match="forbids in-process"):
        resolve_script_execution_enabled(
            {},
            environ={"VANGO_RUN_SKILL_SCRIPT_ENABLED": "true"},
            production_or_public=True,
        )


def test_community_disables_script_tool_in_every_non_production_purpose():
    assert (
        resolve_script_execution_enabled(
            {},
            environ={},
            production_or_public=False,
            community_edition=True,
        )
        is False
    )


def test_community_rejects_explicit_script_enable():
    with pytest.raises(ScriptExecutionPolicyError, match="community source edition forbids"):
        resolve_script_execution_enabled(
            {},
            environ={"VANGO_RUN_SKILL_SCRIPT_ENABLED": "true"},
            production_or_public=False,
            community_edition=True,
        )


def test_unimplemented_executor_always_fails_closed():
    with pytest.raises(ScriptExecutionPolicyError, match="not implemented"):
        resolve_script_execution_enabled(
            {},
            environ={"VANGO_SCRIPT_SKILL_EXECUTOR_ENABLED": "true"},
            production_or_public=False,
        )


def test_invalid_boolean_fails_closed():
    with pytest.raises(ScriptExecutionPolicyError, match="invalid"):
        resolve_script_execution_enabled(
            {},
            environ={"VANGO_RUN_SKILL_SCRIPT_ENABLED": "sometimes"},
            production_or_public=False,
        )
