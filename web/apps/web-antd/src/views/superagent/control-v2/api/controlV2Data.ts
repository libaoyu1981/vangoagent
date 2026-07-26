import type { ControlView } from '../../control/controlLabels';
import type {
  AdminRunSummary,
  AgentProfile,
  GatewayHealth,
  GatewayReady,
  MemoryItem,
} from '../../control/types';

import { useAccessStore } from '@vben/stores';

import { isControlV2Enabled } from '../featureFlag';
import { createControlReadClient } from './controlReadClient';

interface ApiListResponse<T> {
  data?: T[];
  policy?: Record<string, any>;
  scope?: Record<string, any>;
  summary?: Record<string, any>;
}

interface ApiDataResponse<T> {
  data?: T;
  scope?: Record<string, any>;
  summary?: Record<string, any>;
}

export interface ControlV2OverviewData {
  asOf: string;
  health?: GatewayHealth;
  memoryPolicy?: Record<string, any>;
  memoryReviewCount: number;
  memoryReviewScope?: Record<string, any>;
  memoryReviewSummary?: Record<string, any>;
  memories: MemoryItem[];
  memoryScope?: Record<string, any>;
  memorySummary?: Record<string, any>;
  profiles: AgentProfile[];
  ready?: GatewayReady;
  runs: AdminRunSummary[];
  runSummary?: Record<string, any>;
}

export interface ControlV2EndpointSpec {
  key: string;
  label: string;
  path: string;
  query?: Record<string, boolean | null | number | string | undefined>;
}

export interface ControlV2EndpointResult {
  durationMs: number;
  error?: string;
  items: Record<string, unknown>[];
  key: string;
  label: string;
  ok: boolean;
  path: string;
  payload?: unknown;
  scope?: Record<string, unknown>;
  status: 'error' | 'ready';
  statusCode?: number;
  summary?: Record<string, unknown>;
}

export interface ControlV2GenericViewData {
  asOf: string;
  endpoints: ControlV2EndpointResult[];
  profileKey?: string;
  project: string;
  view: ControlView;
}

export interface ControlV2CommandOptions {
  body?: Record<string, unknown>;
  headers?: Record<string, string>;
  method?: 'DELETE' | 'POST';
  profileKey?: string;
  project?: string;
  query?: Record<string, boolean | null | number | string | undefined>;
}

const V2_DEV_TOKEN = 'tok-alice';

function controlV2DevEnabled() {
  return import.meta.env.DEV && isControlV2Enabled();
}

function tokenProvider() {
  // 与 chat / 标准 requestClient 同源:用当前 app 的 accessStore token。
  // 不再自行扫描 localStorage 的 *-core-access —— 那会误取其它 app(如 yudao-web)
  // 遗留的失效 token(namespace 混淆),导致 auth_mode=real 下 /v1/* 全线 401。
  const accessToken = useAccessStore().accessToken as null | string;
  if (accessToken) return accessToken;
  // demo token 仅作为"未登录 + dev + flag"时的离线自测兜底(配合后端 auth_mode=mock)。
  if (controlV2DevEnabled()) return V2_DEV_TOKEN;
  return null;
}

const controlApi = createControlReadClient({
  baseUrl: '/v1',
  tokenProvider,
});

const gatewayApi = createControlReadClient({
  baseUrl: '',
  tokenProvider,
});

function listData<T>(response: ApiListResponse<T> | undefined) {
  return Array.isArray(response?.data) ? response.data : [];
}

function withProfileQuery(project: string, profileKey?: string) {
  return {
    ...(project ? { project } : {}),
    ...(profileKey ? { profile_key: profileKey } : {}),
  };
}

function appendQuery(path: string, query?: ControlV2CommandOptions['query']) {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined) continue;
    params.set(key, String(value));
  }
  const suffix = params.toString();
  if (!suffix) return path;
  return `${path}${path.includes('?') ? '&' : '?'}${suffix}`;
}

