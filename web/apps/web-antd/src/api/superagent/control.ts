import type {
  AgentProfile,
  AdminDoctorStatus,
  AdminRunsResponse,
  ApiListResponse,
  AutomationStatus,
  ApprovalRecord,
  BackupStatus,
  BudgetStatus,
  ExtensionPackageEntry,
  GatewayHealth,
  GatewayReady,
  GovernanceStatus,
  ImStatus,
  KnowledgeRegistryResponse,
  MemoryItem,
  McpServerStatus,
  RagAdminStatus,
  RunEvidenceExport,
  SkillProposalDiff,
  SkillProposalRecord,
  RunTraceEvent,
  SecretStatusResponse,
  SkillCatalogEntry,
  ToolCatalogEntry,
  RetentionCheckpointStatus,
  UsageLedgerStatus,
} from '#/views/superagent/control/types';

import { useAccessStore } from '@vben/stores';

import { message } from 'ant-design-vue';

import { refreshTokenApi } from '#/api/core';
import { skillInstallPath } from '#/api/superagent/skill-install';

function tokenFromRefreshResponse(resp: any): null | string {
  return (
    resp?.data?.data?.accessToken ??
    resp?.data?.accessToken ??
    resp?.accessToken ??
    null
  );
}

function refreshTokenFromResponse(resp: any): null | string {
  return (
    resp?.data?.data?.refreshToken ??
    resp?.data?.refreshToken ??
    resp?.refreshToken ??
    null
  );
}

function handleAuthExpired() {
  const accessStore = useAccessStore();
  accessStore.setAccessToken(null);
  if (accessStore.isAccessChecked) {
    accessStore.setLoginExpired(true);
  } else {
    message.warning('登录已过期，请重新登录');
    globalThis.location.replace('/auth/login');
  }
}

async function refreshAccessToken(): Promise<null | string> {
  try {
    const accessStore = useAccessStore();
    const refreshToken = accessStore.refreshToken as string;
    if (!refreshToken) return null;
    const resp: any = await refreshTokenApi(refreshToken);
    const nextToken = tokenFromRefreshResponse(resp);
    if (!nextToken) return null;
    accessStore.setAccessToken(nextToken);
    const nextRefreshToken = refreshTokenFromResponse(resp);
    if (nextRefreshToken) accessStore.setRefreshToken(nextRefreshToken);
    return nextToken;
  } catch {
    return null;
  }
}

async function ensureAccessToken(): Promise<null | string> {
  const accessStore = useAccessStore();
  return (accessStore.accessToken as null | string) || refreshAccessToken();
}

async function parseJson<T>(response: Response): Promise<T | undefined> {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as T;
  } catch {
    const contentType = response.headers.get('content-type') || 'unknown';
    const preview = text.trim().slice(0, 80).replace(/\s+/g, ' ');
    throw new Error(
      `Invalid JSON from ${response.url || 'response'} (${response.status}, ${contentType}): ${preview}`,
    );
  }
}

async function publicJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const params = new URLSearchParams({ _: String(Date.now()) });
  const requestUrl = `${url}${url.includes('?') ? '&' : '?'}${params.toString()}`;
  const response = await fetch(requestUrl, {
    cache: 'no-store',
    signal,
    headers: {
      'Cache-Control': 'no-cache',
      Pragma: 'no-cache',
    },
  });
  const data = await parseJson<T>(response);
  if (!response.ok && data === undefined) {
    throw new Error(`HTTP ${response.status}`);
  }
  return data as T;
}

async function authedFetch(
  path: string,
  init: RequestInit = {},
  {
    profileKey,
    project,
    signal,
  }: {
    profileKey?: string;
    project?: string;
    signal?: AbortSignal;
  } = {},
): Promise<Response> {
  const withAuth = (token: string): RequestInit => ({
    ...init,
    headers: {
      ...(init.headers || {}),
      Authorization: `Bearer ${token}`,
      ...(project ? { 'X-Vango-Project': project } : {}),
      ...(profileKey ? { 'X-Vango-Agent-Profile': profileKey } : {}),
    },
  });

  const token = await ensureAccessToken();
  if (!token) {
    handleAuthExpired();
    throw new Error('__auth_expired__');
  }

  let response = await fetch(`/v1${path}`, { ...withAuth(token), signal });
  if (response.status === 401) {
    const nextToken = await refreshAccessToken();
    if (!nextToken) {
      handleAuthExpired();
      throw new Error('__auth_expired__');
    }
    response = await fetch(`/v1${path}`, { ...withAuth(nextToken), signal });
  }
  if (response.status === 401) handleAuthExpired();
  return response;
}

