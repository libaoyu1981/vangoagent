"""Live MySQL isolation gate for the CRM, ERP, and Mall Yudao tools.

This module only accepts an explicitly acknowledged ``vango_test_*`` database.
It never starts containers, creates databases or users, changes grants, or
touches tables that were not created by its managed fixture.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterator

import pymysql
import pymysql.cursors
import pytest

from app.projects.yudao_biz.db import YudaoMysqlDB
from app.projects.yudao_biz.tools import (
    CrmMarketingAnalyzeTool,
    ErpResourceAnalyzeTool,
    MallOperationAnalyzeTool,
)
from vango_harness.context import (
    Identity,
    RunContext,
    TenantContext,
    _trusted_workspace_run_binding,
)
from vango_harness.messages import ToolResult


_ACK = "I_UNDERSTAND_THIS_IS_AN_ISOLATED_TEST_DATABASE"
_FIXTURE_ID = "vango-yudao-live-v2"
_SCHEMA_VERSION = 2
_TENANT_ONE = 91001
_TENANT_TWO = 92002
_MARKER_ONE = "tenant-one-only"
_MARKER_TWO = "tenant-two-only"
_DATE_FROM = "2026-01-01"
_DATE_TO = "2026-12-31"
_FIXTURE_DATE = "2026-07-15 12:00:00"
_C14_AMOUNT = {
    _TENANT_ONE: Decimal("1222.22"),
    _TENANT_TWO: Decimal("2444.44"),
}
_C14_CUSTOMER = {
    _TENANT_ONE: f"{_MARKER_ONE}-c14-customer",
    _TENANT_TWO: f"{_MARKER_TWO}-c14-customer",
}
_C14_NO_JOIN_CUSTOMER = {
    _TENANT_ONE: f"{_MARKER_ONE}-c14-root-no-join",
    _TENANT_TWO: f"{_MARKER_TWO}-c14-root-no-join",
}
_M03_INCLUDED = {
    _TENANT_ONE: f"{_MARKER_ONE}-m03-same-tenant-included",
    _TENANT_TWO: f"{_MARKER_TWO}-m03-same-tenant-included",
}
_M03_EXCLUDED = {
    _TENANT_ONE: f"{_MARKER_ONE}-m03-cross-order-must-not-appear",
    _TENANT_TWO: f"{_MARKER_TWO}-m03-cross-order-must-not-appear",
}
_M03_EXPECTED = {
    _TENANT_ONE: {"qty": 11, "amount": 111100},
    _TENANT_TWO: {"qty": 22, "amount": 222200},
}

_COMMON_ENV_NAMES = (
    "VANGO_TEST_YUDAO_MYSQL_HOST",
    "VANGO_TEST_YUDAO_MYSQL_PORT",
    "VANGO_TEST_YUDAO_MYSQL_DATABASE",
    "VANGO_TEST_YUDAO_MYSQL_USER",
    "VANGO_TEST_YUDAO_MYSQL_PASSWORD",
    "VANGO_TEST_YUDAO_ISOLATED_ACK",
)
_ADMIN_ENV_NAMES = (
    "VANGO_TEST_YUDAO_MYSQL_ADMIN_USER",
    "VANGO_TEST_YUDAO_MYSQL_ADMIN_PASSWORD",
)
_DRIVER_ENV = {
    "YUDAO_MYSQL_HOST": "host",
    "YUDAO_MYSQL_PORT": "port",
    "YUDAO_MYSQL_DATABASE": "database",
    "YUDAO_MYSQL_USER": "user",
    "YUDAO_MYSQL_PASSWORD": "password",
}


@dataclass(frozen=True)
class _LiveEnvironment:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    fixture_mode: str
    admin_user: str | None = None
    admin_password: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class _ToolSpec:
    project: str
    tool_type: type
    scenarios: tuple[str, ...]
    query_counts: tuple[int, ...]
    scope_message: str
    query_message: str
    wrong_project: str


_TOOL_SPECS = (
    _ToolSpec(
        project="crm",
        tool_type=CrmMarketingAnalyzeTool,
        scenarios=("funnel", "customer", "receivable", "followup"),
        query_counts=(10, 4, 2, 4),
        scope_message="CRM 分析不可用：工作空间绑定校验失败。",
        query_message="CRM 分析暂时不可用，请稍后重试。",
        wrong_project="erp",
    ),
    _ToolSpec(
        project="erp",
        tool_type=ErpResourceAnalyzeTool,
        scenarios=("sales", "purchase", "inventory", "partner"),
        query_counts=(2, 2, 3, 4),
        scope_message="ERP 分析不可用：工作空间绑定校验失败。",
        query_message="ERP 分析暂时不可用，请稍后重试。",
        wrong_project="mall",
    ),
    _ToolSpec(
        project="mall",
        tool_type=MallOperationAnalyzeTool,
        scenarios=("sales", "product", "member", "aftersale", "traffic"),
        query_counts=(3, 5, 3, 2, 6),
        scope_message="商城分析不可用：工作空间绑定校验失败。",
        query_message="商城分析暂时不可用，请稍后重试。",
        wrong_project="crm",
    ),
)

_TABLE_DDL = (
    (
        "vango_test_yudao_fixture_marker",
        """
        create table `vango_test_yudao_fixture_marker` (
            `fixture_id` varchar(80) primary key,
            `schema_version` int not null,
            `tenant_one` bigint not null,
            `tenant_two` bigint not null,
            `marker_one` varchar(80) not null,
            `marker_two` varchar(80) not null
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_clue",
        """
        create table `crm_clue` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `transform_status` bit(1) not null default b'0',
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_customer",
        """
        create table `crm_customer` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `name` varchar(160) not null,
            `level` int null,
            `source` int null,
            `industry_id` int null,
            `deal_status` bit(1) not null default b'0',
            `contact_next_time` datetime null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_business",
        """
        create table `crm_business` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `customer_id` bigint not null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_contract",
        """
        create table `crm_contract` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `customer_id` bigint not null,
            `total_price` decimal(20,2) not null,
            `order_date` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_receivable",
        """
        create table `crm_receivable` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `customer_id` bigint not null,
            `price` decimal(20,2) not null,
            `return_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "crm_follow_up_record",
        """
        create table `crm_follow_up_record` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `type` int null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_customer",
        """
        create table `erp_customer` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `name` varchar(160) not null,
            `contact` varchar(80) null,
            `mobile` varchar(40) null,
            `tax_percent` decimal(8,2) null,
            `status` int not null,
            `sort` int not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_sale_out",
        """
        create table `erp_sale_out` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `customer_id` bigint not null,
            `total_count` decimal(20,2) not null,
            `total_price` decimal(20,2) not null,
            `out_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_supplier",
        """
        create table `erp_supplier` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `name` varchar(160) not null,
            `contact` varchar(80) null,
            `mobile` varchar(40) null,
            `tax_percent` decimal(8,2) null,
            `status` int not null,
            `sort` int not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_purchase_in",
        """
        create table `erp_purchase_in` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `supplier_id` bigint not null,
            `total_count` decimal(20,2) not null,
            `total_price` decimal(20,2) not null,
            `in_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_product",
        """
        create table `erp_product` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `name` varchar(160) not null,
            `purchase_price` decimal(20,2) not null,
            `sale_price` decimal(20,2) not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "erp_stock",
        """
        create table `erp_stock` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `product_id` bigint not null,
            `count` decimal(20,2) not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "trade_order",
        """
        create table `trade_order` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `pay_price` bigint not null,
            `refund_price` bigint not null,
            `status` int not null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "trade_order_item",
        """
        create table `trade_order_item` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `order_id` bigint not null,
            `spu_id` bigint not null,
            `spu_name` varchar(180) not null,
            `count` int not null,
            `pay_price` bigint not null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "product_spu",
        """
        create table `product_spu` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `name` varchar(180) not null,
            `price` bigint not null,
            `stock` int not null,
            `sales_count` int not null,
            `browse_count` int not null,
            `status` int not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "product_sku",
        """
        create table `product_sku` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `spu_id` bigint not null,
            `stock` int not null,
            `price` bigint not null,
            `sales_count` int not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "member_user",
        """
        create table `member_user` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `level_id` bigint null,
            `point` int not null,
            `experience` int not null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "trade_after_sale",
        """
        create table `trade_after_sale` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `spu_id` bigint not null,
            `spu_name` varchar(180) not null,
            `refund_price` bigint not null,
            `status` int not null,
            `create_time` datetime not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "product_browse_history",
        """
        create table `product_browse_history` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `spu_id` bigint not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "product_favorite",
        """
        create table `product_favorite` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `spu_id` bigint not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
    (
        "trade_cart",
        """
        create table `trade_cart` (
            `id` bigint primary key,
            `tenant_id` bigint not null,
            `spu_id` bigint not null,
            `count` int not null,
            `deleted` bit(1) not null default b'0'
        ) engine=InnoDB default charset=utf8mb4
        """,
    ),
)

