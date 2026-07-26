import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ControlReadError,
  createControlReadClient,
  parseRetryAfterMs,
} from './controlReadClient';

function jsonResponse(data: unknown, init: ResponseInit = {}) {
  return Response.json(data, {
    headers: { 'content-type': 'application/json', ...init.headers },
    status: 200,
    ...init,
  });
}

describe('controlReadClient', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('adds auth, scope, and trace headers for read requests', async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ ok: true }, { headers: { 'x-request-id': 'req-1' } }));
    const telemetry = vi.fn();
    const client = createControlReadClient({
      fetchImpl: fetchImpl as unknown as typeof fetch,
      onTelemetry: telemetry,
      random: () => 0.1,
      tokenProvider: () => 'token-1',
    });

    await expect(
      client.request('/admin/runs', {
        profileKey: 'default',
        project: 'biao',
        query: { limit: 20, run_id: undefined },
      }),
    ).resolves.toEqual({ ok: true });

    expect(fetchImpl).toHaveBeenCalledWith(
      '/v1/admin/runs?limit=20',
      expect.objectContaining({
        cache: 'no-store',
        headers: expect.objectContaining({
          Accept: 'application/json',
          Authorization: 'Bearer token-1',
          'X-Vango-Agent-Profile': 'default',
          'X-Vango-Project': 'biao',
          traceparent: expect.stringMatching(/^00-[a-f0-9]{32}-[a-f0-9]{16}-01$/),
        }),
        method: 'GET',
      }),
    );
    expect(telemetry).toHaveBeenCalledWith(
      expect.objectContaining({
        ok: true,
        path: '/admin/runs?limit=20',
        requestId: 'req-1',
        status: 200,
      }),
    );
  });

  it('does not support write methods through the read client', async () => {
    const fetchImpl = vi.fn();
    const client = createControlReadClient({
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.request('/admin/approvals', { method: 'POST' as any })).rejects.toMatchObject({
      name: 'ControlReadError',
      retryable: false,
    });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('refreshes a 401 token with single-flight semantics', async () => {
    let token = 'old-token';
    const refreshAccessToken = vi.fn(async () => {
      await Promise.resolve();
      token = 'new-token';
      return token;
    });
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      if ((init?.headers as Record<string, string>).Authorization === 'Bearer old-token') {
        return new Response('', { status: 401 });
      }
      return jsonResponse({ token: 'accepted' });
    });
    const client = createControlReadClient({
      fetchImpl: fetchImpl as unknown as typeof fetch,
      refreshAccessToken,
      tokenProvider: () => token,
    });

    await expect(Promise.all([client.request('/a'), client.request('/b')])).resolves.toEqual([
      { token: 'accepted' },
      { token: 'accepted' },
    ]);

    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(4);
  });

  it('throws typed retryable errors with Retry-After and request id', async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(
        { code: 'rate_limited' },
        {
          headers: { 'retry-after': '2', 'x-request-id': 'req-429' },
          status: 429,
        },
      ),
    );
    const client = createControlReadClient({
      fetchImpl: fetchImpl as unknown as typeof fetch,
      random: () => 0.2,
    });

    await expect(client.request('/admin/runs')).rejects.toMatchObject({
      data: { code: 'rate_limited' },
      requestId: 'req-429',
      retryAfterMs: 2000,
      retryable: true,
      status: 429,
    } satisfies Partial<ControlReadError>);
  });

  it('aborts timed-out requests as retryable typed errors', async () => {
    vi.useFakeTimers();
    const fetchImpl = vi.fn(
      (_url: RequestInfo | URL, init?: RequestInit) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        }),
    );
    const client = createControlReadClient({
      fetchImpl: fetchImpl as unknown as typeof fetch,
      timeoutMs: 50,
    });

    const request = expect(client.request('/slow')).rejects.toMatchObject({
      name: 'ControlReadError',
      retryable: true,
    });
    await vi.advanceTimersByTimeAsync(51);

    await request;
  });
});

describe('parseRetryAfterMs', () => {
  it('parses seconds and http dates', () => {
    expect(parseRetryAfterMs('1.5')).toBe(1500);
    expect(parseRetryAfterMs('Tue, 14 Jul 2026 00:00:02 GMT', () => Date.parse('Tue, 14 Jul 2026 00:00:00 GMT'))).toBe(
      2000,
    );
    expect(parseRetryAfterMs('invalid')).toBeUndefined();
  });
});
