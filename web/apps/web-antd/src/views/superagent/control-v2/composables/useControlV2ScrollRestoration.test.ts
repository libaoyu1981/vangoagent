import { createApp, defineComponent, h, nextTick, reactive } from 'vue';

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  clearControlV2ScrollPositions,
  type ControlV2ScrollAdapter,
  createElementScrollAdapter,
  getControlV2ScrollPosition,
  useControlV2ScrollRestoration,
} from './useControlV2ScrollRestoration';

function mountScrollHarness(route: { fullPath: string }, adapter: ControlV2ScrollAdapter) {
  const container = document.createElement('div');
  document.body.append(container);
  const app = createApp(
    defineComponent({
      setup() {
        useControlV2ScrollRestoration(route, adapter);
        return () => h('div');
      },
    }),
  );
  app.mount(container);
  return () => {
    app.unmount();
    container.remove();
  };
}

describe('useControlV2ScrollRestoration', () => {
  afterEach(() => {
    clearControlV2ScrollPositions();
    vi.restoreAllMocks();
  });

  it('scrolls new navigation to top and saves the previous route position', async () => {
    const route = reactive({ fullPath: '/superagent/control/cockpit/runs' });
    let currentTop = 240;
    const writes: number[] = [];
    const adapter: ControlV2ScrollAdapter = {
      listenPopState: () => () => {},
      read: () => currentTop,
      write: (top) => {
        writes.push(top);
        currentTop = top;
      },
    };
    const unmount = mountScrollHarness(route, adapter);
    await nextTick();

    currentTop = 360;
    route.fullPath = '/superagent/control/knowledge/memory';
    await nextTick();
    await nextTick();

    expect(getControlV2ScrollPosition('/superagent/control/cockpit/runs')).toBe(360);
    expect(writes.at(-1)).toBe(0);
    unmount();
  });

  it('restores saved position for browser back or forward navigation', async () => {
    const route = reactive({ fullPath: '/superagent/control/cockpit/runs' });
    let popListener: (() => void) | undefined;
    let currentTop = 120;
    const writes: number[] = [];
    const adapter: ControlV2ScrollAdapter = {
      listenPopState: (listener) => {
        popListener = listener;
        return () => {
          popListener = undefined;
        };
      },
      read: () => currentTop,
      write: (top) => {
        writes.push(top);
        currentTop = top;
      },
    };
    const unmount = mountScrollHarness(route, adapter);
    await nextTick();

    currentTop = 420;
    route.fullPath = '/superagent/control/knowledge/rag';
    await nextTick();
    await nextTick();
    expect(getControlV2ScrollPosition('/superagent/control/cockpit/runs')).toBe(420);

    currentTop = 80;
    popListener?.();
    route.fullPath = '/superagent/control/cockpit/runs';
    await nextTick();
    await nextTick();

    expect(writes.at(-1)).toBe(420);
    unmount();
    expect(popListener).toBeUndefined();
  });

  it('can use a page-level element as the scroll container', () => {
    const scroller = document.createElement('div');
    scroller.className = 'control-v2-shell';
    document.body.append(scroller);
    scroller.scrollTop = 180;

    const adapter = createElementScrollAdapter('.control-v2-shell');

    expect(adapter.read()).toBe(180);
    adapter.write(24);
    expect(scroller.scrollTop).toBe(24);

    scroller.remove();
  });
});
