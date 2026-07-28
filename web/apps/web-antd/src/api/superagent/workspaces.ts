import { authedFetch } from '#/api/superagent/authed-fetch';

export const COMMUNITY_PROFILE_KEYS = ['crm', 'erp', 'mall'] as const;

export type CommunityProfileKey = (typeof COMMUNITY_PROFILE_KEYS)[number];

export interface WorkspaceAgentDto {
  agent_instance_id: string;
  created_at: string;
  disabled_reason: null | string;
  enabled: boolean;
  profile_key: string;
  project_id: string;
  status: string;
  updated_at: string;
  version: number;
  workspace_id: string;
}

export interface WorkspaceDto {
  created_at: string;
  is_default: boolean;
  name: string;
  slug: string;
  status: string;
  updated_at: string;
  version: number;
  workspace_id: string;
}

export interface WorkspaceWithAgentsDto extends WorkspaceDto {
  agents: WorkspaceAgentDto[];
}

export interface WorkspaceQuotaMeta {
  current: number;
  limit: number;
}

export interface WorkspaceResponseMeta {
  allowed_profile_keys: string[];
  edition: string;
  enabled_agents: WorkspaceQuotaMeta;
  workspace: WorkspaceQuotaMeta;
}

export interface WorkspaceListResponse {
  data: WorkspaceWithAgentsDto[];
  meta: WorkspaceResponseMeta;
}

export interface WorkspaceResourceResponse {
  data: WorkspaceWithAgentsDto;
  meta: WorkspaceResponseMeta;
}

export interface WorkspaceAgentsResponse {
  data: WorkspaceAgentDto[];
  meta: WorkspaceResponseMeta;
}

export interface WorkspaceProblemDetails {
  capability?: string;
  code: string;
  detail: string;
  operation?: string;
  request_id?: string;
  retryable?: boolean;
  status: number;
  title?: string;
  type?: string;
}

type GatewayFetcher = typeof authedFetch;
type IdempotencyKeyFactory = () => string;

interface WorkspaceApiDependencies {
  fetcher?: GatewayFetcher;
  idempotencyKey?: IdempotencyKeyFactory;
}

interface MutationOptions {
  signal?: AbortSignal;
}

interface RenameWorkspaceInput extends MutationOptions {
  expectedVersion: number;
  name: string;
  workspaceId: string;
}

interface ToggleWorkspaceAgentInput extends MutationOptions {
  enabled: boolean;
  expectedVersion: number;
  profileKey: CommunityProfileKey;
  workspaceId: string;
}

interface CreateWorkspaceInput extends MutationOptions {
  name: string;
  slug: string;
}

export class WorkspaceApiError extends Error {
  readonly code: string;
  readonly detail: string;
  readonly problem?: WorkspaceProblemDetails;
  readonly retryable: boolean;
  readonly status: number;

  constructor(
    message: string,
    options: {
      code?: string;
      problem?: WorkspaceProblemDetails;
      retryable?: boolean;
      status?: number;
    } = {},
  ) {
    super(message);
    this.name = 'WorkspaceApiError';
    this.code = options.code ?? 'WORKSPACE_REQUEST_FAILED';
    this.detail = message;
    this.problem = options.problem;
    this.retryable = options.retryable ?? false;
    this.status = options.status ?? 0;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
  return typeof value === 'string';
}

function isPositiveVersion(value: unknown): value is number {
  return Number.isInteger(value) && Number(value) > 0;
}

function isQuotaMeta(value: unknown): value is WorkspaceQuotaMeta {
  return (
    isRecord(value) &&
    Number.isInteger(value.current) &&
    Number(value.current) >= 0 &&
    Number.isInteger(value.limit) &&
    Number(value.limit) >= 0
  );
}

function isWorkspaceMeta(value: unknown): value is WorkspaceResponseMeta {
  return (
    isRecord(value) &&
    isString(value.edition) &&
    isQuotaMeta(value.workspace) &&
    isQuotaMeta(value.enabled_agents) &&
    Array.isArray(value.allowed_profile_keys) &&
    value.allowed_profile_keys.every(isString)
  );
}

function isWorkspaceAgent(value: unknown): value is WorkspaceAgentDto {
  return (
    isRecord(value) &&
    isString(value.agent_instance_id) &&
    isString(value.workspace_id) &&
    isString(value.profile_key) &&
    isString(value.project_id) &&
    isString(value.status) &&
    typeof value.enabled === 'boolean' &&
    (value.disabled_reason === null || isString(value.disabled_reason)) &&
    isPositiveVersion(value.version) &&
    isString(value.created_at) &&
    isString(value.updated_at)
  );
}

function isWorkspace(value: unknown): value is WorkspaceDto {
  return (
    isRecord(value) &&
    isString(value.workspace_id) &&
    isString(value.slug) &&
    isString(value.name) &&
    isString(value.status) &&
    typeof value.is_default === 'boolean' &&
    isPositiveVersion(value.version) &&
    isString(value.created_at) &&
    isString(value.updated_at)
  );
}

function isWorkspaceWithAgents(
  value: unknown,
): value is WorkspaceWithAgentsDto {
  return (
    isWorkspace(value) &&
    isRecord(value) &&
    Array.isArray(value.agents) &&
    value.agents.every(isWorkspaceAgent)
  );
}

async function responseJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    throw new WorkspaceApiError('工作空间服务返回了无法解析的响应。', {
      code: 'WORKSPACE_RESPONSE_INVALID',
      status: response.status,
    });
  }
}

