import { createApp, defineComponent, h, nextTick, ref } from 'vue';

import { afterEach, describe, expect, it, vi } from 'vitest';

import { ControlReadError } from '../api/controlReadClient';
import {
  asyncStateForQueryStatus,
  clearControlV2QueryCache,
  type ControlV2QueryOptions,
  getControlV2QuerySnapshot,
  useControlV2Query,
} from './useControlV2Query';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, reject, resolve };
}

async function flushAsync() {
  await nextTick();
  await Promise.resolve();
  await Promise.resolve();
}

function fakeDocument(initial: 'hidden' | 'visible' = 'visible') {
  let visibilityState = initial;
  const listeners = new Set<EventListenerOrEventListenerObject>();
  return {
    get visibilityState() {
      return visibilityState;
    },
    addEventListener: vi.fn((_event: string, listener: EventListenerOrEventListenerObject) => {
      listeners.add(listener);
    }),
    removeEventListener: vi.fn((_event: string, listener: EventListenerOrEventListenerObject) => {
      listeners.delete(listener);
    }),
    setVisibility(next: 'hidden' | 'visible') {
      visibilityState = next;
      for (const listener of listeners) {
        if (typeof listener === 'function') listener(new Event('visibilitychange'));
        else listener.handleEvent(new Event('visibilitychange'));
      }
    },
  };
}

function mountQuery<T>(options: ControlV2QueryOptions<T>) {
  let query!: ReturnType<typeof useControlV2Query<T>>;
  const container = document.createElement('div');
  document.body.append(container);
  const app = createApp(
    defineComponent({
      setup() {
        query = useControlV2Query(options);
        return () => h('div');
      },
    }),
  );
  app.mount(container);
  return {
    query,
    unmount: () => {
      app.unmount();
      container.remove();
    },
  };
}

describe('useControlV2Query', () => {
  afterEach(() => {
    clearControlV2QueryCache();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps cached data visible while stale data revalidates', async () => {
    let now = 0;
    const second = deferred<{ value: string }>();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce({ value: 'first' })
      .mockReturnValueOnce(second.promise);
    const { query, unmount } = mountQuery({
      fetcher,
      key: () => 'runs',
      now: () => now,
      staleMs: 100,
    });

    await flushAsync();
    expect(query.status.value).toBe('ready');
    expect(query.data.value).toEqual({ value: 'first' });
    expect(getControlV2QuerySnapshot<{ value: string }>('runs')?.data).toEqual({ value: 'first' });

    now = 101;
    const refresh = query.refresh({ force: true });
    expect(query.status.value).toBe('stale');
    expect(query.data.value).toEqual({ value: 'first' });

    second.resolve({ value: 'second' });
    await refresh;

    expect(query.status.value).toBe('ready');
    expect(query.data.value).toEqual({ value: 'second' });
    unmount();
  });

  it('adds jitter to polling so panels do not synchronize refreshes', async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn(async () => ({ ok: true }));
    const { unmount } = mountQuery({
      fetcher,
      jitterMs: 500,
      key: () => 'memory',
      pollMs: 1000,
      random: () => 0.5,
    });

    await flushAsync();
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1249);
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    expect(fetcher).toHaveBeenCalledTimes(2);
    unmount();
  });

  it('pauses polling while hidden and resumes with jitter', async () => {
    vi.useFakeTimers();
    const doc = fakeDocument('hidden');
    const fetcher = vi.fn(async () => ({ ok: true }));
    const { unmount } = mountQuery({
      documentRef: doc,
      fetcher,
      jitterMs: 50,
      key: () => 'rag',
      pollMs: 100,
      random: () => 1,
    });

    await flushAsync();
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    expect(fetcher).toHaveBeenCalledTimes(1);

    doc.setVisibility('visible');
    await vi.advanceTimersByTimeAsync(49);
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    expect(fetcher).toHaveBeenCalledTimes(2);
    unmount();
  });

  it('uses Retry-After for retryable failures before falling back to exponential backoff', async () => {
    vi.useFakeTimers();
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new ControlReadError('rate limited', { retryAfterMs: 2000, retryable: true, status: 429 }))
      .mockResolvedValueOnce({ ok: true });
    const { query, unmount } = mountQuery({
      fetcher,
      jitterMs: 0,
      key: () => 'runs-retry',
      retryBaseMs: 100,
    });

    await flushAsync();
    expect(query.status.value).toBe('error');
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1999);
    expect(fetcher).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(query.status.value).toBe('ready');
    unmount();
  });

  it('refetches immediately when the scope key switches and drops late old-scope responses', async () => {
    const scopeKey = ref('scope-a');
    const firstScope = deferred<{ value: string }>();
    const fetcher = vi.fn(({ key }: { key: string }) =>
      key === 'scope-a' ? firstScope.promise : Promise.resolve({ value: 'b-data' }),
    );
    const { query, unmount } = mountQuery({
      fetcher,
      key: () => scopeKey.value,
    });

    await flushAsync();
    expect(query.status.value).toBe('loading');
    expect(fetcher).toHaveBeenCalledTimes(1);

    scopeKey.value = 'scope-b';
    await flushAsync();
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(query.status.value).toBe('ready');
    expect(query.data.value).toEqual({ value: 'b-data' });

    firstScope.resolve({ value: 'a-data' });
    await flushAsync();
    expect(query.data.value).toEqual({ value: 'b-data' });
    expect(query.status.value).toBe('ready');
    unmount();
  });

  it('does not surface aborted old-scope requests as new-scope errors', async () => {
    const scopeKey = ref('old');
    const fetcher = vi.fn(({ key, signal }: { key: string; signal: AbortSignal }) => {
      if (key === 'old') {
        return new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new Error('request aborted')));
        });
      }
      return Promise.resolve({ ok: true });
    });
    const { query, unmount } = mountQuery({
      fetcher,
      key: () => scopeKey.value,
    });

    await flushAsync();
    expect(query.status.value).toBe('loading');

    scopeKey.value = 'new';
    await flushAsync();
    expect(query.status.value).toBe('ready');
    expect(query.data.value).toEqual({ ok: true });
    expect(query.error.value).toBeUndefined();
    unmount();
  });
});

describe('asyncStateForQueryStatus', () => {
  it('never maps unloaded states to ready', () => {
    expect(asyncStateForQueryStatus('idle')).toBe('loading');
    expect(asyncStateForQueryStatus('loading')).toBe('loading');
    expect(asyncStateForQueryStatus('empty')).toBe('empty');
    expect(asyncStateForQueryStatus('error')).toBe('error');
    expect(asyncStateForQueryStatus('ready')).toBe('ready');
    expect(asyncStateForQueryStatus('stale')).toBe('ready');
  });
});
