import { nextTick, onBeforeUnmount, onMounted, watch } from 'vue';

export interface ControlV2ScrollableRoute {
  fullPath: string;
}

export interface ControlV2ScrollAdapter {
  listenPopState: (listener: () => void) => () => void;
  read: () => number;
  write: (top: number) => void;
}

const scrollPositions = new Map<string, number>();

export function clearControlV2ScrollPositions() {
  scrollPositions.clear();
}

export function getControlV2ScrollPosition(key: string) {
  return scrollPositions.get(key);
}

export function createWindowScrollAdapter(windowRef: Window = window): ControlV2ScrollAdapter {
  return {
    listenPopState(listener) {
      windowRef.addEventListener('popstate', listener);
      return () => windowRef.removeEventListener('popstate', listener);
    },
    read() {
      return windowRef.scrollY || windowRef.document.documentElement.scrollTop || windowRef.document.body.scrollTop || 0;
    },
    write(top) {
      windowRef.scrollTo({ behavior: 'auto', left: 0, top });
    },
  };
}

export function createElementScrollAdapter(selector: string, windowRef: Window = window): ControlV2ScrollAdapter {
  const windowAdapter = createWindowScrollAdapter(windowRef);
  const getScroller = () => windowRef.document.querySelector<HTMLElement>(selector);

  return {
    listenPopState: windowAdapter.listenPopState,
    read() {
      return getScroller()?.scrollTop ?? windowAdapter.read();
    },
    write(top) {
      const scroller = getScroller();
      if (!scroller) {
        windowAdapter.write(top);
        return;
      }
      scroller.scrollTo({ behavior: 'auto', left: 0, top });
    },
  };
}

export function useControlV2ScrollRestoration(
  route: ControlV2ScrollableRoute,
  adapter: ControlV2ScrollAdapter = createWindowScrollAdapter(),
) {
  let isHistoryNavigation = false;
  let previousScrollRestoration: History['scrollRestoration'] | undefined;
  let stopPopState: (() => void) | undefined;

  function remember(key: string) {
    scrollPositions.set(key, adapter.read());
  }

  function restore(key: string) {
    const top = isHistoryNavigation ? (scrollPositions.get(key) ?? 0) : 0;
    adapter.write(top);
    isHistoryNavigation = false;
  }

  onMounted(() => {
    if (typeof window !== 'undefined' && 'scrollRestoration' in window.history) {
      previousScrollRestoration = window.history.scrollRestoration;
      window.history.scrollRestoration = 'manual';
    }
    stopPopState = adapter.listenPopState(() => {
      isHistoryNavigation = true;
    });
    void nextTick(() => restore(route.fullPath));
  });

  const stopWatch = watch(
    () => route.fullPath,
    async (nextKey, previousKey) => {
      if (previousKey) remember(previousKey);
      await nextTick();
      restore(nextKey);
    },
    { flush: 'pre' },
  );

  onBeforeUnmount(() => {
    remember(route.fullPath);
    stopWatch();
    stopPopState?.();
    if (previousScrollRestoration) window.history.scrollRestoration = previousScrollRestoration;
  });
}