function problemFrom(
  payload: unknown,
  status: number,
): WorkspaceProblemDetails {
  if (!isRecord(payload)) {
    return {
      code: `HTTP_${status}`,
      detail: `工作空间请求失败（HTTP ${status}）。`,
      retryable: status >= 500,
      status,
    };
  }
  return {
    capability: isString(payload.capability) ? payload.capability : undefined,
    code: isString(payload.code) ? payload.code : `HTTP_${status}`,
    detail: isString(payload.detail)
      ? payload.detail
      : `工作空间请求失败（HTTP ${status}）。`,
    operation: isString(payload.operation) ? payload.operation : undefined,
    request_id: isString(payload.request_id) ? payload.request_id : undefined,
    retryable:
      typeof payload.retryable === 'boolean'
        ? payload.retryable
        : status >= 500,
    status,
    title: isString(payload.title) ? payload.title : undefined,
    type: isString(payload.type) ? payload.type : undefined,
  };
}

async function expectSuccessPayload(response: Response): Promise<unknown> {
  const payload = await responseJson(response);
  if (!response.ok) {
    const problem = problemFrom(payload, response.status);
    throw new WorkspaceApiError(problem.detail, {
      code: problem.code,
      problem,
      retryable: problem.retryable,
      status: response.status,
    });
  }
  return payload;
}

function invalidEnvelope(response: Response): never {
  throw new WorkspaceApiError('工作空间服务响应结构不完整，请稍后重试。', {
    code: 'WORKSPACE_RESPONSE_INVALID',
    status: response.status,
  });
}

function readHeaders(): Record<string, string> {
  return {
    Accept: 'application/json',
    'Cache-Control': 'no-cache',
    Pragma: 'no-cache',
  };
}

function mutationHeaders(
  idempotencyKey: string,
  expectedVersion?: number,
): Record<string, string> {
  return {
    ...readHeaders(),
    'Idempotency-Key': idempotencyKey,
    ...(expectedVersion === undefined
      ? {}
      : { 'If-Match': `"v${expectedVersion}"` }),
  };
}

function escaped(segment: string): string {
  return encodeURIComponent(segment);
}

function assertMutationEtag(response: Response, version: number) {
  const expected = `"v${version}"`;
  if (response.headers.get('etag') !== expected) invalidEnvelope(response);
}

