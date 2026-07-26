export type ControlReadMethod = 'GET' | 'HEAD';

export interface ControlReadTelemetryEvent {
  durationMs: number;
  method: ControlReadMethod;
  ok: boolean;
  path: string;
  requestId?: string;
  status?: number;
  traceparent: string;
}

export interface ControlReadClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  now?: () => number;
  onTelemetry?: (event: ControlReadTelemetryEvent) => void;
  random?: () => number;
  refreshAccessToken?: () => Promise<null | string>;
  timeoutMs?: number;
  tokenProvider?: () => null | Promise<null | string> | string;
}

export interface ControlReadRequestOptions {
  headers?: HeadersInit;
  method?: ControlReadMethod;
  profileKey?: string;
  project?: string;
  query?: Record<string, boolean | null | number | string | undefined>;
  signal?: AbortSignal;
  timeoutMs?: number;
}

export class ControlReadError extends Error {
  data: unknown;
  requestId?: string;
  retryable: boolean;
  retryAfterMs?: number;
  status?: number;
  traceparent?: string;

  constructor(
    message: string,
    {
      data,
      requestId,
      retryable,
      retryAfterMs,
      status,
      traceparent,
    }: {
      data?: unknown;
      requestId?: string;
      retryable?: boolean;
      retryAfterMs?: number;
      status?: number;
      traceparent?: string;
    } = {},
  ) {
    super(message);
    this.name = 'ControlReadError';
    this.data = data;
    this.requestId = requestId;
    this.retryable = Boolean(retryable);
    this.retryAfterMs = retryAfterMs;
    this.status = status;
    this.traceparent = traceparent;
  }
}

const DEFAULT_TIMEOUT_MS = 15_000;
const RETRYABLE_STATUSES = new Set([408, 425, 429, 500, 502, 503, 504]);
const SAFE_METHODS = new Set<ControlReadMethod>(['GET', 'HEAD']);

function appendQuery(path: string, query?: ControlReadRequestOptions['query']) {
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

function combineSignals(signal: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController();
  let timeout: ReturnType<typeof setTimeout> | undefined;

  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  else signal?.addEventListener('abort', abort, { once: true });

  if (timeoutMs > 0) {
    timeout = setTimeout(() => controller.abort(), timeoutMs);
  }

  return {
    signal: controller.signal,
    cleanup: () => {
      if (timeout) clearTimeout(timeout);
      signal?.removeEventListener('abort', abort);
    },
  };
}

function randomHex(length: number, random: () => number) {
  let value = '';
  while (value.length < length) {
    value += Math.floor(random() * 0x1_00_00_00_00)
      .toString(16)
      .padStart(8, '0');
  }
  return value.slice(0, length);
}

export function createTraceparent(random: () => number = Math.random) {
  return `00-${randomHex(32, random)}-${randomHex(16, random)}-01`;
}

export function parseRetryAfterMs(value: null | string, now: () => number = Date.now) {
  if (!value) return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, Math.round(seconds * 1000));
  const target = Date.parse(value);
  if (Number.isNaN(target)) return undefined;
  return Math.max(0, target - now());
}

async function parseJson(response: Response) {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export function createControlReadClient(options: ControlReadClientOptions = {}) {
  const {
    baseUrl = '/v1',
    fetchImpl = fetch,
    now = Date.now,
    onTelemetry,
    random = Math.random,
    refreshAccessToken,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    tokenProvider,
  } = options;

  let refreshInFlight: Promise<null | string> | undefined;

  async function token() {
    return tokenProvider ? tokenProvider() : null;
  }

  async function refreshOnce() {
    if (!refreshAccessToken) return null;
    refreshInFlight ??= refreshAccessToken().finally(() => {
      refreshInFlight = undefined;
    });
    return refreshInFlight;
  }

  async function send<T>(
    path: string,
    {
      headers,
      method = 'GET',
      profileKey,
      project,
      query,
      signal,
      timeoutMs: requestTimeoutMs = timeoutMs,
    }: ControlReadRequestOptions = {},
    retryAuth = true,
  ): Promise<T> {
    if (!SAFE_METHODS.has(method)) {
      throw new ControlReadError(`Unsupported Control read method: ${method}`, {
        retryable: false,
      });
    }

    const traceparent = createTraceparent(random);
    const requestPath = appendQuery(path, query);
    const requestUrl = `${baseUrl}${requestPath}`;
    const startedAt = now();
    const { cleanup, signal: requestSignal } = combineSignals(signal, requestTimeoutMs);
    const accessToken = await token();

    try {
      const response = await fetchImpl(requestUrl, {
        cache: 'no-store',
        headers: {
          Accept: 'application/json',
          ...headers,
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
          ...(project ? { 'X-Vango-Project': project } : {}),
          ...(profileKey ? { 'X-Vango-Agent-Profile': profileKey } : {}),
          traceparent,
        },
        method,
        signal: requestSignal,
      });

      if (response.status === 401 && retryAuth) {
        const refreshed = await refreshOnce();
        if (refreshed) {
          return send<T>(
            path,
            {
              headers,
              method,
              profileKey,
              project,
              query,
              signal,
              timeoutMs: requestTimeoutMs,
            },
            false,
          );
        }
      }

      const requestId =
        response.headers.get('x-request-id') ??
        response.headers.get('request-id') ??
        undefined;
      if (!response.ok) {
        const data = await parseJson(response);
        const retryAfterMs = parseRetryAfterMs(response.headers.get('retry-after'), now);
        throw new ControlReadError(`HTTP ${response.status}`, {
          data,
          requestId,
          retryable: RETRYABLE_STATUSES.has(response.status),
          retryAfterMs,
          status: response.status,
          traceparent,
        });
      }

      onTelemetry?.({
        durationMs: now() - startedAt,
        method,
        ok: true,
        path: requestPath,
        requestId,
        status: response.status,
        traceparent,
      });

      return (method === 'HEAD' || response.status === 204
        ? undefined
        : await parseJson(response)) as T;
    } catch (error) {
      if (error instanceof ControlReadError) {
        onTelemetry?.({
          durationMs: now() - startedAt,
          method,
          ok: false,
          path: requestPath,
          requestId: error.requestId,
          status: error.status,
          traceparent: error.traceparent ?? traceparent,
        });
        throw error;
      }
      onTelemetry?.({
        durationMs: now() - startedAt,
        method,
        ok: false,
        path: requestPath,
        traceparent,
      });
      if (requestSignal.aborted) {
        throw new ControlReadError('Control read request aborted or timed out', {
          retryable: true,
          traceparent,
        });
      }
      throw error;
    } finally {
      cleanup();
    }
  }

  return {
    head: (path: string, opts?: Omit<ControlReadRequestOptions, 'method'>) =>
      send<void>(path, { ...opts, method: 'HEAD' }),
    request: send,
  };
}
