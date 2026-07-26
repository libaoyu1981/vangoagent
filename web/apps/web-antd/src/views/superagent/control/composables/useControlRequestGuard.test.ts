import { describe, expect, it } from 'vitest';

import { useControlRequestGuard } from './useControlRequestGuard';

describe('useControlRequestGuard', () => {
  it('begin invalidates prior generations and aborts their in-flight controllers', () => {
    const guard = useControlRequestGuard();
    const first = guard.begin('overview');
    expect(guard.isCurrent('overview', first.generation)).toBe(true);
    expect(first.signal.aborted).toBe(false);

    const second = guard.begin('overview');
    expect(first.signal.aborted).toBe(true);
    expect(guard.isCurrent('overview', first.generation)).toBe(false);
    expect(guard.isCurrent('overview', second.generation)).toBe(true);
    expect(second.signal.aborted).toBe(false);
  });

  it('scopes generations independently per surface', () => {
    const guard = useControlRequestGuard();
    const overview = guard.begin('overview');
    const memory = guard.begin('memory');

    guard.invalidate('overview');

    expect(guard.isCurrent('overview', overview.generation)).toBe(false);
    expect(guard.isCurrent('memory', memory.generation)).toBe(true);
    expect(memory.signal.aborted).toBe(false);
  });

  it('invalidate aborts the active controller so stale responses cannot commit', () => {
    const guard = useControlRequestGuard();
    const active = guard.begin('runs');

    guard.invalidate('runs');

    expect(active.signal.aborted).toBe(true);
    expect(guard.isCurrent('runs', active.generation)).toBe(false);
  });

  it('finish for a stale generation is a no-op and keeps the current generation valid', () => {
    const guard = useControlRequestGuard();
    const first = guard.begin('overview');
    const second = guard.begin('overview');

    guard.finish('overview', first.generation);
    guard.finish('overview', second.generation);

    expect(guard.isCurrent('overview', second.generation)).toBe(true);
  });
});