export function createWorkspaceApi(
  dependencies: WorkspaceApiDependencies = {},
) {
  const fetcher = dependencies.fetcher ?? authedFetch;
  const idempotencyKey =
    dependencies.idempotencyKey ?? (() => globalThis.crypto.randomUUID());

  async function listWorkspaces(
    signal?: AbortSignal,
  ): Promise<WorkspaceListResponse> {
    const response = await fetcher(
      '/workspaces',
      { cache: 'no-store', headers: readHeaders(), method: 'GET' },
      { signal },
    );
    const payload = await expectSuccessPayload(response);
    if (
      !isRecord(payload) ||
      !Array.isArray(payload.data) ||
      !payload.data.every(isWorkspaceWithAgents) ||
      !isWorkspaceMeta(payload.meta)
    ) {
      invalidEnvelope(response);
    }
    return payload as unknown as WorkspaceListResponse;
  }

  async function getWorkspace(
    workspaceId: string,
    signal?: AbortSignal,
  ): Promise<WorkspaceResourceResponse> {
    const response = await fetcher(
      `/workspaces/${escaped(workspaceId)}`,
      { cache: 'no-store', headers: readHeaders(), method: 'GET' },
      { signal },
    );
    const payload = await expectSuccessPayload(response);
    if (
      !isRecord(payload) ||
      !isWorkspaceWithAgents(payload.data) ||
      !isWorkspaceMeta(payload.meta)
    ) {
      invalidEnvelope(response);
    }
    assertMutationEtag(response, payload.data.version);
    return payload as unknown as WorkspaceResourceResponse;
  }

  async function listWorkspaceAgents(
    workspaceId: string,
    signal?: AbortSignal,
  ): Promise<WorkspaceAgentsResponse> {
    const response = await fetcher(
      `/workspaces/${escaped(workspaceId)}/agents`,
      { cache: 'no-store', headers: readHeaders(), method: 'GET' },
      { signal },
    );
    const payload = await expectSuccessPayload(response);
    if (
      !isRecord(payload) ||
      !Array.isArray(payload.data) ||
      !payload.data.every(isWorkspaceAgent) ||
      !isWorkspaceMeta(payload.meta)
    ) {
      invalidEnvelope(response);
    }
    return payload as unknown as WorkspaceAgentsResponse;
  }

  async function createWorkspace(
    input: CreateWorkspaceInput,
  ): Promise<WorkspaceDto> {
    const response = await fetcher(
      '/workspaces',
      {
        body: JSON.stringify({ name: input.name, slug: input.slug }),
        cache: 'no-store',
        headers: {
          ...mutationHeaders(idempotencyKey()),
          'Content-Type': 'application/json',
        },
        method: 'POST',
      },
      { signal: input.signal },
    );
    const payload = await expectSuccessPayload(response);
    if (!isRecord(payload) || !isWorkspace(payload.data)) {
      invalidEnvelope(response);
    }
    assertMutationEtag(response, payload.data.version);
    return payload.data;
  }

  async function renameWorkspace(
    input: RenameWorkspaceInput,
  ): Promise<WorkspaceDto> {
    const response = await fetcher(
      `/workspaces/${escaped(input.workspaceId)}`,
      {
        body: JSON.stringify({ name: input.name }),
        cache: 'no-store',
        headers: {
          ...mutationHeaders(idempotencyKey(), input.expectedVersion),
          'Content-Type': 'application/json',
        },
        method: 'PATCH',
      },
      { signal: input.signal },
    );
    const payload = await expectSuccessPayload(response);
    if (!isRecord(payload) || !isWorkspace(payload.data)) {
      invalidEnvelope(response);
    }
    assertMutationEtag(response, payload.data.version);
    return payload.data;
  }

  async function setAgentEnabled(
    input: ToggleWorkspaceAgentInput,
  ): Promise<WorkspaceAgentDto> {
    const action = input.enabled ? 'enable' : 'disable';
    const response = await fetcher(
      `/workspaces/${escaped(input.workspaceId)}/agents/${escaped(
        input.profileKey,
      )}:${action}`,
      {
        cache: 'no-store',
        headers: mutationHeaders(idempotencyKey(), input.expectedVersion),
        method: 'POST',
      },
      { signal: input.signal },
    );
    const payload = await expectSuccessPayload(response);
    if (!isRecord(payload) || !isWorkspaceAgent(payload.data)) {
      invalidEnvelope(response);
    }
    assertMutationEtag(response, payload.data.version);
    return payload.data;
  }

  return {
    createWorkspace,
    getWorkspace,
    listWorkspaceAgents,
    listWorkspaces,
    renameWorkspace,
    setAgentEnabled,
  };
}

export const workspaceApi = createWorkspaceApi();