_INSERT_ROWS = (
    (
        "vango_test_yudao_fixture_marker",
        (
            "fixture_id",
            "schema_version",
            "tenant_one",
            "tenant_two",
            "marker_one",
            "marker_two",
        ),
        (
            (
                _FIXTURE_ID,
                _SCHEMA_VERSION,
                _TENANT_ONE,
                _TENANT_TWO,
                _MARKER_ONE,
                _MARKER_TWO,
            ),
        ),
    ),
    (
        "crm_clue",
        ("id", "tenant_id", "transform_status", "create_time", "deleted"),
        (
            (10101, _TENANT_ONE, 1, _FIXTURE_DATE, 0),
            (10201, _TENANT_TWO, 1, _FIXTURE_DATE, 0),
        ),
    ),
    (
        "crm_customer",
        (
            "id",
            "tenant_id",
            "name",
            "level",
            "source",
            "industry_id",
            "deal_status",
            "contact_next_time",
            "create_time",
            "deleted",
        ),
        (
            (
                1101,
                _TENANT_ONE,
                _C14_CUSTOMER[_TENANT_ONE],
                11,
                101,
                1001,
                1,
                "2099-01-01 00:00:00",
                _FIXTURE_DATE,
                0,
            ),
            (
                1102,
                _TENANT_ONE,
                _C14_NO_JOIN_CUSTOMER[_TENANT_ONE],
                12,
                102,
                1002,
                0,
                "2099-01-02 00:00:00",
                _FIXTURE_DATE,
                0,
            ),
            (
                2101,
                _TENANT_TWO,
                _C14_CUSTOMER[_TENANT_TWO],
                21,
                201,
                2001,
                1,
                "2099-02-01 00:00:00",
                _FIXTURE_DATE,
                0,
            ),
            (
                2102,
                _TENANT_TWO,
                _C14_NO_JOIN_CUSTOMER[_TENANT_TWO],
                22,
                202,
                2002,
                0,
                "2099-02-02 00:00:00",
                _FIXTURE_DATE,
                0,
            ),
        ),
    ),
    (
        "crm_business",
        ("id", "tenant_id", "customer_id", "create_time", "deleted"),
        (
            (1111, _TENANT_ONE, 1101, _FIXTURE_DATE, 0),
            (1113, _TENANT_ONE, 1101, _FIXTURE_DATE, 0),
            (1112, _TENANT_ONE, 2101, _FIXTURE_DATE, 0),
            (2111, _TENANT_TWO, 2101, _FIXTURE_DATE, 0),
            (2113, _TENANT_TWO, 2101, _FIXTURE_DATE, 0),
            (2112, _TENANT_TWO, 1101, _FIXTURE_DATE, 0),
        ),
    ),
    (
        "crm_contract",
        (
            "id",
            "tenant_id",
            "customer_id",
            "total_price",
            "order_date",
            "deleted",
        ),
        (
            (1121, _TENANT_ONE, 1101, "1111.11", _FIXTURE_DATE, 0),
            (1123, _TENANT_ONE, 1101, "111.11", _FIXTURE_DATE, 0),
            (1122, _TENANT_ONE, 2101, "919191.91", _FIXTURE_DATE, 0),
            (2121, _TENANT_TWO, 2101, "2222.22", _FIXTURE_DATE, 0),
            (2123, _TENANT_TWO, 2101, "222.22", _FIXTURE_DATE, 0),
            (2122, _TENANT_TWO, 1101, "929292.92", _FIXTURE_DATE, 0),
        ),
    ),
    (
        "crm_receivable",
        (
            "id",
            "tenant_id",
            "customer_id",
            "price",
            "return_time",
            "deleted",
        ),
        (
            (1131, _TENANT_ONE, 1101, "333.31", _FIXTURE_DATE, 0),
            (1132, _TENANT_ONE, 2101, "91313.13", _FIXTURE_DATE, 0),
            (2131, _TENANT_TWO, 2101, "444.42", _FIXTURE_DATE, 0),
            (2132, _TENANT_TWO, 1101, "92424.24", _FIXTURE_DATE, 0),
        ),
    ),
    (
        "crm_follow_up_record",
        ("id", "tenant_id", "type", "create_time", "deleted"),
        (
            (1141, _TENANT_ONE, 11, _FIXTURE_DATE, 0),
            (2141, _TENANT_TWO, 22, _FIXTURE_DATE, 0),
        ),
    ),
    (
        "erp_customer",
        (
            "id",
            "tenant_id",
            "name",
            "contact",
            "mobile",
            "tax_percent",
            "status",
            "sort",
            "deleted",
        ),
        (
            (
                3101,
                _TENANT_ONE,
                f"{_MARKER_ONE}-erp-customer",
                "one-contact",
                "10000000001",
                "11.00",
                1,
                1,
                0,
            ),
            (
                3201,
                _TENANT_TWO,
                f"{_MARKER_TWO}-erp-customer",
                "two-contact",
                "20000000002",
                "22.00",
                1,
                1,
                0,
            ),
        ),
    ),
    (
        "erp_sale_out",
        (
            "id",
            "tenant_id",
            "customer_id",
            "total_count",
            "total_price",
            "out_time",
            "deleted",
        ),
        (
            (3111, _TENANT_ONE, 3101, "11.00", "3111.11", _FIXTURE_DATE, 0),
            (3112, _TENANT_ONE, 3201, "91.00", "91311.91", _FIXTURE_DATE, 0),
            (3211, _TENANT_TWO, 3201, "22.00", "3222.22", _FIXTURE_DATE, 0),
            (3212, _TENANT_TWO, 3101, "92.00", "92322.92", _FIXTURE_DATE, 0),
        ),
    ),
    (
        "erp_supplier",
        (
            "id",
            "tenant_id",
            "name",
            "contact",
            "mobile",
            "tax_percent",
            "status",
            "sort",
            "deleted",
        ),
        (
            (
                4101,
                _TENANT_ONE,
                f"{_MARKER_ONE}-erp-supplier",
                "one-supplier-contact",
                "10000000003",
                "13.00",
                1,
                1,
                0,
            ),
            (
                4201,
                _TENANT_TWO,
                f"{_MARKER_TWO}-erp-supplier",
                "two-supplier-contact",
                "20000000004",
                "23.00",
                1,
                1,
                0,
            ),
        ),
    ),
    (
        "erp_purchase_in",
        (
            "id",
            "tenant_id",
            "supplier_id",
            "total_count",
            "total_price",
            "in_time",
            "deleted",
        ),
        (
            (4111, _TENANT_ONE, 4101, "13.00", "4111.11", _FIXTURE_DATE, 0),
            (4112, _TENANT_ONE, 4201, "93.00", "91411.91", _FIXTURE_DATE, 0),
            (4211, _TENANT_TWO, 4201, "24.00", "4222.22", _FIXTURE_DATE, 0),
            (4212, _TENANT_TWO, 4101, "94.00", "92422.92", _FIXTURE_DATE, 0),
        ),
    ),
    (
        "erp_product",
        (
            "id",
            "tenant_id",
            "name",
            "purchase_price",
            "sale_price",
            "deleted",
        ),
        (
            (
                5101,
                _TENANT_ONE,
                f"{_MARKER_ONE}-erp-product",
                "51.11",
                "61.11",
                0,
            ),
            (
                5201,
                _TENANT_TWO,
                f"{_MARKER_TWO}-erp-product",
                "52.22",
                "62.22",
                0,
            ),
        ),
    ),
    (
        "erp_stock",
        ("id", "tenant_id", "product_id", "count", "deleted"),
        (
            (5111, _TENANT_ONE, 5101, "11.00", 0),
            (5112, _TENANT_ONE, 5201, "91.00", 0),
            (5211, _TENANT_TWO, 5201, "22.00", 0),
            (5212, _TENANT_TWO, 5101, "92.00", 0),
        ),
    ),
    (
        "trade_order",
        (
            "id",
            "tenant_id",
            "pay_price",
            "refund_price",
            "status",
            "create_time",
            "deleted",
        ),
        (
            (6101, _TENANT_ONE, 610100, 6100, 10, _FIXTURE_DATE, 0),
            (6201, _TENANT_TWO, 620200, 6200, 20, _FIXTURE_DATE, 0),
        ),
    ),
    (
        "trade_order_item",
        (
            "id",
            "tenant_id",
            "order_id",
            "spu_id",
            "spu_name",
            "count",
            "pay_price",
            "create_time",
            "deleted",
        ),
        (
            (
                6111,
                _TENANT_ONE,
                6101,
                7101,
                _M03_INCLUDED[_TENANT_ONE],
                11,
                111100,
                _FIXTURE_DATE,
                0,
            ),
            (
                6112,
                _TENANT_ONE,
                6201,
                7102,
                _M03_EXCLUDED[_TENANT_ONE],
                91,
                911900,
                _FIXTURE_DATE,
                0,
            ),
            (
                6211,
                _TENANT_TWO,
                6201,
                7201,
                _M03_INCLUDED[_TENANT_TWO],
                22,
                222200,
                _FIXTURE_DATE,
                0,
            ),
            (
                6212,
                _TENANT_TWO,
                6101,
                7202,
                _M03_EXCLUDED[_TENANT_TWO],
                92,
                922900,
                _FIXTURE_DATE,
                0,
            ),
        ),
    ),
    (
        "product_spu",
        (
            "id",
            "tenant_id",
            "name",
            "price",
            "stock",
            "sales_count",
            "browse_count",
            "status",
            "deleted",
        ),
        (
            (
                7101,
                _TENANT_ONE,
                f"{_MARKER_ONE}-mall-product",
                71100,
                71,
                17,
                117,
                1,
                0,
            ),
            (
                7201,
                _TENANT_TWO,
                f"{_MARKER_TWO}-mall-product",
                72200,
                72,
                27,
                227,
                1,
                0,
            ),
        ),
    ),
    (
        "product_sku",
        (
            "id",
            "tenant_id",
            "spu_id",
            "stock",
            "price",
            "sales_count",
            "deleted",
        ),
        (
            (7111, _TENANT_ONE, 7101, 11, 71100, 11, 0),
            (7112, _TENANT_ONE, 7201, 91, 719100, 91, 0),
            (7211, _TENANT_TWO, 7201, 22, 72200, 22, 0),
            (7212, _TENANT_TWO, 7101, 92, 729200, 92, 0),
        ),
    ),
    (
        "member_user",
        (
            "id",
            "tenant_id",
            "level_id",
            "point",
            "experience",
            "create_time",
            "deleted",
        ),
        (
            (7131, _TENANT_ONE, 11, 111, 1111, _FIXTURE_DATE, 0),
            (7231, _TENANT_TWO, 22, 222, 2222, _FIXTURE_DATE, 0),
        ),
    ),
    (
        "trade_after_sale",
        (
            "id",
            "tenant_id",
            "spu_id",
            "spu_name",
            "refund_price",
            "status",
            "create_time",
            "deleted",
        ),
        (
            (
                7132,
                _TENANT_ONE,
                7101,
                f"{_MARKER_ONE}-mall-aftersale",
                13100,
                11,
                _FIXTURE_DATE,
                0,
            ),
            (
                7232,
                _TENANT_TWO,
                7201,
                f"{_MARKER_TWO}-mall-aftersale",
                23200,
                22,
                _FIXTURE_DATE,
                0,
            ),
        ),
    ),
    (
        "product_browse_history",
        ("id", "tenant_id", "spu_id", "deleted"),
        (
            (7141, _TENANT_ONE, 7101, 0),
            (7142, _TENANT_ONE, 7201, 0),
            (7241, _TENANT_TWO, 7201, 0),
            (7242, _TENANT_TWO, 7101, 0),
        ),
    ),
    (
        "product_favorite",
        ("id", "tenant_id", "spu_id", "deleted"),
        (
            (7151, _TENANT_ONE, 7101, 0),
            (7152, _TENANT_ONE, 7201, 0),
            (7251, _TENANT_TWO, 7201, 0),
            (7252, _TENANT_TWO, 7101, 0),
        ),
    ),
    (
        "trade_cart",
        ("id", "tenant_id", "spu_id", "count", "deleted"),
        (
            (7161, _TENANT_ONE, 7101, 11, 0),
            (7162, _TENANT_ONE, 7201, 91, 0),
            (7261, _TENANT_TWO, 7201, 22, 0),
            (7262, _TENANT_TWO, 7101, 92, 0),
        ),
    ),
)

