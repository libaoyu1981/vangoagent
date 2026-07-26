"""延长物流 yanchang 项目库表 DDL（PG）。

demo 落地：磅单宽表取方案设计的核心列 + extras jsonb 兜非标（完整 58 列设计见方案 md）。
所有业务表带 tenant_id + project（多租户基线：隔离止于 (tenant_id, project)，demo 期 tenant 恒为延长）。
"""
from __future__ import annotations

# 磅单归一化宽表（核心列 + extras 兜底）
WEIGHBILL_DDL = """
create table if not exists weighbill (
  id            bigserial primary key,
  tenant_id     text not null default 'yanchang',
  project       text not null default 'yanchang',
  source_image  text,
  ticket_type   text,                 -- 电子/纸质
  station_name  text,                 -- 站点/出具站台
  source_system text,                 -- 来源系统（神煤交易/千云/象屿象道…）
  ticket_no     text,                 -- 磅单号/计量单号
  vehicle_no    text,                 -- 车号（去环保前缀）
  carrier       text,                 -- 承运商/运输单位
  shipper       text,                 -- 发货单位
  consignee     text,                 -- 收货单位
  material_name text,                 -- 煤种/品名
  gross_weight_t numeric(12,3),       -- 毛重(吨)
  tare_weight_t  numeric(12,3),       -- 皮重(吨)
  net_weight_t   numeric(12,3),       -- 净重(吨)
  mine_net_weight_t numeric(12,3),    -- 矿发净重(吨)
  factory_net_weight_t numeric(12,3), -- 工厂净重/复磅(吨)
  deduction_t   numeric(12,3),        -- 扣吨(吨)
  moisture_pct  numeric(6,3),         -- 含水率(%)
  amount_yuan   numeric(14,2),        -- 金额/单价(元)
  unit          text,                 -- 原始计量单位
  gross_time    timestamp,            -- 过毛时间
  tare_time     timestamp,            -- 过皮时间
  ticket_time   timestamp,            -- 磅单/计量/打印时间
  driver_name   text,
  weigher       text,                 -- 司磅员/过磅员
  ocr_confidence numeric(4,3),
  needs_review  boolean default false,
  extras        jsonb default '{}'::jsonb,  -- 非标字段无损兜底
  created_at    timestamp default now()
);
-- 去重键（单号会重，叠车号+时间）；表级 UNIQUE 不能含函数，故用唯一索引
create unique index if not exists uq_wb_dedup
  on weighbill(tenant_id, ticket_no, vehicle_no, coalesce(gross_time, tare_time));
create index if not exists idx_wb_scope on weighbill(tenant_id, project);
create index if not exists idx_wb_vehicle on weighbill(vehicle_no);
create index if not exists idx_wb_gross_time on weighbill(gross_time);
create index if not exists idx_wb_extras on weighbill using gin(extras);
"""

# 识别草稿暂存表（AI 只产草稿，绝不直接进 weighbill；人审确认后才入库）
WEIGHBILL_DRAFTS_DDL = """
create table if not exists weighbill_drafts (
  id           bigserial primary key,
  tenant_id    text not null default 'yanchang',
  project      text not null default 'yanchang',
  source_image text,
  image_hash   text,                  -- 原图 hash：去重 + 防篡改
  uploader     text,                  -- 上传人 user_id
  recognized   jsonb default '{}'::jsonb,  -- VLM 直出的对齐宽表 JSON（含逐字段值）
  confidences  jsonb default '{}'::jsonb,  -- 逐字段置信度
  rule_issues  jsonb default '[]'::jsonb,  -- 规则校验未过项
  status       text default 'pending',     -- pending/confirmed/rejected
  confirmed_by text,
  confirmed_id bigint,                 -- 确认后写入 weighbill 的 id
  created_at   timestamp default now()
);
create index if not exists idx_wd_scope on weighbill_drafts(tenant_id, project, status);
create index if not exists idx_wd_hash on weighbill_drafts(image_hash);
"""

# 运输计划表（一条上报文本拆多行）
TRANSPORT_PLAN_DDL = """
create table if not exists transport_plan (
  id            bigserial primary key,
  tenant_id     text not null default 'yanchang',
  project       text not null default 'yanchang',
  plan_batch_id text,                 -- 同一次上报共享，便于整条回溯
  plan_type     text,                 -- MONTHLY/DAILY/DAILY_ADJUST
  plan_type_raw text,                 -- 原文标题（明日上站计划…）
  plan_date     date,
  plan_month    char(7),
  coal_type     text,                 -- 煤种(归一)
  coal_type_raw text,
  source_name   text,                 -- 发货源(归一)
  source_raw    text,
  dest_name     text,                 -- 目的站点(归一)
  dest_raw      text,
  quantity_ton  numeric(12,2),
  quantity_raw  text,
  unit          text default '吨',
  line_index    smallint,             -- 原文行序
  raw_line      text,                 -- 该行原句
  raw_text      text,                 -- 整条上报原文
  reporter      text,                 -- 上报人
  report_time   timestamp,
  parse_status  text default 'OK',    -- OK/PARTIAL/FAILED
  parse_confidence numeric(4,3),
  is_latest     boolean default true, -- 每日调整覆盖：旧版置 false
  status        text default 'ACTIVE',-- ACTIVE/SUPERSEDED/CANCELLED
  created_at    timestamp default now()
);
create index if not exists idx_tp_scope on transport_plan(tenant_id, project);
create index if not exists idx_tp_date on transport_plan(plan_date);
create index if not exists idx_tp_latest on transport_plan(is_latest, status);
"""

ALL_DDL = [WEIGHBILL_DDL, WEIGHBILL_DRAFTS_DDL, TRANSPORT_PLAN_DDL]
