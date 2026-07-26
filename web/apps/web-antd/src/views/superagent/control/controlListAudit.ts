import type { ControlView } from './controlLabels';

export const CONTROL_APPROVALS_LIMIT = 100;
export const CONTROL_AUTOMATION_JOBS_LIMIT = 100;
export const CONTROL_AUTOMATION_RUNS_LIMIT = 20;
export const CONTROL_AUTOMATION_WEBHOOKS_LIMIT = 100;
export const CONTROL_CONVERSATION_EVENTS_LIMIT = 500;
export const CONTROL_CONVERSATION_EVIDENCE_LIMIT = 1000;
export const CONTROL_IM_STATUS_LIMIT = 50;
export const CONTROL_RUNS_LIMIT = 100;
export const CONTROL_VISIBLE_TRACE_LIMIT = 150;

export type ControlListStrategy =
  | 'client-small'
  | 'latest-window'
  | 'server-pagination-required';

export type ControlPaginationSupport =
  | 'filter-only'
  | 'implicit-window'
  | 'limit-only'
  | 'none';

export interface ControlListAudit {
  endpoint: string;
  id: string;
  label: string;
  limit?: number;
  note: string;
  pagination: ControlPaginationSupport;
  strategy: ControlListStrategy;
  view: ControlView;
}

export const CONTROL_LIST_AUDITS: ControlListAudit[] = [
  {
    endpoint: '/v1/agent/profiles',
    id: 'profiles',
    label: 'Agent 配置',
    note: '按项目和 Agent 配置过滤后通常是小集合，可客户端筛选。',
    pagination: 'none',
    strategy: 'client-small',
    view: 'profiles',
  },
  {
    endpoint: '/v1/agent/tool-catalog',
    id: 'tools',
    label: '工具目录',
    note: '当前是治理后的工具目录快照，PR4 表格化可客户端筛选。',
    pagination: 'none',
    strategy: 'client-small',
    view: 'tools',
  },
  {
    endpoint: '/v1/mcp/servers',
    id: 'mcpServers',
    label: 'MCP 服务',
    note: 'MCP server 数量受配置治理，客户端筛选可接受。',
    pagination: 'none',
    strategy: 'client-small',
    view: 'mcp',
  },
  {
    endpoint: '/v1/admin/approvals',
    id: 'approvals',
    label: '审批队列',
    limit: CONTROL_APPROVALS_LIMIT,
    note: '后端仅支持 status/user/project/limit，不支持 page/offset/cursor/total。',
    pagination: 'limit-only',
    strategy: 'latest-window',
    view: 'approvals',
  },
  {
    endpoint: '/v1/admin/runs',
    id: 'runs',
    label: '运行记录',
    limit: CONTROL_RUNS_LIMIT,
    note: '后端仅支持条件过滤和 limit，不能把结果包装成完整分页。',
    pagination: 'limit-only',
    strategy: 'latest-window',
    view: 'runs',
  },
  {
    endpoint: '/v1/runs/{run_id}/events',
    id: 'runEvents',
    label: 'RunTrace 事件',
    limit: CONTROL_VISIBLE_TRACE_LIMIT,
    note: '单次运行事件接口暂未暴露分页参数；界面只展示最近一段时间线。',
    pagination: 'none',
    strategy: 'latest-window',
    view: 'runs',
  },
  {
    endpoint: '/v1/conversations/{cid}/events',
    id: 'conversationEvents',
    label: '会话事件',
    limit: CONTROL_CONVERSATION_EVENTS_LIMIT,
    note: '只支持 limit，适合排障窗口，不代表完整审计分页。',
    pagination: 'limit-only',
    strategy: 'latest-window',
    view: 'runs',
  },
  {
    endpoint: '/v1/conversations/{cid}/evidence',
    id: 'conversationEvidence',
    label: '证据包',
    limit: CONTROL_CONVERSATION_EVIDENCE_LIMIT,
    note: '只支持 limit/run_id；完整证据检索需要后端分页能力。',
    pagination: 'limit-only',
    strategy: 'latest-window',
    view: 'runs',
  },
  {
    endpoint: '/v1/admin/automation/status',
    id: 'automationRuns',
    label: '自动化运行',
    limit: CONTROL_AUTOMATION_RUNS_LIMIT,
    note: '状态接口内嵌最近运行，当前固定返回最近 20 条。',
    pagination: 'implicit-window',
    strategy: 'latest-window',
    view: 'automation',
  },
  {
    endpoint: '/v1/admin/automation/status',
    id: 'automationJobs',
    label: '自动化任务',
    limit: CONTROL_AUTOMATION_JOBS_LIMIT,
    note: '治理配置类集合，当前由后端 list_jobs 默认 limit=100。',
    pagination: 'implicit-window',
    strategy: 'client-small',
    view: 'automation',
  },
  {
    endpoint: '/v1/admin/automation/status',
    id: 'automationWebhooks',
    label: 'Webhook 映射',
    limit: CONTROL_AUTOMATION_WEBHOOKS_LIMIT,
    note: '治理配置类集合，当前由后端 list_webhooks 默认 limit=100。',
    pagination: 'implicit-window',
    strategy: 'client-small',
    view: 'automation',
  },
  {
    endpoint: '/v1/admin/im/status',
    id: 'imEvents',
    label: 'IM 事件',
    limit: CONTROL_IM_STATUS_LIMIT,
    note: '状态接口内嵌最近事件，当前固定返回最近 50 条。',
    pagination: 'implicit-window',
    strategy: 'latest-window',
    view: 'im',
  },
  {
    endpoint: '/v1/admin/im/status',
    id: 'imDispatchQueue',
    label: 'IM 派发队列',
    limit: CONTROL_IM_STATUS_LIMIT,
    note: '状态接口内嵌最近派发记录，当前固定返回最近 50 条。',
    pagination: 'implicit-window',
    strategy: 'latest-window',
    view: 'im',
  },
  {
    endpoint: '/v1/admin/im/status',
    id: 'imReceipts',
    label: 'IM 投递回执',
    limit: CONTROL_IM_STATUS_LIMIT,
    note: '状态接口内嵌最近投递回执，当前固定返回最近 50 条。',
    pagination: 'implicit-window',
    strategy: 'latest-window',
    view: 'im',
  },
  {
    endpoint: '/v1/admin/memory-review',
    id: 'memoryReview',
    label: '记忆审核',
    limit: 100,
    note: '后端只支持 user/project/limit，进入表格化前需要服务端分页。',
    pagination: 'limit-only',
    strategy: 'latest-window',
    view: 'memory',
  },
];

export const CONTROL_LIST_AUDIT_BY_ID = Object.fromEntries(
  CONTROL_LIST_AUDITS.map((item) => [item.id, item]),
) as Record<string, ControlListAudit | undefined>;

export function controlListAuditsForView(view: ControlView) {
  return CONTROL_LIST_AUDITS.filter((item) => item.view === view);
}

export function controlListWindowText(id: string) {
  const audit = CONTROL_LIST_AUDIT_BY_ID[id];
  if (!audit) return '';
  if (audit.strategy === 'client-small') return `客户端筛选：${audit.note}`;
  const limitText = audit.limit ? `最近 ${audit.limit} 条` : '当前接口返回窗口';
  return `仅展示${limitText}：${audit.note}`;
}
