import type { Ref } from 'vue';

import type { ChatMsg } from './types';

import { ref } from 'vue';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { fetchEventSource } from '@vben/request';

import { useChatStream } from './useChatStream';

vi.mock('@vben/request', () => ({
  fetchEventSource: vi.fn(),
}));

async function flushMicrotasks(times = 8) {
  for (let index = 0; index < times; index += 1) await Promise.resolve();
}

function createDeps(overrides?: Partial<{
  loading: Ref<boolean>;
  messages: Ref<ChatMsg[]>;
  profileKey: Ref<string>;
  project: Ref<string>;
  threadId: Ref<string | undefined>;
}>) {
  return {
    autoScroll: vi.fn(),
    ensureAccessToken: vi.fn(async () => 'access-token'),
    handleAuthExpired: vi.fn(),
    loadConversations: vi.fn(),
    loading: overrides?.loading ?? ref(false),
    messages: overrides?.messages ?? ref<ChatMsg[]>([]),
    profileKey: overrides?.profileKey ?? ref('profile-a'),
    project: overrides?.project ?? ref('biao'),
    refreshAccessToken: vi.fn(async () => 'access-token'),
    scrollBottom: vi.fn(async () => {}),
    threadId: overrides?.threadId ?? ref<string | undefined>('thread-1'),
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('useChatStream', () => {
  it('aborts the previous stream when project/profile changes before a new turn', async () => {
    const fetchEventSourceMock = vi.mocked(fetchEventSource);
    fetchEventSourceMock.mockImplementation(
      async (_url, init) =>
        new Promise<void>((resolve) => {
          init.signal?.addEventListener('abort', () => resolve(), { once: true });
        }),
    );
    const project = ref('biao');
    const profileKey = ref('profile-a');
    const deps = createDeps({ project, profileKey });
    const { runTurn } = useChatStream(deps);

    const firstTurn = runTurn({ text: 'first' });
    await flushMicrotasks();

    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);
    const firstInit = fetchEventSourceMock.mock.calls[0]?.[1] as {
      headers: Record<string, string>;
      signal: AbortSignal;
    };
    expect(firstInit.headers['X-Vango-Project']).toBe('biao');
    expect(firstInit.headers['X-Vango-Agent-Profile']).toBe('profile-a');
    expect(firstInit.signal.aborted).toBe(false);

    project.value = 'jianyan';
    profileKey.value = 'profile-b';
    const secondTurn = runTurn({ text: 'second' });
    await flushMicrotasks();

    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);
    expect(firstInit.signal.aborted).toBe(true);
    const secondInit = fetchEventSourceMock.mock.calls[1]?.[1] as {
      headers: Record<string, string>;
      onmessage?: (event: { data: string; event: string }) => void;
      signal: AbortSignal;
    };
    expect(secondInit.headers['X-Vango-Project']).toBe('jianyan');
    expect(secondInit.headers['X-Vango-Agent-Profile']).toBe('profile-b');

    secondInit.onmessage?.({
      event: 'final',
      data: JSON.stringify({ content: 'ok', finish_reason: 'stop' }),
    });

    await Promise.all([firstTurn, secondTurn]);
    expect(deps.loading.value).toBe(false);
  });
});
