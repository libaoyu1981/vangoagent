from __future__ import annotations

import re
from datetime import datetime

from vango_harness.context import RunContext
from vango_harness.messages import ToolResult
from vango_harness.tools.base import ToolMetadata

_RELATIVE_TIME_RE = re.compile(
    r"今年|去年|明年|本年|当前|目前|现在|当下|近期|最近|近[一二三四五六七八九十\d]+[天周月年]|"
    r"上月|上个月|本月|这个月|下月|上周|本周|这周|下周|昨天|昨日|今天|今日|明天|明日|"
    r"本季度|上季度|下季度|上半年|下半年|年初|年末|月底|月初|截至|截止|迄今|至今"
)
_WEEKDAY_ZH = "一二三四五六日"


def server_datetime_payload() -> dict[str, str | int]:
    now = datetime.now().astimezone()
    return {
        "date": now.date().isoformat(),
        "datetime": now.isoformat(timespec="seconds"),
        "timezone": now.tzname() or "",
        "utc_offset": now.strftime("%z"),
        "weekday": f"星期{_WEEKDAY_ZH[now.weekday()]}",
        "year": now.year,
        "month": now.month,
        "day": now.day,
    }


def needs_server_datetime(text: str | None) -> bool:
    return bool(text and _RELATIVE_TIME_RE.search(text))


def runtime_datetime_context(payload: dict[str, str | int]) -> str:
    return (
        "服务器当前日期时间："
        f"{payload['datetime']}（{payload['timezone']}，UTC{payload['utc_offset']}，{payload['weekday']}）。"
        "用户提到今年、上月、当前、目前、最近、近一年等相对时间时，必须以这个服务器时间为基准换算日期范围，"
        "不要使用模型训练时间。"
    )


class ServerDatetimeTool:
    name = "server_datetime"
    metadata = ToolMetadata(
        risk_level="low",
        data_domains=("runtime.datetime",),
        side_effect="none",
        requires_approval=False,
        audit_level="standard",
        sandbox_profile="none",
        network_access="none",
    )
    description = (
        "获取应用服务器当前日期时间、时区、星期和年月日。用户问题包含今年、上月、当前、目前、最近、"
        "近一年等相对时间表达时，先调用本工具再换算日期范围。"
    )
    parameters = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }

    async def invoke(self, args: dict, ctx: RunContext) -> ToolResult:
        payload = server_datetime_payload()
        content = (
            f"服务器当前日期时间：{payload['datetime']}；"
            f"时区：{payload['timezone']} UTC{payload['utc_offset']}；"
            f"{payload['weekday']}。"
        )
        return ToolResult(tool_call_id="", content=content, meta={"server_datetime": payload})