async function authedJson<T>(
  path: string,
  opts: {
    profileKey?: string;
    project?: string;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  const response = await authedFetch(
    path,
    { headers: { 'Content-Type': 'application/json' } },
    opts,
  );
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await parseJson<T>(response)) as T;
}

async function authedJsonBody<T>(
  path: string,
  body: Record<string, any> = {},
  opts: {
    headers?: Record<string, string>;
    profileKey?: string;
    project?: string;
  } = {},
): Promise<T> {
  const response = await authedFetch(
    path,
    {
      body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      method: 'POST',
    },
    opts,
  );
  if (!response.ok) throw await detailError(response);
  return (await parseJson<T>(response)) as T;
}

async function detailError(response: Response): Promise<Error> {
  const data = await parseJson<{ detail?: string }>(response);
  return new Error(data?.detail || `HTTP ${response.status}`);
}

function withProfileQuery(path: string, project: string, profileKey?: string) {
  const params = new URLSearchParams({ project });
  if (profileKey) params.set('profile_key', profileKey);
  return `${path}?${params.toString()}`;
}

export interface GovernanceCommandControls {
  expectedVersion?: number;
  idempotencyKey?: string;
  ticket?: string;
}

function commandControls(action: string, resourceId: string, controls: GovernanceCommandControls = {}) {
  const now = Date.now();
  const idempotencyKey =
    controls.idempotencyKey ||
    `control:${action}:${resourceId}:${now}:${Math.random().toString(16).slice(2)}`;
  const ticket = controls.ticket || `control-ui:${now}`;
  const headers: Record<string, string> = { 'Idempotency-Key': idempotencyKey };
  if (controls.expectedVersion) headers['If-Match'] = `"${controls.expectedVersion}"`;
  return {
    body: {
      expected_version: controls.expectedVersion,
      ticket,
    },
    headers,
  };
}

export function getGatewayHealth(signal?: AbortSignal) {
  return publicJson<GatewayHealth>('/health', signal);
}

export function getGatewayReady(signal?: AbortSignal) {
  return authedJson<GatewayReady>('/admin/readiness-summary', { signal });
}

export function getAgentProfiles(
  project?: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<AgentProfile>>('/agent/profiles', {
    profileKey,
    project,
    signal,
  });
}

