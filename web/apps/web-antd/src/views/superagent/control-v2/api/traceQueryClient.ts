import {
  type ControlReadClientOptions,
  type ControlReadRequestOptions,
  createControlReadClient,
} from './controlReadClient';

export const CONTROL_V2_TRACE_QUERY_DEFAULT_ENABLED = false;
export const TRACE_QUERY_PRODUCTION_SWITCH_ALLOWED = false;
export const TRACE_QUERY_RAW_REVEAL_ALLOWED = false;
export const TRACE_QUERY_DATASET_WRITE_ALLOWED = false;
export const TRACE_QUERY_PLAYGROUND_EXTERNAL_SEND_ALLOWED = false;

export type TraceQueryState =
  | 'forbidden'
  | 'integrity_error'
  | 'no_telemetry'
  | 'ok'
  | 'partial'
  | 'stale'
  | 'unsupported';

export type TraceSegment =
  | 'dag_summary'
  | 'evidence_messages_feedback'
  | 'span_detail'
  | 'span_page'
  | 'waterfall';

export interface TraceQueryContext {
  contract_version: string;
  coverage: number;
  request_id: string;
  resource_scope: Record<string, null | string>;
  time_window: {
    from: string;
    timezone: string;
    to: string;
  };
  trace_id: string;
  version_selector: Record<string, null | string>;
}

export interface TraceSpanSummary {
  content_included: false;
  content_ref_digest?: null | string;
  ended_at?: null | string;
  name: string;
  parent_span_id?: null | string;
  public_summary: string;
  span_id: string;
  span_kind: string;
  started_at: string;
  status: string;
  trace_id: string;
}

export interface TraceSegmentResponse {
  content_included: false;
  has_more: boolean;
  items: TraceSpanSummary[];
  limit: number;
  offset: number;
  segment: TraceSegment;
  source_errors: string[];
  state: TraceQueryState;
}

export interface TraceQueryParams {
  cursor?: string;
  from?: string;
  limit?: number;
  saved_view_id?: string;
  sort?: string;
  span_id?: string;
  timezone?: string;
  to?: string;
  trace_id: string;
}

const ALLOWED_QUERY_KEYS = new Set([
  'cursor',
  'filter',
  'from',
  'limit',
  'saved_view_id',
  'sort',
  'span_id',
  'timezone',
  'to',
  'trace_id',
]);

const FORBIDDEN_FRAGMENTS = [
  'body',
  'credential',
  'im_body',
  'im_message',
  'internal_path',
  'password',
  'pii',
  'prompt',
  'rag_chunk',
  'raw',
  'response',
  'secret',
  'token',
  'tool_args',
  'tool_result',
];

export function assertSafeTraceQuery(params: Record<string, unknown>) {
  for (const [key, value] of Object.entries(params)) {
    if (!ALLOWED_QUERY_KEYS.has(key)) {
      throw new Error(`unsupported trace query key: ${key}`);
    }
    const normalized = `${key} ${String(value ?? '')}`.toLowerCase();
    if (
      FORBIDDEN_FRAGMENTS.some((fragment) => normalized.includes(fragment)) ||
      normalized.includes('bearer ') ||
      normalized.includes('sk-')
    ) {
      throw new Error('trace query must not include raw content or sensitive values');
    }
  }
}

export function buildTraceDeepLink(params: TraceQueryParams) {
  assertSafeTraceQuery(params as unknown as Record<string, unknown>);
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    search.set(key, String(value));
  }
  return search.toString();
}

export function createTraceQueryClient(options: ControlReadClientOptions = {}) {
  const client = createControlReadClient(options);

  return {
    listSpanPage(params: TraceQueryParams, requestOptions: Omit<ControlReadRequestOptions, 'query'> = {}) {
      assertSafeTraceQuery(params as unknown as Record<string, unknown>);
      return client.request<TraceSegmentResponse>('/control-v2/traces/spans', {
        ...requestOptions,
        query: params as unknown as ControlReadRequestOptions['query'],
      });
    },
    getWorkbenchContext(params: Pick<TraceQueryParams, 'from' | 'timezone' | 'to' | 'trace_id'>, requestOptions: Omit<ControlReadRequestOptions, 'query'> = {}) {
      assertSafeTraceQuery(params);
      return client.request<TraceQueryContext>('/control-v2/traces/context', {
        ...requestOptions,
        query: params,
      });
    },
  };
}
