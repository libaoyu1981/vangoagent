from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.gateway.permission_catalog import AGENT_PERMISSION_CATALOG, AgentPermission


MENU_COLUMNS = (
    "name",
    "permission",
    "type",
    "sort",
    "parent_id",
    "path",
    "icon",
    "component",
    "component_name",
    "status",
    "visible",
    "keep_alive",
    "always_show",
    "creator",
    "create_time",
    "updater",
    "update_time",
    "deleted",
)

GROUP_PATH_BY_PROJECT = {
    "biao": "agent-biao",
    "yanchang": "agent-yanchang",
    "system": "agent-system",
}

def q(value: str | None) -> str:
    if value is None:
        return "NULL"
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def values_sql(values: list[str | int]) -> str:
    rendered = []
    for value in values:
        if isinstance(value, int):
            rendered.append(str(value))
        else:
            rendered.append(value)
    return ", ".join(rendered)


def insert_menu_select(values: list[str | int], where_not_exists: str) -> str:
    cols = ", ".join(f"`{col}`" for col in MENU_COLUMNS)
    return (
        f"INSERT INTO `system_menu` ({cols})\n"
        f"SELECT {values_sql(values)}\n"
        f"WHERE NOT EXISTS ({where_not_exists});"
    )


def group_catalog() -> OrderedDict[str, list[AgentPermission]]:
    groups: OrderedDict[str, list[AgentPermission]] = OrderedDict()
    for item in sorted(AGENT_PERMISSION_CATALOG, key=lambda p: p.sort):
        groups.setdefault(item.group, []).append(item)
    return groups


def render_sql() -> str:
    lines = [
        "-- Generated from app/gateway/permission_catalog.py.",
        "-- Import this once into vangoagent-yudao, then assign these permissions to roles in the yudao UI.",
        "",
        "START TRANSACTION;",
        "",
        insert_menu_select(
            [
                q("Agent 平台"),
                q(""),
                1,
                90,
                0,
                q("agent-capabilities"),
                q("ep:connection"),
                "NULL",
                "NULL",
                0,
                "b'0'",
                "b'1'",
                "b'1'",
                q("vangoagent"),
                "NOW()",
                q("vangoagent"),
                "NOW()",
                "b'0'",
            ],
            "SELECT 1 FROM `system_menu` WHERE `parent_id` = 0 AND `path` = 'agent-capabilities' AND `deleted` = b'0'",
        ),
        "SET @agent_root_id := (SELECT `id` FROM `system_menu` WHERE `parent_id` = 0 AND `path` = 'agent-capabilities' AND `deleted` = b'0' ORDER BY `id` LIMIT 1);",
        "",
    ]

    for group_name, items in group_catalog().items():
        project = items[0].project
        path = GROUP_PATH_BY_PROJECT.get(project, f"agent-{project}")
        var_name = f"@agent_group_{project}_id"
        group_sort = (items[0].sort // 100) * 10 + 10
        lines.extend(
            [
                f"-- {group_name}",
                insert_menu_select(
                    [
                        q(group_name),
                        q(""),
                        2,
                        group_sort,
                        "@agent_root_id",
                        q(path),
                        q("ep:operation"),
                        q(""),
                        "NULL",
                        0,
                        "b'0'",
                        "b'1'",
                        "b'1'",
                        q("vangoagent"),
                        "NOW()",
                        q("vangoagent"),
                        "NOW()",
                        "b'0'",
                    ],
                    f"SELECT 1 FROM `system_menu` WHERE `parent_id` = @agent_root_id AND `path` = {q(path)} AND `deleted` = b'0'",
                ),
                f"SET {var_name} := (SELECT `id` FROM `system_menu` WHERE `parent_id` = @agent_root_id AND `path` = {q(path)} AND `deleted` = b'0' ORDER BY `id` LIMIT 1);",
                "",
            ]
        )

        for item in items:
            lines.extend(
                [
                    insert_menu_select(
                        [
                            q(item.name),
                            q(item.code),
                            3,
                            item.sort,
                            var_name,
                            q(""),
                            q(""),
                            q(""),
                            "NULL",
                            0,
                            "b'0'",
                            "b'1'",
                            "b'1'",
                            q("vangoagent"),
                            "NOW()",
                            q("vangoagent"),
                            "NOW()",
                            "b'0'",
                        ],
                        f"SELECT 1 FROM `system_menu` WHERE `permission` = {q(item.code)} AND `deleted` = b'0'",
                    ),
                    "",
                ]
            )

    lines.extend(
        [
            "COMMIT;",
            "",
            "-- Role binding is intentionally left to the yudao UI.",
            "-- Example query for implementation verification:",
            "-- SELECT id, name, permission FROM system_menu WHERE permission LIKE 'agent:%' AND deleted = b'0' ORDER BY sort;",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    print(render_sql(), end="")