_CROSS_TENANT_PROBES = (
    (
        """
        select count(*) n
        from crm_business x join crm_customer p on p.id=x.customer_id
        where x.id in (1112,2112) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from crm_contract x join crm_customer p on p.id=x.customer_id
        where x.id in (1122,2122) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from crm_receivable x join crm_customer p on p.id=x.customer_id
        where x.id in (1132,2132) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from erp_sale_out x join erp_customer p on p.id=x.customer_id
        where x.id in (3112,3212) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from erp_purchase_in x join erp_supplier p on p.id=x.supplier_id
        where x.id in (4112,4212) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from erp_stock x join erp_product p on p.id=x.product_id
        where x.id in (5112,5212) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from trade_order_item x join trade_order p on p.id=x.order_id
        where x.id in (6112,6212) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from product_sku x join product_spu p on p.id=x.spu_id
        where x.id in (7112,7212) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from product_browse_history x join product_spu p on p.id=x.spu_id
        where x.id in (7142,7242) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from product_favorite x join product_spu p on p.id=x.spu_id
        where x.id in (7152,7252) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
    (
        """
        select count(*) n
        from trade_cart x join product_spu p on p.id=x.spu_id
        where x.id in (7162,7262) and x.tenant_id<>p.tenant_id
        """,
        2,
    ),
)

_JOIN_SIGNATURE_COUNTS = {
    "from crm_contract ct join crm_customer c": 1,
    "from crm_customer cu": 1,
    "from crm_receivable r join crm_customer c": 1,
    "from erp_sale_out o join erp_customer c": 1,
    "from erp_purchase_in i join erp_supplier s": 1,
    "from erp_stock s join erp_product p": 3,
    "from trade_order_item i join trade_order o": 1,
    "from product_sku s join product_spu p": 1,
    "from product_browse_history h join product_spu p": 1,
    "from product_favorite f join product_spu p": 1,
    "from trade_cart c join product_spu p": 1,
}


def _live_tests_required() -> bool:
    return os.getenv("VANGO_REQUIRE_LIVE_YUDAO_TESTS") == "1"


def _skip_or_fail(message: str) -> None:
    if _live_tests_required():
        pytest.fail(message)
    pytest.skip(message)


def _read_environment() -> _LiveEnvironment:
    raw = {name: os.getenv(name) for name in _COMMON_ENV_NAMES}
    missing = [name for name, value in raw.items() if not value]
    if missing:
        _skip_or_fail(
            "isolated Yudao MySQL test environment is incomplete; "
            f"missing {', '.join(missing)}"
        )

    fixture_mode = (
        os.getenv("VANGO_TEST_YUDAO_FIXTURE_MODE") or "managed"
    ).strip()
    if fixture_mode not in {"managed", "preprovisioned"}:
        pytest.fail(
            "VANGO_TEST_YUDAO_FIXTURE_MODE must be managed or preprovisioned"
        )
    if raw["VANGO_TEST_YUDAO_ISOLATED_ACK"] != _ACK:
        pytest.fail("isolated Yudao MySQL acknowledgement is not exact")

    database = str(raw["VANGO_TEST_YUDAO_MYSQL_DATABASE"]).strip()
    if re.fullmatch(r"vango_test_[A-Za-z0-9_]+", database) is None:
        pytest.fail(
            "isolated Yudao MySQL database must use a safe vango_test_ prefix"
        )
    host = str(raw["VANGO_TEST_YUDAO_MYSQL_HOST"]).strip()
    user = str(raw["VANGO_TEST_YUDAO_MYSQL_USER"]).strip()
    password = str(raw["VANGO_TEST_YUDAO_MYSQL_PASSWORD"])
    if not host or not user or not password.strip():
        pytest.fail(
            "isolated Yudao MySQL host and SELECT-only credentials "
            "must be non-empty"
        )
    try:
        port = int(str(raw["VANGO_TEST_YUDAO_MYSQL_PORT"]))
    except ValueError:
        pytest.fail("isolated Yudao MySQL port must be an integer")
    if not 1 <= port <= 65535:
        pytest.fail("isolated Yudao MySQL port is outside the valid range")

    admin_user_raw = os.getenv("VANGO_TEST_YUDAO_MYSQL_ADMIN_USER")
    admin_password = os.getenv("VANGO_TEST_YUDAO_MYSQL_ADMIN_PASSWORD")
    admin_user = admin_user_raw.strip() if admin_user_raw else None
    if fixture_mode == "managed":
        missing_admin = [
            name
            for name, value in zip(
                _ADMIN_ENV_NAMES,
                (admin_user, admin_password.strip() if admin_password else None),
            )
            if not value
        ]
        if missing_admin:
            _skip_or_fail(
                "managed Yudao fixture credentials are incomplete; "
                f"missing {', '.join(missing_admin)}"
            )
        if admin_user == user:
            pytest.fail(
                "managed Yudao fixture requires a distinct admin account"
            )

    return _LiveEnvironment(
        host=host,
        port=port,
        database=database,
        user=user,
        password=password,
        fixture_mode=fixture_mode,
        admin_user=admin_user,
        admin_password=admin_password,
    )


def _connect(
    env: _LiveEnvironment,
    *,
    admin: bool = False,
    autocommit: bool = True,
) -> pymysql.connections.Connection:
    user = env.admin_user if admin else env.user
    password = env.admin_password if admin else env.password
    if not user or not password:
        raise RuntimeError("validated database credentials are unavailable")
    return pymysql.connect(
        host=env.host,
        port=env.port,
        user=user,
        password=password,
        database=env.database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=autocommit,
        connect_timeout=5,
        read_timeout=20,
        write_timeout=10,
    )


def _existing_fixture_tables(
    connection: pymysql.connections.Connection,
    env: _LiveEnvironment,
) -> set[str]:
    table_names = tuple(name for name, _ in _TABLE_DDL)
    placeholders = ",".join("%s" for _ in table_names)
    with connection.cursor() as cursor:
        cursor.execute(
            "select table_name as fixture_table_name "
            "from information_schema.tables "
            "where table_schema=%s and table_name in "
            f"({placeholders})",
            (env.database, *table_names),
        )
        return {
            str(row["fixture_table_name"])
            for row in cursor.fetchall()
        }


def _all_database_tables(
    connection: pymysql.connections.Connection,
    env: _LiveEnvironment,
) -> set[str]:
    with connection.cursor() as cursor:
        cursor.execute(
            "select table_name as fixture_table_name "
            "from information_schema.tables where table_schema=%s",
            (env.database,),
        )
        return {
            str(row["fixture_table_name"])
            for row in cursor.fetchall()
        }


def _create_managed_fixture(
    connection: pymysql.connections.Connection,
    env: _LiveEnvironment,
) -> list[str]:
    if _all_database_tables(connection, env):
        pytest.fail(
            "managed Yudao fixture requires an empty dedicated schema; "
            "use a fresh vango_test_ database or preprovisioned mode"
        )

    created: list[str] = []
    try:
        with connection.cursor() as cursor:
            for table_name, ddl in _TABLE_DDL:
                cursor.execute(ddl)
                created.append(table_name)
            for table_name, columns, rows in _INSERT_ROWS:
                quoted_columns = ",".join(f"`{column}`" for column in columns)
                placeholders = ",".join("%s" for _ in columns)
                cursor.executemany(
                    f"insert into `{table_name}` ({quoted_columns}) "
                    f"values ({placeholders})",
                    rows,
                )
    except Exception:
        _drop_managed_fixture(connection, created)
        raise
    return created


def _drop_managed_fixture(
    connection: pymysql.connections.Connection,
    created: list[str],
) -> None:
    with connection.cursor() as cursor:
        for table_name in reversed(created):
            cursor.execute(f"drop table if exists `{table_name}`")


def _validate_fixture_contract(
    connection: pymysql.connections.Connection,
    env: _LiveEnvironment,
) -> None:
    expected_tables = {name for name, _ in _TABLE_DDL}
    if _existing_fixture_tables(connection, env) != expected_tables:
        pytest.fail("Yudao live fixture table contract is incomplete")

    with connection.cursor() as cursor:
        cursor.execute(
            """
            select fixture_id,schema_version,tenant_one,tenant_two,
                   marker_one,marker_two
            from vango_test_yudao_fixture_marker
            where fixture_id=%s
            """,
            (_FIXTURE_ID,),
        )
        marker = cursor.fetchone()
        expected_marker = {
            "fixture_id": _FIXTURE_ID,
            "schema_version": _SCHEMA_VERSION,
            "tenant_one": _TENANT_ONE,
            "tenant_two": _TENANT_TWO,
            "marker_one": _MARKER_ONE,
            "marker_two": _MARKER_TWO,
        }
        if marker != expected_marker:
            pytest.fail("Yudao live fixture marker contract does not match")

        cursor.execute(
            """
            select count(*) n from crm_customer
            where (id=%s and tenant_id=%s and name=%s)
               or (id=%s and tenant_id=%s and name=%s)
               or (id=%s and tenant_id=%s and name=%s)
               or (id=%s and tenant_id=%s and name=%s)
            """,
            (
                1101,
                _TENANT_ONE,
                _C14_CUSTOMER[_TENANT_ONE],
                1102,
                _TENANT_ONE,
                _C14_NO_JOIN_CUSTOMER[_TENANT_ONE],
                2101,
                _TENANT_TWO,
                _C14_CUSTOMER[_TENANT_TWO],
                2102,
                _TENANT_TWO,
                _C14_NO_JOIN_CUSTOMER[_TENANT_TWO],
            ),
        )
        if int(cursor.fetchone()["n"]) != 4:
            pytest.fail("Yudao live fixture Tenant marker rows are incomplete")

        cursor.execute(
            """
            select count(*) n from crm_business
            where (id in (1111,1113) and tenant_id=%s and customer_id=1101)
               or (id in (2111,2113) and tenant_id=%s and customer_id=2101)
            """,
            (_TENANT_ONE, _TENANT_TWO),
        )
        if int(cursor.fetchone()["n"]) != 4:
            pytest.fail("Yudao live fixture C14 business fan-out is incomplete")

        cursor.execute(
            """
            select count(*) n,coalesce(sum(total_price),0) amount
            from crm_contract
            where (id in (1121,1123) and tenant_id=%s and customer_id=1101)
               or (id in (2121,2123) and tenant_id=%s and customer_id=2101)
            """,
            (_TENANT_ONE, _TENANT_TWO),
        )
        contract_probe = cursor.fetchone()
        expected_contract_total = (
            _C14_AMOUNT[_TENANT_ONE] + _C14_AMOUNT[_TENANT_TWO]
        )
        if (
            int(contract_probe["n"]) != 4
            or Decimal(str(contract_probe["amount"]))
            != expected_contract_total
        ):
            pytest.fail("Yudao live fixture C14 contract fan-out is incomplete")

        cursor.execute(
            """
            select count(*) n from information_schema.columns
            where table_schema=%s and table_name='trade_order_item'
              and column_name='create_time'
            """,
            (env.database,),
        )
        if int(cursor.fetchone()["n"]) != 1:
            pytest.fail(
                "Yudao live fixture M03 ambiguity column is incomplete"
            )
        cursor.execute(
            """
            select count(*) n from trade_order_item
            where id in (6111,6112,6211,6212) and create_time is not null
            """
        )
        if int(cursor.fetchone()["n"]) != 4:
            pytest.fail("Yudao live fixture M03 dated rows are incomplete")

        for probe_sql, expected_count in _CROSS_TENANT_PROBES:
            cursor.execute(probe_sql)
            if int(cursor.fetchone()["n"]) != expected_count:
                pytest.fail(
                    "Yudao live fixture cross-Tenant probe contract is incomplete"
                )


@pytest.fixture(scope="module")
def live_environment() -> Iterator[_LiveEnvironment]:
    env = _read_environment()
    patcher = pytest.MonkeyPatch()
    created: list[str] = []
    for key in tuple(os.environ):
        if key.startswith("YUDAO_MYSQL_"):
            patcher.delenv(key, raising=False)
    for driver_name, field_name in _DRIVER_ENV.items():
        patcher.setenv(driver_name, str(getattr(env, field_name)))

    try:
        if env.fixture_mode == "managed":
            try:
                admin_connection = _connect(env, admin=True)
            except pymysql.MySQLError:
                _skip_or_fail("isolated Yudao MySQL admin connection is unavailable")
            try:
                created = _create_managed_fixture(admin_connection, env)
            except pytest.fail.Exception:
                raise
            except Exception:
                pytest.fail(
                    "managed Yudao fixture setup failed in the isolated database"
                )
            finally:
                admin_connection.close()

        try:
            tool_connection = _connect(env)
        except pymysql.MySQLError:
            _skip_or_fail(
                "isolated Yudao MySQL SELECT-only connection is unavailable"
            )
        try:
            _validate_fixture_contract(tool_connection, env)
        finally:
            tool_connection.close()
        yield env
    finally:
        cleanup_error = False
        if env.fixture_mode == "managed" and created:
            try:
                cleanup_connection = _connect(env, admin=True)
                try:
                    _drop_managed_fixture(cleanup_connection, created)
                finally:
                    cleanup_connection.close()
            except Exception:
                cleanup_error = True
        patcher.undo()
        if cleanup_error:
            pytest.fail(
                "managed Yudao fixture cleanup failed; only fixture tables "
                "were targeted"
            )


@dataclass(frozen=True)
class _LiveCall:
    sql: str
    params: tuple[Any, ...]
    rows: tuple[dict[str, Any], ...]


class _ObservedYudaoMysqlDB(YudaoMysqlDB):
    def __init__(self) -> None:
        super().__init__(
            {
                "yudao_biz": {
                    "host": "ambient-config-must-not-win.invalid",
                    "port": 1,
                    "database": "ambient_config_must_not_win",
                    "user": "ambient-config-user",
                    "password": "ambient-config-password",
                }
            }
        )
        self.calls: list[_LiveCall] = []
        self.connect_attempts = 0
        self.closed_connections = 0
        self.active_connections = 0
        self.connection_handles: list[pymysql.connections.Connection] = []

    @contextmanager
    def connection(self) -> Iterator[pymysql.connections.Connection]:
        self.connect_attempts += 1
        opened = False
        try:
            with super().connection() as connection:
                opened = True
                self.connection_handles.append(connection)
                self.active_connections += 1
                try:
                    yield connection
                finally:
                    self.active_connections -= 1
        finally:
            if opened:
                self.closed_connections += 1

    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> list[dict[str, Any]]:
        rows = super().query(sql, params)
        self.calls.append(
            _LiveCall(
                sql=sql,
                params=tuple(params),
                rows=tuple(dict(row) for row in rows),
            )
        )
        return rows


class _FailingLiveYudaoMysqlDB(_ObservedYudaoMysqlDB):
    _SENTINEL = "live_driver_secret_missing_column_never_expose"

    def query(
        self,
        sql: str,
        params: tuple[Any, ...] | list[Any] = (),
    ) -> list[dict[str, Any]]:
        del sql, params
        return super().query(
            f"select `{self._SENTINEL}` from `crm_clue`",
        )


@dataclass(frozen=True)
class _ScenarioRun:
    tenant_id: int
    project: str
    scenario: str
    result: ToolResult
    calls: tuple[_LiveCall, ...]


@dataclass(frozen=True)
class _LiveSuite:
    runs: dict[tuple[int, str, str], _ScenarioRun]
    databases: dict[tuple[int, str], _ObservedYudaoMysqlDB]

    def result(self, tenant_id: int, project: str, scenario: str) -> ToolResult:
        return self.runs[(tenant_id, project, scenario)].result

    def calls_for_tenant(self, tenant_id: int) -> tuple[_LiveCall, ...]:
        calls: list[_LiveCall] = []
        for key, database in self.databases.items():
            if key[0] == tenant_id:
                calls.extend(database.calls)
        return tuple(calls)


def _trusted_context(project: str, tenant_id: int) -> RunContext:
    tenant_text = str(tenant_id)
    binding = _trusted_workspace_run_binding(
        installation_scope_id=f"live-installation-{tenant_id}",
        tenant_id=tenant_text,
        workspace_id=f"live-workspace-{tenant_id}",
        project_id=project,
        profile_key=project,
        agent_instance_id=f"live-agent-{project}-{tenant_id}",
    )
    return RunContext(
        run_id=f"live-run-{project}-{tenant_id}",
        thread_id=f"live-thread-{project}-{tenant_id}",
        identity=Identity(user_id=f"live-user-{tenant_id}"),
        tenant_id=tenant_text,
        tenant=TenantContext(tenant_id=tenant_text, source="test"),
        project=project,
        workspace_binding=binding,
        state={"profile_key": project, "agent_profile": project},
    )


def _unbound_context(project: str, tenant_id: int) -> RunContext:
    tenant_text = str(tenant_id)
    return RunContext(
        run_id=f"live-unbound-run-{project}-{tenant_id}",
        thread_id=f"live-unbound-thread-{project}-{tenant_id}",
        identity=Identity(user_id=f"live-user-{tenant_id}"),
        tenant_id=tenant_text,
        tenant=TenantContext(tenant_id=tenant_text, source="test"),
        project=project,
    )


def _invoke(
    tool: Any,
    scenario: str,
    ctx: RunContext,
) -> ToolResult:
    return asyncio.run(
        tool.invoke(
            {
                "scenario": scenario,
                "date_from": _DATE_FROM,
                "date_to": _DATE_TO,
                "limit": 30,
            },
            ctx,
        )
    )


@pytest.fixture(scope="module")
def live_suite(live_environment: _LiveEnvironment) -> _LiveSuite:
    del live_environment
    runs: dict[tuple[int, str, str], _ScenarioRun] = {}
    databases: dict[tuple[int, str], _ObservedYudaoMysqlDB] = {}

    for tenant_id in (_TENANT_ONE, _TENANT_TWO):
        for spec in _TOOL_SPECS:
            database = _ObservedYudaoMysqlDB()
            databases[(tenant_id, spec.project)] = database
            tool = spec.tool_type(database)
            for scenario, expected_query_count in zip(
                spec.scenarios,
                spec.query_counts,
            ):
                offset = len(database.calls)
                result = _invoke(
                    tool,
                    scenario,
                    _trusted_context(spec.project, tenant_id),
                )
                scenario_calls = tuple(database.calls[offset:])
                assert result.is_error is False
                assert len(scenario_calls) == expected_query_count
                assert all(
                    call.params and call.params[0] == tenant_id
                    for call in scenario_calls
                )
                runs[(tenant_id, spec.project, scenario)] = _ScenarioRun(
                    tenant_id=tenant_id,
                    project=spec.project,
                    scenario=scenario,
                    result=result,
                    calls=scenario_calls,
                )

    return _LiveSuite(runs=runs, databases=databases)


def _serialize(value: Any) -> str:
    return json.dumps(
        value,
        default=str,
        ensure_ascii=False,
        sort_keys=True,
    )


def _compact_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().lower()


def _find_named_row(
    rows: list[dict[str, Any]],
    name: str,
    *,
    field_name: str,
) -> dict[str, Any]:
    matches = [row for row in rows if row.get(field_name) == name]
    assert len(matches) == 1
    return matches[0]


def test_driver_uses_only_validated_select_environment(
    live_environment: _LiveEnvironment,
) -> None:
    database = _ObservedYudaoMysqlDB()

    assert database.host == live_environment.host
    assert database.port == live_environment.port
    assert database.database == live_environment.database
    assert database.user == live_environment.user
    password_matches = hmac.compare_digest(
        database.password,
        live_environment.password,
    )
    assert password_matches is True

    rows = database.query(
        "select current_user() authenticated_user, "
        "database() active_database"
    )
    assert len(rows) == 1
    assert rows[0]["active_database"] == live_environment.database
    assert str(rows[0]["authenticated_user"]).split("@", maxsplit=1)[0] == (
        live_environment.user
    )
    assert database.connect_attempts == 1
    assert database.closed_connections == 1
    assert database.active_connections == 0
    assert len(database.connection_handles) == 1
    assert database.connection_handles[0].open is False


@pytest.mark.parametrize(
    "statement",
    (
        "insert into vango_test_yudao_fixture_marker "
        "(fixture_id,schema_version,tenant_one,tenant_two,marker_one,marker_two) "
        "values ('permission-probe',1,1,2,'one','two')",
        "update vango_test_yudao_fixture_marker "
        "set schema_version=schema_version where fixture_id=%s",
        "delete from vango_test_yudao_fixture_marker where fixture_id=%s",
    ),
    ids=("insert", "update", "delete"),
)
def test_tool_account_dml_is_rejected_by_mysql_permissions(
    live_environment: _LiveEnvironment,
    statement: str,
) -> None:
    connection = _connect(live_environment, autocommit=False)
    params: tuple[Any, ...] = ()
    if "%s" in statement:
        params = (_FIXTURE_ID,)
    try:
        with connection.cursor() as cursor:
            with pytest.raises(pymysql.MySQLError) as exc_info:
                cursor.execute(statement, params)
        assert int(exc_info.value.args[0]) in {1044, 1142, 1143}
    finally:
        connection.rollback()
        connection.close()


def test_all_50_queries_per_tenant_execute_and_connections_close(
    live_suite: _LiveSuite,
) -> None:
    assert len(live_suite.runs) == 26
    assert sum(len(run.calls) for run in live_suite.runs.values()) == 100

    for tenant_id in (_TENANT_ONE, _TENANT_TWO):
        calls = live_suite.calls_for_tenant(tenant_id)
        assert len(calls) == 50
        assert all(call.params[0] == tenant_id for call in calls)

    expected_project_calls = {"crm": 20, "erp": 11, "mall": 19}
    for (_, project), database in live_suite.databases.items():
        assert len(database.calls) == expected_project_calls[project]
        assert database.connect_attempts == expected_project_calls[project]
        assert database.closed_connections == database.connect_attempts
        assert database.active_connections == 0
        assert len(database.connection_handles) == database.connect_attempts
        assert all(
            connection.open is False
            for connection in database.connection_handles
        )


def test_tenant_markers_and_all_13_join_queries_are_isolated(
    live_suite: _LiveSuite,
) -> None:
    for tenant_id, own_marker, opposite_marker in (
        (_TENANT_ONE, _MARKER_ONE, _MARKER_TWO),
        (_TENANT_TWO, _MARKER_TWO, _MARKER_ONE),
    ):
        calls = live_suite.calls_for_tenant(tenant_id)
        normalized = [_compact_sql(call.sql) for call in calls]
        assert sum(_JOIN_SIGNATURE_COUNTS.values()) == 13
        for signature, expected_count in _JOIN_SIGNATURE_COUNTS.items():
            assert sum(signature in sql for sql in normalized) == expected_count

        for spec in _TOOL_SPECS:
            project_runs = [
                live_suite.runs[(tenant_id, spec.project, scenario)]
                for scenario in spec.scenarios
            ]
            result_evidence = _serialize(
                [run.result.model_dump() for run in project_runs]
            )
            recording_evidence = _serialize(
                [call.rows for run in project_runs for call in run.calls]
            )
            assert own_marker in result_evidence
            assert own_marker in recording_evidence
            assert opposite_marker not in result_evidence
            assert opposite_marker not in recording_evidence


def test_c14_date_query_exact_aggregates_and_root_preservation(
    live_suite: _LiveSuite,
) -> None:
    for tenant_id in (_TENANT_ONE, _TENANT_TWO):
        result = live_suite.result(tenant_id, "crm", "customer")
        focus = result.meta["rows"]["focus"]
        customer = _find_named_row(
            focus,
            _C14_CUSTOMER[tenant_id],
            field_name="name",
        )
        assert int(customer["business_count"]) == 2
        assert int(customer["contract_count"]) == 2
        assert Decimal(str(customer["amount"])) == _C14_AMOUNT[tenant_id]

        no_join_customer = _find_named_row(
            focus,
            _C14_NO_JOIN_CUSTOMER[tenant_id],
            field_name="name",
        )
        assert int(no_join_customer["business_count"]) == 0
        assert int(no_join_customer["contract_count"]) == 0
        assert Decimal(str(no_join_customer["amount"])) == Decimal("0")

        calls = live_suite.runs[(tenant_id, "crm", "customer")].calls
        c14_calls = [
            call
            for call in calls
            if "from crm_customer cu" in _compact_sql(call.sql)
        ]
        assert len(c14_calls) == 1
        c14_sql = _compact_sql(c14_calls[0].sql)
        c14_no_space = re.sub(r"\s+", "", c14_sql)
        assert c14_sql.count(" left join ") >= 2
        assert "b.tenant_id=cu.tenant_id" in c14_no_space
        assert "ct.tenant_id=cu.tenant_id" in c14_no_space
        assert "cu.create_time >= %s" in c14_sql
        assert "cu.create_time <= %s" in c14_sql


def test_m03_same_tenant_item_included_and_cross_order_excluded(
    live_suite: _LiveSuite,
) -> None:
    for tenant_id in (_TENANT_ONE, _TENANT_TWO):
        result = live_suite.result(tenant_id, "mall", "sales")
        top = result.meta["top"]
        included = _find_named_row(
            top,
            _M03_INCLUDED[tenant_id],
            field_name="spu_name",
        )
        assert int(included["qty"]) == _M03_EXPECTED[tenant_id]["qty"]
        assert int(included["amount"]) == _M03_EXPECTED[tenant_id]["amount"]
        assert all(
            row["spu_name"] != _M03_EXCLUDED[tenant_id]
            for row in top
        )
        calls = live_suite.runs[(tenant_id, "mall", "sales")].calls
        m03_calls = [
            call
            for call in calls
            if "from trade_order_item i join trade_order o"
            in _compact_sql(call.sql)
        ]
        assert len(m03_calls) == 1
        m03_sql = _compact_sql(m03_calls[0].sql)
        assert "o.create_time >= %s" in m03_sql
        assert "o.create_time <= %s" in m03_sql
        assert re.search(
            r"\band\s+create_time\s*(?:>=|<=)",
            m03_sql,
        ) is None


def test_other_join_rows_keep_exact_same_tenant_numeric_sentinels(
    live_suite: _LiveSuite,
) -> None:
    expected = {
        _TENANT_ONE: {
            "crm_receivable": Decimal("333.31"),
            "erp_sale_qty": Decimal("11.00"),
            "erp_sale_amount": Decimal("3111.11"),
            "erp_purchase_qty": Decimal("13.00"),
            "erp_purchase_amount": Decimal("4111.11"),
            "erp_stock_qty": Decimal("11.00"),
            "erp_purchase_price": Decimal("51.11"),
            "erp_stock_value": Decimal("562.21"),
            "mall_sku_stock": 11,
            "mall_sku_price": 71100,
            "mall_cart_count": 11,
        },
        _TENANT_TWO: {
            "crm_receivable": Decimal("444.42"),
            "erp_sale_qty": Decimal("22.00"),
            "erp_sale_amount": Decimal("3222.22"),
            "erp_purchase_qty": Decimal("24.00"),
            "erp_purchase_amount": Decimal("4222.22"),
            "erp_stock_qty": Decimal("22.00"),
            "erp_purchase_price": Decimal("52.22"),
            "erp_stock_value": Decimal("1148.84"),
            "mall_sku_stock": 22,
            "mall_sku_price": 72200,
            "mall_cart_count": 22,
        },
    }

    for tenant_id, marker in (
        (_TENANT_ONE, _MARKER_ONE),
        (_TENANT_TWO, _MARKER_TWO),
    ):
        values = expected[tenant_id]
        crm_funnel = live_suite.result(tenant_id, "crm", "funnel")
        contract = _find_named_row(
            crm_funnel.meta["top_rows"],
            _C14_CUSTOMER[tenant_id],
            field_name="name",
        )
        assert int(contract["contract_count"]) == 2
        assert Decimal(str(contract["amount"])) == _C14_AMOUNT[tenant_id]

        crm_receivable = live_suite.result(
            tenant_id,
            "crm",
            "receivable",
        )
        receivable = _find_named_row(
            crm_receivable.meta["customers"],
            _C14_CUSTOMER[tenant_id],
            field_name="name",
        )
        assert int(receivable["n"]) == 1
        assert Decimal(str(receivable["amount"])) == values["crm_receivable"]

        erp_sales = live_suite.result(tenant_id, "erp", "sales")
        sale = _find_named_row(
            erp_sales.meta["customers"],
            f"{marker}-erp-customer",
            field_name="name",
        )
        assert int(sale["n"]) == 1
        assert Decimal(str(sale["qty"])) == values["erp_sale_qty"]
        assert Decimal(str(sale["amount"])) == values["erp_sale_amount"]

        erp_purchase = live_suite.result(tenant_id, "erp", "purchase")
        purchase = _find_named_row(
            erp_purchase.meta["suppliers"],
            f"{marker}-erp-supplier",
            field_name="name",
        )
        assert int(purchase["n"]) == 1
        assert Decimal(str(purchase["qty"])) == values["erp_purchase_qty"]
        assert Decimal(str(purchase["amount"])) == values[
            "erp_purchase_amount"
        ]

        erp_inventory = live_suite.result(tenant_id, "erp", "inventory")
        product_name = f"{marker}-erp-product"
        stock = _find_named_row(
            erp_inventory.meta["stock"],
            product_name,
            field_name="name",
        )
        low = _find_named_row(
            erp_inventory.meta["low"],
            product_name,
            field_name="name",
        )
        assert Decimal(str(stock["qty"])) == values["erp_stock_qty"]
        assert Decimal(str(stock["purchase_price"])) == values[
            "erp_purchase_price"
        ]
        assert Decimal(str(stock["stock_value"])) == values[
            "erp_stock_value"
        ]
        assert Decimal(str(low["qty"])) == values["erp_stock_qty"]

        inventory_calls = live_suite.runs[
            (tenant_id, "erp", "inventory")
        ].calls
        total_calls = [
            call
            for call in inventory_calls
            if "select coalesce(sum(s.count * p.purchase_price),0)"
            in _compact_sql(call.sql)
        ]
        assert len(total_calls) == 1
        total_value = next(iter(total_calls[0].rows[0].values()))
        assert Decimal(str(total_value)) == values["erp_stock_value"]

        mall_product = live_suite.result(tenant_id, "mall", "product")
        sku = _find_named_row(
            mall_product.meta["sku_stock"],
            f"{marker}-mall-product",
            field_name="name",
        )
        assert int(sku["stock"]) == values["mall_sku_stock"]
        assert int(sku["min_price"]) == values["mall_sku_price"]
        assert int(sku["max_price"]) == values["mall_sku_price"]

        mall_traffic = live_suite.result(tenant_id, "mall", "traffic")
        product_name = f"{marker}-mall-product"
        browse = _find_named_row(
            mall_traffic.meta["browse"],
            product_name,
            field_name="name",
        )
        favorite = _find_named_row(
            mall_traffic.meta["favorite"],
            product_name,
            field_name="name",
        )
        cart = _find_named_row(
            mall_traffic.meta["cart"],
            product_name,
            field_name="name",
        )
        assert int(browse["browse_count"]) == 1
        assert int(favorite["favorite_count"]) == 1
        assert int(cart["cart_count"]) == values["mall_cart_count"]


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
@pytest.mark.parametrize(
    "violation",
    ("missing_binding", "wrong_parent", "invalid_tenant"),
)
def test_scope_violations_are_rejected_before_live_connection(
    live_environment: _LiveEnvironment,
    spec: _ToolSpec,
    violation: str,
) -> None:
    del live_environment
    database = _ObservedYudaoMysqlDB()
    tool = spec.tool_type(database)
    if violation == "missing_binding":
        ctx = _unbound_context(spec.project, _TENANT_TWO)
    elif violation == "wrong_parent":
        ctx = _trusted_context(spec.wrong_project, _TENANT_TWO)
    else:
        ctx = _trusted_context(spec.project, _TENANT_TWO)
        object.__setattr__(ctx.workspace_binding, "tenant_id", "01")
        object.__setattr__(ctx, "tenant_id", "01")
        ctx.tenant.tenant_id = "01"

    result = _invoke(tool, spec.scenarios[0], ctx)

    assert database.connect_attempts == 0
    assert database.closed_connections == 0
    assert result.is_error is True
    assert result.content == spec.scope_message
    assert result.meta == {
        "error_code": "YUDAO_SCOPE_REJECTED",
        "retryable": False,
    }
    serialized = _serialize(result.model_dump())
    assert str(_TENANT_TWO) not in serialized
    assert "tenant_id" not in serialized


@pytest.mark.parametrize("spec", _TOOL_SPECS, ids=lambda spec: spec.project)
def test_public_query_error_never_exposes_driver_connection_or_sql(
    live_environment: _LiveEnvironment,
    spec: _ToolSpec,
) -> None:
    database = _FailingLiveYudaoMysqlDB()
    tool = spec.tool_type(database)
    result = _invoke(
        tool,
        spec.scenarios[0],
        _trusted_context(spec.project, _TENANT_TWO),
    )

    assert result.is_error is True
    assert result.content == spec.query_message
    assert result.meta == {
        "error_code": "YUDAO_QUERY_FAILED",
        "retryable": True,
    }
    assert database.connect_attempts == 1
    assert database.closed_connections == 1
    assert database.active_connections == 0
    assert len(database.connection_handles) == 1
    assert database.connection_handles[0].open is False
    serialized = _serialize(result.model_dump()).casefold()
    forbidden = (
        _FailingLiveYudaoMysqlDB._SENTINEL,
        live_environment.host,
        live_environment.database,
        live_environment.user,
        "operationalerror",
        "unknown column",
        "password",
        "select",
        "crm_customer",
        "crm_clue",
    )
    assert all(value.casefold() not in serialized for value in forbidden)
    password_leaked = (
        live_environment.password.casefold() in serialized
    )
    assert password_leaked is False
