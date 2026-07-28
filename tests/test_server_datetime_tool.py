from app.gateway.server_datetime import ServerDatetimeTool
from vango_harness.middleware.sandbox import sandbox_denial_reason
from vango_harness.tools.base import get_tool_metadata, has_explicit_tool_metadata


def test_server_datetime_declares_explicit_safe_tool_metadata() -> None:
    tool = ServerDatetimeTool()

    assert has_explicit_tool_metadata(tool) is True
    metadata = get_tool_metadata(tool)
    assert metadata.risk_level == "low"
    assert metadata.data_domains == ("runtime.datetime",)
    assert metadata.side_effect == "none"
    assert metadata.requires_approval is False
    assert metadata.audit_level == "standard"
    assert metadata.sandbox_profile == "none"
    assert metadata.network_access == "none"
    assert metadata.network_allowlist == ()
    assert sandbox_denial_reason(metadata) == ""
