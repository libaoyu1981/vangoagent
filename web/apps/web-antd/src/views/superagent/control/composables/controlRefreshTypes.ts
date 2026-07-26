import type { Ref } from 'vue';

export interface ControlRefreshContext {
  errorMessage: (error: unknown) => string;
  errors: Ref<Record<string, string>>;
  guardedRefresh: <T>(
    scope: string,
    task: () => Promise<T>,
    apply: (result: T) => void,
    fail: (error: unknown) => void,
  ) => Promise<void>;
  profileKey: Ref<string>;
  project: Ref<string>;
}