function localIdempotencyKey(prefix: string) {
  const random =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${random}`;
}

async function parseCommandJson(response: Response) {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export async function sendControlV2Command<T = unknown>(
  path: string,
  {
    body,
    headers,
    method = 'POST',
    profileKey,
    project,
    query,
  }: ControlV2CommandOptions = {},
): Promise<T> {
  const accessToken = await tokenProvider();
  const response = await fetch(`/v1${appendQuery(path, query)}`, {
    body: method === 'DELETE' ? undefined : JSON.stringify(body || {}),
    cache: 'no-store',
    headers: {
      Accept: 'application/json',
      ...(method === 'DELETE' ? {} : { 'Content-Type': 'application/json' }),
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      ...(project ? { 'X-Vango-Project': project } : {}),
      ...(profileKey ? { 'X-Vango-Agent-Profile': profileKey } : {}),
      ...headers,
    },
    method,
  });
  const payload = await parseCommandJson(response);
  if (!response.ok) {
    const detail =
      isRecord(payload) && typeof payload.detail === 'string'
        ? payload.detail
        : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return payload as T;
}

export function resolveControlV2Approval(
  approvalId: string,
  decision: 'approve' | 'reject',
  reason: string,
  project: string,
  profileKey?: string,
  expectedVersion?: string,
) {
  return sendControlV2Command(`/approvals/${encodeURIComponent(approvalId)}/resolve`, {
    body: {
      decision,
      expected_version: expectedVersion || undefined,
      reason,
    },
    headers: { 'Idempotency-Key': localIdempotencyKey(`approval-${decision}`) },
    profileKey,
    project,
  });
}

export function decideControlV2Memory(
  memoryId: number,
  userId: string,
  action: 'approve' | 'reject',
  reason: string,
  project: string,
  profileKey?: string,
) {
  return sendControlV2Command(`/admin/memories/${memoryId}/${action}`, {
    body: { reason },
    profileKey,
    project,
    query: { user_id: userId },
  });
}

export function deleteControlV2Memory(
  memoryId: number,
  userId: string,
  project: string,
  profileKey?: string,
) {
  return sendControlV2Command(`/admin/memories/${memoryId}`, {
    method: 'DELETE',
    profileKey,
    project,
    query: { project, user_id: userId },
  });
}

export function proposeControlV2Config(
  domain: string,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return sendControlV2Command('/admin/config/migration/propose', {
    body: { domain, reason },
    profileKey,
    project,
  });
}

export function decideControlV2Config(
  action: 'apply' | 'approve',
  domain: string,
  version: number,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return sendControlV2Command(`/admin/config/migration/${action}`, {
    body: { domain, reason, version },
    profileKey,
    project,
  });
}

export function rollbackControlV2Config(
  domain: string,
  reason: string,
  project: string,
  profileKey?: string,
  version?: number,
) {
  return sendControlV2Command('/admin/config/migration/rollback', {
    body: { domain, reason, version },
    profileKey,
    project,
  });
}

export function decideControlV2AutomationJob(
  jobId: string,
  action: 'approve' | 'disable' | 'enable' | 'rollback' | 'run',
  reason: string,
  version: number,
  project: string,
  profileKey?: string,
) {
  const ticket = `local-${Date.now()}`;
  return sendControlV2Command(`/admin/automation/jobs/${encodeURIComponent(jobId)}/${action}`, {
    body: {
      expected_version: version,
      reason,
      ticket,
    },
    headers: {
      'Idempotency-Key': localIdempotencyKey(`automation-job-${action}`),
      'If-Match': `"v${version}"`,
    },
    profileKey,
    project,
  });
}

export function decideControlV2AutomationWebhook(
  mappingId: string,
  action: 'approve' | 'disable' | 'enable',
  reason: string,
  version: number,
  project: string,
  profileKey?: string,
) {
  const ticket = `local-${Date.now()}`;
  return sendControlV2Command(`/admin/automation/webhooks/${encodeURIComponent(mappingId)}/${action}`, {
    body: {
      expected_version: version,
      reason,
      ticket,
    },
    headers: {
      'Idempotency-Key': localIdempotencyKey(`automation-webhook-${action}`),
      'If-Match': `"v${version}"`,
    },
    profileKey,
    project,
  });
}

export function fireDueControlV2Automation(
  reason: string,
  project: string,
  profileKey?: string,
) {
  const ticket = `local-${Date.now()}`;
  return sendControlV2Command('/admin/automation/fire-due', {
    body: {
      expected_version: 1,
      reason,
      ticket,
    },
    headers: {
      'Idempotency-Key': localIdempotencyKey('automation-fire-due'),
      'If-Match': '"v1"',
    },
    profileKey,
    project,
  });
}

const SENSITIVE_KEY_PATTERN =
  /(^|_)(args?|body|chunk|content|credential|message|password|payload|path|prompt|provider_private|raw|response|secret|signature|token)(_|$)|api[_-]?key/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function sanitizeValue(value: unknown, depth = 0): unknown {
  if (depth > 3) return '[truncated]';
  if (Array.isArray(value)) return value.slice(0, 25).map((item) => sanitizeValue(item, depth + 1));
  if (!isRecord(value)) {
    if (typeof value === 'string' && value.length > 240) return `${value.slice(0, 240)}...`;
    return value;
  }

  const output: Record<string, unknown> = {};
  for (const [key, next] of Object.entries(value)) {
    if (SENSITIVE_KEY_PATTERN.test(key)) {
      output[key] = '[redacted]';
      continue;
    }
    output[key] = sanitizeValue(next, depth + 1);
  }
  return output;
}

function sanitizeRecord(value: unknown): Record<string, unknown> {
  const sanitized = sanitizeValue(value);
  return isRecord(sanitized) ? sanitized : { value: sanitized };
}

function collectArrayRecords(value: unknown, prefix = 'data', depth = 0): Record<string, unknown>[] {
  if (depth > 2) return [];
  if (Array.isArray(value)) {
    return value
      .slice(0, 100)
      .filter((item) => item !== null && item !== undefined)
      .map((item, index) => ({
        __collection: prefix,
        __row: index + 1,
        ...sanitizeRecord(item),
      }));
  }
  if (!isRecord(value)) return [];

  const rows: Record<string, unknown>[] = [];
  for (const [key, next] of Object.entries(value)) {
    if (Array.isArray(next)) {
      rows.push(...collectArrayRecords(next, key, depth + 1));
    } else if (
      key === 'domains' &&
      isRecord(next) &&
      Object.values(next).every((item) => isRecord(item))
    ) {
      for (const [domain, item] of Object.entries(next)) {
        rows.push({
          __collection: key,
          domain,
          ...sanitizeRecord(item),
        });
      }
    } else if (isRecord(next) && ['data', 'items', 'result', 'results'].includes(key)) {
      rows.push(...collectArrayRecords(next, key, depth + 1));
    }
    if (rows.length >= 100) return rows.slice(0, 100);
  }
  return rows;
}

function extractItems(response: unknown) {
  if (Array.isArray(response)) return collectArrayRecords(response);
  if (!isRecord(response)) return [];
  if (Array.isArray(response.data)) return collectArrayRecords(response.data);
  if (isRecord(response.data)) return collectArrayRecords(response.data);
  return collectArrayRecords(response);
}

function extractRecord(response: unknown, key: string): Record<string, unknown> | undefined {
  if (!isRecord(response)) return undefined;
  const direct = response[key];
  if (isRecord(direct)) return sanitizeRecord(direct);
  if (isRecord(response.data)) {
    const nested = response.data[key];
    if (isRecord(nested)) return sanitizeRecord(nested);
  }
  return undefined;
}

function endpoint(
  key: string,
  label: string,
  path: string,
  query?: Record<string, boolean | null | number | string | undefined>,
): ControlV2EndpointSpec {
  return { key, label, path, query };
}

function viewEndpoints(
  view: ControlView,
  project: string,
  profileKey?: string,
): ControlV2EndpointSpec[] {
  const scoped = withProfileQuery(project, profileKey);
  const limited = { ...scoped, limit: 50 };
  const specs: Record<ControlView, ControlV2EndpointSpec[]> = {
    approvals: [endpoint('approvals', 'Approval queue', '/admin/approvals', limited)],
    automation: [
      endpoint('automation-status', 'Automation status', '/admin/automation/status', scoped),
      endpoint('automation-jobs', 'Automation jobs', '/admin/automation/jobs', limited),
      endpoint('automation-webhooks', 'Automation webhooks', '/admin/automation/webhooks', limited),
    ],
    budget: [endpoint('budget-status', 'Budget status', '/admin/budget/status', scoped)],
    config: [endpoint('config-migration', 'Config migration status', '/admin/config/migration/status', scoped)],
    doctor: [endpoint('doctor-status', 'Doctor status', '/admin/doctor/status', scoped)],
    im: [endpoint('im-status', 'Enterprise IM status', '/admin/im/status', scoped)],
    mcp: [
      endpoint('mcp-servers', 'MCP servers', '/mcp/servers', scoped),
      endpoint('admin-mcp-tools', 'MCP tools', '/admin/mcp/tools', scoped),
      endpoint('admin-mcp-runtime', 'MCP runtime', '/admin/mcp/runtime', scoped),
    ],
    memory: [
      endpoint('memories', 'Memories', '/memories', scoped),
      endpoint('memory-review', 'Memory review', '/admin/memories/review', limited),
    ],
    models: [
      endpoint('profiles', 'Agent profile models', '/agent/profiles', scoped),
      endpoint('rag-runtime', 'RAG/model runtime boundaries', '/admin/rag/status', scoped),
    ],
    ops: [
      endpoint('usage', 'Usage ledger', '/admin/usage', scoped),
      endpoint('backup', 'Backup status', '/admin/backup/status', scoped),
      endpoint('retention', 'Retention checkpoint', '/admin/retention/checkpoint', scoped),
    ],
    overview: [
      endpoint('profiles', 'Agent profiles', '/agent/profiles', scoped),
      endpoint('runs', 'Runs', '/admin/runs', { ...scoped, limit: 10 }),
      endpoint('memories', 'Memories', '/memories', scoped),
    ],
    profiles: [endpoint('profiles', 'Agent profiles', '/agent/profiles', scoped)],
    rag: [
      endpoint('rag-status', 'RAG status', '/admin/rag/status', scoped),
      endpoint('knowledge-registry', 'Knowledge registry', '/admin/knowledge/registry', scoped),
    ],
    runs: [endpoint('runs', 'Runs', '/admin/runs', limited)],
    secrets: [endpoint('secret-status', 'SecretRef status', '/admin/secrets/status', scoped)],
    skills: [
      endpoint('extension-packages', 'Extension packages', '/extensions/packages', scoped),
      endpoint('skills', 'Skills', '/extensions/skills', scoped),
      endpoint('skill-proposals', 'Skill proposals', '/admin/skills/proposals', scoped),
    ],
    tools: [
      endpoint('tool-catalog', 'Tool catalog', '/agent/tool-catalog', scoped),
      endpoint('mcp-tools', 'MCP tools', '/admin/mcp/tools', scoped),
    ],
  };
  return specs[view];
}

export function controlV2ViewEndpointSpecs(
  view: ControlView,
  project: string,
  profileKey?: string,
) {
  return viewEndpoints(view, project, profileKey).map((spec) => ({ ...spec }));
}

export function readGatewayHealth(signal?: AbortSignal) {
  return gatewayApi.request<GatewayHealth>('/health', { signal });
}

export function readGatewayReady(signal?: AbortSignal) {
  return gatewayApi.request<GatewayReady>('/ready', { signal });
}

export async function readAgentProfiles(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  const response = await controlApi.request<ApiListResponse<AgentProfile>>(
    '/agent/profiles',
    {
      profileKey,
      project,
      query: withProfileQuery(project, profileKey),
      signal,
    },
  );
  return {
    items: listData(response),
    scope: response.scope,
    summary: response.summary,
  };
}

export async function readAdminRuns(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
  limit = 25,
) {
  const response = await controlApi.request<ApiListResponse<AdminRunSummary>>(
    '/admin/runs',
    {
      profileKey,
      project,
      query: {
        project,
        limit,
      },
      signal,
    },
  );
  return {
    items: listData(response),
    scope: response.scope,
    summary: response.summary,
  };
}

export async function readMemories(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  const response = await controlApi.request<ApiListResponse<MemoryItem>>(
    '/memories',
    {
      profileKey,
      project,
      query: withProfileQuery(project, profileKey),
      signal,
    },
  );
  return {
    items: listData(response),
    policy: response.policy,
    scope: response.scope,
    summary: response.summary,
  };
}

export async function readMemoryReview(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
  limit = 50,
) {
  const response = await controlApi.request<ApiListResponse<MemoryItem>>(
    '/admin/memories/review',
    {
      profileKey,
      project,
      query: {
        ...withProfileQuery(project, profileKey),
        limit,
      },
      signal,
    },
  );
  return {
    items: listData(response),
    policy: response.policy,
    scope: response.scope,
    summary: response.summary,
  };
}

export async function readControlV2Overview(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
): Promise<ControlV2OverviewData> {
  const [health, ready, profiles, runs, memories, memoryReview] =
    await Promise.all([
      readGatewayHealth(signal),
      readGatewayReady(signal),
      readAgentProfiles(project, profileKey, signal),
      readAdminRuns(project, profileKey, signal, 10),
      readMemories(project, profileKey, signal),
      readMemoryReview(project, profileKey, signal, 25),
    ]);

  return {
    // fetched_at 语义:取数完成时刻;后端提供 as_of 后应替换为服务端时间
    asOf: new Date().toISOString(),
    health,
    memories: memories.items,
    memoryPolicy: memories.policy || memoryReview.policy,
    memoryReviewCount: memoryReview.items.length,
    memoryReviewScope: memoryReview.scope,
    memoryReviewSummary: memoryReview.summary,
    memoryScope: memories.scope,
    memorySummary: memories.summary,
    profiles: profiles.items,
    ready,
    runs: runs.items,
    runSummary: runs.summary,
  };
}

export async function readControlV2GenericView(
  view: ControlView,
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
): Promise<ControlV2GenericViewData> {
  const specs = viewEndpoints(view, project, profileKey);
  const endpoints = await Promise.all(
    specs.map(async (spec): Promise<ControlV2EndpointResult> => {
      const startedAt = Date.now();
      try {
        const response = await controlApi.request<unknown>(spec.path, {
          profileKey,
          project,
          query: spec.query,
          signal,
        });
        return {
          durationMs: Date.now() - startedAt,
          items: extractItems(response),
          key: spec.key,
          label: spec.label,
          ok: true,
          path: spec.path,
          payload: sanitizeValue(response),
          scope: extractRecord(response, 'scope'),
          status: 'ready',
          summary: extractRecord(response, 'summary'),
        };
      } catch (error: any) {
        return {
          durationMs: Date.now() - startedAt,
          error: error instanceof Error ? error.message : String(error),
          items: [],
          key: spec.key,
          label: spec.label,
          ok: false,
          path: spec.path,
          payload: sanitizeValue(error?.data),
          status: 'error',
          statusCode: typeof error?.status === 'number' ? error.status : undefined,
        };
      }
    }),
  );

  return {
    asOf: new Date().toISOString(),
    endpoints,
    profileKey,
    project,
    view,
  };
}

export type { ApiDataResponse, ApiListResponse };