export function getToolCatalog(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<ToolCatalogEntry>>(
    withProfileQuery('/agent/tool-catalog', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getMcpServers(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<McpServerStatus>>('/mcp/servers', {
    profileKey,
    project,
    signal,
  });
}

export function getAdminControlStatus(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<{ data?: GovernanceStatus }>(
    withProfileQuery('/admin/control-plane/status', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getAdminMcpTools(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<ToolCatalogEntry>>(
    withProfileQuery('/admin/mcp/tools', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getAdminApprovals(
  project: string,
  status?: string,
  limit?: number,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ project });
  if (status) params.set('status', status);
  if (limit) params.set('limit', String(limit));
  return authedJson<{
    data?: ApprovalRecord[];
    summary?: Record<string, number>;
  }>(`/admin/approvals?${params.toString()}`, { project, signal });
}

export function getAdminBudgetStatus(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<{ data?: BudgetStatus }>(
    withProfileQuery('/admin/budget/status', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getAdminAutomationStatus(project: string, profileKey?: string) {
  const params = new URLSearchParams({ project });
  return authedJson<{ data?: AutomationStatus; summary?: Record<string, any> }>(
    `/admin/automation/status?${params.toString()}`,
    { profileKey, project },
  );
}

export function getAdminImStatus(project: string, profileKey?: string) {
  const params = new URLSearchParams({ project });
  return authedJson<{ data?: ImStatus; summary?: Record<string, any> }>(
    `/admin/im/status?${params.toString()}`,
    { profileKey, project },
  );
}

export function decideAutomationJob(
  jobId: string,
  action: 'approve' | 'disable' | 'enable' | 'rollback' | 'run',
  reason: string,
  project: string,
  profileKey?: string,
  controls: GovernanceCommandControls = {},
) {
  const command = commandControls(`automation.job.${action}`, jobId, controls);
  return authedJsonBody<{ data?: Record<string, any> }>(
    `/admin/automation/jobs/${encodeURIComponent(jobId)}/${action}`,
    { reason, ...command.body },
    { headers: command.headers, profileKey, project },
  );
}

export function decideAutomationWebhook(
  mappingId: string,
  action: 'approve' | 'disable' | 'enable',
  reason: string,
  project: string,
  profileKey?: string,
  controls: GovernanceCommandControls = {},
) {
  const command = commandControls(`automation.webhook.${action}`, mappingId, controls);
  return authedJsonBody<{ data?: Record<string, any> }>(
    `/admin/automation/webhooks/${encodeURIComponent(mappingId)}/${action}`,
    { reason, ...command.body },
    { headers: command.headers, profileKey, project },
  );
}

export function decideImChannel(
  channelId: string,
  action: 'approve' | 'disable' | 'enable' | 'rollback',
  reason: string,
  project: string,
  profileKey?: string,
  controls: GovernanceCommandControls = {},
) {
  const command = commandControls(`im.channel.${action}`, channelId, controls);
  return authedJsonBody<{ data?: Record<string, any> }>(
    `/admin/im/channels/${encodeURIComponent(channelId)}/${action}`,
    { reason, ...command.body },
    { headers: command.headers, profileKey, project },
  );
}

export function decideImBinding(
  bindingId: string,
  action: 'approve' | 'disable',
  reason: string,
  project: string,
  profileKey?: string,
  controls: GovernanceCommandControls = {},
) {
  const command = commandControls(`im.binding.${action}`, bindingId, controls);
  return authedJsonBody<{ data?: Record<string, any> }>(
    `/admin/im/bindings/${encodeURIComponent(bindingId)}/${action}`,
    { reason, ...command.body },
    { headers: command.headers, profileKey, project },
  );
}

export function setAutomationKillSwitch(
  enabled: boolean,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: Record<string, any> }>(
    '/admin/automation/kill-switch',
    { enabled, reason },
    { profileKey, project },
  );
}

export function fireDueAutomation(
  project: string,
  profileKey?: string,
  reason = 'manual fire due',
  controls: GovernanceCommandControls = { expectedVersion: 1 },
) {
  const command = commandControls('automation.scheduler.fire_due', project, controls);
  return authedJsonBody<{ data?: Record<string, any>[]; summary?: Record<string, any> }>(
    '/admin/automation/fire-due',
    { reason, ...command.body },
    { headers: command.headers, profileKey, project },
  );
}

export function getAdminSecretStatus(signal?: AbortSignal) {
  return authedJson<SecretStatusResponse>('/admin/secrets/status', { signal });
}

export function getAdminRagStatus(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<{ data?: RagAdminStatus }>(
    withProfileQuery('/admin/rag/status', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getAdminKnowledgeRegistry(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<KnowledgeRegistryResponse>(
    withProfileQuery('/admin/knowledge/registry', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getExtensionPackages(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<ExtensionPackageEntry>>(
    withProfileQuery('/extensions/packages', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getSkills(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<ApiListResponse<SkillCatalogEntry>>(
    withProfileQuery('/extensions/skills', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getMemories(project: string, profileKey?: string) {
  const params = new URLSearchParams();
  if (profileKey) params.set('profile_key', profileKey);
  params.set('project', project);
  return authedJson<ApiListResponse<MemoryItem>>(
    `/memories${params.toString() ? `?${params.toString()}` : ''}`,
    { profileKey, project },
  );
}

export function searchMemories(project: string, profileKey?: string, q?: string) {
  const params = new URLSearchParams({ project });
  if (profileKey) params.set('profile_key', profileKey);
  if (q) params.set('q', q);
  return authedJson<ApiListResponse<MemoryItem>>(
    `/memories${params.toString() ? `?${params.toString()}` : ''}`,
    { profileKey, project },
  );
}

export async function deleteAdminMemory(
  memoryId: number,
  userId: string,
  project: string,
  profileKey?: string,
) {
  const params = new URLSearchParams({ project, user_id: userId });
  const response = await authedFetch(
    `/admin/memories/${memoryId}?${params.toString()}`,
    { headers: { 'Content-Type': 'application/json' }, method: 'DELETE' },
    { profileKey, project },
  );
  if (!response.ok) throw await detailError(response);
  return (await parseJson<{ ok?: boolean }>(response)) as { ok?: boolean };
}

export function exportAdminMemories(
  userId: string,
  project: string,
  profileKey?: string,
) {
  const params = new URLSearchParams({ project, user_id: userId });
  return authedJson<{ data?: Record<string, any> }>(
    `/admin/memories/export?${params.toString()}`,
    { profileKey, project },
  );
}

export function getConversationEvents(
  conversationId: string,
  project: string,
  profileKey?: string,
  limit = 500,
) {
  const params = new URLSearchParams({ limit: String(limit) });
  return authedJson<ApiListResponse<RunTraceEvent>>(
    `/conversations/${encodeURIComponent(conversationId)}/events?${params.toString()}`,
    { profileKey, project },
  );
}

export function getConversationEvidence(
  conversationId: string,
  project: string,
  profileKey?: string,
  limit = 1000,
) {
  const params = new URLSearchParams({ limit: String(limit) });
  return authedJson<{ data?: RunEvidenceExport }>(
    `/conversations/${encodeURIComponent(conversationId)}/evidence?${params.toString()}`,
    { profileKey, project },
  );
}

export function getAdminRuns(
  project: string,
  profileKey?: string,
  filters: {
    eventType?: string;
    limit?: number;
    runId?: string;
    threadId?: string;
    user?: string;
  } = {},
) {
  const params = new URLSearchParams({ project });
  if (filters.eventType) params.set('event_type', filters.eventType);
  if (filters.limit) params.set('limit', String(filters.limit));
  if (filters.runId) params.set('run_id', filters.runId);
  if (filters.threadId) params.set('thread_id', filters.threadId);
  if (filters.user) params.set('user', filters.user);
  return authedJson<AdminRunsResponse>(`/admin/runs?${params.toString()}`, {
    profileKey,
    project,
  });
}

export function getRunEvents(
  runId: string,
  project: string,
  profileKey?: string,
) {
  return authedJson<ApiListResponse<RunTraceEvent>>(
    `/runs/${encodeURIComponent(runId)}/events`,
    { profileKey, project },
  );
}

export function getRunEvidence(
  runId: string,
  project: string,
  profileKey?: string,
) {
  return authedJson<{ data?: RunEvidenceExport }>(
    `/runs/${encodeURIComponent(runId)}/evidence`,
    { profileKey, project },
  );
}

export function getAdminDoctorStatus(
  project: string,
  profileKey?: string,
  signal?: AbortSignal,
) {
  return authedJson<{ data?: AdminDoctorStatus }>(
    withProfileQuery('/admin/doctor/status', project, profileKey),
    { profileKey, project, signal },
  );
}

export function getAdminUsage(project: string, profileKey?: string) {
  return authedJson<{ data?: UsageLedgerStatus }>(
    withProfileQuery('/admin/usage', project, profileKey),
    { profileKey, project },
  );
}

export function getAdminBackupStatus(project: string, profileKey?: string) {
  return authedJson<{ data?: BackupStatus }>('/admin/backup/status', {
    profileKey,
    project,
  });
}

export function runAdminBackup(
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: BackupStatus }>(
    '/admin/backup/run',
    { reason },
    { profileKey, project },
  );
}

export function getAdminRetentionCheckpoint(project: string, profileKey?: string) {
  return authedJson<{ data?: RetentionCheckpointStatus }>(
    '/admin/retention/checkpoint',
    { profileKey, project },
  );
}

export function createAdminRetentionCheckpoint(project: string, profileKey?: string) {
  const params = new URLSearchParams({ project });
  return authedJsonBody<{ data?: Record<string, any> }>(
    `/admin/retention/checkpoint?${params.toString()}`,
    {},
    { profileKey, project },
  );
}

export function resolveApproval(
  approvalId: string,
  decision: 'approve' | 'reject',
  reason: string,
  project: string,
  profileKey?: string,
  controls: {
    expectedVersion?: string;
    idempotencyKey?: string;
    ticket?: string;
  } = {},
) {
  return authedJsonBody<{ ok?: boolean; data?: ApprovalRecord }>(
    `/approvals/${encodeURIComponent(approvalId)}/resolve`,
    {
      decision,
      expected_version: controls.expectedVersion,
      reason,
      ticket: controls.ticket,
    },
    {
      headers: controls.idempotencyKey ? { 'Idempotency-Key': controls.idempotencyKey } : undefined,
      profileKey,
      project,
    },
  );
}

export function getAdminSkillProposals(project: string, profileKey?: string) {
  return authedJson<{
    data?: SkillProposalRecord[];
    summary?: Record<string, any>;
  }>('/admin/skills/proposals', { profileKey, project });
}

export function getAdminSkillProposalDiff(
  proposalId: string,
  project: string,
  profileKey?: string,
) {
  return authedJson<{ data?: SkillProposalDiff }>(
    `/admin/skills/proposals/${encodeURIComponent(proposalId)}/diff`,
    { profileKey, project },
  );
}

export function decideSkillProposal(
  proposalId: string,
  action: 'approve' | 'quarantine' | 'reject' | 'rollback',
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ ok?: boolean; proposal?: SkillProposalRecord }>(
    `/admin/skills/proposals/${encodeURIComponent(proposalId)}/${action}`,
    { reason },
    { profileKey, project },
  );
}

export function cleanupSkillQuarantine(
  reason: string,
  project: string,
  profileKey?: string,
  maxAgeSeconds = 604800,
  maxItems = 100,
) {
  return authedJsonBody<{ ok?: boolean; data?: Record<string, any> }>(
    '/admin/skills/quarantine/cleanup',
    { max_age_seconds: maxAgeSeconds, max_items: maxItems, reason },
    { profileKey, project },
  );
}

export function refreshMcpRuntime(project: string, profileKey?: string) {
  return authedJsonBody<{ ok?: boolean; data?: Record<string, any> }>(
    '/admin/mcp/runtime/refresh',
    {},
    { profileKey, project },
  );
}

export function setMcpRuntimeKillSwitch(
  serverName: string,
  enabled: boolean,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ ok?: boolean; data?: Record<string, any> }>(
    `/admin/mcp/servers/${encodeURIComponent(serverName)}/runtime-kill-switch`,
    { enabled, reason },
    { profileKey, project },
  );
}

export function getAdminMemoryReview(project: string, profileKey?: string) {
  const params = new URLSearchParams({ project });
  return authedJson<{
    data?: MemoryItem[];
    policy?: Record<string, any>;
    summary?: Record<string, any>;
  }>(`/admin/memories/review?${params.toString()}`, { profileKey, project });
}

export function decideMemoryReview(
  memoryId: number,
  userId: string,
  action: 'approve' | 'reject',
  reason: string,
  project: string,
  profileKey?: string,
) {
  const params = new URLSearchParams({ user_id: userId });
  return authedJsonBody<{ ok?: boolean }>(
    `/admin/memories/${memoryId}/${action}?${params.toString()}`,
    { reason },
    { profileKey, project },
  );
}

export function getAdminConfigMigrationStatus(project: string, profileKey?: string) {
  return authedJson<{ data?: Record<string, any> }>(
    '/admin/config/migration/status',
    { profileKey, project },
  );
}

export function getAdminConfigMigrationDiff(
  domain: string,
  project: string,
  profileKey?: string,
  version?: number,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ domain });
  if (version) params.set('version', String(version));
  return authedJson<{ data?: Record<string, any> }>(
    `/admin/config/migration/diff?${params.toString()}`,
    { profileKey, project, signal },
  );
}

export function proposeConfigMigration(
  domain: string,
  reason: string,
  project: string,
  profileKey?: string,
  payload?: Record<string, any>,
) {
  return authedJsonBody<{ data?: Record<string, any>; status?: Record<string, any> }>(
    '/admin/config/migration/propose',
    { domain, payload, reason },
    { profileKey, project },
  );
}

export function decideConfigMigration(
  action: 'approve' | 'apply',
  domain: string,
  version: number,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: Record<string, any>; status?: Record<string, any> }>(
    `/admin/config/migration/${action}`,
    { domain, reason, version },
    { profileKey, project },
  );
}

export function rollbackConfigMigration(
  domain: string,
  reason: string,
  project: string,
  profileKey?: string,
  version?: number,
) {
  return authedJsonBody<{ data?: Record<string, any>; status?: Record<string, any> }>(
    '/admin/config/migration/rollback',
    { domain, reason, version },
    { profileKey, project },
  );
}

export function requestRagRollout(
  body: Record<string, any>,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: Record<string, any>; rollout?: Record<string, any> }>(
    '/admin/rag/rollout/request',
    body,
    { profileKey, project },
  );
}

export function decideRagRollout(
  action: 'approve' | 'disable' | 'enable' | 'reject' | 'rollback',
  body: Record<string, any>,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: Record<string, any>; rollout?: Record<string, any> }>(
    `/admin/rag/rollout/${action}`,
    body,
    { profileKey, project },
  );
}

export function updateKnowledgeRegistry(
  knowledgeId: string,
  patch: Record<string, any>,
  reason: string,
  project: string,
  profileKey?: string,
) {
  return authedJsonBody<{ data?: Record<string, any>; state?: Record<string, any> }>(
    `/admin/knowledge/registry/${encodeURIComponent(knowledgeId)}/update`,
    { patch, reason },
    { profileKey, project },
  );
}

export function rollbackKnowledgeRegistry(
  reason: string,
  project: string,
  profileKey?: string,
  version?: number,
) {
  return authedJsonBody<{ data?: Record<string, any> }>(
    '/admin/knowledge/registry/rollback',
    { reason, version },
    { profileKey, project },
  );
}

// ---- 运行时技能生命周期（管理员）：安装 .skill / 导出迁移 / 卸载 / 热重载 ----
// 后端均为 admin-only；非管理员会收到 403，由调用方 catch 提示。

export interface SkillInstallResult {
  available: boolean;
  ok: boolean;
  proposal?: Record<string, any>;
  requires_approval?: boolean;
  skill: SkillCatalogEntry;
}

export async function installSkill(
  file: File,
  overwrite = false,
  project = 'system',
  packageId?: string,
): Promise<SkillInstallResult> {
  const form = new FormData();
  form.append('file', file, file.name);
  // 不手动设 Content-Type：浏览器会带上带 boundary 的 multipart/form-data
  const path = skillInstallPath('/admin/skills/install', project, {
    overwrite,
    packageId,
  });
  const response = await authedFetch(path, { body: form, method: 'POST' });
  if (!response.ok) throw await detailError(response);
  return (await parseJson<SkillInstallResult>(response)) as SkillInstallResult;
}

export async function exportSkill(name: string): Promise<void> {
  const response = await authedFetch(
    `/admin/skills/${encodeURIComponent(name)}/export`,
    { method: 'GET' },
  );
  if (!response.ok) throw await detailError(response);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${name}.skill`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export async function uninstallSkill(
  name: string,
): Promise<{ ok: boolean; remaining: string[] }> {
  const response = await authedFetch(
    `/admin/skills/${encodeURIComponent(name)}`,
    { method: 'DELETE' },
  );
  if (!response.ok) throw await detailError(response);
  return (await parseJson<{ ok: boolean; remaining: string[] }>(
    response,
  )) as { ok: boolean; remaining: string[] };
}

export async function reloadSkills(): Promise<{
  ok: boolean;
  skills: string[];
}> {
  const response = await authedFetch('/admin/skills/reload', { method: 'POST' });
  if (!response.ok) throw await detailError(response);
  return (await parseJson<{ ok: boolean; skills: string[] }>(response)) as {
    ok: boolean;
    skills: string[];
  };
}
