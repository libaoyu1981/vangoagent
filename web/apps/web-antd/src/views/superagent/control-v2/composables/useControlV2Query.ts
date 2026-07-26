import type { AsyncStateKind } from '../components/AsyncState.vue';

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

import { ControlReadError } from '../api/controlReadClient';

export type ControlV2QueryStatus = 'empty' | 'error' | 'idle' | 'loading' | 'ready' | 'stale';

/**
 * 结合错误对象细分 AsyncState:401/403 → forbidden,501 → unsupported,
 * 其余按 asyncStateForQueryStatus 映射。
 */
export function asyncStateForQuery(
  status: ControlV2QueryStatus,
  error: unknown,
): AsyncStateKind {
  if (status === 'error' && error instanceof ControlReadError) {
    if (error.status === 401 || error.status === 403) return 'forbidden';
    if (error.status === 501) return 'unsupported';
  }
  return asyncStateForQueryStatus(status);
}

/**
 * unknown/idle 一律映射为 loading,绝不把"未加载"渲染成 ready/0;
 * stale 仍渲染数据但由 FreshnessIndicator 声明新鲜度。
 */
export function asyncStateForQueryStatus(status: ControlV2QueryStatus): AsyncStateKind {
  switch (status) {
    case 'empty': {
      return 'empty';
    }
    case 'error': {
      return 'error';
    }
    case 'ready':
    case 'stale': {
      return 'ready';
    }
    default: {
      return 'loading';
    }
  }
}

export interface ControlV2QueryContext {
  key: string;
  signal: AbortSignal;
}

export interface ControlV2QueryOptions<T> {
  clearTimeoutFn?: typeof clearTimeout;
  documentRef?: Pick<Document, 'addEventListener' | 'removeEventListener' | 'visibilityState'>;
  enabled?: () => boolean;
  fetcher: (context: ControlV2QueryContext) => Promise<T>;
  jitterMs?: number;
  key: () => null | string | undefined;
  now?: () => number;
  pollMs?: number;
  random?: () => number;
  retryBaseMs?: number;
  retryMaxMs?: number;
  setTimeoutFn?: typeof setTimeout;
  staleMs?: number;
}

interface CacheEntry<T> {
  data: T;
  updatedAt: number;
}

const queryCache = new Map<string, CacheEntry<unknown>>();

function jitter(maxMs: number, random: () => number) {
  return maxMs > 0 ? Math.round(random() * maxMs) : 0;
}

function retryDelayMs(error: unknown, attempt: number, options: Required<Pick<ControlV2QueryOptions<unknown>, 'jitterMs' | 'random' | 'retryBaseMs' | 'retryMaxMs'>>) {
  if (!(error instanceof ControlReadError) || !error.retryable) return undefined;
  const baseDelay = error.retryAfterMs ?? Math.min(options.retryMaxMs, options.retryBaseMs * 2 ** attempt);
  return baseDelay + jitter(options.jitterMs, options.random);
}

export function clearControlV2QueryCache() {
  queryCache.clear();
}

export function getControlV2QuerySnapshot<T>(key: string): CacheEntry<T> | undefined {
  return queryCache.get(key) as CacheEntry<T> | undefined;
}

export function useControlV2Query<T>(options: ControlV2QueryOptions<T>) {
  const {
    clearTimeoutFn = clearTimeout,
    documentRef = typeof document === 'undefined' ? undefined : document,
    enabled = () => true,
    fetcher,
    jitterMs = 750,
    key,
    now = Date.now,
    pollMs,
    random = Math.random,
    retryBaseMs = 1000,
    retryMaxMs = 30_000,
    setTimeoutFn = setTimeout,
    staleMs = 30_000,
  } = options;

  const data = ref<T>();
  const error = ref<unknown>();
  const status = ref<ControlV2QueryStatus>('idle');
  const updatedAt = ref<number>();
  const isStale = computed(() => !updatedAt.value || now() - updatedAt.value > staleMs);

  let attempt = 0;
  let controller: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function visible() {
    return !documentRef || documentRef.visibilityState !== 'hidden';
  }

  function clearTimer() {
    if (timer) clearTimeoutFn(timer);
    timer = undefined;
  }

  function abortInFlight() {
    controller?.abort();
    controller = undefined;
  }

  function schedule(delayMs: number | undefined) {
    clearTimer();
    if (delayMs === undefined || !visible()) return;
    timer = setTimeoutFn(() => {
      void refresh({ background: true, force: true });
    }, delayMs);
  }

  async function refresh({ background = false, force = false }: { background?: boolean; force?: boolean } = {}) {
    const queryKey = key();
    if (!queryKey || !enabled()) {
      status.value = 'idle';
      return undefined;
    }

    const cached = queryCache.get(queryKey) as CacheEntry<T> | undefined;
    if (cached) {
      data.value = cached.data;
      updatedAt.value = cached.updatedAt;
      if (!force && now() - cached.updatedAt <= staleMs) {
        status.value = 'ready';
        schedule(pollMs === undefined ? undefined : pollMs + jitter(jitterMs, random));
        return cached.data;
      }
      status.value = 'stale';
    } else if (!background) {
      status.value = 'loading';
    }

    abortInFlight();
    const requestController = new AbortController();
    controller = requestController;
    // scope snapshot:提交结果前必须仍是同一请求实例且 key 未被切换
    const isCurrent = () => controller === requestController && key() === queryKey;

    try {
      const next = await fetcher({ key: queryKey, signal: requestController.signal });
      queryCache.set(queryKey, { data: next, updatedAt: now() });
      if (!isCurrent()) return next;
      data.value = next;
      updatedAt.value = now();
      error.value = undefined;
      status.value = next === undefined || next === null ? 'empty' : 'ready';
      attempt = 0;
      schedule(pollMs === undefined ? undefined : pollMs + jitter(jitterMs, random));
      return next;
    } catch (error_) {
      if (requestController.signal.aborted || !isCurrent()) return data.value;
      error.value = error_;
      status.value = cached ? 'stale' : 'error';
      const delay = retryDelayMs(error_, attempt, {
        jitterMs,
        random,
        retryBaseMs,
        retryMaxMs,
      });
      if (delay !== undefined) {
        attempt += 1;
        schedule(delay);
      }
      return undefined;
    }
  }

  function onVisibilityChange() {
    if (!visible()) {
      clearTimer();
      abortInFlight();
      return;
    }
    schedule(jitter(jitterMs, random));
  }

  // 作用域(key)切换必须立即取消旧请求并重新取数,禁止旧作用域数据滞留到下一次轮询
  watch(
    () => key(),
    (nextKey, previousKey) => {
      if (nextKey === previousKey) return;
      clearTimer();
      abortInFlight();
      attempt = 0;
      data.value = undefined;
      error.value = undefined;
      updatedAt.value = undefined;
      status.value = nextKey ? 'loading' : 'idle';
      if (nextKey) void refresh();
    },
  );

  onMounted(() => {
    documentRef?.addEventListener('visibilitychange', onVisibilityChange);
    void refresh();
  });

  onBeforeUnmount(() => {
    clearTimer();
    abortInFlight();
    documentRef?.removeEventListener('visibilitychange', onVisibilityChange);
  });

  return {
    data,
    error,
    isStale,
    refresh,
    status,
    updatedAt,
  };
}
