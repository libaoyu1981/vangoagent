import { afterEach, describe, expect, it, vi } from 'vitest';

import { isControlV2Enabled, isControlV2OperateEnabled } from './featureFlag';

describe('control-v2 feature flags', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('operate flag defaults off when the env var is unset', () => {
    expect(isControlV2OperateEnabled()).toBe(false);
  });

  it.each(['1', 'true', 'on', 'yes', 'TRUE', 'On', ' yes '])(
    'parses %j as enabled',
    (value) => {
      vi.stubEnv('VITE_CONTROL_V2_OPERATE_ENABLED', value);
      expect(isControlV2OperateEnabled()).toBe(true);
    },
  );

  it.each(['0', 'false', 'off', 'no', '', 'enabled?'])(
    'parses %j as disabled',
    (value) => {
      vi.stubEnv('VITE_CONTROL_V2_OPERATE_ENABLED', value);
      expect(isControlV2OperateEnabled()).toBe(false);
    },
  );

  it('control and operate flags share one parser and are independent', () => {
    vi.stubEnv('VITE_CONTROL_V2_ENABLED', 'yes');
    vi.stubEnv('VITE_CONTROL_V2_OPERATE_ENABLED', 'false');
    expect(isControlV2Enabled()).toBe(true);
    expect(isControlV2OperateEnabled()).toBe(false);
  });
});
